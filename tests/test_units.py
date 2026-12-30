"""Pure-unit tests for constants, timeutil and media range parsing."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from support import ISO_Z_RE, parse_iso


def test_constants_match_contract():
    from netmusic_player import constants

    assert constants.PUBLISHED_DIR_NAME == "published"
    assert constants.ARCHIVED_DIR_NAME == "archived"
    assert constants.TMP_DIR_NAME == "tmp"
    assert constants.LOGS_DIR_NAME == "logs"
    assert constants.COVERS_DIR_NAME == "covers"
    assert set(constants.AUDIO_SCAN_EXTS) == {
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
    assert set(constants.PREVIEWABLE_EXTS) == {"mp3", "flac", "wav", "ogg", "oga", "opus", "m4a", "aac"}
    assert set(constants.COPYABLE_EXTS) == {"mp3", "flac"}
    assert constants.PLACEHOLDERS == [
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
    assert constants.SHORT_HASH_RE.fullmatch("0123456789abcdef")
    assert constants.SHORT_HASH_RE.fullmatch("0123456789ABCDEF") is None
    assert constants.SHORT_HASH_RE.fullmatch("0123456789abcde") is None
    assert constants.SHORT_HASH_RE.fullmatch("g123456789abcdef") is None


def test_timeutil_roundtrip():
    from netmusic_player.timeutil import iso, parse_iso as tu_parse_iso, utc_now_iso, utcnow

    now = utcnow()
    assert now.tzinfo is timezone.utc
    text = utc_now_iso()
    assert ISO_Z_RE.match(text)
    parsed = tu_parse_iso(text)
    assert parsed.tzinfo is not None and parsed.utcoffset().total_seconds() == 0
    assert abs((parsed - now).total_seconds()) < 3
    fixed = datetime(2026, 12, 30, 1, 2, 3, 987654, tzinfo=timezone.utc)
    assert iso(fixed) == "2026-12-30T01:02:03Z"
    assert tu_parse_iso(iso(fixed)) == fixed.replace(microsecond=0)
    with pytest.raises(Exception):
        tu_parse_iso("not-a-timestamp")
    with pytest.raises(Exception):
        tu_parse_iso("2026-12-30 01:02:03")


def test_parse_range_unit():
    from netmusic_player.media import RangeNotSatisfiableError, parse_range

    assert parse_range(None, 100) is None
    assert parse_range("", 100) is None
    assert parse_range("bytes=0-9", 100) == (0, 9)
    assert parse_range("bytes=10-", 100) == (10, 99)
    assert parse_range("bytes=-10", 100) == (90, 99)
    assert parse_range("bytes=-200", 100) == (0, 99)
    assert parse_range("bytes=0-999", 100) == (0, 99)
    assert parse_range("bytes=99-99", 100) == (99, 99)
    assert parse_range("items=0-9", 100) is None
    for bad in (
        "bytes=",
        "bytes=-",
        "bytes=0-1,2-3",
        "bytes=abc",
        "bytes=5-2",
        "bytes=-0",
        "bytes=100-",
        "0-9",
        "bytes=0-9=10",
    ):
        with pytest.raises(RangeNotSatisfiableError):
            parse_range(bad, 100)
    with pytest.raises(RangeNotSatisfiableError):
        parse_range("bytes=0-0", 0)


def test_content_type_for_ext():
    from netmusic_player.media import content_type_for_ext

    assert content_type_for_ext("mp3") == "audio/mpeg"
    assert content_type_for_ext(".flac") == "audio/flac"
    assert content_type_for_ext("MP3") == "audio/mpeg"
    assert content_type_for_ext("m4a") == "audio/mp4"
    assert content_type_for_ext("unknown") == "application/octet-stream"
    assert content_type_for_ext(None) == "application/octet-stream"
