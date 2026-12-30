"""CLI tests: reset-password and serve entry points."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from support import (
    ADMIN_PASSWORD,
    WORKSPACE,
    db_connect,
    extra_client,
    log_has_event,
    login_admin,
    running_app,
    setup_admin,
)


def run_cli(args: list[str], env_extra: dict[str, str] | None = None, timeout: float = 30.0):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(WORKSPACE) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "netmusic_player", *args],
        cwd=str(WORKSPACE),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def test_module_help_and_main_help(capsys):
    proc = run_cli(["--help"])
    assert proc.returncode == 0
    assert "serve" in proc.stdout
    assert "reset-password" in proc.stdout
    from netmusic_player.cli import main

    assert main(["--help"]) == 0
    captured = capsys.readouterr()
    assert "serve" in captured.out
    assert "reset-password" in captured.out


def test_reset_password_subprocess_overrides_env(config_dir, test_root, monkeypatch):
    # initialize + lock account + create a session
    with running_app(config_dir) as (client, app):
        setup_admin(client, ADMIN_PASSWORD)
        other = extra_client(app)
        for i in range(5):
            login_admin(other, f"bad-password-{i}")
        conn = db_connect(app)
        try:
            row = conn.execute("SELECT * FROM auth WHERE id=1").fetchone()
            assert row["password_hash"] is not None
            assert row["locked_until"] is not None
            token_hashes = [r[0] for r in conn.execute("SELECT token_hash FROM sessions").fetchall()]
        finally:
            conn.close()
        assert token_hashes
        data_dir = app.state.store.data_dir

    other_config = test_root / "other-env-config"
    monkeypatch.setenv("NETMUSIC_PLAYER_CONFIG_DIR", str(other_config))
    proc = run_cli(
        ["reset-password", "--config-dir", str(config_dir)],
        env_extra={"NETMUSIC_PLAYER_CONFIG_DIR": str(other_config)},
    )
    assert proc.returncode == 0, proc.stderr
    assert "/admin/" in proc.stdout
    assert "password" in proc.stdout.lower()
    assert not other_config.exists()

    # verify DB cleared
    import sqlite3

    conn = sqlite3.connect(data_dir / "data.sqlite3")
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM auth WHERE id=1").fetchone()
        assert row["password_hash"] is None
        assert row["failed_attempts"] == 0
        assert row["locked_until"] is None
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    finally:
        conn.close()
    log_text = (data_dir / "logs" / "netmusic-player.log").read_text(encoding="utf-8")
    assert log_has_event(log_text, "reset_password_cli")

    # server now reports uninitialized and allows setup again
    with running_app(config_dir) as (client2, _app2):
        session = client2.get("/api/auth/session").json()
        assert session["initialized"] is False
        assert session["authenticated"] is False
        setup_admin(client2, "fresh-password-123")
        assert login_admin(extra_client(client2.app), "fresh-password-123").status_code == 200


def test_reset_password_uses_env_config_dir(test_root, monkeypatch):
    from netmusic_player.config import ConfigStore

    env_dir = test_root / "env-cfg"
    ConfigStore(env_dir)
    proc = run_cli(
        ["reset-password"],
        env_extra={"NETMUSIC_PLAYER_CONFIG_DIR": str(env_dir)},
    )
    assert proc.returncode == 0, proc.stderr
    log_path = Path.home() / ".local" / "share" / "netmusic-player" / "logs" / "netmusic-player.log"
    # HOME is sandboxed by fixture; log lives in the default data dir
    log_text = log_path.read_text(encoding="utf-8")
    assert log_has_event(log_text, "reset_password_cli")
    assert "Next step" in proc.stdout


def test_reset_password_fresh_config_dir(test_root):
    fresh = test_root / "fresh-cli-config"
    proc = run_cli(["reset-password", "--config-dir", str(fresh)])
    assert proc.returncode == 0, proc.stderr
    assert (fresh / "config.toml").is_file()
    data_dir = Path.home() / ".local" / "share" / "netmusic-player"
    assert (data_dir / "data.sqlite3").is_file()
    log_text = (data_dir / "logs" / "netmusic-player.log").read_text(encoding="utf-8")
    assert log_has_event(log_text, "reset_password_cli")
    with running_app(fresh) as (client, _app):
        assert client.get("/api/auth/session").json()["initialized"] is False


def test_serve_invokes_uvicorn_with_config(config_dir, test_root, monkeypatch, capsys):
    from netmusic_player.cli import main
    from netmusic_player.config import ConfigStore

    store = ConfigStore(config_dir)
    store.apply_settings({"server": {"listen_host": "127.0.0.1", "listen_port": 2345}})
    calls = []

    def fake_run(app, **kwargs):
        calls.append((app, kwargs))

    monkeypatch.setattr("uvicorn.run", fake_run)
    rc = main(["serve", "--config-dir", str(config_dir)])
    assert rc == 0
    assert len(calls) == 1
    app, kwargs = calls[0]
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == 2345
    assert kwargs["access_log"] is False
    assert kwargs["log_level"] == "info"
    assert hasattr(app, "state")
    out = capsys.readouterr().out
    assert "2345/admin/" in out
    assert str(store.data_dir) in out


def test_serve_default_subcommand_and_config_dir_override(config_dir, test_root, monkeypatch, capsys):
    from netmusic_player.cli import main
    from netmusic_player.config import ConfigStore

    arg_dir = test_root / "arg-cli-config"
    env_dir = test_root / "env-cli-config"
    ConfigStore(arg_dir)
    calls = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: calls.append(kwargs))
    monkeypatch.setenv("NETMUSIC_PLAYER_CONFIG_DIR", str(env_dir))
    rc = main(["--config-dir", str(arg_dir)])
    assert rc == 0
    assert len(calls) == 1
    assert calls[0]["port"] == 1919
    assert not env_dir.exists()
    out = capsys.readouterr().out
    assert "1919/admin/" in out
    data_dir = str((Path.home() / ".local" / "share" / "netmusic-player").resolve())
    assert data_dir in out


def test_cli_invalid_config_returns_error(test_root, capsys):
    from netmusic_player.cli import main

    bad_dir = test_root / "bad-config"
    bad_dir.mkdir()
    (bad_dir / "config.toml").write_text("[server]\nlisten_port = 0\n", encoding="utf-8")
    rc = main(["serve", "--config-dir", str(bad_dir)])
    assert rc == 1
    captured = capsys.readouterr()
    assert "Configuration error" in captured.err or "error" in captured.err.lower()
