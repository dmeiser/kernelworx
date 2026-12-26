from __future__ import annotations

import functools
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import TypedDict

from markupsafe import Markup, escape


class _IconEntry(TypedDict):
    viewBox: str
    inner: str


# cspell:ignore linecap linejoin
_ICONS_PATH = Path(__file__).with_name("mui_icons.json")
_VIEW_BOX_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:\s+-?\d+(?:\.\d+)?){3}$")
_FORBIDDEN_SVG_RE = re.compile(r"<!--|<!\[|<\?|<!doctype", re.IGNORECASE)
_UNSAFE_ATTR_VALUE_RE = re.compile(r"url\(|javascript:", re.IGNORECASE)
_ALLOWED_SVG_TAGS = frozenset({"path", "circle", "rect", "polygon", "polyline", "line", "ellipse", "g"})
_ALLOWED_SVG_ATTRS = frozenset(
    {
        "d",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "x",
        "y",
        "x1",
        "y1",
        "x2",
        "y2",
        "width",
        "height",
        "points",
        "fill",
        "fill-opacity",
        "fill-rule",
        "clip-rule",
        "opacity",
        "transform",
        "stroke",
        "stroke-width",
        "stroke-linecap",
        "stroke-linejoin",
    }
)


def _require_non_empty_str(value: object, field: str, name: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"Icon {name!r} must have a non-empty string {field!r}")
    return value


def _has_non_whitespace_text(text: str | None) -> bool:
    return text is not None and text.strip() != ""


def _validate_svg_attrs(name: str, attrs: dict[str, str]) -> None:
    for attr, value in attrs.items():
        if attr not in _ALLOWED_SVG_ATTRS or _UNSAFE_ATTR_VALUE_RE.search(value):
            raise ValueError(f"Icon {name!r} has disallowed SVG attribute {attr!r}")


def _validate_svg_nodes(name: str, elements: list[ET.Element]) -> None:
    for elem in elements:
        if elem.tag not in _ALLOWED_SVG_TAGS:
            raise ValueError(f"Icon {name!r} contains disallowed SVG tag {elem.tag!r}")
        if _has_non_whitespace_text(elem.text) or _has_non_whitespace_text(elem.tail):
            raise ValueError(f"Icon {name!r} contains disallowed text content")
        _validate_svg_attrs(name, elem.attrib)


def _validate_inner(name: str, inner: str) -> None:
    if _FORBIDDEN_SVG_RE.search(inner):
        raise ValueError(f"Icon {name!r} contains disallowed SVG construct")
    try:
        root = ET.fromstring(f"<svg>{inner}</svg>")
    except ET.ParseError as exc:
        raise ValueError(f"Icon {name!r} has malformed SVG markup") from exc
    elements = list(root.iter())[1:]
    if not elements or _has_non_whitespace_text(root.text):
        raise ValueError(f"Icon {name!r} has empty or non-element SVG content")
    _validate_svg_nodes(name, elements)


def _validate_entry(name: str, entry: object) -> _IconEntry:
    if not isinstance(entry, dict):
        raise ValueError(f"Invalid icon entry for {name!r}")
    view_box = _require_non_empty_str(entry.get("viewBox"), "viewBox", name)
    inner = _require_non_empty_str(entry.get("inner"), "inner", name)
    if not _VIEW_BOX_RE.fullmatch(view_box):
        raise ValueError(f"Icon {name!r} has invalid viewBox {view_box!r}")
    _validate_inner(name, inner)
    return {"viewBox": view_box, "inner": inner}


@functools.lru_cache(maxsize=1)
def _load_icons() -> dict[str, _IconEntry]:
    raw: object = json.loads(_ICONS_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("mui_icons.json must contain a JSON object")
    icons: dict[str, _IconEntry] = {}
    for key, entry in raw.items():
        name = _require_non_empty_str(key, "name", key)
        icons[name] = _validate_entry(name, entry)
    return icons


def available_icons() -> frozenset[str]:
    return frozenset(_load_icons())


def _validate_size(size: int) -> int:
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise ValueError(f"Icon size must be a positive integer, got {size!r}")
    return size


def _aria_attrs(*, aria_hidden: bool, aria_label: str | None) -> str:
    if aria_label is not None:
        label = aria_label.strip()
        if not label:
            raise ValueError("Icon aria_label must not be empty or whitespace-only")
        return f'role="img" aria-label="{escape(label)}"'
    if aria_hidden:
        return 'aria-hidden="true"'
    return ""


def icon(
    name: str,
    *,
    size: int | None = None,
    class_name: str = "kw-icon",
    aria_hidden: bool = True,
    aria_label: str | None = None,
) -> Markup:
    icons = _load_icons()
    if name not in icons:
        raise KeyError(f"Unknown icon: {name!r}")
    entry = icons[name]
    attrs = [
        'xmlns="http://www.w3.org/2000/svg"',
        f'viewBox="{escape(entry["viewBox"])}"',
    ]
    if size is not None:
        px = _validate_size(size)
        attrs.append(f'width="{px}"')
        attrs.append(f'height="{px}"')
    attrs.extend(['fill="currentColor"', 'focusable="false"'])
    if class_name:
        attrs.append(f'class="{escape(class_name)}"')
    aria = _aria_attrs(aria_hidden=aria_hidden, aria_label=aria_label)
    if aria:
        attrs.append(aria)
    return Markup(f"<svg {' '.join(attrs)}>{entry['inner']}</svg>")
