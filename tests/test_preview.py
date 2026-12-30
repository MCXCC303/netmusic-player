"""Admin preview audio and cover endpoints."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from support import (
    add_track_ok,
    check_sources,
    delete_track,
    error_code,
    extra_client,
    get_track,
    publish_one,
    sha256_file,
    withdraw_track,
)


def data_dir(app) -> Path:
    return app.state.store.data_dir


def test_preview_requires_auth(auth_client, audio):
    track_id = add_track_ok(auth_client, audio.path("tagged_mp3"))
    anon = extra_client(auth_client.app)
    for url in (f"/api/tracks/{track_id}/audio", f"/api/tracks/{track_id}/cover"):
        get_response = anon.get(url)
        assert get_response.status_code == 401
        assert error_code(get_response) == "unauthenticated"
        head_response = anon.head(url)
        assert head_response.status_code == 401
        assert head_response.content == b""


def test_preview_track_not_found(auth_client):
    for url in ("/api/tracks/99999/audio", "/api/tracks/99999/cover"):
        response = auth_client.get(url)
        assert response.status_code == 404
        assert error_code(response) == "track_not_found"
        head = auth_client.head(url)
        assert head.status_code == 404


def test_preview_unpublished_source_streaming_and_range(auth_client, audio):
    path = audio.path("untagged_wav")
    track_id = add_track_ok(auth_client, path)
    content = path.read_bytes()
    response = auth_client.get(f"/api/tracks/{track_id}/audio")
    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"].startswith("audio/wav")
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-length"] == str(len(content))

    ranged = auth_client.get(f"/api/tracks/{track_id}/audio", headers={"Range": "bytes=0-9"})
    assert ranged.status_code == 206
    assert ranged.content == content[:10]
    assert ranged.headers["content-range"] == f"bytes 0-9/{len(content)}"
    assert ranged.headers["content-length"] == "10"

    head = auth_client.head(f"/api/tracks/{track_id}/audio")
    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["content-length"] == str(len(content))

    bad = auth_client.get(f"/api/tracks/{track_id}/audio", headers={"Range": f"bytes={len(content)}-"})
    assert bad.status_code == 416
    assert bad.headers["content-range"] == f"bytes */{len(content)}"
    assert bad.content == b""


def test_preview_unpublished_mp3_and_flac_source(auth_client, audio):
    mp3 = audio.path("tagged_mp3")
    mp3_id = add_track_ok(auth_client, mp3)
    response = auth_client.get(f"/api/tracks/{mp3_id}/audio")
    assert response.status_code == 200
    assert response.content == mp3.read_bytes()
    assert response.headers["content-type"].startswith("audio/mpeg")

    flac = audio.path("tagged_flac")
    flac_id = add_track_ok(auth_client, flac)
    response = auth_client.get(f"/api/tracks/{flac_id}/audio")
    assert response.status_code == 200
    assert response.content == flac.read_bytes()
    assert response.headers["content-type"].startswith("audio/flac")


def test_preview_unsupported_extension_415(auth_client, audio):
    path = audio.path("unsupported_aiff")
    track_id = add_track_ok(auth_client, path)
    response = auth_client.get(f"/api/tracks/{track_id}/audio")
    assert response.status_code == 415
    assert error_code(response) == "preview_unsupported"
    head = auth_client.head(f"/api/tracks/{track_id}/audio")
    assert head.status_code == 415
    with_range = auth_client.get(f"/api/tracks/{track_id}/audio", headers={"Range": "bytes=0-1"})
    assert with_range.status_code == 415
    # track metadata still marks preview unavailable
    track = get_track(auth_client, track_id)
    assert track["preview_available"] is False
    assert track["preview_url"] is None


def test_preview_published_transcoded_serves_published_file(auth_client, audio):
    path = audio.path("tagged_flac")
    track_id, _ = publish_one(auth_client, path, transcode={"format": "mp3", "mp3_bitrate_kbps": 128})
    track = get_track(auth_client, track_id)
    pub = data_dir(auth_client.app) / "published" / f"{track['short_hash']}.mp3"
    response = auth_client.get(f"/api/tracks/{track_id}/audio")
    assert response.status_code == 200
    assert response.content == pub.read_bytes()
    assert response.content != path.read_bytes()
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert track["preview_available"] is True
    assert track["preview_url"] == f"/api/tracks/{track_id}/audio"


def test_preview_published_source_invalid_serves_published_file(auth_client, audio):
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    pub = data_dir(auth_client.app) / "published" / f"{track['short_hash']}.mp3"
    pub_bytes = pub.read_bytes()
    path.unlink()
    assert track_id in check_sources(auth_client)["invalidated_track_ids"]
    assert get_track(auth_client, track_id)["source_invalid"] is True
    response = auth_client.get(f"/api/tracks/{track_id}/audio")
    assert response.status_code == 200
    assert response.content == pub_bytes
    ranged = auth_client.get(f"/api/tracks/{track_id}/audio", headers={"Range": "bytes=0-3"})
    assert ranged.status_code == 206
    assert ranged.content == pub_bytes[:4]


def test_preview_withdrawn_serves_archived_file(auth_client, audio):
    path = audio.path("tagged_flac")
    track_id, _ = publish_one(auth_client, path)
    assert withdraw_track(auth_client, track_id).status_code == 200
    track = get_track(auth_client, track_id)
    arch = data_dir(auth_client.app) / "archived" / f"{track['short_hash']}.flac"
    arch_bytes = arch.read_bytes()
    path.unlink()
    assert track_id in check_sources(auth_client)["invalidated_track_ids"]

    response = auth_client.get(f"/api/tracks/{track_id}/audio")
    assert response.status_code == 200
    assert response.content == arch_bytes
    assert response.headers["content-type"].startswith("audio/flac")
    ranged = auth_client.get(f"/api/tracks/{track_id}/audio", headers={"Range": "bytes=4-11"})
    assert ranged.status_code == 206
    assert ranged.content == arch_bytes[4:12]
    assert get_track(auth_client, track_id)["preview_available"] is True


def test_preview_withdrawn_missing_archive_and_invalid_source_404(auth_client, audio):
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    assert withdraw_track(auth_client, track_id).status_code == 200
    track = get_track(auth_client, track_id)
    arch = data_dir(auth_client.app) / "archived" / f"{track['short_hash']}.mp3"
    arch.unlink()
    path.unlink()
    # entry still exists (no check yet): archived and source media both gone
    response = auth_client.get(f"/api/tracks/{track_id}/audio")
    assert response.status_code == 404
    assert error_code(response) == "media_not_found"
    # a source check now prunes the orphan entry (invalid source + missing media)
    result = check_sources(auth_client)
    assert track_id in result["removed_track_ids"]
    assert track_id not in result["invalidated_track_ids"]
    missing = auth_client.get(f"/api/tracks/{track_id}")
    assert missing.status_code == 404
    assert error_code(missing) == "track_not_found"


def test_preview_published_missing_file_falls_back_to_valid_source(auth_client, audio):
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    pub = data_dir(auth_client.app) / "published" / f"{track['short_hash']}.mp3"
    pub.unlink()
    response = auth_client.get(f"/api/tracks/{track_id}/audio")
    assert response.status_code == 200
    assert response.content == path.read_bytes()
    assert response.headers["content-type"].startswith("audio/mpeg")


def test_preview_published_missing_file_invalid_source_404(auth_client, audio):
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    pub = data_dir(auth_client.app) / "published" / f"{track['short_hash']}.mp3"
    pub.unlink()
    path.unlink()
    # entry still exists (no check yet); both published file and source are gone
    response = auth_client.get(f"/api/tracks/{track_id}/audio")
    assert response.status_code == 404
    assert error_code(response) == "media_not_found"
    # source check prunes the orphan entry
    result = check_sources(auth_client)
    assert track_id in result["removed_track_ids"]
    assert track_id not in result["invalidated_track_ids"]
    missing = auth_client.get(f"/api/tracks/{track_id}")
    assert missing.status_code == 404
    assert error_code(missing) == "track_not_found"


def test_preview_cover_endpoint(auth_client, audio):
    path = audio.path("tagged_mp3")
    track_id = add_track_ok(auth_client, path)
    response = auth_client.get(f"/api/tracks/{track_id}/cover")
    assert response.status_code == 200
    assert response.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert response.headers["content-type"].startswith("image/png")
    assert response.headers["cache-control"] == "no-store"
    assert len(response.content) == len(audio.bytes("cover_png"))

    head = auth_client.head(f"/api/tracks/{track_id}/cover")
    assert head.status_code == 200
    assert head.content == b""
    assert int(head.headers["content-length"]) == len(response.content)

    ranged = auth_client.get(f"/api/tracks/{track_id}/cover", headers={"Range": "bytes=0-7"})
    assert ranged.status_code == 206
    assert ranged.content == b"\x89PNG\r\n\x1a\n"

    flac_id = add_track_ok(auth_client, audio.path("tagged_flac"))
    flac_cover = auth_client.get(f"/api/tracks/{flac_id}/cover")
    assert flac_cover.status_code == 200
    assert flac_cover.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert flac_cover.headers["content-type"].startswith("image/")

    wav_id = add_track_ok(auth_client, audio.path("untagged_wav"))
    missing = auth_client.get(f"/api/tracks/{wav_id}/cover")
    assert missing.status_code == 404
    assert error_code(missing) == "cover_not_found"
    head_missing = auth_client.head(f"/api/tracks/{wav_id}/cover")
    assert head_missing.status_code == 404


def test_preview_cover_removed_on_entry_delete(auth_client, audio):
    track_id = add_track_ok(auth_client, audio.path("tagged_mp3"))
    assert auth_client.get(f"/api/tracks/{track_id}/cover").status_code == 200
    assert delete_track(auth_client, track_id).status_code == 200
    response = auth_client.get(f"/api/tracks/{track_id}/cover")
    assert response.status_code == 404
    assert error_code(response) == "track_not_found"


def test_preview_audio_method_not_allowed(auth_client, audio):
    track_id = add_track_ok(auth_client, audio.path("tagged_mp3"))
    response = auth_client.post(f"/api/tracks/{track_id}/audio", json={})
    assert response.status_code == 405
    assert "GET" in response.headers.get("allow", "")
    assert "HEAD" in response.headers.get("allow", "")
    cover_post = auth_client.post(f"/api/tracks/{track_id}/cover", json={})
    assert cover_post.status_code == 405
