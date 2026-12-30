"""Deterministic synthetic audio fixtures for NetMusic-Player tests and demos.

Public API::

    from tools.audio_fixtures import ensure_audio_fixtures
    fixtures = ensure_audio_fixtures(Path("tests/fixtures/generated"))
    fixtures["tagged_mp3"]  # Path(...)

ensure_audio_fixtures(dest) creates (or reuses) a deterministic set of small
audio files inside dest and returns a dict mapping logical keys to absolute
Path objects. It uses ffmpeg (for audio generation) and mutagen (for tags and
embedded cover art), never touches the network, and is idempotent: a hidden
manifest stores SHA-256 digests so repeated calls are instant no-ops, while
damaged or stale files are rebuilt atomically.

Keys and file names:

===================  =====================  ==============================================
key                  file name              description
===================  =====================  ==============================================
tagged_mp3           tagged_tone.mp3        ID3v2.4: unicode title, 2 artists, album,
                                            album_artist, track "3/12", disc "1/2",
                                            TDRC "2022-12-25", genre, comment, PNG cover.
tagged_flac          tagged_tone.flac       Vorbis comments: unicode title, 2 artists,
                                            album, album_artist, track 7/12, disc 1/2,
                                            date "2021-07-04", genre, comment, PNG cover.
untagged_wav         untagged_tone.wav      Plain PCM WAV with no tags at all.
long_flac            long_tone.flac         10 s FLAC tone (>= 8 s, Range tests).
long_mp3             long_tone.mp3          10 s MP3 tone (>= 8 s, Range tests).
tone_copy            tone_copy.mp3          Byte-identical copy of tagged_tone.mp3.
corrupt_mp3          corrupt.mp3            Non-audio bytes (ASCII text) with .mp3 ext.
unsupported_aiff     unsupported_tone.aiff  Valid AIFF/PCM audio; preview unsupported.
cover_png            cover.png              Deterministic 256x256 RGB sleeve artwork.
===================  =====================  ==============================================

Expected metadata values for the tagged fixtures are exposed in
EXPECTED_METADATA for convenient assertions.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

__all__ = [
    "FIXTURE_FILES",
    "EXPECTED_METADATA",
    "REPO_ROOT",
    "DEFAULT_DEST",
    "ensure_audio_fixtures",
    "fixture_hashes",
]

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DEST = REPO_ROOT / "tests" / "fixtures" / "generated"

FIXTURE_FILES: dict[str, str] = {
    "tagged_mp3": "tagged_tone.mp3",
    "tagged_flac": "tagged_tone.flac",
    "untagged_wav": "untagged_tone.wav",
    "long_flac": "long_tone.flac",
    "long_mp3": "long_tone.mp3",
    "tone_copy": "tone_copy.mp3",
    "corrupt_mp3": "corrupt.mp3",
    "unsupported_aiff": "unsupported_tone.aiff",
    "cover_png": "cover.png",
}

MANIFEST_NAME = ".audio_fixtures_manifest.json"

# Raw tag values used for the tagged fixtures (before contract normalization).
MP3_TITLE = "午夜压片机 Midnight Pressing Test"
MP3_ARTISTS = ["星野测试", "Fixture Artist"]
MP3_ALBUM = "Synthetic Sessions"
MP3_ALBUM_ARTIST = "The Fixture Collective"
MP3_TRACK_RAW = "3/12"
MP3_DISC_RAW = "1/2"
MP3_DATE_RAW = "2022-12-25"
MP3_GENRE = "Electronic"
MP3_COMMENT = "合成测试音频 — synthetic fixture"

FLAC_TITLE = "Lossless 无损测试曲"
FLAC_ARTISTS = ["Flac 歌手一", "Flac Artist Two"]
FLAC_ALBUM = "Lossless Fixtures"
FLAC_ALBUM_ARTIST = "The Fixture Collective"
FLAC_TRACK = "7/12"
FLAC_DISC = "1/2"
FLAC_DATE_RAW = "2021-07-04"
FLAC_GENRE = "Ambient"
FLAC_COMMENT = "Lossless fixture — 无损标签测试"

# Metadata after contract normalization (title/artists/album/... with parsed fields).
EXPECTED_METADATA: dict[str, dict[str, object]] = {
    "tagged_mp3": {
        "title": MP3_TITLE,
        "artists": list(MP3_ARTISTS),
        "album": MP3_ALBUM,
        "album_artist": MP3_ALBUM_ARTIST,
        "track_number": "3",
        "disc_number": "1",
        "year": "2022",
        "genre": MP3_GENRE,
        "comment": MP3_COMMENT,
    },
    "tagged_flac": {
        "title": FLAC_TITLE,
        "artists": list(FLAC_ARTISTS),
        "album": FLAC_ALBUM,
        "album_artist": FLAC_ALBUM_ARTIST,
        "track_number": "7",
        "disc_number": "1",
        "year": "2021",
        "genre": FLAC_GENRE,
        "comment": FLAC_COMMENT,
    },
    "untagged_wav": {
        "title": "",
        "artists": [],
        "album": "",
        "album_artist": "",
        "track_number": None,
        "disc_number": None,
        "year": None,
        "genre": "",
        "comment": "",
    },
}

# Long fixture durations (seconds); >= 8 s as required for Range tests.
LONG_SECONDS = 10


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run(cmd: list[str]) -> None:
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            "fixture ffmpeg command failed: "
            + " ".join(cmd)
            + "\n"
            + result.stderr.decode("utf-8", "replace")
        )


def _ffmpeg_base() -> list[str]:
    return [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
    ]


def _ffmpeg_output_opts() -> list[str]:
    return [
        "-map_metadata",
        "-1",
        "-fflags",
        "+bitexact",
        "-flags:a",
        "+bitexact",
    ]


def _sine_input(freq: int, seconds: float, sample_rate: int = 44100) -> list[str]:
    return [
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={freq}:sample_rate={sample_rate}:duration={seconds}",
    ]


def build_cover_png() -> bytes:
    """Return deterministic 256x256 RGB PNG sleeve art (pure stdlib)."""
    width = height = 256
    ink = (14, 12, 11)
    cream = (242, 233, 216)
    orange = (255, 75, 38)
    lime = (200, 240, 75)
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # PNG filter type 0 (None)
        for x in range(width):
            dx, dy = x - 128, y - 128
            radius = (dx * dx + dy * dy) ** 0.5
            if 84 <= radius <= 96:
                color = orange
            elif radius < 44:
                color = orange if radius < 14 else cream
            elif ((x // 16) + (y // 16)) % 2 == 0:
                color = ink
            else:
                color = cream
            if 20 <= x <= 30 and 20 <= y <= 40:
                color = lime
            rows.extend(color)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


def _build_cover_png(path: Path) -> None:
    path.write_bytes(build_cover_png())


def _build_mp3_audio(path: Path, freq: int, seconds: float, bitrate: str = "128k") -> None:
    _run(
        _ffmpeg_base()
        + _sine_input(freq, seconds)
        + _ffmpeg_output_opts()
        + [
            "-ac", "2",
            "-ar", "44100",
            "-c:a", "libmp3lame",
            "-b:a", bitrate,
            "-id3v2_version", "0",
            "-write_id3v1", "0",
            "-f", "mp3",
            str(path),
        ]
    )


def _build_flac_audio(path: Path, freq: int, seconds: float, channels: int = 2) -> None:
    _run(
        _ffmpeg_base()
        + _sine_input(freq, seconds)
        + _ffmpeg_output_opts()
        + [
            "-ac", str(channels),
            "-ar", "44100",
            "-c:a", "flac",
            "-sample_fmt", "s16",
            "-compression_level", "5",
            "-f", "flac",
            str(path),
        ]
    )


def _build_wav_audio(path: Path, freq: int, seconds: float) -> None:
    _run(
        _ffmpeg_base()
        + _sine_input(freq, seconds)
        + _ffmpeg_output_opts()
        + [
            "-ac", "1",
            "-ar", "44100",
            "-c:a", "pcm_s16le",
            "-f", "wav",
            str(path),
        ]
    )


def _build_aiff_audio(path: Path, freq: int, seconds: float) -> None:
    _run(
        _ffmpeg_base()
        + _sine_input(freq, seconds)
        + _ffmpeg_output_opts()
        + [
            "-ac", "1",
            "-ar", "44100",
            "-c:a", "pcm_s16be",
            "-f", "aiff",
            str(path),
        ]
    )


def _tag_mp3(path: Path, cover_png: bytes) -> None:
    from mutagen.id3 import (
        APIC,
        COMM,
        ID3,
        TALB,
        TCON,
        TDRC,
        TIT2,
        TPE1,
        TPE2,
        TPOS,
        TRCK,
    )

    tags = ID3()
    tags.add(TIT2(encoding=3, text=[MP3_TITLE]))
    tags.add(TPE1(encoding=3, text=list(MP3_ARTISTS)))
    tags.add(TALB(encoding=3, text=[MP3_ALBUM]))
    tags.add(TPE2(encoding=3, text=[MP3_ALBUM_ARTIST]))
    tags.add(TRCK(encoding=3, text=[MP3_TRACK_RAW]))
    tags.add(TPOS(encoding=3, text=[MP3_DISC_RAW]))
    tags.add(TDRC(encoding=3, text=[MP3_DATE_RAW]))
    tags.add(TCON(encoding=3, text=[MP3_GENRE]))
    tags.add(COMM(encoding=3, lang="eng", desc="", text=[MP3_COMMENT]))
    tags.add(
        APIC(
            encoding=3,
            mime="image/png",
            type=3,
            desc="Cover",
            data=cover_png,
        )
    )
    tags.update_to_v24()
    tags.save(str(path), v2_version=4)


def _tag_flac(path: Path, cover_png: bytes) -> None:
    from mutagen.flac import FLAC, Picture

    audio = FLAC(str(path))
    audio["title"] = FLAC_TITLE
    audio["artist"] = list(FLAC_ARTISTS)
    audio["album"] = FLAC_ALBUM
    audio["albumartist"] = FLAC_ALBUM_ARTIST
    audio["tracknumber"] = FLAC_TRACK
    audio["tracktotal"] = "12"
    audio["discnumber"] = FLAC_DISC
    audio["disctotal"] = "2"
    audio["date"] = FLAC_DATE_RAW
    audio["genre"] = FLAC_GENRE
    audio["comment"] = FLAC_COMMENT
    picture = Picture()
    picture.type = 3
    picture.mime = "image/png"
    picture.desc = "Cover"
    picture.width = 256
    picture.height = 256
    picture.depth = 24
    picture.data = cover_png
    audio.add_picture(picture)
    audio.save()


def _build_corrupt_mp3(path: Path) -> None:
    lines = ["NETMUSIC-PLAYER FIXTURE - deliberately not audio data (corrupt.mp3)"]
    lines.extend(
        f"line {i:02d}: the quick brown fox jumps over the lazy dog 0123456789"
        for i in range(1, 21)
    )
    path.write_bytes(("\n".join(lines) + "\n").encode("ascii"))


def _build_all(staging: Path) -> None:
    cover_png = build_cover_png()
    _build_cover_png(staging / FIXTURE_FILES["cover_png"])
    _build_mp3_audio(staging / FIXTURE_FILES["tagged_mp3"], 440, 2.0)
    _tag_mp3(staging / FIXTURE_FILES["tagged_mp3"], cover_png)
    _build_flac_audio(staging / FIXTURE_FILES["tagged_flac"], 330, 2.0)
    _tag_flac(staging / FIXTURE_FILES["tagged_flac"], cover_png)
    _build_wav_audio(staging / FIXTURE_FILES["untagged_wav"], 523, 1.0)
    _build_flac_audio(staging / FIXTURE_FILES["long_flac"], 220, float(LONG_SECONDS))
    _build_mp3_audio(staging / FIXTURE_FILES["long_mp3"], 220, float(LONG_SECONDS), bitrate="96k")
    _build_aiff_audio(staging / FIXTURE_FILES["unsupported_aiff"], 660, 1.0)
    _build_corrupt_mp3(staging / FIXTURE_FILES["corrupt_mp3"])
    shutil.copyfile(
        staging / FIXTURE_FILES["tagged_mp3"],
        staging / FIXTURE_FILES["tone_copy"],
    )


def _compute_hashes(directory: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for name in FIXTURE_FILES.values():
        target = directory / name
        if not target.is_file():
            return {}
        hashes[name] = _sha256_file(target)
    return hashes


def _manifest_matches(dest: Path) -> bool:
    manifest_path = dest / MANIFEST_NAME
    if not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    recorded = manifest.get("sha256")
    if not isinstance(recorded, dict) or set(recorded) != set(FIXTURE_FILES.values()):
        return False
    return _compute_hashes(dest) == recorded


def ensure_audio_fixtures(dest: Path | str | None = None, *, force: bool = False) -> dict[str, Path]:
    """Create deterministic synthetic audio fixtures in dest.

    Returns a mapping from logical key to absolute Path (see module
    docstring for keys). Reuses existing files when their SHA-256 digests
    match the stored manifest; otherwise rebuilds everything atomically.
    """
    target_dir = Path(dest) if dest is not None else DEFAULT_DEST
    target_dir = target_dir.expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    if not force and _manifest_matches(target_dir):
        return {key: target_dir / name for key, name in FIXTURE_FILES.items()}

    staging = Path(tempfile.mkdtemp(prefix=".audio-fixtures-", dir=target_dir))
    try:
        _build_all(staging)
        hashes = _compute_hashes(staging)
        if not hashes:
            raise RuntimeError("fixture build produced an incomplete set")
        for name in FIXTURE_FILES.values():
            os.replace(staging / name, target_dir / name)
        manifest = {
            "version": 1,
            "files": dict(FIXTURE_FILES),
            "sha256": hashes,
            "expected_metadata": EXPECTED_METADATA,
        }
        manifest_tmp = staging / MANIFEST_NAME
        manifest_tmp.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(manifest_tmp, target_dir / MANIFEST_NAME)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    return {key: target_dir / name for key, name in FIXTURE_FILES.items()}


def fixture_hashes(dest: Path | str | None = None) -> dict[str, str]:
    """Return logical-key -> SHA-256 hex digest for the fixture set in dest."""
    target_dir = Path(dest) if dest is not None else DEFAULT_DEST
    return {key: _sha256_file(target_dir / name) for key, name in FIXTURE_FILES.items()}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    force = False
    if "--force" in args:
        force = True
        args.remove("--force")
    dest = Path(args[0]) if args else None
    fixtures = ensure_audio_fixtures(dest, force=force)
    for key, path in fixtures.items():
        print(f"{key}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
