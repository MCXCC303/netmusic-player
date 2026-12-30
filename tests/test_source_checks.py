"""Source validity checks via manual, scan, startup and timer triggers."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from support import (
    ADMIN_PASSWORD,
    add_track_ok,
    check_sources,
    data_log_path,
    get_track,
    list_tracks,
    login_admin,
    make_tone,
    parse_iso,
    post,
    publish_and_wait,
    publish_one,
    running_app,
    scan_folder,
    sha256_file,
    wait_job,
    wait_until,
    withdraw_track,
)


def test_manual_check_clean_library_is_noop(auth_client, audio):
    t1 = add_track_ok(auth_client, audio.path("tagged_mp3"))
    t2 = add_track_ok(auth_client, audio.path("tagged_flac"))
    result = check_sources(auth_client)
    for key in (
        "checked",
        "skipped_publishing",
        "recovered_track_ids",
        "invalidated_track_ids",
        "removed_track_ids",
        "errors",
    ):
        assert key in result, key
    assert result["removed_track_ids"] == []
    assert result["invalidated_track_ids"] == []
    assert result["recovered_track_ids"] == []
    assert result["skipped_publishing"] == []
    assert result["checked"] >= 2
    assert isinstance(result["errors"], list)
    for track_id in (t1, t2):
        track = get_track(auth_client, track_id)
        assert track["source_invalid"] is False


def test_manual_check_removes_invalid_unpublished_invalidates_published(auth_client, audio):
    mp3 = audio.path("tagged_mp3")
    flac = audio.path("tagged_flac")
    wav = audio.path("untagged_wav")
    unpublished_id = add_track_ok(auth_client, mp3)
    mp3_track = get_track(auth_client, unpublished_id)
    data_dir = auth_client.app.state.store.data_dir
    assert list((data_dir / "covers").glob(mp3_track["source_sha256"] + ".*"))
    published_id, _ = publish_one(auth_client, flac)
    withdrawn_id, _ = publish_one(auth_client, wav)
    assert withdraw_track(auth_client, withdrawn_id).status_code == 200
    withdrawn_before = get_track(auth_client, withdrawn_id)
    published_before = get_track(auth_client, published_id)

    mp3.unlink()
    # change bytes of published source
    flac.write_bytes(audio.bytes("long_mp3"))
    wav.unlink()

    result = check_sources(auth_client)
    assert unpublished_id in result["removed_track_ids"]
    assert set(result["invalidated_track_ids"]) == {published_id, withdrawn_id}
    assert result["recovered_track_ids"] == []
    assert auth_client.get(f"/api/tracks/{unpublished_id}").status_code == 404
    assert not list((data_dir / "covers").glob(mp3_track["source_sha256"] + ".*"))

    published = get_track(auth_client, published_id)
    assert published["status"] == "published"
    assert published["source_invalid"] is True
    assert published["short_hash"] == published_before["short_hash"]
    assert published["public_url"] == published_before["public_url"]
    assert auth_client.get(f"/s/{published['short_hash']}").status_code == 200
    pub_file = data_dir / "published" / f"{published['short_hash']}.{published['published_ext']}"
    assert pub_file.is_file()

    withdrawn = get_track(auth_client, withdrawn_id)
    assert withdrawn["status"] == "withdrawn"
    assert withdrawn["source_invalid"] is True
    assert withdrawn["short_hash"] == withdrawn_before["short_hash"]
    assert auth_client.get(f"/s/{withdrawn['short_hash']}").status_code == 410
    archive = data_dir / "archived" / f"{withdrawn['short_hash']}.{withdrawn['published_ext']}"
    assert archive.is_file()


def test_manual_check_recovers_source(auth_client, audio):
    path = audio.path("tagged_flac")
    track_id, _ = publish_one(auth_client, path)
    original = path.read_bytes()
    path.write_bytes(audio.bytes("long_mp3"))
    first = check_sources(auth_client)
    assert track_id in first["invalidated_track_ids"]
    assert get_track(auth_client, track_id)["source_invalid"] is True

    path.write_bytes(original)
    second = check_sources(auth_client)
    assert track_id in second["recovered_track_ids"]
    assert track_id not in second["invalidated_track_ids"]
    track = get_track(auth_client, track_id)
    assert track["source_invalid"] is False
    assert track["status"] == "published"
    assert sha256_file(path) == track["source_sha256"]

    third = check_sources(auth_client)
    assert third["recovered_track_ids"] == []
    assert third["invalidated_track_ids"] == []
    assert third["removed_track_ids"] == []


def test_preview_serves_published_file_when_source_invalid(auth_client, audio):
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    data_dir = auth_client.app.state.store.data_dir
    pub_file = data_dir / "published" / f"{track['short_hash']}.mp3"
    published_bytes = pub_file.read_bytes()
    assert published_bytes == path.read_bytes()

    path.write_bytes(audio.bytes("long_mp3"))
    assert track_id in check_sources(auth_client)["invalidated_track_ids"]
    assert get_track(auth_client, track_id)["source_invalid"] is True

    preview = auth_client.get(f"/api/tracks/{track_id}/audio")
    assert preview.status_code == 200
    assert preview.content == published_bytes
    public = auth_client.get(f"/s/{track['short_hash']}")
    assert public.status_code == 200
    assert public.content == published_bytes


def test_manual_check_does_not_add_new_files(auth_client, audio, test_root):
    folder = test_root / "watch"
    folder.mkdir()
    src = folder / "a.mp3"
    shutil.copy2(audio.path("tagged_mp3"), src)
    add_track_ok(auth_client, src)
    shutil.copy2(audio.path("tagged_flac"), folder / "b.flac")
    result = check_sources(auth_client)
    tracks, counts = list_tracks(auth_client)
    assert counts["all"] == 1
    assert result["removed_track_ids"] == []

    scan = scan_folder(auth_client, folder)
    assert scan.status_code == 200
    assert scan.json()["added_count"] == 1
    tracks, counts = list_tracks(auth_client)
    assert counts["all"] == 2


def test_startup_check_and_tmp_cleanup(config_dir, audio):
    mp3 = audio.path("tagged_mp3")
    flac = audio.path("tagged_flac")
    wav = audio.path("untagged_wav")
    with running_app(config_dir) as (client, app):
        from support import setup_admin

        setup_admin(client)
        unpublished_id = add_track_ok(client, wav)
        published_id, _ = publish_one(client, flac)
        data_dir = app.state.store.data_dir
        stale = data_dir / "tmp" / "stale-partial-file.tmp"
        stale.write_bytes(b"leftover")

    # break sources while the app is stopped
    flac.write_bytes(audio.bytes("long_mp3"))
    wav.unlink()
    assert stale.exists()

    with running_app(config_dir) as (client2, app2):
        stale_gone = not stale.exists()
        assert stale_gone, "startup must clean tmp/"
        login = login_admin(client2, ADMIN_PASSWORD)
        assert login.status_code == 200, login.text
        assert client2.get(f"/api/tracks/{unpublished_id}").status_code == 404
        track = get_track(client2, published_id)
        assert track["status"] == "published"
        assert track["source_invalid"] is True
        assert client2.get(f"/s/{track['short_hash']}").status_code == 200


def test_startup_check_removes_unpublished_and_recovers(config_dir, audio):
    flac = audio.path("tagged_flac")
    with running_app(config_dir) as (client, _app):
        from support import setup_admin

        setup_admin(client)
        published_id, _ = publish_one(client, flac)
        original = flac.read_bytes()
        flac.write_bytes(audio.bytes("long_mp3"))
        # don't run check; break source then restart -> startup invalidates
        unpublished_id = add_track_ok(client, audio.path("untagged_wav"))
        aiff = audio.path("unsupported_aiff")
        # delete aiff source to test unpublished removal on startup
        unpublished2_id = add_track_ok(client, aiff)
        aiff.unlink()

    with running_app(config_dir) as (client2, _app2):
        login_admin(client2, ADMIN_PASSWORD)
        assert get_track(client2, published_id)["source_invalid"] is True
        assert client2.get(f"/api/tracks/{unpublished2_id}").status_code == 404
        # wav still valid
        assert get_track(client2, unpublished_id)["source_invalid"] is False

    flac.write_bytes(original)
    with running_app(config_dir) as (client3, _app3):
        login_admin(client3, ADMIN_PASSWORD)
        assert get_track(client3, published_id)["source_invalid"] is False


def test_timer_check_invalidates(config_dir, audio):
    from netmusic_player.config import ConfigStore

    store = ConfigStore(config_dir)
    store.apply_settings({"source_check": {"interval_seconds": 1}})
    flac = audio.path("tagged_flac")
    with running_app(config_dir) as (client, _app):
        from support import setup_admin

        setup_admin(client)
        track_id, _ = publish_one(client, flac)
        flac.write_bytes(audio.bytes("long_mp3"))
        deadline = time.monotonic() + 8.0
        track = None
        while time.monotonic() < deadline:
            track = get_track(client, track_id)
            if track["source_invalid"]:
                break
            time.sleep(0.1)
        assert track is not None and track["source_invalid"] is True, "timer check did not invalidate within 8s"
        assert track["status"] == "published"


def test_timer_check_does_not_add_entries(config_dir, audio, test_root):
    from netmusic_player.config import ConfigStore

    store = ConfigStore(config_dir)
    store.apply_settings({"source_check": {"interval_seconds": 1}})
    folder = test_root / "timer-watch"
    folder.mkdir()
    with running_app(config_dir) as (client, _app):
        from support import setup_admin

        setup_admin(client)
        shutil.copy2(audio.path("tagged_mp3"), folder / "known.mp3")
        add_track_ok(client, folder / "known.mp3")
        shutil.copy2(audio.path("tagged_flac"), folder / "new.flac")
        time.sleep(2.5)
        tracks, counts = list_tracks(client)
        assert counts["all"] == 1
        assert {t["source_path"] for t in tracks} == {str((folder / "known.mp3").resolve())}


def test_check_skips_track_being_published(auth_client, audio, test_root):
    long_wav = make_tone(test_root / "long.wav", seconds=600, sample_rate=8000)
    track_id = add_track_ok(auth_client, long_wav)
    response = post(
        auth_client,
        "/api/publish/jobs",
        json={"track_ids": [track_id], "transcode": {"format": "mp3", "mp3_bitrate_kbps": 320}},
    )
    assert response.status_code == 200, response.text
    job_id = response.json()["id"]
    try:
        def running():
            job = auth_client.get(f"/api/publish/jobs/{job_id}").json()
            item = job["items"][0]
            return job if item["stage"] in ("verifying", "transcoding", "hashing", "finalizing", "copying") else None

        job = wait_until(running, timeout=10.0, interval=0.01, message="publish item to start")
        result = check_sources(auth_client)
        assert track_id in result["skipped_publishing"] or get_track(auth_client, track_id)["status"] == "published"
        if track_id in result["skipped_publishing"]:
            assert track_id not in result["removed_track_ids"]
    finally:
        # ensure the job finishes or is cancelled cleanly before test teardown
        try:
            job = wait_job(auth_client, job_id, timeout=20.0)
        except AssertionError:
            auth_client.post(f"/api/publish/jobs/{job_id}/cancel")
            wait_job(auth_client, job_id, timeout=20.0)


def test_check_sources_logs_event(auth_client, audio):
    add_track_ok(auth_client, audio.path("tagged_mp3"))
    check_sources(auth_client)
    log_path = data_log_path(auth_client.app)
    wait_until(lambda: log_path.exists() and "source_check" in log_path.read_text(encoding="utf-8"), timeout=5.0, message="source_check log event")
