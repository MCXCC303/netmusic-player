"""Server-side directory browser tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from support import error_code


@pytest.fixture
def browse_tree(test_root) -> Path:
    root = test_root / "browse"
    root.mkdir()
    (root / "Beta").mkdir()
    (root / "alpha").mkdir()
    (root / "alpha" / "inner.mp3").write_bytes(b"x")
    (root / ".hidden_dir").mkdir()
    (root / "Zeta.mp3").write_bytes(b"z" * 11)
    (root / "alpha.mp3").write_bytes(b"a" * 5)
    (root / "beta.wav").write_bytes(b"b" * 7)
    (root / "A.FLAC").write_bytes(b"f" * 3)
    (root / "c.aiff").write_bytes(b"c" * 2)
    (root / "note.txt").write_text("not audio", encoding="utf-8")
    (root / ".hidden.mp3").write_bytes(b"h")
    return root


def test_browse_dirs_mode(auth_client, browse_tree):
    response = auth_client.get("/api/browse", params={"path": str(browse_tree), "mode": "dirs"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["path"] == str(browse_tree.resolve())
    assert payload["parent"] == str(browse_tree.resolve().parent)
    entries = payload["entries"]
    assert [e["name"] for e in entries] == ["alpha", "Beta"]
    for entry in entries:
        assert set(entry) == {"name", "path", "kind", "is_audio", "size"}
        assert entry["kind"] == "dir"
        assert entry["is_audio"] is False
        assert entry["size"] is None
        assert entry["path"] == str((browse_tree / entry["name"]).resolve())


def test_browse_files_mode_dirs_first_then_audio(auth_client, browse_tree):
    response = auth_client.get("/api/browse", params={"path": str(browse_tree), "mode": "files"})
    assert response.status_code == 200, response.text
    entries = response.json()["entries"]
    assert [(e["name"], e["kind"]) for e in entries] == [
        ("alpha", "dir"),
        ("Beta", "dir"),
        ("A.FLAC", "file"),
        ("alpha.mp3", "file"),
        ("beta.wav", "file"),
        ("c.aiff", "file"),
        ("Zeta.mp3", "file"),
    ]
    assert all(e["is_audio"] is False and e["size"] is None for e in entries[:2])
    files = entries[2:]
    assert all(e["is_audio"] is True and isinstance(e["size"], int) for e in files)
    by_name = {e["name"]: e for e in entries}
    assert by_name["Zeta.mp3"]["size"] == 11
    assert "note.txt" not in by_name
    assert ".hidden.mp3" not in by_name
    assert ".hidden_dir" not in by_name


def test_browse_default_mode_and_home_default(auth_client, test_root):
    home = test_root / "home"
    (home / "Music").mkdir(exist_ok=True)
    (home / "song.mp3").write_bytes(b"s")
    (home / "plain.txt").write_text("t", encoding="utf-8")
    response = auth_client.get("/api/browse")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["path"] == str(home.resolve())
    assert [e["name"] for e in payload["entries"]] == ["Music"]  # default mode dirs
    response = auth_client.get("/api/browse", params={"mode": "files"})
    payload = response.json()
    assert [(e["name"], e["kind"]) for e in payload["entries"]] == [
        ("Music", "dir"),
        ("song.mp3", "file"),
    ]


def test_browse_tilde_expansion(auth_client, browse_tree):
    home = Path.home()
    sub = home / "sub"
    sub.mkdir(exist_ok=True)
    (sub / "inside.mp3").write_bytes(b"1")
    response = auth_client.get("/api/browse", params={"path": "~", "mode": "files"})
    assert response.status_code == 200, response.text
    assert response.json()["path"] == str(home.resolve())
    assert "sub" in [e["name"] for e in response.json()["entries"]]
    response = auth_client.get("/api/browse", params={"path": "~/sub", "mode": "files"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["path"] == str(sub.resolve())
    assert [e["name"] for e in payload["entries"]] == ["inside.mp3"]


def test_browse_root_parent_is_null(auth_client):
    response = auth_client.get("/api/browse", params={"path": "/", "mode": "dirs"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["path"] == "/"
    assert payload["parent"] is None


def test_browse_errors(auth_client, browse_tree, test_root, audio):
    missing = auth_client.get("/api/browse", params={"path": str(test_root / "nope")})
    assert missing.status_code == 404
    assert error_code(missing) == "path_not_found"

    not_dir = audio.path("untagged_wav")
    response = auth_client.get("/api/browse", params={"path": str(not_dir)})
    assert response.status_code == 400
    assert error_code(response) == "not_a_directory"

    relative = auth_client.get("/api/browse", params={"path": "relative/path"})
    assert relative.status_code == 400
    assert error_code(relative) == "invalid_path"

    nul = auth_client.get("/api/browse", params={"path": "bad\x00path"})
    assert nul.status_code == 400
    assert error_code(nul) == "invalid_path"

    bad_mode = auth_client.get("/api/browse", params={"path": str(browse_tree), "mode": "bogus"})
    assert bad_mode.status_code == 422
    assert error_code(bad_mode) == "validation_error"


def test_browse_permission_denied(auth_client, test_root):
    blocked = test_root / "blocked"
    blocked.mkdir()
    (blocked / "file.mp3").write_bytes(b"1")
    os.chmod(blocked, 0o000)
    try:
        response = auth_client.get("/api/browse", params={"path": str(blocked)})
        assert response.status_code == 403, response.text
        assert error_code(response) == "permission_denied"
    finally:
        os.chmod(blocked, 0o755)


def test_browse_entry_cap_1000(auth_client, test_root):
    big = test_root / "big"
    big.mkdir()
    for index in range(1005):
        (big / f"f{index:04d}.mp3").write_bytes(b"")
    response = auth_client.get("/api/browse", params={"path": str(big), "mode": "files"})
    assert response.status_code == 200, response.text
    entries = response.json()["entries"]
    assert len(entries) == 1000
    assert entries[0]["name"] == "f0000.mp3"
    assert entries[-1]["name"] == "f0999.mp3"


def test_browse_requires_auth(client):
    response = client.get("/api/browse")
    assert response.status_code == 401
    assert error_code(response) == "unauthenticated"
