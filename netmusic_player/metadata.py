"""Audio probing (ffprobe), tag/cover reading (mutagen) and streaming file helpers."""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import math
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import mutagen
from mutagen._vorbis import VCommentDict
from mutagen.apev2 import APEv2
from mutagen.asf import ASFTags
from mutagen.flac import Picture
from mutagen.id3 import ID3
from mutagen.mp4 import MP4Cover, MP4Tags

from .constants import FFMPEG_BIN, FFPROBE_BIN

ProgressCallback = Callable[[int, int], None]

_CHUNK_SIZE = 1024 * 1024


class MetadataError(Exception):
    """Base error for probing/metadata failures."""


class ProbeError(MetadataError):
    """Raised when ffprobe cannot read a usable audio stream."""


class ProbePermissionError(ProbeError):
    """Raised when an audio file exists but cannot be read due to permissions."""


class OperationCancelled(Exception):
    """Raised by streaming helpers when the caller's cancel event is set."""


@dataclass(frozen=True)
class AudioProbe:
    format: str
    codec: str
    duration: float | None
    bit_rate: int | None
    sample_rate: int | None
    channels: int | None


@dataclass(frozen=True)
class CoverArt:
    data: bytes
    ext: str
    mime: str


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(result) or math.isinf(result) or result < 0:
        return None
    return result


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _check_cancel(cancel_event: Any) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled()


def probe_audio(path: str | Path, *, timeout: float = 30.0) -> AudioProbe:
    """Probe an audio file with ffprobe; requires at least one audio stream."""
    target = str(path)
    try:
        with open(target, "rb"):
            pass
    except PermissionError as exc:
        raise ProbePermissionError(f"Permission denied: {target}") from exc
    except FileNotFoundError as exc:
        raise ProbeError(f"File not found: {target}") from exc
    except IsADirectoryError as exc:
        raise ProbeError(f"Not a file: {target}") from exc
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM):
            raise ProbePermissionError(f"Permission denied: {target}") from exc
        raise ProbeError(f"Cannot read audio file: {exc}") from exc
    cmd = [
        FFPROBE_BIN,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        target,
    ]
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ProbeError(f"{FFPROBE_BIN} is not available") from exc
    except subprocess.TimeoutExpired as exc:
        raise ProbeError("ffprobe timed out") from exc
    except OSError as exc:
        raise ProbeError(f"ffprobe failed: {exc}") from exc
    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        tail = stderr[-500:]
        lowered = stderr.lower()
        if "permission denied" in lowered or "operation not permitted" in lowered:
            raise ProbePermissionError(tail or "Permission denied")
        raise ProbeError(tail or f"ffprobe exited with status {completed.returncode}")
    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise ProbeError(f"ffprobe returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ProbeError("ffprobe returned an unexpected payload")
    streams = payload.get("streams") or []
    audio_stream = None
    if isinstance(streams, list):
        for stream in streams:
            if isinstance(stream, dict) and stream.get("codec_type") == "audio":
                audio_stream = stream
                break
    if audio_stream is None:
        raise ProbeError("no audio stream found")
    format_info = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    duration = _to_float(format_info.get("duration"))
    if duration is None:
        duration = _to_float(audio_stream.get("duration"))
    bit_rate = _to_int(format_info.get("bit_rate"))
    if bit_rate is None:
        bit_rate = _to_int(audio_stream.get("bit_rate"))
    fmt_name = format_info.get("format_name")
    fmt = str(fmt_name).strip() if fmt_name else ""
    codec_name = audio_stream.get("codec_name")
    codec = str(codec_name).strip() if codec_name else ""
    return AudioProbe(
        format=fmt,
        codec=codec,
        duration=duration,
        bit_rate=bit_rate,
        sample_rate=_to_int(audio_stream.get("sample_rate")),
        channels=_to_int(audio_stream.get("channels")),
    )


def normalize_track_number(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        if not value.is_integer():
            text = str(value)
        else:
            text = str(int(value))
    elif isinstance(value, int):
        text = str(value)
    else:
        text = str(value)
    text = text.replace("\x00", "").strip()
    if not text:
        return None
    if "/" in text:
        text = text.split("/", 1)[0].strip()
    if not text:
        return None
    return text


def normalize_year(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).replace("\x00", "").strip()
    if not text:
        return None
    match = re.search(r"\d{4}", text)
    if match:
        return match.group(0)
    return text


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    return str(value).replace("\x00", "").strip()


def _clean_list(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        cleaned = _clean_text(value)
        if cleaned:
            result.append(cleaned)
    return result


def _split_artist_text(value: str) -> list[str]:
    parts = re.split(r"\s+;\s+|\s*;\s*|\s+/\s+|\s*、\s*", value)
    result: list[str] = []
    for part in parts:
        cleaned = part.replace("\x00", "").strip()
        if cleaned:
            result.append(cleaned)
    return result


def _text_values(frame: Any) -> list[str]:
    if frame is None:
        return []
    text = getattr(frame, "text", None)
    if text is None:
        return []
    if isinstance(text, str):
        items = [text]
    else:
        try:
            items = list(text)
        except TypeError:
            items = [text]
    values: list[str] = []
    for item in items:
        if item is None:
            continue
        raw = item.decode("utf-8", "replace") if isinstance(item, bytes) else str(item)
        for part in raw.split("\x00"):
            if part != "":
                values.append(part)
    return values


def _first_text(frame: Any) -> str:
    values = _text_values(frame)
    return _clean_text(values[0]) if values else ""


def _parse_id3(tags: ID3) -> dict[str, Any]:
    result: dict[str, Any] = {}
    result["title"] = _first_text(tags.get("TIT2"))
    artist_frame = tags.get("TPE1")
    artists: list[str] = []
    for raw in _text_values(artist_frame):
        artists.extend(_split_artist_text(raw))
    result["artists"] = _clean_list(artists)
    result["album"] = _first_text(tags.get("TALB"))
    result["album_artist"] = _first_text(tags.get("TPE2"))
    track_text = _first_text(tags.get("TRCK"))
    result["track_number"] = normalize_track_number(track_text) if track_text else None
    disc_text = _first_text(tags.get("TPOS"))
    result["disc_number"] = normalize_track_number(disc_text) if disc_text else None
    year_frame = tags.get("TDRC") or tags.get("TYER")
    year_text = _first_text(year_frame)
    result["year"] = normalize_year(year_text) if year_text else None
    result["genre"] = _first_text(tags.get("TCON"))
    comments = tags.getall("COMM") if hasattr(tags, "getall") else []
    comment = ""
    for frame in comments:
        values = _text_values(frame)
        if values:
            comment = _clean_text(values[0])
            break
    result["comment"] = comment
    return result


def _vorbis_values(tags: Any, *names: str) -> list[str]:
    for name in names:
        try:
            value = tags.get(name)
        except Exception:  # noqa: BLE001 - tolerate malformed tags
            value = None
        if value:
            if isinstance(value, str):
                return [value]
            try:
                return [str(item) for item in value if item is not None]
            except TypeError:
                return [str(value)]
    return []


def _parse_vorbis(tags: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    result["title"] = _clean_text((_vorbis_values(tags, "title") or [""])[0])
    artists: list[str] = []
    for raw in _vorbis_values(tags, "artist"):
        artists.extend(_split_artist_text(raw))
    result["artists"] = _clean_list(artists)
    result["album"] = _clean_text((_vorbis_values(tags, "album") or [""])[0])
    result["album_artist"] = _clean_text(
        (_vorbis_values(tags, "albumartist", "album_artist", "album artist") or [""])[0]
    )
    track_vals = _vorbis_values(tags, "tracknumber", "track")
    result["track_number"] = normalize_track_number(track_vals[0]) if track_vals else None
    disc_vals = _vorbis_values(tags, "discnumber", "disc")
    result["disc_number"] = normalize_track_number(disc_vals[0]) if disc_vals else None
    year_vals = _vorbis_values(tags, "date", "year")
    result["year"] = normalize_year(year_vals[0]) if year_vals else None
    result["genre"] = _clean_text((_vorbis_values(tags, "genre") or [""])[0])
    comment_vals = _vorbis_values(tags, "comment", "description")
    result["comment"] = _clean_text(comment_vals[0]) if comment_vals else ""
    return result


def _parse_mp4(tags: MP4Tags) -> dict[str, Any]:
    result: dict[str, Any] = {}

    def get_text(key: str) -> str:
        try:
            values = tags.get(key) or []
        except Exception:  # noqa: BLE001
            values = []
        if isinstance(values, str):
            return _clean_text(values)
        if isinstance(values, list) and values:
            return _clean_text(values[0])
        return ""

    result["title"] = get_text("\xa9nam")
    artists: list[str] = []
    try:
        raw_artists = tags.get("\xa9ART") or []
    except Exception:  # noqa: BLE001
        raw_artists = []
    if isinstance(raw_artists, str):
        raw_artists = [raw_artists]
    for raw in raw_artists:
        artists.extend(_split_artist_text(str(raw)))
    result["artists"] = _clean_list(artists)
    result["album"] = get_text("\xa9alb")
    result["album_artist"] = get_text("aART")
    track_number: str | None = None
    try:
        trkn = tags.get("trkn") or []
        if trkn:
            entry = trkn[0]
            if isinstance(entry, (tuple, list)) and entry:
                value = entry[0]
                if isinstance(value, int) and value <= 0:
                    track_number = None
                else:
                    track_number = normalize_track_number(value)
            else:
                track_number = normalize_track_number(entry)
    except Exception:  # noqa: BLE001
        track_number = None
    result["track_number"] = track_number
    disc_number: str | None = None
    try:
        disk = tags.get("disk") or []
        if disk:
            entry = disk[0]
            if isinstance(entry, (tuple, list)) and entry:
                value = entry[0]
                if isinstance(value, int) and value <= 0:
                    disc_number = None
                else:
                    disc_number = normalize_track_number(value)
            else:
                disc_number = normalize_track_number(entry)
    except Exception:  # noqa: BLE001
        disc_number = None
    result["disc_number"] = disc_number
    result["year"] = normalize_year(get_text("\xa9day")) if get_text("\xa9day") else None
    result["genre"] = get_text("\xa9gen")
    result["comment"] = get_text("\xa9cmt")
    return result


def _parse_apev2(tags: APEv2) -> dict[str, Any]:
    def get_values(*names: str) -> list[str]:
        for name in names:
            try:
                value = tags.get(name)
            except Exception:  # noqa: BLE001
                value = None
            if value is None:
                continue
            raw = getattr(value, "value", value)
            if isinstance(raw, (list, tuple)):
                return [_clean_text(item) for item in raw if _clean_text(item)]
            return [_clean_text(raw)]
        return []

    result: dict[str, Any] = {}
    result["title"] = (get_values("Title", "TITLE") or [""])[0]
    artists: list[str] = []
    for raw in get_values("Artist", "ARTIST"):
        artists.extend(_split_artist_text(raw))
    result["artists"] = _clean_list(artists)
    result["album"] = (get_values("Album", "ALBUM") or [""])[0]
    result["album_artist"] = (
        get_values("Album Artist", "AlbumArtist", "ALBUM ARTIST", "ALBUMARTIST") or [""]
    )[0]
    track_vals = get_values("Track", "TrackNumber", "TRACKNUMBER")
    result["track_number"] = normalize_track_number(track_vals[0]) if track_vals else None
    disc_vals = get_values("Disc", "DiscNumber", "DISCNUMBER")
    result["disc_number"] = normalize_track_number(disc_vals[0]) if disc_vals else None
    year_vals = get_values("Year", "Date", "YEAR")
    result["year"] = normalize_year(year_vals[0]) if year_vals else None
    result["genre"] = (get_values("Genre", "GENRE") or [""])[0]
    result["comment"] = (get_values("Comment", "COMMENT") or [""])[0]
    return result


def _parse_asf(tags: ASFTags) -> dict[str, Any]:
    def get_values(*names: str) -> list[str]:
        for name in names:
            try:
                values = tags.get(name)
            except Exception:  # noqa: BLE001
                values = None
            if not values:
                continue
            result: list[str] = []
            for item in values:
                text = _clean_text(getattr(item, "value", item))
                if text:
                    result.append(text)
            if result:
                return result
        return []

    result: dict[str, Any] = {}
    result["title"] = (get_values("Title") or [""])[0]
    artists: list[str] = []
    for raw in get_values("Author", "WM/Artist"):
        artists.extend(_split_artist_text(raw))
    result["artists"] = _clean_list(artists)
    result["album"] = (get_values("WM/AlbumTitle") or [""])[0]
    result["album_artist"] = (get_values("WM/AlbumArtist") or [""])[0]
    track_vals = get_values("WM/TrackNumber")
    result["track_number"] = normalize_track_number(track_vals[0]) if track_vals else None
    disc_vals = get_values("WM/PartOfSet")
    result["disc_number"] = normalize_track_number(disc_vals[0]) if disc_vals else None
    year_vals = get_values("WM/Year")
    result["year"] = normalize_year(year_vals[0]) if year_vals else None
    result["genre"] = (get_values("WM/Genre") or [""])[0]
    result["comment"] = (get_values("Description", "WM/Comments") or [""])[0]
    return result


def _empty_tags() -> dict[str, Any]:
    return {
        "title": "",
        "artists": [],
        "album": "",
        "album_artist": "",
        "track_number": None,
        "disc_number": None,
        "year": None,
        "genre": "",
        "comment": "",
    }


def read_tags(path: str | Path) -> dict[str, Any]:
    """Read normalized tag fields with mutagen, tolerating garbage tags."""
    try:
        audio = mutagen.File(str(path))
    except Exception:  # noqa: BLE001 - malformed files/tags are tolerated
        return _empty_tags()
    if audio is None:
        return _empty_tags()
    tags = getattr(audio, "tags", None)
    if tags is None:
        return _empty_tags()
    try:
        if isinstance(tags, ID3):
            parsed = _parse_id3(tags)
        elif isinstance(tags, VCommentDict):
            parsed = _parse_vorbis(tags)
        elif isinstance(tags, MP4Tags):
            parsed = _parse_mp4(tags)
        elif isinstance(tags, APEv2):
            parsed = _parse_apev2(tags)
        elif isinstance(tags, ASFTags):
            parsed = _parse_asf(tags)
        else:
            parsed = _empty_tags()
    except Exception:  # noqa: BLE001 - tolerate any tag parsing failure
        return _empty_tags()
    merged = _empty_tags()
    merged.update(parsed)
    merged["title"] = _clean_text(merged.get("title"))
    merged["artists"] = _clean_list(list(merged.get("artists") or []))
    merged["album"] = _clean_text(merged.get("album"))
    merged["album_artist"] = _clean_text(merged.get("album_artist"))
    merged["track_number"] = merged.get("track_number") or None
    merged["disc_number"] = merged.get("disc_number") or None
    merged["year"] = merged.get("year") or None
    merged["genre"] = _clean_text(merged.get("genre"))
    merged["comment"] = _clean_text(merged.get("comment"))
    return merged


def normalize_metadata(
    tags: dict[str, Any],
    probe: AudioProbe,
) -> dict[str, Any]:
    """Combine tag fields and probe results into the normalized metadata JSON."""
    duration = probe.duration
    duration_seconds = int(math.ceil(duration)) if duration is not None else None
    base = _empty_tags()
    base.update(tags or {})
    return {
        "title": _clean_text(base.get("title")),
        "artists": _clean_list(list(base.get("artists") or [])),
        "album": _clean_text(base.get("album")),
        "album_artist": _clean_text(base.get("album_artist")),
        "track_number": base.get("track_number") or None,
        "disc_number": base.get("disc_number") or None,
        "year": base.get("year") or None,
        "genre": _clean_text(base.get("genre")),
        "comment": _clean_text(base.get("comment")),
        "duration_seconds": duration_seconds,
        "source_duration": float(duration) if duration is not None else None,
        "format": probe.format,
        "codec": probe.codec,
        "bit_rate": probe.bit_rate,
        "sample_rate": probe.sample_rate,
        "channels": probe.channels,
    }


def read_metadata(path: str | Path, probe: AudioProbe | None = None) -> dict[str, Any]:
    """Probe (if needed) and return normalized metadata for an audio file."""
    if probe is None:
        probe = probe_audio(path)
    return normalize_metadata(read_tags(path), probe)


def _cover_from_bytes(data: bytes, mime: str) -> CoverArt | None:
    if not data:
        return None
    lower_mime = (mime or "").lower()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return CoverArt(data=data, ext="png", mime="image/png")
    if data.startswith(b"\xff\xd8\xff"):
        return CoverArt(data=data, ext="jpg", mime="image/jpeg")
    if "png" in lower_mime:
        return CoverArt(data=data, ext="png", mime="image/png")
    if "jpeg" in lower_mime or "jpg" in lower_mime:
        return CoverArt(data=data, ext="jpg", mime="image/jpeg")
    return None


def _extract_asf_picture(raw: bytes) -> tuple[bytes, str]:
    """Parse an ASF WM/Picture blob (type u8, length u32le, mime, desc, data)."""
    if len(raw) < 5:
        return b"", ""
    data_len = int.from_bytes(raw[1:5], "little")
    offset = 5
    mime_units: list[int] = []
    while offset + 1 < len(raw):
        unit = int.from_bytes(raw[offset : offset + 2], "little")
        offset += 2
        if unit == 0:
            break
        mime_units.append(unit)
    mime = bytes(mime_units).decode("utf-16-le", "ignore")
    desc_units: list[int] = []
    while offset + 1 < len(raw):
        unit = int.from_bytes(raw[offset : offset + 2], "little")
        offset += 2
        if unit == 0:
            break
        desc_units.append(unit)
    start = offset
    if data_len > 0:
        payload = raw[start : start + data_len]
    else:
        payload = raw[start:]
    return payload, mime


def extract_cover(path: str | Path) -> CoverArt | None:
    """Return the first embedded picture, or None when unavailable/invalid."""
    try:
        audio = mutagen.File(str(path))
    except Exception:  # noqa: BLE001 - cover extraction failures are silent
        return None
    if audio is None:
        return None
    try:
        tags = getattr(audio, "tags", None)
        data: bytes | None = None
        mime = ""
        if isinstance(tags, ID3):
            frames = tags.getall("APIC")
            if frames:
                frame = frames[0]
                mime = frame.mime or ""
                data = bytes(frame.data) if frame.data else None
        elif isinstance(tags, VCommentDict):
            pictures = getattr(audio, "pictures", None)
            if pictures:
                picture = pictures[0]
                mime = picture.mime or ""
                data = bytes(picture.data) if picture.data else None
            else:
                blocks = tags.get("metadata_block_picture")
                if blocks:
                    for block in blocks:
                        try:
                            picture = Picture(base64.b64decode(block))
                        except Exception:  # noqa: BLE001
                            continue
                        if picture.data:
                            mime = picture.mime or ""
                            data = bytes(picture.data)
                            break
        elif isinstance(tags, MP4Tags):
            covers = tags.get("covr") or []
            if covers:
                cover = covers[0]
                data = bytes(cover)
                imageformat = getattr(cover, "imageformat", None)
                if imageformat == MP4Cover.FORMAT_PNG:
                    mime = "image/png"
                elif imageformat == MP4Cover.FORMAT_JPEG:
                    mime = "image/jpeg"
        elif isinstance(tags, APEv2):
            cover = tags.get("Cover Art (Front)")
            if cover is not None:
                raw = getattr(cover, "value", cover)
                if isinstance(raw, (bytes, bytearray)):
                    raw_bytes = bytes(raw)
                    if b"\x00" in raw_bytes:
                        filename, _, payload = raw_bytes.partition(b"\x00")
                        data = payload
                        name = filename.decode("latin-1", "ignore").lower()
                        if name.endswith(".png"):
                            mime = "image/png"
                        elif name.endswith(".jpg") or name.endswith(".jpeg"):
                            mime = "image/jpeg"
                    else:
                        data = raw_bytes
        elif isinstance(tags, ASFTags):
            pictures = tags.get("WM/Picture")
            if pictures:
                raw = getattr(pictures[0], "value", None)
                if isinstance(raw, (bytes, bytearray)):
                    data, mime = _extract_asf_picture(bytes(raw))
        else:
            pictures = getattr(audio, "pictures", None)
            if pictures:
                picture = pictures[0]
                mime = getattr(picture, "mime", "") or ""
                raw_data = getattr(picture, "data", None)
                data = bytes(raw_data) if raw_data else None
        if not data:
            return None
        return _cover_from_bytes(data, mime)
    except Exception:  # noqa: BLE001 - silent by contract
        return None


def sha256_file(
    path: str | Path,
    *,
    chunk_size: int = _CHUNK_SIZE,
    progress_callback: ProgressCallback | None = None,
    cancel_event: Any = None,
) -> tuple[str, int]:
    """Stream-hash a file, returning (hex digest, bytes read)."""
    digest = hashlib.sha256()
    total = 0
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    if size < 0:
        size = 0
    with open(path, "rb") as handle:
        while True:
            _check_cancel(cancel_event)
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
            if progress_callback is not None:
                try:
                    progress_callback(total, size)
                except Exception:  # noqa: BLE001 - progress must not break hashing
                    pass
        _check_cancel(cancel_event)
    return digest.hexdigest(), total


def copy_file(
    src: str | Path,
    dst: str | Path,
    *,
    chunk_size: int = _CHUNK_SIZE,
    progress_callback: ProgressCallback | None = None,
    cancel_event: Any = None,
) -> int:
    """Stream-copy src to dst with optional progress and cancellation."""
    total = 0
    try:
        size = os.path.getsize(src)
    except OSError:
        size = 0
    with open(src, "rb") as source_handle, open(dst, "wb") as dest_handle:
        while True:
            _check_cancel(cancel_event)
            chunk = source_handle.read(chunk_size)
            if not chunk:
                break
            dest_handle.write(chunk)
            total += len(chunk)
            if progress_callback is not None:
                try:
                    progress_callback(total, size)
                except Exception:  # noqa: BLE001
                    pass
        _check_cancel(cancel_event)
        dest_handle.flush()
        os.fsync(dest_handle.fileno())
    if progress_callback is not None:
        try:
            progress_callback(total, max(size, total))
        except Exception:  # noqa: BLE001
            pass
    return total


def parse_progress_time_us(value: str) -> float | None:
    """Parse an ffmpeg -progress timestamp (microseconds) to seconds."""
    try:
        micros = int(value.strip())
    except (TypeError, ValueError):
        return None
    if micros < 0:
        return None
    return micros / 1_000_000.0


__all__ = [
    "AudioProbe",
    "CoverArt",
    "MetadataError",
    "OperationCancelled",
    "ProbePermissionError",
    "ProbeError",
    "extract_cover",
    "normalize_metadata",
    "normalize_track_number",
    "normalize_year",
    "probe_audio",
    "read_metadata",
    "read_tags",
    "sha256_file",
    "copy_file",
]
