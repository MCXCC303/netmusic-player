"""Publish jobs: copy/transcode, hashes, collisions, cancel, retry, cleanup."""

from __future__ import annotations

import math
import re
import shutil
import sqlite3
import time
from pathlib import Path

import pytest

from support import (
    ADMIN_PASSWORD,
    add_track_ok,
    audio_stream,
    data_log_path,
    db_connect,
    delete_track,
    error_code,
    ffprobe,
    get_job,
    get_track,
    list_tracks,
    login_admin,
    log_has_field,
    make_tone,
    parse_iso,
    post,
    publish_and_wait,
    publish_one,
    running_app,
    sha256_file,
    setup_admin,
    start_job,
    update_settings,
    wait_job,
    wait_until,
    withdraw_track,
)

JOB_KEYS = {
    "id",
    "status",
    "created_at",
    "started_at",
    "finished_at",
    "total",
    "success_count",
    "failed_count",
    "cancelled_count",
    "cancel_requested",
    "transcode",
    "items",
}
ITEM_KEYS = {
    "track_id",
    "title",
    "artist",
    "status",
    "stage",
    "progress",
    "will_transcode",
    "error",
    "error_code",
    "short_hash",
}
TRANSCODE_KEYS = {
    "format",
    "mp3_bitrate_kbps",
    "flac_sample_rate_hz",
    "flac_bits_per_sample",
    "forced",
}


def assert_job_shape(job: dict):
    assert JOB_KEYS <= set(job), JOB_KEYS - set(job)
    assert re.fullmatch(r"[0-9a-f]{32}", job["id"]), job["id"]
    assert job["status"] in {"running", "completed", "cancelled"}
    parse_iso(job["created_at"])
    if job["started_at"] is not None:
        parse_iso(job["started_at"])
    if job["finished_at"] is not None:
        parse_iso(job["finished_at"])
    assert TRANSCODE_KEYS <= set(job["transcode"]), TRANSCODE_KEYS - set(job["transcode"])
    assert isinstance(job["items"], list)
    for item in job["items"]:
        assert ITEM_KEYS <= set(item), ITEM_KEYS - set(item)
        assert item["status"] in {"queued", "running", "success", "failed", "cancelled"}
        assert item["stage"] in {
            "queued",
            "verifying",
            "copying",
            "transcoding",
            "hashing",
            "finalizing",
            "done",
            "failed",
            "cancelled",
        }
        assert 0.0 <= item["progress"] <= 1.0
        assert isinstance(item["will_transcode"], bool)


def data_dir(app) -> Path:
    return app.state.store.data_dir


def tmp_files(app) -> list[Path]:
    tmp = data_dir(app) / "tmp"
    if not tmp.exists():
        return []
    return [p for p in tmp.rglob("*") if p.is_file()]


def published_files(app) -> list[Path]:
    pub = data_dir(app) / "published"
    return [p for p in pub.iterdir() if p.is_file()]


def test_publish_copy_mp3(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id = add_track_ok(auth_client, path)
    response = start_job(auth_client, [track_id])
    assert response.status_code == 200, response.text
    initial = response.json()
    assert_job_shape(initial)
    assert initial["total"] == 1
    assert initial["transcode"]["format"] == "flac"
    assert initial["transcode"]["mp3_bitrate_kbps"] == 320
    assert initial["transcode"]["flac_sample_rate_hz"] == 44100
    assert initial["transcode"]["flac_bits_per_sample"] == 16
    assert initial["transcode"]["forced"] is False
    item0 = initial["items"][0]
    assert item0["track_id"] == track_id
    assert item0["will_transcode"] is False
    assert item0["title"] == "午夜压片机 Midnight Pressing Test"
    assert item0["artist"] == "星野测试"

    job = wait_job(auth_client, initial["id"])
    assert_job_shape(job)
    assert job["status"] == "completed"
    assert job["finished_at"] is not None
    assert job["cancel_requested"] is False
    assert job["success_count"] == 1
    assert job["failed_count"] == 0
    assert job["cancelled_count"] == 0
    item = job["items"][0]
    assert item["status"] == "success"
    assert item["stage"] == "done"
    assert item["progress"] == 1
    assert item["error"] is None
    assert item["error_code"] is None
    short = item["short_hash"]
    assert re.fullmatch(r"[0-9a-f]{16}", short)

    source_hash = sha256_file(path)
    pub_file = data_dir(app) / "published" / f"{short}.mp3"
    assert pub_file.is_file()
    assert pub_file.read_bytes() == path.read_bytes()
    published_hash = sha256_file(pub_file)
    assert published_hash == source_hash
    assert short == published_hash[:16]

    track = get_track(auth_client, track_id)
    assert track["status"] == "published"
    assert track["short_hash"] == short
    assert track["published_sha256"] == published_hash
    assert track["published_ext"] == "mp3"
    assert track["published_at"] is not None
    assert parse_iso(track["published_at"]) is not None
    assert track["duration_seconds"] == 2
    assert track["public_url"] == f"http://127.0.0.1:1919/s/{short}"
    assert track["publish_mode"] == "copy"
    assert tmp_files(app) == []
    assert not any(p.suffix == ".tmp" for p in published_files(app))
    log_text = data_log_path(app).read_text(encoding="utf-8")
    assert "event=publish" in log_text
    assert log_has_field(log_text, "mode", "copy")


def test_publish_copy_flac(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_flac")
    track_id = add_track_ok(auth_client, path)
    job = publish_and_wait(auth_client, [track_id])
    assert job["status"] == "completed"
    item = job["items"][0]
    assert item["status"] == "success"
    assert item["will_transcode"] is False
    short = item["short_hash"]
    pub_file = data_dir(app) / "published" / f"{short}.flac"
    assert pub_file.is_file()
    assert pub_file.read_bytes() == path.read_bytes()
    track = get_track(auth_client, track_id)
    assert track["status"] == "published"
    assert track["published_ext"] == "flac"
    assert track["published_sha256"] == sha256_file(path)
    assert track["short_hash"] == short
    assert track["duration_seconds"] == 2
    assert tmp_files(app) == []
    log_text = data_log_path(app).read_text(encoding="utf-8")
    assert "event=publish" in log_text
    assert log_has_field(log_text, "mode", "copy")


def test_publish_transcode_wav_to_flac_default(auth_client, audio):
    app = auth_client.app
    path = audio.path("untagged_wav")
    track_id = add_track_ok(auth_client, path)
    job = publish_and_wait(auth_client, [track_id])
    assert job["status"] == "completed"
    item = job["items"][0]
    assert item["status"] == "success", item
    assert item["will_transcode"] is True
    assert job["transcode"]["forced"] is False
    short = item["short_hash"]
    pub_file = data_dir(app) / "published" / f"{short}.flac"
    assert pub_file.is_file()
    assert pub_file.read_bytes() != path.read_bytes()
    probe = ffprobe(pub_file)
    stream = audio_stream(probe)
    assert stream["codec_name"] == "flac"
    assert probe["format"]["format_name"].startswith("flac")
    assert int(stream["sample_rate"]) == 44100
    bits = str(stream.get("bits_per_raw_sample") or stream.get("bits_per_sample"))
    assert bits == "16"
    duration = float(probe["format"]["duration"])
    track = get_track(auth_client, track_id)
    assert track["status"] == "published"
    assert track["published_ext"] == "flac"
    assert track["published_sha256"] == sha256_file(pub_file)
    assert track["short_hash"] == sha256_file(pub_file)[:16]
    assert track["duration_seconds"] == math.ceil(duration)
    assert tmp_files(app) == []
    assert "event=publish" in data_log_path(app).read_text(encoding="utf-8")


def test_publish_override_forces_transcode_mp3(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_flac")
    track_id = add_track_ok(auth_client, path)
    override = {"format": "mp3", "mp3_bitrate_kbps": 128}
    response = start_job(auth_client, [track_id], transcode=override)
    assert response.status_code == 200, response.text
    initial = response.json()
    assert initial["transcode"]["format"] == "mp3"
    assert initial["transcode"]["mp3_bitrate_kbps"] == 128
    assert initial["transcode"]["forced"] is True
    assert initial["transcode"]["flac_sample_rate_hz"] == 44100
    assert initial["transcode"]["flac_bits_per_sample"] == 16
    assert initial["items"][0]["will_transcode"] is True
    job = wait_job(auth_client, initial["id"])
    assert job["status"] == "completed"
    item = job["items"][0]
    assert item["status"] == "success", item
    short = item["short_hash"]
    pub_file = data_dir(app) / "published" / f"{short}.mp3"
    assert pub_file.is_file()
    assert not (data_dir(app) / "published" / f"{short}.flac").exists()
    probe = ffprobe(pub_file)
    stream = audio_stream(probe)
    assert stream["codec_name"] == "mp3"
    assert probe["format"]["format_name"].startswith("mp3")
    assert int(stream["sample_rate"]) == 44100
    bitrate = int(stream.get("bit_rate") or probe["format"].get("bit_rate"))
    assert 100_000 <= bitrate <= 160_000
    duration = float(probe["format"]["duration"])
    track = get_track(auth_client, track_id)
    assert track["status"] == "published"
    assert track["published_ext"] == "mp3"
    assert track["published_sha256"] == sha256_file(pub_file)
    assert track["short_hash"] == short
    assert track["duration_seconds"] == math.ceil(duration)
    # publish_mode is intrinsic to source (flac -> copy) per contract
    assert track["publish_mode"] == "copy"
    assert tmp_files(app) == []


def test_publish_override_flac_24bit_48k(auth_client, audio, test_root):
    app = auth_client.app
    long_path = make_tone(test_root / "late.wav", seconds=1.0, sample_rate=48000, channels=2)
    track_id = add_track_ok(auth_client, long_path)
    job = publish_and_wait(
        auth_client,
        [track_id],
        transcode={"format": "flac", "flac_sample_rate_hz": 48000, "flac_bits_per_sample": 24},
    )
    assert job["status"] == "completed"
    assert job["transcode"]["forced"] is True
    assert job["transcode"]["flac_sample_rate_hz"] == 48000
    assert job["transcode"]["flac_bits_per_sample"] == 24
    item = job["items"][0]
    assert item["status"] == "success", item
    pub_file = data_dir(app) / "published" / f"{item['short_hash']}.flac"
    assert pub_file.is_file()
    probe = ffprobe(pub_file)
    stream = audio_stream(probe)
    assert stream["codec_name"] == "flac"
    assert int(stream["sample_rate"]) == 48000
    bits = str(stream.get("bits_per_raw_sample") or stream.get("bits_per_sample"))
    assert bits == "24"
    track = get_track(auth_client, track_id)
    assert track["duration_seconds"] == math.ceil(float(probe["format"]["duration"]))
    assert track["published_sha256"] == sha256_file(pub_file)


@pytest.mark.parametrize(
    "override",
    [
        {"format": "ogg"},
        {"format": ""},
        {"format": "mp3", "mp3_bitrate_kbps": 16},
        {"format": "mp3", "mp3_bitrate_kbps": 400},
        {"format": "flac", "flac_sample_rate_hz": 100},
        {"format": "flac", "flac_bits_per_sample": 8},
        {"format": "flac", "unknown": 1},
        {"mp3_bitrate_kbps": "128"},
        "flac",
    ],
)
def test_publish_override_validation(auth_client, audio, override):
    track_id = add_track_ok(auth_client, audio.path("untagged_wav"))
    before = get_job_list(auth_client)
    response = post(auth_client, "/api/publish/jobs", json={"track_ids": [track_id], "transcode": override})
    assert response.status_code == 422, (override, response.status_code, response.text)
    assert error_code(response) == "validation_error"
    assert get_job_list(auth_client) == before
    assert get_track(auth_client, track_id)["status"] == "unpublished"


def get_job_list(client) -> list[dict]:
    response = client.get("/api/publish/jobs")
    assert response.status_code == 200, response.text
    return response.json()["jobs"]


def test_publish_duration_ceil(auth_client, test_root):
    app = auth_client.app
    path = make_tone(test_root / "two-point-two.wav", seconds=2.2, sample_rate=44100)
    response = post(auth_client, "/api/library/add-track", json={"path": str(path)})
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    track_id = track["id"]
    assert abs(track["metadata"]["source_duration"] - 2.2) < 0.05
    assert track["metadata"]["duration_seconds"] == 3

    job = publish_and_wait(auth_client, [track_id])
    item = job["items"][0]
    assert item["status"] == "success", item
    pub_file = data_dir(app) / "published" / f"{item['short_hash']}.flac"
    published_duration = float(ffprobe(pub_file)["format"]["duration"])
    assert 2.15 < published_duration <= 2.3
    assert math.ceil(published_duration) == 3
    track = get_track(auth_client, track_id)
    assert track["duration_seconds"] == 3
    assert track["duration_seconds"] != int(published_duration)


def test_publish_collision_existing_published_file(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id = add_track_ok(auth_client, path)
    expected_short = sha256_file(path)[:16]
    pub_dir = data_dir(app) / "published"
    pub_dir.mkdir(parents=True, exist_ok=True)
    sentinel = pub_dir / f"{expected_short}.mp3"
    sentinel.write_bytes(b"DO NOT OVERWRITE")

    job = publish_and_wait(auth_client, [track_id])
    assert job["status"] == "completed"
    assert job["success_count"] == 0
    assert job["failed_count"] == 1
    item = job["items"][0]
    assert item["status"] == "failed"
    assert item["stage"] == "failed"
    assert item["error_code"] == "short_hash_collision"
    assert item["short_hash"] is None
    assert item["error"]
    assert sentinel.read_bytes() == b"DO NOT OVERWRITE"
    assert [p.name for p in published_files(app)] == [sentinel.name]
    track = get_track(auth_client, track_id)
    assert track["status"] == "unpublished"
    assert track["short_hash"] is None
    assert track["published_sha256"] is None
    assert tmp_files(app) == []


def test_publish_collision_existing_archived_file(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id = add_track_ok(auth_client, path)
    expected_short = sha256_file(path)[:16]
    arch_dir = data_dir(app) / "archived"
    arch_dir.mkdir(parents=True, exist_ok=True)
    sentinel = arch_dir / f"{expected_short}.mp3"
    sentinel.write_bytes(b"ARCHIVE SENTINEL")

    job = publish_and_wait(auth_client, [track_id])
    assert job["status"] == "completed"
    assert job["failed_count"] == 1
    item = job["items"][0]
    assert item["status"] == "failed"
    assert item["error_code"] == "short_hash_collision"
    assert sentinel.read_bytes() == b"ARCHIVE SENTINEL"
    assert not (data_dir(app) / "published" / sentinel.name).exists()
    assert get_track(auth_client, track_id)["status"] == "unpublished"
    assert tmp_files(app) == []


def test_publish_collision_short_hash_in_db(auth_client, audio, test_root):
    app = auth_client.app
    track_a = add_track_ok(auth_client, audio.path("tagged_mp3"))
    job_a = publish_and_wait(auth_client, [track_a])
    assert job_a["items"][0]["status"] == "success"

    path_b = make_tone(test_root / "other.mp3", seconds=1.0)
    track_b = add_track_ok(auth_client, path_b)
    short_b = sha256_file(path_b)[:16]
    conn = db_connect(app)
    try:
        conn.execute("UPDATE tracks SET short_hash=? WHERE id=?", (short_b, track_a))
        conn.commit()
    finally:
        conn.close()
    job_b = publish_and_wait(auth_client, [track_b])
    assert job_b["status"] == "completed"
    assert job_b["failed_count"] == 1
    assert job_b["items"][0]["error_code"] == "short_hash_collision"
    assert not (data_dir(app) / "published" / f"{short_b}.mp3").exists()
    assert get_track(auth_client, track_b)["status"] == "unpublished"
    assert tmp_files(app) == []


def test_failure_retry_with_transcode_override(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id = add_track_ok(auth_client, path)
    expected_short = sha256_file(path)[:16]
    pub_dir = data_dir(app) / "published"
    pub_dir.mkdir(parents=True, exist_ok=True)
    sentinel = pub_dir / f"{expected_short}.mp3"
    sentinel.write_bytes(b"COLLISION")

    first = publish_and_wait(auth_client, [track_id])
    assert first["status"] == "completed"
    assert first["items"][0]["status"] == "failed"
    assert first["items"][0]["error_code"] == "short_hash_collision"
    assert get_track(auth_client, track_id)["status"] == "unpublished"

    sentinel.unlink()
    retry = publish_and_wait(auth_client, [track_id], transcode={"format": "mp3", "mp3_bitrate_kbps": 192})
    assert retry["status"] == "completed"
    assert retry["transcode"]["forced"] is True
    item = retry["items"][0]
    assert item["status"] == "success", item
    assert item["will_transcode"] is True
    assert item["short_hash"] != expected_short
    pub_file = data_dir(app) / "published" / f"{item['short_hash']}.mp3"
    assert pub_file.is_file()
    assert pub_file.read_bytes() != path.read_bytes()
    track = get_track(auth_client, track_id)
    assert track["status"] == "published"
    assert track["published_sha256"] == sha256_file(pub_file)
    assert track["published_ext"] == "mp3"
    assert tmp_files(app) == []
    assert "event=publish" in data_log_path(app).read_text(encoding="utf-8")


def test_publish_source_invalid_removes_unpublished_entry(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id = add_track_ok(auth_client, path)
    track = get_track(auth_client, track_id)
    cover_files = list((data_dir(app) / "covers").glob(track["source_sha256"] + ".*"))
    assert len(cover_files) == 1

    # change source content between add and publish
    new_bytes = audio.bytes("long_mp3")
    path.write_bytes(new_bytes)

    job = publish_and_wait(auth_client, [track_id])
    assert job["status"] == "completed"
    assert job["success_count"] == 0
    assert job["failed_count"] == 1
    item = job["items"][0]
    assert item["status"] == "failed"
    assert item["error_code"] == "source_invalid"
    assert auth_client.get(f"/api/tracks/{track_id}").status_code == 404
    assert published_files(app) == []
    assert not any((data_dir(app) / "covers").glob(track["source_sha256"] + ".*"))
    assert path.read_bytes() == new_bytes
    assert tmp_files(app) == []


def test_publish_source_missing_fails_source_invalid(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_flac")
    track_id = add_track_ok(auth_client, path)
    path.unlink()
    job = publish_and_wait(auth_client, [track_id])
    assert job["status"] == "completed"
    assert job["failed_count"] == 1
    assert job["items"][0]["error_code"] == "source_invalid"
    assert auth_client.get(f"/api/tracks/{track_id}").status_code == 404
    assert published_files(app) == []
    assert tmp_files(app) == []


def test_publish_single_active_job_and_track_busy(auth_client, audio, test_root):
    app = auth_client.app
    long_wav = make_tone(test_root / "long.wav", seconds=300, sample_rate=8000)
    long_id = add_track_ok(auth_client, long_wav)
    other_id = add_track_ok(auth_client, audio.path("tagged_mp3"))

    response = start_job(auth_client, [long_id], transcode={"format": "mp3", "mp3_bitrate_kbps": 320})
    assert response.status_code == 200, response.text
    job_id = response.json()["id"]
    try:
        def running():
            job = get_job(auth_client, job_id)
            return job if job["items"][0]["status"] == "running" and job["status"] == "running" else None

        wait_until(running, timeout=10.0, interval=0.01, message="long job item to run")

        second = start_job(auth_client, [other_id])
        assert second.status_code == 409, second.text
        assert error_code(second) == "publish_in_progress"
        assert second.json()["error"]["details"]["active_job_id"] == job_id

        # track claimed by the job cannot be deleted
        busy = delete_track(auth_client, long_id)
        assert busy.status_code == 409, busy.text
        assert error_code(busy) == "track_busy"
        # queued/other track not part of the job is still operable
        assert get_track(auth_client, other_id)["status"] == "unpublished"
    finally:
        job = wait_job(auth_client, job_id, timeout=30.0)
    assert job["status"] == "completed"
    assert job["items"][0]["status"] == "success"

    second_job = publish_and_wait(auth_client, [other_id])
    assert second_job["status"] == "completed"
    assert second_job["items"][0]["status"] == "success"


def test_publish_cancel_mid_job(auth_client, audio, test_root):
    app = auth_client.app
    quick_wav = make_tone(test_root / "quick.wav", seconds=1.0, sample_rate=44100)
    long_wav = make_tone(test_root / "long.wav", seconds=300, sample_rate=8000)
    quick_id = add_track_ok(auth_client, quick_wav)
    long_id = add_track_ok(auth_client, long_wav)
    override = {"format": "mp3", "mp3_bitrate_kbps": 320}

    response = start_job(auth_client, [quick_id, long_id], transcode=override)
    assert response.status_code == 200, response.text
    job_id = response.json()["id"]
    try:
        def first_done_second_running():
            job = get_job(auth_client, job_id)
            items = job["items"]
            if items[0]["status"] == "success" and items[1]["status"] == "running":
                return job
            return None

        wait_until(first_done_second_running, timeout=15.0, interval=0.01, message="first item done, second running")
        cancel = post(auth_client, f"/api/publish/jobs/{job_id}/cancel", json={})
        assert cancel.status_code == 200, cancel.text
        cancelled_payload = cancel.json()
        assert_job_shape(cancelled_payload)
        job = wait_job(auth_client, job_id, timeout=20.0)
    finally:
        current = get_job(auth_client, job_id)
        if current["status"] == "running":
            post(auth_client, f"/api/publish/jobs/{job_id}/cancel", json={})
            wait_job(auth_client, job_id, timeout=20.0)

    assert job["status"] == "cancelled"
    assert job["cancel_requested"] is True
    assert job["finished_at"] is not None
    assert job["total"] == 2
    item_quick, item_long = job["items"]
    assert item_quick["status"] == "success"
    assert item_quick["stage"] == "done"
    assert item_quick["short_hash"] is not None
    assert item_long["status"] == "cancelled"
    assert item_long["stage"] == "cancelled"
    assert item_long["error_code"] == "cancelled"
    assert item_long["short_hash"] is None
    assert job["success_count"] == 1
    assert job["cancelled_count"] == 1
    assert job["failed_count"] == 0

    quick_track = get_track(auth_client, quick_id)
    assert quick_track["status"] == "published"
    quick_pub = data_dir(app) / "published" / f"{quick_track['short_hash']}.{quick_track['published_ext']}"
    assert quick_pub.is_file()
    assert auth_client.get(f"/s/{quick_track['short_hash']}").status_code == 200

    long_track = get_track(auth_client, long_id)
    assert long_track["status"] == "unpublished"
    assert long_track["short_hash"] is None
    assert long_track["published_sha256"] is None
    assert not [p for p in published_files(app) if p.name.startswith(str(long_id))]
    assert tmp_files(app) == []
    assert not (data_dir(app) / "published" / "tmp").exists()

    # cancelling a finished job returns it unchanged
    again = post(auth_client, f"/api/publish/jobs/{job_id}/cancel", json={})
    assert again.status_code == 200
    assert again.json()["status"] == "cancelled"
    assert again.json()["finished_at"] == job["finished_at"]

    log_text = data_log_path(app).read_text(encoding="utf-8")
    assert "event=job_cancel" in log_text

    # cancelling releases the active job slot for a new job on the same track
    replacement = start_job(auth_client, [long_id], transcode=override)
    assert replacement.status_code == 200, replacement.text
    replacement_id = replacement.json()["id"]
    cancel2 = post(auth_client, f"/api/publish/jobs/{replacement_id}/cancel", json={})
    assert cancel2.status_code == 200
    wait_job(auth_client, replacement_id, timeout=25.0)
    assert tmp_files(app) == []


def test_publish_cancel_queued_items(auth_client, test_root):
    app = auth_client.app
    paths = [
        make_tone(
            test_root / f"q{i}.wav",
            seconds=300,
            sample_rate=8000,
            frequency=330 + 110 * i,
        )
        for i in range(3)
    ]
    ids = [add_track_ok(auth_client, p) for p in paths]
    override = {"format": "mp3", "mp3_bitrate_kbps": 320}
    response = start_job(auth_client, ids, transcode=override)
    assert response.status_code == 200, response.text
    job_id = response.json()["id"]
    cancel = post(auth_client, f"/api/publish/jobs/{job_id}/cancel", json={})
    assert cancel.status_code == 200, cancel.text
    job = wait_job(auth_client, job_id, timeout=25.0)
    assert job["status"] == "cancelled"
    assert job["cancel_requested"] is True
    assert job["success_count"] + job["failed_count"] + job["cancelled_count"] == job["total"] == 3
    for item in job["items"]:
        assert item["status"] in {"success", "cancelled"}
        if item["status"] == "cancelled":
            assert item["stage"] == "cancelled"
            assert item["error_code"] == "cancelled"
            assert item["short_hash"] is None
        else:
            assert item["stage"] == "done"
            assert item["short_hash"] is not None
            track = get_track(auth_client, item["track_id"])
            assert track["status"] == "published"
    # any non-completed track stays unpublished and has no stray published file
    for track_id in ids:
        track = get_track(auth_client, track_id)
        if track["status"] == "published":
            pub = data_dir(app) / "published" / f"{track['short_hash']}.{track['published_ext']}"
            assert pub.is_file()
    assert tmp_files(app) == []


def test_publish_job_not_found_and_list_order(auth_client, audio):
    missing_id = "deadbeef" * 4
    missing = auth_client.get(f"/api/publish/jobs/{missing_id}")
    assert missing.status_code == 404
    assert error_code(missing) == "job_not_found"
    cancel_missing = post(auth_client, f"/api/publish/jobs/{missing_id}/cancel", json={})
    assert cancel_missing.status_code == 404
    assert error_code(cancel_missing) == "job_not_found"

    t1 = add_track_ok(auth_client, audio.path("tagged_mp3"))
    t2 = add_track_ok(auth_client, audio.path("tagged_flac"))
    job1 = publish_and_wait(auth_client, [t1])
    time.sleep(0.02)
    job2 = publish_and_wait(auth_client, [t2])
    jobs = get_job_list(auth_client)
    assert len(jobs) >= 2
    assert jobs[0]["id"] == job2["id"]
    assert jobs[1]["id"] == job1["id"]
    for job in jobs:
        assert_job_shape(job)
    assert len(jobs) <= 50
    single = get_job(auth_client, job1["id"])
    assert single["id"] == job1["id"]


def test_publish_cancel_finished_job_unchanged(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    jobs = get_job_list(auth_client)
    job = jobs[0]
    assert job["status"] == "completed"
    response = post(auth_client, f"/api/publish/jobs/{job['id']}/cancel", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed"
    assert body["finished_at"] == job["finished_at"]
    assert get_track(auth_client, track_id)["status"] == "published"


def test_publish_invalid_selection(auth_client, audio):
    empty = post(auth_client, "/api/publish/jobs", json={"track_ids": []})
    assert empty.status_code == 400
    assert error_code(empty) == "invalid_request"

    malformed = post(auth_client, "/api/publish/jobs", json={})
    assert malformed.status_code in (400, 422)
    assert error_code(malformed) in ("invalid_request", "validation_error")

    missing = post(auth_client, "/api/publish/jobs", json={"track_ids": [99999]})
    assert missing.status_code == 404
    assert error_code(missing) == "track_not_found"

    published_id = add_track_ok(auth_client, audio.path("tagged_mp3"))
    job = publish_and_wait(auth_client, [published_id])
    assert job["items"][0]["status"] == "success"
    not_unpublished = post(auth_client, "/api/publish/jobs", json={"track_ids": [published_id]})
    assert not_unpublished.status_code == 409
    assert error_code(not_unpublished) == "invalid_publish_selection"

    wav_id = add_track_ok(auth_client, audio.path("untagged_wav"))
    publish_and_wait(auth_client, [wav_id])
    assert withdraw_track(auth_client, wav_id).status_code == 200
    withdrawn = post(auth_client, "/api/publish/jobs", json={"track_ids": [wav_id]})
    assert withdrawn.status_code == 409
    assert error_code(withdrawn) == "invalid_publish_selection"

    dup = add_track_ok(auth_client, audio.path("tagged_flac"))
    dedup = start_job(auth_client, [dup, dup])
    assert dedup.status_code == 200, dedup.text
    assert dedup.json()["total"] == 1
    wait_job(auth_client, dedup.json()["id"])
    assert get_track(auth_client, dup)["status"] == "published"


def test_publish_job_uses_live_transcode_settings(auth_client, audio):
    response = update_settings(
        auth_client,
        {
            "transcode": {
                "format": "mp3",
                "mp3_bitrate_kbps": 192,
                "flac_sample_rate_hz": 48000,
                "flac_bits_per_sample": 24,
            }
        },
    )
    assert response.status_code == 200, response.text
    track_id = add_track_ok(auth_client, audio.path("untagged_wav"))
    job = publish_and_wait(auth_client, [track_id])
    assert job["status"] == "completed"
    assert job["transcode"]["format"] == "mp3"
    assert job["transcode"]["mp3_bitrate_kbps"] == 192
    assert job["transcode"]["flac_sample_rate_hz"] == 48000
    assert job["transcode"]["flac_bits_per_sample"] == 24
    assert job["transcode"]["forced"] is False
    item = job["items"][0]
    assert item["status"] == "success", item
    pub_file = data_dir(auth_client.app) / "published" / f"{item['short_hash']}.mp3"
    assert pub_file.is_file()
    probe = ffprobe(pub_file)
    stream = audio_stream(probe)
    assert stream["codec_name"] == "mp3"
    bitrate = int(stream.get("bit_rate") or probe["format"].get("bit_rate"))
    assert 150_000 <= bitrate <= 230_000
    track = get_track(auth_client, track_id)
    assert track["published_ext"] == "mp3"
    assert track["duration_seconds"] == math.ceil(float(probe["format"]["duration"]))


def test_publish_job_artist_snapshot_and_metadata_empty(auth_client, audio):
    track_id = add_track_ok(auth_client, audio.path("untagged_wav"))
    job = publish_and_wait(auth_client, [track_id])
    item = job["items"][0]
    assert item["status"] == "success"
    assert item["title"] == ""
    assert item["artist"] == ""


def test_publish_job_progress_values(auth_client, audio):
    track_id = add_track_ok(auth_client, audio.path("tagged_mp3"))
    job = publish_and_wait(auth_client, [track_id])
    item = job["items"][0]
    assert item["progress"] == 1
    assert job["success_count"] == 1


def test_publish_jobs_lost_on_restart_and_tmp_cleaned(config_dir, audio):
    with running_app(config_dir) as (client, app):
        setup_admin(client)
        track_id, _ = publish_one(client, audio.path("tagged_mp3"))
        pending_id = add_track_ok(client, audio.path("untagged_wav"))
        dd = data_dir(app)
        stale = dd / "tmp" / "unfinished-publish.tmp"
        stale.write_bytes(b"partial output")
        jobs = get_job_list(client)
        assert len(jobs) == 1
        job_id = jobs[0]["id"]
        assert get_job(client, job_id)["status"] == "completed"

    with running_app(config_dir) as (client2, app2):
        assert login_admin(client2, ADMIN_PASSWORD).status_code == 200
        assert get_job_list(client2) == []
        missing = client2.get(f"/api/publish/jobs/{job_id}")
        assert missing.status_code == 404
        assert error_code(missing) == "job_not_found"
        assert not stale.exists()
        assert tmp_files(app2) == []
        assert get_track(client2, track_id)["status"] == "published"
        assert get_track(client2, pending_id)["status"] == "unpublished"


def test_transcode_failure_retry_with_override(auth_client, audio, monkeypatch):
    import netmusic_player.publishing as publishing_module

    app = auth_client.app
    path = audio.path("untagged_wav")
    track_id = add_track_ok(auth_client, path)
    with monkeypatch.context() as m:
        m.setattr(publishing_module, "FFMPEG_BIN", "/bin/false")
        failed = publish_and_wait(auth_client, [track_id])
    assert failed["status"] == "completed"
    assert failed["success_count"] == 0
    assert failed["failed_count"] == 1
    item = failed["items"][0]
    assert item["status"] == "failed"
    assert item["error_code"] == "transcode_failed"
    assert item["error"]
    assert item["short_hash"] is None
    assert get_track(auth_client, track_id)["status"] == "unpublished"
    assert published_files(app) == []
    assert tmp_files(app) == []
    log_text = data_log_path(app).read_text(encoding="utf-8")
    assert "event=transcode_failed" in log_text

    retry = publish_and_wait(
        auth_client, [track_id], transcode={"format": "mp3", "mp3_bitrate_kbps": 128}
    )
    assert retry["status"] == "completed"
    assert retry["items"][0]["status"] == "success", retry["items"][0]
    track = get_track(auth_client, track_id)
    assert track["status"] == "published"
    assert track["published_ext"] == "mp3"
    assert tmp_files(app) == []
