from __future__ import annotations

from typing import TYPE_CHECKING

from .show_sell_events_ops import (
    cancel_show_and_sell,
    create_show_and_sell,
    get_show_and_sell,
    list_show_and_sells,
    update_show_and_sell,
    update_show_and_sell_slots,
)
from .show_sell_finalize_ops import finalize_show_and_sell, reopen_show_and_sell, save_rounding_draft
from .show_sell_sales_ops import (
    cancel_we_owe,
    create_sale,
    fulfill_we_owe,
    list_we_owe,
    release_we_owe,
    reserve_we_owe,
    update_sale,
    void_sale,
)

# Temporary Wave 1 compat re-exports for ui_show_and_sell.py (removed in Wave 2).
from .show_sell_signups_ops import (
    _load_campaign_by_id as _load_campaign_by_id,
)
from .show_sell_signups_ops import (
    _require_profile_write as _require_profile_write,
)
from .show_sell_signups_ops import (
    cancel_slot_signup as cancel_slot_signup,
)
from .show_sell_signups_ops import (
    confirm_signup_work as confirm_signup_work,
)
from .show_sell_signups_ops import (
    create_slot_signup as create_slot_signup,
)
from .show_sell_signups_ops import (
    list_campaign_opportunities as list_campaign_opportunities,
)
from .show_sell_signups_ops import (
    set_event_allocations as set_event_allocations,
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

# Static routes MUST be registered BEFORE /{showAndSellId}.
_ROUTE_TABLE = (
    ("GET", "/api/v1/show-and-sells/unit-campaigns/{unitCampaignId}", list_show_and_sells),
    ("POST", "/api/v1/show-and-sells/unit-campaigns/{unitCampaignId}", create_show_and_sell),
    ("GET", "/api/v1/show-and-sells/campaigns/{campaignId}/opportunities", list_campaign_opportunities),
    ("GET", "/api/v1/show-and-sells/unit-campaigns/{unitCampaignId}/we-owe", list_we_owe),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/reserve", reserve_we_owe),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/release", release_we_owe),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/fulfill", fulfill_we_owe),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/cancel", cancel_we_owe),
    ("GET", "/api/v1/show-and-sells/{showAndSellId}", get_show_and_sell),
    ("PATCH", "/api/v1/show-and-sells/{showAndSellId}", update_show_and_sell),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/cancel", cancel_show_and_sell),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/slots", update_show_and_sell_slots),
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
