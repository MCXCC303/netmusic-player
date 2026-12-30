"""In-process background scheduler for source checks and retention expiry."""

from __future__ import annotations

import threading
import time
from typing import Any

from .logging_setup import log_event


class Scheduler:
    """Runs periodic source checks and expiry sweeps on a daemon thread."""

    def __init__(self, library: Any, store: Any) -> None:
        self.library = library
        self.store = store
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._tick_interval = 0.2
        self._expiry_interval = 1.0

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            thread = threading.Thread(
                target=self._run, name="netmusic-scheduler", daemon=True
            )
            self._thread = thread
            thread.start()

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            self._thread = None
        self._stop_event.set()
        self._wake_event.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5.0)

    def wake(self) -> None:
        self._wake_event.set()

    def _run(self) -> None:
        last_check = time.monotonic()
        last_expiry = time.monotonic()
        while not self._stop_event.is_set():
            woke = self._wake_event.wait(timeout=self._tick_interval)
            if self._stop_event.is_set():
                break
            if woke:
                self._wake_event.clear()
            now = time.monotonic()
            try:
                interval = int(self.store.get().source_check.interval_seconds)
            except Exception as exc:  # noqa: BLE001
                log_event("scheduler_error", task="config", message=str(exc))
                interval = 300
            if interval < 1:
                interval = 1
            # wake() only forces an immediate expiry sweep; source checks run
            # on startup, folder scan, manual API and the timer interval.
            do_check = now - last_check >= interval
            do_expiry = woke or (now - last_expiry >= self._expiry_interval)
            if do_check:
                try:
                    self.library.check_sources()
                except Exception as exc:  # noqa: BLE001
                    log_event(
                        "scheduler_error", task="source_check", message=str(exc)
                    )
                last_check = time.monotonic()
            if do_expiry:
                try:
                    self.library.expire_withdrawn()
                except Exception as exc:  # noqa: BLE001
                    log_event(
                        "scheduler_error", task="expire_withdrawn", message=str(exc)
                    )
                last_expiry = time.monotonic()


__all__ = ["Scheduler"]
