"""ConfigStore / AppConfig tests (contract section 1 & 3.1)."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from support import ISO_Z_RE

from netmusic_player.config import (
    DEFAULT_PUBLISHED_TEMPLATE,
    DEFAULT_WITHDRAWN_TEMPLATE,
    ENV_CONFIG_DIR,
    AppConfig,
    ConfigStore,
    ConfigValidationError,
)


def test_env_constant():
    assert ENV_CONFIG_DIR == "NETMUSIC_PLAYER_CONFIG_DIR"


def test_default_templates_exact():
    assert DEFAULT_PUBLISHED_TEMPLATE == (
        "<text>\n"
        "今日歌单：\n"
        "</text>\n"
        "<tracks>\n"
        "{title} - {artists}\n"
        "时长：{duration}（{duration_seconds} 秒）\n"
        "链接：{url}\n"
        "</tracks>\n"
    )
    assert DEFAULT_WITHDRAWN_TEMPLATE == (
        "<text>\n"
        "最近这些歌已经过期了：\n"
        "</text>\n"
        "<tracks>\n"
        "{title} - {artists}\n"
        "时长：{duration}（{duration_seconds} 秒）\n"
        "链接：{url}\n"
        "</tracks>\n"
    )


def test_defaults_and_directory_creation(test_root):
    config_dir = test_root / "fresh" / "cfg"
    store = ConfigStore(config_dir)
    cfg = store.get()
    assert isinstance(cfg, AppConfig)
    assert cfg.config_dir == config_dir.resolve()
    assert cfg.config_file == config_dir.resolve() / "config.toml"
    assert cfg.config_file.is_file()
    # default config.toml is valid TOML
    tomllib.loads(cfg.config_file.read_text(encoding="utf-8"))

    home = test_root / "home"
    assert cfg.data_dir == (home / ".local" / "share" / "netmusic-player").resolve()
    assert cfg.db_path == cfg.data_dir / "data.sqlite3"
    for sub in ("published", "archived", "tmp", "logs"):
        assert (cfg.data_dir / sub).is_dir(), f"missing data subdir {sub}"

    assert cfg.server.listen_host == "127.0.0.1"
    assert cfg.server.listen_port == 1919
    assert cfg.server.public_ip == "127.0.0.1"
    assert cfg.retention.days == 30
    assert cfg.source_check.interval_seconds == 300
    assert cfg.transcode.format == "flac"
    assert cfg.transcode.mp3_bitrate_kbps == 320
    assert cfg.transcode.flac_sample_rate_hz == 44100
    assert cfg.transcode.flac_bits_per_sample == 16
    assert cfg.print.published_template == DEFAULT_PUBLISHED_TEMPLATE
    assert cfg.print.withdrawn_template == DEFAULT_WITHDRAWN_TEMPLATE
    assert cfg.ui.language == "zh-CN"
    assert cfg.ui.theme == "system"
    assert cfg.public_base_url == "http://127.0.0.1:1919"
    assert store.config_dir == cfg.config_dir
    assert store.config_file == cfg.config_file
    assert store.data_dir == cfg.data_dir
    assert store.db_path == cfg.db_path


def test_env_config_dir(tmp_path, monkeypatch):
    custom = tmp_path / "env-config"
    monkeypatch.setenv(ENV_CONFIG_DIR, str(custom))
    store = ConfigStore()
    assert store.config_dir == custom.resolve()
    assert (custom / "config.toml").is_file()


def test_env_config_dir_workspace(tmp_path, monkeypatch):
    custom = tmp_path / "env-config2"
    monkeypatch.setenv(ENV_CONFIG_DIR, str(custom))
    store = ConfigStore()
    assert store.config_dir == custom.resolve()


def test_arg_overrides_env(tmp_path, monkeypatch):
    env_dir = tmp_path / "from-env"
    arg_dir = tmp_path / "from-arg"
    monkeypatch.setenv(ENV_CONFIG_DIR, str(env_dir))
    store = ConfigStore(arg_dir)
    assert store.config_dir == arg_dir.resolve()
    assert not env_dir.exists()


def test_default_config_dir_under_home_when_env_unset(test_root):
    store = ConfigStore()
    expected = (test_root / "home" / ".config" / "netmusic-player").resolve()
    assert store.config_dir == expected
    assert store.data_dir == (test_root / "home" / ".local" / "share" / "netmusic-player").resolve()


def test_existing_config_is_preserved(test_root):
    config_dir = test_root / "preexisting"
    config_dir.mkdir()
    (config_dir / "config.toml").write_text(
        "[server]\nlisten_host = '0.0.0.0'\nlisten_port = 2020\npublic_ip = '10.0.0.2'\n",
        encoding="utf-8",
    )
    store = ConfigStore(config_dir)
    cfg = store.get()
    assert cfg.server.listen_host == "0.0.0.0"
    assert cfg.server.listen_port == 2020
    assert cfg.server.public_ip == "10.0.0.2"
    assert cfg.retention.days == 30


def test_data_dir_tilde_expansion(test_root):
    config_dir = test_root / "cfg-tilde"
    config_dir.mkdir()
    (config_dir / "config.toml").write_text(
        '[storage]\ndata_dir = "~/custom-data"\n', encoding="utf-8"
    )
    store = ConfigStore(config_dir)
    cfg = store.get()
    assert cfg.data_dir == (test_root / "home" / "custom-data").resolve()
    assert (cfg.data_dir / "published").is_dir()
    assert cfg.to_dict()["storage"]["data_dir"] == "~/custom-data"


def test_data_dir_relative_resolved_against_config_dir(test_root):
    config_dir = test_root / "cfg-rel"
    config_dir.mkdir()
    (config_dir / "config.toml").write_text(
        '[storage]\ndata_dir = "my-data"\n', encoding="utf-8"
    )
    store = ConfigStore(config_dir)
    cfg = store.get()
    assert cfg.data_dir == (config_dir / "my-data").resolve()
    assert cfg.data_dir.is_absolute()
    assert (cfg.data_dir / "archived").is_dir()
    assert cfg.to_dict()["storage"]["data_dir"] == "my-data"


def test_to_dict_sections_and_raw_storage(test_root):
    store = ConfigStore(test_root / "cfg-dict")
    data = store.get().to_dict()
    assert set(data) == {"storage", "server", "retention", "source_check", "transcode", "print", "ui"}
    assert data["storage"] == {"data_dir": "~/.local/share/netmusic-player"}
    assert data["server"] == {"listen_host": "127.0.0.1", "listen_port": 1919, "public_ip": "127.0.0.1"}
    assert data["retention"] == {"days": 30}
    assert data["source_check"] == {"interval_seconds": 300}
    assert data["transcode"] == {
        "format": "flac",
        "mp3_bitrate_kbps": 320,
        "flac_sample_rate_hz": 44100,
        "flac_bits_per_sample": 16,
    }
    assert data["print"] == {
        "published_template": DEFAULT_PUBLISHED_TEMPLATE,
        "withdrawn_template": DEFAULT_WITHDRAWN_TEMPLATE,
    }
    assert data["ui"] == {"language": "zh-CN", "theme": "system"}


@pytest.mark.parametrize(
    "public_ip,port,expected",
    [
        ("192.168.1.5", 1919, "http://192.168.1.5:1919"),
        ("100.64.0.1", 8080, "http://100.64.0.1:8080"),
        ("fd7a:115c:a1e0::1", 1919, "http://[fd7a:115c:a1e0::1]:1919"),
        ("::1", 80, "http://[::1]:80"),
    ],
)
def test_public_base_url(test_root, public_ip, port, expected):
    store = ConfigStore(test_root / "cfg-url")
    cfg = store.apply_settings({"server": {"public_ip": public_ip, "listen_port": port}})
    assert cfg.public_base_url == expected
    assert not cfg.public_base_url.endswith("/")


INVALID_SETTINGS = [
    ({"server": {"listen_port": 0}}, "server.listen_port"),
    ({"server": {"listen_port": 65536}}, "server.listen_port"),
    ({"server": {"listen_port": "1919"}}, "server.listen_port"),
    ({"server": {"listen_port": 1.5}}, "server.listen_port"),
    ({"server": {"listen_host": ""}}, "server.listen_host"),
    ({"server": {"listen_host": "http://example.com"}}, "server.listen_host"),
    ({"server": {"listen_host": "host/path"}}, "server.listen_host"),
    ({"server": {"listen_host": "bad host"}}, "server.listen_host"),
    ({"server": {"public_ip": ""}}, "server.public_ip"),
    ({"server": {"public_ip": "http://10.0.0.1"}}, "server.public_ip"),
    ({"server": {"public_ip": "10.0.0.1/x"}}, "server.public_ip"),
    ({"retention": {"days": -1}}, "retention.days"),
    ({"retention": {"days": "30"}}, "retention.days"),
    ({"retention": {"days": 1.5}}, "retention.days"),
    ({"source_check": {"interval_seconds": 0}}, "source_check.interval_seconds"),
    ({"source_check": {"interval_seconds": -5}}, "source_check.interval_seconds"),
    ({"source_check": {"interval_seconds": "10"}}, "source_check.interval_seconds"),
    ({"transcode": {"format": "ogg"}}, "transcode.format"),
    ({"transcode": {"format": "wav"}}, "transcode.format"),
    ({"transcode": {"format": ""}}, "transcode.format"),
    ({"transcode": {"mp3_bitrate_kbps": 31}}, "transcode.mp3_bitrate_kbps"),
    ({"transcode": {"mp3_bitrate_kbps": 321}}, "transcode.mp3_bitrate_kbps"),
    ({"transcode": {"mp3_bitrate_kbps": "320"}}, "transcode.mp3_bitrate_kbps"),
    ({"transcode": {"flac_sample_rate_hz": 7999}}, "transcode.flac_sample_rate_hz"),
    ({"transcode": {"flac_sample_rate_hz": 192001}}, "transcode.flac_sample_rate_hz"),
    ({"transcode": {"flac_bits_per_sample": 8}}, "transcode.flac_bits_per_sample"),
    ({"transcode": {"flac_bits_per_sample": 32}}, "transcode.flac_bits_per_sample"),
    ({"print": {"published_template": 123}}, "print.published_template"),
    ({"print": {"published_template": "x" * 25000}}, "print.published_template"),
    ({"print": {"withdrawn_template": 123}}, "print.withdrawn_template"),
    ({"print": {"withdrawn_template": "<tracks>oops"}}, "print.withdrawn_template"),
    ({"print": {"published_template": "<text><tracks>x</tracks></text>"}}, "print.published_template"),
    ({"print": {"template": "legacy-key-not-allowed-via-api"}}, "print.template"),
    ({"ui": {"language": "fr"}}, "ui.language"),
    ({"ui": {"theme": "blue"}}, "ui.theme"),
    ({"unknown_section": {"x": 1}}, "unknown_section"),
    ({"server": {"unknown_field": 1}}, "server.unknown_field"),
    ({"storage": {"data_dir": "/tmp/elsewhere"}}, "storage"),
]


@pytest.mark.parametrize("payload,field", INVALID_SETTINGS)
def test_apply_settings_validation_errors(test_root, payload, field):
    store = ConfigStore(test_root / "cfg-invalid")
    before = store.config_file.read_text(encoding="utf-8")
    before_cfg = store.get()
    with pytest.raises(ConfigValidationError) as excinfo:
        store.apply_settings(payload)
    errors = excinfo.value.errors
    assert isinstance(errors, dict) and errors
    assert field in errors or any(k.startswith(field) for k in errors), errors
    assert store.config_file.read_text(encoding="utf-8") == before
    assert store.get() == before_cfg


def test_apply_settings_accepts_boundaries(test_root):
    store = ConfigStore(test_root / "cfg-bounds")
    cfg = store.apply_settings(
        {
            "server": {"listen_port": 1, "listen_host": "::1", "public_ip": "0.0.0.0"},
            "retention": {"days": 0},
            "source_check": {"interval_seconds": 1},
            "transcode": {
                "format": "mp3",
                "mp3_bitrate_kbps": 32,
                "flac_sample_rate_hz": 8000,
                "flac_bits_per_sample": 24,
            },
            "print": {
                "published_template": "x" * 19000,
                "withdrawn_template": "<tracks>y</tracks>",
            },
            "ui": {"language": "en", "theme": "light"},
        }
    )
    assert cfg.server.listen_port == 1
    assert cfg.server.listen_host == "::1"
    assert cfg.server.public_ip == "0.0.0.0"
    assert cfg.retention.days == 0
    assert cfg.source_check.interval_seconds == 1
    assert cfg.transcode.format == "mp3"
    assert cfg.transcode.mp3_bitrate_kbps == 32
    assert cfg.transcode.flac_sample_rate_hz == 8000
    assert cfg.transcode.flac_bits_per_sample == 24
    assert cfg.ui.language == "en"
    assert cfg.ui.theme == "light"
    cfg = store.apply_settings({"server": {"listen_port": 65535}})
    assert cfg.server.listen_port == 65535
    cfg = store.apply_settings({"transcode": {"mp3_bitrate_kbps": 320, "flac_sample_rate_hz": 192000}})
    assert cfg.transcode.mp3_bitrate_kbps == 320
    assert cfg.transcode.flac_sample_rate_hz == 192000
    cfg = store.apply_settings({"ui": {"theme": "dark"}})
    assert cfg.ui.theme == "dark"


def test_apply_settings_partial_merges_and_persists(test_root):
    config_dir = test_root / "cfg-apply"
    store = ConfigStore(config_dir)
    cfg = store.apply_settings({"ui": {"language": "en"}, "retention": {"days": 7}})
    assert cfg.ui.language == "en"
    assert cfg.ui.theme == "system"
    assert cfg.retention.days == 7
    assert cfg.server.listen_port == 1919
    assert cfg.print.published_template == DEFAULT_PUBLISHED_TEMPLATE
    assert cfg.print.withdrawn_template == DEFAULT_WITHDRAWN_TEMPLATE

    raw = tomllib.loads((config_dir / "config.toml").read_text(encoding="utf-8"))
    assert raw["ui"]["language"] == "en"
    assert raw["ui"]["theme"] == "system"
    assert raw["retention"]["days"] == 7
    assert raw["server"]["listen_port"] == 1919
    assert store.get() == cfg
    fresh = ConfigStore(config_dir).get()
    assert fresh == cfg
    # no leftover temp files in the config dir after atomic save
    assert sorted(p.name for p in config_dir.iterdir()) == ["config.toml"]


def test_apply_settings_noop_empty_payload(test_root):
    store = ConfigStore(test_root / "cfg-noop")
    before = store.config_file.read_text(encoding="utf-8")
    cfg = store.apply_settings({})
    assert cfg == store.get()
    assert tomllib.loads(store.config_file.read_text(encoding="utf-8")) == tomllib.loads(before)


def test_failed_apply_does_not_mutate_memory_or_file(test_root):
    config_dir = test_root / "cfg-atomic"
    store = ConfigStore(config_dir)
    store.apply_settings({"ui": {"language": "en"}})
    before_text = (config_dir / "config.toml").read_text(encoding="utf-8")
    before = store.get()
    with pytest.raises(ConfigValidationError):
        store.apply_settings({"ui": {"language": "zh-CN"}, "retention": {"days": -3}})
    assert store.get() == before
    assert store.get().ui.language == "en"
    assert (config_dir / "config.toml").read_text(encoding="utf-8") == before_text
    tomllib.loads(before_text)


def test_reload_reads_manual_edit(test_root):
    config_dir = test_root / "cfg-reload"
    store = ConfigStore(config_dir)
    text = (config_dir / "config.toml").read_text(encoding="utf-8")
    text = text.replace("days = 30", "days = 3")
    (config_dir / "config.toml").write_text(text, encoding="utf-8")
    assert store.get().retention.days == 30
    reloaded = store.reload()
    assert reloaded.retention.days == 3
    assert store.get().retention.days == 3
    assert reloaded.config_dir == store.config_dir


def test_restart_required(test_root):
    store = ConfigStore(test_root / "cfg-restart")
    assert store.restart_required("127.0.0.1", 1919) is False
    store.apply_settings({"server": {"listen_port": 2000}})
    assert store.restart_required("127.0.0.1", 1919) is True
    assert store.restart_required("127.0.0.1", 2000) is False
    store.apply_settings({"server": {"listen_host": "0.0.0.0"}})
    assert store.restart_required("127.0.0.1", 2000) is True
    assert store.restart_required("0.0.0.0", 2000) is False
    store.apply_settings({"server": {"public_ip": "100.64.0.9"}})
    assert store.restart_required("0.0.0.0", 2000) is False
    store.apply_settings({"server": {"listen_host": "127.0.0.1", "listen_port": 1919}})
    assert store.restart_required("127.0.0.1", 1919) is False


def test_config_file_contains_no_auth_material(test_root):
    config_dir = test_root / "cfg-no-secrets"
    store = ConfigStore(config_dir)
    text = (config_dir / "config.toml").read_text(encoding="utf-8")
    lowered = text.lower()
    for needle in ("password", "argon2", "secret", "session", "csrf", "hash"):
        assert needle not in lowered


def test_legacy_print_template_migrates_to_both_sections(test_root, monkeypatch):
    config_dir = test_root / "cfg-legacy-print"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.toml").write_text(
        '[print]\ntemplate = "OLD:{title}\\n"\n',
        encoding="utf-8",
    )
    store = ConfigStore(config_dir)
    cfg = store.get()
    assert cfg.print.published_template == "OLD:{title}\n"
    assert cfg.print.withdrawn_template == "OLD:{title}\n"
    # Saving another section rewrites the file with the new keys.
    store.apply_settings({"ui": {"theme": "dark"}})
    raw = tomllib.loads((config_dir / "config.toml").read_text(encoding="utf-8"))
    assert "template" not in raw["print"]
    assert raw["print"]["published_template"] == "OLD:{title}\n"
    assert raw["print"]["withdrawn_template"] == "OLD:{title}\n"


def test_dual_print_templates_apply_and_persist(test_root):
    config_dir = test_root / "cfg-dual-print"
    store = ConfigStore(config_dir)
    published = "<text>NEW:</text>\n<tracks>{title}</tracks>"
    withdrawn = "WD:{title}"
    cfg = store.apply_settings(
        {"print": {"published_template": published, "withdrawn_template": withdrawn}}
    )
    assert cfg.print.published_template == published
    assert cfg.print.withdrawn_template == withdrawn
    raw = tomllib.loads((config_dir / "config.toml").read_text(encoding="utf-8"))
    assert raw["print"] == {"published_template": published, "withdrawn_template": withdrawn}
    assert ConfigStore(config_dir).get().print.published_template == published
