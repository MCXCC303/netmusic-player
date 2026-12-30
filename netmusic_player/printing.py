"""Text print-sheet rendering."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .constants import PLACEHOLDERS, STATUS_LABELS
from .logging_setup import log_event
from .templates import render_section
from .timeutil import utc_now_iso

if TYPE_CHECKING:  # pragma: no cover
    from .config import AppConfig
    from .library import Library, Track

_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")


@dataclass
class PrintResult:
    text: str
    rendered_at: str
    language: str
    published_template: str
    withdrawn_template: str
    sections: list[dict[str, Any]] = field(default_factory=list)
    included_track_ids: list[int] = field(default_factory=list)
    excluded: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "rendered_at": self.rendered_at,
            "language": self.language,
            "templates": {
                "published": self.published_template,
                "withdrawn": self.withdrawn_template,
            },
            "sections": [
                {
                    "status": section["status"],
                    "template": section["template"],
                    "text": section["text"],
                    "track_ids": list(section["track_ids"]),
                }
                for section in self.sections
            ],
            "included_track_ids": list(self.included_track_ids),
            "excluded": [dict(item) for item in self.excluded],
        }


def status_label(status: str, language: str) -> str:
    labels = STATUS_LABELS.get(language) or STATUS_LABELS["zh-CN"]
    return labels.get(status, status)


def format_duration(duration_seconds: int | None) -> str:
    if duration_seconds is None:
        return ""
    try:
        total = int(duration_seconds)
    except (TypeError, ValueError):
        return ""
    if total < 0:
        total = 0
    minutes, seconds = divmod(total, 60)
    return f"{minutes}:{seconds:02d}"


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _file_stem(source_path: Any) -> str:
    """Base file name without its final extension (POSIX and Windows separators)."""
    if not source_path:
        return ""
    normalized = str(source_path).replace("\\", "/")
    base = normalized.rsplit("/", 1)[-1].strip()
    if not base:
        return ""
    dot = base.rfind(".")
    stem = base[:dot] if dot > 0 else base
    return stem.strip()


def _artists_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value if item is not None and str(item) != "")
    return _as_text(value)


def _placeholder_values(track: "Track", config: "AppConfig") -> dict[str, str]:
    metadata = track.metadata if isinstance(track.metadata, dict) else {}
    short_hash = track.short_hash or ""
    duration_seconds = track.duration_seconds
    if duration_seconds is None:
        raw_meta_duration = metadata.get("duration_seconds")
        if isinstance(raw_meta_duration, int) and not isinstance(raw_meta_duration, bool):
            duration_seconds = raw_meta_duration
    url = f"{config.public_base_url}/s/{short_hash}" if short_hash else ""
    raw_title = _as_text(metadata.get("title"))
    filename = _file_stem(track.source_path)
    values = {
        # UI and print both fall back to the source file name when the title
        # tag is missing, so untagged files remain identifiable in printed
        # playlists. Explicit templates can use {filename} independently.
        "title": raw_title if raw_title.strip() else filename,
        "filename": filename,
        "artists": _artists_text(metadata.get("artists")),
        "album": _as_text(metadata.get("album")),
        "album_artist": _as_text(metadata.get("album_artist")),
        "track_number": _as_text(metadata.get("track_number")),
        "disc_number": _as_text(metadata.get("disc_number")),
        "year": _as_text(metadata.get("year")),
        "genre": _as_text(metadata.get("genre")),
        "comment": _as_text(metadata.get("comment")),
        "duration": format_duration(duration_seconds),
        "duration_seconds": _as_text(duration_seconds),
        "url": url,
        "status": status_label(track.status, config.ui.language),
        "hash": short_hash,
    }
    return values


def render_template(template: str, track: "Track", config: "AppConfig") -> str:
    """Render one track against the template using a single-pass substitution."""
    values = _placeholder_values(track, config)
    known = set(PLACEHOLDERS)

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key == "file_name":  # friendly snake_case alias for {filename}
            key = "filename"
        if key in known:
            return values.get(key, "")
        return match.group(0)

    return _PLACEHOLDER_RE.sub(replace, template)


def render_section_template(template: str, tracks: list["Track"], config: "AppConfig") -> str:
    """Render one status section template over its tracks (text regions once)."""

    def render_item(item_template: str, index: int) -> str:
        return render_template(item_template, tracks[index], config)

    return render_section(template, render_item, len(tracks))


def render_print(library: "Library", track_ids: list[int]) -> PrintResult:
    """Render the print sheet for the requested track ids (live config).

    Included tracks are partitioned by status and rendered with their own
    template: published section first, then withdrawn. Sections without tracks
    are omitted; combined text is non-empty sections joined by one blank line.
    """
    config = library.store.get()
    language = config.ui.language
    seen: set[int] = set()
    included_ids: list[int] = []
    excluded: list[dict[str, Any]] = []
    included_tracks: list["Track"] = []

    for raw_id in track_ids or []:
        if not isinstance(raw_id, int) or isinstance(raw_id, bool):
            excluded.append({"track_id": raw_id, "reason": "not_found"})
            continue
        if raw_id in seen:
            continue
        seen.add(raw_id)
        try:
            track = library.get_track(raw_id)
        except Exception as exc:  # noqa: BLE001 - only track_not_found is expected
            if getattr(exc, "code", None) == "track_not_found":
                excluded.append({"track_id": raw_id, "reason": "not_found"})
                continue
            raise
        if track.status not in ("published", "withdrawn"):
            excluded.append({"track_id": raw_id, "reason": "unpublished"})
            continue
        included_ids.append(raw_id)
        included_tracks.append(track)

    sections: list[dict[str, Any]] = []
    for status, template in (
        ("published", config.print.published_template),
        ("withdrawn", config.print.withdrawn_template),
    ):
        group = [track for track in included_tracks if track.status == status]
        if not group:
            continue
        section_text = render_section_template(template, group, config)
        sections.append(
            {
                "status": status,
                "template": template,
                "text": section_text,
                "track_ids": [track.id for track in group],
            }
        )

    text = "\n\n".join(
        section["text"] for section in sections if section["text"]
    )
    result = PrintResult(
        text=text,
        rendered_at=utc_now_iso(),
        language=language,
        published_template=config.print.published_template,
        withdrawn_template=config.print.withdrawn_template,
        sections=sections,
        included_track_ids=included_ids,
        excluded=excluded,
    )
    log_event(
        "print",
        included_count=len(included_ids),
        excluded_count=len(excluded),
        track_ids=included_ids,
        published_count=sum(1 for track in included_tracks if track.status == "published"),
        withdrawn_count=sum(1 for track in included_tracks if track.status == "withdrawn"),
    )
    return result


__all__ = [
    "PrintResult",
    "format_duration",
    "render_print",
    "render_section_template",
    "render_template",
    "status_label",
]
