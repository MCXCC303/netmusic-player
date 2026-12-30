"""Regression tests for auditor-confirmed fixes (task-11)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from support import (
    ADMIN_PASSWORD,
    WORKSPACE,
    add_track,
    add_track_ok,
    check_sources,
    csrf_token,
    data_log_path,
    db_connect,
    error_code,
    extra_client,
    get_job,
    get_session,
    get_track,
    list_tracks,
    login_admin,
    log_has_event,
    log_has_field,
    make_tone,
    parse_set_cookie,
    post,
    publish_and_wait,
    publish_one,
    running_app,
    scan_folder,
    set_cookie_header,
    setup_admin,
    sha256_file,
    start_job,
    update_settings,
    utc_now,
    wait_job,
    wait_until,
    withdraw_track,
)


def data_dir(app) -> Path:
    return app.state.store.data_dir


def huge_range_values() -> list[str]:
    nine = "9" * 5000
    zeros = "0" * 5000
    return [
        f"bytes={nine}-",
        f"bytes=0-{nine}",
        f"bytes={nine}-{nine}",
        f"bytes={zeros}-1",
        f"bytes={zeros}-{nine}",
    ]


def test_range_huge_digits_returns_416_everywhere(auth_client, audio):
    app = auth_client.app
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    track = get_track(auth_client, track_id)
    dd = data_dir(app)
    endpoints = {
        f"/s/{track['short_hash']}": (dd / "published" / f"{track['short_hash']}.mp3").stat().st_size,
        f"/api/tracks/{track_id}/audio": (dd / "published" / f"{track['short_hash']}.mp3").stat().st_size,
        f"/api/tracks/{track_id}/cover": len(
            list((dd / "covers").glob(track["source_sha256"] + ".*"))[0].read_bytes()
        ),
    }
    for url, size in endpoints.items():
        for range_value in huge_range_values():
            response = auth_client.get(url, headers={"Range": range_value})
            assert response.status_code == 416, (url, range_value[:24], response.status_code, response.text[:120])
            assert response.headers["content-range"] == f"bytes */{size}"
            assert response.content == b""
            assert response.headers["cache-control"] == "no-store"
        # HEAD with huge range also 416, no body
        head = auth_client.head(url, headers={"Range": f"bytes={'9' * 5000}-"})
        assert head.status_code == 416
        assert head.content == b""
        assert head.headers["content-range"] == f"bytes */{size}"
    # normal ranges still work after the flood of bad ranges
    ok = auth_client.get(
        f"/s/{track['short_hash']}", headers={"Range": "bytes=0-9"}
    )
    assert ok.status_code == 206
    assert len(ok.content) == 10
    preview_ok = auth_client.get(
        f"/api/tracks/{track_id}/audio", headers={"Range": "bytes=0-9"}
    )
    assert preview_ok.status_code == 206
    assert len(preview_ok.content) == 10


def test_unreadable_add_track_returns_403_permission_denied(auth_client, audio, test_root):
    if os.geteuid() == 0:
        pytest.skip("running as root; chmod 000 does not block reads")
    locked = test_root / "locked.wav"
    shutil.copy2(audio.path("untagged_wav"), locked)
    os.chmod(locked, 0o000)
    try:
        response = add_track(auth_client, locked)
        assert response.status_code == 403, response.text
        assert error_code(response) == "permission_denied"
    finally:
        os.chmod(locked, 0o644)

    locked_dir = test_root / "locked-dir"
    locked_dir.mkdir()
    inside = locked_dir / "song.wav"
    shutil.copy2(audio.path("untagged_wav"), inside)
    os.chmod(locked_dir, 0o000)
    try:
        response = add_track(auth_client, inside)
        assert response.status_code == 403, response.text
        assert error_code(response) == "permission_denied"
    finally:
        os.chmod(locked_dir, 0o755)

    tracks, counts = list_tracks(auth_client)
    assert counts["all"] == 0
    # once readable, the same file adds normally
    response = add_track(auth_client, locked)
    assert response.status_code == 200, response.text
    assert response.json()["added"] is True


def test_s_unmatched_subpaths_empty_404_and_405(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    short = get_track(auth_client, track_id)["short_hash"]
    no_store = {"cache-control": "no-store"}

    unmatched = [
        "/s",
        "/s/",
        "/s/a/b",
        f"/s/{short}/extra",
        f"/s/{short}/x/y",
        "/s/not-a-hash/extra",
        "/s//",
    ]
    for path in unmatched:
        response = auth_client.get(path)
        assert response.status_code == 404, (path, response.status_code, response.text[:120])
        assert response.content == b"", (path, response.content[:120])
        for key, value in no_store.items():
            assert response.headers.get(key) == value, (path, key, response.headers.get(key))
        head = auth_client.head(path)
        assert head.status_code == 404, path
        assert head.content == b""
        assert head.headers.get("cache-control") == "no-store"
        for method in ("post", "put", "patch", "delete"):
            r = getattr(auth_client, method)(path)
            assert r.status_code == 405, (method, path, r.status_code)
            assert r.content == b""
            allow = r.headers.get("allow", "")
            assert "GET" in allow and "HEAD" in allow, (path, allow)
            assert r.headers.get("cache-control") == "no-store"

    # valid single-segment public route still works
    ok = auth_client.get(f"/s/{short}")
    assert ok.status_code == 200
    assert len(ok.content) > 0


def test_put_settings_does_not_trigger_source_check(auth_client, audio):
    app = auth_client.app
    path = audio.path("tagged_flac")
    track_id, _ = publish_one(auth_client, path)
    log_path = data_log_path(app)
    baseline = log_path.read_text(encoding="utf-8").count("event=source_check")

    # change the source; only a scheduled/manual check should notice
    path.write_bytes(audio.bytes("long_mp3"))
    response = update_settings(auth_client, {"retention": {"days": 29}, "ui": {"theme": "dark"}})
    assert response.status_code == 200, response.text
    time.sleep(1.0)
    track = get_track(auth_client, track_id)
    assert track["source_invalid"] is False, "PUT /api/settings must not run source checks"
    assert track["status"] == "published"
    text = log_path.read_text(encoding="utf-8")
    assert text.count("event=source_check") == baseline
    # the normal manual trigger still detects it
    result = check_sources(auth_client)
    assert track_id in result["invalidated_track_ids"]


def test_job_history_capped_at_fifty(auth_client, audio, test_root):
    base_bytes = audio.path("tagged_mp3").read_bytes()
    job_ids: list[str] = []
    for index in range(52):
        path = test_root / f"cap-{index}.mp3"
        path.write_bytes(base_bytes + bytes([index]))
        track_id = add_track_ok(auth_client, path)
        response = start_job(auth_client, [track_id])
        assert response.status_code == 200, response.text
        job_id = response.json()["id"]
        job_ids.append(job_id)
        finished = wait_job(auth_client, job_id, timeout=20.0)
        assert finished["status"] == "completed"
        assert finished["items"][0]["status"] == "success", finished["items"][0]

    response = auth_client.get("/api/publish/jobs")
    assert response.status_code == 200
    jobs = response.json()["jobs"]
    assert len(jobs) == 50
    assert [job["id"] for job in jobs] == list(reversed(job_ids[-50:]))
    # the two oldest jobs were evicted
    for evicted in job_ids[:2]:
        missing = auth_client.get(f"/api/publish/jobs/{evicted}")
        assert missing.status_code == 404
        assert error_code(missing) == "job_not_found"
    assert get_job(auth_client, job_ids[-1])["status"] == "completed"
    assert get_job(auth_client, job_ids[-50])["status"] == "completed"


def tmp_files(app) -> list[Path]:
    tmp = data_dir(app) / "tmp"
    if not tmp.exists():
        return []
    return [p for p in tmp.rglob("*") if p.is_file()]


def published_files(app) -> list[Path]:
    pub = data_dir(app) / "published"
    return [p for p in pub.iterdir() if p.is_file()]


def auth_row(app) -> dict:
    conn = db_connect(app)
    try:
        return dict(conn.execute("SELECT * FROM auth WHERE id=1").fetchone())
    finally:
        conn.close()


def session_rows(app) -> list[dict]:
    conn = db_connect(app)
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM sessions").fetchall()]
    finally:
        conn.close()


def run_cli(args: list[str], env_extra: dict[str, str] | None = None, timeout: float = 30.0):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(WORKSPACE) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "netmusic_player", *args],
        cwd=str(WORKSPACE),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def test_empty_session_cookie_logout_requires_csrf(auth_client):
    app = auth_client.app
    anon = extra_client(app)
    # empty nm_session cookie still counts as a session cookie -> CSRF required
    response = anon.post("/api/auth/logout", headers={"Cookie": "nm_session="})
    assert response.status_code == 403
    assert error_code(response) == "csrf_failed"
    # malformed non-empty cookie behaves the same way
    response = anon.post("/api/auth/logout", headers={"Cookie": "nm_session=abc.def"})
    assert response.status_code == 403
    assert error_code(response) == "csrf_failed"
    # no nm_session cookie at all -> anonymous logout is allowed without CSRF
    anon2 = extra_client(app)
    response = anon2.post("/api/auth/logout")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    # empty cookie + valid CSRF -> 200 and cookie cleared
    anon3 = extra_client(app)
    data = get_session(anon3)
    token = data["csrf_token"]
    response = anon3.post(
        "/api/auth/logout",
        headers={
            "Cookie": f"nm_session=; nm_csrf={token}",
            "X-CSRF-Token": token,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True}
    value, attrs = parse_set_cookie(response, "nm_session")
    assert value == ""
    assert attrs.get("max-age") == "0" or "expires" in attrs
    # real session still requires CSRF; with CSRF it logs out
    assert auth_client.post("/api/auth/logout").status_code == 403
    assert auth_client.get("/api/tracks").status_code == 200
    assert post(auth_client, "/api/auth/logout").status_code == 200


def test_login_overlong_and_non_string_password_rejected_without_lockout(auth_client):
    app = auth_client.app
    before = auth_row(app)
    other = extra_client(app)
    response = login_admin(other, "x" * 1025)
    assert response.status_code == 422, response.text
    assert error_code(response) == "validation_error"
    details = response.json()["error"].get("details")
    assert isinstance(details, dict) and any("password" in key for key in details), details
    row = auth_row(app)
    assert row["failed_attempts"] == before["failed_attempts"] == 0
    assert row["locked_until"] is None
    assert other.cookies.get("nm_session") is None

    data = get_session(other)
    response = other.post(
        "/api/auth/login",
        json={"password": 12345678},
        headers={"X-CSRF-Token": data["csrf_token"]},
    )
    assert response.status_code == 422
    assert error_code(response) == "validation_error"
    assert auth_row(app)["failed_attempts"] == 0

    # a 1024-character wrong password is still a normal credential failure
    response = login_admin(other, "y" * 1024)
    assert response.status_code == 401
    assert error_code(response) == "invalid_credentials"
    assert response.json()["error"]["details"]["remaining_attempts"] == 4
    # then correct password succeeds and resets counters
    response = login_admin(other, ADMIN_PASSWORD)
    assert response.status_code == 200, response.text
    assert response.json()["authenticated"] is True
    row = auth_row(app)
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None


def test_password_change_body_validation(auth_client):
    app = auth_client.app
    before_hash = auth_row(app)["password_hash"]
    cases = [
        ({"current_password": 123, "new_password": "abcdefgh"}, 422, "validation_error", "current_password"),
        ({"current_password": ADMIN_PASSWORD, "new_password": 12345678}, 422, "validation_error", "new_password"),
        ({"current_password": "z" * 1025, "new_password": "abcdefgh"}, 400, "invalid_current_password", None),
        ({"current_password": ADMIN_PASSWORD, "new_password": "z" * 1025}, 422, "weak_password", None),
    ]
    for body, status, code, field in cases:
        response = post(auth_client, "/api/auth/password", json=body)
        assert response.status_code == status, (body.keys(), response.status_code, response.text)
        assert error_code(response) == code, (body.keys(), response.text)
        if field:
            details = response.json()["error"].get("details")
            assert isinstance(details, dict) and field in details, details
    assert auth_row(app)["password_hash"] == before_hash
    assert auth_client.get("/api/tracks").status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"track_ids": [True]},
        {"track_ids": ["1"]},
        {"track_ids": [1.0]},
        {"track_ids": [1, False]},
        {"track_ids": "1"},
        {"track_ids": [None]},
    ],
)
def test_print_strict_track_ids(auth_client, body):
    response = post(auth_client, "/api/print/render", json=body)
    assert response.status_code == 422, (body, response.status_code, response.text)
    assert error_code(response) == "validation_error"


@pytest.mark.parametrize(
    "body",
    [
        {"track_ids": [True]},
        {"track_ids": ["1"]},
        {"track_ids": [1.5]},
        {"track_ids": [1, True]},
        {"track_ids": "1"},
        {"track_ids": [1], "unknown": True},
        {"track_ids": [1], "transcode": {"format": "mp3", "mp3_bitrate_kbps": True}},
    ],
)
def test_publish_strict_body(auth_client, body):
    response = post(auth_client, "/api/publish/jobs", json=body)
    assert response.status_code == 422, (body, response.status_code, response.text)
    assert error_code(response) == "validation_error"


def test_concurrent_wrong_logins_serialize_lockout(auth_client):
    from netmusic_player.security import ApiError

    app = auth_client.app
    auth = app.state.auth
    initial_sessions = len(session_rows(app))
    barrier = threading.Barrier(5)
    results: list[tuple[str, int | None]] = []
    lock = threading.Lock()

    def attempt():
        barrier.wait(timeout=10)
        try:
            auth.login("wrong-password-concurrent")
            with lock:
                results.append(("ok", None))
        except ApiError as exc:
            with lock:
                results.append((exc.code, exc.status_code))

    threads = [threading.Thread(target=attempt) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert len(results) == 5, results
    codes = [item[0] for item in results]
    assert "ok" not in codes, codes
    assert codes.count("invalid_credentials") == 4, codes
    assert codes.count("login_locked") == 1, codes
    row = auth_row(app)
    assert row["failed_attempts"] == 5
    assert row["locked_until"] is not None
    assert len(session_rows(app)) == initial_sessions

    with pytest.raises(ApiError) as excinfo:
        auth.login(ADMIN_PASSWORD)
    assert excinfo.value.code == "login_locked"
    assert excinfo.value.status_code == 429
    other = extra_client(app)
    response = login_admin(other, ADMIN_PASSWORD)
    assert response.status_code == 429
    assert error_code(response) == "login_locked"
    assert row["locked_until"] == response.json()["error"]["details"]["locked_until"]


def test_concurrent_login_old_password_vs_change_password(auth_client):
    from netmusic_player.security import ApiError

    app = auth_client.app
    auth = app.state.auth
    current = ADMIN_PASSWORD
    session_stub = SimpleNamespace(remember=False)
    for round_index in range(4):
        old_password = current
        new_password = f"new-secret-password-{round_index}-abcdef"
        barrier = threading.Barrier(2)
        login_result: dict = {}
        change_result: dict = {}

        def do_login():
            barrier.wait(timeout=10)
            try:
                outcome = auth.login(old_password)
                login_result["sid"] = outcome.sid
                login_result["code"] = "ok"
            except ApiError as exc:
                login_result["code"] = exc.code

        def do_change():
            barrier.wait(timeout=10)
            try:
                outcome = auth.change_password(None, session_stub, old_password, new_password)
                change_result["sid"] = outcome.sid
                change_result["code"] = "ok"
            except ApiError as exc:
                change_result["code"] = exc.code

        threads = [threading.Thread(target=do_login), threading.Thread(target=do_change)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert change_result.get("code") == "ok", change_result
        assert login_result.get("code") in ("ok", "invalid_credentials", "login_locked"), login_result
        rows = session_rows(app)
        assert len(rows) == 1, f"round {round_index}: {rows}"
        token_hashes = {row["token_hash"] for row in rows}
        assert auth.token_hash_for(change_result["sid"]) in token_hashes
        if login_result.get("code") == "ok":
            assert auth.token_hash_for(login_result["sid"]) not in token_hashes
        with pytest.raises(ApiError) as excinfo:
            auth.login(old_password)
        assert excinfo.value.code == "invalid_credentials"
        outcome = auth.login(new_password)
        assert outcome.sid
        current = new_password


def test_login_during_and_after_cli_reset_creates_no_session(config_dir):
    from netmusic_player.security import ApiError

    with running_app(config_dir) as (client, app):
        setup_admin(client, ADMIN_PASSWORD)
        old_cookie = client.cookies.get("nm_session")
        assert old_cookie
        auth = app.state.auth
        assert len(session_rows(app)) == 1
        env = dict(os.environ)
        env["PYTHONPATH"] = str(WORKSPACE) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "netmusic_player",
                "reset-password",
                "--config-dir",
                str(config_dir),
            ],
            cwd=str(WORKSPACE),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        barrier = threading.Barrier(12)
        results: list[tuple[str, str | None]] = []
        lock = threading.Lock()

        def attempt():
            barrier.wait(timeout=10)
            try:
                outcome = auth.login(ADMIN_PASSWORD)
                with lock:
                    results.append(("ok", outcome.sid))
            except ApiError as exc:
                with lock:
                    results.append((exc.code, None))

        threads = [threading.Thread(target=attempt) for _ in range(12)]
        for thread in threads:
            thread.start()
        stdout, stderr = proc.communicate(timeout=30)
        for thread in threads:
            thread.join(timeout=30)
        assert proc.returncode == 0, stderr
        assert "Next step" in stdout
        assert len(results) == 12, results
        codes = [code for code, _sid in results]
        assert all(
            code in ("ok", "invalid_credentials", "not_initialized", "login_locked")
            for code in codes
        ), codes
        assert auth_row(app)["password_hash"] is None
        assert session_rows(app) == []
        for code, sid in results:
            if code == "ok" and sid:
                cookie = auth.make_session_cookie_value(sid)
                probe = extra_client(app)
                payload = probe.get(
                    "/api/auth/session", headers={"Cookie": f"nm_session={cookie}"}
                ).json()
                assert payload["authenticated"] is False
        probe = extra_client(app)
        old_payload = probe.get(
            "/api/auth/session", headers={"Cookie": f"nm_session={old_cookie}"}
        ).json()
        assert old_payload["authenticated"] is False
        with pytest.raises(ApiError) as excinfo:
            auth.login(ADMIN_PASSWORD)
        assert excinfo.value.code == "not_initialized"
        fresh = extra_client(app)
        response = login_admin(fresh, ADMIN_PASSWORD)
        assert response.status_code == 409
        assert error_code(response) == "not_initialized"
        # a new setup works after reset
        setup_admin(fresh, "after-reset-password-1")
        assert fresh.get("/api/tracks").status_code == 200


def test_source_check_read_error_preserves_state(auth_client, audio):
    if os.geteuid() == 0:
        pytest.skip("running as root; chmod 000 does not block reads")
    app = auth_client.app
    published_path = audio.path("tagged_mp3")
    published_id, _ = publish_one(auth_client, published_path)
    unpublished_path = audio.path("tagged_flac")
    unpublished_id = add_track_ok(auth_client, unpublished_path)
    os.chmod(published_path, 0o000)
    os.chmod(unpublished_path, 0o000)
    try:
        result = check_sources(auth_client)
        error_paths = {entry["path"] for entry in result["errors"]}
        assert str(published_path) in error_paths, result["errors"]
        assert str(unpublished_path) in error_paths, result["errors"]
        for entry in result["errors"]:
            assert entry.get("message")
            assert "track_id" in entry
        assert result["invalidated_track_ids"] == []
        assert result["removed_track_ids"] == []
        assert result["recovered_track_ids"] == []
        pub_track = get_track(auth_client, published_id)
        unpub_track = get_track(auth_client, unpublished_id)
        assert pub_track["status"] == "published"
        assert pub_track["source_invalid"] is False
        assert unpub_track["status"] == "unpublished"
        assert unpub_track["source_invalid"] is False
        assert auth_client.get(f"/s/{pub_track['short_hash']}").status_code == 200
        assert auth_client.get(f"/s/{pub_track['short_hash']}").content
    finally:
        os.chmod(published_path, 0o644)
        os.chmod(unpublished_path, 0o644)
    after = check_sources(auth_client)
    assert after["errors"] == []
    assert after["invalidated_track_ids"] == []
    assert after["removed_track_ids"] == []
    assert get_track(auth_client, published_id)["status"] == "published"
    assert get_track(auth_client, unpublished_id)["status"] == "unpublished"


def test_expiry_skips_unreadable_source(auth_client, audio):
    if os.geteuid() == 0:
        pytest.skip("running as root; chmod 000 does not block reads")
    app = auth_client.app
    path = audio.path("tagged_flac")
    track_id, _ = publish_one(auth_client, path)
    assert withdraw_track(auth_client, track_id).status_code == 200
    track = get_track(auth_client, track_id)
    archived = data_dir(app) / "archived" / f"{track['short_hash']}.flac"
    assert archived.is_file()
    library = app.state.library
    config = app.state.store.get()
    future = utc_now() + timedelta(days=31)
    os.chmod(path, 0o000)
    try:
        result = library.expire_withdrawn(now=future).to_dict(config)
        assert result["expired_count"] == 0
        assert result["items"] == []
        current = get_track(auth_client, track_id)
        assert current["status"] == "withdrawn"
        assert current["source_invalid"] is False
        assert archived.is_file()
        assert auth_client.get(f"/s/{current['short_hash']}").status_code == 410
    finally:
        os.chmod(path, 0o644)
    result = library.expire_withdrawn(now=future).to_dict(config)
    assert result["expired_count"] == 1
    assert result["items"] == [{"track_id": track_id, "entry_deleted": False}]
    assert get_track(auth_client, track_id)["status"] == "unpublished"
    assert not archived.exists()


def test_check_and_expiry_read_error_monkeypatched(auth_client, audio, monkeypatch):
    app = auth_client.app
    import netmusic_player.library as library_module

    real_sha256 = library_module.sha256_file
    pub_path = audio.path("tagged_mp3")
    pub_id, _ = publish_one(auth_client, pub_path)
    wd_path = audio.path("tagged_flac")
    wd_id, _ = publish_one(auth_client, wd_path)
    assert withdraw_track(auth_client, wd_id).status_code == 200
    wd_track = get_track(auth_client, wd_id)
    archived = data_dir(app) / "archived" / f"{wd_track['short_hash']}.flac"
    blocked = {pub_path.resolve(), wd_path.resolve()}

    def fake_sha256(path, *args, **kwargs):
        if Path(path).resolve() in blocked:
            raise PermissionError(13, "Permission denied (simulated)", str(path))
        return real_sha256(path, *args, **kwargs)

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(library_module, "sha256_file", fake_sha256)
        result = check_sources(auth_client)
        assert pub_id not in result["invalidated_track_ids"]
        assert pub_id not in result["removed_track_ids"]
        assert wd_id not in result["invalidated_track_ids"]
        assert wd_id not in result["removed_track_ids"]
        error_paths = {entry["path"] for entry in result["errors"]}
        assert str(pub_path) in error_paths
        assert str(wd_path) in error_paths
        assert get_track(auth_client, pub_id)["source_invalid"] is False
        assert get_track(auth_client, wd_id)["status"] == "withdrawn"
        future = utc_now() + timedelta(days=31)
        expired = app.state.library.expire_withdrawn(now=future).to_dict(app.state.store.get())
        assert expired["expired_count"] == 0
        assert get_track(auth_client, wd_id)["status"] == "withdrawn"
        assert archived.is_file()

    # once readable, break the sources and run the same sweep again
    pub_path.unlink()
    wd_path.write_bytes(audio.bytes("long_mp3"))
    result = check_sources(auth_client)
    assert pub_id in result["invalidated_track_ids"]
    assert wd_id in result["invalidated_track_ids"]
    expired = app.state.library.expire_withdrawn(now=future).to_dict(app.state.store.get())
    assert expired["expired_count"] == 1
    assert expired["items"] == [{"track_id": wd_id, "entry_deleted": True}]
    assert auth_client.get(f"/api/tracks/{wd_id}").status_code == 404
    assert auth_client.get(f"/s/{wd_track['short_hash']}").status_code == 404


def test_orphan_entries_pruned_when_source_and_media_missing(config_dir, audio):
    with running_app(config_dir) as (client, app):
        setup_admin(client)
        dd = data_dir(app)
        mp3_path = audio.path("tagged_mp3")
        pub_id, _ = publish_one(client, mp3_path)
        pub_track = get_track(client, pub_id)
        flac_path = audio.path("tagged_flac")
        wd_id, _ = publish_one(client, flac_path)
        assert withdraw_track(client, wd_id).status_code == 200
        wd_track = get_track(client, wd_id)
        pub_file = dd / "published" / f"{pub_track['short_hash']}.mp3"
        arch_file = dd / "archived" / f"{wd_track['short_hash']}.flac"
        assert pub_file.is_file() and arch_file.is_file()
        cover_hashes = [pub_track["source_sha256"], wd_track["source_sha256"]]
        mp3_path.unlink()
        pub_file.unlink()
        flac_path.unlink()
        arch_file.unlink()

        result = check_sources(client)
        assert set(result["removed_track_ids"]) == {pub_id, wd_id}
        assert result["invalidated_track_ids"] == []
        assert result["recovered_track_ids"] == []
        for track_id, track in ((pub_id, pub_track), (wd_id, wd_track)):
            assert client.get(f"/api/tracks/{track_id}").status_code == 404
            assert client.get(f"/s/{track['short_hash']}").status_code == 404
        for source_hash in cover_hashes:
            assert not list((dd / "covers").glob(source_hash + ".*"))
        log_text = data_log_path(app).read_text(encoding="utf-8")
        assert log_has_event(log_text, "track_delete")
        assert log_has_field(log_text, "reason", "orphan")

        # prepare another orphan entry and verify startup check prunes it too
        wav_path = audio.path("untagged_wav")
        third_id, _ = publish_one(client, wav_path)
        third_track = get_track(client, third_id)
        wav_path.unlink()
        (dd / "published" / f"{third_track['short_hash']}.{third_track['published_ext']}").unlink()

    with running_app(config_dir) as (client2, _app2):
        login_admin(client2, ADMIN_PASSWORD)
        assert client2.get(f"/api/tracks/{third_id}").status_code == 404
        assert client2.get(f"/s/{third_track['short_hash']}").status_code == 404


def test_startup_orphan_file_cleanup_keeps_referenced_and_unrelated(config_dir, audio):
    published_path = audio.path("tagged_mp3")
    withdrawn_path = audio.path("tagged_flac")
    with running_app(config_dir) as (client, app):
        setup_admin(client)
        pub_id, _ = publish_one(client, published_path)
        wd_id, _ = publish_one(client, withdrawn_path)
        assert withdraw_track(client, wd_id).status_code == 200
        pub_track = get_track(client, pub_id)
        wd_track = get_track(client, wd_id)
        dd = data_dir(app)
        published_file = dd / "published" / f"{pub_track['short_hash']}.mp3"
        archived_file = dd / "archived" / f"{wd_track['short_hash']}.flac"
        assert published_file.is_file() and archived_file.is_file()
        referenced_names = {published_file.name, archived_file.name}

    published_dir = dd / "published"
    archived_dir = dd / "archived"
    orphan_pub = [published_dir / "0000000000000000.mp3", published_dir / "1111111111111111.flac"]
    orphan_arch = [archived_dir / "2222222222222222.mp3", archived_dir / "3333333333333333.flac"]
    for path in orphan_pub + orphan_arch:
        assert path.name not in referenced_names
        path.write_bytes(b"orphan bytes")
    unrelated = [
        published_dir / "notes.txt",
        published_dir / "README",
        published_dir / "not-a-hash.mp3",
        published_dir / "0123456789ABCDEF.mp3",
        published_dir / "0123456789abcde.mp3",
        published_dir / "0123456789abcdef",
        published_dir / "0123456789abcdef.tar.gz",
        archived_dir / "keep.flac",
        archived_dir / "0000000000000000",
    ]
    for path in unrelated:
        path.write_bytes(b"keep me")
    subdir = published_dir / "subdir"
    subdir.mkdir()
    (subdir / "inside.mp3").write_bytes(b"nested keep")

    with running_app(config_dir) as (client2, _app2):
        login_admin(client2, ADMIN_PASSWORD)
        for path in orphan_pub + orphan_arch:
            assert not path.exists(), f"orphan should be cleaned: {path.name}"
        assert published_file.is_file()
        assert archived_file.is_file()
        assert client2.get(f"/s/{pub_track['short_hash']}").status_code == 200
        assert client2.get(f"/s/{wd_track['short_hash']}").status_code == 410
        for path in unrelated:
            assert path.is_file(), f"unrelated file must be kept: {path.name}"
        assert (subdir / "inside.mp3").is_file()
        log_text = data_log_path(_app2).read_text(encoding="utf-8")
        assert log_has_event(log_text, "cleanup_orphan")
        assert "0000000000000000.mp3" in log_text or "1111111111111111.flac" in log_text


def test_ffmpeg_timeout_fails_job_and_cleans_up(auth_client, audio, test_root, monkeypatch):
    app = auth_client.app
    long_wav = make_tone(test_root / "timeout-long.wav", seconds=300, sample_rate=8000)
    track_id = add_track_ok(auth_client, long_wav)
    monkeypatch.setenv("NETMUSIC_PLAYER_FFMPEG_TIMEOUT", "0.05")
    started = time.monotonic()
    job = publish_and_wait(
        auth_client,
        [track_id],
        transcode={"format": "mp3", "mp3_bitrate_kbps": 320},
        timeout=25.0,
    )
    elapsed = time.monotonic() - started
    assert job["status"] == "completed"
    assert job["success_count"] == 0
    assert job["failed_count"] == 1
    item = job["items"][0]
    assert item["status"] == "failed"
    assert item["error_code"] == "transcode_failed"
    assert item["error"] and "timed out" in item["error"].lower(), item["error"]
    assert item["short_hash"] is None
    assert elapsed < 20.0
    assert get_track(auth_client, track_id)["status"] == "unpublished"
    assert tmp_files(app) == []
    assert published_files(app) == []
    log_text = data_log_path(app).read_text(encoding="utf-8")
    assert log_has_event(log_text, "transcode_failed")

    # after restoring a normal timeout, the publisher still works
    monkeypatch.delenv("NETMUSIC_PLAYER_FFMPEG_TIMEOUT")
    quick_wav = make_tone(test_root / "quick-after-timeout.wav", seconds=1.0)
    quick_id = add_track_ok(auth_client, quick_wav)
    ok_job = publish_and_wait(
        auth_client,
        [quick_id],
        transcode={"format": "mp3", "mp3_bitrate_kbps": 128},
    )
    assert ok_job["items"][0]["status"] == "success", ok_job["items"][0]
    assert get_track(auth_client, quick_id)["status"] == "published"


def test_resolve_ffmpeg_timeout_bounds_and_env(monkeypatch):
    import netmusic_player.publishing as publishing

    monkeypatch.delenv(publishing.FFMPEG_TIMEOUT_ENV, raising=False)
    monkeypatch.setattr(publishing, "FFMPEG_TIMEOUT_SECONDS", None)
    assert publishing.resolve_ffmpeg_timeout(None) == 120.0
    assert publishing.resolve_ffmpeg_timeout(1.0) == 120.0
    assert publishing.resolve_ffmpeg_timeout(12.0) == 120.0
    assert publishing.resolve_ffmpeg_timeout(30.0) == 300.0
    assert publishing.resolve_ffmpeg_timeout(1000.0) == 3600.0

    monkeypatch.setenv(publishing.FFMPEG_TIMEOUT_ENV, "2.5")
    assert publishing.resolve_ffmpeg_timeout(30.0) == 2.5
    monkeypatch.setenv(publishing.FFMPEG_TIMEOUT_ENV, "0")
    monkeypatch.setattr(publishing, "FFMPEG_TIMEOUT_SECONDS", 7.5)
    assert publishing.resolve_ffmpeg_timeout(30.0) == 7.5
    monkeypatch.setenv(publishing.FFMPEG_TIMEOUT_ENV, "-3")
    assert publishing.resolve_ffmpeg_timeout(30.0) == 7.5
    monkeypatch.setenv(publishing.FFMPEG_TIMEOUT_ENV, "not-a-number")
    assert publishing.resolve_ffmpeg_timeout(30.0) == 7.5
    monkeypatch.delenv(publishing.FFMPEG_TIMEOUT_ENV)
    assert publishing.resolve_ffmpeg_timeout(30.0) == 7.5


def test_symlink_add_and_scan_consistency(auth_client, audio, test_root):
    # add via symlink keeps the symlink path (abspath, not realpath) and follows content
    target_dir = test_root / "targets"
    target_dir.mkdir()
    real_flac = target_dir / "song.flac"
    shutil.copy2(audio.path("tagged_flac"), real_flac)
    link = test_root / "link.flac"
    os.symlink(real_flac, link)
    response = add_track(auth_client, link)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["added"] is True
    track = payload["track"]
    assert track["source_path"] == str(link)
    assert track["source_sha256"] == sha256_file(real_flac)
    assert track["metadata"]["title"] == "Lossless 无损测试曲"
    # adding the real path afterwards is a duplicate by content hash
    duplicate = add_track(auth_client, real_flac)
    assert duplicate.status_code == 200
    assert duplicate.json()["added"] is False
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["existing_track_id"] == track["id"]

    # scan of a folder containing only a symlink keeps the symlink path too
    scan_dir = test_root / "scan-symlink"
    scan_dir.mkdir()
    wav_target = audio.path("untagged_wav")
    symlink_audio = scan_dir / "linked.wav"
    os.symlink(wav_target, symlink_audio)
    scan = scan_folder(auth_client, scan_dir)
    assert scan.status_code == 200, scan.text
    body = scan.json()
    assert body["added_count"] == 1, body
    scanned_track = body["added"][0]
    assert scanned_track["source_path"] == str(symlink_audio)
    assert scanned_track["source_sha256"] == sha256_file(wav_target)
    # adding the real target now is a duplicate of the scanned symlink entry
    duplicate2 = add_track(auth_client, wav_target)
    assert duplicate2.status_code == 200
    assert duplicate2.json()["added"] is False
    assert duplicate2.json()["existing_track_id"] == scanned_track["id"]

    # scan does not follow symlinked subdirectories
    root = test_root / "scan-root"
    root.mkdir()
    nested = test_root / "nested-dir"
    nested.mkdir()
    nested_audio = nested / "nested.mp3"
    shutil.copy2(audio.path("tagged_mp3"), nested_audio)
    os.symlink(nested, root / "linked-dir")
    scan_root = scan_folder(auth_client, root)
    assert scan_root.status_code == 200, scan_root.text
    assert scan_root.json()["added_count"] == 0, scan_root.json()
    assert scan_root.json()["scanned_files"] == 0
    # direct add of the same file through the symlinked directory works and keeps that path
    through_link = root / "linked-dir" / "nested.mp3"
    direct = add_track(auth_client, through_link)
    assert direct.status_code == 200, direct.text
    assert direct.json()["added"] is True
    assert direct.json()["track"]["source_path"] == str(through_link)

    # broken symlink add -> path_not_found
    broken = test_root / "broken.mp3"
    os.symlink(test_root / "missing-target.mp3", broken)
    broken_resp = add_track(auth_client, broken)
    assert broken_resp.status_code == 404
    assert error_code(broken_resp) == "path_not_found"

    # symlink-sourced track publishes and serves normally without touching link/target
    target_bytes = real_flac.read_bytes()
    job = publish_and_wait(auth_client, [track["id"]])
    assert job["items"][0]["status"] == "success", job["items"][0]
    published = get_track(auth_client, track["id"])
    assert published["status"] == "published"
    assert published["source_path"] == str(link)
    assert link.is_symlink()
    assert real_flac.read_bytes() == target_bytes
    served = auth_client.get(f"/s/{published['short_hash']}")
    assert served.status_code == 200
    assert served.content == target_bytes



def test_publish_source_read_error_keeps_entry_and_retry_succeeds(auth_client, audio):
    if os.geteuid() == 0:
        pytest.skip("running as root; chmod 000 does not block reads")
    app = auth_client.app
    path = audio.path("tagged_mp3")
    track_id = add_track_ok(auth_client, path)
    track = get_track(auth_client, track_id)
    covers = list((data_dir(app) / "covers").glob(track["source_sha256"] + ".*"))
    assert covers
    os.chmod(path, 0o000)
    try:
        job = publish_and_wait(auth_client, [track_id])
    finally:
        os.chmod(path, 0o644)
    assert job["status"] == "completed"
    assert job["success_count"] == 0
    assert job["failed_count"] == 1
    item = job["items"][0]
    assert item["status"] == "failed"
    assert item["error_code"] == "source_read_error", item
    assert item["error"] and item["error"].startswith("Cannot read source file:"), item["error"]
    assert item["short_hash"] is None
    current = get_track(auth_client, track_id)
    assert current["status"] == "unpublished"
    assert current["source_invalid"] is False
    assert current["short_hash"] is None
    assert current["published_sha256"] is None
    assert covers[0].is_file()
    assert published_files(app) == []
    assert tmp_files(app) == []
    log_text = data_log_path(app).read_text(encoding="utf-8")
    assert log_has_event(log_text, "publish_failed")
    assert "source_read_error" in log_text
    # after restoring readability, retrying the same track publishes normally
    retry = publish_and_wait(auth_client, [track_id])
    assert retry["status"] == "completed"
    assert retry["items"][0]["status"] == "success", retry["items"][0]
    published = get_track(auth_client, track_id)
    assert published["status"] == "published"
    assert published["short_hash"] is not None


def test_publish_source_read_error_monkeypatched(auth_client, audio, monkeypatch):
    import netmusic_player.publishing as publishing_module

    app = auth_client.app
    path = audio.path("tagged_flac")
    track_id = add_track_ok(auth_client, path)
    original_sha256 = publishing_module.sha256_file

    def fake_sha256(file_path, *args, **kwargs):
        if Path(file_path).resolve() == path.resolve():
            raise PermissionError(13, "Permission denied (simulated)", str(file_path))
        return original_sha256(file_path, *args, **kwargs)

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(publishing_module, "sha256_file", fake_sha256)
        job = publish_and_wait(auth_client, [track_id])
    assert job["status"] == "completed"
    assert job["failed_count"] == 1
    item = job["items"][0]
    assert item["status"] == "failed"
    assert item["error_code"] == "source_read_error", item
    assert item["error"].startswith("Cannot read source file:")
    current = get_track(auth_client, track_id)
    assert current["status"] == "unpublished"
    assert current["source_invalid"] is False
    assert published_files(app) == []
    assert tmp_files(app) == []

    retry = publish_and_wait(auth_client, [track_id])
    assert retry["items"][0]["status"] == "success", retry["items"][0]
    assert get_track(auth_client, track_id)["status"] == "published"
