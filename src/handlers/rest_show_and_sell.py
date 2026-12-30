from __future__ import annotations

from typing import TYPE_CHECKING

from .show_sell_events_ops import (
    bulk_generate_show_and_sell_slots,
    cancel_show_and_sell,
    create_show_and_sell,
    delete_show_and_sell_slot,
    get_show_and_sell,
    list_show_and_sells,
    update_show_and_sell,
    update_show_and_sell_slots,
    upsert_show_and_sell_slot,
)
from .show_sell_finalize_ops import finalize_show_and_sell, reopen_show_and_sell, save_rounding_draft
from .show_sell_sales_ops import (
    create_sale,
    fulfill_we_owe,
    list_we_owe,
    release_we_owe,
    reserve_we_owe,
    update_sale,
    void_sale,
)
from .show_sell_signups_ops import (
    cancel_slot_signup,
    confirm_show_and_sell_work,
    confirm_signup_work,
    create_slot_signup,
    list_campaign_opportunities,
    set_event_allocations,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.dynamodb import tables as tables
    from src.utils.http_router import Router
else:  # pragma: no cover
    try:
        from utils.dynamodb import tables as tables
        from utils.http_router import Router
    except ModuleNotFoundError:
        from ..utils.dynamodb import tables as tables
        from ..utils.http_router import Router

router = Router()

# Static routes MUST be registered BEFORE /{showAndSellId}; /slots/bulk BEFORE /slots/{slotId}.
_ROUTE_TABLE = (
    ("GET", "/api/v1/show-and-sells/unit-campaigns/{unitCampaignId}", list_show_and_sells),
    ("POST", "/api/v1/show-and-sells/unit-campaigns/{unitCampaignId}", create_show_and_sell),
    ("GET", "/api/v1/show-and-sells/campaigns/{campaignId}/opportunities", list_campaign_opportunities),
    ("GET", "/api/v1/show-and-sells/unit-campaigns/{unitCampaignId}/we-owe", list_we_owe),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/reserve", reserve_we_owe),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/release", release_we_owe),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/fulfill", fulfill_we_owe),
    ("GET", "/api/v1/show-and-sells/{showAndSellId}", get_show_and_sell),
    ("PATCH", "/api/v1/show-and-sells/{showAndSellId}", update_show_and_sell),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/cancel", cancel_show_and_sell),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/slots", update_show_and_sell_slots),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/slots/bulk", bulk_generate_show_and_sell_slots),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/slots", upsert_show_and_sell_slot),
    ("DELETE", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}", delete_show_and_sell_slot),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/work", confirm_show_and_sell_work),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}/signups", create_slot_signup),
    ("DELETE", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}", cancel_slot_signup),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/work", confirm_signup_work),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/allocations", set_event_allocations),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/sales", create_sale),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/sales/{saleId}", update_sale),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/sales/{saleId}/void", void_sale),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/rounding-draft", save_rounding_draft),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/finalize", finalize_show_and_sell),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/reopen", reopen_show_and_sell),
)
for _method, _pattern, _handler in _ROUTE_TABLE:
    router.route(_method, _pattern, auth="cognito", require_mfa=False, cache_control="no-store")(_handler)

from .ui_show_and_sell import register_ui_routes  # noqa: E402

register_ui_routes(router)

lambda_handler = router.as_lambda_handler()
