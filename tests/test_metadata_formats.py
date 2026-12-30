"""Metadata extraction across format families and copy-rule edge cases."""

from __future__ import annotations

import shutil

import pytest
from mutagen.id3 import COMM, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis
from mutagen.wave import WAVE

from support import (
    add_track,
    add_track_ok,
    audio_stream,
    ffprobe,
    get_track,
    make_tone,
    publish_and_wait,
    sha256_file,
)


def test_wav_id3_metadata(auth_client, test_root):
    path = make_tone(test_root / "tagged.wav", seconds=1.0, sample_rate=44100)
    wave = WAVE(str(path))
    wave.add_tags()
    wave.tags.add(TIT2(encoding=3, text="Wav 标题"))
    wave.tags.add(TPE1(encoding=3, text=["Wav 甲", "Wav 乙"]))
    wave.tags.add(TALB(encoding=3, text="Wav Album"))
    wave.tags.add(TPE2(encoding=3, text="Wav Album Artist"))
    wave.tags.add(TRCK(encoding=3, text="2/8"))
    wave.tags.add(TPOS(encoding=3, text="1/2"))
    wave.tags.add(TDRC(encoding=3, text="2018-05-06"))
    wave.tags.add(TCON(encoding=3, text="Folk"))
    wave.tags.add(COMM(encoding=3, lang="eng", desc="", text="Wav comment"))
    wave.save()

    response = add_track(auth_client, path)
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    meta = track["metadata"]
    assert meta["title"] == "Wav 标题"
    assert meta["artists"] == ["Wav 甲", "Wav 乙"]
    assert meta["album"] == "Wav Album"
    assert meta["album_artist"] == "Wav Album Artist"
    assert meta["track_number"] == "2"
    assert meta["disc_number"] == "1"
    assert meta["year"] == "2018"
    assert meta["genre"] == "Folk"
    assert meta["comment"] == "Wav comment"
    assert meta["duration_seconds"] == 1
    assert meta["format"] == "wav"
    assert track["source_ext"] == "wav"
    assert track["publish_mode"] == "transcode"
    assert track["preview_available"] is True


def test_ogg_vorbis_metadata_and_preview(auth_client, test_root):
    path = make_tone(test_root / "tagged.ogg", seconds=1.0, sample_rate=44100)
    ogg = OggVorbis(str(path))
    ogg["title"] = "Ogg 标题"
    ogg["artist"] = ["Ogg 甲", "Ogg 乙"]
    ogg["album"] = "Ogg Album"
    ogg["albumartist"] = "Ogg AA"
    ogg["tracknumber"] = "5/9"
    ogg["discnumber"] = "2/3"
    ogg["date"] = "2019"
    ogg["genre"] = "Jazz"
    ogg["comment"] = "Ogg note"
    ogg.save()

    response = add_track(auth_client, path)
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    meta = track["metadata"]
    assert meta["title"] == "Ogg 标题"
    assert meta["artists"] == ["Ogg 甲", "Ogg 乙"]
    assert meta["album"] == "Ogg Album"
    assert meta["album_artist"] == "Ogg AA"
    assert meta["track_number"] == "5"
    assert meta["disc_number"] == "2"
    assert meta["year"] == "2019"
    assert meta["genre"] == "Jazz"
    assert meta["comment"] == "Ogg note"
    assert meta["duration_seconds"] == 1
    assert meta["format"] == "ogg"
    assert meta["codec"] == "vorbis"
    assert track["source_ext"] == "ogg"
    assert track["preview_available"] is True
    preview = auth_client.get(f"/api/tracks/{track['id']}/audio")
    assert preview.status_code == 200
    assert preview.content == path.read_bytes()
    assert preview.headers["content-type"].startswith("audio/ogg")


def test_m4a_mp4_metadata_and_preview(auth_client, test_root):
    path = make_tone(test_root / "tagged.m4a", seconds=1.0, sample_rate=44100)
    mp4 = MP4(str(path))
    mp4["\xa9nam"] = ["M4A 标题"]
    mp4["\xa9ART"] = ["M4A 甲", "M4A 乙"]
    mp4["\xa9alb"] = ["M4A Album"]
    mp4["aART"] = ["M4A AA"]
    mp4["\xa9day"] = ["2020-01-02"]
    mp4["trkn"] = [(4, 10)]
    mp4["disk"] = [(2, 3)]
    mp4["\xa9gen"] = ["Rock"]
    mp4["\xa9cmt"] = ["M4A note"]
    mp4.save()

    response = add_track(auth_client, path)
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    meta = track["metadata"]
    assert meta["title"] == "M4A 标题"
    assert meta["artists"] == ["M4A 甲", "M4A 乙"]
    assert meta["album"] == "M4A Album"
    assert meta["album_artist"] == "M4A AA"
    assert meta["track_number"] == "4"
    assert meta["disc_number"] == "2"
    assert meta["year"] == "2020"
    assert meta["genre"] == "Rock"
    assert meta["comment"] == "M4A note"
    assert meta["duration_seconds"] == 1
    assert meta["codec"] == "aac"
    assert meta["format"]
    assert track["source_ext"] == "m4a"
    assert track["preview_available"] is True
    preview = auth_client.get(f"/api/tracks/{track['id']}/audio")
    assert preview.status_code == 200
    assert preview.content == path.read_bytes()
    assert preview.headers["content-type"].startswith("audio/mp4")


def test_garbage_tags_are_tolerated(auth_client, audio, test_root):
    path = audio.path("tagged_mp3")
    tags = ID3(str(path))
    tags.add(TRCK(encoding=3, text="abc/xyz"))
    tags.add(TDRC(encoding=3, text="not-a-date"))
    tags.add(TCON(encoding=3, text="???"))
    tags.add(TPE1(encoding=3, text=["A", "B", "C"]))
    tags.save(str(path))

    response = add_track(auth_client, path)
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    meta = track["metadata"]
    assert meta["title"] == "午夜压片机 Midnight Pressing Test"
    assert meta["duration_seconds"] == 2
    assert meta["artists"] == ["A", "B", "C"]
    assert meta["format"] == "mp3"
    # Garbage numeric-ish tags must not crash; they normalize to strings or empty/None.
    assert meta["track_number"] in (None, "", "abc/xyz", "abc")
    assert meta["year"] in (None, "", "not-a-date")


def test_copy_rule_requires_ext_format_codec_match(auth_client, audio, test_root, tmp_path):
    # FLAC bytes with .mp3 extension: format/codec are flac, so it must transcode.
    mislabeled_mp3 = test_root / "flac-content.mp3"
    shutil.copy2(audio.path("tagged_flac"), mislabeled_mp3)
    response = add_track(auth_client, mislabeled_mp3)
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    assert track["source_ext"] == "mp3"
    assert track["source_format"] == "flac"
    assert track["source_codec"] == "flac"
    assert track["publish_mode"] == "transcode"
    job = publish_and_wait(auth_client, [track["id"]])
    item = job["items"][0]
    assert item["status"] == "success", item
    assert item["will_transcode"] is True
    published = get_track(auth_client, track["id"])
    assert published["published_ext"] == "flac"
    out_file = auth_client.app.state.store.data_dir / "published" / f"{item['short_hash']}.flac"
    assert out_file.is_file()
    assert out_file.read_bytes() != mislabeled_mp3.read_bytes()
    assert audio_stream(ffprobe(out_file))["codec_name"] == "flac"

    # MP3 bytes with .flac extension must also transcode.
    mislabeled_flac = test_root / "mp3-content.flac"
    shutil.copy2(audio.path("tagged_mp3"), mislabeled_flac)
    response = add_track(auth_client, mislabeled_flac)
    assert response.status_code == 200, response.text
    track2 = response.json()["track"]
    assert track2["source_ext"] == "flac"
    assert track2["source_format"] == "mp3"
    assert track2["source_codec"] == "mp3"
    assert track2["publish_mode"] == "transcode"
    job2 = publish_and_wait(auth_client, [track2["id"]])
    item2 = job2["items"][0]
    assert item2["status"] == "success", item2
    assert item2["will_transcode"] is True
    published2 = get_track(auth_client, track2["id"])
    assert published2["published_ext"] == "flac"
    assert published2["published_sha256"] == sha256_file(
        auth_client.app.state.store.data_dir / "published" / f"{item2['short_hash']}.flac"
    )


def test_single_file_add_requires_scan_extension(auth_client, audio):
    # valid audio bytes with a non-whitelisted extension must be rejected
    path = audio.dest_root / "valid.mp3.bak"
    shutil.copy2(audio.path("tagged_mp3"), path)
    response = add_track(auth_client, path)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "not_audio_file"
