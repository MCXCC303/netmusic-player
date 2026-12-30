"""Library state machine: tracks, scanning, source checks, retention and media resolution."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sqlite3
import stat as stat_module
import tempfile
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

from .config import AppConfig, ConfigStore
from .constants import (
    ARCHIVED_DIR_NAME,
    AUDIO_SCAN_EXTS,
    COVER_MIME_TYPES,
    COVERS_DIR_NAME,
    COPYABLE_EXTS,
    MIME_TYPES,
    PREVIEWABLE_EXTS,
    PUBLISHED_DIR_NAME,
    SHORT_HASH_RE,
    TMP_DIR_NAME,
)
from .database import Database
from .logging_setup import log_event
from .metadata import (
    AudioProbe,
    CoverArt,
    ProbeError,
    ProbePermissionError,
    extract_cover,
    normalize_metadata,
    probe_audio,
    read_tags,
    sha256_file,
)
from .printing import PrintResult, render_print as _render_print
from .timeutil import iso, parse_iso, utc_now_iso, utcnow

if TYPE_CHECKING:  # pragma: no cover
    from .publishing import Publisher


_ORPHAN_FILE_RE = re.compile(r"^[0-9a-f]{16}\.[A-Za-z0-9]+$")


class LibraryError(Exception):
    """Domain error mapped to the canonical API error response."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


def _safe_ext(ext: str | None) -> str | None:
    if not ext:
        return None
    cleaned = ext.lower().strip()
    if not cleaned or not cleaned.isalnum():
        return None
    return cleaned


def _valid_short_hash(value: str | None) -> bool:
    return bool(value) and isinstance(value, str) and SHORT_HASH_RE.fullmatch(value) is not None


def published_file_path(config: AppConfig, track: "Track") -> Path | None:
    ext = _safe_ext(track.published_ext)
    if not _valid_short_hash(track.short_hash) or ext is None:
        return None
    return config.data_dir / PUBLISHED_DIR_NAME / f"{track.short_hash}.{ext}"


def archived_file_path(config: AppConfig, track: "Track") -> Path | None:
    ext = _safe_ext(track.published_ext)
    if not _valid_short_hash(track.short_hash) or ext is None:
        return None
    return config.data_dir / ARCHIVED_DIR_NAME / f"{track.short_hash}.{ext}"


def source_is_copyable(track: "Track") -> bool:
    ext = (track.source_ext or "").lower()
    return (
        ext in COPYABLE_EXTS
        and track.source_format == ext
        and track.source_codec == ext
    )


def resolve_cover_path(track: "Track", config: AppConfig) -> Path | None:
    if track.cover_path:
        candidate = Path(track.cover_path)
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
    covers_dir = config.data_dir / COVERS_DIR_NAME
    for ext in ("jpg", "jpeg", "png"):
        candidate = covers_dir / f"{track.source_sha256}.{ext}"
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    try:
        for candidate in sorted(covers_dir.glob(f"{track.source_sha256}.*")):
            if candidate.is_file() and candidate.suffix.lower().lstrip(".") in {
                "jpg",
                "jpeg",
                "png",
            }:
                return candidate
    except OSError:
        pass
    return None


def choose_preview_source(track: "Track", config: AppConfig) -> tuple[Path, str] | None:
    """Pick the admin-preview file per contract precedence."""
    if track.status == "published":
        path = published_file_path(config, track)
        if path is not None:
            try:
                if path.is_file():
                    return path, (_safe_ext(track.published_ext) or "")
            except OSError:
                pass
    elif track.status == "withdrawn":
        path = archived_file_path(config, track)
        if path is not None:
            try:
                if path.is_file():
                    return path, (_safe_ext(track.published_ext) or "")
            except OSError:
                pass
    if not track.source_invalid:
        source_path = Path(track.source_path)
        try:
            if source_path.is_file():
                ext = _safe_ext(track.source_ext) or source_path.suffix.lower().lstrip(".")
                return source_path, (ext or "")
        except OSError:
            pass
    return None


@dataclass
class Track:
    id: int
    source_path: str
    source_sha256: str
    source_size: int | None = None
    source_mtime: float | None = None
    source_ext: str | None = None
    source_format: str | None = None
    source_codec: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    status: str = "unpublished"
    source_invalid: bool = False
    published_sha256: str | None = None
    short_hash: str | None = None
    published_ext: str | None = None
    duration_seconds: int | None = None
    cover_path: str | None = None
    created_at: str = ""
    updated_at: str = ""
    published_at: str | None = None
    withdrawn_at: str | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Track":
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except (TypeError, ValueError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        return cls(
            id=int(row["id"]),
            source_path=row["source_path"],
            source_sha256=row["source_sha256"],
            source_size=row["source_size"],
            source_mtime=row["source_mtime"],
            source_ext=row["source_ext"],
            source_format=row["source_format"],
            source_codec=row["source_codec"],
            metadata=metadata,
            status=row["status"],
            source_invalid=bool(row["source_invalid"]),
            published_sha256=row["published_sha256"],
            short_hash=row["short_hash"],
            published_ext=row["published_ext"],
            duration_seconds=row["duration_seconds"],
            cover_path=row["cover_path"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            published_at=row["published_at"],
            withdrawn_at=row["withdrawn_at"],
        )

    @property
    def publish_mode(self) -> str:
        return "copy" if source_is_copyable(self) else "transcode"

    def to_dict(self, config: AppConfig) -> dict[str, Any]:
        expires_at: str | None = None
        if self.status == "withdrawn" and self.withdrawn_at:
            try:
                expires_at = iso(
                    parse_iso(self.withdrawn_at) + timedelta(days=config.retention.days)
                )
            except ValueError:
                expires_at = None
        cover = resolve_cover_path(self, config)
        has_cover = cover is not None
        preview = choose_preview_source(self, config)
        preview_ext = preview[1] if preview is not None else None
        preview_available = bool(preview is not None and preview_ext in PREVIEWABLE_EXTS)
        public_url = (
            f"{config.public_base_url}/s/{self.short_hash}" if self.short_hash else None
        )
        return {
            "id": self.id,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "source_size": self.source_size,
            "source_mtime": self.source_mtime,
            "source_ext": self.source_ext,
            "source_format": self.source_format,
            "source_codec": self.source_codec,
            "metadata": copy.deepcopy(self.metadata),
            "status": self.status,
            "source_invalid": self.source_invalid,
            "published_sha256": self.published_sha256,
            "short_hash": self.short_hash,
            "published_ext": self.published_ext,
            "duration_seconds": self.duration_seconds,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "published_at": self.published_at,
            "withdrawn_at": self.withdrawn_at,
            "expires_at": expires_at,
            "publish_mode": self.publish_mode,
            "has_cover": has_cover,
            "cover_url": f"/api/tracks/{self.id}/cover" if has_cover else None,
            "preview_available": preview_available,
            "preview_url": f"/api/tracks/{self.id}/audio" if preview_available else None,
            "public_url": public_url,
        }


@dataclass
class PreviewMedia:
    path: Path
    ext: str
    content_type: str


@dataclass
class PublicMedia:
    outcome: str
    path: Path | None = None
    ext: str | None = None
    content_type: str | None = None


@dataclass
class CoverMedia:
    path: Path
    content_type: str


@dataclass
class AddTrackResult:
    added: bool
    duplicate: bool
    track: Track | None
    existing_track_id: int | None
    message: str

    def to_dict(self, config: AppConfig) -> dict[str, Any]:
        return {
            "added": self.added,
            "duplicate": self.duplicate,
            "track": self.track.to_dict(config) if self.track is not None else None,
            "existing_track_id": self.existing_track_id,
            "message": self.message,
        }


@dataclass
class CheckResult:
    checked: int = 0
    skipped_publishing: list[int] = field(default_factory=list)
    recovered_track_ids: list[int] = field(default_factory=list)
    invalidated_track_ids: list[int] = field(default_factory=list)
    removed_track_ids: list[int] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self, config: AppConfig | None = None) -> dict[str, Any]:
        return {
            "checked": self.checked,
            "skipped_publishing": list(self.skipped_publishing),
            "recovered_track_ids": list(self.recovered_track_ids),
            "invalidated_track_ids": list(self.invalidated_track_ids),
            "removed_track_ids": list(self.removed_track_ids),
            "errors": [dict(item) for item in self.errors],
        }


@dataclass
class ScanResult:
    path: str
    scanned_files: int
    added_count: int
    added: list[Track]
    skipped_count: int
    skipped: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    check: CheckResult

    def to_dict(self, config: AppConfig) -> dict[str, Any]:
        return {
            "path": self.path,
            "scanned_files": self.scanned_files,
            "added_count": self.added_count,
            "added": [track.to_dict(config) for track in self.added],
            "skipped_count": self.skipped_count,
            "skipped": [dict(item) for item in self.skipped],
            "errors": [dict(item) for item in self.errors],
            "check": self.check.to_dict(config),
        }


@dataclass
class ArchiveDeleteResult:
    entry_deleted: bool
    track: Track | None

    def to_dict(self, config: AppConfig) -> dict[str, Any]:
        return {
            "entry_deleted": self.entry_deleted,
            "track": self.track.to_dict(config) if self.track is not None else None,
        }


@dataclass
class ExpireResult:
    expired_count: int = 0
    entry_deleted_count: int = 0
    items: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self, config: AppConfig | None = None) -> dict[str, Any]:
        return {
            "expired_count": self.expired_count,
            "entry_deleted_count": self.entry_deleted_count,
            "items": [dict(item) for item in self.items],
        }

    # Mapping-style convenience access (the contract return type is ExpireResult).
    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]

    def __iter__(self):
        return iter(self.to_dict())

    def __len__(self) -> int:
        return 3

    def keys(self):
        return self.to_dict().keys()

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)


class Library:
    """Owns the track state machine and coordinates with the publisher."""

    def __init__(self, store: ConfigStore, db: Database) -> None:
        self.store = store
        self.db = db
        self._state_lock = threading.RLock()
        self._publish_claims: set[int] = set()
        from .publishing import Publisher

        self._publisher = Publisher(self, store)

    @property
    def publisher(self) -> "Publisher":
        return self._publisher

    # ------------------------------------------------------------------ lifecycle
    def startup(self) -> None:
        config = self.store.get()
        self._clean_tmp(config)
        self._reconcile_orphan_files(config)
        self.check_sources()
        self.expire_withdrawn()

    def shutdown(self) -> None:
        self._publisher.shutdown()

    # ------------------------------------------------------------------ helpers
    def _clean_tmp(self, config: AppConfig) -> None:
        tmp_dir = config.data_dir / TMP_DIR_NAME
        try:
            if not tmp_dir.is_dir():
                return
            for entry in tmp_dir.iterdir():
                try:
                    if entry.is_dir() and not entry.is_symlink():
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink(missing_ok=True)
                except OSError:
                    pass
        except OSError:
            pass

    def _reconcile_orphan_files(self, config: AppConfig) -> None:
        """Remove hash-named media files in published/archived not referenced by DB."""
        try:
            conn = self.db.get_connection()
            try:
                rows = conn.execute(
                    "SELECT short_hash, published_ext FROM tracks "
                    "WHERE short_hash IS NOT NULL AND published_ext IS NOT NULL"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            return
        referenced: set[str] = set()
        for row in rows:
            short_hash = row["short_hash"]
            ext = row["published_ext"]
            if isinstance(short_hash, str) and isinstance(ext, str):
                referenced.add(f"{short_hash}.{ext.lower()}")
        for dir_name in (PUBLISHED_DIR_NAME, ARCHIVED_DIR_NAME):
            directory = config.data_dir / dir_name
            try:
                entries = list(directory.iterdir())
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                if _ORPHAN_FILE_RE.match(name) is None:
                    continue
                if name in referenced:
                    continue
                try:
                    if entry.is_dir() and not entry.is_symlink():
                        continue
                    entry.unlink()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    log_event("cleanup_orphan", path=str(entry), error=str(exc))
                    continue
                log_event("cleanup_orphan", path=str(entry))

    def _media_file_exists(self, path: Path | None) -> bool:
        if path is None:
            return False
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return False
        except OSError:
            # Unable to inspect: be conservative and keep the entry record.
            return True
        return stat_module.S_ISREG(st.st_mode)

    def _fetch_track(self, track_id: int) -> Track | None:
        if not isinstance(track_id, int) or isinstance(track_id, bool):
            return None
        conn = self.db.get_connection()
        try:
            row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
            return Track.from_row(row) if row is not None else None
        finally:
            conn.close()

    def _claim_publishing(self, track_id: int) -> bool:
        with self._state_lock:
            if track_id in self._publish_claims:
                return False
            self._publish_claims.add(track_id)
            return True

    def _claim_publishing_many(self, track_ids: Iterable[int]) -> bool:
        ids = list(track_ids)
        with self._state_lock:
            if any(track_id in self._publish_claims for track_id in ids):
                return False
            self._publish_claims.update(ids)
            return True

    def _release_publishing(self, track_id: int) -> None:
        with self._state_lock:
            self._publish_claims.discard(track_id)

    def _release_publishing_many(self, track_ids: Iterable[int]) -> None:
        with self._state_lock:
            self._publish_claims.difference_update(list(track_ids))

    def is_publishing(self, track_id: int) -> bool:
        with self._state_lock:
            return track_id in self._publish_claims

    def _publishing_error(self, track_id: int) -> LibraryError:
        return LibraryError(
            "track_busy",
            "Track is currently being published",
            409,
            details={"track_id": track_id},
        )

    def _save_cover_cache(
        self, config: AppConfig, source_sha256: str, art: CoverArt
    ) -> str | None:
        covers_dir = config.data_dir / COVERS_DIR_NAME
        try:
            covers_dir.mkdir(parents=True, exist_ok=True)
            target = covers_dir / f"{source_sha256}.{art.ext}"
            for other_ext in ("jpg", "jpeg", "png"):
                if other_ext == art.ext:
                    continue
                old = covers_dir / f"{source_sha256}.{other_ext}"
                try:
                    if old.exists():
                        old.unlink()
                except OSError:
                    pass
            fd, tmp_name = tempfile.mkstemp(
                prefix=".cover-", suffix=".tmp", dir=covers_dir
            )
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(art.data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, target)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            return str(target)
        except Exception:  # noqa: BLE001 - cover cache failures are silent
            return None

    def _delete_cover_cache(self, config: AppConfig, track: Track) -> None:
        covers_dir = config.data_dir / COVERS_DIR_NAME
        candidates: set[Path] = set()
        if track.cover_path:
            candidates.add(Path(track.cover_path))
        for ext in ("jpg", "jpeg", "png"):
            candidates.add(covers_dir / f"{track.source_sha256}.{ext}")
        try:
            for path in covers_dir.glob(f"{track.source_sha256}.*"):
                candidates.add(path)
        except OSError:
            pass
        for path in candidates:
            try:
                if path.is_file():
                    path.unlink()
            except OSError:
                pass

    def _find_by_sha(self, source_sha256: str) -> Track | None:
        conn = self.db.get_connection()
        try:
            row = conn.execute(
                "SELECT * FROM tracks WHERE source_sha256 = ?", (source_sha256,)
            ).fetchone()
            return Track.from_row(row) if row is not None else None
        finally:
            conn.close()

    def _normalize_input_path(self, path: Any) -> Path:
        if not isinstance(path, str) or not path.strip():
            raise LibraryError("invalid_path", "Path must be a non-empty string", 400)
        if "\x00" in path:
            raise LibraryError("invalid_path", "Path contains a NUL byte", 400)
        try:
            expanded = Path(path).expanduser()
        except (RuntimeError, OSError) as exc:
            raise LibraryError("invalid_path", f"Cannot resolve path: {exc}", 400) from exc
        if not expanded.is_absolute():
            raise LibraryError(
                "invalid_path", "Path must be absolute or start with ~", 400
            )
        try:
            return Path(os.path.abspath(str(expanded)))
        except (OSError, ValueError):
            return expanded

    def _stat_path(self, path: Path) -> os.stat_result:
        try:
            return os.stat(path)
        except FileNotFoundError as exc:
            raise LibraryError("path_not_found", f"Path not found: {path}", 404) from exc
        except PermissionError as exc:
            raise LibraryError(
                "permission_denied", f"Permission denied: {path}", 403
            ) from exc
        except OSError as exc:
            raise LibraryError("file_error", f"Cannot access path: {exc}", 500) from exc

    def _file_op_error(self, action: str, exc: OSError) -> LibraryError:
        if isinstance(exc, PermissionError):
            return LibraryError("permission_denied", f"{action}: {exc}", 403)
        return LibraryError("file_error", f"{action}: {exc}", 500)

    # ------------------------------------------------------------------ queries
    def list_tracks(self) -> list[Track]:
        conn = self.db.get_connection()
        try:
            rows = conn.execute("SELECT * FROM tracks ORDER BY id ASC").fetchall()
            return [Track.from_row(row) for row in rows]
        finally:
            conn.close()

    def get_track(self, track_id: int) -> Track:
        track = self._fetch_track(track_id)
        if track is None:
            raise LibraryError("track_not_found", f"Track {track_id} not found", 404)
        return track

    # ------------------------------------------------------------------ add / scan
    def _create_track(
        self,
        config: AppConfig,
        source_path: Path,
        ext: str,
        probe: AudioProbe,
        digest: str,
        st: os.stat_result,
    ) -> AddTrackResult:
        try:
            tags = read_tags(source_path)
        except Exception:  # noqa: BLE001 - tags are best-effort
            tags = {}
        metadata_dict = normalize_metadata(tags, probe)
        cover_art = extract_cover(source_path)
        cover_path = (
            self._save_cover_cache(config, digest, cover_art) if cover_art else None
        )
        duration_seconds = metadata_dict.get("duration_seconds")
        if not isinstance(duration_seconds, int) or isinstance(duration_seconds, bool):
            duration_seconds = None
        now = utc_now_iso()
        metadata_json = json.dumps(metadata_dict, ensure_ascii=False)
        with self._state_lock:
            conn = self.db.get_connection()
            try:
                try:
                    cur = conn.execute(
                        """
                        INSERT INTO tracks (
                            source_path, source_sha256, source_size, source_mtime,
                            source_ext, source_format, source_codec, metadata_json,
                            status, source_invalid, duration_seconds, cover_path,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unpublished', 0, ?, ?, ?, ?)
                        """,
                        (
                            str(source_path),
                            digest,
                            int(st.st_size),
                            float(st.st_mtime),
                            ext,
                            probe.format,
                            probe.codec,
                            metadata_json,
                            duration_seconds,
                            cover_path,
                            now,
                            now,
                        ),
                    )
                    track_id = int(cur.lastrowid)
                    conn.commit()
                except sqlite3.IntegrityError:
                    conn.rollback()
                    row = conn.execute(
                        "SELECT id FROM tracks WHERE source_sha256 = ?", (digest,)
                    ).fetchone()
                    existing_id = int(row["id"]) if row is not None else None
                    return AddTrackResult(
                        added=False,
                        duplicate=True,
                        track=None,
                        existing_track_id=existing_id,
                        message="Track already exists for this source content",
                    )
                except sqlite3.Error as exc:
                    conn.rollback()
                    raise LibraryError(
                        "file_error", f"Cannot save track entry: {exc}", 500
                    ) from exc
                row = conn.execute(
                    "SELECT * FROM tracks WHERE id = ?", (track_id,)
                ).fetchone()
                track = Track.from_row(row)
            finally:
                conn.close()
        log_event(
            "track_add",
            track_id=track.id,
            source_path=track.source_path,
            source_sha256=track.source_sha256,
        )
        return AddTrackResult(
            added=True,
            duplicate=False,
            track=track,
            existing_track_id=None,
            message="Track added",
        )

    def add_track_by_path(self, path: str) -> AddTrackResult:
        config = self.store.get()
        source_path = self._normalize_input_path(path)
        st = self._stat_path(source_path)
        if stat_module.S_ISDIR(st.st_mode):
            raise LibraryError(
                "invalid_path", f"Path is a directory, not a file: {source_path}", 400
            )
        if not stat_module.S_ISREG(st.st_mode):
            raise LibraryError(
                "not_audio_file", f"Path is not a regular file: {source_path}", 400
            )
        ext = source_path.suffix.lower().lstrip(".")
        if ext not in AUDIO_SCAN_EXTS:
            raise LibraryError(
                "not_audio_file",
                f"Unsupported audio file extension: {source_path.suffix or '(none)'}",
                400,
            )
        try:
            probe = probe_audio(source_path)
        except ProbePermissionError as exc:
            raise LibraryError(
                "permission_denied", f"Permission denied reading source: {exc}", 403
            ) from exc
        except ProbeError as exc:
            raise LibraryError(
                "not_audio_file", f"Not a readable audio file: {exc}", 400
            ) from exc
        try:
            digest, _ = sha256_file(source_path)
            st = os.stat(source_path)
        except PermissionError as exc:
            raise LibraryError(
                "permission_denied", f"Permission denied reading source: {source_path}", 403
            ) from exc
        except OSError as exc:
            raise LibraryError(
                "file_error", f"Failed to read source file: {exc}", 500
            ) from exc
        existing = self._find_by_sha(digest)
        if existing is not None:
            return AddTrackResult(
                added=False,
                duplicate=True,
                track=None,
                existing_track_id=existing.id,
                message="Track already exists for this source content",
            )
        return self._create_track(config, source_path, ext, probe, digest, st)

    def scan_folder(self, path: str) -> ScanResult:
        config = self.store.get()
        root = self._normalize_input_path(path)
        st = self._stat_path(root)
        if not stat_module.S_ISDIR(st.st_mode):
            raise LibraryError(
                "not_a_directory", f"Path is not a directory: {root}", 400
            )
        try:
            with os.scandir(root) as iterator:
                next(iterator, None)
        except PermissionError as exc:
            raise LibraryError(
                "permission_denied", f"Permission denied: {root}", 403
            ) from exc
        except OSError as exc:
            raise LibraryError(
                "file_error", f"Cannot read directory: {exc}", 500
            ) from exc

        check_result = self.check_sources()
        scan = ScanResult(
            path=str(root),
            scanned_files=0,
            added_count=0,
            added=[],
            skipped_count=0,
            skipped=[],
            errors=[],
            check=check_result,
        )

        def on_error(exc: OSError) -> None:
            err_path = getattr(exc, "filename", None) or str(root)
            scan.errors.append({"path": str(err_path), "message": str(exc)})

        candidates: list[Path] = []
        try:
            for dirpath, dirnames, filenames in os.walk(
                root, topdown=True, onerror=on_error, followlinks=False
            ):
                for name in filenames:
                    candidates.append(Path(dirpath) / name)
        except OSError as exc:
            scan.errors.append({"path": str(root), "message": str(exc)})

        for file_path in candidates:
            try:
                fstat = os.stat(file_path)
            except OSError as exc:
                scan.scanned_files += 1
                scan.skipped_count += 1
                message = f"Cannot stat file: {exc}"
                scan.skipped.append(
                    {
                        "path": str(file_path),
                        "reason": "error",
                        "existing_track_id": None,
                        "message": message,
                    }
                )
                scan.errors.append({"path": str(file_path), "message": message})
                continue
            if not stat_module.S_ISREG(fstat.st_mode):
                continue
            scan.scanned_files += 1
            ext = file_path.suffix.lower().lstrip(".")
            if ext not in AUDIO_SCAN_EXTS:
                scan.skipped_count += 1
                scan.skipped.append(
                    {
                        "path": str(file_path),
                        "reason": "unsupported",
                        "existing_track_id": None,
                        "message": f"Unsupported file extension: {file_path.suffix or '(none)'}",
                    }
                )
                continue
            try:
                probe = probe_audio(file_path)
            except ProbePermissionError as exc:
                message = f"Permission denied: {exc}"
                scan.skipped_count += 1
                scan.skipped.append(
                    {
                        "path": str(file_path),
                        "reason": "error",
                        "existing_track_id": None,
                        "message": message,
                    }
                )
                scan.errors.append({"path": str(file_path), "message": message})
                continue
            except ProbeError as exc:
                message = f"Not a readable audio file: {exc}"
                scan.skipped_count += 1
                scan.skipped.append(
                    {
                        "path": str(file_path),
                        "reason": "error",
                        "existing_track_id": None,
                        "message": message,
                    }
                )
                scan.errors.append({"path": str(file_path), "message": message})
                continue
            try:
                digest, _ = sha256_file(file_path)
                fstat = os.stat(file_path)
            except OSError as exc:
                message = f"Cannot read file: {exc}"
                scan.skipped_count += 1
                scan.skipped.append(
                    {
                        "path": str(file_path),
                        "reason": "error",
                        "existing_track_id": None,
                        "message": message,
                    }
                )
                scan.errors.append({"path": str(file_path), "message": message})
                continue
            existing = self._find_by_sha(digest)
            if existing is not None:
                scan.skipped_count += 1
                scan.skipped.append(
                    {
                        "path": str(file_path),
                        "reason": "duplicate",
                        "existing_track_id": existing.id,
                        "message": "Track already exists for this source content",
                    }
                )
                continue
            try:
                result = self._create_track(config, file_path, ext, probe, digest, fstat)
            except LibraryError as exc:
                scan.skipped_count += 1
                scan.skipped.append(
                    {
                        "path": str(file_path),
                        "reason": "error",
                        "existing_track_id": None,
                        "message": exc.message,
                    }
                )
                scan.errors.append({"path": str(file_path), "message": exc.message})
                continue
            except Exception as exc:  # noqa: BLE001
                scan.skipped_count += 1
                scan.skipped.append(
                    {
                        "path": str(file_path),
                        "reason": "error",
                        "existing_track_id": None,
                        "message": str(exc),
                    }
                )
                scan.errors.append({"path": str(file_path), "message": str(exc)})
                continue
            if result.added and result.track is not None:
                scan.added.append(result.track)
                scan.added_count += 1
            elif result.duplicate:
                scan.skipped_count += 1
                scan.skipped.append(
                    {
                        "path": str(file_path),
                        "reason": "duplicate",
                        "existing_track_id": result.existing_track_id,
                        "message": result.message,
                    }
                )
        log_event(
            "scan",
            path=str(root),
            scanned_files=scan.scanned_files,
            added_count=scan.added_count,
            skipped_count=scan.skipped_count,
            error_count=len(scan.errors),
        )
        return scan

    # ------------------------------------------------------------------ source check
    def _inspect_source(self, path: str) -> tuple[str, str | None, str | None]:
        """Classify a source path as ok, missing or unreadable.

        Returns (`ok`, digest, None), (`missing`, None, None) or
        (`unreadable`, None, error_message). Missing/non-regular paths and
        hash mismatches are invalid; unreadable paths must keep entry state
        unchanged while reporting the read error.
        """
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return "missing", None, None
        except OSError as exc:
            return "unreadable", None, f"Cannot access source file: {exc}"
        if not stat_module.S_ISREG(st.st_mode):
            return "missing", None, None
        try:
            digest, _ = sha256_file(path)
        except FileNotFoundError:
            return "missing", None, None
        except OSError as exc:
            return "unreadable", None, f"Cannot read source file: {exc}"
        return "ok", digest, None

    def check_sources(self) -> CheckResult:
        config = self.store.get()
        result = CheckResult()
        with self._state_lock:
            claimed_snapshot = set(self._publish_claims)
            conn = self.db.get_connection()
            try:
                rows = conn.execute("SELECT * FROM tracks ORDER BY id ASC").fetchall()
            finally:
                conn.close()
        tracks = [Track.from_row(row) for row in rows]
        path_cache: dict[str, tuple[str, str | None, str | None]] = {}
        reported_error_paths: set[str] = set()

        for track in tracks:
            if track.id in claimed_snapshot:
                result.skipped_publishing.append(track.id)
                continue
            with self._state_lock:
                if track.id in self._publish_claims:
                    if track.id not in result.skipped_publishing:
                        result.skipped_publishing.append(track.id)
                    continue
            path = track.source_path
            if path not in path_cache:
                path_cache[path] = self._inspect_source(path)
            kind, digest, error = path_cache[path]
            if error is not None and path not in reported_error_paths:
                reported_error_paths.add(path)
                result.errors.append(
                    {"track_id": None, "path": path, "message": error}
                )
            unreadable = kind == "unreadable"
            valid = kind == "ok" and digest == track.source_sha256
            now = utc_now_iso()
            delete_cover = False
            delete_reason = "source_invalid"
            with self._state_lock:
                if track.id in self._publish_claims:
                    if track.id not in result.skipped_publishing:
                        result.skipped_publishing.append(track.id)
                    continue
                conn = self.db.get_connection()
                try:
                    row = conn.execute(
                        "SELECT * FROM tracks WHERE id = ?", (track.id,)
                    ).fetchone()
                    if row is None:
                        continue
                    current = Track.from_row(row)
                    result.checked += 1
                    if unreadable:
                        # Source exists but cannot be read/hashed: keep state
                        # unchanged and rely on the recorded error.
                        continue
                    if valid:
                        if current.source_invalid:
                            with conn:
                                conn.execute(
                                    "UPDATE tracks SET source_invalid = 0, updated_at = ? WHERE id = ?",
                                    (now, track.id),
                                )
                            result.recovered_track_ids.append(track.id)
                    elif current.status == "unpublished":
                        with conn:
                            conn.execute(
                                "DELETE FROM tracks WHERE id = ?", (track.id,)
                            )
                        delete_cover = True
                        delete_reason = "source_invalid"
                        result.removed_track_ids.append(track.id)
                    else:
                        if current.status == "published":
                            media_path = published_file_path(config, current)
                        else:
                            media_path = archived_file_path(config, current)
                        if not self._media_file_exists(media_path):
                            with conn:
                                conn.execute(
                                    "DELETE FROM tracks WHERE id = ?", (track.id,)
                                )
                            delete_cover = True
                            delete_reason = "orphan"
                            result.removed_track_ids.append(track.id)
                        elif not current.source_invalid:
                            with conn:
                                conn.execute(
                                    "UPDATE tracks SET source_invalid = 1, updated_at = ? WHERE id = ?",
                                    (now, track.id),
                                )
                            result.invalidated_track_ids.append(track.id)
                    if delete_cover:
                        self._delete_cover_cache(config, current)
                        log_event(
                            "track_delete", track_id=track.id, reason=delete_reason
                        )
                finally:
                    conn.close()
        log_event(
            "source_check",
            checked=result.checked,
            skipped_publishing=len(result.skipped_publishing),
            recovered=len(result.recovered_track_ids),
            invalidated=len(result.invalidated_track_ids),
            removed=len(result.removed_track_ids),
            error_count=len(result.errors),
        )
        return result

    # ------------------------------------------------------------------ state transitions
    def withdraw(self, track_id: int) -> Track:
        config = self.store.get()
        updated: Track
        with self._state_lock:
            if track_id in self._publish_claims:
                raise self._publishing_error(track_id)
            conn = self.db.get_connection()
            try:
                row = conn.execute(
                    "SELECT * FROM tracks WHERE id = ?", (track_id,)
                ).fetchone()
                if row is None:
                    raise LibraryError(
                        "track_not_found", f"Track {track_id} not found", 404
                    )
                track = Track.from_row(row)
                if track.status != "published":
                    raise LibraryError(
                        "invalid_state",
                        f"Cannot withdraw track in status '{track.status}'",
                        409,
                        details={"status": track.status},
                    )
                published_path = published_file_path(config, track)
                archived_path = archived_file_path(config, track)
                if published_path is None or archived_path is None:
                    raise LibraryError(
                        "invalid_state", "Track is missing publication metadata", 409
                    )
                try:
                    if not published_path.is_file():
                        raise LibraryError(
                            "file_error", "Published file is missing", 500
                        )
                except OSError as exc:
                    raise self._file_op_error("Cannot access published file", exc) from exc
                try:
                    if archived_path.exists():
                        raise LibraryError(
                            "file_conflict", "Archive file already exists", 409
                        )
                    archived_path.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(published_path, archived_path)
                except LibraryError:
                    raise
                except OSError as exc:
                    raise self._file_op_error(
                        "Cannot move published file to archive", exc
                    ) from exc
                now = utc_now_iso()
                try:
                    with conn:
                        conn.execute(
                            "UPDATE tracks SET status = 'withdrawn', withdrawn_at = ?, updated_at = ? WHERE id = ?",
                            (now, now, track_id),
                        )
                except sqlite3.Error as exc:
                    try:
                        os.replace(archived_path, published_path)
                    except OSError:
                        pass
                    raise LibraryError(
                        "file_error", f"Database update failed: {exc}", 500
                    ) from exc
                row = conn.execute(
                    "SELECT * FROM tracks WHERE id = ?", (track_id,)
                ).fetchone()
                updated = Track.from_row(row)
            finally:
                conn.close()
        log_event("withdraw", track_id=track_id, short_hash=updated.short_hash)
        return updated

    def restore(self, track_id: int) -> Track:
        config = self.store.get()
        updated: Track
        with self._state_lock:
            if track_id in self._publish_claims:
                raise self._publishing_error(track_id)
            conn = self.db.get_connection()
            try:
                row = conn.execute(
                    "SELECT * FROM tracks WHERE id = ?", (track_id,)
                ).fetchone()
                if row is None:
                    raise LibraryError(
                        "track_not_found", f"Track {track_id} not found", 404
                    )
                track = Track.from_row(row)
                if track.status != "withdrawn":
                    raise LibraryError(
                        "invalid_state",
                        f"Cannot restore track in status '{track.status}'",
                        409,
                        details={"status": track.status},
                    )
                published_path = published_file_path(config, track)
                archived_path = archived_file_path(config, track)
                if published_path is None or archived_path is None:
                    raise LibraryError(
                        "invalid_state", "Track is missing publication metadata", 409
                    )
                try:
                    if not archived_path.is_file():
                        raise LibraryError("file_error", "Archived file is missing", 500)
                except OSError as exc:
                    raise self._file_op_error("Cannot access archived file", exc) from exc
                try:
                    if published_path.exists():
                        raise LibraryError(
                            "file_conflict", "Published file already exists", 409
                        )
                    published_path.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(archived_path, published_path)
                except LibraryError:
                    raise
                except OSError as exc:
                    raise self._file_op_error(
                        "Cannot move archived file back to published", exc
                    ) from exc
                now = utc_now_iso()
                published_at = track.published_at or now
                try:
                    with conn:
                        conn.execute(
                            "UPDATE tracks SET status = 'published', withdrawn_at = NULL, published_at = ?, updated_at = ? WHERE id = ?",
                            (published_at, now, track_id),
                        )
                except sqlite3.Error as exc:
                    try:
                        os.replace(published_path, archived_path)
                    except OSError:
                        pass
                    raise LibraryError(
                        "file_error", f"Database update failed: {exc}", 500
                    ) from exc
                row = conn.execute(
                    "SELECT * FROM tracks WHERE id = ?", (track_id,)
                ).fetchone()
                updated = Track.from_row(row)
            finally:
                conn.close()
        log_event("restore", track_id=track_id, short_hash=updated.short_hash)
        return updated

    def delete_archive(self, track_id: int) -> ArchiveDeleteResult:
        config = self.store.get()
        with self._state_lock:
            if track_id in self._publish_claims:
                raise self._publishing_error(track_id)
            conn = self.db.get_connection()
            try:
                row = conn.execute(
                    "SELECT * FROM tracks WHERE id = ?", (track_id,)
                ).fetchone()
                if row is None:
                    raise LibraryError(
                        "track_not_found", f"Track {track_id} not found", 404
                    )
                track = Track.from_row(row)
                if track.status != "withdrawn":
                    raise LibraryError(
                        "invalid_state",
                        f"Cannot delete archive for track in status '{track.status}'",
                        409,
                        details={"status": track.status},
                    )
                archived_path = archived_file_path(config, track)
                if archived_path is not None:
                    try:
                        archived_path.unlink(missing_ok=True)
                    except OSError as exc:
                        raise self._file_op_error(
                            "Cannot delete archived file", exc
                        ) from exc
                now = utc_now_iso()
                entry_deleted = False
                updated_track: Track | None
                if track.source_invalid:
                    try:
                        with conn:
                            conn.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
                    except sqlite3.Error as exc:
                        raise LibraryError(
                            "file_error", f"Database update failed: {exc}", 500
                        ) from exc
                    self._delete_cover_cache(config, track)
                    entry_deleted = True
                    updated_track = None
                else:
                    metadata = track.metadata if isinstance(track.metadata, dict) else {}
                    source_duration = metadata.get("duration_seconds")
                    if not isinstance(source_duration, int) or isinstance(
                        source_duration, bool
                    ):
                        source_duration = track.duration_seconds
                    try:
                        with conn:
                            conn.execute(
                                """
                                UPDATE tracks SET
                                    status = 'unpublished',
                                    published_sha256 = NULL,
                                    short_hash = NULL,
                                    published_ext = NULL,
                                    duration_seconds = ?,
                                    published_at = NULL,
                                    withdrawn_at = NULL,
                                    updated_at = ?
                                WHERE id = ?
                                """,
                                (source_duration, now, track_id),
                            )
                    except sqlite3.Error as exc:
                        raise LibraryError(
                            "file_error", f"Database update failed: {exc}", 500
                        ) from exc
                    row = conn.execute(
                        "SELECT * FROM tracks WHERE id = ?", (track_id,)
                    ).fetchone()
                    updated_track = Track.from_row(row)
            finally:
                conn.close()
        log_event(
            "archive_delete",
            track_id=track_id,
            reason="manual",
            entry_deleted=entry_deleted,
        )
        if entry_deleted:
            log_event(
                "track_delete", track_id=track_id, reason="archive_delete_source_invalid"
            )
        return ArchiveDeleteResult(entry_deleted=entry_deleted, track=updated_track)

    def delete_track(self, track_id: int) -> None:
        config = self.store.get()
        with self._state_lock:
            if track_id in self._publish_claims:
                raise self._publishing_error(track_id)
            conn = self.db.get_connection()
            try:
                row = conn.execute(
                    "SELECT * FROM tracks WHERE id = ?", (track_id,)
                ).fetchone()
                if row is None:
                    raise LibraryError(
                        "track_not_found", f"Track {track_id} not found", 404
                    )
                track = Track.from_row(row)
                if track.status == "published":
                    file_path = published_file_path(config, track)
                elif track.status == "withdrawn":
                    file_path = archived_file_path(config, track)
                else:
                    file_path = None
                if file_path is not None:
                    try:
                        file_path.unlink(missing_ok=True)
                    except OSError as exc:
                        raise self._file_op_error(
                            "Cannot delete published/archived file", exc
                        ) from exc
                try:
                    with conn:
                        conn.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
                except sqlite3.Error as exc:
                    raise LibraryError(
                        "file_error", f"Database update failed: {exc}", 500
                    ) from exc
                self._delete_cover_cache(config, track)
            finally:
                conn.close()
        log_event(
            "track_delete",
            track_id=track_id,
            status=track.status,
            short_hash=track.short_hash,
        )

    def _is_expired(self, track: Track, config: AppConfig, now: datetime) -> bool:
        if track.status != "withdrawn" or not track.withdrawn_at:
            return False
        try:
            withdrawn_at = parse_iso(track.withdrawn_at)
        except ValueError:
            return False
        return withdrawn_at + timedelta(days=config.retention.days) <= now

    def expire_withdrawn(self, now: datetime | None = None) -> ExpireResult:
        config = self.store.get()
        current = now or utcnow()
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        else:
            current = current.astimezone(timezone.utc)
        result = ExpireResult()
        with self._state_lock:
            conn = self.db.get_connection()
            try:
                rows = conn.execute(
                    "SELECT * FROM tracks WHERE status = 'withdrawn' ORDER BY id ASC"
                ).fetchall()
            finally:
                conn.close()
        candidates = [
            Track.from_row(row)
            for row in rows
            if row["withdrawn_at"] is not None
        ]
        for track in candidates:
            if not self._is_expired(track, config, current):
                continue
            with self._state_lock:
                if track.id in self._publish_claims:
                    continue
            kind, digest, _error = self._inspect_source(track.source_path)
            if kind == "unreadable":
                # Cannot verify the source: skip expiry for this sweep.
                continue
            source_valid = kind == "ok" and digest == track.source_sha256
            with self._state_lock:
                if track.id in self._publish_claims:
                    continue
                conn = self.db.get_connection()
                try:
                    row = conn.execute(
                        "SELECT * FROM tracks WHERE id = ?", (track.id,)
                    ).fetchone()
                    if row is None:
                        continue
                    current_track = Track.from_row(row)
                    if not self._is_expired(current_track, config, current):
                        continue
                    archived_path = archived_file_path(config, current_track)
                    if archived_path is not None:
                        try:
                            archived_path.unlink(missing_ok=True)
                        except OSError:
                            log_event(
                                "archive_delete",
                                track_id=track.id,
                                reason="expiry",
                                error="cannot delete archived file",
                            )
                            continue
                    now_iso = utc_now_iso()
                    entry_deleted = False
                    try:
                        if not source_valid:
                            with conn:
                                conn.execute(
                                    "DELETE FROM tracks WHERE id = ?", (track.id,)
                                )
                            self._delete_cover_cache(config, current_track)
                            entry_deleted = True
                        else:
                            metadata = (
                                current_track.metadata
                                if isinstance(current_track.metadata, dict)
                                else {}
                            )
                            source_duration = metadata.get("duration_seconds")
                            if not isinstance(source_duration, int) or isinstance(
                                source_duration, bool
                            ):
                                source_duration = current_track.duration_seconds
                            with conn:
                                conn.execute(
                                    """
                                    UPDATE tracks SET
                                        status = 'unpublished',
                                        source_invalid = 0,
                                        published_sha256 = NULL,
                                        short_hash = NULL,
                                        published_ext = NULL,
                                        duration_seconds = ?,
                                        published_at = NULL,
                                        withdrawn_at = NULL,
                                        updated_at = ?
                                    WHERE id = ?
                                    """,
                                    (source_duration, now_iso, track.id),
                                )
                    except sqlite3.Error as exc:
                        raise LibraryError(
                            "file_error", f"Database update failed: {exc}", 500
                        ) from exc
                    result.expired_count += 1
                    if entry_deleted:
                        result.entry_deleted_count += 1
                    result.items.append(
                        {"track_id": track.id, "entry_deleted": entry_deleted}
                    )
                    log_event(
                        "archive_delete",
                        track_id=track.id,
                        reason="expiry",
                        entry_deleted=entry_deleted,
                    )
                    if entry_deleted:
                        log_event(
                            "track_delete",
                            track_id=track.id,
                            reason="expiry_source_invalid",
                        )
                finally:
                    conn.close()
        return result

    # ------------------------------------------------------------------ printing
    def render_print(self, track_ids: list[int]) -> PrintResult:
        return _render_print(self, track_ids)

    # ------------------------------------------------------------------ media
    def resolve_public(self, short_hash: str) -> PublicMedia:
        config = self.store.get()
        if not isinstance(short_hash, str) or SHORT_HASH_RE.fullmatch(short_hash) is None:
            return PublicMedia(outcome="not_found")
        conn = self.db.get_connection()
        try:
            row = conn.execute(
                "SELECT * FROM tracks WHERE short_hash = ?", (short_hash,)
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return PublicMedia(outcome="not_found")
        track = Track.from_row(row)
        if track.status == "published":
            path = published_file_path(config, track)
            if path is not None:
                try:
                    if path.is_file():
                        ext = _safe_ext(track.published_ext) or ""
                        return PublicMedia(
                            outcome="playable",
                            path=path,
                            ext=ext,
                            content_type=MIME_TYPES.get(ext, "application/octet-stream"),
                        )
                except OSError:
                    pass
            return PublicMedia(outcome="not_found")
        if track.status == "withdrawn":
            path = archived_file_path(config, track)
            if path is not None:
                try:
                    if path.is_file():
                        return PublicMedia(outcome="withdrawn")
                except OSError:
                    pass
            return PublicMedia(outcome="not_found")
        return PublicMedia(outcome="not_found")

    def get_preview_media(self, track_id: int) -> PreviewMedia:
        config = self.store.get()
        track = self.get_track(track_id)
        chosen = choose_preview_source(track, config)
        if chosen is None:
            raise LibraryError(
                "media_not_found", "No preview media is available for this track", 404
            )
        path, ext = chosen
        if ext not in PREVIEWABLE_EXTS:
            raise LibraryError(
                "preview_unsupported",
                f"Preview is not supported for '.{ext}' files",
                415,
                details={"ext": ext},
            )
        return PreviewMedia(
            path=path,
            ext=ext,
            content_type=MIME_TYPES.get(ext, "application/octet-stream"),
        )

    def get_cover(self, track_id: int) -> CoverMedia:
        config = self.store.get()
        track = self.get_track(track_id)
        path = resolve_cover_path(track, config)
        if path is None:
            raise LibraryError("cover_not_found", "Track has no cover art", 404)
        ext = path.suffix.lower().lstrip(".")
        content_type = COVER_MIME_TYPES.get(
            ext, MIME_TYPES.get(ext, "application/octet-stream")
        )
        return CoverMedia(path=path, content_type=content_type)

    # ------------------------------------------------------------------ publish helpers
    def _remove_unpublished_invalid(self, track_id: int) -> bool:
        config = self.store.get()
        with self._state_lock:
            conn = self.db.get_connection()
            try:
                row = conn.execute(
                    "SELECT * FROM tracks WHERE id = ?", (track_id,)
                ).fetchone()
                if row is None:
                    return False
                track = Track.from_row(row)
                if track.status != "unpublished":
                    return False
                try:
                    with conn:
                        conn.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
                except sqlite3.Error:
                    return False
                self._delete_cover_cache(config, track)
            finally:
                conn.close()
        log_event("track_delete", track_id=track_id, reason="source_invalid")
        return True


__all__ = [
    "AddTrackResult",
    "ArchiveDeleteResult",
    "CheckResult",
    "CoverMedia",
    "ExpireResult",
    "Library",
    "LibraryError",
    "PreviewMedia",
    "PublicMedia",
    "ScanResult",
    "Track",
    "choose_preview_source",
    "published_file_path",
    "archived_file_path",
    "resolve_cover_path",
    "source_is_copyable",
]
