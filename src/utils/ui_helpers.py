# cspell:ignore reswap
from __future__ import annotations

import datetime
import html
import json
import os
import re
from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.units import US_STATES as US_STATES
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, html_response
    from src.utils.jinja import render_template
else:  # pragma: no cover
    try:
        from domain.units import US_STATES as US_STATES
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, html_response
        from utils.jinja import render_template
    except ModuleNotFoundError:
        from ..domain.units import US_STATES as US_STATES
        from .errors import AppError, ErrorCode
        from .http_router import HttpRequest, HttpResponse, html_response
        from .jinja import render_template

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


def child_request(
    req: HttpRequest,
    *,
    path_params: Mapping[str, str] | None = None,
    query_params: Mapping[str, str] | None = None,
    body: Mapping[str, Any] | None = None,
) -> HttpRequest:
    return replace(
        req,
        path_params=dict(path_params) if path_params is not None else req.path_params,
        query_params=dict(query_params) if query_params is not None else {},
        json_body=dict(body) if body is not None else None,
        body_raw="",
    )


def with_toast(resp: HttpResponse, message: str, *, severity: str = "success") -> HttpResponse:
    return replace(resp, body=resp.body + toast_oob_html(message, severity=severity))


def _extract_field_value(values: Mapping[str, Any], key: str) -> Any:
    raw = values.get(key)
    if isinstance(raw, list):
        return raw[0] if raw else None
    return raw


def _parse_str_int(raw: str, label: str) -> int:
    cleaned = raw.strip()
    if cleaned:
        try:
            return int(cleaned)
        except ValueError:
            pass
    raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")


def _coerce_int_value(raw: Any, label: str) -> int:
    if isinstance(raw, bool):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        return _parse_str_int(raw, label)
    raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")


def _check_int_bounds(value: int, label: str, *, minimum: int | None, maximum: int | None) -> int:
    if minimum is not None and value < minimum:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be at most {maximum}")
    return value


def parse_int_field(
    values: Mapping[str, Any],
    key: str,
    label: str,
    *,
    default: int | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    raw = _extract_field_value(values, key)
    is_missing = raw is None or (isinstance(raw, str) and not raw.strip())
    if is_missing and default is not None:
        return _check_int_bounds(default, label, minimum=minimum, maximum=maximum)
    parsed = _coerce_int_value(raw, label)
    return _check_int_bounds(parsed, label, minimum=minimum, maximum=maximum)


def parse_bool_field(values: Mapping[str, Any], key: str) -> bool:
    return parse_checkbox(values.get(key))


def _resolve_zone(tz_name: str | None) -> datetime.tzinfo:
    cleaned = tz_name.strip() if isinstance(tz_name, str) else ""
    if not cleaned:
        return datetime.UTC
    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError, ValueError:
        return datetime.UTC


def _parse_iso_datetime(iso_utc: str | None) -> datetime.datetime | None:
    if not isinstance(iso_utc, str) or not iso_utc.strip():
        return None
    try:
        parsed = datetime.datetime.fromisoformat(iso_utc.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=datetime.UTC) if parsed.tzinfo is None else parsed.astimezone(datetime.UTC)


def format_unit_local_datetime(iso_utc: str | None, tz_name: str | None) -> str:
    parsed = _parse_iso_datetime(iso_utc)
    if parsed is None:
        return ""
    local_dt = parsed.astimezone(_resolve_zone(tz_name))
    hour12 = local_dt.hour % 12 or 12
    meridiem = "AM" if local_dt.hour < 12 else "PM"
    return (
        f"{_MONTH_ABBR[local_dt.month - 1]} {local_dt.day}, {local_dt.year}, "
        f"{hour12}:{local_dt.minute:02d} {meridiem} {local_dt.tzname()}"
    )


def format_iso_datetime_in_tz(raw_iso: str | None, tz_name: str | None) -> str:
    return format_unit_local_datetime(raw_iso, tz_name)


def format_iso_date_in_tz(raw_iso: str | None, tz_name: str | None) -> str:
    parsed = _parse_iso_datetime(raw_iso)
    if parsed is None:
        return ""
    local_dt = parsed.astimezone(_resolve_zone(tz_name))
    return f"{_MONTH_ABBR[local_dt.month - 1]} {local_dt.day}, {local_dt.year}"


_FRIENDLY_STATUS_LABELS: dict[str, str] = {
    "SCHEDULED": "Scheduled",
    "ACTIVE": "Active",
    "ENDED": "Ended",
    "FINALIZED": "Finalized",
    "REOPENED": "Reopened",
    "CANCELLED": "Cancelled",
}
_LOCAL_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$")


def require_valid_iana_timezone(tz_name: Any) -> ZoneInfo:
    cleaned = tz_name.strip() if isinstance(tz_name, str) else ""
    if not cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, "unitTimezone must be a valid IANA timezone")
    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError, ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, f"Invalid IANA timezone: {cleaned}") from None


def _parse_local_date_part(date_str: Any) -> datetime.date:
    cleaned = date_str.strip() if isinstance(date_str, str) else ""
    if not _ISO_DATE_RE.fullmatch(cleaned):
        raise AppError(ErrorCode.INVALID_INPUT, "date must use YYYY-MM-DD format")
    try:
        return datetime.date.fromisoformat(cleaned)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "date must be a valid calendar date") from None


def _parse_local_time_part(time_str: Any) -> datetime.time:
    cleaned = time_str.strip() if isinstance(time_str, str) else ""
    if not _LOCAL_TIME_RE.fullmatch(cleaned):
        raise AppError(ErrorCode.INVALID_INPUT, "time must be a valid HH:MM wall-clock time")
    return datetime.time.fromisoformat(cleaned).replace(fold=0)


def _wall_to_utc_fold0(wall: datetime.datetime, tz: ZoneInfo) -> datetime.datetime:
    utc_dt = wall.replace(tzinfo=tz, fold=0).astimezone(datetime.UTC)
    if utc_dt.astimezone(tz).replace(tzinfo=None) != wall.replace(tzinfo=None):
        raise AppError(ErrorCode.INVALID_INPUT, "Local wall time is nonexistent due to a DST transition")
    return utc_dt


def _require_iso_datetime_utc(iso_str: str) -> datetime.datetime:
    parsed = _parse_iso_datetime(iso_str)
    if parsed is None:
        raise AppError(ErrorCode.INVALID_INPUT, "timestamp must be a valid ISO-8601 datetime")
    return parsed


def _format_utc_iso_z(dt: datetime.datetime) -> str:
    utc_dt = dt.astimezone(datetime.UTC)
    if utc_dt.microsecond:
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_local_date_time_in_tz(date_str: str, time_str: str, tz_name: str) -> str:
    tz = require_valid_iana_timezone(tz_name)
    wall = datetime.datetime.combine(_parse_local_date_part(date_str), _parse_local_time_part(time_str))
    return _format_utc_iso_z(_wall_to_utc_fold0(wall, tz))


def shift_local_date_in_tz(iso_str: str, date_shift_days: int, tz_name: str) -> str:
    if isinstance(date_shift_days, bool) or not isinstance(date_shift_days, int):
        raise AppError(ErrorCode.INVALID_INPUT, "date_shift_days must be an integer")
    tz = require_valid_iana_timezone(tz_name)
    local = _require_iso_datetime_utc(iso_str).astimezone(tz)
    shifted_date = local.date() + datetime.timedelta(days=date_shift_days)
    wall = datetime.datetime.combine(
        shifted_date, datetime.time(local.hour, local.minute, local.second, local.microsecond)
    )
    return _format_utc_iso_z(_wall_to_utc_fold0(wall, tz))


def wall_instant_round_trips(iso_str: str, tz_name: str) -> bool:
    tz = require_valid_iana_timezone(tz_name)
    parsed = _parse_iso_datetime(iso_str)
    if parsed is None:
        return False
    local = parsed.astimezone(tz)
    round_tripped = parse_local_date_time_in_tz(
        local.date().isoformat(), f"{local.hour:02d}:{local.minute:02d}:{local.second:02d}", tz_name
    )
    return _require_iso_datetime_utc(round_tripped) == parsed


def split_iso_to_local_date_time(iso_str: str, tz_name: str) -> tuple[str, str]:
    tz = require_valid_iana_timezone(tz_name)
    local = _require_iso_datetime_utc(iso_str).astimezone(tz)
    return local.date().isoformat(), f"{local.hour:02d}:{local.minute:02d}"


def _format_clock_12h(local_dt: datetime.datetime) -> str:
    hour12 = local_dt.hour % 12 or 12
    meridiem = "AM" if local_dt.hour < 12 else "PM"
    return f"{hour12}:{local_dt.minute:02d} {meridiem}"


def _format_abbr_date(local_dt: datetime.datetime) -> str:
    return f"{_MONTH_ABBR[local_dt.month - 1]} {local_dt.day}, {local_dt.year}"


def format_window_in_timezone(start_iso: str, end_iso: str, tz_name: str) -> str:
    tz = require_valid_iana_timezone(tz_name)
    start_local = _require_iso_datetime_utc(start_iso).astimezone(tz)
    end_local = _require_iso_datetime_utc(end_iso).astimezone(tz)
    start_clock = _format_clock_12h(start_local)
    end_clock = _format_clock_12h(end_local)
    tz_label = start_local.tzname()
    if start_local.date() == end_local.date():
        return f"{_format_abbr_date(start_local)}, {start_clock} \u2013 {end_clock} ({tz_label})"
    return f"{_format_abbr_date(start_local)}, {start_clock} \u2013 {_format_abbr_date(end_local)}, {end_clock} ({tz_label})"


def format_time_range_in_timezone(start_iso: str, end_iso: str, tz_name: str) -> str:
    tz = require_valid_iana_timezone(tz_name)
    start_local = _require_iso_datetime_utc(start_iso).astimezone(tz)
    end_local = _require_iso_datetime_utc(end_iso).astimezone(tz)
    return f"{_format_clock_12h(start_local)} \u2013 {_format_clock_12h(end_local)}"


def format_friendly_status(status: str) -> str:
    return _FRIENDLY_STATUS_LABELS.get(status) or status.replace("_", " ").strip().capitalize()
