"""Cross-cutting API behavior: health, headers, errors, canonical shapes."""

from __future__ import annotations

import pytest

from support import (
    ADMIN_PASSWORD,
    add_track_ok,
    csrf_headers,
    error_code,
    extra_client,
    get_session,
    post,
    publish_one,
    setup_admin,
)

SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "same-origin",
}


def assert_security_headers(response):
    for name, value in SECURITY_HEADERS.items():
        assert response.headers.get(name) == value, (name, response.headers.get(name))


def test_health_public_and_headers(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["content-type"].startswith("application/json")
    assert_security_headers(response)


def test_security_headers_on_errors_and_public_routes(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    short = auth_client.get(f"/api/tracks/{track_id}").json()["track"]["short_hash"]
    anon = extra_client(auth_client.app)
    responses = [
        anon.get("/api/tracks"),
        anon.get("/api/tracks/99999"),
        anon.get(f"/s/{short}"),
        anon.get("/s/0123456789abcdef"),
        anon.get("/s/not-valid"),
        anon.get("/", follow_redirects=False),
        anon.get("/api/health"),
    ]
    for response in responses:
        assert_security_headers(response)


def test_health_head_or_wrong_method(auth_client):
    response = auth_client.get("/api/health")
    assert response.status_code == 200
    wrong = auth_client.request("DELETE", "/api/health", headers=csrf_headers(auth_client))
    assert wrong.status_code == 405
    assert error_code(wrong) == "method_not_allowed"
    assert_security_headers(wrong)


def test_no_cors_headers(auth_client):
    for response in (
        auth_client.get("/api/health", headers={"Origin": "http://evil.example"}),
        auth_client.get("/api/tracks"),
        auth_client.options("/api/health"),
    ):
        headers_lower = {k.lower() for k in response.headers}
        assert not any(name.startswith("access-control-") for name in headers_lower)


def test_unknown_api_route_not_found_canonical(auth_client):
    response = auth_client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert error_code(response) == "not_found"
    assert set(response.json()) == {"error"}
    assert set(response.json()["error"]) >= {"code", "message"}


def test_unknown_api_route_unauthenticated(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 401
    assert error_code(response) == "unauthenticated"


def test_validation_error_shapes(auth_client):
    response = post(auth_client, "/api/library/add-track", json={})
    assert response.status_code == 422
    assert error_code(response) == "validation_error"
    details = response.json()["error"].get("details")
    assert isinstance(details, dict) and details

    response = post(auth_client, "/api/print/render", json={"track_ids": "not-a-list"})
    assert response.status_code == 422
    assert error_code(response) == "validation_error"

    response = post(auth_client, "/api/library/add-track", json={"path": 123})
    assert response.status_code == 422
    assert error_code(response) == "validation_error"

    response = auth_client.post(
        "/api/library/add-track",
        content=b"{not-json",
        headers={**csrf_headers(auth_client), "Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert error_code(response) == "validation_error"


def test_canonical_error_body_across_codes(auth_client, audio):
    track_id = add_track_ok(auth_client, audio.path("tagged_mp3"))
    checks = [
        (auth_client.get("/api/tracks/99999"), 404, "track_not_found"),
        (post(auth_client, f"/api/tracks/{track_id}/withdraw"), 409, "invalid_state"),
        (post(auth_client, "/api/publish/jobs", json={"track_ids": []}), 400, "invalid_request"),
        (auth_client.get("/api/browse", params={"path": "/definitely/missing"}), 404, "path_not_found"),
    ]
    for response, status, code in checks:
        assert response.status_code == status, response.text
        assert error_code(response) == code
        assert set(response.json()) == {"error"}
        assert set(response.json()["error"]) >= {"code", "message"}

    aiff_id = add_track_ok(auth_client, audio.path("unsupported_aiff"))
    preview = auth_client.get(f"/api/tracks/{aiff_id}/audio")
    assert preview.status_code == 415
    assert error_code(preview) == "preview_unsupported"

    anon = extra_client(auth_client.app)
    unauth = anon.get("/api/tracks")
    assert unauth.status_code == 401
    assert error_code(unauth) == "unauthenticated"

    data = get_session(anon)
    csrf_bad = anon.post("/api/library/check-sources", json={})
    assert csrf_bad.status_code == 403
    assert error_code(csrf_bad) == "csrf_failed"


def test_api_responses_do_not_leak_source_paths_in_errors(auth_client, audio):
    path = audio.path("tagged_mp3")
    add_track_ok(auth_client, path)
    corrupt = audio.path("corrupt_mp3")
    response = post(auth_client, "/api/library/add-track", json={"path": str(corrupt)})
    assert response.status_code == 400
    body = response.text
    assert "Traceback" not in body
    assert str(audio.sources["tagged_mp3"]) not in body
    assert error_code(response) == "not_audio_file"


def test_docs_openapi_available(auth_client):
    response = auth_client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    assert "/api/health" in spec["paths"]
    assert "/s/{short_hash}" in spec["paths"]
    assert "/api/auth/login" in spec["paths"]
