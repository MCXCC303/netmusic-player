"""Retention expiry, recalculation and archive deletion rules."""

from __future__ import annotations

import time
from datetime import timedelta
from pathlib import Path

import pytest

from support import (
    ADMIN_PASSWORD,
    add_track_ok,
    check_sources,
    data_log_path,
    delete_archive,
    error_code,
    get_track,
    list_tracks,
    login_admin,
    log_has_field,
    parse_iso,
    post,
    publish_and_wait,
    publish_one,
    render_print,
    running_app,
    setup_admin,
    update_settings,
    utc_now,
    wait_until,
    withdraw_track,
)


def data_dir(app) -> Path:
    return app.state.store.data_dir


def arch_path(app, track: dict) -> Path:
    return data_dir(app) / "archived" / f"{track['short_hash']}.{track['published_ext']}"


def test_expiry_on_settings_save_valid_source_returns_unpublished(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    assert withdraw_track(auth_client, track_id).status_code == 200
    withdrawn = get_track(auth_client, track_id)
    archive = arch_path(app, withdrawn)
    assert archive.is_file()
    original = path.read_bytes()

    response = update_settings(auth_client, {"retention": {"days": 0}})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["config"]["retention"]["days"] == 0
    assert body["runtime"]["restart_required"] is False

    # PUT settings triggers an immediate expiry sweep
    track = get_track(auth_client, track_id)
    assert track["status"] == "unpublished"
    assert track["short_hash"] is None
    assert track["published_sha256"] is None
    assert track["published_ext"] is None
    assert track["published_at"] is None
    assert track["withdrawn_at"] is None
    assert track["expires_at"] is None
    assert track["public_url"] is None
    assert not archive.exists()
    assert path.read_bytes() == original
    assert auth_client.get(f"/s/{withdrawn['short_hash']}").status_code == 404
    log_text = data_log_path(app).read_text(encoding="utf-8")
    assert "event=archive_delete" in log_text
    assert log_has_field(log_text, "reason", "expiry")


def test_expiry_reverifies_sources_and_mixed_outcomes(auth_client, audio):
    app = auth_client.app
    # A: valid source -> unpublished
    valid_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    # B: source content changed silently (flag still false) -> deleted
    changed_path = audio.path("tagged_flac")
    changed_id, _ = publish_one(auth_client, changed_path)
    # C: source deleted silently (flag still false) -> deleted
    deleted_path = audio.path("untagged_wav")
    deleted_id, _ = publish_one(auth_client, deleted_path)
    # D: source invalid via check_sources (flag true) -> deleted
    flagged_path = audio.path("unsupported_aiff")
    flagged_id, _ = publish_one(auth_client, flagged_path)
    for track_id in (valid_id, changed_id, deleted_id, flagged_id):
        assert withdraw_track(auth_client, track_id).status_code == 200

    snapshots = {tid: get_track(auth_client, tid) for tid in (valid_id, changed_id, deleted_id, flagged_id)}
    flagged_path.unlink()
    assert flagged_id in check_sources(auth_client)["invalidated_track_ids"]
    # change/delete B and C only after the manual check so their stored flag stays false
    assert get_track(auth_client, changed_id)["source_invalid"] is False
    assert get_track(auth_client, deleted_id)["source_invalid"] is False
    changed_path.write_bytes(audio.bytes("long_mp3"))
    deleted_path.unlink()

    response = update_settings(auth_client, {"retention": {"days": 0}})
    assert response.status_code == 200, response.text

    valid = get_track(auth_client, valid_id)
    assert valid["status"] == "unpublished"
    assert valid["short_hash"] is None
    assert not arch_path(app, snapshots[valid_id]).exists()

    for track_id in (changed_id, deleted_id, flagged_id):
        assert auth_client.get(f"/api/tracks/{track_id}").status_code == 404
        assert not arch_path(app, snapshots[track_id]).exists()
        assert auth_client.get(f"/s/{snapshots[track_id]['short_hash']}").status_code == 404
    # modified source content was not touched
    assert changed_path.read_bytes() == audio.bytes("long_mp3")

    # cover caches of deleted entries are cleaned
    for key in ("tagged_flac", "untagged_wav", "unsupported_aiff"):
        source_hash = snapshots[
            {"tagged_flac": changed_id, "untagged_wav": deleted_id, "unsupported_aiff": flagged_id}[key]
        ]["source_sha256"]
        assert not list((data_dir(app) / "covers").glob(source_hash + ".*"))


def test_expire_result_shape_and_dynamic_now(auth_client, audio):
    app = auth_client.app
    library = app.state.library
    config = app.state.store.get()
    valid_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    invalid_id, _ = publish_one(auth_client, audio.path("tagged_flac"))
    assert withdraw_track(auth_client, valid_id).status_code == 200
    assert withdraw_track(auth_client, invalid_id).status_code == 200
    # mark invalid via stored flag only
    flac_path = Path(get_track(auth_client, invalid_id)["source_path"])
    flac_path.unlink()
    assert invalid_id in check_sources(auth_client)["invalidated_track_ids"]

    # with 30-day retention and now far in the future, both expire
    future = utc_now() + timedelta(days=31)
    result = library.expire_withdrawn(now=future).to_dict(config)
    assert set(result) >= {"expired_count", "entry_deleted_count", "items"}
    assert result["expired_count"] == 2
    assert result["entry_deleted_count"] == 1
    items = {item["track_id"]: item["entry_deleted"] for item in result["items"]}
    assert items == {valid_id: False, invalid_id: True}
    assert get_track(auth_client, valid_id)["status"] == "unpublished"
    assert auth_client.get(f"/api/tracks/{invalid_id}").status_code == 404

    # second sweep is a no-op
    again = library.expire_withdrawn(now=future).to_dict(config)
    assert again["expired_count"] == 0
    assert again["entry_deleted_count"] == 0
    assert again["items"] == []


def test_expire_not_yet_due_and_boundary(auth_client, audio):
    app = auth_client.app
    library = app.state.library
    config = app.state.store.get()
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    assert withdraw_track(auth_client, track_id).status_code == 200
    withdrawn = get_track(auth_client, track_id)
    withdrawn_at = parse_iso(withdrawn["withdrawn_at"])

    before = library.expire_withdrawn(now=withdrawn_at + timedelta(days=29, hours=23)).to_dict(config)
    assert before["expired_count"] == 0
    assert get_track(auth_client, track_id)["status"] == "withdrawn"

    due = library.expire_withdrawn(now=withdrawn_at + timedelta(days=30, seconds=1)).to_dict(config)
    assert due["expired_count"] == 1
    assert due["items"] == [{"track_id": track_id, "entry_deleted": False}]
    assert get_track(auth_client, track_id)["status"] == "unpublished"


def test_retention_change_recalculates_expires_at(auth_client, audio):
    app = auth_client.app
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    assert withdraw_track(auth_client, track_id).status_code == 200
    withdrawn = get_track(auth_client, track_id)
    withdrawn_at = parse_iso(withdrawn["withdrawn_at"])
    assert parse_iso(withdrawn["expires_at"]) == withdrawn_at + timedelta(days=30)

    for days in (5, 60, 10):
        response = update_settings(auth_client, {"retention": {"days": days}})
        assert response.status_code == 200, response.text
        track = get_track(auth_client, track_id)
        assert track["status"] == "withdrawn"
        assert parse_iso(track["expires_at"]) == withdrawn_at + timedelta(days=days)

    # setting to 0 expires immediately (source valid)
    response = update_settings(auth_client, {"retention": {"days": 0}})
    assert response.status_code == 200
    track = get_track(auth_client, track_id)
    assert track["status"] == "unpublished"
    assert track["expires_at"] is None


def test_manual_vs_expiry_archive_delete_log_reason(auth_client, audio):
    app = auth_client.app
    manual_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    expiry_id, _ = publish_one(auth_client, audio.path("tagged_flac"))
    assert withdraw_track(auth_client, manual_id).status_code == 200
    assert withdraw_track(auth_client, expiry_id).status_code == 200
    assert delete_archive(auth_client, manual_id).status_code == 200
    assert update_settings(auth_client, {"retention": {"days": 0}}).status_code == 200
    assert get_track(auth_client, expiry_id)["status"] == "unpublished"
    log_text = data_log_path(app).read_text(encoding="utf-8")
    assert "event=archive_delete" in log_text
    assert log_has_field(log_text, "reason", "manual")
    assert log_has_field(log_text, "reason", "expiry")


def test_scheduler_expiry_sweep(config_dir, audio):
    from netmusic_player.config import ConfigStore

    store = ConfigStore(config_dir)
    store.apply_settings({"retention": {"days": 0}})
    with running_app(config_dir) as (client, app):
        setup_admin(client)
        path = audio.path("tagged_mp3")
        track_id, _ = publish_one(client, path)
        assert withdraw_track(client, track_id).status_code == 200
        # no settings PUT here: scheduler sweep (~1s) must expire it
        track = wait_until(
            lambda: (t := get_track(client, track_id)) if get_track(client, track_id)["status"] == "unpublished" else None,
            timeout=8.0,
            interval=0.1,
            message="scheduler expiry sweep to return track to unpublished",
        )
        assert track["short_hash"] is None
        assert get_track(client, track_id)["expires_at"] is None


def test_published_tracks_never_expire_with_zero_retention(config_dir, audio):
    from netmusic_player.config import ConfigStore

    store = ConfigStore(config_dir)
    store.apply_settings({"retention": {"days": 0}})
    with running_app(config_dir) as (client, _app):
        setup_admin(client)
        track_id, _ = publish_one(client, audio.path("tagged_mp3"))
        time.sleep(2.2)
        track = get_track(client, track_id)
        assert track["status"] == "published"
        assert track["short_hash"] is not None
        assert client.get(f"/s/{track['short_hash']}").status_code == 200


def test_startup_expiry_sweep(config_dir, audio):
    valid_path = audio.path("tagged_mp3")
    changed_path = audio.path("tagged_flac")
    with running_app(config_dir) as (client, _app):
        setup_admin(client)
        valid_id, _ = publish_one(client, valid_path)
        changed_id, _ = publish_one(client, changed_path)
        assert withdraw_track(client, valid_id).status_code == 200
        assert withdraw_track(client, changed_id).status_code == 200
        snapshots = {
            valid_id: get_track(client, valid_id),
            changed_id: get_track(client, changed_id),
        }

    # set retention to 0 while stopped; alter changed source without check
    from netmusic_player.config import ConfigStore

    ConfigStore(config_dir).apply_settings({"retention": {"days": 0}})
    changed_path.write_bytes(audio.bytes("long_mp3"))

    with running_app(config_dir) as (client2, app2):
        login_admin(client2, ADMIN_PASSWORD)
        valid = get_track(client2, valid_id)
        assert valid["status"] == "unpublished"
        assert valid["short_hash"] is None
        assert client2.get(f"/api/tracks/{changed_id}").status_code == 404
        dd = data_dir(app2)
        for snapshot in snapshots.values():
            assert not (dd / "archived" / f"{snapshot['short_hash']}.{snapshot['published_ext']}").exists()
            assert not (dd / "published" / f"{snapshot['short_hash']}.{snapshot['published_ext']}").exists()
        assert client2.get(f"/s/{snapshots[valid_id]['short_hash']}").status_code == 404
        assert client2.get(f"/s/{snapshots[changed_id]['short_hash']}").status_code == 404


def test_expired_track_excluded_from_print(auth_client, audio):
    app = auth_client.app
    valid_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    invalid_id, _ = publish_one(auth_client, audio.path("tagged_flac"))
    assert withdraw_track(auth_client, valid_id).status_code == 200
    assert withdraw_track(auth_client, invalid_id).status_code == 200
    Path(get_track(auth_client, invalid_id)["source_path"]).unlink()
    check_sources(auth_client)
    assert update_settings(auth_client, {"retention": {"days": 0}}).status_code == 200
    response = render_print(auth_client, [valid_id, invalid_id])
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["text"] == ""
    assert payload["included_track_ids"] == []
    excluded = {entry["track_id"]: entry["reason"] for entry in payload["excluded"]}
    assert excluded == {valid_id: "unpublished", invalid_id: "not_found"}


def test_expiry_after_restore_does_not_expire(auth_client, audio):
    app = auth_client.app
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    assert withdraw_track(auth_client, track_id).status_code == 200
    assert update_settings(auth_client, {"retention": {"days": 1}}).status_code == 200
    assert get_track(auth_client, track_id)["status"] == "withdrawn"
    assert update_settings(auth_client, {"retention": {"days": 0}}).status_code == 200
    # expired now: back to unpublished
    assert get_track(auth_client, track_id)["status"] == "unpublished"
    job = publish_and_wait(auth_client, [track_id])
    assert job["items"][0]["status"] == "success"
    assert get_track(auth_client, track_id)["status"] == "published"
    time.sleep(1.5)
    assert get_track(auth_client, track_id)["status"] == "published"
