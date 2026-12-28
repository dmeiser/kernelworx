# cspell:ignore reswap
from __future__ import annotations

import datetime
import html
import json
import os
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import parse_qs, urlparse

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.http_router import HttpRequest, HttpResponse, html_response
    from src.utils.jinja import render_template
else:  # pragma: no cover
    try:
        from utils.http_router import HttpRequest, HttpResponse, html_response
        from utils.jinja import render_template
    except ModuleNotFoundError:
        from .http_router import HttpRequest, HttpResponse, html_response
        from .jinja import render_template

US_STATES: tuple[str, ...] = (
    "AL",
    "AK",
    "AZ",
    "AR",
    "CA",
    "CO",
    "CT",
    "DE",
    "FL",
    "GA",
    "HI",
    "ID",
    "IL",
    "IN",
    "IA",
    "KS",
    "KY",
    "LA",
    "ME",
    "MD",
    "MA",
    "MI",
    "MN",
    "MS",
    "MO",
    "MT",
    "NE",
    "NV",
    "NH",
    "NJ",
    "NM",
    "NY",
    "NC",
    "ND",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VT",
    "VA",
    "WA",
    "WV",
    "WI",
    "WY",
    "DC",
)

_MONTH_ABBR: tuple[str, ...] = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
_MONTH_FULL: tuple[str, ...] = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_TOAST_SEVERITIES = frozenset({"success", "error", "info", "warning"})
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NON_DIGIT_RE = re.compile(r"\D")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_TRUTHY_CHECKBOX_VALUES = frozenset({"true", "1", "on", "yes"})


def reference_now() -> datetime.datetime:
    raw = os.environ.get("KW_VISUAL_REFERENCE_TIME", "").strip()
    endpoint = os.environ.get("DYNAMODB_ENDPOINT", "").strip()
    hostname = (urlparse(endpoint).hostname or "").lower()
    if raw and hostname in _LOOPBACK_HOSTS:
        try:
            parsed = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return datetime.datetime.now(datetime.UTC)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=datetime.UTC)
        return parsed.astimezone(datetime.UTC)
    return datetime.datetime.now(datetime.UTC)


def parse_checkbox(value: Any) -> bool:
    if isinstance(value, list):
        if not value:
            return False
        value = value[-1]
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in _TRUTHY_CHECKBOX_VALUES


def form_first(values: Mapping[str, list[str]], key: str, default: str = "") -> str:
    entries = values.get(key)
    return entries[0] if entries else default


def parse_json_response(resp: HttpResponse) -> Any:
    return json.loads(resp.body)


def hx_navigate_response(
    path: str,
    *,
    toast: str,
    severity: str = "success",
    replace: bool = False,
    refresh_shell: bool = False,
) -> HttpResponse:
    return html_response(
        "",
        status_code=200,
        cache_control="no-store",
        headers={
            "HX-Reswap": "none",
            "HX-Trigger": hx_trigger_json(
                {
                    "kw:navigate": {
                        "path": path,
                        "replace": replace,
                        "toast": toast,
                        "severity": severity,
                        "refreshShell": refresh_shell,
                    }
                }
            ),
        },
    )


def parse_form_values(req: HttpRequest) -> dict[str, list[str]]:
    if not req.body_raw or req.json_body is not None:
        return {}
    if "json" in req.headers.get("content-type", "").lower():
        return {}
    return parse_qs(req.body_raw, keep_blank_values=True)


def parse_request_data(req: HttpRequest) -> dict[str, Any]:
    if isinstance(req.json_body, dict):
        return dict(req.json_body)
    return {key: values[0] if len(values) == 1 else values for key, values in parse_form_values(req).items()}


def format_phone(raw: str | None) -> str:
    if not raw:
        return "\u2014"
    digits = _NON_DIGIT_RE.sub("", raw)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[0:3]}) {digits[3:6]}-{digits[6:10]}"
    return raw


def format_iso_date(raw: str | None, *, style: Literal["short", "long", "numeric"] = "short") -> str:
    if not raw:
        return ""
    date_part = raw.split("T", 1)[0].strip()
    if not _ISO_DATE_RE.fullmatch(date_part):
        return ""
    try:
        parsed = datetime.date.fromisoformat(date_part)
    except ValueError:
        return ""
    if style == "numeric":
        return f"{parsed.month}/{parsed.day}/{parsed.year}"
    months = _MONTH_FULL if style == "long" else _MONTH_ABBR
    return f"{months[parsed.month - 1]} {parsed.day}, {parsed.year}"


def hx_trigger_json(events: Mapping[str, Any]) -> str:
    return json.dumps(dict(events))


def render_ui(
    template: str,
    *,
    status_code: int = 200,
    headers: Mapping[str, str] | None = None,
    cache_control: str | None = None,
    vary: str | None = None,
    **context: Any,
) -> HttpResponse:
    return html_response(
        render_template(template, **context),
        status_code=status_code,
        headers=headers,
        cache_control=cache_control,
        vary=vary,
    )


def toast_oob_html(message: str, severity: str = "success") -> str:
    if severity not in _TOAST_SEVERITIES:
        raise ValueError(f"Unsupported toast severity: {severity!r}")
    escaped_message = html.escape(message, quote=True)
    return (
        '<div id="kw-toast-region" hx-swap-oob="innerHTML">'
        f'<div role="alert" class="kw-toast kw-callout--{severity}">'
        f'<span class="kw-toast-message">{escaped_message}</span>'
        '<button type="button" class="kw-icon-btn kw-icon-btn--xs" data-toast-close aria-label="Close">\u00d7</button>'
        "</div></div>"
    )
