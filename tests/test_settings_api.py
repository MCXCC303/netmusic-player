"""Settings API: shape, validation, immediate effects, restart_required."""

from __future__ import annotations

import time
import tomllib
from pathlib import Path

import pytest

from support import (
    add_track_ok,
    check_sources,
    data_log_path,
    error_code,
    get_track,
    publish_and_wait,
    publish_one,
    render_print,
    set_config_data_dir,
    update_settings,
    wait_until,
    withdraw_track,
)


def get_settings(client) -> dict:
    response = client.get("/api/settings")
    assert response.status_code == 200, response.text
    return response.json()


def test_get_settings_shape(auth_client, config_dir):
    payload = get_settings(auth_client)
    assert set(payload) == {"config", "runtime"}
    cfg = payload["config"]
    assert set(cfg) == {"storage", "server", "retention", "source_check", "transcode", "print", "ui"}
    assert cfg["storage"] == {"data_dir": "~/.local/share/netmusic-player"}
    assert cfg["server"] == {
        "listen_host": "127.0.0.1",
        "listen_port": 1919,
        "public_ip": "127.0.0.1",
    }
    assert cfg["retention"] == {"days": 30}
    assert cfg["source_check"] == {"interval_seconds": 300}
    assert cfg["transcode"] == {
        "format": "flac",
        "mp3_bitrate_kbps": 320,
        "flac_sample_rate_hz": 44100,
        "flac_bits_per_sample": 16,
    }
    assert cfg["ui"] == {"language": "zh-CN", "theme": "system"}
    assert cfg["print"]["published_template"].startswith("<text>")

    runtime = payload["runtime"]
    assert set(runtime) == {
        "config_dir",
        "config_file",
        "data_dir",
        "db_path",
        "listen_host",
        "listen_port",
        "public_base_url",
        "restart_required",
    }
    assert runtime["config_dir"] == str(config_dir.resolve())
    assert runtime["config_file"] == str((config_dir / "config.toml").resolve())
    assert runtime["data_dir"] == str((Path.home() / ".local/share/netmusic-player").resolve())
    assert runtime["db_path"] == str((Path.home() / ".local/share/netmusic-player/data.sqlite3").resolve())
    assert runtime["listen_host"] == "127.0.0.1"
    assert runtime["listen_port"] == 1919
    assert runtime["public_base_url"] == "http://127.0.0.1:1919"
    assert runtime["restart_required"] is False
    assert Path(runtime["config_file"]).is_file()
    assert Path(runtime["data_dir"]).is_dir()


def test_put_settings_partial_update_persists(auth_client, config_dir):
    response = update_settings(
        auth_client,
        {
            "retention": {"days": 7},
            "ui": {"language": "en", "theme": "dark"},
            "transcode": {"format": "mp3", "mp3_bitrate_kbps": 128},
            "source_check": {"interval_seconds": 2},
            "server": {"public_ip": "10.1.2.3"},
            "print": {"published_template": "X:{title}", "withdrawn_template": "W:{title}"},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    cfg = body["config"]
    assert cfg["retention"]["days"] == 7
    assert cfg["ui"] == {"language": "en", "theme": "dark"}
    assert cfg["transcode"]["format"] == "mp3"
    assert cfg["transcode"]["mp3_bitrate_kbps"] == 128
    assert cfg["transcode"]["flac_sample_rate_hz"] == 44100
    assert cfg["transcode"]["flac_bits_per_sample"] == 16
    assert cfg["source_check"]["interval_seconds"] == 2
    assert cfg["server"]["public_ip"] == "10.1.2.3"
    assert cfg["server"]["listen_port"] == 1919
    assert cfg["print"]["published_template"] == "X:{title}"
    assert cfg["print"]["withdrawn_template"] == "W:{title}"
    assert body["runtime"]["public_base_url"] == "http://10.1.2.3:1919"
    assert body["runtime"]["restart_required"] is False

    raw = tomllib.loads((config_dir / "config.toml").read_text(encoding="utf-8"))
    assert raw["retention"]["days"] == 7
    assert raw["ui"]["language"] == "en"
    assert raw["ui"]["theme"] == "dark"
    assert raw["transcode"]["format"] == "mp3"
    assert raw["server"]["public_ip"] == "10.1.2.3"
    assert raw["print"]["published_template"] == "X:{title}"
    assert raw["print"]["withdrawn_template"] == "W:{title}"
    assert get_settings(auth_client)["config"] == cfg

    log_text = data_log_path(auth_client.app).read_text(encoding="utf-8")
    assert "event=settings_changed" in log_text
    assert "retention.days" in log_text
    assert "ui.language" in log_text


def test_put_settings_restart_required_only_for_server_binding(auth_client):
    initial = get_settings(auth_client)["runtime"]
    assert initial["restart_required"] is False

    response = update_settings(auth_client, {"server": {"listen_port": 2020}})
    assert response.status_code == 200
    body = response.json()
    assert body["config"]["server"]["listen_port"] == 2020
    assert body["runtime"]["listen_port"] == 1919  # still bound to old port
    assert body["runtime"]["restart_required"] is True
    assert body["runtime"]["public_base_url"] == "http://127.0.0.1:2020"

    response = update_settings(auth_client, {"server": {"listen_host": "0.0.0.0"}})
    assert response.status_code == 200
    assert response.json()["runtime"]["restart_required"] is True
    assert response.json()["runtime"]["listen_host"] == "127.0.0.1"

    response = update_settings(auth_client, {"server": {"public_ip": "100.64.0.4"}})
    assert response.status_code == 200
    body = response.json()
    assert body["runtime"]["restart_required"] is True
    assert body["runtime"]["public_base_url"] == "http://100.64.0.4:2020"

    response = update_settings(
        auth_client, {"server": {"listen_host": "127.0.0.1", "listen_port": 1919}}
    )
    assert response.status_code == 200
    assert response.json()["runtime"]["restart_required"] is False
    assert response.json()["runtime"]["listen_port"] == 1919
    assert response.json()["runtime"]["public_base_url"] == "http://100.64.0.4:1919"


def test_put_settings_rejects_storage_changes(auth_client, config_dir):
    before_file = (config_dir / "config.toml").read_text(encoding="utf-8")
    before = get_settings(auth_client)
    response = update_settings(auth_client, {"storage": {"data_dir": "/tmp/elsewhere"}})
    assert response.status_code == 422, response.text
    assert error_code(response) == "validation_error"
    details = response.json()["error"].get("details")
    assert details and "storage" in details
    assert (config_dir / "config.toml").read_text(encoding="utf-8") == before_file
    after = get_settings(auth_client)
    assert after == before

    # mixed payload is rejected atomically
    response = update_settings(
        auth_client,
        {"ui": {"language": "en"}, "storage": {"data_dir": "relative-dir"}},
    )
    assert response.status_code == 422
    assert get_settings(auth_client)["config"]["ui"]["language"] == "zh-CN"
    assert (config_dir / "config.toml").read_text(encoding="utf-8") == before_file


INVALID_PAYLOADS = [
    ({"server": {"listen_port": 0}}, "server.listen_port"),
    ({"server": {"listen_port": 65536}}, "server.listen_port"),
    ({"server": {"listen_port": "1919"}}, "server.listen_port"),
    ({"server": {"listen_host": ""}}, "server.listen_host"),
    ({"server": {"listen_host": "http://x"}}, "server.listen_host"),
    ({"server": {"public_ip": "a/b"}}, "server.public_ip"),
    ({"retention": {"days": -1}}, "retention.days"),
    ({"retention": {"days": "30"}}, "retention.days"),
    ({"source_check": {"interval_seconds": 0}}, "source_check.interval_seconds"),
    ({"transcode": {"format": "ogg"}}, "transcode.format"),
    ({"transcode": {"mp3_bitrate_kbps": 10}}, "transcode.mp3_bitrate_kbps"),
    ({"transcode": {"flac_sample_rate_hz": 1000}}, "transcode.flac_sample_rate_hz"),
    ({"transcode": {"flac_bits_per_sample": 12}}, "transcode.flac_bits_per_sample"),
    ({"print": {"published_template": 123}}, "print.published_template"),
    ({"print": {"withdrawn_template": "<tracks>oops"}}, "print.withdrawn_template"),
    ({"ui": {"language": "fr"}}, "ui.language"),
    ({"ui": {"theme": "blue"}}, "ui.theme"),
    ({"bogus": {"x": 1}}, "bogus"),
    ({"server": {"unknown_field": 1}}, "server.unknown_field"),
    ({"reserved": {}}, "reserved"),
]


@pytest.mark.parametrize("payload,field", INVALID_PAYLOADS)
def test_put_settings_validation_errors(auth_client, config_dir, payload, field):
    before_file = (config_dir / "config.toml").read_text(encoding="utf-8")
    before = get_settings(auth_client)
    response = update_settings(auth_client, payload)
    assert response.status_code == 422, (payload, response.status_code, response.text)
    assert error_code(response) == "validation_error"
    details = response.json()["error"].get("details")
    assert isinstance(details, dict) and details, response.text
    assert field in details or any(key.startswith(field) for key in details), details
    assert (config_dir / "config.toml").read_text(encoding="utf-8") == before_file
    assert get_settings(auth_client) == before


def test_put_settings_validation_does_not_partially_apply(auth_client, config_dir):
    before = get_settings(auth_client)
    before_file = (config_dir / "config.toml").read_text(encoding="utf-8")
    response = update_settings(
        auth_client,
        {"ui": {"language": "en"}, "retention": {"days": -5}},
    )
    assert response.status_code == 422
    assert get_settings(auth_client) == before
    assert (config_dir / "config.toml").read_text(encoding="utf-8") == before_file


def test_put_settings_retention_triggers_immediate_expiry(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    assert withdraw_track(auth_client, track_id).status_code == 200
    assert get_track(auth_client, track_id)["status"] == "withdrawn"
    response = update_settings(auth_client, {"retention": {"days": 0}})
    assert response.status_code == 200
    track = get_track(auth_client, track_id)
    assert track["status"] == "unpublished"
    assert track["short_hash"] is None


def test_put_settings_language_ui_immediate(auth_client, audio):
    pub_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    response = update_settings(auth_client, {"ui": {"language": "en", "theme": "light"}})
    assert response.status_code == 200
    session = auth_client.get("/api/auth/session").json()
    assert session["ui"] == {"language": "en", "theme": "light"}
    response = update_settings(
        auth_client,
        {"print": {"published_template": "{status}", "withdrawn_template": "{status}"}},
    )
    assert response.status_code == 200
    assert render_print(auth_client, [pub_id]).json()["text"] == "Published"


def test_put_settings_monospace_template_immediate_and_restart_free(auth_client, audio):
    pub_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    template = "第一行 {title}\n第二行 {status}"
    response = update_settings(
        auth_client, {"print": {"published_template": template, "withdrawn_template": template}}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["config"]["print"]["published_template"] == template
    assert body["config"]["print"]["withdrawn_template"] == template
    assert body["runtime"]["restart_required"] is False
    payload = render_print(auth_client, [pub_id]).json()
    assert payload["templates"]["published"] == template
    assert payload["templates"]["withdrawn"] == template
    assert payload["text"] == "第一行 午夜压片机 Midnight Pressing Test\n第二行 已发布"


def test_put_settings_source_check_interval_takes_effect(auth_client, audio):
    path = audio.path("tagged_flac")
    track_id, _ = publish_one(auth_client, path)
    path.write_bytes(audio.bytes("long_mp3"))
    response = update_settings(auth_client, {"source_check": {"interval_seconds": 1}})
    assert response.status_code == 200
    assert response.json()["config"]["source_check"]["interval_seconds"] == 1

    def invalidated():
        track = get_track(auth_client, track_id)
        return track if track["source_invalid"] else None

    track = wait_until(
        invalidated,
        timeout=7.0,
        interval=0.1,
        message="short source_check interval to detect modified source",
    )
    assert track["status"] == "published"


def test_put_settings_public_ip_updates_track_public_url(auth_client, audio):
    track_id, _ = publish_one(auth_client, audio.path("tagged_mp3"))
    short = get_track(auth_client, track_id)["short_hash"]
    response = update_settings(auth_client, {"server": {"public_ip": "100.64.7.7"}})
    assert response.status_code == 200
    track = get_track(auth_client, track_id)
    assert track["public_url"] == f"http://100.64.7.7:1919/s/{short}"
    assert response.json()["runtime"]["public_base_url"] == "http://100.64.7.7:1919"


def test_custom_data_dir_from_config_file_requires_restart(config_dir, test_root, audio):
    from netmusic_player.config import ConfigStore
    from support import running_app, setup_admin, withdraw_track, get_track

    ConfigStore(config_dir)
    custom = test_root / "custom-data"
    set_config_data_dir(config_dir, str(custom))
    with running_app(config_dir) as (client, app):
        setup_admin(client)
        payload = get_settings(client)
        assert payload["config"]["storage"]["data_dir"] == str(custom)
        assert payload["runtime"]["data_dir"] == str(custom.resolve())
        assert payload["runtime"]["db_path"] == str((custom / "data.sqlite3").resolve())
        assert (custom / "data.sqlite3").is_file()
        for sub in ("published", "archived", "tmp", "logs", "covers"):
            assert (custom / sub).is_dir()
        # settings API still refuses storage edits
        bad = update_settings(client, {"storage": {"data_dir": str(test_root / "other")}})
        assert bad.status_code == 422
        assert get_settings(client)["runtime"]["data_dir"] == str(custom.resolve())


def test_settings_unknown_route_and_unauth(client):
    response = client.get("/api/settings")
    assert response.status_code == 401
    assert error_code(response) == "unauthenticated"


def test_relative_data_dir_runtime_resolves_against_config_dir(test_root, audio):
    from netmusic_player.config import ConfigStore
    from support import running_app, setup_admin, add_track_ok

    config_dir = test_root / "rel-config"
    ConfigStore(config_dir)
    set_config_data_dir(config_dir, "relative-data")
    expected = (config_dir / "relative-data").resolve()
    with running_app(config_dir) as (client, app):
        setup_admin(client)
        payload = get_settings(client)
        assert payload["config"]["storage"]["data_dir"] == "relative-data"
        assert payload["runtime"]["data_dir"] == str(expected)
        assert payload["runtime"]["db_path"] == str(expected / "data.sqlite3")
        assert (expected / "data.sqlite3").is_file()
        for sub in ("published", "archived", "tmp", "logs", "covers"):
            assert (expected / sub).is_dir(), sub
        track_id = add_track_ok(client, audio.path("tagged_mp3"))
        track = get_track(client, track_id)
        assert track["has_cover"] is True
        assert list((expected / "covers").glob(track["source_sha256"] + ".*"))
        rejected = update_settings(client, {"storage": {"data_dir": "elsewhere"}})
        assert rejected.status_code == 422
