"""HTTP media streaming helpers with single-range support.

Used by the public `/s/<short_hash>` audio service and the authenticated
preview/cover endpoints. All responses carry `Cache-Control: no-store` and
`Accept-Ranges: bytes`; only GET and HEAD are supported.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator

from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

from .constants import MIME_TYPES

CHUNK_SIZE = 64 * 1024
_MAX_RANGE_INT_DIGITS = 19
_BYTES_RANGE_RE = re.compile(r"^[0-9]*-[0-9]*$")


class RangeNotSatisfiableError(ValueError):
    """Raised when a syntactically byte-based Range cannot be satisfied."""


def _range_int(text: str) -> int:
    if not text or len(text) > _MAX_RANGE_INT_DIGITS:
        raise RangeNotSatisfiableError("byte range value out of bounds")
    try:
        return int(text)
    except (ValueError, OverflowError):
        raise RangeNotSatisfiableError("malformed byte range") from None


def content_type_for_ext(ext: str | None) -> str:
    """Return the MIME type for an audio extension using constants.MIME_TYPES."""
    if not ext:
        return "application/octet-stream"
    key = str(ext).strip().lower().lstrip(".")
    if not key:
        return "application/octet-stream"
    try:
        mime = MIME_TYPES.get(key)
        if mime is None:
            mime = MIME_TYPES.get("." + key)
    except Exception:
        mime = None
    return str(mime) if mime else "application/octet-stream"


def parse_range(range_header: str | None, file_size: int) -> tuple[int, int] | None:
    """Parse a single byte Range header into an inclusive (start, end) tuple.

    Returns None when no range was requested (or a non-bytes range unit was
    supplied, which is ignored per HTTP semantics). Raises
    RangeNotSatisfiableError for multi-range, malformed, or unsatisfiable byte
    ranges so callers can answer with 416.
    """
    if range_header is None:
        return None
    raw = range_header.strip()
    if not raw:
        return None
    unit, sep, spec = raw.partition("=")
    if not sep:
        raise RangeNotSatisfiableError("malformed range header")
    if unit.strip().lower() != "bytes":
        return None
    spec = spec.strip()
    if not spec or "," in spec:
        raise RangeNotSatisfiableError("only a single byte range is supported")
    if not _BYTES_RANGE_RE.fullmatch(spec):
        raise RangeNotSatisfiableError("malformed byte range")
    start_s, end_s = spec.split("-", 1)
    if not start_s and not end_s:
        raise RangeNotSatisfiableError("empty byte range")
    if file_size <= 0:
        raise RangeNotSatisfiableError("empty file has no satisfiable range")
    if not start_s:
        suffix_length = _range_int(end_s)
        if suffix_length <= 0:
            raise RangeNotSatisfiableError("zero-length suffix range")
        start = max(0, file_size - suffix_length)
        end = file_size - 1
        return start, end
    start = _range_int(start_s)
    if start >= file_size:
        raise RangeNotSatisfiableError("range starts beyond end of file")
    if not end_s:
        return start, file_size - 1
    end = _range_int(end_s)
    if end < start:
        raise RangeNotSatisfiableError("range end before start")
    end = min(end, file_size - 1)
    return start, end


def _iter_file(path: Path, start: int, length: int) -> Iterator[bytes]:
    file_obj = open(path, "rb")
    try:
        file_obj.seek(start)
        remaining = length
        while remaining > 0:
            chunk = file_obj.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
    finally:
        try:
            file_obj.close()
        except OSError:
            pass


def stream_file_response(
    request: Request,
    path: str | Path,
    content_type: str,
    *,
    allow_head: bool = True,
) -> Response:
    """Build a GET/HEAD response for a file supporting a single byte range."""
    file_path = Path(path)
    method = str(getattr(request, "method", "GET")).upper()
    base_headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}

    if method == "HEAD" and not allow_head:
        return Response(status_code=405, headers={"Allow": "GET", **base_headers})
    if method not in ("GET", "HEAD"):
        allow = "GET, HEAD" if allow_head else "GET"
        return Response(status_code=405, headers={"Allow": allow, **base_headers})

    try:
        stat_result = file_path.stat()
    except OSError:
        return Response(status_code=404, headers=base_headers)
    if not file_path.is_file():
        return Response(status_code=404, headers=base_headers)
    size = int(stat_result.st_size)

    try:
        byte_range = parse_range(request.headers.get("range"), size)
    except RangeNotSatisfiableError:
        headers = {
            **base_headers,
            "Content-Range": f"bytes */{size}",
            "Content-Length": "0",
        }
        return Response(status_code=416, headers=headers)

    if byte_range is None:
        status_code = 200
        start = 0
        end = size - 1
        length = size
    else:
        status_code = 206
        start, end = byte_range
        length = end - start + 1

    headers = {**base_headers, "Content-Length": str(length)}
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    if method == "HEAD" or length <= 0:
        return Response(status_code=status_code, media_type=content_type, headers=headers)

    return StreamingResponse(
        _iter_file(file_path, start, length),
        status_code=status_code,
        media_type=content_type,
        headers=headers,
    )
