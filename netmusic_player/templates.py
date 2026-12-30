"""Structured print template regions and text rendering.

Supported (HTML-like) tags:
  <text>...</text>     literal region rendered once per section (no placeholders)
  <tracks>...</tracks> repeatable track region; inner template is rendered per track
Unknown tags and plain text outside regions are kept as literal text. Templates
without any <tracks> block keep the legacy behaviour: the whole template is
rendered once per track and joined with a blank line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Union

_KNOWN_TAG_RE = re.compile(r"<(/?)(text|tracks)(?:\s[^<>]*?)?>", re.IGNORECASE)
_TAG_ONLY_LINE_RE = re.compile(
    r"(?m)^[ \t]*(</?(?:text|tracks)(?:\s[^<>\n]*)?>)[ \t]*(?:\r?\n|$)",
    re.IGNORECASE,
)


class TemplateSyntaxError(ValueError):
    """Raised when a print template has unbalanced or nested known tags."""


@dataclass(frozen=True)
class LiteralNode:
    text: str


@dataclass(frozen=True)
class TextBlockNode:
    text: str


@dataclass(frozen=True)
class TracksBlockNode:
    template: str


TemplateNode = Union[LiteralNode, TextBlockNode, TracksBlockNode]


def strip_tag_only_lines(template: str) -> str:
    """Drop indentation and line breaks around lines that contain only a tag.

    The tag itself is kept so the parser still sees the region; a tag-only line
    simply does not contribute an extra blank line to the rendered output.
    """
    return _TAG_ONLY_LINE_RE.sub(lambda match: match.group(1), template)


def parse_template(template: str) -> list[TemplateNode]:
    if not isinstance(template, str):
        raise TemplateSyntaxError("Template must be a string")
    source = strip_tag_only_lines(template)
    nodes: list[TemplateNode] = []
    literal_parts: list[str] = []
    block_parts: list[str] = []
    open_name: str | None = None
    index = 0

    def flush_literal() -> None:
        if not literal_parts:
            return
        text = "".join(literal_parts)
        literal_parts.clear()
        if text:
            nodes.append(LiteralNode(text))

    for match in _KNOWN_TAG_RE.finditer(source):
        literal = source[index:match.start()]
        tag = match.group(2).lower()
        closing = match.group(1) == "/"
        index = match.end()
        if open_name is None:
            literal_parts.append(literal)
            if closing:
                raise TemplateSyntaxError(f"Unexpected closing tag </{tag}>")
            flush_literal()
            open_name = tag
            block_parts = []
        else:
            if not closing:
                raise TemplateSyntaxError(
                    f"Tag <{tag}> cannot be nested inside <{open_name}>"
                )
            if tag != open_name:
                raise TemplateSyntaxError(
                    f"Mismatched closing tag </{tag}>; expected </{open_name}>"
                )
            block_parts.append(literal)
            inner = "".join(block_parts)
            if open_name == "text":
                nodes.append(TextBlockNode(inner))
            else:
                nodes.append(TracksBlockNode(inner))
            open_name = None
            block_parts = []
    if open_name is not None:
        raise TemplateSyntaxError(f"Unclosed <{open_name}> tag")
    literal_parts.append(source[index:])
    flush_literal()
    return nodes


def validate_template_syntax(template: object) -> str | None:
    """Return a human-readable syntax error for a template, or None."""
    if not isinstance(template, str):
        return "template must be a string"
    try:
        parse_template(template)
    except TemplateSyntaxError as exc:
        return str(exc)
    return None


def render_section(
    template: str,
    render_item: Callable[[str, int], str],
    item_count: int,
) -> str:
    """Render one status section for ``item_count`` tracks.

    ``render_item(item_template, index)`` renders the item template for track
    ``index``. Text regions are emitted once and never placeholder-expanded.
    """
    if item_count <= 0:
        return ""
    nodes = parse_template(template)
    has_tracks = any(isinstance(node, TracksBlockNode) for node in nodes)
    if not has_tracks:
        # Legacy mode: the whole template is the per-track item template.
        content = "".join(
            node.text for node in nodes if isinstance(node, (LiteralNode, TextBlockNode))
        )
        rendered = [
            render_item(content, index).rstrip("\n") for index in range(item_count)
        ]
        return "\n\n".join(rendered)
    chunks: list[str] = []
    for node in nodes:
        if isinstance(node, TracksBlockNode):
            rendered = [
                render_item(node.template, index).rstrip("\n")
                for index in range(item_count)
            ]
            chunks.append("\n\n".join(rendered))
        else:
            chunks.append(node.text)
    return "".join(chunks).strip("\n")


__all__ = [
    "LiteralNode",
    "TemplateNode",
    "TemplateSyntaxError",
    "TextBlockNode",
    "TracksBlockNode",
    "parse_template",
    "render_section",
    "strip_tag_only_lines",
    "validate_template_syntax",
]
