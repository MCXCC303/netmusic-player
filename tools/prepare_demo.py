"""Curate the workspace demo music library from ~/Music (copies only).

Run:

    .venv/bin/python tools/prepare_demo.py           # rebuild demo/music + manifest + README
    .venv/bin/python tools/prepare_demo.py --check   # verify demo/music against manifest.json

This script ONLY reads from ~/Music. It never modifies, moves or deletes
anything there. Each curated track is copied into demo/music and its tags
and cover art are repaired/enriched on the copy with mutagen.

Outputs:
    demo/music/<file>       16 small real tracks: 11 mp3, 2 flac, 3 wav
    demo/manifest.json      intended statuses, metadata, hashes, seed plan
    demo/README.md          human readable overview + launch instructions
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = REPO_ROOT / "demo"
MUSIC_DIR = DEMO_DIR / "music"
MANIFEST_PATH = DEMO_DIR / "manifest.json"
README_PATH = DEMO_DIR / "README.md"
DEFAULT_SOURCE_ROOT = Path.home() / "Music"

MAX_TOTAL_BYTES = 80 * 1024 * 1024

# Curated track list. Order defines filenames (and therefore scan/track order).
# "cover": "embedded" keeps the source cover, "generated" embeds a deterministic
# sleeve PNG built by this script, "none" strips cover art.
# "strip": True produces a fully untagged file (title/artist/etc. removed).
TRACKS: list[dict] = [
    {
        "id": "01_c418_death",
        "filename": "01_c418_death.mp3",
        "source": "Minecraft-OST-2011/Minecraft - 04. Death.mp3",
        "status": "published",
        "cover": "embedded",
        "title": "Death",
        "artists": ["C418"],
        "album": "Minecraft",
        "album_artist": "C418",
        "track_number": "4/24",
        "disc_number": "1/1",
        "year": "2011",
        "genre": "Soundtrack",
        "comment": "Minecraft Volume Alpha · curated demo copy",
        "notes": "Small mp3 with embedded PNG art; published via copy path.",
    },
    {
        "id": "02_c418_wet_hands",
        "filename": "02_c418_wet_hands.mp3",
        "source": "Minecraft-OST-2011/Minecraft - 13. Wet Hands.mp3",
        "status": "published",
        "cover": "embedded",
        "title": "Wet Hands",
        "artists": ["C418"],
        "album": "Minecraft",
        "album_artist": "C418",
        "track_number": "13/24",
        "disc_number": "1/1",
        "year": "2011",
        "genre": "Soundtrack",
        "comment": "Minecraft Volume Alpha · curated demo copy",
        "notes": "Second Minecraft OST track; published via copy path.",
    },
    {
        "id": "03_lena_raine_creator_music_box",
        "filename": "03_lena_raine_creator_music_box.mp3",
        "source": "Minecraft-OST-2011/Minecraft 1.21 - 11. Creator (Music Box Version).mp3",
        "status": "published",
        "cover": "embedded",
        "title": "Creator (Music Box Version)",
        "artists": ["Lena Raine"],
        "album": "Minecraft: Tricky Trials",
        "album_artist": "Lena Raine",
        "track_number": "11/15",
        "disc_number": "1/1",
        "year": "2024",
        "genre": "Soundtrack",
        "comment": "Minecraft 1.21 music disc · curated demo copy",
        "notes": "Source album_artist tag was wrong (C418); repaired to Lena Raine.",
    },
    {
        "id": "04_kevin_penkin_girl_with_curly_green_hair",
        "filename": "04_kevin_penkin_girl_with_curly_green_hair.mp3",
        "source": "Made-in-Abyss-OST/Movie/2020 - Made in Abyss Original Soundtrack 2/Disc 1/10. The Girl with Curly Green Hair.mp3",
        "status": "published",
        "cover": "embedded",
        "title": "The Girl with Curly Green Hair — Made in Abyss Original Soundtrack 2 (Disc 1, 2020 Remastered Edition)",
        "artists": ["Kevin Penkin"],
        "album": "劇場版 メイドインアビス 深き魂の黎明 オリジナルサウンドトラック",
        "album_artist": "Kevin Penkin",
        "track_number": "10/15",
        "disc_number": "1/2",
        "year": "2020-03-25",
        "genre": "Soundtrack",
        "comment": "Long-title demo fixture — tests truncation, wrapping and print layout",
        "notes": "Long-title track (UTF-8 Japanese album, em dash title, date-style year).",
    },
    {
        "id": "05_teada_fun_world",
        "filename": "05_teada_fun_world.mp3",
        "source": "Hurt-Record/fun-world.mp3",
        "status": "published",
        "source_invalid_after_publish": True,
        "cover": "embedded",
        "title": "Fun world",
        "artists": ["Teada"],
        "album": "HURT RECORD",
        "album_artist": "HURT RECORD",
        "track_number": "113",
        "disc_number": "1/1",
        "year": "2021",
        "genre": "Soundtrack",
        "comment": "HURT RECORD compilation · seed_demo mutates the .demo/library source copy",
        "notes": "Becomes source_invalid after publishing (only the .demo/library copy is mutated).",
    },
    {
        "id": "06_niunao_mi_maruruks_everyday",
        "filename": "06_niunao_mi_maruruks_everyday.mp3",
        "source": "Made-in-Abyss-OST/Movie/2020 - Marulk-chan no Nichijou Original Soundtrack/01. Maruruk's Everyday.mp3",
        "status": "published",
        "cover": "embedded",
        "title": "Maruruk's Everyday",
        "artists": ["ニウナオミ"],
        "album": "ミニアニメ マルルクちゃんの日常 オリジナルサウンドトラック",
        "album_artist": "ニウナオミ",
        "track_number": "1/20",
        "disc_number": "1/1",
        "year": "2020",
        "genre": "Soundtrack",
        "comment": "Marulk-chan no Nichijou OST · curated demo copy",
        "notes": "Japanese title/artist; 35 s mp3 with cover.",
    },
    {
        "id": "07_niunao_mi_osouji_sono_1",
        "filename": "07_niunao_mi_osouji_sono_1.mp3",
        "source": "Made-in-Abyss-OST/Movie/2020 - Marulk-chan no Nichijou Original Soundtrack/13. Osouji sono 1.mp3",
        "status": "withdrawn",
        "cover": "embedded",
        "title": "お掃除その1",
        "artists": ["ニウナオミ"],
        "album": "ミニアニメ マルルクちゃんの日常 オリジナルサウンドトラック",
        "album_artist": "ニウナオミ",
        "track_number": "13/20",
        "disc_number": "1/1",
        "year": "2020",
        "genre": "Soundtrack",
        "comment": "Marulk-chan no Nichijou OST · withdrawn demo entry",
        "notes": "Withdrawn: /s/<hash> returns 410; remains printable.",
    },
    {
        "id": "08_mirera_in_sorrow_and_pains",
        "filename": "08_mirera_in_sorrow_and_pains.mp3",
        "source": "TETR.IO BGM/in-sorrow-and-pains.mp3",
        "status": "withdrawn",
        "cover": "embedded",
        "title": "In Sorrow And Pains",
        "artists": ["ミレラ"],
        "album": "HURT RECORD",
        "album_artist": "HURT RECORD",
        "track_number": "51",
        "disc_number": "1/1",
        "year": "2015",
        "genre": "Soundtrack",
        "comment": "TETR.IO BGM · withdrawn demo entry",
        "notes": "Withdrawn with a large embedded PNG cover; tests archive + cover cache.",
    },
    {
        "id": "09_kvk_honemi_ni_shimiiru_karasukaze",
        "filename": "09_kvk_honemi_ni_shimiiru_karasukaze.mp3",
        "source": "TETR.IO BGM/honemi-ni-shimiiru-karasukaze.mp3",
        "status": "published",
        "cover": "generated",
        "title": "骨身に染み入るカラス風",
        "artists": ["KVK"],
        "album": "HURT RECORD",
        "album_artist": "HURT RECORD",
        "track_number": None,
        "disc_number": None,
        "year": None,
        "genre": "Soundtrack",
        "comment": "TETR.IO BGM · generated sleeve cover for demo",
        "notes": "Source had no cover and missing track/disc/year; generated sleeve embedded.",
    },
    {
        "id": "10_untagged_eyecatch",
        "filename": "10_untagged_eyecatch.mp3",
        "source": "Made-in-Abyss-OST/Movie/2020 - Marulk-chan no Nichijou Original Soundtrack/20. Eyecatch.mp3",
        "status": "unpublished",
        "strip": True,
        "cover": "none",
        "notes": "Untagged mp3: all tags and cover stripped on the copy; unpublished, no cover.",
    },
    {
        "id": "11_kevin_penkin_field_of_eternal_fortunes",
        "filename": "11_kevin_penkin_field_of_eternal_fortunes.mp3",
        "source": "Made-in-Abyss-OST/Movie/2020 - Made in Abyss Original Soundtrack 2/Disc 1/04. Field of Eternal Fortunes.mp3",
        "status": "published",
        "cover": "embedded",
        "title": "Field of Eternal Fortunes",
        "artists": ["Kevin Penkin"],
        "album": "劇場版 メイドインアビス 深き魂の黎明 オリジナルサウンドトラック",
        "album_artist": "Kevin Penkin",
        "track_number": "4/15",
        "disc_number": "1/2",
        "year": "2020",
        "genre": "Soundtrack",
        "comment": "Made in Abyss OST 2 · curated demo copy",
        "notes": "Second Kevin Penkin cue; same album as the long-title track.",
    },
    {
        "id": "12_bach_goldberg_variations_5",
        "filename": "12_bach_goldberg_variations_5.flac",
        "source": "Classical/Bach/Bach - The Goldberg Variations (Glenn Gould, piano, 1982)/A06 Variations 5.flac",
        "status": "published",
        "cover": "embedded",
        "title": "Variations 5",
        "artists": ["Johann Sebastian Bach"],
        "album": "The Goldberg Variations",
        "album_artist": "Glenn Gould",
        "track_number": "6/32",
        "disc_number": "1/1",
        "year": "1982",
        "genre": "Classical",
        "comment": "Glenn Gould, piano · 1981 recording, 1982 release · curated demo copy",
        "notes": "FLAC with embedded JPEG cover; published via copy path (no transcode).",
    },
    {
        "id": "13_bach_goldberg_variations_6",
        "filename": "13_bach_goldberg_variations_6.flac",
        "source": "Classical/Bach/Bach - The Goldberg Variations (Glenn Gould, piano, 1982)/A07 Variations 6.flac",
        "status": "withdrawn",
        "cover": "embedded",
        "title": "Variations 6",
        "artists": ["Johann Sebastian Bach"],
        "album": "The Goldberg Variations",
        "album_artist": "Glenn Gould",
        "track_number": "7/32",
        "disc_number": "1/1",
        "year": "1982",
        "genre": "Classical",
        "comment": "Glenn Gould, piano · withdrawn demo entry",
        "notes": "Withdrawn FLAC: archived file + 410; tests FLAC archive handling.",
    },
    {
        "id": "14_untagged_lai_qu_manbo",
        "filename": "14_untagged_lai_qu_manbo.wav",
        "source": "Hachimi/来去曼波.wav",
        "status": "unpublished",
        "strip": True,
        "cover": "none",
        "notes": "Untagged WAV (10.5 s, 48 kHz stereo); unpublished, no cover.",
    },
    {
        "id": "15_hachimi_ai_ha_zhi_cheng",
        "filename": "15_hachimi_ai_ha_zhi_cheng.wav",
        "source": "Hachimi/爱哈之城🎵.wav",
        "status": "published",
        "cover": "generated",
        "title": "爱哈之城 🎵",
        "artists": ["Hachimi"],
        "album": "哈基米音乐合集",
        "album_artist": "Hachimi",
        "track_number": "1/3",
        "disc_number": "1/1",
        "year": "2025",
        "genre": "Meme",
        "comment": "WAV source · published by transcoding to FLAC · generated sleeve cover",
        "notes": "WAV source gets tagged via WAVE ID3 + generated cover; publishing transcodes.",
    },
    {
        "id": "16_meme_quan_shi_zui_shou_huan_ying",
        "filename": "16_meme_quan_shi_zui_shou_huan_ying.wav",
        "source": "memes/memes/《谁是最受欢迎的小曲》.wav",
        "status": "unpublished",
        "cover": "generated",
        "title": "谁是最受欢迎的小曲",
        "artists": ["Hachimi"],
        "album": "哈基米音乐合集",
        "album_artist": "Hachimi",
        "track_number": "2/3",
        "disc_number": "1/1",
        "year": "2025",
        "genre": "Meme",
        "comment": "WAV source · left unpublished to show the transcode badge",
        "notes": "Tagged WAV with generated cover; unpublished (transcode on publish).",
    },
]

PALETTES = [
    ((14, 12, 11), (242, 233, 216), (255, 75, 38), (200, 240, 75)),
    ((241, 233, 218), (21, 18, 16), (255, 75, 38), (26, 58, 44)),
    ((18, 26, 24), (232, 226, 210), (200, 240, 75), (255, 75, 38)),
    ((35, 14, 12), (244, 232, 214), (255, 75, 38), (120, 170, 150)),
]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_sleeve_png(seed: str, size: int = 512) -> bytes:
    """Deterministic 512x512 RGB generative sleeve art (pure stdlib)."""
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    variant = digest[0] % 4
    bg, fg, accent, accent2 = PALETTES[variant]
    cx = size * (0.36 + (digest[1] / 255.0) * 0.28)
    cy = size * (0.36 + (digest[2] / 255.0) * 0.28)
    major_radius = 0.34 + (digest[3] / 255.0) * 0.08
    stripes = 12 + digest[4] % 12
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        ny = y / size
        for x in range(size):
            nx = x / size
            dx = nx - cx / size
            dy = ny - cy / size
            radius = math.sqrt(dx * dx + dy * dy)
            if variant == 0:
                color = fg if int(radius * stripes) % 2 else bg
                if radius < major_radius * 0.38:
                    color = accent
                if radius < 0.035:
                    color = bg
                if abs(nx - 0.82) < 0.015 and 0.12 < ny < 0.88:
                    color = accent2
            elif variant == 1:
                color = bg if ny < 0.58 else fg
                if radius < major_radius * 0.55:
                    color = accent
                if 0.62 < ny < 0.66:
                    color = accent2
                if abs(nx - 0.5) < 0.004:
                    color = bg
            elif variant == 2:
                band = int(ny * stripes)
                color = fg if band % 2 else bg
                if radius < major_radius:
                    color = accent
                    if radius < 0.08:
                        color = bg
                if nx > 0.86:
                    color = accent2 if int(ny * 8) % 2 else fg
            else:
                color = bg if ((x // 32) + (y // 32)) % 2 else fg
                if radius < major_radius * 0.62:
                    color = accent
                if abs(dx) + abs(dy) < 0.09:
                    color = accent2
                if 0.12 < ny < 0.16:
                    color = accent
            rows.extend(color)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


def ffprobe_audio(path: Path) -> dict:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "format=format_name,duration:stream=codec_name,sample_rate,channels",
            "-of",
            "json",
            str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {result.stderr.decode('utf-8', 'replace')}")
    payload = json.loads(result.stdout.decode("utf-8"))
    fmt = payload.get("format", {})
    streams = payload.get("streams", [])
    stream = streams[0] if streams else {}
    duration = float(fmt.get("duration", 0.0) or 0.0)
    return {
        "format": fmt.get("format_name", ""),
        "codec": stream.get("codec_name", ""),
        "sample_rate": int(stream.get("sample_rate", 0) or 0),
        "channels": int(stream.get("channels", 0) or 0),
        "duration": round(duration, 6),
        "duration_seconds": int(math.ceil(duration - 1e-9)) if duration > 0 else 0,
    }


def norm_track_number(raw: str | None) -> str | None:
    if raw is None:
        return None
    head = str(raw).split("/", 1)[0].strip()
    return head or None


def norm_year(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    return text[:4] if len(text) >= 4 and text[:4].isdigit() else (text or None)


def _extract_cover_from_target(target: Path, suffix: str) -> tuple[str, bytes] | None:
    try:
        if suffix == ".mp3":
            from mutagen.id3 import ID3

            tags = ID3(str(target))
            apics = tags.getall("APIC")
            if apics:
                apic = apics[0]
                return apic.mime, bytes(apic.data)
        elif suffix == ".flac":
            from mutagen.flac import FLAC

            audio = FLAC(str(target))
            if audio.pictures:
                pic = audio.pictures[0]
                return pic.mime, bytes(pic.data)
        elif suffix == ".wav":
            from mutagen.wave import WAVE

            wave = WAVE(str(target))
            if wave.tags is not None:
                apics = wave.tags.getall("APIC")
                if apics:
                    apic = apics[0]
                    return apic.mime, bytes(apic.data)
    except Exception:
        return None
    return None


def _image_info(data: bytes) -> tuple[str, str, int, int]:
    """Return (mime, ext, width, height) for PNG/JPEG bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        width, height = struct.unpack(">II", data[16:24])
        return "image/png", "png", width, height
    if data.startswith(b"\xff\xd8"):
        idx = 2
        width = height = 0
        while idx + 9 < len(data):
            if data[idx] != 0xFF:
                idx += 1
                continue
            marker = data[idx + 1]
            if marker in (0xD8, 0xD9):
                idx += 2
                continue
            length = int.from_bytes(data[idx + 2 : idx + 4], "big")
            if marker in (0xC0, 0xC1, 0xC2):
                height = int.from_bytes(data[idx + 5 : idx + 7], "big")
                width = int.from_bytes(data[idx + 7 : idx + 9], "big")
                break
            idx += 2 + length
        return "image/jpeg", "jpg", width, height
    return "application/octet-stream", "bin", 0, 0


def _id3_frames(spec: dict, cover: tuple[str, bytes] | None) -> list:
    from mutagen.id3 import APIC, COMM, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK

    frames: list = [
        TIT2(encoding=3, text=[spec["title"]]),
        TPE1(encoding=3, text=list(spec["artists"])),
        TPE2(encoding=3, text=[spec["album_artist"]]),
        TALB(encoding=3, text=[spec["album"]]),
        TCON(encoding=3, text=[spec["genre"]]),
    ]
    if spec.get("comment"):
        frames.append(COMM(encoding=3, lang="eng", desc="", text=[spec["comment"]]))
    if spec.get("track_number"):
        frames.append(TRCK(encoding=3, text=[str(spec["track_number"])]))
    if spec.get("disc_number"):
        frames.append(TPOS(encoding=3, text=[str(spec["disc_number"])]))
    if spec.get("year"):
        frames.append(TDRC(encoding=3, text=[str(spec["year"])]))
    if cover is not None:
        mime, data = cover
        frames.append(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
    return frames


def _strip_tags(target: Path, suffix: str) -> None:
    if suffix == ".mp3":
        from mutagen.id3 import ID3, ID3NoHeaderError

        try:
            ID3(str(target)).delete(str(target), delete_v1=True, delete_v2=True)
        except ID3NoHeaderError:
            pass
    elif suffix == ".flac":
        from mutagen.flac import FLAC

        audio = FLAC(str(target))
        audio.clear_pictures()
        audio.delete()
        audio.save()
        audio = FLAC(str(target))
        audio.clear_pictures()
        audio.delete()
    elif suffix == ".wav":
        from mutagen.wave import WAVE

        wave = WAVE(str(target))
        if wave.tags is not None:
            wave.delete()


def apply_metadata(target: Path, spec: dict) -> dict:
    """Rewrite tags/cover on the copy. Returns cover info dict."""
    suffix = target.suffix.lower()
    if spec.get("strip"):
        _strip_tags(target, suffix)
        return {"source": "none", "mime": None, "bytes": 0, "width": 0, "height": 0}

    cover_bytes: bytes | None = None
    cover_source = spec.get("cover", "embedded")
    if cover_source == "embedded":
        extracted = _extract_cover_from_target(target, suffix)
        if extracted is None:
            raise RuntimeError(f"no embedded cover to keep for {target.name}")
        cover_mime, cover_bytes = extracted
    elif cover_source == "generated":
        cover_bytes = build_sleeve_png(f"demo-sleeve:{spec['id']}")
        cover_mime = "image/png"
    elif cover_source == "none":
        cover_mime = ""
    else:
        raise RuntimeError(f"unknown cover source {cover_source!r} for {target.name}")

    mime_info, _ext, width, height = (
        _image_info(cover_bytes) if cover_bytes is not None else ("", "", 0, 0)
    )
    if cover_bytes is not None and cover_source == "embedded":
        cover_mime = mime_info or cover_mime
    cover = (cover_mime, cover_bytes) if cover_bytes is not None else None

    if suffix == ".mp3":
        from mutagen.id3 import ID3, ID3NoHeaderError

        try:
            ID3(str(target)).delete(str(target), delete_v1=True, delete_v2=True)
        except ID3NoHeaderError:
            pass
        tags = ID3()
        for frame in _id3_frames(spec, cover):
            tags.add(frame)
        tags.update_to_v24()
        tags.save(str(target), v2_version=4)
    elif suffix == ".flac":
        from mutagen.flac import FLAC, Picture

        audio = FLAC(str(target))
        for key in list(audio.keys()):
            del audio[key]
        audio.clear_pictures()
        audio["title"] = spec["title"]
        audio["artist"] = list(spec["artists"])
        audio["album"] = spec["album"]
        audio["albumartist"] = spec["album_artist"]
        audio["genre"] = spec["genre"]
        if spec.get("comment"):
            audio["comment"] = spec["comment"]
        if spec.get("track_number"):
            raw = str(spec["track_number"])
            if "/" in raw:
                number, total = raw.split("/", 1)
                audio["tracknumber"] = number
                audio["tracktotal"] = total
            else:
                audio["tracknumber"] = raw
        if spec.get("disc_number"):
            raw = str(spec["disc_number"])
            if "/" in raw:
                number, total = raw.split("/", 1)
                audio["discnumber"] = number
                audio["disctotal"] = total
            else:
                audio["discnumber"] = raw
        if spec.get("year"):
            audio["date"] = str(spec["year"])
        if cover is not None:
            picture = Picture()
            picture.type = 3
            picture.mime = cover_mime
            picture.desc = "Cover"
            picture.width = width
            picture.height = height
            picture.depth = 24
            picture.data = cover_bytes
            audio.add_picture(picture)
        audio.save()
    elif suffix == ".wav":
        from mutagen.wave import WAVE

        wave = WAVE(str(target))
        if wave.tags is not None:
            wave.delete()
        wave = WAVE(str(target))
        wave.add_tags()
        for frame in _id3_frames(spec, cover):
            wave.tags.add(frame)
        wave.tags.update_to_v24()
        wave.save()
    else:
        raise RuntimeError(f"unsupported demo format {suffix}")

    return {
        "source": cover_source,
        "mime": cover_mime if cover_bytes is not None else None,
        "bytes": len(cover_bytes) if cover_bytes is not None else 0,
        "width": width,
        "height": height,
    }


def expected_metadata(spec: dict) -> dict:
    if spec.get("strip"):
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
    return {
        "title": spec["title"],
        "artists": list(spec["artists"]),
        "album": spec["album"],
        "album_artist": spec["album_artist"],
        "track_number": norm_track_number(spec.get("track_number")),
        "disc_number": norm_track_number(spec.get("disc_number")),
        "year": norm_year(spec.get("year")),
        "genre": spec["genre"],
        "comment": spec.get("comment", ""),
    }


def guard_output_paths() -> None:
    resolved_repo = REPO_ROOT.resolve()
    if DEMO_DIR.resolve().parent != resolved_repo:
        raise RuntimeError(f"demo dir escaped workspace: {DEMO_DIR}")
    if MUSIC_DIR.resolve() != (DEMO_DIR / "music").resolve():
        raise RuntimeError(f"unexpected music dir: {MUSIC_DIR}")


def build_manifest(source_root: Path) -> dict:
    tracks: list[dict] = []
    seen_hashes: set[str] = set()
    for spec in TRACKS:
        source_path = source_root / spec["source"]
        if not source_path.is_file():
            raise FileNotFoundError(
                f"demo source missing: {source_path} (expected under {source_root})"
            )
        target = MUSIC_DIR / spec["filename"]
        shutil.copyfile(source_path, target)
        cover_info = apply_metadata(target, spec)
        probe = ffprobe_audio(target)
        digest = sha256_file(target)
        if digest in seen_hashes:
            raise RuntimeError(f"duplicate demo content: {target.name}")
        seen_hashes.add(digest)
        size = target.stat().st_size
        tracks.append(
            {
                "id": spec["id"],
                "file": spec["filename"],
                "path": f"demo/music/{spec['filename']}",
                "source": f"~/Music/{spec['source']}",
                "format": target.suffix.lstrip("."),
                "size": size,
                "sha256": digest,
                "duration": probe["duration"],
                "duration_seconds": probe["duration_seconds"],
                "audio": {
                    "format_name": probe["format"],
                    "codec": probe["codec"],
                    "sample_rate": probe["sample_rate"],
                    "channels": probe["channels"],
                },
                "metadata": expected_metadata(spec),
                "tags_written": {
                    "title": None if spec.get("strip") else spec.get("title"),
                    "artists": [] if spec.get("strip") else list(spec.get("artists", [])),
                    "album": None if spec.get("strip") else spec.get("album"),
                    "album_artist": None if spec.get("strip") else spec.get("album_artist"),
                    "track_number_raw": None if spec.get("strip") else spec.get("track_number"),
                    "disc_number_raw": None if spec.get("strip") else spec.get("disc_number"),
                    "year_raw": None if spec.get("strip") else spec.get("year"),
                    "genre": None if spec.get("strip") else spec.get("genre"),
                    "comment": None if spec.get("strip") else spec.get("comment"),
                },
                "cover": cover_info,
                "untagged": bool(spec.get("strip")),
                "intended_status": spec["status"],
                "source_invalid_after_publish": bool(spec.get("source_invalid_after_publish")),
                "notes": spec.get("notes", ""),
            }
        )
    total_bytes = sum(item["size"] for item in tracks)
    published = [t["id"] for t in tracks if t["intended_status"] == "published"]
    withdrawn = [t["id"] for t in tracks if t["intended_status"] == "withdrawn"]
    unpublished = [t["id"] for t in tracks if t["intended_status"] == "unpublished"]
    invalid = [t["id"] for t in tracks if t["source_invalid_after_publish"]]
    return {
        "version": 1,
        "generated_by": "tools/prepare_demo.py",
        "description": (
            "Curated workspace demo library copied from ~/Music. Original files are "
            "never modified; tags and covers are curated on these copies."
        ),
        "music_dir": "demo/music",
        "track_count": len(tracks),
        "total_bytes": total_bytes,
        "total_megabytes": round(total_bytes / (1024 * 1024), 2),
        "format_counts": {
            ext: sum(1 for t in tracks if t["format"] == ext)
            for ext in ("mp3", "flac", "wav")
        },
        "status_counts": {
            "published": len(published),
            "withdrawn": len(withdrawn),
            "unpublished": len(unpublished),
        },
        "seed_plan": {
            "published": published,
            "withdrawn": withdrawn,
            "unpublished": unpublished,
            "source_invalid_after_publish": invalid,
            "withdraw_after_publish_first": True,
            "expected_counts_after_seed": {
                "all": len(tracks),
                "published": len(published),
                "withdrawn": len(withdrawn),
                "unpublished": len(unpublished),
                "source_invalid": len(invalid),
            },
            "demo_password": "netmusic-demo-2026",
        },
        "tracks": tracks,
    }


def format_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.2f} MB"
    return f"{size / 1024:.0f} KB"


STATUS_LABEL = {
    "published": "published",
    "withdrawn": "withdrawn",
    "unpublished": "unpublished",
}


def build_readme(manifest: dict) -> str:
    lines: list[str] = []
    lines.append("# NetMusic-Player Demo Library")
    lines.append("")
    lines.append(
        "Curated demo library: **16 real, small audio tracks** copied from `~/Music` "
        "into `demo/music/`. The originals under `~/Music` are never modified, moved "
        "or deleted; tags and covers are repaired/enriched on these workspace copies "
        "with `mutagen` by `tools/prepare_demo.py`."
    )
    lines.append("")
    lines.append(
        f"Total size: **{format_size(manifest['total_bytes'])}** "
        f"({manifest['format_counts']['mp3']} mp3, "
        f"{manifest['format_counts']['flac']} flac, "
        f"{manifest['format_counts']['wav']} wav). "
        "Intended seed state: "
        f"**{manifest['status_counts']['published']} published**, "
        f"**{manifest['status_counts']['withdrawn']} withdrawn**, "
        f"**{manifest['status_counts']['unpublished']} unpublished**, "
        "with 1 published entry turned source-invalid by the seed script."
    )
    lines.append("")
    lines.append("## Curated tracks")
    lines.append("")
    lines.append(
        "| # | File | Title | Artists | Album | Format | Size | Intended state | Notes |"
    )
    lines.append("|---|------|-------|---------|-------|--------|------|----------------|-------|")
    for index, track in enumerate(manifest["tracks"], start=1):
        meta = track["metadata"]
        title = meta["title"] or "*(untagged)*"
        artists = ", ".join(meta["artists"]) if meta["artists"] else "*(untagged)*"
        album = meta["album"] or "*(none)*"
        state = STATUS_LABEL[track["intended_status"]]
        if track["source_invalid_after_publish"]:
            state += " → source invalid"
        title = title.replace("|", "\\|")
        artists = artists.replace("|", "\\|")
        album = album.replace("|", "\\|")
        notes = str(track["notes"]).replace("|", "\\|")
        lines.append(
            f"| {index} | [{track['file']}](music/{track['file']}) | {title} | {artists} | "
            f"{album} | {track['format']} | {format_size(track['size'])} | {state} | {notes} |"
        )
    lines.append("")
    lines.append("## Demo states and special cases")
    lines.append("")
    lines.append(
        "- **Published (10)**: `01`, `02`, `03`, `04`, `05`, `06`, `09`, `11`, `12`, `15`. "
        "`mp3`/`flac` sources publish via copy; the tagged WAV (`15`) transcodes to FLAC."
    )
    lines.append(
        "- **Withdrawn (3)**: `07` (mp3), `08` (mp3, large PNG cover), `13` (flac). "
        "They return `410` on `/s/<short_hash>`, keep their archive file, and remain printable."
    )
    lines.append(
        "- **Unpublished (3)**: `10` (untagged mp3), `14` (untagged WAV), "
        "`16` (tagged WAV, transcode badge on publish)."
    )
    lines.append(
        "- **Source-invalid (1)**: `05` is published normally, then `tools/seed_demo.py` "
        "modifies the **copy** at `.demo/library/05_teada_fun_world.mp3` and runs a source "
        "check. The entry stays published and previewable via its published file while "
        "showing the source-invalid warning."
    )
    lines.append(
        "- **Long title (1)**: `04` has an intentionally long title (em dash, 90+ chars) "
        "and a date-form year (`2020-03-25` → `2020`)."
    )
    lines.append(
        "- **Untagged (2)**: `10` (mp3, no tags/cover) and `14` (wav, no tags/cover) "
        "exercise unknown-title / generated-sleeve fallbacks."
    )
    lines.append(
        "- **Covers**: 11 tracks keep embedded art extracted from the source copies "
        "(`01`–`08`, `11`–`13`); `09`, `15`, `16` embed deterministic generated sleeve "
        "PNGs; `10` and `14` have no cover."
    )
    lines.append("")
    lines.append("## Rebuild and verify")
    lines.append("")
    lines.append("```bash")
    lines.append("# rebuild demo/music, demo/manifest.json and this README from ~/Music")
    lines.append(".venv/bin/python tools/prepare_demo.py")
    lines.append("")
    lines.append("# verify demo/music hashes/sizes against demo/manifest.json (no ~/Music needed)")
    lines.append(".venv/bin/python tools/prepare_demo.py --check")
    lines.append("```")
    lines.append("")
    lines.append("## Seed isolated demo runtime and launch")
    lines.append("")
    lines.append("`tools/seed_demo.py` wipes and rebuilds the isolated workspace runtime `.demo/`:")
    lines.append("")
    lines.append(
        "- `.demo/config/config.toml` — isolated config (`storage.data_dir = \"../data\"`)"
    )
    lines.append("- `.demo/data/` — `data.sqlite3`, `published/`, `archived/`, `covers/`, `logs/`")
    lines.append(
        "- `.demo/library/` — a working copy of `demo/music/` that becomes the scanned source"
    )
    lines.append("  folder, so the source-invalid demonstration never mutates `demo/music/`")
    lines.append("")
    lines.append("```bash")
    lines.append("# rebuild .demo from scratch (idempotent; wipes .demo first)")
    lines.append(".venv/bin/python tools/seed_demo.py")
    lines.append("")
    lines.append("# launch the demo server on 127.0.0.1:1919 using the isolated config")
    lines.append(
        "NETMUSIC_PLAYER_CONFIG_DIR=$PWD/.demo/config .venv/bin/python -m netmusic_player serve"
    )
    lines.append("```")
    lines.append("")
    lines.append("- Admin panel: <http://127.0.0.1:1919/admin/> (the admin UI requires the built frontend: `npm --prefix web install && npm --prefix web run build` -> `netmusic_player/static/admin/`; the JSON API and `/s/` work without it)")
    lines.append(
        "- Demo password: `netmusic-demo-2026` (override with `NETMUSIC_DEMO_PASSWORD` when "
        "running `seed_demo.py`; change it later in Settings, or reset via "
        "`NETMUSIC_PLAYER_CONFIG_DIR=$PWD/.demo/config .venv/bin/python -m netmusic_player reset-password`)"
    )
    lines.append("- Seed summary and per-track IDs/hashes: `.demo/seed-report.json`")
    lines.append("- Everything is isolated: `~/.config/netmusic-player` and `~/.local/share/netmusic-player` are never touched; deleting `.demo/` leaves no trace.")
    lines.append("")
    lines.append("## Manifest")
    lines.append("")
    lines.append(
        "`demo/manifest.json` is the machine-readable source of truth for the demo: "
        "per-track metadata, written tags, cover info, SHA-256, duration, intended status, "
        "source-invalid target, and the seed plan consumed by `tools/seed_demo.py`."
    )
    lines.append("")
    return "\n".join(lines)


def check_demo() -> int:
    if not MANIFEST_PATH.is_file():
        print(f"manifest missing: {MANIFEST_PATH}", file=sys.stderr)
        return 1
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    errors: list[str] = []
    expected_files = set()
    for track in manifest.get("tracks", []):
        target = MUSIC_DIR / track["file"]
        expected_files.add(track["file"])
        if not target.is_file():
            errors.append(f"missing file: {track['file']}")
            continue
        actual_size = target.stat().st_size
        actual_hash = sha256_file(target)
        if actual_size != track["size"]:
            errors.append(
                f"size mismatch for {track['file']}: {actual_size} != {track['size']}"
            )
        if actual_hash != track["sha256"]:
            errors.append(f"sha256 mismatch for {track['file']}")
    if MUSIC_DIR.is_dir():
        extra = sorted(
            p.name
            for p in MUSIC_DIR.iterdir()
            if p.is_file() and p.name not in expected_files
        )
        if extra:
            errors.append(f"unexpected extra files in demo/music: {extra}")
    else:
        errors.append("demo/music directory missing")
    if errors:
        for err in errors:
            print(f"CHECK FAILED: {err}", file=sys.stderr)
        return 1
    print(
        f"OK: {len(manifest['tracks'])} demo tracks match demo/manifest.json "
        f"({format_size(manifest['total_bytes'])})"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Curate the workspace demo library from ~/Music.")
    parser.add_argument(
        "--source-root",
        default=str(DEFAULT_SOURCE_ROOT),
        help="directory containing the original music (default: ~/Music)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify demo/music against demo/manifest.json without writing anything",
    )
    args = parser.parse_args(argv)
    guard_output_paths()

    if args.check:
        return check_demo()

    source_root = Path(args.source_root).expanduser().resolve()
    if not source_root.is_dir():
        print(f"source root not found: {source_root}", file=sys.stderr)
        return 1
    guard_output_paths()
    if MUSIC_DIR.exists():
        shutil.rmtree(MUSIC_DIR)
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    DEMO_DIR.mkdir(parents=True, exist_ok=True)

    manifest = build_manifest(source_root)
    if manifest["total_bytes"] > MAX_TOTAL_BYTES:
        print(
            f"warning: demo audio is {format_size(manifest['total_bytes'])}, "
            f"above the ~80 MB budget",
            file=sys.stderr,
        )
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    README_PATH.write_text(build_readme(manifest), encoding="utf-8")

    print(
        f"Prepared {manifest['track_count']} demo tracks in demo/music "
        f"({format_size(manifest['total_bytes'])}): "
        f"{manifest['format_counts']['mp3']} mp3, "
        f"{manifest['format_counts']['flac']} flac, "
        f"{manifest['format_counts']['wav']} wav"
    )
    print(
        "Statuses: "
        f"{manifest['status_counts']['published']} published, "
        f"{manifest['status_counts']['withdrawn']} withdrawn, "
        f"{manifest['status_counts']['unpublished']} unpublished, "
        f"{len(manifest['seed_plan']['source_invalid_after_publish'])} source-invalid after seed"
    )
    for track in manifest["tracks"]:
        cover = track["cover"]
        print(
            f"  {track['file']}: {track['format']} {format_size(track['size'])}, "
            f"cover={cover['source']} ({cover['bytes']} B), status={track['intended_status']}"
            + (" [source-invalid after seed]" if track["source_invalid_after_publish"] else "")
        )
    print(f"Wrote {MANIFEST_PATH.relative_to(REPO_ROOT)} and {README_PATH.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
