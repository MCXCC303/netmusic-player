"""Shared constants for NetMusic-Player."""

from __future__ import annotations

import re

PUBLISHED_DIR_NAME = "published"
ARCHIVED_DIR_NAME = "archived"
TMP_DIR_NAME = "tmp"
LOGS_DIR_NAME = "logs"
COVERS_DIR_NAME = "covers"
DB_FILENAME = "data.sqlite3"
CONFIG_FILENAME = "config.toml"
LOG_FILENAME = "netmusic-player.log"

AUDIO_SCAN_EXTS = frozenset(
    {
        "mp3",
        "flac",
        "wav",
        "dsf",
        "ogg",
        "oga",
        "opus",
        "m4a",
        "aac",
        "ape",
        "wma",
        "aiff",
        "aif",
        "wv",
        "mpc",
        "mka",
        "mp4",
    }
)

PREVIEWABLE_EXTS = frozenset({"mp3", "flac", "wav", "ogg", "oga", "opus", "m4a", "aac"})

COPYABLE_EXTS = frozenset({"mp3", "flac"})

MIME_TYPES = {
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "wav": "audio/wav",
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
    "opus": "audio/ogg",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "dsf": "audio/x-dsf",
    "aiff": "audio/aiff",
    "aif": "audio/aiff",
    "ape": "audio/ape",
    "wma": "audio/x-ms-wma",
    "wv": "audio/x-wavpack",
    "mpc": "audio/x-musepack",
    "mka": "audio/x-matroska",
    "mp4": "audio/mp4",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
}

COVER_MIME_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
}

SHORT_HASH_RE = re.compile(r"^[0-9a-f]{16}$")

PLACEHOLDERS = [
    "title",
    "filename",
    "artists",
    "album",
    "album_artist",
    "track_number",
    "disc_number",
    "year",
    "genre",
    "comment",
    "duration",
    "duration_seconds",
    "url",
    "status",
    "hash",
]

STATUS_LABELS = {
    "zh-CN": {"published": "已发布", "withdrawn": "已撤回"},
    "en": {"published": "Published", "withdrawn": "Withdrawn"},
}

FFMPEG_BIN = "ffmpeg"
FFPROBE_BIN = "ffprobe"

DEFAULT_LANGUAGE = "zh-CN"
DEFAULT_THEME = "system"
