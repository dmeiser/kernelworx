from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import TypedDict

from markupsafe import Markup, escape


class _IconEntry(TypedDict):
    viewBox: str
    inner: str


_ICONS_PATH = Path(__file__).with_name("mui_icons.json")


def _require_non_empty_str(value: object, field: str, name: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"Icon {name!r} must have a non-empty string {field!r}")
    return value


def _validate_entry(name: str, entry: object) -> _IconEntry:
    if not isinstance(entry, dict):
        raise ValueError(f"Invalid icon entry for {name!r}")
    return {
        "viewBox": _require_non_empty_str(entry.get("viewBox"), "viewBox", name),
        "inner": _require_non_empty_str(entry.get("inner"), "inner", name),
    }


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
    # bool subclasses int in Python; reject booleans explicitly.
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
