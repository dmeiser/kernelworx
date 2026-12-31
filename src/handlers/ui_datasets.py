from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from . import show_sell_common as common

if TYPE_CHECKING:  # pragma: no cover
    from src.storage import unit_ledger as ledger
    from src.utils import unit_auth
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.ui_helpers import render_ui
else:  # pragma: no cover
    try:
        from storage import unit_ledger as ledger
        from utils import unit_auth
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.ui_helpers import render_ui
    except ModuleNotFoundError:
        from ..storage import unit_ledger as ledger
        from ..utils import unit_auth
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.ui_helpers import render_ui

_NO_STORE = "no-store"
_EVENT_STATUS_CLASSES = {
    "SCHEDULED": "scheduled",
    "ACTIVE": "active",
    "ENDED": "ended",
    "FINALIZED": "finalized",
    "REOPENED": "reopened",
    "CANCELLED": "cancelled",
}


def _shell_unit_and_campaign(meta: Mapping[str, Any], uc: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    catalog = ledger.load_catalog(str(uc["catalogId"]))
    unit_ctx = {
        "unitId": str(meta["unitId"]),
        "displayName": str(meta.get("displayName", "")),
        "timezone": str(meta.get("timezone", "UTC")),
    }
    campaign_ctx = {
        "unitCampaignId": str(uc["unitCampaignId"]),
        "campaignName": str(uc.get("campaignName", "")),
        "campaignYear": uc.get("campaignYear", ""),
        "catalogName": str(catalog.get("catalogName", "")),
        "isActive": uc.get("isActive", True) is not False,
    }
    return unit_ctx, campaign_ctx


def _unit_campaign_reports_ui(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = unit_auth.verify_unit_campaign_admin(caller_id, req.path_params["unitCampaignId"])
    unit_ctx, campaign_ctx = _shell_unit_and_campaign(meta, uc)
    return render_ui(
        "datasets/unit_campaign_reports.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=campaign_ctx,
        unit_campaign_id=str(uc["unitCampaignId"]),
        unit_id=str(meta["unitId"]),
        council_need_basis=_council_basis(meta),
    )


def _council_basis(meta: Mapping[str, Any]) -> str:
    raw = meta.get("councilNeedBasis")
    return str(raw) if raw else "PHYSICAL_STOCK"


def _valid_version_param(raw: str | None) -> str:
    cleaned = raw.strip() if isinstance(raw, str) else ""
    return cleaned if cleaned.isascii() and cleaned.isdigit() and int(cleaned) >= 1 else ""


def _show_and_sell_report_ui(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    common.assert_event_matches_route_scope(
        event, req.query_params.get("unitId"), req.query_params.get("unitCampaignId")
    )
    unit_ctx, campaign_ctx = _shell_unit_and_campaign(meta, uc)
    event_ctx = common.format_event(event)
    status_class = _EVENT_STATUS_CLASSES.get(str(event_ctx["status"]), "default")
    common.enrich_event_header(event_ctx, unit_ctx["timezone"], status_class=status_class)
    return render_ui(
        "datasets/show_and_sell_report.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=campaign_ctx,
        event=event_ctx,
        show_and_sell_id=str(event["showAndSellId"]),
        unit_campaign_id=str(uc["unitCampaignId"]),
        finalization_version=_valid_version_param(req.query_params.get("version")),
    )


def _campaign_reports_stub(req: HttpRequest) -> HttpResponse:
    return render_ui(
        "datasets/campaign_reports_stub.html",
        cache_control=_NO_STORE,
    )


_UI_ROUTE_TABLE = (
    ("GET", "/api/ui/datasets/campaign-reports", _campaign_reports_stub),
    ("GET", "/api/ui/datasets/unit-campaigns/{unitCampaignId}/reports", _unit_campaign_reports_ui),
    ("GET", "/api/ui/datasets/show-and-sells/{showAndSellId}/report", _show_and_sell_report_ui),
)


def register_ui_routes(router: Router) -> None:
    for method, pattern, handler in _UI_ROUTE_TABLE:
        router.route(method, pattern, auth="cognito", require_mfa=False, cache_control=_NO_STORE)(handler)
