"""FastAPI application for NetMusic-Player.

Wires the core services (ConfigStore, Database, Library, Scheduler) through the
lifespan, exposes the authenticated JSON API and the public /s/ audio service,
and serves the built admin SPA from netmusic_player/static/admin.
"""
from __future__ import annotations

import mimetypes
import os
import re
import stat as stat_module
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Body, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match

from .config import ConfigStore, ConfigValidationError
from .constants import AUDIO_SCAN_EXTS
from .database import Database
from .library import Library, LibraryError
from .logging_setup import configure_logging, get_ops_logger, log_event
from .media import content_type_for_ext, stream_file_response
from .scheduler import Scheduler
from .security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    ApiError,
    AuthManager,
    secure_cookies_enabled,
    verify_csrf,
    verify_origin,
)

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}

PUBLIC_API_PATHS = frozenset(
    {
        "/api/health",
        "/api/auth/session",
        "/api/auth/setup",
        "/api/auth/login",
    }
)
OPTIONAL_AUTH_API_PATHS = frozenset({"/api/auth/logout"})

_STATIC_DIR = Path(__file__).resolve().parent / "static" / "admin"
_SHORT_HASH_RE = re.compile(r"^[0-9a-f]{16}$")
_AUDIO_EXTS = {
    str(ext).strip().lower().lstrip(".") for ext in AUDIO_SCAN_EXTS if str(ext).strip()
}

_STATIC_MEDIA_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".txt": "text/plain; charset=utf-8",
    ".map": "application/json",
    ".wasm": "application/wasm",
    ".webmanifest": "application/manifest+json",
}


def _version() -> str:
    try:
        from . import __version__

        return str(__version__)
    except Exception:
        return "0.1.0"


def error_body(
    code: str, message: str, details: Any | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return {"error": error}


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: Any | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    merged_headers = dict(SECURITY_HEADERS)
    if headers:
        for key, value in headers.items():
            merged_headers[key] = value
    return JSONResponse(
        status_code=status_code,
        content=error_body(code, message, details),
        headers=merged_headers,
    )


def _validation_details(exc: RequestValidationError) -> dict[str, Any]:
    errors: dict[str, str] = {}
    try:
        raw_errors = exc.errors()
    except Exception:
        raw_errors = []
    for err in raw_errors:
        if not isinstance(err, dict):
            continue
        loc = list(err.get("loc", []) or [])
        if loc and loc[0] in ("body", "query", "path", "header", "cookie") and len(loc) > 1:
            loc = loc[1:]
        elif loc and loc[0] in ("body", "query", "path", "header", "cookie"):
            loc = []
        parts = [str(part) for part in loc]
        key = ".".join(parts) if parts else "body"
        if key.isdigit():
            key = "body"
        message = str(err.get("msg", "Invalid value"))
        if key in errors:
            errors[key] = f"{errors[key]}; {message}"
        else:
            errors[key] = message
    return errors


def _route_method_not_allowed(scope: dict[str, Any], app: Any) -> bool:
    """True when a route matches the path but not the request method."""
    router = getattr(app, "router", None)
    routes = getattr(router, "routes", None)
    if not routes:
        return False
    saw_partial = False
    for route in routes:
        try:
            match, _child_scope = route.matches(scope)
        except Exception:
            continue
        if match is Match.FULL:
            return False
        if match is Match.PARTIAL:
            saw_partial = True
    return saw_partial


class SecurityMiddleware:
    """Pure ASGI middleware: security headers, /s/ method gate, origin, CSRF, auth."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = MutableHeaders(scope=message)
                for key, value in SECURITY_HEADERS.items():
                    if key.lower() not in headers:
                        headers[key] = value
            await send(message)

        path = str(scope.get("path", ""))
        method = str(scope.get("method", "GET")).upper()

        if path == "/s" or path.startswith("/s/"):
            if method not in ("GET", "HEAD"):
                response = Response(
                    status_code=405,
                    headers={"Allow": "GET, HEAD", "Cache-Control": "no-store"},
                )
                await response(scope, receive, send_with_headers)
                return
        elif path == "/api" or path.startswith("/api/"):
            request = Request(scope, receive)
            normalized = path.rstrip("/") or "/"
            if method not in ("GET", "HEAD"):
                if _route_method_not_allowed(scope, scope.get("app")):
                    await self.app(scope, receive, send_with_headers)
                    return
                if not verify_origin(request):
                    response = error_response(
                        403,
                        "invalid_origin",
                        "Origin does not match the request host.",
                    )
                    await response(scope, receive, send_with_headers)
                    return
                anonymous_logout = (
                    normalized == "/api/auth/logout"
                    and SESSION_COOKIE not in request.cookies
                )
                if not anonymous_logout and not verify_csrf(request):
                    response = error_response(
                        403,
                        "csrf_failed",
                        "CSRF token is missing or invalid.",
                    )
                    await response(scope, receive, send_with_headers)
                    return
            if (
                normalized not in PUBLIC_API_PATHS
                and normalized not in OPTIONAL_AUTH_API_PATHS
            ):
                fastapi_app = scope.get("app")
                state = getattr(fastapi_app, "state", None)
                auth = getattr(state, "auth", None)
                session = auth.authenticate(request) if auth is not None else None
                if session is None:
                    response = error_response(
                        401, "unauthenticated", "Authentication required."
                    )
                    if auth is not None and SESSION_COOKIE in request.cookies:
                        auth.clear_session_cookie(response)
                    await response(scope, receive, send_with_headers)
                    return

        await self.app(scope, receive, send_with_headers)


class SetupBody(BaseModel):
    password: str


class LoginBody(BaseModel):
    password: str
    remember: bool = False


class PasswordBody(BaseModel):
    current_password: str
    new_password: str


class PathBody(BaseModel):
    path: str


class StrictTrackIdsBody(BaseModel):
    @field_validator("track_ids", mode="before", check_fields=False)
    @classmethod
    def _strict_track_ids(cls, value: Any) -> Any:
        if isinstance(value, list):
            for item in value:
                if isinstance(item, bool) or not isinstance(item, int):
                    raise ValueError("Input should be a valid list of integers")
        return value


class PrintBody(StrictTrackIdsBody):
    track_ids: list[int]


class TranscodeOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["mp3", "flac"] | None = None
    mp3_bitrate_kbps: int | None = Field(default=None, ge=32, le=320)
    flac_sample_rate_hz: int | None = Field(default=None, ge=8000, le=192000)
    flac_bits_per_sample: Literal[16, 24] | None = None

    @field_validator(
        "format",
        "mp3_bitrate_kbps",
        "flac_sample_rate_hz",
        "flac_bits_per_sample",
        mode="before",
    )
    @classmethod
    def _strict_field_types(cls, value: Any, info: Any) -> Any:
        if value is None:
            return value
        if info.field_name == "format":
            if not isinstance(value, str):
                raise ValueError("Input should be a valid string")
            return value
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("Input should be a valid integer")
        return value


class PublishJobBody(StrictTrackIdsBody):
    model_config = ConfigDict(extra="forbid")

    track_ids: list[int]
    transcode: TranscodeOverride | None = None


def _setting_changes(
    old: dict[str, Any], new: dict[str, Any], prefix: str = ""
) -> list[str]:
    changes: list[str] = []
    for key in sorted(set(old) | set(new)):
        path = f"{prefix}{key}"
        if key not in old or key not in new:
            changes.append(path)
            continue
        old_value = old[key]
        new_value = new[key]
        if isinstance(old_value, dict) and isinstance(new_value, dict):
            changes.extend(_setting_changes(old_value, new_value, path + "."))
        elif old_value != new_value:
            changes.append(path)
    return changes


def _settings_payload(request: Request) -> dict[str, Any]:
    state = request.app.state
    store: ConfigStore = state.store
    cfg = store.get()
    bound_host = getattr(state, "bound_host", cfg.server.listen_host)
    bound_port = getattr(state, "bound_port", cfg.server.listen_port)
    try:
        restart_required = bool(store.restart_required(bound_host, bound_port))
    except Exception:
        restart_required = bool(
            cfg.server.listen_host != bound_host or cfg.server.listen_port != bound_port
        )
    try:
        db_path = str(store.db_path)
    except Exception:
        db_path = str(cfg.data_dir / "data.sqlite3")
    runtime = {
        "config_dir": str(cfg.config_dir),
        "config_file": str(cfg.config_file),
        "data_dir": str(cfg.data_dir),
        "db_path": db_path,
        "listen_host": bound_host,
        "listen_port": bound_port,
        "public_base_url": cfg.public_base_url,
        "restart_required": restart_required,
    }
    return {"config": cfg.to_dict(), "runtime": runtime}


def _is_valid_short_hash(value: str) -> bool:
    return bool(_SHORT_HASH_RE.fullmatch(value or ""))


def _guess_static_media_type(name: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix in _STATIC_MEDIA_TYPES:
        return _STATIC_MEDIA_TYPES[suffix]
    guessed, _encoding = mimetypes.guess_type(name)
    return guessed or "application/octet-stream"


def _static_cache_control(rel: str) -> str:
    if rel.startswith("assets/"):
        return "public, max-age=31536000, immutable"
    return "no-cache"


def _static_file_response(path: Path, rel: str, method: str) -> Response:
    cache_control = _static_cache_control(rel)
    media_type = _guess_static_media_type(path.name)
    try:
        size = path.stat().st_size
        data = path.read_bytes() if method != "HEAD" else b""
    except OSError:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    if method == "HEAD":
        return Response(
            content=b"",
            status_code=200,
            media_type=media_type,
            headers={
                "Content-Length": str(size),
                "Cache-Control": cache_control,
            },
        )
    return Response(
        content=data,
        status_code=200,
        media_type=media_type,
        headers={"Cache-Control": cache_control},
    )


def _serve_admin(rel: str, method: str) -> Response:
    static_root = _STATIC_DIR.resolve()
    if "\x00" in rel:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    try:
        candidate = (static_root / rel).resolve()
    except (OSError, RuntimeError):
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    if candidate != static_root and static_root not in candidate.parents:
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    if candidate.is_file():
        return _static_file_response(candidate, rel, method)
    if rel and candidate.is_dir():
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    if rel and (Path(rel).suffix or rel.startswith("assets/")):
        return Response(status_code=404, headers={"Cache-Control": "no-cache"})
    index = static_root / "index.html"
    if not index.is_file():
        message = "Admin UI is not built. Build the frontend into netmusic_player/static/admin."
        if method == "HEAD":
            return Response(
                status_code=503,
                media_type="text/plain",
                headers={"Content-Length": str(len(message.encode("utf-8")))},
            )
        return Response(status_code=503, content=message, media_type="text/plain")
    return _static_file_response(index, "index.html", method)


def create_app(config_dir: str | Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = ConfigStore(config_dir)
        configure_logging(store.data_dir)
        db = Database(store.db_path)
        db.initialize()
        library = Library(store, db)
        scheduler: Scheduler | None = None
        started = False
        try:
            library.startup()
            scheduler = Scheduler(library, store)
            scheduler.start()
            cfg = store.get()
            app.state.store = store
            app.state.db = db
            app.state.library = library
            app.state.scheduler = scheduler
            app.state.auth = AuthManager(store, db)
            app.state.bound_host = cfg.server.listen_host
            app.state.bound_port = cfg.server.listen_port
            started = True
            log_event(
                "app_start",
                listen_host=cfg.server.listen_host,
                listen_port=cfg.server.listen_port,
                version=_version(),
            )
            yield
        finally:
            if scheduler is not None:
                try:
                    scheduler.stop()
                except Exception:
                    try:
                        get_ops_logger().exception("Failed to stop scheduler")
                    except Exception:
                        pass
            try:
                library.shutdown()
            except Exception:
                try:
                    get_ops_logger().exception("Failed to shut down library")
                except Exception:
                    pass
            try:
                db.close()
            except Exception:
                pass
            if started:
                try:
                    log_event("app_stop")
                except Exception:
                    pass

    app = FastAPI(
        title="NetMusic-Player",
        version=_version(),
        lifespan=lifespan,
    )
    app.add_middleware(SecurityMiddleware)

    # -- exception handlers ------------------------------------------------
    @app.exception_handler(LibraryError)
    async def _library_error_handler(request: Request, exc: LibraryError):
        return error_response(
            int(getattr(exc, "status_code", 400)),
            str(getattr(exc, "code", "error")),
            str(getattr(exc, "message", "Request failed.")),
            details=getattr(exc, "details", None),
        )

    @app.exception_handler(ApiError)
    async def _api_error_handler(request: Request, exc: ApiError):
        return error_response(
            exc.status_code,
            exc.code,
            exc.message,
            details=exc.details,
            headers=exc.headers,
        )

    @app.exception_handler(ConfigValidationError)
    async def _config_validation_handler(request: Request, exc: ConfigValidationError):
        errors = dict(getattr(exc, "errors", {}) or {})
        return error_response(
            422,
            "validation_error",
            "Configuration validation failed.",
            details=errors,
        )

    @app.exception_handler(RequestValidationError)
    async def _request_validation_handler(request: Request, exc: RequestValidationError):
        errors = _validation_details(exc)
        return error_response(
            422,
            "validation_error",
            "Request validation failed.",
            details=errors or None,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
        status_code = int(exc.status_code)
        if status_code == 404:
            code, message = "not_found", "Resource not found."
        elif status_code == 405:
            code, message = "method_not_allowed", "Method not allowed."
        elif status_code == 401:
            code, message = "unauthenticated", "Authentication required."
        elif status_code == 403:
            code, message = "forbidden", "Forbidden."
        else:
            code = "http_error"
            message = str(exc.detail) if exc.detail else "Request failed."
        headers = dict(exc.headers) if exc.headers else None
        return error_response(status_code, code, message, headers=headers)

    @app.exception_handler(Exception)
    async def _unexpected_error_handler(request: Request, exc: Exception):
        try:
            get_ops_logger().exception(
                "Unhandled error on %s %s", request.method, request.url.path
            )
        except Exception:
            pass
        return error_response(500, "internal_error", "Internal server error.")

    # -- health ------------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    # -- auth --------------------------------------------------------------
    @app.get("/api/auth/session")
    def auth_session(request: Request):
        auth: AuthManager = request.app.state.auth
        session = auth.authenticate(request)
        clear_session = session is None and SESSION_COOKIE in request.cookies
        return auth.build_session_response(
            request,
            authenticated=session is not None,
            clear_session=clear_session,
        )

    @app.post("/api/auth/setup")
    def auth_setup(request: Request, body: SetupBody):
        auth: AuthManager = request.app.state.auth
        outcome = auth.setup_password(body.password)
        return auth.build_session_response(
            request,
            authenticated=True,
            sid=outcome.sid,
            remember=outcome.remember,
        )

    @app.post("/api/auth/login")
    def auth_login(request: Request, body: LoginBody):
        auth: AuthManager = request.app.state.auth
        outcome = auth.login(body.password, remember=bool(body.remember))
        return auth.build_session_response(
            request,
            authenticated=True,
            sid=outcome.sid,
            remember=outcome.remember,
        )

    @app.post("/api/auth/logout")
    def auth_logout(request: Request):
        auth: AuthManager = request.app.state.auth
        auth.logout(request)
        response = JSONResponse({"ok": True})
        auth.clear_session_cookie(response)
        return response

    @app.post("/api/auth/password")
    def auth_change_password(request: Request, body: PasswordBody):
        auth: AuthManager = request.app.state.auth
        session = auth.authenticate(request)
        if session is None:
            raise ApiError("unauthenticated", "Authentication required.", 401)
        outcome = auth.change_password(
            request, session, body.current_password, body.new_password
        )
        return auth.build_session_response(
            request,
            authenticated=True,
            sid=outcome.sid,
            remember=outcome.remember,
        )

    # -- tracks ------------------------------------------------------------
    @app.get("/api/tracks")
    def list_tracks(request: Request):
        library: Library = request.app.state.library
        cfg = request.app.state.store.get()
        tracks = sorted(library.list_tracks(), key=lambda item: item.id)
        counts = {
            "all": len(tracks),
            "unpublished": 0,
            "published": 0,
            "withdrawn": 0,
            "source_invalid": 0,
        }
        for track in tracks:
            status = getattr(track, "status", None)
            if status in ("unpublished", "published", "withdrawn"):
                counts[status] += 1
            if getattr(track, "source_invalid", False):
                counts["source_invalid"] += 1
        return {"tracks": [track.to_dict(cfg) for track in tracks], "counts": counts}

    @app.get("/api/tracks/{track_id}")
    def get_track(track_id: int, request: Request):
        library: Library = request.app.state.library
        track = library.get_track(track_id)
        return {"track": track.to_dict(request.app.state.store.get())}

    @app.get("/api/tracks/{track_id}/audio")
    def track_audio(track_id: int, request: Request):
        library: Library = request.app.state.library
        preview = library.get_preview_media(track_id)
        content_type = getattr(preview, "content_type", None) or content_type_for_ext(
            getattr(preview, "ext", None)
        )
        return stream_file_response(request, preview.path, content_type)

    @app.get("/api/tracks/{track_id}/cover")
    def track_cover(track_id: int, request: Request):
        library: Library = request.app.state.library
        cover = library.get_cover(track_id)
        content_type = getattr(cover, "content_type", None) or content_type_for_ext(
            Path(str(cover.path)).suffix
        )
        return stream_file_response(request, cover.path, content_type)

    @app.post("/api/tracks/{track_id}/withdraw")
    def track_withdraw(track_id: int, request: Request):
        library: Library = request.app.state.library
        track = library.withdraw(track_id)
        return {"track": track.to_dict(request.app.state.store.get())}

    @app.post("/api/tracks/{track_id}/restore")
    def track_restore(track_id: int, request: Request):
        library: Library = request.app.state.library
        track = library.restore(track_id)
        return {"track": track.to_dict(request.app.state.store.get())}

    @app.post("/api/tracks/{track_id}/delete-archive")
    def track_delete_archive(track_id: int, request: Request):
        library: Library = request.app.state.library
        result = library.delete_archive(track_id)
        return result.to_dict(request.app.state.store.get())

    @app.delete("/api/tracks/{track_id}")
    def track_delete(track_id: int, request: Request):
        library: Library = request.app.state.library
        library.delete_track(track_id)
        return {"deleted": True}

    # -- library -----------------------------------------------------------
    @app.post("/api/library/add-track")
    def library_add_track(request: Request, body: PathBody):
        library: Library = request.app.state.library
        result = library.add_track_by_path(body.path)
        return result.to_dict(request.app.state.store.get())

    @app.post("/api/library/scan")
    def library_scan(request: Request, body: PathBody):
        library: Library = request.app.state.library
        result = library.scan_folder(body.path)
        return result.to_dict(request.app.state.store.get())

    @app.post("/api/library/check-sources")
    def library_check_sources(request: Request):
        library: Library = request.app.state.library
        result = library.check_sources()
        return result.to_dict(request.app.state.store.get())

    @app.get("/api/browse")
    def browse(
        request: Request,
        path_query: str | None = Query(default=None, alias="path"),
        mode: Literal["dirs", "files"] = Query(default="dirs"),
    ):
        raw = path_query
        if raw is None or raw == "":
            target = Path.home()
        else:
            if "\x00" in raw:
                raise ApiError("invalid_path", "Invalid path.", 400)
            try:
                expanded = Path(raw).expanduser()
            except (RuntimeError, KeyError):
                raise ApiError("invalid_path", "Invalid path.", 400)
            if not expanded.is_absolute():
                raise ApiError(
                    "invalid_path", "Path must be absolute or start with ~.", 400
                )
            target = expanded
        try:
            target = target.resolve(strict=False)
        except (OSError, RuntimeError):
            raise ApiError("invalid_path", "Invalid path.", 400)
        try:
            st = target.stat()
        except FileNotFoundError:
            raise ApiError("path_not_found", "Path does not exist.", 404)
        except PermissionError:
            raise ApiError("permission_denied", "Permission denied.", 403)
        except OSError:
            raise ApiError("permission_denied", "Unable to access path.", 403)
        if not stat_module.S_ISDIR(st.st_mode):
            raise ApiError("not_a_directory", "Path is not a directory.", 400)
        try:
            with os.scandir(target) as scanner:
                raw_entries = list(scanner)
        except FileNotFoundError:
            raise ApiError("path_not_found", "Path does not exist.", 404)
        except PermissionError:
            raise ApiError("permission_denied", "Permission denied.", 403)
        except OSError:
            raise ApiError("permission_denied", "Unable to read directory.", 403)

        collected: list[tuple[int, str, dict[str, Any]]] = []
        for entry in raw_entries:
            name = entry.name
            if name.startswith("."):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=True)
                is_file = entry.is_file(follow_symlinks=True) if not is_dir else False
            except OSError:
                continue
            if is_dir:
                collected.append(
                    (
                        0,
                        name.casefold(),
                        {
                            "name": name,
                            "path": str(target / name),
                            "kind": "dir",
                            "is_audio": False,
                            "size": None,
                        },
                    )
                )
            elif mode == "files" and is_file:
                ext = Path(name).suffix.lower().lstrip(".")
                if ext not in _AUDIO_EXTS:
                    continue
                try:
                    size: int | None = entry.stat(follow_symlinks=True).st_size
                except OSError:
                    size = None
                collected.append(
                    (
                        1,
                        name.casefold(),
                        {
                            "name": name,
                            "path": str(target / name),
                            "kind": "file",
                            "is_audio": True,
                            "size": size,
                        },
                    )
                )
        collected.sort(key=lambda item: (item[0], item[1]))
        entries = [entry_dict for _order, _name, entry_dict in collected[:1000]]
        parent = target.parent
        parent_value = str(parent) if parent != target else None
        return {"path": str(target), "parent": parent_value, "entries": entries}

    # -- publish -----------------------------------------------------------
    @app.post("/api/publish/jobs")
    def publish_create(request: Request, body: PublishJobBody):
        library: Library = request.app.state.library
        override: dict[str, Any] | None = None
        if body.transcode is not None:
            candidate = {
                key: value
                for key, value in body.transcode.model_dump().items()
                if value is not None
            }
            if candidate:
                override = candidate
        return library.publisher.create_job(
            list(body.track_ids), transcode_override=override
        )

    @app.get("/api/publish/jobs")
    def publish_list(request: Request):
        library: Library = request.app.state.library
        return {"jobs": library.publisher.list_jobs()}

    @app.get("/api/publish/jobs/{job_id}")
    def publish_get(job_id: str, request: Request):
        library: Library = request.app.state.library
        return library.publisher.get_job(job_id)

    @app.post("/api/publish/jobs/{job_id}/cancel")
    def publish_cancel(job_id: str, request: Request):
        library: Library = request.app.state.library
        return library.publisher.cancel_job(job_id)

    # -- print -------------------------------------------------------------
    @app.post("/api/print/render")
    def print_render(request: Request, body: PrintBody):
        library: Library = request.app.state.library
        result = library.render_print(list(body.track_ids))
        return result.to_dict()

    # -- settings ----------------------------------------------------------
    @app.get("/api/settings")
    def get_settings(request: Request):
        return _settings_payload(request)

    @app.put("/api/settings")
    def update_settings(request: Request, payload: dict[str, Any] = Body(...)):
        state = request.app.state
        store: ConfigStore = state.store
        library: Library = state.library
        scheduler = state.scheduler
        before = store.get().to_dict()
        new_cfg = store.apply_settings(payload)
        after = new_cfg.to_dict()
        changed = _setting_changes(before, after)
        try:
            library.expire_withdrawn()
        except Exception:
            try:
                get_ops_logger().exception("Expiry sweep after settings update failed")
            except Exception:
                pass
        try:
            scheduler.wake()
        except Exception:
            pass
        log_event("settings_changed", changed=changed)
        return _settings_payload(request)

    # -- public audio service ---------------------------------------------
    @app.get("/s/{short_hash}")
    def public_audio(short_hash: str, request: Request):
        no_store = {"Cache-Control": "no-store"}
        if not _is_valid_short_hash(short_hash):
            return Response(status_code=404, headers=no_store)
        library: Library = request.app.state.library
        media = library.resolve_public(short_hash)
        outcome = getattr(media, "outcome", None)
        if outcome == "playable":
            path = getattr(media, "path", None)
            if path is None:
                return Response(status_code=404, headers=no_store)
            try:
                if not Path(path).is_file():
                    return Response(status_code=404, headers=no_store)
            except OSError:
                return Response(status_code=404, headers=no_store)
            content_type = getattr(media, "content_type", None) or content_type_for_ext(
                getattr(media, "ext", None) or Path(str(path)).suffix
            )
            return stream_file_response(request, path, content_type)
        if outcome == "withdrawn":
            return Response(status_code=410, headers=no_store)
        return Response(status_code=404, headers=no_store)

    @app.get("/s")
    def public_audio_root():
        return Response(status_code=404, headers={"Cache-Control": "no-store"})

    @app.get("/s/{subpath:path}")
    def public_audio_not_found(subpath: str):
        return Response(status_code=404, headers={"Cache-Control": "no-store"})

    # -- static admin SPA --------------------------------------------------
    @app.get("/")
    def root_redirect():
        return RedirectResponse(url="/admin/", status_code=302)

    @app.get("/admin")
    def admin_redirect():
        return RedirectResponse(url="/admin/", status_code=302)

    @app.get("/admin/{asset_path:path}")
    def admin_static(asset_path: str, request: Request):
        return _serve_admin(asset_path, request.method.upper())

    return app
