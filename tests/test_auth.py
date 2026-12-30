"""Authentication, session, CSRF and origin tests (contract section 3.1/3.2)."""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta

import pytest

from support import (
    ADMIN_PASSWORD,
    LogTailer,
    csrf_token,
    data_log_path,
    db_connect,
    error_code,
    extra_client,
    get_session,
    iso_utc,
    login_admin,
    parse_iso,
    parse_set_cookie,
    post,
    put,
    set_cookie_header,
    setup_admin,
    utc_now,
    wait_until,
)

from netmusic_player import __version__


def auth_row(app) -> dict:
    conn = db_connect(app)
    try:
        row = conn.execute("SELECT * FROM auth WHERE id=1").fetchone()
        return dict(row)
    finally:
        conn.close()


def session_rows(app) -> list[dict]:
    conn = db_connect(app)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM sessions").fetchall()]
    finally:
        conn.close()


def session_cookie_value(client) -> str:
    return client.cookies.get("nm_session")


def test_version_and_session_uninitialized(client):
    data = get_session(client)
    assert data["initialized"] is False
    assert data["authenticated"] is False
    assert isinstance(data["csrf_token"], str) and len(data["csrf_token"]) >= 32
    assert data["ui"] == {"language": "zh-CN", "theme": "system"}
    assert data["version"] == "0.1.0"
    assert __version__ == "0.1.0"


def test_session_sets_csrf_cookie_flags(client):
    response = client.get("/api/auth/session")
    assert response.status_code == 200
    value, attrs = parse_set_cookie(response, "nm_csrf")
    assert value == response.json()["csrf_token"]
    assert "httponly" in attrs
    assert attrs.get("samesite", "").lower() == "lax"
    assert attrs.get("path") == "/"
    assert attrs.get("max-age") == str(30 * 24 * 3600)
    assert "secure" not in attrs
    assert "secure" not in response.headers.get("set-cookie", "").lower()


def test_session_reuses_existing_csrf_cookie(client):
    first = get_session(client)
    second = get_session(client)
    assert first["csrf_token"] == second["csrf_token"]
    assert client.cookies.get("nm_csrf") == first["csrf_token"]


def test_secure_cookies_env_flag(config_dir, monkeypatch, run_app):
    monkeypatch.setenv("NETMUSIC_PLAYER_SECURE_COOKIES", "1")
    with run_app(config_dir) as (client, _app):
        resp = client.get("/api/auth/session")
        token, csrf_attrs = parse_set_cookie(resp, "nm_csrf")
        assert "secure" in csrf_attrs
        setup_resp = client.post(
            "/api/auth/setup",
            json={"password": ADMIN_PASSWORD},
            headers={
                "X-CSRF-Token": token,
                "Cookie": f"nm_csrf={token}",
            },
        )
        assert setup_resp.status_code == 200, setup_resp.text
        setup = setup_resp.json()
        assert setup["authenticated"] is True
        _value, attrs = parse_set_cookie(setup_resp, "nm_session")
        assert "secure" in attrs


def test_secure_cookie_on_setup_response(config_dir, monkeypatch, run_app):
    monkeypatch.setenv("NETMUSIC_PLAYER_SECURE_COOKIES", "1")
    with run_app(config_dir) as (client, _app):
        data = get_session(client)
        response = client.post(
            "/api/auth/setup",
            json={"password": ADMIN_PASSWORD},
            headers={
                "X-CSRF-Token": data["csrf_token"],
                "Cookie": f"nm_csrf={data['csrf_token']}",
            },
        )
        assert response.status_code == 200, response.text
        _value, attrs = parse_set_cookie(response, "nm_session")
        assert "secure" in attrs
        assert "httponly" in attrs
        assert attrs.get("samesite", "").lower() == "lax"
        assert attrs.get("path") == "/"


def test_setup_flow(client, config_dir, audio):
    data = get_session(client)
    response = client.post(
        "/api/auth/setup",
        json={"password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": data["csrf_token"]},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["initialized"] is True
    assert payload["authenticated"] is True
    assert payload["version"] == "0.1.0"
    assert payload["ui"] == {"language": "zh-CN", "theme": "system"}
    assert isinstance(payload["csrf_token"], str)
    assert set(payload) >= {"initialized", "authenticated", "csrf_token", "ui", "version"}

    cookie, attrs = parse_set_cookie(response, "nm_session")
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}\.[0-9a-f]{64}", cookie), cookie
    assert "httponly" in attrs
    assert attrs.get("samesite", "").lower() == "lax"
    assert attrs.get("path") == "/"
    assert attrs.get("max-age") == str(12 * 3600)
    assert "secure" not in attrs

    sid, signature = cookie.split(".")
    app = client.app
    row = auth_row(app)
    assert row["password_hash"].startswith("$argon2id$")
    assert ADMIN_PASSWORD not in row["password_hash"]
    rows = session_rows(app)
    assert len(rows) == 1
    assert rows[0]["token_hash"] == hashlib.sha256(sid.encode()).hexdigest()
    assert rows[0]["remember"] == 0
    assert sid not in row["password_hash"]

    # authenticated now
    after = get_session(client)
    assert after["initialized"] is True
    assert after["authenticated"] is True
    tracks = client.get("/api/tracks")
    assert tracks.status_code == 200

    # database is binary; plaintext password must not appear anywhere
    db_bytes = app.state.store.db_path.read_bytes()
    assert ADMIN_PASSWORD.encode() not in db_bytes
    assert sid.encode() not in db_bytes

    # config file has no auth material
    cfg_text = app.state.store.config_file.read_text(encoding="utf-8")
    assert ADMIN_PASSWORD not in cfg_text
    assert "argon2" not in cfg_text.lower()
    assert "password" not in cfg_text.lower()

    log = LogTailer(data_log_path(app))
    text = log.wait_for("login")
    assert "login" in text
    assert ADMIN_PASSWORD not in text
    assert row["password_hash"] not in text


def test_setup_requires_csrf(client):
    # no CSRF cookie or header at all
    response = client.post("/api/auth/setup", json={"password": ADMIN_PASSWORD})
    assert response.status_code == 403
    assert error_code(response) == "csrf_failed"
    # valid CSRF cookie but missing header
    data = get_session(client)
    response = client.post("/api/auth/setup", json={"password": ADMIN_PASSWORD})
    assert response.status_code == 403
    assert error_code(response) == "csrf_failed"
    # wrong header
    response = client.post(
        "/api/auth/setup",
        json={"password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": "wrong"},
    )
    assert response.status_code == 403
    assert error_code(response) == "csrf_failed"
    assert get_session(client)["initialized"] is False


def test_setup_password_policy(client):
    data = get_session(client)
    csrf = {"X-CSRF-Token": data["csrf_token"]}
    for bad in ("", "short", "1234567", "x" * 1025):
        response = client.post("/api/auth/setup", json={"password": bad}, headers=csrf)
        assert response.status_code == 422, (bad[:10], response.status_code, response.text)
        assert error_code(response) in ("weak_password", "validation_error")
    response = client.post("/api/auth/setup", json={}, headers=csrf)
    assert response.status_code == 422
    assert error_code(response) == "validation_error"
    assert get_session(client)["initialized"] is False

    # exactly 8 chars accepted
    response = client.post("/api/auth/setup", json={"password": "12345678"}, headers=csrf)
    assert response.status_code == 200, response.text
    assert response.json()["authenticated"] is True


def test_setup_long_password_accepted(client):
    data = get_session(client)
    password = "p" * 1024
    response = client.post(
        "/api/auth/setup",
        json={"password": password},
        headers={"X-CSRF-Token": data["csrf_token"]},
    )
    assert response.status_code == 200, response.text
    other = extra_client(client.app)
    login = login_admin(other, password)
    assert login.status_code == 200
    assert login.json()["authenticated"] is True


def test_setup_twice_returns_already_initialized(auth_client):
    data = get_session(auth_client)
    response = auth_client.post(
        "/api/auth/setup",
        json={"password": "another-password-1"},
        headers={"X-CSRF-Token": data["csrf_token"]},
    )
    assert response.status_code == 409
    assert error_code(response) == "already_initialized"
    other = extra_client(auth_client.app)
    assert login_admin(other, ADMIN_PASSWORD).status_code == 200


def test_login_wrong_then_correct(client):
    setup_admin(client)
    other = extra_client(client.app)
    wrong = login_admin(other, "wrong-password")
    assert wrong.status_code == 401
    assert error_code(wrong) == "invalid_credentials"
    assert wrong.json()["error"]["details"]["remaining_attempts"] == 4
    assert other.cookies.get("nm_session") is None

    good = login_admin(other, ADMIN_PASSWORD)
    assert good.status_code == 200, good.text
    payload = good.json()
    assert payload["authenticated"] is True
    assert payload["initialized"] is True
    assert set(payload) >= {"initialized", "authenticated", "csrf_token", "ui", "version"}
    assert payload["csrf_token"] == other.cookies.get("nm_csrf")
    assert other.get("/api/tracks").status_code == 200
    row = auth_row(client.app)
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None


def test_login_requires_csrf(client):
    setup_admin(client)
    other = extra_client(client.app)
    data = get_session(other)
    response = other.post("/api/auth/login", json={"password": ADMIN_PASSWORD})
    assert response.status_code == 403
    assert error_code(response) == "csrf_failed"
    response = other.post(
        "/api/auth/login",
        json={"password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": "nope"},
    )
    assert response.status_code == 403
    assert error_code(response) == "csrf_failed"
    assert response.status_code == 403
    assert other.cookies.get("nm_session") is None


def test_login_remember_cookie_and_session_lifetimes(client):
    setup_admin(client)
    app = client.app

    default = extra_client(app)
    resp = login_admin(default, remember=False)
    assert resp.status_code == 200
    _val, attrs = parse_set_cookie(resp, "nm_session")
    assert attrs.get("max-age") == str(12 * 3600)
    assert auth_row(app)["failed_attempts"] == 0
    rows = session_rows(app)
    row = [r for r in rows if r["remember"] == 0][-1]
    expires = parse_iso(row["expires_at"])
    delta = expires - utc_now()
    assert timedelta(hours=11, minutes=55) < delta < timedelta(hours=12, minutes=5)

    remembered = extra_client(app)
    resp2 = login_admin(remembered, remember=True)
    assert resp2.status_code == 200
    _val2, attrs2 = parse_set_cookie(resp2, "nm_session")
    assert attrs2.get("max-age") == str(30 * 24 * 3600)
    rows = session_rows(app)
    row2 = [r for r in rows if r["remember"] == 1][-1]
    expires2 = parse_iso(row2["expires_at"])
    delta2 = expires2 - utc_now()
    assert timedelta(days=29, hours=23) < delta2 < timedelta(days=30, minutes=5)
    assert "httponly" in attrs2
    assert attrs2.get("samesite", "").lower() == "lax"
    assert attrs2.get("path") == "/"
    assert remembered.get("/api/tracks").status_code == 200


def test_lockout_after_five_failures(client):
    setup_admin(client)
    other = extra_client(client.app)
    responses = [login_admin(other, f"wrong-password-{i}") for i in range(5)]
    for index, response in enumerate(responses[:4]):
        assert response.status_code == 401, response.text
        assert error_code(response) == "invalid_credentials"
        details = response.json()["error"]["details"]
        assert details["remaining_attempts"] == 4 - index
    assert responses[4].status_code in (401, 429)
    locked = login_admin(other, ADMIN_PASSWORD)
    assert locked.status_code == 429
    assert error_code(locked) == "login_locked"
    details = locked.json()["error"]["details"]
    locked_until = parse_iso(details["locked_until"])
    assert details["locked_until"].endswith("Z")
    assert 0 < details["retry_after_seconds"] <= 15 * 60
    now = utc_now()
    assert timedelta(minutes=14) < locked_until - now < timedelta(minutes=16)
    assert other.cookies.get("nm_session") is None
    row = auth_row(client.app)
    assert row["failed_attempts"] >= 5
    assert row["locked_until"] is not None
    # wrong password while locked is also 429
    wrong_while_locked = login_admin(other, "still-wrong")
    assert wrong_while_locked.status_code == 429
    assert error_code(wrong_while_locked) == "login_locked"


def test_lockout_persists_across_restart(config_dir):
    from support import running_app

    with running_app(config_dir) as (client, app):
        setup_admin(client)
        other = extra_client(app)
        for i in range(5):
            login_admin(other, f"bad-password-{i}")
        assert login_admin(other, ADMIN_PASSWORD).status_code == 429
        locked_until = auth_row(app)["locked_until"]
        assert locked_until is not None

    with running_app(config_dir) as (client2, app2):
        assert auth_row(app2)["locked_until"] == locked_until
        fresh = extra_client(app2)
        response = login_admin(fresh, ADMIN_PASSWORD)
        assert response.status_code == 429
        assert error_code(response) == "login_locked"
        assert response.json()["error"]["details"]["locked_until"] == locked_until


def test_expired_lock_resets_attempts(client):
    setup_admin(client)
    app = client.app
    other = extra_client(app)
    for i in range(5):
        login_admin(other, f"bad-password-{i}")
    assert login_admin(other, ADMIN_PASSWORD).status_code == 429
    past = iso_utc(utc_now() - timedelta(minutes=1))
    conn = db_connect(app)
    try:
        conn.execute("UPDATE auth SET locked_until=? WHERE id=1", (past,))
        conn.commit()
    finally:
        conn.close()

    wrong = login_admin(other, "wrong-after-expiry")
    assert wrong.status_code == 401, wrong.text
    assert error_code(wrong) == "invalid_credentials"
    assert wrong.json()["error"]["details"]["remaining_attempts"] == 4

    good = login_admin(other, ADMIN_PASSWORD)
    assert good.status_code == 200, good.text
    row = auth_row(app)
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None


def test_login_success_resets_failed_attempts(client):
    setup_admin(client)
    app = client.app
    other = extra_client(app)
    assert login_admin(other, "wrong-1").json()["error"]["details"]["remaining_attempts"] == 4
    assert login_admin(other, "wrong-2").json()["error"]["details"]["remaining_attempts"] == 3
    assert login_admin(other, ADMIN_PASSWORD).status_code == 200
    assert auth_row(app)["failed_attempts"] == 0
    # logout then fail again: counters start from 4
    assert post(other, "/api/auth/logout").status_code == 200
    resp = login_admin(other, "wrong-3")
    assert resp.status_code == 401
    assert resp.json()["error"]["details"]["remaining_attempts"] == 4


def test_logout_flow(auth_client):
    app = auth_client.app
    assert auth_client.get("/api/tracks").status_code == 200
    old_cookie = session_cookie_value(auth_client)
    assert old_cookie
    response = post(auth_client, "/api/auth/logout")
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True}
    raw = set_cookie_header(response, "nm_session")
    assert raw is not None
    value, attrs = parse_set_cookie(response, "nm_session")
    assert value == ""
    assert attrs.get("max-age") == "0" or "expires" in attrs
    assert session_rows(app) == []
    assert auth_client.get("/api/tracks").status_code == 401
    assert get_session(auth_client)["authenticated"] is False
    # logged-out session cookie replay fails
    replay = extra_client(app)
    resp = replay.get("/api/auth/session", headers={"Cookie": f"nm_session={old_cookie}"})
    assert resp.json()["authenticated"] is False
    # logout without session still returns ok and clears cookies
    anon = extra_client(app)
    resp = anon.post("/api/auth/logout")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    log = LogTailer(data_log_path(app))
    log.wait_for("logout")


def test_logout_requires_csrf(auth_client):
    patch = {"X-CSRF-Token": "bad"}
    response = auth_client.post("/api/auth/logout", headers=patch)
    assert response.status_code == 403
    assert error_code(response) == "csrf_failed"
    # session still valid
    assert auth_client.get("/api/tracks").status_code == 200


def test_tampered_session_cookie_rejected(auth_client):
    app = auth_client.app
    valid = session_cookie_value(auth_client)
    sid, sig = valid.split(".")
    tampered_sig = sig[:-1] + ("0" if sig[-1] != "0" else "1")
    forged = extra_client(app)
    resp = forged.get("/api/auth/session", headers={"Cookie": f"nm_session={sid}.{tampered_sig}"})
    assert resp.status_code == 200
    assert resp.json()["authenticated"] is False
    raw = set_cookie_header(resp, "nm_session")
    assert raw is not None
    assert forged.get("/api/tracks").status_code == 401

    # valid sid but bogus signature
    forged2 = extra_client(app)
    resp2 = forged2.get("/api/auth/session", headers={"Cookie": f"nm_session={sid}.{'0' * 64}"})
    assert resp2.json()["authenticated"] is False

    # garbage values
    for garbage in ("garbage", "a.b", "", "x" * 100):
        forged3 = extra_client(app)
        r = forged3.get("/api/auth/session", headers={"Cookie": f"nm_session={garbage}"})
        assert r.json()["authenticated"] is False
        assert not auth_row(app)["password_hash"] is None


def test_session_expired_rows_cleaned_on_read(auth_client):
    app = auth_client.app
    rows = session_rows(app)
    assert len(rows) == 1
    past = iso_utc(utc_now() - timedelta(seconds=5))
    conn = db_connect(app)
    try:
        conn.execute("UPDATE sessions SET expires_at=?", (past,))
        conn.commit()
    finally:
        conn.close()
    response = auth_client.get("/api/auth/session")
    assert response.status_code == 200
    assert response.json()["authenticated"] is False
    assert session_rows(app) == []
    raw = set_cookie_header(response, "nm_session")
    assert raw is not None
    assert auth_client.get("/api/tracks").status_code == 401


def test_expired_sessions_cleaned_on_login(auth_client):
    app = auth_client.app
    past = iso_utc(utc_now() - timedelta(seconds=5))
    conn = db_connect(app)
    try:
        conn.execute(
            "INSERT INTO sessions(token_hash, created_at, expires_at, remember) VALUES(?,?,?,0)",
            ("deadbeef" * 8, past, past),
        )
        conn.commit()
    finally:
        conn.close()
    other = extra_client(app)
    assert login_admin(other, ADMIN_PASSWORD).status_code == 200
    assert all(row["token_hash"] != "deadbeef" * 8 for row in session_rows(app))


def test_password_change_flow(auth_client):
    app = auth_client.app
    old_session = session_cookie_value(auth_client)
    other = extra_client(app)
    assert login_admin(other, ADMIN_PASSWORD).status_code == 200
    assert len(session_rows(app)) == 2
    old_hash = auth_row(app)["password_hash"]

    # wrong current password
    response = post(
        auth_client,
        "/api/auth/password",
        json={"current_password": "wrong", "new_password": "new-password-123"},
    )
    assert response.status_code == 400
    assert error_code(response) == "invalid_current_password"
    assert auth_row(app)["password_hash"] == old_hash

    # weak new password
    response = post(
        auth_client,
        "/api/auth/password",
        json={"current_password": ADMIN_PASSWORD, "new_password": "short"},
    )
    assert response.status_code in (400, 422)
    assert error_code(response) in ("weak_password", "validation_error")
    assert auth_row(app)["password_hash"] == old_hash

    # missing csrf
    raw = auth_client.post(
        "/api/auth/password",
        json={"current_password": ADMIN_PASSWORD, "new_password": "new-password-123"},
    )
    assert raw.status_code == 403
    assert error_code(raw) == "csrf_failed"

    new_password = "new-password-123"
    response = post(
        auth_client,
        "/api/auth/password",
        json={"current_password": ADMIN_PASSWORD, "new_password": new_password},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["authenticated"] is True
    assert payload["initialized"] is True
    new_session = session_cookie_value(auth_client)
    assert new_session and new_session != old_session
    new_hash = auth_row(app)["password_hash"]
    assert new_hash != old_hash and new_hash.startswith("$argon2id$")
    assert len(session_rows(app)) == 1

    # current session reissued works
    assert auth_client.get("/api/tracks").status_code == 200
    # other session invalidated
    assert other.get("/api/tracks").status_code == 401
    # old session cookie invalid
    replay = extra_client(app)
    resp = replay.get("/api/auth/session", headers={"Cookie": f"nm_session={old_session}"})
    assert resp.json()["authenticated"] is False

    # old password fails, new password works
    fresh = extra_client(app)
    assert login_admin(fresh, ADMIN_PASSWORD).status_code == 401
    assert login_admin(fresh, new_password).status_code == 200

    log = LogTailer(data_log_path(app))
    text = log.wait_for("password_changed")
    for secret in (ADMIN_PASSWORD, new_password, old_hash, new_hash, old_session, new_session):
        assert secret not in text
    assert ADMIN_PASSWORD not in log.text()


def test_password_change_requires_auth(client):
    response = post(client, "/api/auth/password", json={"current_password": "x", "new_password": "12345678"})
    assert response.status_code == 401
    assert error_code(response) == "unauthenticated"


def test_origin_check_matching_and_mismatch(auth_client):
    response = post(
        auth_client,
        "/api/library/check-sources",
        json={},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 200, response.text

    response = post(
        auth_client,
        "/api/library/check-sources",
        json={},
        headers={"Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    assert error_code(response) == "invalid_origin"

    response = post(
        auth_client,
        "/api/library/check-sources",
        json={},
        headers={"Origin": "http://testserver:1919"},
    )
    assert response.status_code == 403
    assert error_code(response) == "invalid_origin"

    response = post(
        auth_client,
        "/api/library/check-sources",
        json={},
        headers={"Origin": "https://testserver"},
    )
    assert response.status_code == 403
    assert error_code(response) == "invalid_origin"

    # matching Host/Origin pair for a LAN-style address
    response = post(
        auth_client,
        "/api/library/check-sources",
        json={},
        headers={"Origin": "http://100.64.0.7:1919", "Host": "100.64.0.7:1919"},
    )
    assert response.status_code == 200, response.text


def test_origin_check_on_login_and_setup(client):
    data = get_session(client)
    csrf = {"X-CSRF-Token": data["csrf_token"]}
    response = client.post(
        "/api/auth/setup",
        json={"password": ADMIN_PASSWORD},
        headers={**csrf, "Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    assert error_code(response) == "invalid_origin"
    assert get_session(client)["initialized"] is False

    response = client.post(
        "/api/auth/setup",
        json={"password": ADMIN_PASSWORD},
        headers={**csrf, "Origin": "http://testserver"},
    )
    assert response.status_code == 200
    assert client.get("/api/tracks").status_code == 200

    other = extra_client(client.app)
    data2 = get_session(other)
    response = other.post(
        "/api/auth/login",
        json={"password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": data2["csrf_token"], "Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    assert error_code(response) == "invalid_origin"
    response = other.post(
        "/api/auth/login",
        json={"password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": data2["csrf_token"], "Origin": "http://testserver"},
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "method,url",
    [
        ("POST", "/api/auth/logout"),
        ("POST", "/api/auth/password"),
        ("POST", "/api/library/add-track"),
        ("POST", "/api/library/scan"),
        ("POST", "/api/library/check-sources"),
        ("POST", "/api/publish/jobs"),
        ("POST", "/api/print/render"),
        ("PUT", "/api/settings"),
        ("DELETE", "/api/tracks/1"),
    ],
)
def test_csrf_required_on_all_mutations(auth_client, method, url):
    response = auth_client.request(method, url, json={})
    assert response.status_code == 403, (method, url, response.status_code, response.text)
    assert error_code(response) == "csrf_failed"


@pytest.mark.parametrize(
    "method,url",
    [
        ("GET", "/api/tracks"),
        ("GET", "/api/tracks/1"),
        ("GET", "/api/publish/jobs"),
        ("GET", "/api/settings"),
        ("GET", "/api/browse"),
        ("GET", "/api/tracks/1/audio"),
        ("GET", "/api/tracks/1/cover"),
        ("POST", "/api/library/add-track"),
        ("POST", "/api/library/scan"),
        ("POST", "/api/library/check-sources"),
        ("POST", "/api/publish/jobs"),
        ("POST", "/api/print/render"),
        ("PUT", "/api/settings"),
        ("DELETE", "/api/tracks/1"),
        ("POST", "/api/tracks/1/withdraw"),
        ("POST", "/api/tracks/1/restore"),
        ("POST", "/api/tracks/1/delete-archive"),
    ],
)
def test_auth_required_for_api_routes(client, method, url):
    headers = {}
    if method not in ("GET", "HEAD"):
        data = get_session(client)
        headers["X-CSRF-Token"] = data["csrf_token"]
    response = client.request(method, url, headers=headers, json={})
    assert response.status_code == 401, (method, url, response.status_code, response.text)
    assert error_code(response) == "unauthenticated"


def test_session_ui_reflects_live_config(auth_client):
    response = put(
        auth_client,
        "/api/settings",
        json={"ui": {"language": "en", "theme": "dark"}},
    )
    assert response.status_code == 200, response.text
    session = get_session(auth_client)
    assert session["ui"] == {"language": "en", "theme": "dark"}
    assert session["authenticated"] is True


def test_session_persists_across_restart(config_dir):
    from support import extra_client, running_app

    with running_app(config_dir) as (client, _app):
        setup_admin(client)
        cookie = client.cookies.get("nm_session")
        assert cookie
        assert client.get("/api/tracks").status_code == 200

    with running_app(config_dir) as (client2, app2):
        restored = extra_client(app2)
        session = restored.get("/api/auth/session", headers={"Cookie": f"nm_session={cookie}"})
        assert session.json()["authenticated"] is True
        assert session.json()["initialized"] is True
        tracks = restored.get("/api/tracks", headers={"Cookie": f"nm_session={cookie}"})
        assert tracks.status_code == 200
        assert tracks.json()["tracks"] == []


def test_csrf_token_survives_login_and_is_readable(auth_client):
    app = auth_client.app
    data = get_session(auth_client)
    assert data["csrf_token"] == auth_client.cookies.get("nm_csrf")
    other = extra_client(app)
    login_session = get_session(other)
    response = other.post(
        "/api/auth/login",
        json={"password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": login_session["csrf_token"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["csrf_token"] == login_session["csrf_token"]
    # the returned token authorizes a mutation
    tracks = other.post("/api/library/check-sources", json={}, headers={"X-CSRF-Token": body["csrf_token"]})
    assert tracks.status_code == 200
