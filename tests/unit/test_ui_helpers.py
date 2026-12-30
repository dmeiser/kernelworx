# cspell:ignore reswap
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from src.utils import jinja as jinja_utils
from src.utils import ui_helpers
from src.utils.http_router import HttpRequest


def _req(
    *,
    body_raw: str = "",
    json_body: Any = None,
    headers: dict[str, str] | None = None,
) -> HttpRequest:
    return HttpRequest(
        method="POST",
        path="/api/ui/test",
        raw_path="/api/ui/test",
        path_params={},
        query_params={},
        headers=headers or {},
        body_raw=body_raw,
        json_body=json_body,
        claims={},
        caller_sub="u1",
        caller_account_id="ACCOUNT#u1",
        is_admin=False,
        has_mfa=True,
        is_htmx=True,
        request_id="req-1",
    )


def test_us_states_contains_50_states_plus_dc() -> None:
    assert len(ui_helpers.US_STATES) == 59
    assert len(set(ui_helpers.US_STATES)) == 59
    assert "CO" in ui_helpers.US_STATES
    for code in ("DC", "PR", "GU", "VI", "AS", "MP", "AE", "AP", "AA"):
        assert code in ui_helpers.US_STATES


def test_parse_form_values_and_request_data() -> None:
    assert ui_helpers.parse_form_values(_req()) == {}
    assert ui_helpers.parse_request_data(_req()) == {}

    assert ui_helpers.parse_form_values(_req(body_raw="a=1", json_body={"a": 1})) == {}
    assert ui_helpers.parse_request_data(_req(body_raw="a=1", json_body={"a": 1})) == {"a": 1}

    assert ui_helpers.parse_form_values(_req(body_raw="[1,2]", json_body=[1, 2])) == {}
    assert ui_helpers.parse_request_data(_req(body_raw="[1,2]", json_body=[1, 2])) == {}

    json_null_req = _req(body_raw="null", json_body=None, headers={"content-type": "application/json"})
    assert ui_helpers.parse_form_values(json_null_req) == {}
    assert ui_helpers.parse_request_data(json_null_req) == {}

    form_req = _req(
        body_raw="name=Alex+Rivera&tag=a&tag=b&empty=",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert ui_helpers.parse_form_values(form_req) == {
        "name": ["Alex Rivera"],
        "tag": ["a", "b"],
        "empty": [""],
    }
    assert ui_helpers.parse_request_data(form_req) == {
        "name": "Alex Rivera",
        "tag": ["a", "b"],
        "empty": "",
    }


def test_format_phone() -> None:
    assert ui_helpers.format_phone(None) == "\u2014"
    assert ui_helpers.format_phone("") == "\u2014"
    assert ui_helpers.format_phone("5551234567") == "(555) 123-4567"
    assert ui_helpers.format_phone("15551234567") == "(555) 123-4567"
    assert ui_helpers.format_phone("(303) 555-0101") == "(303) 555-0101"
    assert ui_helpers.format_phone("12345") == "12345"
    assert ui_helpers.format_phone("25551234567") == "25551234567"


@pytest.mark.parametrize(
    ("raw", "style", "expected"),
    [
        (None, "short", ""),
        ("", "short", ""),
        ("2026-09-01T00:00:00.000Z", "short", "Sep 1, 2026"),
        ("2026-10-12", "short", "Oct 12, 2026"),
        ("2026-09-01T00:00:00.000Z", "long", "September 1, 2026"),
        ("2026-01-15T12:00:00Z", "long", "January 15, 2026"),
        ("2026-09-01T00:00:00.000Z", "numeric", "9/1/2026"),
        ("2026-10-15T12:00:00Z", "numeric", "10/15/2026"),
        ("20260901", "short", ""),
        ("2026-02-30", "long", ""),
        ("not-a-date", "numeric", ""),
    ],
)
def test_format_iso_date(raw: str | None, style: str, expected: str) -> None:
    assert ui_helpers.format_iso_date(raw, style=style) == expected  # type: ignore[arg-type]


def test_hx_trigger_json() -> None:
    payload = ui_helpers.hx_trigger_json({"kw:toast": {"message": "Saved"}, "kw:refresh": True})
    assert json.loads(payload) == {"kw:toast": {"message": "Saved"}, "kw:refresh": True}


def test_reference_now_respects_loopback_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KW_VISUAL_REFERENCE_TIME", raising=False)
    monkeypatch.delenv("DYNAMODB_ENDPOINT", raising=False)
    assert ui_helpers.reference_now().tzinfo == datetime.UTC

    monkeypatch.setenv("KW_VISUAL_REFERENCE_TIME", "2026-10-15T12:00:00Z")
    assert ui_helpers.reference_now() != datetime.datetime(2026, 10, 15, 12, 0, tzinfo=datetime.UTC)
    monkeypatch.setenv("DYNAMODB_ENDPOINT", "https://dynamodb.us-east-1.amazonaws.com")
    now_remote = ui_helpers.reference_now()
    assert now_remote != datetime.datetime(2026, 10, 15, 12, 0, tzinfo=datetime.UTC)

    for endpoint in ("http://localhost:4566", "http://127.0.0.1:4566", "http://[::1]:4566"):
        monkeypatch.setenv("DYNAMODB_ENDPOINT", endpoint)
        assert ui_helpers.reference_now() == datetime.datetime(2026, 10, 15, 12, 0, tzinfo=datetime.UTC)

    monkeypatch.setenv("KW_VISUAL_REFERENCE_TIME", "2026-08-01T10:30:00")
    assert ui_helpers.reference_now() == datetime.datetime(2026, 8, 1, 10, 30, tzinfo=datetime.UTC)

    monkeypatch.setenv("KW_VISUAL_REFERENCE_TIME", "2026-08-01T12:30:00+02:00")
    assert ui_helpers.reference_now() == datetime.datetime(2026, 8, 1, 10, 30, tzinfo=datetime.UTC)

    monkeypatch.setenv("KW_VISUAL_REFERENCE_TIME", "not-a-timestamp")
    assert ui_helpers.reference_now().tzinfo == datetime.UTC


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, False),
        (True, True),
        (False, False),
        ([], False),
        (["false", "true"], True),
        (["true", "false"], False),
        ("", False),
        ("false", False),
        ("0", False),
        ("off", False),
        ("true", True),
        ("TRUE", True),
        ("on", True),
        (" On ", True),
        ("1", True),
        ("yes", True),
        ("no", False),
        ("garbage", False),
    ],
)
def test_parse_checkbox(value: Any, expected: bool) -> None:
    assert ui_helpers.parse_checkbox(value) is expected


def test_form_first_and_parse_json_response() -> None:
    values = {"a": ["first", "second"], "empty": []}
    assert ui_helpers.form_first(values, "a") == "first"
    assert ui_helpers.form_first(values, "empty", "fallback") == "fallback"
    assert ui_helpers.form_first(values, "missing", "fallback") == "fallback"

    resp = ui_helpers.hx_navigate_response(
        "/scouts", toast="Saved", severity="success", replace=True, refresh_shell=True
    )
    assert resp.status_code == 200
    assert resp.body == ""
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.headers["HX-Reswap"] == "none"
    assert "HX-Redirect" not in resp.headers
    assert json.loads(resp.headers["HX-Trigger"]) == {
        "kw:navigate": {
            "path": "/scouts",
            "replace": True,
            "toast": "Saved",
            "severity": "success",
            "refreshShell": True,
        }
    }
    assert ui_helpers.parse_json_response(ui_helpers.html_response('{"ok": true}')) == {"ok": True}


def test_render_ui_and_templates_render_safely() -> None:
    res = ui_helpers.render_ui(
        "partials/validation_alert.html",
        status_code=422,
        headers={"X-Custom": "1"},
        cache_control="no-store",
        vary="HX-Request",
        message="<script>alert(1)</script>",
    )
    assert res.status_code == 422
    assert res.headers["Content-Type"] == "text/html; charset=utf-8"
    assert res.headers["X-Custom"] == "1"
    assert res.headers["Cache-Control"] == "no-store"
    assert res.headers["Vary"] == "HX-Request"
    assert 'role="alert"' in res.body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in res.body
    assert "<script>" not in res.body


def test_toast_oob_html() -> None:
    for severity in ("success", "error", "info", "warning"):
        rendered = ui_helpers.toast_oob_html("<img src=x onerror=alert(1)>", severity)
        assert 'id="kw-toast-region"' in rendered
        assert 'hx-swap-oob="innerHTML"' in rendered
        assert f'class="kw-toast kw-callout--{severity}"' in rendered
        assert 'class="kw-toast-message"' in rendered
        assert 'class="kw-icon-btn kw-icon-btn--xs" data-toast-close' in rendered
        assert "&lt;img src=x onerror=alert(1)&gt;" in rendered
        assert "<img" not in rendered

    with pytest.raises(ValueError, match="Unsupported toast severity"):
        ui_helpers.toast_oob_html("oops", "critical")


def test_macros_render_without_xss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # cspell:ignore endcall
    macros_src = Path(__file__).resolve().parents[2] / "src" / "templates" / "partials" / "macros.html"
    tpl_dir = tmp_path / "partials"
    tpl_dir.mkdir()
    (tpl_dir / "macros.html").write_text(macros_src.read_text(encoding="utf-8"), encoding="utf-8")
    consumer = tmp_path / "consumer.html"
    consumer.write_text(
        "{% from 'partials/macros.html' import callout, spinner, page_header, breadcrumbs, empty_state, chip, toast_oob, confirm_dialog_shell %}"
        "{{ callout(msg, severity='warning', title='<b>T</b>') }}"
        "{{ spinner(label=msg, size='sm') }}"
        "{% call page_header(msg, subtitle='sub', back_href='/home') %}<button>Go</button>{% endcall %}"
        "{{ breadcrumbs([{'label': 'Home', 'href': '/home'}, {'label': msg, 'href': '/x'}]) }}"
        "{% call empty_state(msg, message='none') %}<button>Add</button>{% endcall %}"
        "{{ chip(msg, variant='success', icon_name='Check') }}"
        "{{ toast_oob(msg, severity='info') }}"
        "{% call confirm_dialog_shell('dlg', msg, body='Sure?') %}<span>extra</span>{% endcall %}",
        encoding="utf-8",
    )
    env = jinja_utils.build_environment(tmp_path)
    monkeypatch.setattr(jinja_utils, "_default_env", env)
    html = jinja_utils.render_template("consumer.html", msg="<script>x</script>")
    assert "<script>" not in html
    assert "&lt;script&gt;x&lt;/script&gt;" in html
    assert 'role="progressbar"' in html
    assert 'aria-current="page"' in html
    assert 'data-nav="/home"' in html
    assert "kw-icon-btn--edge-start" not in html
    assert "kw-page-header__title--with-subtitle" not in html
    assert 'aria-label="Breadcrumb"' not in html
    assert 'id="kw-toast-region"' in html
    assert 'id="dlg"' in html


def test_ui_helpers_does_not_import_boto3() -> None:
    assert "src.utils.ui_helpers" in sys.modules
    source = Path(ui_helpers.__file__).read_text(encoding="utf-8")
    assert "boto3" not in source
    assert "botocore" not in source


def test_child_request_and_with_toast() -> None:
    base = HttpRequest(
        method="POST",
        path="/api/ui/test",
        raw_path="/api/ui/test",
        path_params={"unitCampaignId": "UC#1"},
        query_params={"old": "1"},
        headers={"hx-request": "true"},
        body_raw="a=1",
        json_body={"a": 1},
        claims={},
        caller_sub="u1",
        caller_account_id="ACCOUNT#u1",
        is_admin=False,
        has_mfa=True,
        is_htmx=True,
        request_id="req-1",
    )
    default_child = ui_helpers.child_request(base)
    assert default_child.path_params == {"unitCampaignId": "UC#1"}
    assert default_child.query_params == {}
    assert default_child.json_body is None
    assert default_child.body_raw == ""

    custom_child = ui_helpers.child_request(
        base,
        path_params={"eventId": "EVENT#1"},
        query_params={"limit": "10"},
        body={"qty": 2},
    )
    assert custom_child.path_params == {"eventId": "EVENT#1"}
    assert custom_child.query_params == {"limit": "10"}
    assert custom_child.json_body == {"qty": 2}
    assert custom_child.body_raw == ""

    resp = ui_helpers.with_toast(ui_helpers.html_response("<div>ok</div>"), "Saved!", severity="warning")
    assert resp.body.startswith("<div>ok</div>")
    assert "kw-callout--warning" in resp.body
    assert "Saved!" in resp.body

    default_resp = ui_helpers.with_toast(ui_helpers.html_response("<div>ok</div>"), "Done")
    assert "kw-callout--success" in default_resp.body


def test_parse_int_field_and_parse_bool_field() -> None:
    from src.utils.errors import AppError, ErrorCode

    assert ui_helpers.parse_int_field({"qty": 5}, "qty", "Quantity") == 5
    assert ui_helpers.parse_int_field({"qty": "  12  "}, "qty", "Quantity", minimum=1, maximum=20) == 12
    assert ui_helpers.parse_int_field({"qty": ["7", "9"]}, "qty", "Quantity") == 7
    assert ui_helpers.parse_int_field({}, "qty", "Quantity", default=0, minimum=0, maximum=10) == 0
    assert ui_helpers.parse_int_field({"qty": "   "}, "qty", "Quantity", default=3) == 3
    assert ui_helpers.parse_int_field({"qty": []}, "qty", "Quantity", default=4) == 4

    for values, kwargs in (
        ({"qty": True}, {}),
        ({"qty": 1.5}, {}),
        ({"qty": "abc"}, {}),
        ({"qty": "   "}, {}),
        ({}, {}),
        ({"qty": 0}, {"minimum": 1}),
        ({"qty": 11}, {"maximum": 10}),
        ({}, {"default": -1, "minimum": 0}),
    ):
        with pytest.raises(AppError) as exc:
            ui_helpers.parse_int_field(values, "qty", "Quantity", **kwargs)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    assert ui_helpers.parse_bool_field({"flag": "on"}, "flag") is True
    assert ui_helpers.parse_bool_field({"flag": ["false", "true"]}, "flag") is True
    assert ui_helpers.parse_bool_field({}, "flag") is False


def test_format_unit_local_datetime() -> None:
    assert ui_helpers.format_unit_local_datetime(None, "America/Denver") == ""
    assert ui_helpers.format_unit_local_datetime("   ", "America/Denver") == ""
    assert ui_helpers.format_unit_local_datetime("not-a-timestamp", "America/Denver") == ""

    assert ui_helpers.format_unit_local_datetime("2026-10-10T15:00:00Z", "America/Denver") == (
        "Oct 10, 2026, 9:00 AM MDT"
    )
    assert ui_helpers.format_unit_local_datetime("2026-10-10T18:30:00Z", "America/Denver") == (
        "Oct 10, 2026, 12:30 PM MDT"
    )
    assert ui_helpers.format_unit_local_datetime("2026-01-15T07:05:00Z", "America/Denver") == (
        "Jan 15, 2026, 12:05 AM MST"
    )
    assert ui_helpers.format_unit_local_datetime("2026-10-10T15:00:00", None) == "Oct 10, 2026, 3:00 PM UTC"
    assert ui_helpers.format_unit_local_datetime("2026-10-10T15:00:00Z", "   ") == "Oct 10, 2026, 3:00 PM UTC"
    assert ui_helpers.format_unit_local_datetime("2026-10-10T15:00:00Z", "Invalid/Timezone") == (
        "Oct 10, 2026, 3:00 PM UTC"
    )


def test_format_iso_datetime_and_date_in_tz() -> None:
    assert ui_helpers.format_iso_datetime_in_tz(None, "America/Denver") == ""
    assert ui_helpers.format_iso_datetime_in_tz("   ", "America/Denver") == ""
    assert ui_helpers.format_iso_datetime_in_tz("2026-02-30T10:00:00Z", "America/Denver") == ""
    assert ui_helpers.format_iso_datetime_in_tz("2026-10-15T20:30:00Z", "America/Denver") == (
        "Oct 15, 2026, 2:30 PM MDT"
    )
    assert ui_helpers.format_iso_datetime_in_tz("2026-10-15T20:30:00", "") == "Oct 15, 2026, 8:30 PM UTC"
    assert ui_helpers.format_iso_datetime_in_tz("2026-10-15T20:30:00+00:00", None) == ("Oct 15, 2026, 8:30 PM UTC")
    assert ui_helpers.format_iso_datetime_in_tz("2026-10-15T20:30:00Z", "Bad/Zone") == ("Oct 15, 2026, 8:30 PM UTC")

    assert ui_helpers.format_iso_date_in_tz(None, "America/Denver") == ""
    assert ui_helpers.format_iso_date_in_tz("bad-date", "America/Denver") == ""
    assert ui_helpers.format_iso_date_in_tz("2026-10-16T05:30:00Z", "America/Denver") == "Oct 15, 2026"
    assert ui_helpers.format_iso_date_in_tz("2026-10-16T05:30:00", "   ") == "Oct 16, 2026"
    assert ui_helpers.format_iso_date_in_tz("2026-10-16T05:30:00Z", "Bad/Zone") == "Oct 16, 2026"
