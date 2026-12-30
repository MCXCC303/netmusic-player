"""Static admin SPA serving tests (monkeypatched built dir + real build if present)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import netmusic_player.app as app_module
from support import error_code, running_app


@pytest.fixture
def built_dir(test_root) -> Path:
    root = test_root / "built-admin"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><html><body>ADMIN SPA</body></html>", encoding="utf-8")
    (root / "assets" / "app.js").write_text("console.log('admin');", encoding="utf-8")
    (root / "assets" / "app.css").write_text("body{color:red}", encoding="utf-8")
    (root / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    return root


@pytest.fixture
def static_client(config_dir, monkeypatch, built_dir):
    monkeypatch.setattr(app_module, "_STATIC_DIR", built_dir)
    with running_app(config_dir) as (client, _app):
        yield client


def test_root_and_admin_redirects(static_client):
    root = static_client.get("/", follow_redirects=False)
    assert root.status_code == 302
    assert root.headers["location"] == "/admin/"
    admin = static_client.get("/admin", follow_redirects=False)
    assert admin.status_code == 302
    assert admin.headers["location"] == "/admin/"


def test_admin_index_served_without_auth(static_client, built_dir):
    response = static_client.get("/admin/")
    assert response.status_code == 200
    assert "ADMIN SPA" in response.text
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"
    head = static_client.head("/admin/")
    assert head.status_code == 200
    assert head.content == b""
    assert int(head.headers["content-length"]) == len((built_dir / "index.html").read_bytes())


def test_admin_assets_served_with_immutable_cache(static_client, built_dir):
    js = static_client.get("/admin/assets/app.js")
    assert js.status_code == 200
    assert "console.log('admin')" in js.text
    assert "javascript" in js.headers["content-type"]
    assert "immutable" in js.headers["cache-control"]
    assert "max-age" in js.headers["cache-control"]
    css = static_client.get("/admin/assets/app.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    icon = static_client.get("/admin/favicon.svg")
    assert icon.status_code == 200
    assert "image/svg+xml" in icon.headers["content-type"]
    assert icon.headers["cache-control"] == "no-cache"


def test_admin_spa_deep_link_fallback(static_client):
    for path in ("/admin/print", "/admin/settings", "/admin/library/deep/link"):
        response = static_client.get(path)
        assert response.status_code == 200, path
        assert "ADMIN SPA" in response.text
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache"


def test_admin_missing_asset_404(static_client):
    response = static_client.get("/admin/assets/missing.js")
    assert response.status_code == 404
    assert response.content == b""
    response = static_client.get("/admin/does-not-exist.css")
    assert response.status_code == 404


def test_admin_path_traversal_blocked(static_client, test_root):
    secret = test_root / "secret.txt"
    secret.write_text("TOP SECRET OUTSIDE STATIC", encoding="utf-8")
    for path in (
        "/admin/%2e%2e/secret.txt",
        "/admin/%2e%2e%2fsecret.txt",
        "/admin/assets/%2e%2e/%2e%2e/secret.txt",
        "/admin/..%5csecret.txt",
    ):
        response = static_client.get(path)
        assert response.status_code in (404, 400), (path, response.status_code)
        assert "TOP SECRET" not in response.text


def test_admin_missing_index_503(config_dir, monkeypatch, test_root):
    empty = test_root / "empty-admin"
    empty.mkdir()
    monkeypatch.setattr(app_module, "_STATIC_DIR", empty)
    with running_app(config_dir) as (client, _app):
        response = client.get("/admin/")
        assert response.status_code == 503
        assert "text/plain" in response.headers["content-type"]
        assert "not built" in response.text.lower() or "build" in response.text.lower()
        head = client.head("/admin/")
        assert head.status_code == 503
        assert head.content == b""
        deep = client.get("/admin/print")
        assert deep.status_code == 503


def test_real_built_admin_when_present(client):
    static_dir = app_module._STATIC_DIR
    index = static_dir / "index.html"
    if not index.is_file():
        pytest.skip("frontend build not present at netmusic_player/static/admin/index.html")
    response = client.get("/admin/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert response.text == index.read_text(encoding="utf-8")
    deep = client.get("/admin/print")
    assert deep.status_code == 200
    assert response.text == deep.text
    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        entries = [p for p in assets_dir.iterdir() if p.is_file()]
        if entries:
            asset = entries[0]
            asset_response = client.get(f"/admin/assets/{asset.name}")
            assert asset_response.status_code == 200
            assert asset_response.content == asset.read_bytes()
