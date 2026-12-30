"""Operations log configuration and structured event logging."""

from __future__ import annotations

import json
import logging
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .constants import LOG_FILENAME, LOGS_DIR_NAME

OPS_LOGGER_NAME = "netmusic_player.ops"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5

_file_handler: logging.Handler | None = None


def get_ops_logger() -> logging.Logger:
    """Return the dedicated operations logger.

    Before `configure_logging()` runs the logger has a `NullHandler` only, so
    importing modules never writes to stderr or creates files implicitly.
    """
    logger = logging.getLogger(OPS_LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger


def configure_logging(data_dir: str | Path) -> None:
    """Configure rotating file logging under `<data_dir>/logs/`.

    Idempotent: removes and re-adds the module-managed handler. The file
    rotates at 5 MB and keeps 5 backups, encoded as UTF-8 with UTC timestamps.
    """
    global _file_handler
    base_dir = Path(data_dir).expanduser()
    logs_dir = base_dir / LOGS_DIR_NAME
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / LOG_FILENAME

    logger = get_ops_logger()
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # noqa: BLE001 - defensive cleanup
            pass

    handler = RotatingFileHandler(
        log_path,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
        delay=False,
    )
    formatter = logging.Formatter(
        "%(asctime)sZ %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    handler.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    _file_handler = handler


def _format_value(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if value is None or isinstance(value, (bool, int, float)):
        return json.dumps(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        return json.dumps(list(value), ensure_ascii=False, default=str)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    if isinstance(value, Path):
        return json.dumps(str(value), ensure_ascii=False)
    return json.dumps(str(value), ensure_ascii=False)


def log_event(event: str, **fields: Any) -> None:
    """Write a single structured operations event.

    Fields are serialized as `key=value` pairs. Callers must never pass
    secrets (passwords, password hashes, cookies, CSRF tokens, session ids or
    raw request bodies).
    """
    logger = get_ops_logger()
    parts = [f"event={event}"]
    for key, value in fields.items():
        parts.append(f"{key}={_format_value(value)}")
    logger.info(" ".join(parts))
