from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from . import show_sell_common as common

if TYPE_CHECKING:  # pragma: no cover
    from src.utils import unit_auth
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.ui_helpers import render_ui
else:  # pragma: no cover
    try:
        from utils import unit_auth
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.ui_helpers import render_ui
    except ModuleNotFoundError:
        from ..utils import unit_auth
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.ui_helpers import render_ui

_NO_STORE = "no-store"


def _unit_campaign_reports_ui(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = unit_auth.verify_unit_campaign_admin(caller_id, req.path_params["unitCampaignId"])
    return render_ui(
        "datasets/unit_campaign_reports.html",
        cache_control=_NO_STORE,
        unit_campaign_id=str(uc["unitCampaignId"]),
        unit_id=str(meta["unitId"]),
        council_need_basis=_council_basis(meta),
    )


def _council_basis(meta: Mapping[str, Any]) -> str:
    raw = meta.get("councilNeedBasis")
    return str(raw) if raw else "PHYSICAL_STOCK"


def _show_and_sell_report_ui(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    return render_ui(
        "datasets/show_and_sell_report.html",
        cache_control=_NO_STORE,
        show_and_sell_id=str(event["showAndSellId"]),
        unit_campaign_id=str(uc["unitCampaignId"]),
    )


_UI_ROUTE_TABLE = (
    ("GET", "/api/ui/datasets/unit-campaigns/{unitCampaignId}/reports", _unit_campaign_reports_ui),
    ("GET", "/api/ui/datasets/show-and-sells/{showAndSellId}/report", _show_and_sell_report_ui),
)


def register_ui_routes(router: Router) -> None:
    for method, pattern, handler in _UI_ROUTE_TABLE:
        router.route(method, pattern, auth="cognito", require_mfa=False, cache_control=_NO_STORE)(handler)
