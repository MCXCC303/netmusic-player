"""Command-line interface for NetMusic-Player."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Sequence

from .config import ENV_CONFIG_DIR, ConfigStore, ConfigValidationError
from .database import Database
from .logging_setup import configure_logging, log_event
from .timeutil import utc_now_iso


def _admin_url(cfg: Any) -> str:
    host = cfg.server.listen_host
    if host in ("0.0.0.0", "::", "[::]"):
        host = "127.0.0.1"
    elif ":" in host and not (host.startswith("[") and host.endswith("]")):
        host = f"[{host}]"
    return f"http://{host}:{cfg.server.listen_port}/admin/"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="netmusic-player",
        description="NetMusic-Player: local music library, audio publisher and print sheet tool.",
    )
    parser.add_argument(
        "--config-dir",
        dest="global_config_dir",
        default=None,
        help=(
            "Configuration directory (default: $"
            + ENV_CONFIG_DIR
            + " or ~/.config/netmusic-player)"
        ),
    )
    subparsers = parser.add_subparsers(dest="command")
    serve = subparsers.add_parser("serve", help="Run the HTTP server.")
    serve.add_argument(
        "--config-dir",
        dest="sub_config_dir",
        default=None,
        help="Configuration directory (overrides the environment variable).",
    )
    reset = subparsers.add_parser(
        "reset-password", help="Reset the admin password and sign out all sessions."
    )
    reset.add_argument(
        "--config-dir",
        dest="sub_config_dir",
        default=None,
        help="Configuration directory (overrides the environment variable).",
    )
    return parser


def _serve(config_dir: str | Path | None) -> int:
    try:
        store = ConfigStore(config_dir)
    except ConfigValidationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1
    configure_logging(store.data_dir)
    cfg = store.get()
    try:
        from .app import create_app
    except Exception as exc:  # noqa: BLE001
        print(f"Failed to load the application: {exc}", file=sys.stderr)
        return 1
    app = create_app(config_dir=store.config_dir)
    print(f"Admin panel: {_admin_url(cfg)}", flush=True)
    print(f"Data directory: {cfg.data_dir}", flush=True)
    import uvicorn

    try:
        uvicorn.run(
            app,
            host=cfg.server.listen_host,
            port=cfg.server.listen_port,
            access_log=False,
            log_level="info",
        )
    except KeyboardInterrupt:
        pass
    return 0


def _reset_password(config_dir: str | Path | None) -> int:
    try:
        store = ConfigStore(config_dir)
    except ConfigValidationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1
    configure_logging(store.data_dir)
    db = Database(store.db_path)
    try:
        db.initialize()
        conn = db.get_connection()
        try:
            now = utc_now_iso()
            with conn:
                conn.execute(
                    "UPDATE auth SET password_hash = NULL, failed_attempts = 0, "
                    "locked_until = NULL, updated_at = ? WHERE id = 1",
                    (now,),
                )
                conn.execute("DELETE FROM sessions")
        finally:
            conn.close()
    finally:
        db.close()
    log_event("reset_password_cli")
    cfg = store.get()
    print("Admin password has been reset and all sessions were cleared.", flush=True)
    print(
        f"Next step: open {_admin_url(cfg)} to set a new password.",
        flush=True,
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        if isinstance(code, int):
            return code
        return 0 if code is None else 2
    config_dir = getattr(args, "sub_config_dir", None) or getattr(
        args, "global_config_dir", None
    )
    command = args.command or "serve"
    if command == "serve":
        return _serve(config_dir)
    if command == "reset-password":
        return _reset_password(config_dir)
    parser.print_help(sys.stderr)
    return 2


__all__ = ["main"]
