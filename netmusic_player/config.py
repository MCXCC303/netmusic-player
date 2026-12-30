"""Application configuration loading, validation and atomic persistence."""

from __future__ import annotations

import copy
import ipaddress
import os
import re
import tempfile
import threading
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import tomli_w

from .constants import (
    ARCHIVED_DIR_NAME,
    COVERS_DIR_NAME,
    DB_FILENAME,
    LOGS_DIR_NAME,
    PUBLISHED_DIR_NAME,
    TMP_DIR_NAME,
)
from .templates import validate_template_syntax

ENV_CONFIG_DIR = "NETMUSIC_PLAYER_CONFIG_DIR"
DEFAULT_CONFIG_DIR = "~/.config/netmusic-player"
CONFIG_FILENAME = "config.toml"
DEFAULT_DATA_DIR = "~/.local/share/netmusic-player"
DEFAULT_PUBLISHED_TEMPLATE = (
    "<text>\n"
    "今日歌单：\n"
    "</text>\n"
    "<tracks>\n"
    "{title} - {artists}\n"
    "时长：{duration}（{duration_seconds} 秒）\n"
    "链接：{url}\n"
    "</tracks>\n"
)
DEFAULT_WITHDRAWN_TEMPLATE = (
    "<text>\n"
    "最近这些歌已经过期了：\n"
    "</text>\n"
    "<tracks>\n"
    "{title} - {artists}\n"
    "时长：{duration}（{duration_seconds} 秒）\n"
    "链接：{url}\n"
    "</tracks>\n"
)
# Backwards-compatible alias for older imports.
DEFAULT_TEMPLATE = DEFAULT_PUBLISHED_TEMPLATE
MAX_TEMPLATE_LENGTH = 20000

_ALLOWED_FORMATS = frozenset({"mp3", "flac"})
_ALLOWED_LANGUAGES = frozenset({"zh-CN", "en"})
_ALLOWED_THEMES = frozenset({"system", "light", "dark"})
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")

_SECTION_FIELDS: dict[str, tuple[str, ...]] = {
    "storage": ("data_dir",),
    "server": ("listen_host", "listen_port", "public_ip"),
    "retention": ("days",),
    "source_check": ("interval_seconds",),
    "transcode": (
        "format",
        "mp3_bitrate_kbps",
        "flac_sample_rate_hz",
        "flac_bits_per_sample",
    ),
    "print": ("published_template", "withdrawn_template"),
    "ui": ("language", "theme"),
}


@dataclass(frozen=True)
class ServerConfig:
    listen_host: str = "127.0.0.1"
    listen_port: int = 1919
    public_ip: str = "127.0.0.1"


@dataclass(frozen=True)
class StorageConfig:
    data_dir: str = "~/.local/share/netmusic-player"


@dataclass(frozen=True)
class RetentionConfig:
    days: int = 30


@dataclass(frozen=True)
class SourceCheckConfig:
    interval_seconds: int = 300


@dataclass(frozen=True)
class TranscodeConfig:
    format: str = "flac"
    mp3_bitrate_kbps: int = 320
    flac_sample_rate_hz: int = 44100
    flac_bits_per_sample: int = 16


@dataclass(frozen=True)
class PrintConfig:
    published_template: str = DEFAULT_PUBLISHED_TEMPLATE
    withdrawn_template: str = DEFAULT_WITHDRAWN_TEMPLATE


@dataclass(frozen=True)
class UiConfig:
    language: str = "zh-CN"
    theme: str = "system"


class ConfigValidationError(ValueError):
    """Raised when configuration values fail validation."""

    def __init__(
        self,
        errors: dict[str, str] | None = None,
        message: str | None = None,
    ) -> None:
        self.errors: dict[str, str] = dict(errors or {})
        if message is None:
            if self.errors:
                message = "; ".join(f"{key}: {value}" for key, value in self.errors.items())
            else:
                message = "Invalid configuration"
        super().__init__(message)


@dataclass(frozen=True)
class AppConfig:
    config_dir: Path
    config_file: Path
    data_dir: Path
    storage: StorageConfig
    server: ServerConfig
    retention: RetentionConfig
    source_check: SourceCheckConfig
    transcode: TranscodeConfig
    print: PrintConfig
    ui: UiConfig

    @property
    def db_path(self) -> Path:
        return self.data_dir / DB_FILENAME

    @property
    def public_base_url(self) -> str:
        host = self.server.public_ip.strip()
        if ":" in host and not (host.startswith("[") and host.endswith("]")):
            host = f"[{host}]"
        return f"http://{host}:{self.server.listen_port}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "storage": {"data_dir": self.storage.data_dir},
            "server": {
                "listen_host": self.server.listen_host,
                "listen_port": self.server.listen_port,
                "public_ip": self.server.public_ip,
            },
            "retention": {"days": self.retention.days},
            "source_check": {"interval_seconds": self.source_check.interval_seconds},
            "transcode": {
                "format": self.transcode.format,
                "mp3_bitrate_kbps": self.transcode.mp3_bitrate_kbps,
                "flac_sample_rate_hz": self.transcode.flac_sample_rate_hz,
                "flac_bits_per_sample": self.transcode.flac_bits_per_sample,
            },
            "print": {
                "published_template": self.print.published_template,
                "withdrawn_template": self.print.withdrawn_template,
            },
            "ui": {"language": self.ui.language, "theme": self.ui.theme},
        }


def _is_int(value: Any) -> bool:
    return type(value) is int


def _valid_host(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    if not value or value != value.strip():
        return False
    if any(ch.isspace() for ch in value):
        return False
    if any(token in value for token in ("://", "/", "\\", "?", "#", "@")):
        return False
    host = value
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if ":" in host or len(host) > 253:
        return False
    return bool(_HOST_RE.match(host))


def _validate_raw(raw: Mapping[str, Mapping[str, Any]], errors: dict[str, str]) -> None:
    storage = raw.get("storage", {})
    data_dir = storage.get("data_dir")
    if not isinstance(data_dir, str) or not data_dir.strip() or "\x00" in data_dir:
        errors["storage.data_dir"] = "data_dir must be a non-empty string"

    server = raw.get("server", {})
    listen_host = server.get("listen_host")
    if not _valid_host(listen_host):
        errors["server.listen_host"] = "listen_host must be a non-empty hostname or IP address without scheme or slash"
    listen_port = server.get("listen_port")
    if not _is_int(listen_port) or not (1 <= listen_port <= 65535):
        errors["server.listen_port"] = "listen_port must be an integer between 1 and 65535"
    public_ip = server.get("public_ip")
    if not _valid_host(public_ip):
        errors["server.public_ip"] = "public_ip must be a non-empty hostname or IP address without scheme or slash"

    days = raw.get("retention", {}).get("days")
    if not _is_int(days) or days < 0:
        errors["retention.days"] = "days must be an integer >= 0"

    interval = raw.get("source_check", {}).get("interval_seconds")
    if not _is_int(interval) or interval < 1:
        errors["source_check.interval_seconds"] = "interval_seconds must be an integer >= 1"

    transcode = raw.get("transcode", {})
    fmt = transcode.get("format")
    if not isinstance(fmt, str) or fmt not in _ALLOWED_FORMATS:
        errors["transcode.format"] = "format must be one of: mp3, flac"
    bitrate = transcode.get("mp3_bitrate_kbps")
    if not _is_int(bitrate) or not (32 <= bitrate <= 320):
        errors["transcode.mp3_bitrate_kbps"] = "mp3_bitrate_kbps must be an integer between 32 and 320"
    sample_rate = transcode.get("flac_sample_rate_hz")
    if not _is_int(sample_rate) or not (8000 <= sample_rate <= 192000):
        errors["transcode.flac_sample_rate_hz"] = "flac_sample_rate_hz must be an integer between 8000 and 192000"
    bits = transcode.get("flac_bits_per_sample")
    if not _is_int(bits) or bits not in (16, 24):
        errors["transcode.flac_bits_per_sample"] = "flac_bits_per_sample must be 16 or 24"

    print_raw = raw.get("print", {})
    for template_key in ("published_template", "withdrawn_template"):
        template = print_raw.get(template_key)
        if not isinstance(template, str) or len(template) > MAX_TEMPLATE_LENGTH:
            errors[f"print.{template_key}"] = (
                f"{template_key} must be a string of at most {MAX_TEMPLATE_LENGTH} characters"
            )
        else:
            syntax_error = validate_template_syntax(template)
            if syntax_error:
                errors[f"print.{template_key}"] = syntax_error

    language = raw.get("ui", {}).get("language")
    if not isinstance(language, str) or language not in _ALLOWED_LANGUAGES:
        errors["ui.language"] = "language must be one of: zh-CN, en"
    theme = raw.get("ui", {}).get("theme")
    if not isinstance(theme, str) or theme not in _ALLOWED_THEMES:
        errors["ui.theme"] = "theme must be one of: system, light, dark"


def _default_raw() -> dict[str, dict[str, Any]]:
    return {
        "storage": {"data_dir": StorageConfig().data_dir},
        "server": {
            "listen_host": ServerConfig().listen_host,
            "listen_port": ServerConfig().listen_port,
            "public_ip": ServerConfig().public_ip,
        },
        "retention": {"days": RetentionConfig().days},
        "source_check": {"interval_seconds": SourceCheckConfig().interval_seconds},
        "transcode": {
            "format": TranscodeConfig().format,
            "mp3_bitrate_kbps": TranscodeConfig().mp3_bitrate_kbps,
            "flac_sample_rate_hz": TranscodeConfig().flac_sample_rate_hz,
            "flac_bits_per_sample": TranscodeConfig().flac_bits_per_sample,
        },
        "print": {
            "published_template": PrintConfig().published_template,
            "withdrawn_template": PrintConfig().withdrawn_template,
        },
        "ui": {"language": UiConfig().language, "theme": UiConfig().theme},
    }


class ConfigStore:
    """Loads, validates and atomically persists `<config_dir>/config.toml`."""

    def __init__(self, config_dir: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        resolved_dir = self._resolve_config_dir(config_dir)
        self.config_dir: Path = resolved_dir
        self.config_file: Path = resolved_dir / CONFIG_FILENAME
        self.config_dir.mkdir(parents=True, exist_ok=True)
        if not self.config_file.exists():
            self._atomic_write_raw(_default_raw())
        raw = self._read_and_validate_file()
        config = self._build_config(raw)
        self._raw: dict[str, dict[str, Any]] = raw
        self._config: AppConfig = config
        self.data_dir: Path = config.data_dir
        self.db_path: Path = config.db_path

    @staticmethod
    def _resolve_config_dir(config_dir: str | Path | None) -> Path:
        if config_dir is not None:
            raw_value = str(config_dir)
        else:
            env_value = os.environ.get(ENV_CONFIG_DIR)
            raw_value = env_value if env_value else DEFAULT_CONFIG_DIR
        return Path(raw_value).expanduser().resolve()

    def _read_and_validate_file(self) -> dict[str, dict[str, Any]]:
        try:
            text = self.config_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            raw = _default_raw()
            self._atomic_write_raw(raw)
            return raw
        except OSError as exc:
            raise ConfigValidationError({"config": f"Cannot read config file: {exc}"}) from exc
        try:
            parsed = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigValidationError({"config": f"Invalid TOML in config.toml: {exc}"}) from exc
        if not isinstance(parsed, dict):
            raise ConfigValidationError({"config": "Config root must be a TOML table"})
        # Migrate the single legacy print.template into both section templates.
        print_table = parsed.get("print")
        if isinstance(print_table, dict) and "template" in print_table:
            legacy_template = print_table.pop("template")
            print_table.setdefault("published_template", legacy_template)
            print_table.setdefault("withdrawn_template", legacy_template)
        errors: dict[str, str] = {}
        raw = _default_raw()
        for section, value in parsed.items():
            if section not in _SECTION_FIELDS:
                errors[section] = "Unknown section"
                continue
            if not isinstance(value, dict):
                errors[section] = "Section must be a TOML table"
                continue
            allowed = _SECTION_FIELDS[section]
            for field, field_value in value.items():
                if field not in allowed:
                    errors[f"{section}.{field}"] = "Unknown field"
                else:
                    raw[section][field] = field_value
        _validate_raw(raw, errors)
        if errors:
            raise ConfigValidationError(errors)
        return raw

    def _atomic_write_raw(self, raw: Mapping[str, Mapping[str, Any]]) -> None:
        text = tomli_w.dumps(dict(raw))
        self.config_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=self.config_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.config_file)
            try:
                dir_fd = os.open(self.config_dir, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _ensure_data_dirs(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        for name in (
            PUBLISHED_DIR_NAME,
            ARCHIVED_DIR_NAME,
            TMP_DIR_NAME,
            LOGS_DIR_NAME,
            COVERS_DIR_NAME,
        ):
            (data_dir / name).mkdir(parents=True, exist_ok=True)

    def _build_config(self, raw: Mapping[str, Mapping[str, Any]]) -> AppConfig:
        raw_data_dir = raw["storage"]["data_dir"]
        try:
            expanded = Path(str(raw_data_dir)).expanduser()
        except (RuntimeError, OSError) as exc:
            raise ConfigValidationError(
                {"storage.data_dir": f"Cannot resolve data_dir: {exc}"}
            ) from exc
        if not expanded.is_absolute():
            expanded = self.config_dir / expanded
        data_dir = expanded.resolve()
        try:
            self._ensure_data_dirs(data_dir)
        except OSError as exc:
            raise ConfigValidationError(
                {"storage.data_dir": f"Cannot create data directory: {exc}"}
            ) from exc
        server_raw = raw["server"]
        transcode_raw = raw["transcode"]
        return AppConfig(
            config_dir=self.config_dir,
            config_file=self.config_file,
            data_dir=data_dir,
            storage=StorageConfig(data_dir=str(raw_data_dir)),
            server=ServerConfig(
                listen_host=server_raw["listen_host"],
                listen_port=server_raw["listen_port"],
                public_ip=server_raw["public_ip"],
            ),
            retention=RetentionConfig(days=raw["retention"]["days"]),
            source_check=SourceCheckConfig(
                interval_seconds=raw["source_check"]["interval_seconds"]
            ),
            transcode=TranscodeConfig(
                format=transcode_raw["format"],
                mp3_bitrate_kbps=transcode_raw["mp3_bitrate_kbps"],
                flac_sample_rate_hz=transcode_raw["flac_sample_rate_hz"],
                flac_bits_per_sample=transcode_raw["flac_bits_per_sample"],
            ),
            print=PrintConfig(
                published_template=raw["print"]["published_template"],
                withdrawn_template=raw["print"]["withdrawn_template"],
            ),
            ui=UiConfig(
                language=raw["ui"]["language"],
                theme=raw["ui"]["theme"],
            ),
        )

    def get(self) -> AppConfig:
        with self._lock:
            return self._config

    def reload(self) -> AppConfig:
        with self._lock:
            raw = self._read_and_validate_file()
            config = self._build_config(raw)
            self._raw = raw
            self._config = config
            self.data_dir = config.data_dir
            self.db_path = config.db_path
            return config

    def apply_settings(self, payload: dict) -> AppConfig:
        with self._lock:
            if not isinstance(payload, Mapping):
                raise ConfigValidationError({"settings": "Settings payload must be an object"})
            errors: dict[str, str] = {}
            new_raw = copy.deepcopy(self._raw)
            for section, section_values in payload.items():
                if section == "storage":
                    errors["storage"] = (
                        "Storage settings cannot be changed via the settings API; "
                        "edit config.toml and restart the application."
                    )
                    continue
                if section not in _SECTION_FIELDS:
                    errors[section] = "Unknown section"
                    continue
                if not isinstance(section_values, Mapping):
                    errors[section] = "Section must be an object"
                    continue
                allowed = _SECTION_FIELDS[section]
                for field, field_value in section_values.items():
                    if field not in allowed:
                        errors[f"{section}.{field}"] = "Unknown field"
                        continue
                    new_raw[section][field] = field_value
            _validate_raw(new_raw, errors)
            if errors:
                raise ConfigValidationError(errors)
            if not payload:
                return self._config
            config = self._build_config(new_raw)
            self._atomic_write_raw(new_raw)
            self._raw = new_raw
            self._config = config
            self.data_dir = config.data_dir
            self.db_path = config.db_path
            return config

    def restart_required(self, bound_host: str, bound_port: int) -> bool:
        with self._lock:
            server = self._config.server
            return server.listen_host != bound_host or server.listen_port != bound_port
