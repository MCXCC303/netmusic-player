"""Shared helpers for the NetMusic-Player pytest suite."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

WORKSPACE = Path(__file__).resolve().parent.parent
TMP_BASE = WORKSPACE / ".test-tmp"
ISO_Z_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ADMIN_PASSWORD = "correct-horse-battery"


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_iso(value: str) -> datetime:
    assert ISO_Z_RE.match(value), f"not a UTC ISO-8601 seconds timestamp: {value!r}"
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def wait_until(
    predicate: Callable[[], Any],
    timeout: float = 10.0,
    interval: float = 0.05,
    message: str = "condition not met",
) -> Any:
    deadline = time.monotonic() + timeout
    last_error: BaseException | None = None
    while time.monotonic() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except BaseException as exc:  # noqa: BLE001 - surface last failure on timeout
            last_error = exc
        time.sleep(interval)
    suffix = f" (last error: {last_error!r})" if last_error else ""
    raise AssertionError(f"Timed out after {timeout}s waiting for: {message}{suffix}")


def ffprobe(path: Path | str) -> dict:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def audio_stream(probe: dict) -> dict:
    for stream in probe.get("streams", []):
        if stream.get("codec_type") == "audio":
            return stream
    raise AssertionError(f"no audio stream in probe: {probe}")


def make_tone(
    path: Path,
    seconds: float = 1.0,
    *,
    sample_rate: int = 44100,
    channels: int = 1,
    frequency: int = 440,
    bitrate: str = "96k",
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    codec_args: list[str]
    if suffix == ".wav":
        codec_args = ["-c:a", "pcm_s16le"]
    elif suffix == ".mp3":
        codec_args = ["-c:a", "libmp3lame", "-b:a", bitrate]
    elif suffix == ".flac":
        codec_args = ["-c:a", "flac"]
    elif suffix == ".ogg":
        codec_args = ["-c:a", "libvorbis", "-q:a", "3"]
    elif suffix == ".m4a":
        codec_args = ["-c:a", "aac", "-b:a", "96k"]
    else:
        raise ValueError(f"unsupported tone suffix: {suffix}")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:sample_rate={sample_rate}:duration={seconds}",
            "-ac",
            str(channels),
            *codec_args,
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return path


class AudioGarage:
    """Copies shared synthetic fixtures into per-test workspace dirs."""

    def __init__(self, sources: dict[str, Path], dest_root: Path):
        self.sources = {key: Path(value) for key, value in sources.items()}
        self.dest_root = Path(dest_root)
        self.dest_root.mkdir(parents=True, exist_ok=True)
        self._counter = 0

    def path(self, key: str, name: str | None = None) -> Path:
        source = self.sources[key]
        self._counter += 1
        target_name = name or source.name
        target = self.dest_root / f"{self._counter:02d}-{target_name}"
        shutil.copy2(source, target)
        return target

    def bytes(self, key: str) -> bytes:
        return self.sources[key].read_bytes()


@contextmanager
def running_app(config_dir: Path | str):
    from fastapi.testclient import TestClient

    from netmusic_player.app import create_app

    app = create_app(str(config_dir))
    with TestClient(app) as client:
        yield client, app


def get_session(client) -> dict:
    response = client.get("/api/auth/session")
    assert response.status_code == 200, response.text
    return response.json()


def extra_client(app):
    """A second browser-like client sharing an already-running app."""
    from fastapi.testclient import TestClient

    return TestClient(app)


def set_cookie_header(response, name: str) -> str | None:
    for raw in response.headers.get_list("set-cookie"):
        if raw.startswith(name + "="):
            return raw
    return None


def parse_set_cookie(response, name: str) -> tuple[str, dict[str, str]]:
    raw = set_cookie_header(response, name)
    assert raw is not None, f"no Set-Cookie for {name}: {response.headers.get_list('set-cookie')}"
    parts = [part.strip() for part in raw.split(";")]
    value = parts[0].split("=", 1)[1]
    attrs: dict[str, str] = {}
    for part in parts[1:]:
        key, _, attr_value = part.partition("=")
        attrs[key.lower()] = attr_value
    return value, attrs


def db_connect(app) -> sqlite3.Connection:
    conn = sqlite3.connect(app.state.store.db_path)
    conn.row_factory = sqlite3.Row
    return conn


def data_log_path(app) -> Path:
    return Path(app.state.store.data_dir) / "logs" / "netmusic-player.log"


def log_has_event(text: str, event: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_])event={re.escape(event)}(?![A-Za-z0-9_])", text) is not None


def log_has_field(text: str, key: str, value: str) -> bool:
    raw = re.escape(str(value))
    pattern = rf"(?<![A-Za-z0-9_]){re.escape(key)}=(?:\"{raw}\"|{raw})(?![A-Za-z0-9_])"
    return re.search(pattern, text) is not None


def csrf_token(client) -> str:
    token = client.cookies.get("nm_csrf")
    if not token:
        token = get_session(client)["csrf_token"]
    assert token, "no CSRF token available"
    return token


def csrf_headers(client) -> dict[str, str]:
    return {"X-CSRF-Token": csrf_token(client)}


def setup_admin(client, password: str = ADMIN_PASSWORD) -> dict:
    data = get_session(client)
    response = client.post(
        "/api/auth/setup",
        json={"password": password},
        headers={"X-CSRF-Token": data["csrf_token"]},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["initialized"] is True
    assert payload["authenticated"] is True
    return payload


def login_admin(client, password: str = ADMIN_PASSWORD, remember: bool | None = None):
    data = get_session(client)
    body: dict[str, Any] = {"password": password}
    if remember is not None:
        body["remember"] = remember
    return client.post(
        "/api/auth/login",
        json=body,
        headers={"X-CSRF-Token": data["csrf_token"]},
    )


def api_request(client, method: str, url: str, **kwargs):
    headers = dict(kwargs.pop("headers", None) or {})
    if method.upper() not in ("GET", "HEAD"):
        headers.setdefault("X-CSRF-Token", csrf_token(client))
    return client.request(method, url, headers=headers, **kwargs)


def post(client, url: str, **kwargs):
    return api_request(client, "POST", url, **kwargs)


def put(client, url: str, **kwargs):
    return api_request(client, "PUT", url, **kwargs)


def delete(client, url: str, **kwargs):
    return api_request(client, "DELETE", url, **kwargs)


def get(client, url: str, **kwargs):
    return api_request(client, "GET", url, **kwargs)


def add_track(client, path: Path | str):
    return post(client, "/api/library/add-track", json={"path": str(path)})


def add_track_ok(client, path: Path | str) -> int:
    response = add_track(client, path)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["added"] is True, payload
    return payload["track"]["id"]


def scan_folder(client, path: Path | str):
    return post(client, "/api/library/scan", json={"path": str(path)})


def get_track(client, track_id: int) -> dict:
    response = client.get(f"/api/tracks/{track_id}")
    assert response.status_code == 200, response.text
    return response.json()["track"]


def list_tracks(client) -> tuple[list[dict], dict]:
    response = client.get("/api/tracks")
    assert response.status_code == 200, response.text
    payload = response.json()
    return payload["tracks"], payload["counts"]


def start_job(client, track_ids: list[int], transcode: dict | None = None):
    body: dict[str, Any] = {"track_ids": track_ids}
    if transcode is not None:
        body["transcode"] = transcode
    return post(client, "/api/publish/jobs", json=body)


def get_job(client, job_id: str) -> dict:
    response = client.get(f"/api/publish/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


def wait_job(client, job_id: str, timeout: float = 45.0) -> dict:
    def finished():
        job = get_job(client, job_id)
        return job if job.get("status") in ("completed", "cancelled") else None

    return wait_until(finished, timeout=timeout, interval=0.05, message=f"job {job_id} to finish")


def publish_and_wait(
    client,
    track_ids: list[int],
    transcode: dict | None = None,
    timeout: float = 45.0,
) -> dict:
    response = start_job(client, track_ids, transcode=transcode)
    assert response.status_code == 200, response.text
    job = wait_job(client, response.json()["id"], timeout=timeout)
    return job


def publish_one(client, path: Path | str, transcode: dict | None = None) -> tuple[int, dict]:
    track_id = add_track_ok(client, path)
    job = publish_and_wait(client, [track_id], transcode=transcode)
    item = job["items"][0]
    assert item["status"] == "success", item
    return track_id, job


def withdraw_track(client, track_id: int):
    return post(client, f"/api/tracks/{track_id}/withdraw")


def restore_track(client, track_id: int):
    return post(client, f"/api/tracks/{track_id}/restore")


def delete_archive(client, track_id: int):
    return post(client, f"/api/tracks/{track_id}/delete-archive")


def delete_track(client, track_id: int):
    return delete(client, f"/api/tracks/{track_id}")


def check_sources(client):
    response = post(client, "/api/library/check-sources", json={})
    assert response.status_code == 200, response.text
    return response.json()


def render_print(client, track_ids: list[int]):
    return post(client, "/api/print/render", json={"track_ids": track_ids})


def update_settings(client, payload: dict):
    return put(client, "/api/settings", json=payload)


def read_log_text(config_dir: Path | str) -> str:
    log_path = Path(config_dir).parent  # placeholder replaced below
    return ""


def log_file(config_dir: Path | str) -> Path:
    from netmusic_player.config import ConfigStore

    store = ConfigStore(config_dir)
    return store.data_dir / "logs" / "netmusic-player.log"


def error_code(response) -> str:
    payload = response.json()
    assert "error" in payload, payload
    assert isinstance(payload["error"].get("code"), str), payload
    assert isinstance(payload["error"].get("message"), str), payload
    return payload["error"]["code"]


def set_config_data_dir(config_dir: Path, data_dir: str | Path) -> Path:
    config_path = Path(config_dir) / "config.toml"
    text = config_path.read_text(encoding="utf-8")
    if "[storage]" in text:
        text = re.sub(
            r"(?ms)^\[storage\]\s*.*?(?=^\[|\Z)",
            f'[storage]\ndata_dir = "{data_dir}"\n\n',
            text,
        )
    else:
        text = f'[storage]\ndata_dir = "{data_dir}"\n\n' + text
    config_path.write_text(text, encoding="utf-8")
    return config_path


class LogTailer:
    """Reads the data-dir ops log as it grows."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def text(self) -> str:
        if not self.path.exists():
            return ""
        return self.path.read_text(encoding="utf-8")

    def lines(self) -> list[str]:
        return [line for line in self.text().splitlines() if line.strip()]

    def wait_for(self, needle: str, count: int = 1, timeout: float = 10.0) -> list[str]:
        def check():
            text = self.text()
            return text if text.count(needle) >= count else None

        wait_until(check, timeout=timeout, message=f"log to contain {needle!r} x{count}")
        return self.text()
