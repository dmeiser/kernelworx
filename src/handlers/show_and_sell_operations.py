from __future__ import annotations

from typing import Any, Callable, Dict

from . import unit_common as _uc
from .show_and_sell_allocations import (
    ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
    EVENT_INVENTORY_ALLOCATIONS_FIELD,
    assign_show_and_sell_inventory,
    event_inventory_allocations,
)
from .show_and_sell_events import (
    CANCEL_SHOW_AND_SELL_FIELD,
    CREATE_SHOW_AND_SELL_FIELD,
    SHOW_AND_SELL_FIELD,
    SHOW_AND_SELLS_FIELD,
    UPDATE_SHOW_AND_SELL_FIELD,
    cancel_show_and_sell,
    create_show_and_sell,
    show_and_sell,
    show_and_sells,
    update_show_and_sell,
)
from .show_and_sell_finalization import (
    FINALIZE_SHOW_AND_SELL_FIELD,
    UPDATE_ROUNDING_DRAFT_FIELD,
    finalize_show_and_sell,
    update_rounding_draft,
)
from .show_and_sell_finalization_reads import (
    FINALIZATION_CREDITS_FIELD,
    FINALIZATION_RETURN_LINES_FIELD,
    FINALIZATION_SALE_SNAPSHOTS_FIELD,
    FINALIZATION_WORK_SNAPSHOTS_FIELD,
    SHOW_AND_SELL_FINALIZATION_FIELD,
    SHOW_AND_SELL_FINALIZATIONS_FIELD,
    UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
    UNIT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
    show_and_sell_finalization,
    show_and_sell_finalization_credits,
    show_and_sell_finalization_return_lines,
    show_and_sell_finalization_sale_snapshots,
    show_and_sell_finalization_work_snapshots,
    show_and_sell_finalizations,
    unit_campaign_credit_allocations,
    unit_campaign_pending_allocations,
)
from .show_and_sell_preview import (
    SHOW_AND_SELL_FINALIZATION_PREVIEW_FIELD,
    show_and_sell_finalization_preview,
)
from .show_and_sell_reopening import (
    REOPEN_SHOW_AND_SELL_FIELD,
    reopen_show_and_sell,
)
from .show_and_sell_sales import (
    CORRECT_SALE_FIELD,
    CREATE_SALE_FIELD,
    VOID_SALE_FIELD,
    correct_show_and_sell_sale,
    create_show_and_sell_sale,
    void_show_and_sell_sale,
)
from .show_and_sell_slots import (
    CANCEL_SIGNUP_FIELD,
    CONFIRM_WORK_FIELD,
    DELETE_SLOT_FIELD,
    SHOW_AND_SELL_SALES_FIELD,
    SHOW_AND_SELL_SIGNUPS_FIELD,
    SIGNUP_SCOUT_FIELD,
    UPSERT_SLOT_FIELD,
    cancel_show_and_sell_signup,
    confirm_show_and_sell_work,
    delete_show_and_sell_slot,
    show_and_sell_sales,
    show_and_sell_signups,
    signup_scout_for_show_and_sell_slot,
    upsert_show_and_sell_slot,
)
from .show_and_sell_we_owe import (
    FULFILL_WE_OWE_FIELD,
    SET_WE_OWE_RESERVATION_FIELD,
    WE_OWE_OBLIGATION_FIELD,
    WE_OWE_OBLIGATIONS_FIELD,
    fulfill_we_owe,
    set_we_owe_reservation,
    we_owe_obligation,
    we_owe_obligations,
)

with_error_handling = _uc.with_error_handling
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
route_unit_event = _uc.route_unit_event


_SHOW_AND_SELL_RESOLVERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    CREATE_SHOW_AND_SELL_FIELD: create_show_and_sell,
    UPDATE_SHOW_AND_SELL_FIELD: update_show_and_sell,
    UPDATE_ROUNDING_DRAFT_FIELD: update_rounding_draft,
    FINALIZE_SHOW_AND_SELL_FIELD: finalize_show_and_sell,
    REOPEN_SHOW_AND_SELL_FIELD: reopen_show_and_sell,
    CANCEL_SHOW_AND_SELL_FIELD: cancel_show_and_sell,
    SHOW_AND_SELL_FIELD: show_and_sell,
    SHOW_AND_SELLS_FIELD: show_and_sells,
    ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD: assign_show_and_sell_inventory,
    EVENT_INVENTORY_ALLOCATIONS_FIELD: event_inventory_allocations,
    UPSERT_SLOT_FIELD: upsert_show_and_sell_slot,
    DELETE_SLOT_FIELD: delete_show_and_sell_slot,
    SIGNUP_SCOUT_FIELD: signup_scout_for_show_and_sell_slot,
    CANCEL_SIGNUP_FIELD: cancel_show_and_sell_signup,
    CONFIRM_WORK_FIELD: confirm_show_and_sell_work,
    SHOW_AND_SELL_SALES_FIELD: show_and_sell_sales,
    SHOW_AND_SELL_FINALIZATION_PREVIEW_FIELD: show_and_sell_finalization_preview,
    SHOW_AND_SELL_FINALIZATIONS_FIELD: show_and_sell_finalizations,
    SHOW_AND_SELL_FINALIZATION_FIELD: show_and_sell_finalization,
    FINALIZATION_SALE_SNAPSHOTS_FIELD: show_and_sell_finalization_sale_snapshots,
    FINALIZATION_WORK_SNAPSHOTS_FIELD: show_and_sell_finalization_work_snapshots,
    FINALIZATION_RETURN_LINES_FIELD: show_and_sell_finalization_return_lines,
    FINALIZATION_CREDITS_FIELD: show_and_sell_finalization_credits,
    UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD: unit_campaign_credit_allocations,
    UNIT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD: unit_campaign_pending_allocations,
    SHOW_AND_SELL_SIGNUPS_FIELD: show_and_sell_signups,
    CREATE_SALE_FIELD: create_show_and_sell_sale,
    CORRECT_SALE_FIELD: correct_show_and_sell_sale,
    VOID_SALE_FIELD: void_show_and_sell_sale,
    WE_OWE_OBLIGATION_FIELD: we_owe_obligation,
    WE_OWE_OBLIGATIONS_FIELD: we_owe_obligations,
    SET_WE_OWE_RESERVATION_FIELD: set_we_owe_reservation,
    FULFILL_WE_OWE_FIELD: fulfill_we_owe,
}


@with_error_handling(error_message="Failed to process the Unit request")
def handle_show_and_sell_operation(event: Dict[str, Any], context: Any) -> Any:
    return route_unit_event(event, _SHOW_AND_SELL_RESOLVERS)
