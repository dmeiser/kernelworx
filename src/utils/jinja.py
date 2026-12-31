from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.money import format_cents, format_cents_decimal
    from src.utils.ids import strip_prefix
    from src.utils.mui_icons import icon
    from src.utils.order_keys import parse_order_id
else:  # pragma: no cover
    try:
        from domain.money import format_cents, format_cents_decimal
        from utils.ids import strip_prefix
        from utils.mui_icons import icon
        from utils.order_keys import parse_order_id
    except ModuleNotFoundError:
        from ..domain.money import format_cents, format_cents_decimal
        from .ids import strip_prefix
        from .mui_icons import icon
        from .order_keys import parse_order_id

DEFAULT_TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"


def url_id(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    if not text:
        return ""
    parsed = parse_order_id(text)
    if parsed is not None:
        return parsed[1]
    return strip_prefix(text)


def campaign_title(name: Any, year: Any = None) -> str:
    base = str(name or "").strip()
    suffix = "" if year is None else str(year).strip()
    if not suffix or re.search(rf"\b{re.escape(suffix)}\b", base):
        return base
    return f"{base} {suffix}".strip()


def build_environment(template_dir: Path | None = None) -> Environment:
    loader_dir = template_dir if template_dir is not None else DEFAULT_TEMPLATES_DIR
    env = Environment(
        loader=FileSystemLoader(str(loader_dir)),
        autoescape=select_autoescape(["html", "htm", "xml"], default=True, default_for_string=True),
        undefined=StrictUndefined,
        auto_reload=(template_dir is not None),
    )
    env.globals["icon"] = icon
    env.globals["campaign_title"] = campaign_title
    env.filters["format_cents"] = format_cents
    env.filters["format_cents_decimal"] = format_cents_decimal
    env.filters["url_id"] = url_id
    return env


_default_env = build_environment()


def render_template(name: str, **context: Any) -> str:
    return _default_env.get_template(name).render(**context)
