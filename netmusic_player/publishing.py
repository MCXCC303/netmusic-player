"""Background publish jobs: copy/transcode, hashing, atomic rename and progress."""

from __future__ import annotations

import errno
import math
import os
import select
import sqlite3
import stat as stat_module
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .config import ConfigStore
from .constants import (
    ARCHIVED_DIR_NAME,
    COPYABLE_EXTS,
    FFMPEG_BIN,
    PUBLISHED_DIR_NAME,
    TMP_DIR_NAME,
)
from .logging_setup import log_event
from .metadata import (
    OperationCancelled,
    ProbeError,
    copy_file,
    parse_progress_time_us,
    probe_audio,
    sha256_file,
)
from .timeutil import utc_now_iso

_OVERRIDE_FIELDS = (
    "format",
    "mp3_bitrate_kbps",
    "flac_sample_rate_hz",
    "flac_bits_per_sample",
)
_ALLOWED_FORMATS = frozenset({"mp3", "flac"})
_MAX_JOBS_LISTED = 50

FFMPEG_TIMEOUT_ENV = "NETMUSIC_PLAYER_FFMPEG_TIMEOUT"
FFMPEG_TIMEOUT_MIN_SECONDS = 120.0
FFMPEG_TIMEOUT_MAX_SECONDS = 3600.0
FFMPEG_TIMEOUT_DURATION_FACTOR = 10.0
FFMPEG_TIMEOUT_SECONDS: float | None = None


def resolve_ffmpeg_timeout(source_duration: float | None) -> float:
    """Return the wall-clock ffmpeg timeout in seconds.

    Precedence: `NETMUSIC_PLAYER_FFMPEG_TIMEOUT` env var (positive float),
    then the module-level `FFMPEG_TIMEOUT_SECONDS` test override, then a
    duration-based bound clamped to [120, 3600] seconds (max(120, duration*10)).
    """
    env_value = os.environ.get(FFMPEG_TIMEOUT_ENV)
    if env_value is not None and env_value.strip():
        try:
            parsed = float(env_value)
        except ValueError:
            parsed = 0.0
        if parsed > 0:
            return parsed
    if FFMPEG_TIMEOUT_SECONDS is not None:
        try:
            override = float(FFMPEG_TIMEOUT_SECONDS)
        except (TypeError, ValueError):
            override = 0.0
        if override > 0:
            return override
    duration = 0.0
    if (
        isinstance(source_duration, (int, float))
        and not isinstance(source_duration, bool)
        and source_duration > 0
    ):
        duration = float(source_duration)
    return min(
        FFMPEG_TIMEOUT_MAX_SECONDS,
        max(FFMPEG_TIMEOUT_MIN_SECONDS, duration * FFMPEG_TIMEOUT_DURATION_FACTOR),
    )


class _PublishCancelled(Exception):
    """Internal signal that the active job was cancelled."""


class _TranscodeError(Exception):
    """Internal ffmpeg failure carrying a stderr tail."""


@dataclass
class _JobState:
    id: str
    status: str
    created_at: str
    started_at: str
    finished_at: str | None
    cancel_requested: bool
    transcode: dict[str, Any]
    items: list[dict[str, Any]]
    cancel_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None


def _validate_override(override: Any) -> dict[str, Any]:
    from .library import LibraryError

    if override is None:
        return {}
    if not isinstance(override, Mapping):
        raise LibraryError(
            "invalid_request", "transcode override must be an object or null", 400
        )
    errors: dict[str, str] = {}
    cleaned: dict[str, Any] = {}
    for key, value in override.items():
        if key not in _OVERRIDE_FIELDS:
            errors[f"transcode.{key}"] = "Unknown field"
            continue
        if key == "format":
            if not isinstance(value, str) or value not in _ALLOWED_FORMATS:
                errors["transcode.format"] = "format must be one of: mp3, flac"
            else:
                cleaned[key] = value
        elif key == "mp3_bitrate_kbps":
            if type(value) is not int or not (32 <= value <= 320):
                errors["transcode.mp3_bitrate_kbps"] = (
                    "mp3_bitrate_kbps must be an integer between 32 and 320"
                )
            else:
                cleaned[key] = value
        elif key == "flac_sample_rate_hz":
            if type(value) is not int or not (8000 <= value <= 192000):
                errors["transcode.flac_sample_rate_hz"] = (
                    "flac_sample_rate_hz must be an integer between 8000 and 192000"
                )
            else:
                cleaned[key] = value
        elif key == "flac_bits_per_sample":
            if type(value) is not int or value not in (16, 24):
                errors["transcode.flac_bits_per_sample"] = (
                    "flac_bits_per_sample must be 16 or 24"
                )
            else:
                cleaned[key] = value
    if errors:
        raise LibraryError(
            "invalid_request",
            "Invalid transcode override",
            400,
            details={"errors": errors},
        )
    return cleaned


def _move_temp_to_final(temp_path: Path, final_path: Path) -> None:
    """Atomically publish temp_path at final_path without overwriting."""
    try:
        os.link(temp_path, final_path)
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno in (
            errno.EPERM,
            errno.EOPNOTSUPP,
            errno.ENOSYS,
            errno.EXDEV,
        ):
            if final_path.exists():
                raise FileExistsError(str(final_path)) from exc
            os.replace(temp_path, final_path)
            return
        raise
    try:
        temp_path.unlink()
    except OSError:
        pass


class Publisher:
    """Runs at most one publish job at a time in a background thread."""

    def __init__(self, library: Any, store: ConfigStore | None = None) -> None:
        self.library = library
        self.store = store or library.store
        self._lock = threading.RLock()
        self._jobs: dict[str, _JobState] = {}
        self._job_order: list[str] = []
        self._active_job_id: str | None = None
        self._shutting_down = False

    # ------------------------------------------------------------------ snapshots
    def _snapshot(self, job: _JobState) -> dict[str, Any]:
        items = [dict(item) for item in job.items]
        return {
            "id": job.id,
            "status": job.status,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "total": len(items),
            "success_count": sum(1 for item in items if item["status"] == "success"),
            "failed_count": sum(1 for item in items if item["status"] == "failed"),
            "cancelled_count": sum(1 for item in items if item["status"] == "cancelled"),
            "cancel_requested": job.cancel_requested,
            "transcode": dict(job.transcode),
            "items": items,
        }

    # ------------------------------------------------------------------ public API
    def create_job(
        self, track_ids: list[int], transcode_override: dict | None = None
    ) -> dict[str, Any]:
        from .library import LibraryError, Track, source_is_copyable

        if not isinstance(track_ids, list) or not track_ids:
            raise LibraryError(
                "invalid_request", "track_ids must be a non-empty list of integers", 400
            )
        ids: list[int] = []
        seen: set[int] = set()
        for raw_id in track_ids:
            if type(raw_id) is not int:
                raise LibraryError(
                    "invalid_request", "track_ids must be a list of integers", 400
                )
            if raw_id not in seen:
                seen.add(raw_id)
                ids.append(raw_id)
        cleaned_override = _validate_override(transcode_override)
        config = self.store.get()
        base = config.transcode
        effective = {
            "format": cleaned_override.get("format", base.format),
            "mp3_bitrate_kbps": cleaned_override.get(
                "mp3_bitrate_kbps", base.mp3_bitrate_kbps
            ),
            "flac_sample_rate_hz": cleaned_override.get(
                "flac_sample_rate_hz", base.flac_sample_rate_hz
            ),
            "flac_bits_per_sample": cleaned_override.get(
                "flac_bits_per_sample", base.flac_bits_per_sample
            ),
            "forced": transcode_override is not None,
        }

        with self._lock:
            if self._shutting_down:
                raise LibraryError("invalid_request", "Server is shutting down", 400)
            if self._active_job_id is not None:
                active = self._jobs.get(self._active_job_id)
                if active is not None and active.status == "running":
                    raise LibraryError(
                        "publish_in_progress",
                        "A publish job is already running",
                        409,
                        details={"active_job_id": active.id},
                    )
                self._active_job_id = None
            with self.library._state_lock:
                conn = self.library.db.get_connection()
                try:
                    placeholders = ",".join("?" for _ in ids)
                    rows = conn.execute(
                        f"SELECT * FROM tracks WHERE id IN ({placeholders})", ids
                    ).fetchall()
                finally:
                    conn.close()
                tracks_by_id = {int(row["id"]): Track.from_row(row) for row in rows}
                missing = [track_id for track_id in ids if track_id not in tracks_by_id]
                if missing:
                    raise LibraryError(
                        "track_not_found",
                        f"Track {missing[0]} not found",
                        404,
                        details={"track_ids": missing},
                    )
                invalid = [
                    track_id
                    for track_id in ids
                    if tracks_by_id[track_id].status != "unpublished"
                ]
                if invalid:
                    raise LibraryError(
                        "invalid_publish_selection",
                        "Only unpublished tracks can be published",
                        409,
                        details={"invalid_track_ids": invalid},
                    )
                if not self.library._claim_publishing_many(ids):
                    busy = [
                        track_id
                        for track_id in ids
                        if self.library.is_publishing(track_id)
                    ]
                    raise LibraryError(
                        "track_busy",
                        "Track is currently being published",
                        409,
                        details={"track_ids": busy},
                    )
                now = utc_now_iso()
                items: list[dict[str, Any]] = []
                forced = effective["forced"]
                for track_id in ids:
                    track = tracks_by_id[track_id]
                    metadata = (
                        track.metadata if isinstance(track.metadata, dict) else {}
                    )
                    title_value = metadata.get("title")
                    title = title_value if isinstance(title_value, str) else ""
                    artists = metadata.get("artists")
                    artist = ""
                    if (
                        isinstance(artists, list)
                        and artists
                        and isinstance(artists[0], str)
                    ):
                        artist = artists[0]
                    will_transcode = forced or not source_is_copyable(track)
                    items.append(
                        {
                            "track_id": track_id,
                            "title": title,
                            "source_path": track.source_path,
                            "artist": artist,
                            "status": "queued",
                            "stage": "queued",
                            "progress": 0.0,
                            "will_transcode": will_transcode,
                            "error": None,
                            "error_code": None,
                            "short_hash": None,
                        }
                    )
                job = _JobState(
                    id=uuid.uuid4().hex,
                    status="running",
                    created_at=now,
                    started_at=now,
                    finished_at=None,
                    cancel_requested=False,
                    transcode=effective,
                    items=items,
                )
                self._jobs[job.id] = job
                self._job_order.append(job.id)
                self._active_job_id = job.id
                thread = threading.Thread(
                    target=self._run_job,
                    args=(job.id,),
                    name=f"publish-{job.id[:8]}",
                    daemon=True,
                )
                job.thread = thread
                try:
                    thread.start()
                except Exception:
                    self._jobs.pop(job.id, None)
                    try:
                        self._job_order.remove(job.id)
                    except ValueError:
                        pass
                    self._active_job_id = None
                    self.library._release_publishing_many(ids)
                    raise
            self._prune_jobs_locked()
            return self._snapshot(job)

    def get_job(self, job_id: str) -> dict[str, Any]:
        from .library import LibraryError

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise LibraryError(
                    "job_not_found", f"Publish job {job_id} not found", 404
                )
            return self._snapshot(job)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            ordered = list(reversed(self._job_order))[:_MAX_JOBS_LISTED]
            result: list[dict[str, Any]] = []
            for job_id in ordered:
                job = self._jobs.get(job_id)
                if job is not None:
                    result.append(self._snapshot(job))
            return result

    def _prune_jobs_locked(self) -> None:
        """Cap in-memory job history at 50, never evicting the active job."""
        while len(self._job_order) > _MAX_JOBS_LISTED:
            evicted = False
            for job_id in list(self._job_order):
                job = self._jobs.get(job_id)
                if job is None:
                    try:
                        self._job_order.remove(job_id)
                    except ValueError:
                        pass
                    evicted = True
                    break
                if job.status == "running" or job_id == self._active_job_id:
                    continue
                self._jobs.pop(job_id, None)
                try:
                    self._job_order.remove(job_id)
                except ValueError:
                    pass
                evicted = True
                break
            if not evicted:
                break

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        from .library import LibraryError

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise LibraryError(
                    "job_not_found", f"Publish job {job_id} not found", 404
                )
            if job.status != "running":
                return self._snapshot(job)
            job.cancel_requested = True
            job.cancel_event.set()
            thread = job.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5.0)
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise LibraryError(
                    "job_not_found", f"Publish job {job_id} not found", 404
                )
            return self._snapshot(job)

    def active_job_id(self) -> str | None:
        with self._lock:
            if self._active_job_id is not None:
                job = self._jobs.get(self._active_job_id)
                if job is not None and job.status == "running":
                    return job.id
                self._active_job_id = None
            return None

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._shutting_down = True
            job = (
                self._jobs.get(self._active_job_id)
                if self._active_job_id is not None
                else None
            )
            thread = None
            if job is not None and job.status == "running":
                job.cancel_requested = True
                job.cancel_event.set()
                thread = job.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    # ------------------------------------------------------------------ worker internals
    def _set_item(self, job_id: str, index: int, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.items[index].update(fields)

    def _set_progress(self, job_id: str, index: int, value: float) -> None:
        clamped = max(0.0, min(1.0, float(value)))
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            item = job.items[index]
            if item["status"] == "running" and clamped > item["progress"]:
                item["progress"] = round(clamped, 4)

    def _cleanup_temp(self, temp_path: Path | None) -> None:
        if temp_path is None:
            return
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _fail_item(
        self,
        job: _JobState,
        index: int,
        code: str,
        message: str,
        temp_path: Path | None = None,
    ) -> None:
        if temp_path is not None:
            self._cleanup_temp(temp_path)
        message = message if len(message) <= 2000 else message[-2000:]
        with self._lock:
            item = job.items[index]
            if item["status"] == "cancelled":
                return
            item.update(
                {
                    "status": "failed",
                    "stage": "failed",
                    "error": message,
                    "error_code": code,
                }
            )
            track_id = item["track_id"]
        self.library._release_publishing(track_id)
        if code == "transcode_failed":
            log_event(
                "transcode_failed", track_id=track_id, job_id=job.id, error=message
            )
        else:
            log_event(
                "publish_failed",
                track_id=track_id,
                job_id=job.id,
                error_code=code,
                error=message,
            )

    def _cancel_item(self, job: _JobState, index: int) -> None:
        with self._lock:
            item = job.items[index]
            if item["status"] in ("queued", "running"):
                item.update(
                    {
                        "status": "cancelled",
                        "stage": "cancelled",
                        "error_code": "cancelled",
                        "error": "Cancelled",
                    }
                )

    def _run_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            return
        try:
            for index in range(len(job.items)):
                if job.cancel_event.is_set():
                    for remaining in range(index, len(job.items)):
                        self._cancel_item(job, remaining)
                    break
                try:
                    self._process_item(job, index)
                except _PublishCancelled:
                    self._cancel_item(job, index)
                    for remaining in range(index + 1, len(job.items)):
                        self._cancel_item(job, remaining)
                    break
                except Exception as exc:  # noqa: BLE001
                    self._fail_item(
                        job, index, "internal_error", f"Unexpected error: {exc}"
                    )
        except Exception as exc:  # noqa: BLE001
            log_event(
                "publish_failed", job_id=job.id, error_code="internal_error", error=str(exc)
            )
        finally:
            with self._lock:
                cancelled = job.cancel_requested or job.cancel_event.is_set()
                if cancelled:
                    for item in job.items:
                        if item["status"] in ("queued", "running"):
                            item.update(
                                {
                                    "status": "cancelled",
                                    "stage": "cancelled",
                                    "error_code": "cancelled",
                                    "error": "Cancelled",
                                }
                            )
                    job.status = "cancelled"
                else:
                    job.status = "completed"
                job.finished_at = utc_now_iso()
                if self._active_job_id == job.id:
                    self._active_job_id = None
                self.library._release_publishing_many(
                    [item["track_id"] for item in job.items]
                )
                self._prune_jobs_locked()
                snapshot = self._snapshot(job)
            if cancelled:
                log_event(
                    "job_cancel",
                    job_id=job.id,
                    cancelled_count=snapshot["cancelled_count"],
                    success_count=snapshot["success_count"],
                    failed_count=snapshot["failed_count"],
                )

    def _process_item(self, job: _JobState, index: int) -> None:
        from .library import LibraryError, Track

        config = self.store.get()
        data_dir = config.data_dir
        tmp_dir = data_dir / TMP_DIR_NAME
        published_dir = data_dir / PUBLISHED_DIR_NAME
        archived_dir = data_dir / ARCHIVED_DIR_NAME
        item = job.items[index]
        track_id = item["track_id"]
        will_transcode = bool(item["will_transcode"])
        transcode = dict(job.transcode)
        self._set_item(
            job.id,
            index,
            status="running",
            stage="verifying",
            progress=0.05,
            error=None,
            error_code=None,
        )
        temp_path: Path | None = None
        try:
            if job.cancel_event.is_set():
                raise _PublishCancelled()
            with self.library._state_lock:
                conn = self.library.db.get_connection()
                try:
                    row = conn.execute(
                        "SELECT * FROM tracks WHERE id = ?", (track_id,)
                    ).fetchone()
                finally:
                    conn.close()
                track = Track.from_row(row) if row is not None else None
            if track is None or track.status != "unpublished":
                self._fail_item(
                    job, index, "not_unpublished", "Track is no longer unpublished"
                )
                return

            source_path = Path(track.source_path)
            source_ok = False
            source_read_error: str | None = None
            try:
                st = os.stat(source_path)
                if stat_module.S_ISREG(st.st_mode):
                    digest, _ = sha256_file(source_path, cancel_event=job.cancel_event)
                    source_ok = digest == track.source_sha256
            except OperationCancelled:
                raise _PublishCancelled()
            except FileNotFoundError:
                source_ok = False
            except OSError as exc:
                source_read_error = str(exc) or exc.__class__.__name__
            if job.cancel_event.is_set():
                raise _PublishCancelled()
            if source_read_error is not None:
                # Source exists but cannot be read/hashed: keep the entry
                # unpublished (never remove or invalidate it on a read error).
                self._fail_item(
                    job,
                    index,
                    "source_read_error",
                    f"Cannot read source file: {source_read_error}",
                )
                return
            if not source_ok:
                self.library._remove_unpublished_invalid(track_id)
                self._fail_item(
                    job,
                    index,
                    "source_invalid",
                    "Source file is missing or has changed",
                )
                return

            tmp_dir.mkdir(parents=True, exist_ok=True)
            if will_transcode:
                out_ext = str(transcode["format"])
            else:
                out_ext = (track.source_ext or "").lower()
                if out_ext not in COPYABLE_EXTS:
                    will_transcode = True
                    out_ext = str(transcode["format"])
            temp_path = tmp_dir / (
                f"publish-{job.id[:12]}-{track_id}-{uuid.uuid4().hex[:8]}.{out_ext}"
            )

            if will_transcode:
                self._set_item(job.id, index, stage="transcoding", progress=0.05)
                metadata = track.metadata if isinstance(track.metadata, dict) else {}
                raw_duration = metadata.get("source_duration")
                source_duration: float | None = None
                if (
                    isinstance(raw_duration, (int, float))
                    and not isinstance(raw_duration, bool)
                    and raw_duration > 0
                ):
                    source_duration = float(raw_duration)

                def transcode_progress(done_seconds: float) -> None:
                    if source_duration is not None and source_duration > 0:
                        ratio = max(0.0, min(1.0, done_seconds / source_duration))
                    else:
                        ratio = 0.0
                    self._set_progress(
                        job.id, index, min(0.05 + 0.75 * ratio, 0.80)
                    )

                try:
                    timeout_seconds = resolve_ffmpeg_timeout(source_duration)
                    self._run_ffmpeg(
                        source_path,
                        temp_path,
                        transcode,
                        source_duration,
                        job.cancel_event,
                        transcode_progress,
                        timeout_seconds=timeout_seconds,
                    )
                except _PublishCancelled:
                    raise
                except _TranscodeError as exc:
                    self._fail_item(
                        job, index, "transcode_failed", str(exc), temp_path
                    )
                    temp_path = None
                    return
                self._set_progress(job.id, index, 0.80)
            else:
                self._set_item(job.id, index, stage="copying", progress=0.05)
                try:
                    source_size = os.path.getsize(source_path)
                except OSError:
                    source_size = 0

                def copy_progress(done: int, total: int) -> None:
                    denominator = total or source_size or 1
                    ratio = max(0.0, min(1.0, done / denominator))
                    self._set_progress(
                        job.id, index, min(0.05 + 0.75 * ratio, 0.80)
                    )

                try:
                    copy_file(
                        source_path,
                        temp_path,
                        progress_callback=copy_progress,
                        cancel_event=job.cancel_event,
                    )
                except OperationCancelled:
                    raise _PublishCancelled()
                except OSError as exc:
                    self._fail_item(
                        job,
                        index,
                        "copy_failed",
                        f"Failed to copy source file: {exc}",
                        temp_path,
                    )
                    temp_path = None
                    return
                self._set_progress(job.id, index, 0.80)

            if job.cancel_event.is_set():
                raise _PublishCancelled()

            self._set_item(job.id, index, stage="hashing", progress=0.82)
            try:

                def hash_progress(done: int, total: int) -> None:
                    denominator = total or 1
                    ratio = max(0.0, min(1.0, done / denominator))
                    self._set_progress(job.id, index, 0.82 + 0.08 * ratio)

                full_sha, _size = sha256_file(
                    temp_path,
                    progress_callback=hash_progress,
                    cancel_event=job.cancel_event,
                )
            except OperationCancelled:
                raise _PublishCancelled()
            except OSError as exc:
                self._fail_item(
                    job,
                    index,
                    "hash_failed",
                    f"Failed to hash output file: {exc}",
                    temp_path,
                )
                temp_path = None
                return
            if job.cancel_event.is_set():
                raise _PublishCancelled()

            try:
                probe = probe_audio(temp_path)
            except ProbeError as exc:
                self._fail_item(
                    job,
                    index,
                    "probe_failed",
                    f"Failed to probe output file: {exc}",
                    temp_path,
                )
                temp_path = None
                return
            if probe.duration is None:
                self._fail_item(
                    job,
                    index,
                    "probe_failed",
                    "Output file has no duration",
                    temp_path,
                )
                temp_path = None
                return
            if will_transcode:
                expected = str(transcode["format"])
                if probe.codec != expected and expected not in (probe.format or ""):
                    self._fail_item(
                        job,
                        index,
                        "probe_failed",
                        f"Unexpected output codec '{probe.codec}' for '{expected}'",
                        temp_path,
                    )
                    temp_path = None
                    return
            duration_seconds = int(math.ceil(probe.duration))
            short_hash = full_sha[:16]

            self._set_item(job.id, index, stage="finalizing", progress=0.95)
            if job.cancel_event.is_set():
                raise _PublishCancelled()
            outcome, message = self._finalize_publish(
                job,
                track,
                temp_path,
                full_sha,
                short_hash,
                out_ext,
                duration_seconds,
                published_dir,
                archived_dir,
            )
            if outcome == "success":
                temp_path = None
                self._set_item(
                    job.id,
                    index,
                    status="success",
                    stage="done",
                    progress=1.0,
                    short_hash=short_hash,
                    error=None,
                    error_code=None,
                )
                self.library._release_publishing(track_id)
                log_event(
                    "publish",
                    track_id=track_id,
                    job_id=job.id,
                    short_hash=short_hash,
                    mode="transcode" if will_transcode else "copy",
                )
            else:
                self._fail_item(job, index, outcome, message, temp_path)
                temp_path = None
        except _PublishCancelled:
            if temp_path is not None:
                self._cleanup_temp(temp_path)
            raise
        except LibraryError as exc:
            if temp_path is not None:
                self._cleanup_temp(temp_path)
            self._fail_item(job, index, "internal_error", exc.message)
        except Exception as exc:  # noqa: BLE001
            if temp_path is not None:
                self._cleanup_temp(temp_path)
            self._fail_item(job, index, "internal_error", f"Unexpected error: {exc}")

    def _finalize_publish(
        self,
        job: _JobState,
        track: Any,
        temp_path: Path,
        full_sha: str,
        short_hash: str,
        out_ext: str,
        duration_seconds: int,
        published_dir: Path,
        archived_dir: Path,
    ) -> tuple[str, str]:
        with self.library._state_lock:
            conn = self.library.db.get_connection()
            try:
                row = conn.execute(
                    "SELECT * FROM tracks WHERE id = ?", (track.id,)
                ).fetchone()
                if row is None or row["status"] != "unpublished":
                    return "not_unpublished", "Track is no longer unpublished"
                other = conn.execute(
                    "SELECT id FROM tracks WHERE short_hash = ? AND id != ?",
                    (short_hash, track.id),
                ).fetchone()
                if other is not None:
                    return (
                        "short_hash_collision",
                        "Short hash is already assigned to another track",
                    )
                final_path = published_dir / f"{short_hash}.{out_ext}"
                archived_path = archived_dir / f"{short_hash}.{out_ext}"
                try:
                    if final_path.exists() or archived_path.exists():
                        return (
                            "short_hash_collision",
                            "A published or archived file already uses this short hash",
                        )
                    for directory in (published_dir, archived_dir):
                        try:
                            if any(directory.glob(f"{short_hash}.*")):
                                return (
                                    "short_hash_collision",
                                    "An existing file uses this short hash",
                                )
                        except OSError:
                            pass
                    published_dir.mkdir(parents=True, exist_ok=True)
                    _move_temp_to_final(temp_path, final_path)
                except FileExistsError:
                    return (
                        "short_hash_collision",
                        "A published file already uses this short hash",
                    )
                except OSError as exc:
                    return "write_failed", f"Failed to publish output file: {exc}"
                now = utc_now_iso()
                try:
                    with conn:
                        cur = conn.execute(
                            """
                            UPDATE tracks SET
                                status = 'published',
                                source_invalid = 0,
                                published_sha256 = ?,
                                short_hash = ?,
                                published_ext = ?,
                                duration_seconds = ?,
                                published_at = ?,
                                withdrawn_at = NULL,
                                updated_at = ?
                            WHERE id = ? AND status = 'unpublished'
                            """,
                            (
                                full_sha,
                                short_hash,
                                out_ext,
                                duration_seconds,
                                now,
                                now,
                                track.id,
                            ),
                        )
                        if cur.rowcount != 1:
                            raise sqlite3.OperationalError("track state changed")
                except sqlite3.Error as exc:
                    try:
                        if final_path.exists():
                            final_path.unlink()
                    except OSError:
                        pass
                    return "write_failed", f"Failed to update track entry: {exc}"
                return "success", ""
            finally:
                conn.close()

    def _terminate_process(self, proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(timeout=1.0)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass

    def _build_ffmpeg_cmd(
        self, source_path: Path, temp_path: Path, transcode: Mapping[str, Any]
    ) -> list[str]:
        fmt = str(transcode["format"])
        cmd = [
            FFMPEG_BIN,
            "-nostdin",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(source_path),
            "-map",
            "0:a:0",
            "-vn",
        ]
        if fmt == "flac":
            bits = int(transcode["flac_bits_per_sample"])
            sample_fmt = "s16" if bits == 16 else "s32"
            cmd += [
                "-c:a",
                "flac",
                "-sample_fmt",
                sample_fmt,
                "-ar",
                str(int(transcode["flac_sample_rate_hz"])),
                "-compression_level",
                "5",
            ]
        else:
            cmd += [
                "-c:a",
                "libmp3lame",
                "-b:a",
                f"{int(transcode['mp3_bitrate_kbps'])}k",
                "-ar",
                "44100",
            ]
        cmd += [
            "-progress",
            "pipe:1",
            "-nostats",
            "-f",
            fmt,
            str(temp_path),
        ]
        return cmd

    def _run_ffmpeg(
        self,
        source_path: Path,
        temp_path: Path,
        transcode: Mapping[str, Any],
        source_duration: float | None,
        cancel_event: threading.Event,
        progress_cb: Any,
        timeout_seconds: float | None = None,
    ) -> None:
        cmd = self._build_ffmpeg_cmd(source_path, temp_path, transcode)
        if timeout_seconds is None:
            timeout_value = resolve_ffmpeg_timeout(source_duration)
        else:
            try:
                timeout_value = float(timeout_seconds)
            except (TypeError, ValueError):
                timeout_value = resolve_ffmpeg_timeout(source_duration)
        if timeout_value <= 0:
            timeout_value = resolve_ffmpeg_timeout(None)
        deadline = time.monotonic() + timeout_value
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise _TranscodeError(f"{FFMPEG_BIN} is not available") from exc
        except OSError as exc:
            raise _TranscodeError(f"Failed to start ffmpeg: {exc}") from exc
        stderr_chunks: list[bytes] = []

        def read_stderr() -> None:
            try:
                assert proc.stderr is not None
                while True:
                    chunk = proc.stderr.read(4096)
                    if not chunk:
                        break
                    stderr_chunks.append(chunk)
                    if len(stderr_chunks) > 256:
                        del stderr_chunks[:128]
            except Exception:  # noqa: BLE001
                pass

        stderr_thread = threading.Thread(target=read_stderr, daemon=True)
        stderr_thread.start()
        cancelled = False
        timed_out = False
        returncode: int | None = None
        stdout = proc.stdout
        try:
            assert stdout is not None
            while True:
                if cancel_event.is_set():
                    cancelled = True
                    self._terminate_process(proc)
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    self._terminate_process(proc)
                    break
                ready, _, _ = select.select(
                    [stdout], [], [], min(0.1, max(0.0, remaining))
                )
                if ready:
                    line = stdout.readline()
                    if not line:
                        break
                    text = line.decode("utf-8", "replace").strip()
                    if text.startswith("out_time_us="):
                        value = parse_progress_time_us(text.split("=", 1)[1])
                        if value is not None:
                            progress_cb(value)
                    elif text.startswith("out_time_ms="):
                        value = parse_progress_time_us(text.split("=", 1)[1])
                        if value is not None:
                            progress_cb(value)
                    elif text == "progress=end":
                        if source_duration is not None and source_duration > 0:
                            progress_cb(source_duration)
                elif proc.poll() is not None:
                    break
            if cancelled:
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
                raise _PublishCancelled()
            if timed_out:
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
                raise _TranscodeError(
                    f"ffmpeg timed out after {timeout_value:g}s"
                )
            try:
                wait_budget = deadline - time.monotonic()
                returncode = proc.wait(timeout=max(0.05, min(30.0, wait_budget)))
            except subprocess.TimeoutExpired:
                self._terminate_process(proc)
                raise _TranscodeError(
                    f"ffmpeg timed out after {timeout_value:g}s"
                )
        finally:
            try:
                if proc.poll() is None:
                    self._terminate_process(proc)
            except Exception:  # noqa: BLE001
                pass
            try:
                stdout.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                stderr_thread.join(timeout=2.0)
            except Exception:  # noqa: BLE001
                pass
            try:
                if proc.stderr is not None:
                    proc.stderr.close()
            except Exception:  # noqa: BLE001
                pass
        if returncode != 0:
            stderr_text = b"".join(stderr_chunks).decode("utf-8", "replace").strip()
            tail = (
                stderr_text[-2000:]
                if stderr_text
                else f"ffmpeg exited with status {returncode}"
            )
            raise _TranscodeError(tail)
        try:
            if not temp_path.is_file() or temp_path.stat().st_size == 0:
                raise _TranscodeError("ffmpeg produced no output")
        except OSError as exc:
            raise _TranscodeError(f"Cannot inspect ffmpeg output: {exc}") from exc


__all__ = ["Publisher"]
