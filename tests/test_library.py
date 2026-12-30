"""Library, scan, metadata, cover and multi-entry tests."""

from __future__ import annotations

import os
import shutil
from datetime import timedelta

import pytest

from support import (
    ADMIN_PASSWORD,
    add_track,
    add_track_ok,
    check_sources,
    delete_archive,
    delete_track,
    error_code,
    get_track,
    iso_utc,
    list_tracks,
    login_admin,
    parse_iso,
    post,
    publish_and_wait,
    publish_one,
    restore_track,
    scan_folder,
    sha256_file,
    utc_now,
    wait_job,
    wait_until,
    withdraw_track,
)

from tools.audio_fixtures import EXPECTED_METADATA

REQUIRED_METADATA_KEYS = {
    "title",
    "artists",
    "album",
    "album_artist",
    "track_number",
    "disc_number",
    "year",
    "genre",
    "comment",
    "duration_seconds",
    "source_duration",
    "format",
    "codec",
    "bit_rate",
    "sample_rate",
    "channels",
}

TRACK_KEYS = {
    "id",
    "source_path",
    "source_sha256",
    "source_size",
    "source_mtime",
    "source_ext",
    "source_format",
    "source_codec",
    "metadata",
    "status",
    "source_invalid",
    "published_sha256",
    "short_hash",
    "published_ext",
    "duration_seconds",
    "created_at",
    "updated_at",
    "published_at",
    "withdrawn_at",
    "expires_at",
    "publish_mode",
    "has_cover",
    "cover_url",
    "preview_available",
    "preview_url",
    "public_url",
}


def assert_iso(value: str | None):
    if value is not None:
        parse_iso(value)


def assert_track_shape(track: dict):
    assert set(track) >= TRACK_KEYS, TRACK_KEYS - set(track)
    assert isinstance(track["id"], int)
    assert track["status"] in {"unpublished", "published", "withdrawn"}
    assert isinstance(track["source_invalid"], bool)
    for key in ("created_at", "updated_at", "published_at", "withdrawn_at", "expires_at"):
        assert_iso(track[key])
    if track["short_hash"] is not None:
        assert len(track["short_hash"]) == 16
    if track["public_url"] is not None:
        assert track["short_hash"] is not None
        assert track["public_url"].endswith("/s/" + track["short_hash"])
    if track["cover_url"] is not None:
        assert track["cover_url"] == f"/api/tracks/{track['id']}/cover"
    if track["preview_url"] is not None:
        assert track["preview_url"] == f"/api/tracks/{track['id']}/audio"


def assert_normalized_metadata(track: dict, expected: dict):
    meta = track["metadata"]
    assert REQUIRED_METADATA_KEYS <= set(meta), REQUIRED_METADATA_KEYS - set(meta)
    for key, value in expected.items():
        assert meta[key] == value, (key, meta.get(key), value)
    assert isinstance(meta["artists"], list)
    assert isinstance(meta["duration_seconds"], int)
    assert isinstance(meta["source_duration"], (int, float))
    assert meta["format"]
    assert meta["codec"]
    assert meta["bit_rate"] is None or isinstance(meta["bit_rate"], int)
    assert meta["sample_rate"] is None or isinstance(meta["sample_rate"], int)


def test_add_tagged_mp3_metadata_and_cover(auth_client, audio):
    path = audio.path("tagged_mp3")
    response = add_track(auth_client, path)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["added"] is True
    assert payload["duplicate"] is False
    assert payload["existing_track_id"] is None
    assert isinstance(payload["message"], str)
    track = payload["track"]
    assert track is not None
    assert_track_shape(track)

    assert track["source_path"] == str(path.resolve())
    assert track["source_sha256"] == sha256_file(path)
    assert track["source_size"] == path.stat().st_size
    assert isinstance(track["source_mtime"], (int, float))
    assert track["source_ext"] == "mp3"
    assert track["source_format"] == "mp3"
    assert track["source_codec"] == "mp3"
    assert track["status"] == "unpublished"
    assert track["source_invalid"] is False
    assert track["published_sha256"] is None
    assert track["short_hash"] is None
    assert track["published_ext"] is None
    assert track["published_at"] is None
    assert track["withdrawn_at"] is None
    assert track["expires_at"] is None
    assert track["public_url"] is None
    assert track["publish_mode"] == "copy"
    assert track["has_cover"] is True
    assert track["cover_url"] == f"/api/tracks/{track['id']}/cover"
    assert track["preview_available"] is True
    assert track["preview_url"] == f"/api/tracks/{track['id']}/audio"
    assert track["duration_seconds"] == 2

    expected = EXPECTED_METADATA["tagged_mp3"]
    assert_normalized_metadata(track, expected)
    meta = track["metadata"]
    assert meta["duration_seconds"] == 2
    assert abs(meta["source_duration"] - 2.0) < 0.1
    assert meta["format"] == "mp3"
    assert meta["codec"] == "mp3"
    assert meta["channels"] >= 1
    assert meta["sample_rate"] > 0
    assert meta["bit_rate"] > 0

    data_dir = auth_client.app.state.store.data_dir
    cover_files = list((data_dir / "covers").glob(track["source_sha256"] + ".*"))
    assert len(cover_files) == 1, cover_files
    assert cover_files[0].suffix in (".png", ".jpg", ".jpeg")
    assert cover_files[0].read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_add_tagged_flac_metadata_and_cover(auth_client, audio):
    path = audio.path("tagged_flac")
    response = add_track(auth_client, path)
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    assert_track_shape(track)
    expected = EXPECTED_METADATA["tagged_flac"]
    assert_normalized_metadata(track, expected)
    meta = track["metadata"]
    assert meta["format"] == "flac"
    assert meta["codec"] == "flac"
    assert meta["duration_seconds"] == 2
    assert abs(meta["source_duration"] - 2.0) < 0.1
    assert track["source_ext"] == "flac"
    assert track["source_format"] == "flac"
    assert track["source_codec"] == "flac"
    assert track["has_cover"] is True
    assert track["cover_url"] is not None
    assert track["publish_mode"] == "copy"
    covers = list((auth_client.app.state.store.data_dir / "covers").glob(track["source_sha256"] + ".*"))
    assert len(covers) == 1


def test_add_untagged_wav_metadata_no_cover(auth_client, audio):
    path = audio.path("untagged_wav")
    response = add_track(auth_client, path)
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    assert_track_shape(track)
    expected = EXPECTED_METADATA["untagged_wav"]
    assert_normalized_metadata(track, expected)
    meta = track["metadata"]
    assert meta["title"] == ""
    assert meta["artists"] == []
    assert meta["album"] == ""
    assert meta["album_artist"] == ""
    assert meta["track_number"] is None
    assert meta["disc_number"] is None
    assert meta["year"] is None
    assert meta["genre"] == ""
    assert meta["comment"] == ""
    assert meta["duration_seconds"] == 1
    assert meta["format"] == "wav"
    assert meta["sample_rate"] == 44100
    assert meta["channels"] == 1
    assert track["has_cover"] is False
    assert track["cover_url"] is None
    assert track["preview_available"] is True
    assert track["preview_url"] is not None
    assert track["publish_mode"] == "transcode"
    cover_response = auth_client.get(f"/api/tracks/{track['id']}/cover")
    assert cover_response.status_code == 404
    assert error_code(cover_response) == "cover_not_found"


def test_add_aiff_track_preview_unsupported(auth_client, audio):
    path = audio.path("unsupported_aiff")
    response = add_track(auth_client, path)
    assert response.status_code == 200, response.text
    track = response.json()["track"]
    assert track["source_ext"] == "aiff"
    assert track["publish_mode"] == "transcode"
    assert track["preview_available"] is False
    assert track["preview_url"] is None
    preview = auth_client.get(f"/api/tracks/{track['id']}/audio")
    assert preview.status_code == 415
    assert error_code(preview) == "preview_unsupported"


def test_add_duplicate_content_skipped(auth_client, audio):
    first_path = audio.path("tagged_mp3")
    first_id = add_track_ok(auth_client, first_path)
    second_path = audio.path("tone_copy")
    response = add_track(auth_client, second_path)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["added"] is False
    assert payload["duplicate"] is True
    assert payload["track"] is None
    assert payload["existing_track_id"] == first_id
    assert isinstance(payload["message"], str) and payload["message"]

    again = add_track(auth_client, first_path)
    assert again.status_code == 200
    body = again.json()
    assert body["added"] is False
    assert body["duplicate"] is True
    assert body["existing_track_id"] == first_id

    tracks, counts = list_tracks(auth_client)
    assert len(tracks) == 1
    assert counts["all"] == 1
    assert counts["unpublished"] == 1


def test_add_unsupported_extension_and_corrupt(auth_client, test_root, audio):
    text_path = test_root / "notes.txt"
    text_path.write_text("not audio", encoding="utf-8")
    response = add_track(auth_client, text_path)
    assert response.status_code == 400
    assert error_code(response) == "not_audio_file"

    corrupt = audio.path("corrupt_mp3")
    response = add_track(auth_client, corrupt)
    assert response.status_code == 400
    assert error_code(response) == "not_audio_file"
    tracks, _ = list_tracks(auth_client)
    assert tracks == []


def test_add_missing_path(auth_client, test_root):
    response = add_track(auth_client, test_root / "missing.mp3")
    assert response.status_code == 404
    assert error_code(response) == "path_not_found"


def test_get_track_not_found(auth_client):
    response = auth_client.get("/api/tracks/99999")
    assert response.status_code == 404
    assert error_code(response) == "track_not_found"


def test_scan_folder_adds_and_skips(auth_client, audio, test_root):
    folder = test_root / "scanme"
    folder.mkdir()
    mp3 = folder / "tagged.mp3"
    shutil.copy2(audio.path("tagged_mp3"), mp3)
    flac = folder / "tagged.flac"
    shutil.copy2(audio.path("tagged_flac"), flac)
    wav = folder / "untagged.wav"
    shutil.copy2(audio.path("untagged_wav"), wav)
    aiff = folder / "tone.aiff"
    shutil.copy2(audio.path("unsupported_aiff"), aiff)
    dup = folder / "dup.mp3"
    shutil.copy2(audio.path("tone_copy"), dup)
    corrupt = folder / "corrupt.mp3"
    shutil.copy2(audio.path("corrupt_mp3"), corrupt)
    (folder / "readme.txt").write_text("ignore me", encoding="utf-8")

    response = scan_folder(auth_client, folder)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["path"] == str(folder.resolve())
    assert result["added_count"] == 4, result
    assert len(result["added"]) == 4
    added_paths = {t["source_path"] for t in result["added"]}
    assert added_paths == {str(mp3.resolve()), str(flac.resolve()), str(wav.resolve()), str(aiff.resolve())}
    for track in result["added"]:
        assert track["status"] == "unpublished"
        assert_track_shape(track)
    assert result["skipped_count"] >= 3
    skipped_by_path = {entry["path"]: entry for entry in result["skipped"]}
    assert skipped_by_path[str(dup.resolve())]["reason"] == "duplicate"
    assert skipped_by_path[str(dup.resolve())]["existing_track_id"] is not None
    assert skipped_by_path[str(folder / "readme.txt")]["reason"] == "unsupported"
    corrupt_skipped = skipped_by_path.get(str(corrupt.resolve()))
    corrupt_error = any(e["path"] == str(corrupt.resolve()) for e in result["errors"])
    assert (corrupt_skipped and corrupt_skipped["reason"] == "error") or corrupt_error
    assert isinstance(result["check"], dict)
    for key in ("checked", "skipped_publishing", "recovered_track_ids", "invalidated_track_ids", "removed_track_ids", "errors"):
        assert key in result["check"]

    # second scan finds duplicates only
    before_tracks, _ = list_tracks(auth_client)
    again = scan_folder(auth_client, folder)
    assert again.status_code == 200
    body = again.json()
    assert body["added_count"] == 0
    assert body["added"] == []
    for name in ("tagged.mp3", "tagged.flac", "untagged.wav", "tone.aiff"):
        entry = next(e for e in body["skipped"] if e["path"] == str((folder / name).resolve()))
        assert entry["reason"] == "duplicate"
        assert entry["existing_track_id"] is not None
    after_tracks, _ = list_tracks(auth_client)
    assert len(after_tracks) == len(before_tracks)


def test_scan_missing_and_not_directory(auth_client, test_root, audio):
    missing = test_root / "does-not-exist"
    response = scan_folder(auth_client, missing)
    assert response.status_code == 404
    assert error_code(response) == "path_not_found"

    file_path = audio.path("untagged_wav")
    response = scan_folder(auth_client, file_path)
    assert response.status_code == 400
    assert error_code(response) == "not_a_directory"


def test_scan_check_runs_for_existing_entries_first(auth_client, audio, test_root):
    folder = test_root / "scan-check"
    folder.mkdir()
    src = folder / "a.mp3"
    shutil.copy2(audio.path("tagged_mp3"), src)
    track_id = add_track_ok(auth_client, src)
    # publish it so invalidation keeps the entry
    job = publish_and_wait(auth_client, [track_id])
    assert job["items"][0]["status"] == "success"
    # modify source to different content (valid audio)
    shutil.copy2(audio.path("long_mp3"), src)
    response = scan_folder(auth_client, folder)
    assert response.status_code == 200, response.text
    result = response.json()
    assert track_id in result["check"]["invalidated_track_ids"]
    assert result["added_count"] == 1
    new_track = result["added"][0]
    assert new_track["source_path"] == str(src.resolve())
    assert new_track["source_sha256"] == sha256_file(src)
    assert new_track["id"] != track_id
    old = get_track(auth_client, track_id)
    assert old["status"] == "published"
    assert old["source_invalid"] is True
    assert old["short_hash"] is not None


def test_multi_entry_same_path_lifecycle(auth_client, audio, test_root):
    folder = test_root / "multi"
    folder.mkdir()
    src = folder / "song.mp3"
    shutil.copy2(audio.path("tagged_mp3"), src)
    track1 = add_track_ok(auth_client, src)
    job = publish_and_wait(auth_client, [track1])
    assert job["items"][0]["status"] == "success"
    old_hash = get_track(auth_client, track1)["source_sha256"]

    # replace file content with different valid audio
    shutil.copy2(audio.path("long_mp3"), src)
    new_hash = sha256_file(src)
    assert new_hash != old_hash
    scan = scan_folder(auth_client, folder)
    assert scan.status_code == 200, scan.text
    scan_body = scan.json()
    assert scan_body["added_count"] == 1
    track2 = scan_body["added"][0]["id"]
    assert track1 in scan_body["check"]["invalidated_track_ids"]

    t1 = get_track(auth_client, track1)
    t2 = get_track(auth_client, track2)
    assert t1["source_path"] == t2["source_path"] == str(src.resolve())
    assert t1["source_sha256"] == old_hash
    assert t2["source_sha256"] == new_hash
    assert t1["status"] == "published"
    assert t1["source_invalid"] is True
    assert t2["status"] == "unpublished"
    assert t2["source_invalid"] is False
    assert t1["short_hash"] != t2["short_hash"]

    # both remain selectable/operable separately: withdraw old, delete new
    withdrawn = withdraw_track(auth_client, track1)
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["track"]["status"] == "withdrawn"
    archived = auth_client.app.state.store.data_dir / "archived" / f"{t1['short_hash']}.mp3"
    assert archived.is_file()
    deleted = delete_track(auth_client, track2)
    assert deleted.status_code == 200
    assert get_track(auth_client, track1)["status"] == "withdrawn"
    assert auth_client.get(f"/api/tracks/{track2}").status_code == 404
    assert src.is_file()
    assert sha256_file(src) == new_hash

    # restore old still works even with invalid source
    restored = restore_track(auth_client, track1)
    assert restored.status_code == 200
    assert restored.json()["track"]["status"] == "published"
    assert restored.json()["track"]["source_invalid"] is True
    public = auth_client.get(f"/s/{t1['short_hash']}")
    assert public.status_code == 200


def test_multi_entry_same_path_check_judges_each_entry(auth_client, audio, test_root):
    folder = test_root / "multi-check"
    folder.mkdir()
    src = folder / "song.mp3"
    shutil.copy2(audio.path("tagged_mp3"), src)
    track1 = add_track_ok(auth_client, src)
    job = publish_and_wait(auth_client, [track1])
    assert job["items"][0]["status"] == "success"

    shutil.copy2(audio.path("long_mp3"), src)
    scan = scan_folder(auth_client, folder)
    track2 = scan.json()["added"][0]["id"]
    job2 = publish_and_wait(auth_client, [track2])
    assert job2["items"][0]["status"] == "success"

    # restore original bytes: track1 matches, track2 mismatches
    shutil.copy2(audio.path("tagged_mp3"), src)
    result = check_sources(auth_client)
    assert track1 in result["recovered_track_ids"]
    assert track2 in result["invalidated_track_ids"]
    t1 = get_track(auth_client, track1)
    t2 = get_track(auth_client, track2)
    assert t1["source_invalid"] is False
    assert t2["source_invalid"] is True
    assert t1["status"] == "published"
    assert t2["status"] == "published"
    assert t1["short_hash"] != t2["short_hash"]


def test_unpublished_invalid_entry_removed_on_scan(auth_client, audio, test_root):
    folder = test_root / "unpub-invalid"
    folder.mkdir()
    src = folder / "song.mp3"
    shutil.copy2(audio.path("tagged_mp3"), src)
    old_id = add_track_ok(auth_client, src)
    shutil.copy2(audio.path("long_mp3"), src)
    scan = scan_folder(auth_client, folder)
    assert scan.status_code == 200
    body = scan.json()
    assert old_id in body["check"]["removed_track_ids"]
    assert body["added_count"] == 1
    new_id = body["added"][0]["id"]
    tracks, _ = list_tracks(auth_client)
    assert [t["id"] for t in tracks] == [new_id]
    assert auth_client.get(f"/api/tracks/{old_id}").status_code == 404


def test_tracks_list_order_and_counts(auth_client, audio):
    mp3_id = add_track_ok(auth_client, audio.path("tagged_mp3"))
    flac_id = add_track_ok(auth_client, audio.path("tagged_flac"))
    wav_id = add_track_ok(auth_client, audio.path("untagged_wav"))
    assert mp3_id < flac_id < wav_id

    job = publish_and_wait(auth_client, [mp3_id, flac_id])
    assert [i["status"] for i in job["items"]] == ["success", "success"]
    assert withdraw_track(auth_client, flac_id).status_code == 200

    tracks, counts = list_tracks(auth_client)
    assert [t["id"] for t in tracks] == [mp3_id, flac_id, wav_id]
    assert counts == {"all": 3, "unpublished": 1, "published": 1, "withdrawn": 1, "source_invalid": 0}
    for track in tracks:
        assert_track_shape(track)

    # invalidate published source -> still published, counted as source_invalid
    shutil.copy2(audio.path("long_mp3"), auth_client.app.state.store.data_dir / ".." / "unused") if False else None
    job_track = get_track(auth_client, mp3_id)
    # find source path from track dict
    from pathlib import Path

    source = Path(job_track["source_path"])
    original = source.read_bytes()
    source.write_bytes(audio.bytes("long_mp3"))
    try:
        result = check_sources(auth_client)
        assert mp3_id in result["invalidated_track_ids"]
        tracks, counts = list_tracks(auth_client)
        assert counts == {"all": 3, "unpublished": 1, "published": 1, "withdrawn": 1, "source_invalid": 1}
        assert get_track(auth_client, mp3_id)["status"] == "published"
        assert get_track(auth_client, mp3_id)["source_invalid"] is True
    finally:
        source.write_bytes(original)


def test_published_track_public_url_and_withdrawn_expires_at(auth_client, audio):
    track_id, job = publish_one(auth_client, audio.path("tagged_mp3"))
    track = get_track(auth_client, track_id)
    cfg = auth_client.app.state.store.get()
    assert track["status"] == "published"
    assert track["published_at"] is not None
    assert parse_iso(track["published_at"]) <= utc_now() + timedelta(seconds=5)
    assert track["withdrawn_at"] is None
    assert track["expires_at"] is None
    assert track["public_url"] == f"{cfg.public_base_url}/s/{track['short_hash']}"
    assert track["duration_seconds"] == 2

    withdrawn = withdraw_track(auth_client, track_id)
    assert withdrawn.status_code == 200
    track = withdrawn.json()["track"]
    assert track["status"] == "withdrawn"
    assert track["withdrawn_at"] is not None
    assert track["expires_at"] == iso_utc(parse_iso(track["withdrawn_at"]) + timedelta(days=cfg.retention.days))
    assert track["public_url"] == f"{cfg.public_base_url}/s/{track['short_hash']}"

    restored = restore_track(auth_client, track_id)
    assert restored.status_code == 200
    track = restored.json()["track"]
    assert track["status"] == "published"
    assert track["withdrawn_at"] is None
    assert track["expires_at"] is None


def test_source_file_is_read_only_through_lifecycle(auth_client, audio, test_root):
    folder = test_root / "readonly"
    folder.mkdir()
    src = folder / "song.mp3"
    shutil.copy2(audio.path("tagged_mp3"), src)
    original_bytes = src.read_bytes()
    original_mtime = src.stat().st_mtime_ns
    os.chmod(src, 0o444)
    original_mode = src.stat().st_mode
    try:
        track_id = add_track_ok(auth_client, src)
        job = publish_and_wait(auth_client, [track_id])
        assert job["items"][0]["status"] == "success"
        assert withdraw_track(auth_client, track_id).status_code == 200
        assert restore_track(auth_client, track_id).status_code == 200
        assert withdraw_track(auth_client, track_id).status_code == 200
        archive_delete = delete_archive(auth_client, track_id)
        assert archive_delete.status_code == 200
        # republish and delete entry
        job2 = publish_and_wait(auth_client, [track_id])
        assert job2["items"][0]["status"] == "success"
        assert delete_track(auth_client, track_id).status_code == 200
        assert src.is_file()
        assert src.read_bytes() == original_bytes
        assert src.stat().st_mtime_ns == original_mtime
        assert src.stat().st_mode == original_mode
        assert sorted(p.name for p in folder.iterdir()) == ["song.mp3"]
    finally:
        os.chmod(src, 0o644)


def test_chmod_readonly_source_add_publish(auth_client, audio):
    path = audio.path("tagged_flac")
    os.chmod(path, 0o444)
    try:
        track_id = add_track_ok(auth_client, path)
        job = publish_and_wait(auth_client, [track_id])
        assert job["items"][0]["status"] == "success"
        assert job["items"][0]["short_hash"]
    finally:
        os.chmod(path, 0o644)
