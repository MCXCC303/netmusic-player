"""Authentication, session, CSRF, and origin helpers for NetMusic-Player.

Implements Argon2id password hashing, signed session cookies, double-submit
CSRF tokens, login lockout, and session lifecycle against the core Database
and ConfigStore interfaces.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import os
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator
from urllib.parse import urlsplit

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi.responses import JSONResponse
from starlette.requests import Request
from starlette.responses import Response

from . import timeutil
from .config import ConfigStore
from .database import Database
from .logging_setup import log_event

SESSION_COOKIE = "nm_session"
CSRF_COOKIE = "nm_csrf"
CSRF_HEADER = "X-CSRF-Token"

SESSION_TTL_SECONDS = 12 * 60 * 60
REMEMBER_TTL_SECONDS = 30 * 24 * 60 * 60
CSRF_MAX_AGE_SECONDS = 30 * 24 * 60 * 60
LOCKOUT_THRESHOLD = 5
LOCKOUT_SECONDS = 15 * 60
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 1024
SECURE_COOKIES_ENV = "NETMUSIC_PLAYER_SECURE_COOKIES"

_AUTH_LOCK = threading.Lock()


class ApiError(Exception):
    """An error that maps directly to the canonical API error response."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details
        self.headers = headers


@dataclass
class SessionInfo:
    token_hash: str
    created_at: str
    expires_at: str
    remember: bool


@dataclass
class LoginOutcome:
    sid: str
    remember: bool


def secure_cookies_enabled() -> bool:
    value = os.environ.get(SECURE_COOKIES_ENV, "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _package_version() -> str:
    try:
        from . import __version__

        return str(__version__)
    except Exception:
        return "0.1.0"


def _utcnow() -> datetime:
    try:
        now = timeutil.utcnow()
    except Exception:
        now = None
    if isinstance(now, datetime):
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def _to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        aware = dt.replace(tzinfo=timezone.utc)
    else:
        aware = dt.astimezone(timezone.utc)
    for candidate in (aware, aware.replace(tzinfo=None)):
        try:
            rendered = timeutil.iso(candidate)
        except Exception:
            rendered = None
        if isinstance(rendered, str) and rendered.endswith("Z"):
            return rendered
    return aware.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    if not isinstance(value, str):
        return None
    try:
        parsed = timeutil.parse_iso(value)
    except Exception:
        parsed = None
    if parsed is None:
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except Exception:
            return None
    if not isinstance(parsed, datetime):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _now_iso() -> str:
    return _to_iso(_utcnow())


def verify_origin(request: Request) -> bool:
    """Origin, when present, must match the request scheme and Host (host:port)."""
    origin = request.headers.get("origin")
    if origin is None:
        return True
    host = request.headers.get("host", "")
    if not origin or not host:
        return False
    try:
        parsed = urlsplit(origin)
    except Exception:
        return False
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        return False
    if parsed.netloc.lower() != host.strip().lower():
        return False
    try:
        request_scheme = request.url.scheme.lower()
    except Exception:
        request_scheme = ""
    if request_scheme and scheme != request_scheme:
        return False
    return True


def verify_csrf(request: Request) -> bool:
    """Double-submit CSRF check: header token must match the cookie token."""
    cookie_token = request.cookies.get(CSRF_COOKIE)
    header_token = request.headers.get(CSRF_HEADER)
    if not cookie_token or not header_token:
        return False
    try:
        return hmac.compare_digest(
            cookie_token.encode("utf-8"), header_token.encode("utf-8")
        )
    except Exception:
        return False


class AuthManager:
    """Owns password verification, sessions, CSRF cookies, and lockout state."""

    def __init__(self, store: ConfigStore, db: Database) -> None:
        self.store = store
        self.db = db
        self._hasher = PasswordHasher(type=Type.ID)
        secret = db.get_or_create_secret("session_secret")
        if isinstance(secret, str):
            self._secret = secret.encode("utf-8")
        else:
            self._secret = bytes(secret)

    # -- database helpers -------------------------------------------------
    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = self.db.get_connection()
        try:
            yield conn
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @contextmanager
    def _auth_transaction(self, conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.commit()
        except BaseException:
            try:
                conn.rollback()
            except Exception:
                pass
            raise

    @staticmethod
    def _fetch_auth(conn: sqlite3.Connection) -> sqlite3.Row | None:
        cursor = conn.execute(
            "SELECT password_hash, failed_attempts, locked_until, updated_at "
            "FROM auth WHERE id = 1"
        )
        return cursor.fetchone()

    @staticmethod
    def _row_value(row: Any, key: str, default: Any = None) -> Any:
        if row is None:
            return default
        try:
            value = row[key]
        except (KeyError, IndexError, TypeError):
            try:
                value = getattr(row, key)
            except Exception:
                return default
        return default if value is None else value

    # -- password handling ------------------------------------------------
    def validate_password_policy(self, password: Any) -> str:
        if not isinstance(password, str):
            raise ApiError(
                "validation_error",
                "Password must be a string.",
                422,
                details={"errors": {"password": "Input should be a valid string"}},
            )
        if not (PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH):
            raise ApiError(
                "weak_password",
                f"Password must be between {PASSWORD_MIN_LENGTH} and {PASSWORD_MAX_LENGTH} characters.",
                422,
                details={
                    "min_length": PASSWORD_MIN_LENGTH,
                    "max_length": PASSWORD_MAX_LENGTH,
                },
            )
        return password

    def _hash_password(self, password: str) -> str:
        return self._hasher.hash(password)

    def _verify_password(self, password_hash: str | None, password: str) -> bool:
        if not password_hash or not isinstance(password, str):
            return False
        if len(password) > PASSWORD_MAX_LENGTH:
            return False
        try:
            return bool(self._hasher.verify(password_hash, password))
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False
        except Exception:
            return False

    # -- cookies ----------------------------------------------------------
    def _sign(self, sid: str) -> str:
        return hmac.new(self._secret, sid.encode("utf-8"), hashlib.sha256).hexdigest()

    def make_session_cookie_value(self, sid: str) -> str:
        return f"{sid}.{self._sign(sid)}"

    def parse_session_cookie_value(self, value: str | None) -> str | None:
        if not value or not isinstance(value, str):
            return None
        parts = value.split(".")
        if len(parts) != 2:
            return None
        sid, signature = parts
        if not sid or not signature:
            return None
        expected = self._sign(sid)
        if not hmac.compare_digest(signature.encode("utf-8"), expected.encode("utf-8")):
            return None
        return sid

    @staticmethod
    def token_hash_for(sid: str) -> str:
        return hashlib.sha256(sid.encode("utf-8")).hexdigest()

    def _set_session_cookie(self, response: Response, sid: str, remember: bool) -> None:
        max_age = REMEMBER_TTL_SECONDS if remember else SESSION_TTL_SECONDS
        response.set_cookie(
            SESSION_COOKIE,
            self.make_session_cookie_value(sid),
            max_age=max_age,
            httponly=True,
            samesite="lax",
            path="/",
            secure=secure_cookies_enabled(),
        )

    def _set_csrf_cookie(self, response: Response, token: str) -> None:
        response.set_cookie(
            CSRF_COOKIE,
            token,
            max_age=CSRF_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            path="/",
            secure=secure_cookies_enabled(),
        )

    def clear_session_cookie(self, response: Response) -> None:
        parts = [
            f"{SESSION_COOKIE}=",
            "Max-Age=0",
            "Expires=Thu, 01 Jan 1970 00:00:00 GMT",
            "Path=/",
            "SameSite=lax",
            "HttpOnly",
        ]
        if secure_cookies_enabled():
            parts.append("Secure")
        response.headers.append("set-cookie", "; ".join(parts))

    def _csrf_token_for(self, request: Request) -> str:
        existing = request.cookies.get(CSRF_COOKIE)
        if existing and isinstance(existing, str) and existing.strip():
            return existing
        return secrets.token_urlsafe(32)

    # -- state ------------------------------------------------------------
    def is_initialized(self) -> bool:
        with self._connection() as conn:
            row = self._fetch_auth(conn)
        return bool(self._row_value(row, "password_hash"))

    def _ui_config(self) -> dict[str, str]:
        try:
            ui = self.store.get().ui
            return {"language": str(ui.language), "theme": str(ui.theme)}
        except Exception:
            return {"language": "zh-CN", "theme": "system"}

    def session_payload(self, *, authenticated: bool, csrf_token: str) -> dict[str, Any]:
        initialized = self.is_initialized() or bool(authenticated)
        return {
            "initialized": bool(initialized),
            "authenticated": bool(authenticated),
            "csrf_token": csrf_token,
            "ui": self._ui_config(),
            "version": _package_version(),
        }

    def build_session_response(
        self,
        request: Request,
        *,
        authenticated: bool,
        sid: str | None = None,
        remember: bool = False,
        clear_session: bool = False,
    ) -> JSONResponse:
        token = self._csrf_token_for(request)
        payload = self.session_payload(authenticated=authenticated, csrf_token=token)
        response = JSONResponse(payload)
        if clear_session:
            self.clear_session_cookie(response)
        elif sid is not None:
            self._set_session_cookie(response, sid, remember)
        self._set_csrf_cookie(response, token)
        return response

    # -- sessions ---------------------------------------------------------
    def _insert_session(self, conn: sqlite3.Connection, remember: bool) -> tuple[str, SessionInfo]:
        sid = secrets.token_urlsafe(32)
        token_hash = self.token_hash_for(sid)
        now = _utcnow()
        now_iso = _to_iso(now)
        ttl = REMEMBER_TTL_SECONDS if remember else SESSION_TTL_SECONDS
        expires_iso = _to_iso(now + timedelta(seconds=ttl))
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_iso,))
        conn.execute(
            "INSERT INTO sessions (token_hash, created_at, expires_at, remember) "
            "VALUES (?, ?, ?, ?)",
            (token_hash, now_iso, expires_iso, 1 if remember else 0),
        )
        info = SessionInfo(
            token_hash=token_hash,
            created_at=now_iso,
            expires_at=expires_iso,
            remember=bool(remember),
        )
        return sid, info

    def authenticate(self, request: Request) -> SessionInfo | None:
        sid = self.parse_session_cookie_value(request.cookies.get(SESSION_COOKIE))
        if not sid:
            return None
        token_hash = self.token_hash_for(sid)
        now = _utcnow()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT token_hash, created_at, expires_at, remember "
                "FROM sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            expires_at = _parse_iso(self._row_value(row, "expires_at"))
            if expires_at is None or expires_at <= now:
                conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (_to_iso(now),))
                conn.commit()
                return None
            return SessionInfo(
                token_hash=self._row_value(row, "token_hash", token_hash),
                created_at=str(self._row_value(row, "created_at", "")),
                expires_at=str(self._row_value(row, "expires_at", "")),
                remember=bool(self._row_value(row, "remember", 0)),
            )

    # -- auth flows -------------------------------------------------------
    def setup_password(self, password: Any) -> LoginOutcome:
        with _AUTH_LOCK:
            if self.is_initialized():
                raise ApiError(
                    "already_initialized",
                    "Administrator password has already been set up.",
                    409,
                )
            password = self.validate_password_policy(password)
            password_hash = self._hash_password(password)
            now_iso = _now_iso()
            with self._connection() as conn:
                with self._auth_transaction(conn):
                    row = self._fetch_auth(conn)
                    if row is None:
                        conn.execute(
                            "INSERT INTO auth (id, password_hash, failed_attempts, locked_until, updated_at) "
                            "VALUES (1, ?, 0, NULL, ?)",
                            (password_hash, now_iso),
                        )
                    else:
                        if self._row_value(row, "password_hash"):
                            raise ApiError(
                                "already_initialized",
                                "Administrator password has already been set up.",
                                409,
                            )
                        cursor = conn.execute(
                            "UPDATE auth SET password_hash = ?, failed_attempts = 0, "
                            "locked_until = NULL, updated_at = ? "
                            "WHERE id = 1 AND (password_hash IS NULL OR password_hash = '')",
                            (password_hash, now_iso),
                        )
                        if cursor.rowcount != 1:
                            raise ApiError(
                                "already_initialized",
                                "Administrator password has already been set up.",
                                409,
                            )
                    sid, _info = self._insert_session(conn, remember=False)
            log_event("setup_password")
            log_event("login", method="setup", remember=False)
            return LoginOutcome(sid=sid, remember=False)

    def login(self, password: Any, remember: bool = False) -> LoginOutcome:
        if not isinstance(password, str):
            raise ApiError(
                "validation_error",
                "Password must be a string.",
                422,
                details={"password": "Input should be a valid string"},
            )
        if len(password) > PASSWORD_MAX_LENGTH:
            raise ApiError(
                "validation_error",
                "Password is too long.",
                422,
                details={
                    "password": f"Password must be at most {PASSWORD_MAX_LENGTH} characters."
                },
            )
        remember = bool(remember)
        with _AUTH_LOCK:
            with self._connection() as conn:
                row = self._fetch_auth(conn)
                if row is None or not self._row_value(row, "password_hash"):
                    raise ApiError(
                        "not_initialized",
                        "Administrator password has not been set up yet.",
                        409,
                    )
                now = _utcnow()
                locked_raw = self._row_value(row, "locked_until")
                locked_until = _parse_iso(locked_raw) if locked_raw else None
                if locked_until is not None and locked_until > now:
                    retry_after = max(1, int(math.ceil((locked_until - now).total_seconds())))
                    raise ApiError(
                        "login_locked",
                        "Too many failed login attempts. Try again later.",
                        429,
                        details={
                            "locked_until": _to_iso(locked_until),
                            "retry_after_seconds": retry_after,
                        },
                    )
                verified_hash = self._row_value(row, "password_hash")
            verified = self._verify_password(verified_hash, password)
            now = _utcnow()
            now_iso = _to_iso(now)
            success = False
            sid: str | None = None
            outcome_error: ApiError | None = None
            failure_log: dict[str, Any] = {}
            with self._connection() as conn:
                with self._auth_transaction(conn):
                    row = self._fetch_auth(conn)
                    current_hash = self._row_value(row, "password_hash")
                    locked_raw = self._row_value(row, "locked_until")
                    current_locked = _parse_iso(locked_raw) if locked_raw else None
                    if current_locked is not None and current_locked > now:
                        retry_after = max(
                            1, int(math.ceil((current_locked - now).total_seconds()))
                        )
                        raise ApiError(
                            "login_locked",
                            "Too many failed login attempts. Try again later.",
                            429,
                            details={
                                "locked_until": _to_iso(current_locked),
                                "retry_after_seconds": retry_after,
                            },
                        )
                    if not current_hash or current_hash != verified_hash:
                        raise ApiError(
                            "invalid_credentials",
                            "Incorrect password.",
                            401,
                            details={"remaining_attempts": LOCKOUT_THRESHOLD},
                        )
                    if verified:
                        cursor = conn.execute(
                            "UPDATE auth SET failed_attempts = 0, locked_until = NULL, updated_at = ? "
                            "WHERE id = 1 AND password_hash = ?",
                            (now_iso, verified_hash),
                        )
                        if cursor.rowcount != 1:
                            raise ApiError(
                                "invalid_credentials",
                                "Incorrect password.",
                                401,
                                details={"remaining_attempts": LOCKOUT_THRESHOLD},
                            )
                        sid, _info = self._insert_session(conn, remember=remember)
                        success = True
                    else:
                        failed_attempts = int(self._row_value(row, "failed_attempts", 0) or 0)
                        if current_locked is not None and current_locked <= now:
                            failed_attempts = 0
                        failed = failed_attempts + 1
                        if failed >= LOCKOUT_THRESHOLD:
                            locked_dt = now + timedelta(seconds=LOCKOUT_SECONDS)
                            locked_iso = _to_iso(locked_dt)
                            retry_after = max(
                                1, int(math.ceil((locked_dt - now).total_seconds()))
                            )
                            conn.execute(
                                "UPDATE auth SET failed_attempts = ?, locked_until = ?, updated_at = ? WHERE id = 1",
                                (LOCKOUT_THRESHOLD, locked_iso, now_iso),
                            )
                            outcome_error = ApiError(
                                "login_locked",
                                "Too many failed login attempts. Try again later.",
                                429,
                                details={
                                    "locked_until": locked_iso,
                                    "retry_after_seconds": retry_after,
                                },
                            )
                            failure_log = {
                                "reason": "locked",
                                "failed_attempts": LOCKOUT_THRESHOLD,
                                "locked_until": locked_iso,
                            }
                        else:
                            conn.execute(
                                "UPDATE auth SET failed_attempts = ?, locked_until = NULL, updated_at = ? WHERE id = 1",
                                (failed, now_iso),
                            )
                            remaining = max(0, LOCKOUT_THRESHOLD - failed)
                            outcome_error = ApiError(
                                "invalid_credentials",
                                "Incorrect password.",
                                401,
                                details={"remaining_attempts": remaining},
                            )
                            failure_log = {
                                "reason": "invalid_password",
                                "failed_attempts": failed,
                                "remaining_attempts": remaining,
                            }
            if success and sid is not None:
                log_event("login", method="password", remember=remember)
                return LoginOutcome(sid=sid, remember=remember)
            if outcome_error is not None:
                log_event("login_failed", **failure_log)
                raise outcome_error
            raise ApiError("invalid_credentials", "Incorrect password.", 401)

    def logout(self, request: Request) -> None:
        sid = self.parse_session_cookie_value(request.cookies.get(SESSION_COOKIE))
        if not sid:
            return
        token_hash = self.token_hash_for(sid)
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM sessions WHERE token_hash = ?", (token_hash,)
            )
            conn.commit()
            deleted = cursor.rowcount
        if deleted:
            log_event("logout")

    def change_password(
        self,
        request: Request,
        session: SessionInfo,
        current_password: Any,
        new_password: Any,
    ) -> LoginOutcome:
        if not isinstance(current_password, str):
            raise ApiError(
                "invalid_current_password", "Current password is incorrect.", 400
            )
        if len(current_password) > PASSWORD_MAX_LENGTH:
            raise ApiError(
                "invalid_current_password", "Current password is incorrect.", 400
            )
        remember = bool(session.remember)
        with _AUTH_LOCK:
            with self._connection() as conn:
                row = self._fetch_auth(conn)
                password_hash = self._row_value(row, "password_hash")
            if not self._verify_password(password_hash, current_password):
                raise ApiError(
                    "invalid_current_password", "Current password is incorrect.", 400
                )
            new_password = self.validate_password_policy(new_password)
            new_hash = self._hash_password(new_password)
            now_iso = _now_iso()
            with self._connection() as conn:
                with self._auth_transaction(conn):
                    row = self._fetch_auth(conn)
                    stored_hash = self._row_value(row, "password_hash")
                    if not stored_hash or stored_hash != password_hash:
                        raise ApiError(
                            "invalid_current_password",
                            "Current password is incorrect.",
                            400,
                        )
                    cursor = conn.execute(
                        "UPDATE auth SET password_hash = ?, failed_attempts = 0, "
                        "locked_until = NULL, updated_at = ? "
                        "WHERE id = 1 AND password_hash = ?",
                        (new_hash, now_iso, stored_hash),
                    )
                    if cursor.rowcount != 1:
                        raise ApiError(
                            "invalid_current_password",
                            "Current password is incorrect.",
                            400,
                        )
                    conn.execute("DELETE FROM sessions")
                    sid, _info = self._insert_session(conn, remember=remember)
            log_event("password_changed")
            return LoginOutcome(sid=sid, remember=remember)
