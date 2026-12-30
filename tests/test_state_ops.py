"""Withdraw, restore, delete-archive and delete-entry state operations."""

from __future__ import annotations

import os
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

from support import (
    add_track_ok,
    check_sources,
    data_log_path,
    delete_archive,
    delete_track,
    error_code,
    get_track,
    list_tracks,
    log_has_field,
    make_tone,
    parse_iso,
    post,
    publish_and_wait,
    publish_one,
    restore_track,
    sha256_file,
    start_job,
    utc_now,
    wait_job,
    wait_until,
    withdraw_track,
)


def data_dir(app) -> Path:
    return app.state.store.data_dir


def pub_path(app, track: dict) -> Path:
    return data_dir(app) / "published" / f"{track['short_hash']}.{track['published_ext']}"


def arch_path(app, track: dict) -> Path:
    return data_dir(app) / "archived" / f"{track['short_hash']}.{track['published_ext']}"


def test_withdraw_moves_file_to_archive(auth_client, audio):
    app = auth_client.app
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    before = get_track(auth_client, track_id)
    pub = pub_path(app, before)
    assert pub.is_file()
    pub_bytes = pub.read_bytes()

    response = withdraw_track(auth_client, track_id)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert "track" in payload
    track = payload["track"]
    assert track["id"] == track_id
    assert track["status"] == "withdrawn"
    assert track["withdrawn_at"] is not None
    assert parse_iso(track["withdrawn_at"]) <= utc_now() + timedelta(seconds=5)
    cfg = app.state.store.get()
    assert track["expires_at"] == (
        parse_iso(track["withdrawn_at"]) + timedelta(days=cfg.retention.days)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert track["published_sha256"] == before["published_sha256"]
    assert track["short_hash"] == before["short_hash"]
    assert track["published_ext"] == before["published_ext"]
    assert track["public_url"] == before["public_url"]
    assert not pub.exists()
    arch = arch_path(app, track)
    assert arch.is_file()
    assert arch.read_bytes() == pub_bytes
    assert auth_client.get(f"/s/{track['short_hash']}").status_code == 410
    assert get_track(auth_client, track_id)["status"] == "withdrawn"
    assert "event=withdraw" in data_log_path(app).read_text(encoding="utf-8")


def test_withdraw_wrong_state_and_not_found(auth_client, audio):
    unpublished = add_track_ok(auth_client, audio.path("tagged_mp3"))
    response = withdraw_track(auth_client, unpublished)
    assert response.status_code == 409
    assert error_code(response) == "invalid_state"

    published, _ = publish_one(auth_client, audio.path("tagged_flac"))
    assert withdraw_track(auth_client, published).status_code == 200
    response = withdraw_track(auth_client, published)
    assert response.status_code == 409
    assert error_code(response) == "invalid_state"

    response = withdraw_track(auth_client, 99999)
    assert response.status_code == 404
    assert error_code(response) == "track_not_found"


def test_restore_moves_file_back(auth_client, audio):
    app = auth_client.app
    track_id, _ = publish_one(auth_client, audio.path("tagged_flac"))
    original = get_track(auth_client, track_id)
    pub = pub_path(app, original)
    pub_bytes = pub.read_bytes()
    assert withdraw_track(auth_client, track_id).status_code == 200
    assert auth_client.get(f"/s/{original['short_hash']}").status_code == 410

    response = restore_track(auth_client, track_id)
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    assert track["status"] == "published"
    assert track["withdrawn_at"] is None
    assert track["expires_at"] is None
    assert track["short_hash"] == original["short_hash"]
    assert track["published_sha256"] == original["published_sha256"]
    assert track["public_url"] == original["public_url"]
    assert not arch_path(app, track).exists()
    assert pub.is_file()
    assert pub.read_bytes() == pub_bytes
    public = auth_client.get(f"/s/{track['short_hash']}")
    assert public.status_code == 200
    assert public.content == pub_bytes
    assert "event=restore" in data_log_path(app).read_text(encoding="utf-8")


def test_restore_wrong_state_and_not_found(auth_client, audio):
    unpublished = add_track_ok(auth_client, audio.path("tagged_mp3"))
    response = restore_track(auth_client, unpublished)
    assert response.status_code == 409
    assert error_code(response) == "invalid_state"

    published, _ = publish_one(auth_client, audio.path("tagged_flac"))
    response = restore_track(auth_client, published)
    assert response.status_code == 409
    assert error_code(response) == "invalid_state"

    response = restore_track(auth_client, 99999)
    assert response.status_code == 404
    assert error_code(response) == "track_not_found"


def test_withdraw_restore_cycles_stable(auth_client, audio):
    app = auth_client.app
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    base = get_track(auth_client, track_id)
    for _ in range(2):
        w = withdraw_track(auth_client, track_id)
        assert w.status_code == 200
        wt = w.json()["track"]
        assert wt["short_hash"] == base["short_hash"]
        assert arch_path(app, wt).is_file()
        assert not pub_path(app, wt).exists()
        r = restore_track(auth_client, track_id)
        assert r.status_code == 200
        rt = r.json()["track"]
        assert rt["short_hash"] == base["short_hash"]
        assert rt["published_sha256"] == base["published_sha256"]
        assert pub_path(app, rt).is_file()
        assert not arch_path(app, rt).exists()
    assert sorted(p.name for p in (data_dir(app) / "published").iterdir()) == [
        f"{base['short_hash']}.mp3"
    ]
    assert list((data_dir(app) / "archived").iterdir()) == []


def test_delete_archive_with_valid_source_returns_unpublished(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    source_bytes = path.read_bytes()
    published = get_track(auth_client, track_id)
    pub_file = pub_path(app, published)
    pub_bytes = pub_file.read_bytes()
    assert withdraw_track(auth_client, track_id).status_code == 200
    withdrawn = get_track(auth_client, track_id)

    response = delete_archive(auth_client, track_id)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["entry_deleted"] is False
    assert payload["track"] is not None
    track = payload["track"]
    assert track["id"] == track_id
    assert track["status"] == "unpublished"
    assert track["short_hash"] is None
    assert track["published_sha256"] is None
    assert track["published_ext"] is None
    assert track["published_at"] is None
    assert track["withdrawn_at"] is None
    assert track["expires_at"] is None
    assert track["public_url"] is None
    assert track["source_invalid"] is False
    assert not arch_path(app, withdrawn).exists()
    assert not pub_path(app, published).exists()
    assert path.read_bytes() == source_bytes
    assert auth_client.get(f"/s/{withdrawn['short_hash']}").status_code == 404
    log_text = data_log_path(app).read_text(encoding="utf-8")
    assert "event=archive_delete" in log_text
    assert log_has_field(log_text, "reason", "manual")


def test_delete_archive_with_invalid_source_deletes_entry(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_flac")
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    cover_files = list((data_dir(app) / "covers").glob(track["source_sha256"] + ".*"))
    assert len(cover_files) == 1
    withdrawn = get_track(auth_client, track_id)
    assert withdraw_track(auth_client, track_id).status_code == 200
    withdrawn = get_track(auth_client, track_id)
    path.unlink()
    result = check_sources(auth_client)
    assert track_id in result["invalidated_track_ids"]
    assert get_track(auth_client, track_id)["source_invalid"] is True

    response = delete_archive(auth_client, track_id)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["entry_deleted"] is True
    assert payload["track"] is None
    assert auth_client.get(f"/api/tracks/{track_id}").status_code == 404
    assert not arch_path(app, withdrawn).exists()
    assert not any((data_dir(app) / "covers").glob(track["source_sha256"] + ".*"))
    assert auth_client.get(f"/s/{withdrawn['short_hash']}").status_code == 404
    assert "event=archive_delete" in data_log_path(app).read_text(encoding="utf-8")


def test_delete_archive_uses_stored_flag_not_rehash(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    assert withdraw_track(auth_client, track_id).status_code == 200
    # alter source without running check_sources; stored flag is still false
    original = path.read_bytes()
    path.write_bytes(audio.bytes("long_mp3"))
    response = delete_archive(auth_client, track_id)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["entry_deleted"] is False
    assert payload["track"]["status"] == "unpublished"
    assert path.read_bytes() == audio.bytes("long_mp3")
    assert get_track(auth_client, track_id)["source_invalid"] is False

    # stored flag true wins even if file was restored without a check
    path.write_bytes(original)
    job = publish_and_wait(auth_client, [track_id])
    assert job["items"][0]["status"] == "success"
    assert withdraw_track(auth_client, track_id).status_code == 200
    path.write_bytes(audio.bytes("long_mp3"))
    assert check_sources(auth_client)["invalidated_track_ids"] == [track_id]
    path.write_bytes(original)
    response = delete_archive(auth_client, track_id)
    assert response.status_code == 200
    assert response.json()["entry_deleted"] is True
    assert auth_client.get(f"/api/tracks/{track_id}").status_code == 404


def test_delete_archive_wrong_state(auth_client, audio):
    unpublished = add_track_ok(auth_client, audio.path("tagged_mp3"))
    response = delete_archive(auth_client, unpublished)
    assert response.status_code == 409
    assert error_code(response) == "invalid_state"
    published, _ = publish_one(auth_client, audio.path("tagged_flac"))
    response = delete_archive(auth_client, published)
    assert response.status_code == 409
    assert error_code(response) == "invalid_state"
    response = delete_archive(auth_client, 99999)
    assert response.status_code == 404
    assert error_code(response) == "track_not_found"


def test_delete_unpublished_entry_keeps_source_and_removes_cover(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id = add_track_ok(auth_client, path)
    track = get_track(auth_client, track_id)
    original = path.read_bytes()
    original_mtime = path.stat().st_mtime_ns
    covers = list((data_dir(app) / "covers").glob(track["source_sha256"] + ".*"))
    assert len(covers) == 1
    response = delete_track(auth_client, track_id)
    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    assert auth_client.get(f"/api/tracks/{track_id}").status_code == 404
    assert path.read_bytes() == original
    assert path.stat().st_mtime_ns == original_mtime
    assert not any((data_dir(app) / "covers").glob(track["source_sha256"] + ".*"))
    tracks, counts = list_tracks(auth_client)
    assert tracks == []
    assert counts["all"] == 0
    assert "event=track_delete" in data_log_path(app).read_text(encoding="utf-8")


def test_delete_published_entry_removes_published_file(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_flac")
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    pub = pub_path(app, track)
    assert pub.is_file()
    original = path.read_bytes()
    response = delete_track(auth_client, track_id)
    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    assert not pub.exists()
    assert path.read_bytes() == original
    assert auth_client.get(f"/s/{track['short_hash']}").status_code == 404
    assert list((data_dir(app) / "published").iterdir()) == []
    assert not any((data_dir(app) / "covers").glob(track["source_sha256"] + ".*"))


def test_delete_withdrawn_entry_removes_archive_file(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    assert withdraw_track(auth_client, track_id).status_code == 200
    track = get_track(auth_client, track_id)
    arch = arch_path(app, track)
    assert arch.is_file()
    original = path.read_bytes()
    response = delete_track(auth_client, track_id)
    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    assert not arch.exists()
    assert list((data_dir(app) / "archived").iterdir()) == []
    assert path.read_bytes() == original
    assert auth_client.get(f"/s/{track['short_hash']}").status_code == 404


def test_delete_source_invalid_published_entry_removes_published_file(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    pub = pub_path(app, track)
    path.write_bytes(audio.bytes("long_mp3"))
    assert track_id in check_sources(auth_client)["invalidated_track_ids"]
    response = delete_track(auth_client, track_id)
    assert response.status_code == 200
    assert not pub.exists()
    assert auth_client.get(f"/api/tracks/{track_id}").status_code == 404


def test_delete_not_found_and_never_touches_source(auth_client, audio):
    response = delete_track(auth_client, 99999)
    assert response.status_code == 404
    assert error_code(response) == "track_not_found"

    folder = audio.dest_root / "keep"
    folder.mkdir()
    src = folder / "track.flac"
    shutil.copy2(audio.path("tagged_flac"), src)
    before_bytes = src.read_bytes()
    before_mtime = src.stat().st_mtime_ns
    before_files = sorted(p.name for p in folder.iterdir())
    track_id, _ = publish_one(auth_client, src)
    assert withdraw_track(auth_client, track_id).status_code == 200
    assert delete_track(auth_client, track_id).status_code == 200
    assert src.is_file()
    assert src.read_bytes() == before_bytes
    assert src.stat().st_mtime_ns == before_mtime
    assert sorted(p.name for p in folder.iterdir()) == before_files


def test_delete_while_publishing_returns_track_busy(auth_client, audio, test_root):
    long_wav = make_tone(test_root / "long.wav", seconds=300, sample_rate=8000)
    track_id = add_track_ok(auth_client, long_wav)
    response = start_job(auth_client, [track_id], transcode={"format": "mp3", "mp3_bitrate_kbps": 320})
    assert response.status_code == 200, response.text
    job_id = response.json()["id"]
    try:
        def running():
            job = auth_client.get(f"/api/publish/jobs/{job_id}").json()
            return job if job["items"][0]["status"] in ("queued", "running") and job["status"] == "running" else None

        wait_until(running, timeout=10.0, interval=0.01, message="job to be active")
        busy = delete_track(auth_client, track_id)
        assert busy.status_code == 409, busy.text
        assert error_code(busy) == "track_busy"
        assert get_track(auth_client, track_id)["status"] == "unpublished"
    finally:
        job = wait_job(auth_client, job_id, timeout=30.0)
    assert job["items"][0]["status"] == "success"
    # after job completion the track can be deleted
    assert get_track(auth_client, track_id)["status"] == "published"
    assert delete_track(auth_client, track_id).status_code == 200
