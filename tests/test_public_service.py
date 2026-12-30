"""Public /s/<short_hash> audio service: status codes, Range, HEAD, leaks."""

from __future__ import annotations

from pathlib import Path

import pytest

from support import (
    add_track_ok,
    delete_track,
    error_code,
    extra_client,
    get_track,
    publish_and_wait,
    publish_one,
    sha256_file,
    wait_job,
    withdraw_track,
)

from netmusic_player.constants import MIME_TYPES


def data_dir(app) -> Path:
    return app.state.store.data_dir


def publish_ready(auth_client, path) -> tuple[dict, Path]:
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    pub = data_dir(auth_client.app) / "published" / f"{track['short_hash']}.{track['published_ext']}"
    return track, pub


def test_public_published_mp3_full_get(auth_client, audio):
    track, pub = publish_ready(auth_client, audio.path("tagged_mp3"))
    content = pub.read_bytes()
    response = auth_client.get(f"/s/{track['short_hash']}")
    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["cache-control"] == "no-store"
    assert int(response.headers["content-length"]) == len(content)
    assert "content-range" not in response.headers


def test_public_published_flac_content_type(auth_client, audio):
    track, pub = publish_ready(auth_client, audio.path("tagged_flac"))
    response = auth_client.get(f"/s/{track['short_hash']}")
    assert response.status_code == 200
    assert response.content == pub.read_bytes()
    assert response.headers["content-type"].startswith("audio/flac")


def test_public_is_unauthenticated(auth_client, audio):
    track, pub = publish_ready(auth_client, audio.path("tagged_mp3"))
    anon = extra_client(auth_client.app)
    response = anon.get(f"/s/{track['short_hash']}")
    assert response.status_code == 200
    assert response.content == pub.read_bytes()


def test_public_range_single_ranges(auth_client, audio):
    track, pub = publish_ready(auth_client, audio.path("long_mp3"))
    content = pub.read_bytes()
    size = len(content)
    assert size > 1000
    url = f"/s/{track['short_hash']}"

    first = auth_client.get(url, headers={"Range": "bytes=0-9"})
    assert first.status_code == 206
    assert first.content == content[:10]
    assert first.headers["content-range"] == f"bytes 0-9/{size}"
    assert first.headers["content-length"] == "10"
    assert first.headers["accept-ranges"] == "bytes"
    assert first.headers["cache-control"] == "no-store"
    assert first.headers["content-type"].startswith("audio/mpeg")

    open_ended = auth_client.get(url, headers={"Range": "bytes=10-"})
    assert open_ended.status_code == 206
    assert open_ended.content == content[10:]
    assert open_ended.headers["content-range"] == f"bytes 10-{size - 1}/{size}"
    assert open_ended.headers["content-length"] == str(size - 10)

    suffix = auth_client.get(url, headers={"Range": "bytes=-16"})
    assert suffix.status_code == 206
    assert suffix.content == content[-16:]
    assert suffix.headers["content-range"] == f"bytes {size - 16}-{size - 1}/{size}"
    assert suffix.headers["content-length"] == "16"

    clamped = auth_client.get(url, headers={"Range": "bytes=0-99999999"})
    assert clamped.status_code == 206
    assert clamped.content == content
    assert clamped.headers["content-range"] == f"bytes 0-{size - 1}/{size}"

    middle = auth_client.get(url, headers={"Range": "bytes=100-199"})
    assert middle.status_code == 206
    assert middle.content == content[100:200]
    assert middle.headers["content-range"] == f"bytes 100-199/{size}"


@pytest.mark.parametrize(
    "range_value",
    [
        "bytes=999999999-",
        "bytes=999999999-1000000000",
        "bytes=5-2",
        "bytes=-0",
        "bytes=abc-def",
        "bytes=0-1,3-4",
        "bytes=0-1, 5-6",
        "bytes=",
        "bytes=-",
        "items=0-10",
        "0-10",
    ],
)
def test_public_unsatisfiable_or_malformed_ranges(auth_client, audio, range_value):
    track, pub = publish_ready(auth_client, audio.path("tagged_mp3"))
    size = pub.stat().st_size
    response = auth_client.get(f"/s/{track['short_hash']}", headers={"Range": range_value})
    # Non-bytes ranges are ignored per HTTP semantics (200); everything malformed is 416.
    if range_value == "items=0-10":
        assert response.status_code == 200, response.text
        assert response.content == pub.read_bytes()
        return
    assert response.status_code == 416, (range_value, response.status_code, response.headers)
    assert response.headers["content-range"] == f"bytes */{size}"
    assert response.headers["cache-control"] == "no-store"
    assert response.content == b""


def test_public_head_requests(auth_client, audio):
    track, pub = publish_ready(auth_client, audio.path("long_mp3"))
    content = pub.read_bytes()
    size = len(content)
    url = f"/s/{track['short_hash']}"

    head = auth_client.head(url)
    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["content-length"] == str(size)
    assert head.headers["accept-ranges"] == "bytes"
    assert head.headers["cache-control"] == "no-store"
    assert head.headers["content-type"].startswith("audio/mpeg")

    head_range = auth_client.head(url, headers={"Range": "bytes=0-9"})
    assert head_range.status_code == 206
    assert head_range.content == b""
    assert head_range.headers["content-length"] == "10"
    assert head_range.headers["content-range"] == f"bytes 0-9/{size}"

    head_416 = auth_client.head(url, headers={"Range": f"bytes={size}-"})
    assert head_416.status_code == 416
    assert head_416.content == b""
    assert head_416.headers["content-range"] == f"bytes */{size}"


def test_public_withdrawn_returns_410(auth_client, audio):
    track, pub = publish_ready(auth_client, audio.path("tagged_mp3"))
    assert withdraw_track(auth_client, track["id"]).status_code == 200
    for method in ("get", "head"):
        response = getattr(auth_client, method)(f"/s/{track['short_hash']}")
        assert response.status_code == 410
        assert response.content == b""
        assert response.headers["cache-control"] == "no-store"
    # range header on 410 still 410
    response = auth_client.get(f"/s/{track['short_hash']}", headers={"Range": "bytes=0-1"})
    assert response.status_code == 410
    assert response.content == b""
    # restore brings it back
    from support import restore_track

    assert restore_track(auth_client, track["id"]).status_code == 200
    response = auth_client.get(f"/s/{track['short_hash']}")
    assert response.status_code == 200
    assert response.content == pub.read_bytes()


def test_public_unknown_and_invalid_hashes_404(auth_client, audio):
    unknown = "0123456789abcdef"
    for path in (
        f"/s/{unknown}",
        "/s/0123456789ABCDEF",
        "/s/0123456789abcde",
        "/s/0123456789abcdef0",
        "/s/zzzzzzzzzzzzzzzz",
        "/s/not-a-hash",
        "/s/%2e%2e",
        "/s/" + "0" * 16,
    ):
        response = auth_client.get(path)
        assert response.status_code == 404, (path, response.status_code, response.text)
        assert response.headers["cache-control"] == "no-store"
        head = auth_client.head(path)
        assert head.status_code == 404
        assert head.content == b""


def test_public_unpublished_returns_404(auth_client, audio, test_root):
    path = audio.path("tagged_mp3")
    track_id = add_track_ok(auth_client, path)
    source_short = sha256_file(path)[:16]
    # no published short hash exists yet; try source-prefix hash and arbitrary
    for path_url in (f"/s/{source_short}", "/s/0123456789abcdef"):
        response = auth_client.get(path_url)
        assert response.status_code == 404
        assert response.content == b""


def test_public_no_source_fallback_published_missing_file(auth_client, audio):
    # source valid, published file removed -> /s/ must 404, not serve source
    track, pub = publish_ready(auth_client, audio.path("tagged_mp3"))
    pub.unlink()
    response = auth_client.get(f"/s/{track['short_hash']}")
    assert response.status_code == 404
    assert response.content == b""

    # transcode track: source hash prefix must not resolve to source
    wav_path = audio.path("untagged_wav")
    wav_short = sha256_file(wav_path)[:16]
    wav_id, _ = publish_one(auth_client, wav_path)
    wav_track = get_track(auth_client, wav_id)
    assert wav_track["short_hash"] != wav_short
    response = auth_client.get(f"/s/{wav_short}")
    assert response.status_code == 404
    assert response.content == b""


def test_public_withdrawn_never_falls_back_to_source(auth_client, audio):
    path = audio.path("tagged_flac")
    track, _pub = publish_ready(auth_client, path)
    assert withdraw_track(auth_client, track["id"]).status_code == 200
    # remove archive; source still exists -> 404, never source
    archived = data_dir(auth_client.app) / "archived" / f"{track['short_hash']}.flac"
    archived.unlink()
    response = auth_client.get(f"/s/{track['short_hash']}")
    assert response.status_code == 404
    assert response.content == b""


def test_public_method_not_allowed_precedes_hash_check(auth_client, audio):
    track, _pub = publish_ready(auth_client, audio.path("tagged_mp3"))
    urls = [f"/s/{track['short_hash']}", "/s/0123456789abcdef", "/s/not-valid"]
    for url in urls:
        for method in ("post", "put", "patch", "delete"):
            response = getattr(auth_client, method)(url)
            assert response.status_code == 405, (method, url, response.status_code)
            assert "GET" in response.headers.get("allow", "")
            assert "HEAD" in response.headers.get("allow", "")
            assert response.headers["cache-control"] == "no-store"
            assert response.content == b""


def test_public_404_410_405_no_source_leak(auth_client, audio):
    path = audio.path("tagged_mp3")
    track, pub = publish_ready(auth_client, path)
    source_path_str = str(path.resolve())
    source_hash = sha256_file(path)
    for method, url, kwargs in (
        ("get", f"/s/{track['short_hash']}", {}),
        ("get", "/s/0123456789abcdef", {}),
        ("get", "/s/bad", {}),
        ("post", f"/s/{track['short_hash']}", {}),
        ("get", f"/s/{track['short_hash']}", {"headers": {"Range": "bytes=999999999-"}}),
    ):
        response = getattr(auth_client, method)(url, **kwargs)
        header_text = "\n".join(f"{k}: {v}" for k, v in response.headers.items())
        body_text = response.content.decode("utf-8", errors="replace")
        assert source_path_str not in header_text
        assert source_path_str not in body_text
        assert source_hash not in body_text
        assert "Traceback" not in body_text


def test_public_mime_types_constant_mapping():
    expected = {
        "mp3": "audio/mpeg",
        "flac": "audio/flac",
        "wav": "audio/wav",
        "ogg": "audio/ogg",
        "oga": "audio/ogg",
        "opus": "audio/ogg",
        "m4a": "audio/mp4",
        "aac": "audio/aac",
    }
    for ext, mime in expected.items():
        candidates = [
            MIME_TYPES.get(ext),
            MIME_TYPES.get("." + ext),
        ]
        assert mime in candidates, (ext, MIME_TYPES.get(ext), MIME_TYPES.get("." + ext))


def test_public_after_archive_delete_returns_404(auth_client, audio):
    track, _pub = publish_ready(auth_client, audio.path("tagged_mp3"))
    assert withdraw_track(auth_client, track["id"]).status_code == 200
    from support import delete_archive

    response = delete_archive(auth_client, track["id"])
    assert response.status_code == 200
    response = auth_client.get(f"/s/{track['short_hash']}")
    assert response.status_code == 404
    response = auth_client.get(f"/s/{track['short_hash']}", headers={"Range": "bytes=0-1"})
    assert response.status_code == 404


def test_public_after_delete_entry_returns_404(auth_client, audio):
    track, pub = publish_ready(auth_client, audio.path("tagged_mp3"))
    assert delete_track(auth_client, track["id"]).status_code == 200
    response = auth_client.get(f"/s/{track['short_hash']}")
    assert response.status_code == 404
    assert not pub.exists()
