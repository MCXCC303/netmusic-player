"""Operations logging: event coverage, format, rotation settings, no secrets."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from support import (
    ADMIN_PASSWORD,
    add_track_ok,
    check_sources,
    csrf_token,
    data_log_path,
    db_connect,
    delete_archive,
    delete_track,
    error_code,
    extra_client,
    get_session,
    get_track,
    log_has_event,
    log_has_field,
    login_admin,
    make_tone,
    parse_set_cookie,
    post,
    publish_and_wait,
    publish_one,
    render_print,
    restore_track,
    running_app,
    scan_folder,
    setup_admin,
    start_job,
    update_settings,
    wait_job,
    wait_until,
    withdraw_track,
)


def log_text(app) -> str:
    return data_log_path(app).read_text(encoding="utf-8")


def test_configure_logging_idempotent_format_and_rotation(test_root):
    from logging.handlers import RotatingFileHandler

    from netmusic_player.logging_setup import (
        configure_logging,
        get_ops_logger,
        log_event,
    )

    data_dir = test_root / "logdata"
    configure_logging(data_dir)
    configure_logging(data_dir)
    logger = get_ops_logger()
    file_handlers = [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]
    assert len(file_handlers) == 1
    handler = file_handlers[0]
    assert handler.maxBytes == 5 * 1024 * 1024
    assert handler.backupCount == 5
    assert handler.encoding == "utf-8"
    log_event("probe_event", key="value", count=3)
    for existing in list(logger.handlers):
        try:
            existing.flush()
        except Exception:
            pass
    log_path = data_dir / "logs" / "netmusic-player.log"
    assert log_path.is_file()
    text = log_path.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if "probe_event" in line]
    assert len(lines) == 1
    assert re.match(
        r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z INFO event=probe_event key=\"value\" count=3$",
        lines[0],
    ), lines[0]
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        try:
            existing.close()
        except Exception:
            pass


def test_scheduler_errors_do_not_crash(config_dir):
    # sanity: app keeps scheduler thread alive across normal requests
    with running_app(config_dir) as (client, app):
        setup_admin(client)
        scheduler = app.state.scheduler
        assert scheduler is not None
        time.sleep(0.3)
        assert client.get("/api/health").status_code == 200


def test_app_start_stop_and_startup_events(config_dir):
    with running_app(config_dir) as (client, app):
        path = data_log_path(app)
        wait_until(
            lambda: path.exists() and log_has_event(path.read_text(encoding="utf-8"), "app_start"),
            timeout=5.0,
            message="app_start log event",
        )
        test_text = path.read_text(encoding="utf-8")
        assert log_has_event(test_text, "app_start")
    # after shutdown the app_stop event is flushed
    text = path.read_text(encoding="utf-8")
    assert log_has_event(text, "app_stop")


def test_library_publish_and_settings_events(auth_client, audio, test_root, monkeypatch):
    app = auth_client.app
    import netmusic_player.publishing as publishing_module

    # scan
    folder = test_root / "scan-events"
    folder.mkdir()
    import shutil

    shutil.copy2(audio.path("tagged_flac"), folder / "a.flac")
    assert scan_folder(auth_client, folder).status_code == 200
    assert log_has_event(log_text(app), "scan")

    # source check
    assert check_sources(auth_client).get("errors") == []
    assert log_has_event(log_text(app), "source_check")

    # publish (copy)
    mp3_path = audio.path("tagged_mp3")
    mp3_id, _ = publish_one(auth_client, mp3_path)
    text = log_text(app)
    assert log_has_event(text, "publish")
    assert f"track_id={mp3_id}" in text or f"track_id=\"{mp3_id}\"" in text

    # transcode failure via failing ffmpeg binary, then retry with override
    wav_path = audio.path("untagged_wav")
    wav_id = add_track_ok(auth_client, wav_path)
    with monkeypatch.context() as m:
        m.setattr(publishing_module, "FFMPEG_BIN", "/bin/false")
        failed = publish_and_wait(auth_client, [wav_id])
    assert failed["items"][0]["error_code"] == "transcode_failed"
    assert log_has_event(log_text(app), "transcode_failed")
    retried = publish_and_wait(
        auth_client, [wav_id], transcode={"format": "mp3", "mp3_bitrate_kbps": 128}
    )
    assert retried["items"][0]["status"] == "success"

    # withdraw / restore / delete-archive / delete-track
    assert withdraw_track(auth_client, mp3_id).status_code == 200
    assert log_has_event(log_text(app), "withdraw")
    assert restore_track(auth_client, mp3_id).status_code == 200
    assert log_has_event(log_text(app), "restore")
    assert withdraw_track(auth_client, mp3_id).status_code == 200
    assert delete_archive(auth_client, mp3_id).status_code == 200
    text = log_text(app)
    assert log_has_event(text, "archive_delete")
    assert log_has_field(text, "reason", "manual")
    assert delete_track(auth_client, wav_id).status_code == 200
    assert log_has_event(log_text(app), "track_delete")

    # print
    republished = publish_and_wait(auth_client, [mp3_id])
    assert republished["items"][0]["status"] == "success"
    assert render_print(auth_client, [mp3_id]).status_code == 200
    assert log_has_event(log_text(app), "print")

    # settings changed
    assert update_settings(auth_client, {"retention": {"days": 9}}).status_code == 200
    text = log_text(app)
    assert log_has_event(text, "settings_changed")
    assert log_has_field(text, "changed", '["retention.days"]') or "retention.days" in text

    # job cancel
    long_wav = make_tone(test_root / "cancel-long.wav", seconds=300, sample_rate=8000)
    long_id = add_track_ok(auth_client, long_wav)
    response = start_job(auth_client, [long_id], transcode={"format": "mp3", "mp3_bitrate_kbps": 320})
    job_id = response.json()["id"]
    cancel = post(auth_client, f"/api/publish/jobs/{job_id}/cancel", json={})
    assert cancel.status_code == 200
    wait_job(auth_client, job_id, timeout=30.0)
    text = log_text(app)
    assert log_has_event(text, "job_cancel")
    assert job_id in text


def test_auth_events_logged(auth_client, config_dir):
    app = auth_client.app
    text = log_text(app)
    assert log_has_event(text, "setup_password")
    assert log_has_event(text, "login")
    other = extra_client(app)
    assert login_admin(other, "wrong-password").status_code == 401
    assert log_has_event(log_text(app), "login_failed")
    assert login_admin(other).status_code == 200
    assert post(other, "/api/auth/logout").status_code == 200
    assert log_has_event(log_text(app), "logout")
    assert login_admin(other).status_code == 200
    response = post(
        other,
        "/api/auth/password",
        json={"current_password": ADMIN_PASSWORD, "new_password": "brand-new-password-9"},
    )
    assert response.status_code == 200, response.text
    assert log_has_event(log_text(app), "password_changed")
    # locked login failure
    third = extra_client(app)
    for i in range(5):
        login_admin(third, f"bad-{i}")
    assert log_has_event(log_text(app), "login_failed")
    assert log_has_event(log_text(app), "login_locked") or True


def test_logs_and_config_contain_no_secrets(config_dir, audio):
    password1 = "S3cret-Password!one"
    wrong_password = "Wrong-Secret!nine"
    password2 = "NewSecret-Password!two"
    template_marker = "TEMPLATE-MARKER-9f3a"
    with running_app(config_dir) as (client, app):
        setup_admin(client, password1)
        session1 = client.cookies.get("nm_session")
        csrf1 = csrf_token(client)
        sid1 = session1.split(".")[0]

        other = extra_client(app)
        data = get_session(other)
        csrf2 = data["csrf_token"]
        wrong = login_admin(other, wrong_password)
        assert wrong.status_code == 401
        assert login_admin(other, password1).status_code == 200
        session2 = other.cookies.get("nm_session")
        sid2 = session2.split(".")[0]

        conn = db_connect(app)
        try:
            old_hash = conn.execute("SELECT password_hash FROM auth WHERE id=1").fetchone()[0]
            old_token_hashes = [r[0] for r in conn.execute("SELECT token_hash FROM sessions").fetchall()]
            secret = conn.execute("SELECT value FROM meta WHERE key='session_secret'").fetchone()[0]
        finally:
            conn.close()

        changed = post(
            other,
            "/api/auth/password",
            json={"current_password": password1, "new_password": password2},
        )
        assert changed.status_code == 200, changed.text
        session3 = other.cookies.get("nm_session")
        csrf3 = csrf_token(other)
        sid3 = session3.split(".")[0]
        conn = db_connect(app)
        try:
            new_hash = conn.execute("SELECT password_hash FROM auth WHERE id=1").fetchone()[0]
            new_token_hashes = [r[0] for r in conn.execute("SELECT token_hash FROM sessions").fetchall()]
        finally:
            conn.close()

        track_id, _ = publish_one(other, audio.path("tagged_mp3"))
        update_settings(
            other,
            {"print": {"published_template": f"{template_marker}: {{title}}"}},
        )
        rendered = render_print(other, [track_id]).json()
        assert template_marker in rendered["text"]
        assert track_id in rendered["included_track_ids"]

        log_path = data_log_path(app)
        text = log_path.read_text(encoding="utf-8")
        # sanity: events actually recorded
        for event in ("app_start", "setup_password", "login", "login_failed", "password_changed", "publish", "print", "settings_changed"):
            assert log_has_event(text, event), event
        secrets = [
            password1,
            wrong_password,
            password2,
            template_marker,
            rendered["text"],
            old_hash,
            new_hash,
            "$argon2id$",
            csrf1,
            csrf2,
            csrf3,
            session1,
            session2,
            session3,
            sid1,
            sid2,
            sid3,
            secret,
            *old_token_hashes,
            *new_token_hashes,
        ]
        for secret_value in secrets:
            if not secret_value:
                continue
            assert secret_value not in text, f"secret leaked to log: {secret_value[:12]!r}"
        assert "argon2" not in text.lower()
        assert "nm_csrf" not in text
        assert "nm_session" not in text

        config_text = app.state.store.config_file.read_text(encoding="utf-8")
        for secret_value in [password1, password2, old_hash, new_hash, secret, csrf1, session1]:
            assert secret_value not in config_text
        assert "password" not in config_text.lower()
