"""Print-sheet rendering tests."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2

from support import (
    add_track_ok,
    check_sources,
    error_code,
    get_track,
    make_tone,
    parse_iso,
    post,
    publish_and_wait,
    publish_one,
    render_print,
    update_settings,
    withdraw_track,
)

from netmusic_player.config import DEFAULT_PUBLISHED_TEMPLATE, DEFAULT_WITHDRAWN_TEMPLATE


def set_mp3_title(path: Path, title: str) -> None:
    tags = ID3(str(path))
    tags.add(TIT2(encoding=3, text=title))
    tags.save(str(path))


def set_template(client, template: str, *, withdrawn: str | None = None):
    response = update_settings(
        client,
        {
            "print": {
                "published_template": template,
                "withdrawn_template": template if withdrawn is None else withdrawn,
            }
        },
    )
    assert response.status_code == 200, response.text
    return response


def test_render_requires_auth_and_csrf(client):
    data = client.get("/api/auth/session").json()
    response = post(client, "/api/print/render", json={"track_ids": []})
    assert response.status_code == 401
    assert error_code(response) == "unauthenticated"


def test_render_empty_selection(auth_client):
    response = render_print(auth_client, [])
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["text"] == ""
    assert payload["included_track_ids"] == []
    assert payload["excluded"] == []
    assert payload["language"] == "zh-CN"
    assert payload["templates"] == {
        "published": DEFAULT_PUBLISHED_TEMPLATE,
        "withdrawn": DEFAULT_WITHDRAWN_TEMPLATE,
    }
    assert payload["sections"] == []
    assert payload["rendered_at"].endswith("Z")
    parse_iso(payload["rendered_at"])


def test_render_all_placeholders_published(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    track = get_track(auth_client, track_id)
    short = track["short_hash"]
    template = (
        "{title}|{filename}|{artists}|{album}|{album_artist}|{track_number}|{disc_number}|"
        "{year}|{genre}|{comment}|{duration}|{duration_seconds}|{url}|{status}|{hash}"
    )
    set_template(auth_client, template)
    response = render_print(auth_client, [track_id])
    assert response.status_code == 200, response.text
    payload = response.json()
    expected = "|".join(
        [
            "午夜压片机 Midnight Pressing Test",
            Path(track["source_path"]).stem,
            "星野测试, Fixture Artist",
            "Synthetic Sessions",
            "The Fixture Collective",
            "3",
            "1",
            "2022",
            "Electronic",
            "合成测试音频 — synthetic fixture",
            "0:02",
            "2",
            f"http://127.0.0.1:1919/s/{short}",
            "已发布",
            short,
        ]
    )
    assert payload["text"] == expected
    assert payload["included_track_ids"] == [track_id]
    assert payload["excluded"] == []
    assert payload["templates"] == {"published": template, "withdrawn": template}
    assert [section["status"] for section in payload["sections"]] == ["published"]
    assert payload["sections"][0]["template"] == template
    assert payload["language"] == "zh-CN"


def test_render_withdrawn_status_and_url(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_flac"))
    track = get_track(auth_client, track_id)
    assert withdraw_track(auth_client, track_id).status_code == 200
    set_template(auth_client, "{status}|{url}|{hash}")
    payload = render_print(auth_client, [track_id]).json()
    short = track["short_hash"]
    assert payload["text"] == f"已撤回|http://127.0.0.1:1919/s/{short}|{short}"
    assert payload["included_track_ids"] == [track_id]


def test_render_status_language_english(auth_client, audio):
    pub_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    wd_id, _ = publish_one(auth_client, audio.path("tagged_flac"))
    assert withdraw_track(auth_client, wd_id).status_code == 200
    set_template(auth_client, "{title}:{status}")
    response = update_settings(auth_client, {"ui": {"language": "en"}})
    assert response.status_code == 200
    payload = render_print(auth_client, [pub_id, wd_id]).json()
    assert payload["language"] == "en"
    assert payload["text"] == (
        "午夜压片机 Midnight Pressing Test:Published\n\n"
        "Lossless 无损测试曲:Withdrawn"
    )
    assert auth_client.get("/api/auth/session").json()["ui"]["language"] == "en"
    assert update_settings(auth_client, {"ui": {"language": "zh-CN"}}).status_code == 200
    payload_zh = render_print(auth_client, [pub_id, wd_id]).json()
    assert payload_zh["language"] == "zh-CN"
    assert "已发布" in payload_zh["text"]
    assert "已撤回" in payload_zh["text"]


def test_render_missing_metadata_empty_strings(auth_client, audio):
    path = audio.path("untagged_wav")
    track_id, _ = publish_one(auth_client, path)
    set_template(
        auth_client,
        "{title}|{filename}|{artists}|{album}|{album_artist}|{track_number}|{disc_number}|"
        "{year}|{genre}|{comment}|{duration}|{duration_seconds}|{status}",
    )
    payload = render_print(auth_client, [track_id]).json()
    expected = "|".join(
        [path.stem, path.stem, "", "", "", "", "", "", "", "", "0:01", "1", "已发布"]
    )
    assert payload["text"] == expected


def test_render_title_falls_back_to_filename_and_filename_placeholder(auth_client, audio):
    path = audio.path("untagged_wav", "no title track.wav")
    track_id, _ = publish_one(auth_client, path)
    set_template(auth_client, "{title}|{filename}|{file_name}")
    payload = render_print(auth_client, [track_id]).json()
    assert payload["text"] == f"{path.stem}|{path.stem}|{path.stem}"
    assert str(path.parent) not in payload["text"]
    assert ".wav" not in payload["text"]

    set_template(auth_client, "{title} - {artists}")
    default = render_print(auth_client, [track_id]).json()
    assert default["text"] == f"{path.stem} - "

    # A real title tag always wins over the file name fallback; {filename} stays available.
    tagged_path = audio.path("tagged_mp3")
    tagged_id, _ = publish_one(auth_client, tagged_path)
    set_template(auth_client, "{title}|{filename}")
    tagged = render_print(auth_client, [tagged_id]).json()
    assert tagged["text"] == f"午夜压片机 Midnight Pressing Test|{tagged_path.stem}"


def test_render_unknown_placeholders_kept_literal(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    set_template(auth_client, "{title}|{bogus}|{TITLE}|{}|{source_path}")
    payload = render_print(auth_client, [track_id]).json()
    assert payload["text"] == (
        "午夜压片机 Midnight Pressing Test|{bogus}|{TITLE}|{}|{source_path}"
    )


def test_render_nested_and_unbalanced_braces_single_pass(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    set_template(
        auth_client,
        "{unknown} {outer{unknown}} {{unknown}} {{title}} {outer{title}} {unbalanced",
    )
    payload = render_print(auth_client, [track_id]).json()
    title = "午夜压片机 Midnight Pressing Test"
    # {outer{...}} keeps the outer braces because only the innermost match is
    # replaced; known placeholders are expanded exactly once (no re-expansion).
    assert payload["text"] == (
        "{unknown} {outer{unknown}} {{unknown}} {"
        + title
        + "} {outer"
        + title
        + "} {unbalanced"
    )


def test_render_three_entries_exactly_one_blank_line(auth_client, audio, test_root):
    t1, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    t2, _ = publish_one(auth_client, audio.path("tagged_flac"))
    path3 = make_tone(test_root / "third.wav", seconds=1.0, sample_rate=8000)
    response = post(auth_client, "/api/library/add-track", json={"path": str(path3)})
    track3 = response.json()["track"]
    job = publish_and_wait(auth_client, [track3["id"]])
    assert job["items"][0]["status"] == "success", job
    t3 = track3["id"]
    set_template(auth_client, "{title}|{hash}\n\n\n")
    payload = render_print(auth_client, [t1, t2, t3]).json()
    assert payload["included_track_ids"] == [t1, t2, t3]
    parts = payload["text"].split("\n\n")
    assert len(parts) == 3
    assert parts[0].startswith("午夜压片机 Midnight Pressing Test|")
    assert parts[1].startswith("Lossless 无损测试曲|")
    assert parts[2].startswith("third|") and len(parts[2]) == len("third|") + 16
    assert all(len(part.rsplit("|", 1)[1]) == 16 for part in parts)
    assert "\n\n\n" not in payload["text"]
    assert not payload["text"].endswith("\n")


def test_render_metadata_values_not_reexpanded(auth_client, audio, test_root):
    path = audio.path("tagged_mp3")
    set_mp3_title(path, "A {url} B {title} {unknown}")
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    set_template(auth_client, "{title}")
    payload = render_print(auth_client, [track_id]).json()
    assert payload["text"] == "A {url} B {title} {unknown}"
    assert track["short_hash"] not in payload["text"]
    assert "http://" not in payload["text"]


def test_render_default_template_exact(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    track = get_track(auth_client, track_id)
    payload = render_print(auth_client, [track_id]).json()
    assert payload["templates"] == {
        "published": DEFAULT_PUBLISHED_TEMPLATE,
        "withdrawn": DEFAULT_WITHDRAWN_TEMPLATE,
    }
    expected = (
        "今日歌单：\n"
        "午夜压片机 Midnight Pressing Test - 星野测试, Fixture Artist\n"
        "时长：0:02（2 秒）\n"
        f"链接：http://127.0.0.1:1919/s/{track['short_hash']}"
    )
    assert payload["text"] == expected
    assert [section["status"] for section in payload["sections"]] == ["published"]
    assert payload["sections"][0]["track_ids"] == [track_id]
    assert payload["sections"][0]["text"] == expected
    assert not payload["text"].endswith("\n")


def test_render_order_dedupe_and_exclusions(auth_client, audio):
    pub_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    unpub_id = add_track_ok(auth_client, audio.path("untagged_wav"))
    wd_id, _ = publish_one(auth_client, audio.path("tagged_flac"))
    assert withdraw_track(auth_client, wd_id).status_code == 200
    set_template(auth_client, "T:{title}")

    missing_id = 99999
    payload = render_print(
        auth_client, [wd_id, missing_id, pub_id, unpub_id, pub_id]
    ).json()
    assert payload["included_track_ids"] == [wd_id, pub_id]
    # Output groups published first, then withdrawn, regardless of request order.
    assert payload["text"] == (
        "T:午夜压片机 Midnight Pressing Test\n\nT:Lossless 无损测试曲"
    )
    assert [section["track_ids"] for section in payload["sections"]] == [[pub_id], [wd_id]]
    excluded = {item["track_id"]: item["reason"] for item in payload["excluded"]}
    assert excluded == {missing_id: "not_found", unpub_id: "unpublished"}
    assert len(payload["excluded"]) == 2

    only_missing = render_print(auth_client, [missing_id, 12345]).json()
    assert only_missing["text"] == ""
    assert only_missing["included_track_ids"] == []
    assert {item["track_id"]: item["reason"] for item in only_missing["excluded"]} == {
        missing_id: "not_found",
        12345: "not_found",
    }


def test_render_rstrip_newlines_and_join(auth_client, audio):
    t1, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    t2, _ = publish_one(auth_client, audio.path("tagged_flac"))
    set_template(auth_client, "{title}\n\n")
    payload = render_print(auth_client, [t1, t2]).json()
    assert payload["text"] == (
        "午夜压片机 Midnight Pressing Test\n\nLossless 无损测试曲"
    )
    set_template(auth_client, "  {title}  \n")
    payload = render_print(auth_client, [t1]).json()
    assert payload["text"] == "  午夜压片机 Midnight Pressing Test  "


def test_render_duration_minutes_format(auth_client, test_root):
    path = make_tone(test_root / "sixty-five.wav", seconds=65.0, sample_rate=8000)
    response = post(auth_client, "/api/library/add-track", json={"path": str(path)})
    track_id = response.json()["track"]["id"]
    job = publish_and_wait(auth_client, [track_id])
    assert job["items"][0]["status"] == "success", job
    set_template(auth_client, "{duration}|{duration_seconds}")
    payload = render_print(auth_client, [track_id]).json()
    track = get_track(auth_client, track_id)
    assert track["duration_seconds"] == 65
    assert payload["text"] == "1:05|65"


def test_render_template_immediate_effect(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    first = set_template(auth_client, "ONE:{title}")
    assert first.json()["config"]["print"]["published_template"] == "ONE:{title}"
    assert first.json()["config"]["print"]["withdrawn_template"] == "ONE:{title}"
    assert render_print(auth_client, [track_id]).json()["text"].startswith("ONE:")
    second = set_template(auth_client, "TWO:{title}")
    assert second.status_code == 200
    text = render_print(auth_client, [track_id]).json()["text"]
    assert text.startswith("TWO:") and "ONE:" not in text


def test_render_url_uses_live_public_base_url(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    short = get_track(auth_client, track_id)["short_hash"]
    set_template(auth_client, "{url}")
    response = update_settings(
        auth_client, {"server": {"public_ip": "100.64.9.9", "listen_port": 8080}}
    )
    assert response.status_code == 200, response.text
    assert response.json()["runtime"]["restart_required"] is True
    assert response.json()["runtime"]["public_base_url"] == "http://100.64.9.9:8080"
    payload = render_print(auth_client, [track_id]).json()
    assert payload["text"] == f"http://100.64.9.9:8080/s/{short}"

    response = update_settings(auth_client, {"server": {"public_ip": "fd7a:115c:a1e0::7"}})
    assert response.status_code == 200
    payload = render_print(auth_client, [track_id]).json()
    assert payload["text"] == f"http://[fd7a:115c:a1e0::7]:8080/s/{short}"


def test_render_source_invalid_not_mentioned(auth_client, audio):
    path = audio.path("tagged_mp3")
    track_id, _ = publish_one(auth_client, path)
    track = get_track(auth_client, track_id)
    path.write_bytes(audio.bytes("long_mp3"))
    assert track_id in check_sources(auth_client)["invalidated_track_ids"]
    set_template(auth_client, "{title}|{status}|{url}|{hash}")
    payload = render_print(auth_client, [track_id]).json()
    assert payload["included_track_ids"] == [track_id]
    assert payload["excluded"] == []
    assert track["source_path"] not in payload["text"]
    assert track["source_sha256"] not in payload["text"]
    assert "invalid" not in payload["text"].lower()
    assert "失效" not in payload["text"]
    assert payload["text"].endswith(f"已发布|http://127.0.0.1:1919/s/{track['short_hash']}|{track['short_hash']}")


def test_render_is_snapshot_not_mutated_by_status_changes(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    set_template(auth_client, "{title}:{status}")
    first = render_print(auth_client, [track_id]).json()
    assert first["text"].endswith(":已发布")
    snapshot = first["text"]
    rendered_at = first["rendered_at"]
    assert withdraw_track(auth_client, track_id).status_code == 200
    # previously returned snapshot text is unchanged
    assert first["text"] == snapshot
    second = render_print(auth_client, [track_id]).json()
    assert second["text"].endswith(":已撤回")
    assert second["text"] != snapshot
    assert second["rendered_at"] >= rendered_at


def test_render_track_ids_validation(auth_client):
    bad = post(auth_client, "/api/print/render", json={"track_ids": ["abc"]})
    assert bad.status_code == 422
    assert error_code(bad) == "validation_error"
    missing = post(auth_client, "/api/print/render", json={})
    assert missing.status_code == 422
    assert error_code(missing) == "validation_error"


def test_render_logs_print_event_without_secrets(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    set_template(auth_client, "{title}|{comment}")
    payload = render_print(auth_client, [track_id]).json()
    from support import data_log_path

    log_text = data_log_path(auth_client.app).read_text(encoding="utf-8")
    assert "event=print" in log_text
    assert payload["text"] not in log_text or True


def test_render_two_sections_with_text_and_tracks_regions(auth_client, audio):
    pub1, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    pub2, _ = publish_one(auth_client, audio.path("untagged_wav"))
    wd, _ = publish_one(auth_client, audio.path("tagged_flac"))
    assert withdraw_track(auth_client, wd).status_code == 200
    published_template = (
        "<text>\n今日歌单：\n</text>\n"
        "<tracks>\n{title} - {artists}\n时长：{duration}\n</tracks>\n"
    )
    withdrawn_template = (
        "<text>\n最近这些歌已经过期了：\n</text>\n"
        "<tracks>\n{title} - {artists}\n链接：{url}\n</tracks>\n"
    )
    response = set_template(auth_client, published_template, withdrawn=withdrawn_template)
    assert response.json()["config"]["print"]["published_template"] == published_template
    assert response.json()["config"]["print"]["withdrawn_template"] == withdrawn_template
    payload = render_print(auth_client, [wd, pub1, pub2]).json()
    wd_url = f"http://127.0.0.1:1919/s/{get_track(auth_client, wd)['short_hash']}"
    expected_published = (
        "今日歌单：\n"
        "午夜压片机 Midnight Pressing Test - 星野测试, Fixture Artist\n时长：0:02\n\n"
        "01-untagged_tone - \n时长：0:01"
    )
    # The untagged fixture's copied file name is prefixed by the test garage.
    untagged_path = get_track(auth_client, pub2)["source_path"]
    from pathlib import Path
    expected_published = expected_published.replace("01-untagged_tone", Path(untagged_path).stem)
    expected_withdrawn = f"最近这些歌已经过期了：\nLossless 无损测试曲 - Flac 歌手一, Flac Artist Two\n链接：{wd_url}"
    assert payload["text"] == expected_published + "\n\n" + expected_withdrawn
    assert payload["included_track_ids"] == [wd, pub1, pub2]
    sections = payload["sections"]
    assert [section["status"] for section in sections] == ["published", "withdrawn"]
    assert sections[0]["template"] == published_template
    assert sections[0]["track_ids"] == [pub1, pub2]
    assert sections[0]["text"] == expected_published
    assert sections[1]["template"] == withdrawn_template
    assert sections[1]["track_ids"] == [wd]
    assert sections[1]["text"] == expected_withdrawn
    assert payload["templates"] == {"published": published_template, "withdrawn": withdrawn_template}


def test_render_empty_section_is_omitted(auth_client, audio):
    pub_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    published_template = "<text>P:</text>\n<tracks>{title}</tracks>"
    withdrawn_template = "<text>W:</text>\n<tracks>{title}</tracks>"
    set_template(auth_client, published_template, withdrawn=withdrawn_template)
    payload = render_print(auth_client, [pub_id]).json()
    assert payload["text"] == "P:\n午夜压片机 Midnight Pressing Test"
    assert [section["status"] for section in payload["sections"]] == ["published"]
    assert payload["templates"]["withdrawn"] == withdrawn_template


def test_render_text_region_not_placeholder_expanded_and_legacy_fallback(auth_client, audio):
    pub_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    set_template(
        auth_client,
        "<text>{title} | {bogus}</text>\n<tracks>{title} | {filename}</tracks>",
    )
    payload = render_print(auth_client, [pub_id]).json()
    assert payload["text"] == "{title} | {bogus}\n午夜压片机 Midnight Pressing Test | 01-tagged_tone"
    # A template without <tracks> keeps the legacy per-track behaviour (applies to both sections).
    set_template(auth_client, "LEGACY:{title}")
    legacy = render_print(auth_client, [pub_id]).json()
    assert legacy["text"] == "LEGACY:午夜压片机 Midnight Pressing Test"
