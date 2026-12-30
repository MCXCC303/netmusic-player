"""Database layer tests (contract section 3.1)."""

from __future__ import annotations

import hashlib
import sqlite3

import pytest


def test_initialize_creates_schema_wal_and_auth_row(test_root):
    from netmusic_player.database import Database

    db_path = test_root / "db" / "data.sqlite3"
    db_path.parent.mkdir(parents=True)
    db = Database(db_path)
    db.initialize()
    db.initialize()  # idempotent
    conn = db.get_connection()
    try:
        assert isinstance(conn, sqlite3.Connection)
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {"tracks", "auth", "sessions", "meta"} <= tables
        indexes = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        assert {"idx_tracks_status", "idx_tracks_source_path"} <= indexes
        columns = [row["name"] for row in conn.execute("PRAGMA table_info(tracks)").fetchall()]
        for column in (
            "id",
            "source_path",
            "source_sha256",
            "source_size",
            "source_mtime",
            "source_ext",
            "source_format",
            "source_codec",
            "metadata_json",
            "status",
            "source_invalid",
            "published_sha256",
            "short_hash",
            "published_ext",
            "duration_seconds",
            "cover_path",
            "created_at",
            "updated_at",
            "published_at",
            "withdrawn_at",
        ):
            assert column in columns, column
        row = conn.execute("SELECT * FROM auth WHERE id=1").fetchone()
        assert row is not None
        assert row["password_hash"] is None
        assert row["failed_attempts"] == 0
        assert row["locked_until"] is None
        assert isinstance(row["updated_at"], str)
        assert conn.row_factory is sqlite3.Row
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(journal).lower() == "wal"
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        assert int(timeout) > 0
    finally:
        conn.close()
        db.close()


def test_meta_get_set_and_secrets(test_root):
    from netmusic_player.database import Database

    db = Database(test_root / "meta.sqlite3")
    db.initialize()
    try:
        assert db.get_meta("missing") is None
        db.set_meta("alpha", "beta")
        assert db.get_meta("alpha") == "beta"
        db.set_meta("alpha", "gamma")
        assert db.get_meta("alpha") == "gamma"

        secret1 = db.get_or_create_secret("session_secret")
        assert isinstance(secret1, str) and secret1
        secret2 = db.get_or_create_secret("session_secret")
        assert secret2 == secret1
        other = db.get_or_create_secret("other_secret", byte_len=16)
        assert other != secret1
        assert db.get_or_create_secret("other_secret", byte_len=16) == other
        assert len(other) < len(secret1)
        # persisted across instances
        db2 = Database(test_root / "meta.sqlite3")
        db2.initialize()
        try:
            assert db2.get_or_create_secret("session_secret") == secret1
            assert db2.get_meta("alpha") == "gamma"
        finally:
            db2.close()
    finally:
        db.close()


def test_track_constraints(test_root):
    from netmusic_player.database import Database

    db = Database(test_root / "constraints.sqlite3")
    db.initialize()
    conn = db.get_connection()
    try:
        insert = (
            "INSERT INTO tracks(source_path, source_sha256, metadata_json, status, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?)"
        )
        conn.execute(
            insert,
            ("/a.mp3", "hash-a", "{}", "unpublished", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                insert,
                ("/a.mp3", "hash-a", "{}", "unpublished", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                insert,
                ("/b.mp3", "hash-b", "{}", "bogus", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
            )
        conn.execute(
            "UPDATE tracks SET short_hash='0123456789abcdef' WHERE source_sha256='hash-a'"
        )
        conn.execute(
            insert,
            ("/b.mp3", "hash-b", "{}", "unpublished", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE tracks SET short_hash='0123456789abcdef' WHERE source_sha256='hash-b'"
            )
        conn.commit()
    finally:
        conn.close()
        db.close()


def test_close_and_default_paths(tmp_path):
    from netmusic_player.database import Database

    db = Database(tmp_path / "x.sqlite3")
    assert db.db_path == tmp_path / "x.sqlite3"
    db.initialize()
    db.close()
