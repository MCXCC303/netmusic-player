"""SQLite database wrapper with WAL, busy timeout and per-call connections."""

from __future__ import annotations

import secrets
import sqlite3
import threading
from pathlib import Path

from .timeutil import utc_now_iso

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_path TEXT NOT NULL,
    source_sha256 TEXT NOT NULL UNIQUE,
    source_size INTEGER,
    source_mtime REAL,
    source_ext TEXT,
    source_format TEXT,
    source_codec TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'unpublished' CHECK(status IN ('unpublished','published','withdrawn')),
    source_invalid INTEGER NOT NULL DEFAULT 0,
    published_sha256 TEXT,
    short_hash TEXT UNIQUE,
    published_ext TEXT,
    duration_seconds INTEGER,
    cover_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    published_at TEXT,
    withdrawn_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tracks_status ON tracks(status);
CREATE INDEX IF NOT EXISTS idx_tracks_source_path ON tracks(source_path);
CREATE TABLE IF NOT EXISTS auth (
    id INTEGER PRIMARY KEY CHECK(id=1),
    password_hash TEXT,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    remember INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_BUSY_TIMEOUT_MS = 30000
_CONNECT_TIMEOUT_SECONDS = 30.0


class Database:
    """Thread-safe SQLite access: every call opens its own connection."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._connections: set[sqlite3.Connection] = set()
        self._initialized = False

    def initialize(self) -> None:
        """Create parent directory, tables, indexes, WAL mode and auth row."""
        with self._lock:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self.get_connection()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.executescript(_SCHEMA)
            conn.execute(
                "INSERT OR IGNORE INTO auth (id, password_hash, failed_attempts, locked_until, updated_at) "
                "VALUES (1, NULL, 0, NULL, ?)",
                (utc_now_iso(),),
            )
            conn.commit()
        finally:
            conn.close()
        with self._lock:
            self._initialized = True

    def get_connection(self) -> sqlite3.Connection:
        """Open a new connection with `row_factory=sqlite3.Row` and busy timeout."""
        owner = self

        class _TrackedConnection(sqlite3.Connection):
            def __init__(self, *args, **kwargs) -> None:
                super().__init__(*args, **kwargs)
                self._owner = owner

            def close(self) -> None:
                try:
                    super().close()
                finally:
                    owner._forget_connection(self)

        conn = sqlite3.connect(
            str(self.db_path),
            timeout=_CONNECT_TIMEOUT_SECONDS,
            factory=_TrackedConnection,
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
            conn.execute("PRAGMA foreign_keys = ON")
        except sqlite3.Error:
            self._forget_connection(conn)
            try:
                sqlite3.Connection.close(conn)
            except sqlite3.Error:
                pass
            raise
        with self._lock:
            self._connections.add(conn)
        return conn

    def _forget_connection(self, conn: sqlite3.Connection) -> None:
        with self._lock:
            self._connections.discard(conn)

    def close(self) -> None:
        """Close tracked connections and checkpoint the WAL."""
        with self._lock:
            connections = list(self._connections)
            self._connections.clear()
        for conn in connections:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        try:
            conn = self.get_connection()
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    def get_meta(self, key: str) -> str | None:
        conn = self.get_connection()
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return None if row is None else str(row["value"])
        finally:
            conn.close()

    def set_meta(self, key: str, value: str) -> None:
        conn = self.get_connection()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO meta (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
        finally:
            conn.close()

    def get_or_create_secret(self, key: str, byte_len: int = 32) -> str:
        """Return `meta[key]`, generating and persisting a random secret if absent."""
        if byte_len < 1:
            raise ValueError("byte_len must be >= 1")
        conn = self.get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            if row is not None:
                conn.commit()
                return str(row["value"])
            value = secrets.token_hex(byte_len)
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()
            return value
        except BaseException:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()
