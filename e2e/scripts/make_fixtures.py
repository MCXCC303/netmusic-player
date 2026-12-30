#!/usr/bin/env python3
"""Prepare self-contained E2E audio fixtures inside e2e/.e2e/fixtures.

Uses the shared deterministic generator in tools/audio_fixtures.py for the core
set, then adds a few distinct extra files used by publish-failure and screenshot
scenarios. Requires ffmpeg + mutagen via the project .venv Python.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.audio_fixtures import ensure_audio_fixtures  # noqa: E402


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr[-2000:]}")


def make_mp3(path: Path, *, freq: int, seconds: float, title: str, artist: str, album: str, track: str, year: str, bitrate: str = "160k") -> None:
    from mutagen.id3 import ID3, ID3NoHeaderError, TIT2, TPE1, TALB, TRCK, TDRC, TCON

    run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}:sample_rate=44100",
        "-c:a", "libmp3lame", "-b:a", bitrate, str(path),
    ])
    try:
        tags = ID3(str(path))
    except ID3NoHeaderError:
        tags = ID3()
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text=artist))
    tags.add(TALB(encoding=3, text=album))
    tags.add(TRCK(encoding=3, text=track))
    tags.add(TDRC(encoding=3, text=year))
    tags.add(TCON(encoding=3, text="Electronic"))
    tags.save(str(path))


def ensure_extra(dest: Path, extra: Path, with_long: bool) -> dict[str, str]:
    extra.mkdir(parents=True, exist_ok=True)
    result: dict[str, str] = {}

    specs = [
        ("single_song", "single_song.mp3", dict(freq=392, seconds=2.2, title="单曲添加 Single Add", artist="单曲歌手", album="Extra Sessions", track="1/3", year="2024")),
        ("fail_a", "fail_a.mp3", dict(freq=261, seconds=2.0, title="失败曲目 A Will Fail", artist="Broken Source", album="Failure Tests", track="1/2", year="2023")),
        ("fail_b", "fail_b.mp3", dict(freq=294, seconds=2.0, title="失败曲目 B Will Fail", artist="Broken Source", album="Failure Tests", track="2/2", year="2023")),
    ]
    for key, name, kwargs in specs:
        target = extra / name
        if not target.exists():
            make_mp3(target, **kwargs)
        result[key] = str(target)

    if with_long:
        long_wav = extra / "progress_long.wav"
        if not long_wav.exists():
            # Stereo white noise is incompressible, so the FLAC transcode takes
            # long enough to capture the live progress overlay in screenshots.
            run([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "anoisesrc=color=white:amplitude=0.35:sample_rate=44100:duration=150",
                "-ac", "2", "-c:a", "pcm_s16le", str(long_wav),
            ])
        result["progress_long"] = str(long_wav)

    return result


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    with_long = "--with-long" in args
    args = [a for a in args if a != "--with-long"]
    extra_arg = None
    if "--extra" in args:
        i = args.index("--extra")
        extra_arg = args[i + 1]
        del args[i : i + 2]
    dest = Path(args[0]).resolve() if args else (ROOT / "e2e" / ".e2e" / "fixtures")
    extra = Path(extra_arg).resolve() if extra_arg else (dest.parent / "extra")
    dest.mkdir(parents=True, exist_ok=True)
    core = ensure_audio_fixtures(dest)
    extras = ensure_extra(dest, extra, with_long=with_long)
    manifest = {key: str(path) for key, path in core.items()}
    manifest.update(extras)
    (dest.parent / "e2e_fixtures.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for key, path in manifest.items():
        print(f"{key}={path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())