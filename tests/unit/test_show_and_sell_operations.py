"""Unit tests for the Show & Sell operations router and its storage primitives.

The router serves three reads -- the unit campaign's event list, the schedule
view, and the scout opportunity list -- plus four replay-guarded event-lifecycle
mutations (create/update/cancel/assign-inventory) and delegates the four
schedule mutations unchanged. These tests ride moto's in-memory DynamoDB
through the conftest ``dynamodb_table`` fixture and drive every branch of
``show_and_sell_operations`` and ``show_and_sell_store``: the idempotency and
optimistic-lock guards of every mutation, the participant-safe projections,
the allocation sweep-line warnings and conflicts, and the pure store helpers.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

from src.handlers import show_and_sell_operations as ops
from src.handlers import show_and_sell_schedule_ops as schedule_ops
from src.handlers import show_and_sell_store as store
from src.storage import uow
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-1"
SUB = "caller-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
# A second, grant-less caller: the scout participant whose own profile is the
# only write proof the non-admin signup/cancel paths accept.
SCOUT_SUB = "scout-sub-1"
SCOUT_DB_CALLER = f"ACCOUNT#{SCOUT_SUB}"
SCOUT_PROFILE = "PROFILE#scout-1"
PROFILE_ID = "PROFILE#p1"
OTHER_PROFILE = "PROFILE#p2"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
CATALOG_ID = "CATALOG#cat-1"
PRODUCT = "PROD#widget-1"
OTHER_PRODUCT = "PROD#widget-2"
UC_ID = "UC#unit-1#row-1"
UC_SK = "UC#row-1"
# ledger_pk() keeps the UC#-prefixed spelling as-is, so the ledger partition
# key of this campaign is the campaign id itself.
LEDGER_PK = UC_ID
JOIN_PK = f"CAMPAIGN_JOIN#{CAMPAIGN_ID}"
GUARD_SK = "GUARD"
# Far-future and far-past windows keep the effective-status derivations stable
# against the wall clock; the ACTIVE-window tests compute around ``now``.
F_0900 = "2099-01-10T09:00:00.000000Z"
F_1000 = "2099-01-10T10:00:00.000000Z"
F_1100 = "2099-01-10T11:00:00.000000Z"
F_1200 = "2099-01-10T12:00:00.000000Z"
F_1300 = "2099-01-10T13:00:00.000000Z"
F_1330 = "2099-01-10T13:30:00.000000Z"
F_1400 = "2099-01-10T14:00:00.000000Z"
F_1500 = "2099-01-10T15:00:00.000000Z"
F_1600 = "2099-01-10T16:00:00.000000Z"
F_1700 = "2099-01-10T17:00:00.000000Z"
FAR_FUTURE = "2099-03-01T09:00:00.000000Z"
FAR_END = "2099-03-01T12:00:00.000000Z"
P_0900 = "2000-01-10T09:00:00.000000Z"
P_1000 = "2000-01-10T10:00:00.000000Z"
P_1100 = "2000-01-10T11:00:00.000000Z"
P_1200 = "2000-01-10T12:00:00.000000Z"
FEB_FUTURE = "2099-02-01T09:00:00.000000Z"
FEB_END = "2099-02-01T12:00:00.000000Z"
SEED_TS = "2026-01-01T00:00:00.000000Z"
QUEUE_TS = "2026-01-10T00:00:00.000000Z"
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")

# The router unwraps a mutation's payload from ``arguments["input"]``; these
# three query fields take their arguments at the top level instead.
_QUERY_FIELDS = frozenset({"unitCampaignShowAndSells", "showAndSellSchedule", "scoutCampaignOpportunities"})


def _event(field: str, arguments: Optional[Dict[str, Any]] = None, sub: str = SUB) -> Dict[str, Any]:
    """A minimal AppSync event for one Show & Sell field, wrapped the way the router expects."""
    raw = arguments if arguments is not None else {}
    payload: Dict[str, Any] = raw if field in _QUERY_FIELDS else {"input": raw}
    return {"arguments": payload, "identity": {"sub": sub}, "info": {"fieldName": field}}


def _call(field: str, arguments: Optional[Dict[str, Any]] = None, sub: str = SUB) -> Any:
    """Dispatch one field through the decorated router handler."""
    return ops.lambda_handler(_event(field, arguments, sub), None)


def _expect_app_error(code: str, call: Callable[[], Any]) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == code
    return raised.value


def _expect_error(code: str, result: Any) -> str:
    """Assert a structured error payload and return its message."""
    assert isinstance(result, dict)
    assert result["__isError"] is True
    assert result["errorCode"] == code
    return str(result["message"])


def _assert_canonical_ts(ts: Any) -> None:
    """The ledger stamps canonical UTC instants; assert the shape, not the value."""
    assert isinstance(ts, str)
    assert _CANONICAL_TS.match(ts), f"not a canonical UTC instant: {ts!r}"


def _now_window() -> Tuple[str, str]:
    """A canonical window straddling ``now``: an event inside it derives ACTIVE."""
    moment = datetime.now(timezone.utc)
    return store.canonical_utc_iso(moment - timedelta(hours=1)), store.canonical_utc_iso(moment + timedelta(hours=1))


def _seed_metadata(
    *,
    split_default: str = "TIME_WORKED",
    timezone: str = "America/Chicago",
    display_name: Optional[str] = None,
    payment_methods: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Seed the unit's METADATA row (admin gate, split default, scout display fields)."""
    item: Dict[str, Any] = {
        "pk": f"UNIT#{UNIT}",
        "sk": "METADATA",
        "unitType": "Pack",
        "unitNumber": 12,
        "adminCount": 1,
        "timezone": timezone,
        "splitDefault": split_default,
    }
    if display_name is not None:
        item["displayName"] = display_name
    if payment_methods is not None:
        item["paymentMethods"] = payment_methods
    tables.units.put_item(Item=item)


def _seed_grant() -> None:
    """Seed the caller's admin GRANT row."""
    tables.units.put_item(
        Item={"pk": f"UNIT#{UNIT}", "sk": f"GRANT#{DB_CALLER}", "accountId": DB_CALLER, "unitId": UNIT, "role": "ADMIN"}
    )


def _seed_uc_row() -> None:
    """Seed the unit-campaign row the ledger context loads."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "catalogId": CATALOG_ID,
            "campaignName": "Spring Festival",
            "isActive": True,
            "version": 1,
        }
    )


def _seed_catalog(*, products: Optional[List[Dict[str, Any]]] = None) -> None:
    """Seed the campaign's catalog row; products may be omitted entirely."""
    item: Dict[str, Any] = {"catalogId": CATALOG_ID}
    if products is not None:
        item["products"] = products
    tables.catalogs.put_item(Item=item)


def _default_products() -> List[Dict[str, Any]]:
    """The two-product catalog every full stack sells from."""
    return [
        {"productId": PRODUCT, "productName": "Widget", "priceCents": 1500},
        {"productId": OTHER_PRODUCT, "productName": "Gadget", "priceCents": 2500},
    ]


def _seed_profile(*, seller_name: Any = "Sam Seller", profile_id: str = PROFILE_ID, owner: str = DB_CALLER) -> None:
    """Seed a profiles row for the seller-name lookups and the profile-access checks."""
    item: Dict[str, Any] = {"ownerAccountId": owner, "profileId": profile_id}
    if seller_name is not None:
        item["sellerName"] = seller_name
    tables.profiles.put_item(Item=item)


def _seed_join_guard(*, active_uc_id: str = UC_ID) -> None:
    """Seed the seller campaign's join GUARD row (the campaign -> unit-campaign pointer)."""
    item: Dict[str, Any] = {"pk": JOIN_PK, "sk": GUARD_SK}
    if active_uc_id:
        item["activeUnitCampaignId"] = active_uc_id
    tables.units.put_item(Item=item)


def _seed_seller_campaign(*, profile_id: str = PROFILE_ID, campaign_name: str = "Fall Festival") -> None:
    """Seed the seller's campaigns row behind the campaignId-index GSI."""
    tables.campaigns.put_item(
        Item={
            "profileId": profile_id,
            "campaignId": CAMPAIGN_ID,
            "campaignName": campaign_name,
            "catalogId": CATALOG_ID,
        }
    )


def _seed_full_stack() -> None:
    """Seed everything the unit-admin ledger context resolves: unit, grant, campaign, catalog, profile."""
    _seed_metadata()
    _seed_grant()
    _seed_uc_row()
    _seed_catalog(products=_default_products())
    _seed_profile()


def _seed_balance(*, kernel: int = 0, sold: int = 0, version: int = 0, product_id: str = PRODUCT) -> None:
    """Seed the product's balance row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{product_id}",
            "productId": product_id,
            "kernelPhysicalQty": kernel,
            "soldInPossessionQty": sold,
            "councilOnOrderQty": 0,
            "version": version,
            "updatedAt": SEED_TS,
        }
    )


def _slot(
    slot_id: str, start_at: str, end_at: str, *, capacity: int, active_count: int = 0, label: Optional[str] = None
) -> Dict[str, Any]:
    """One stored slot dict in the event-row shape."""
    slot: Dict[str, Any] = {
        "slotId": slot_id,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": capacity,
        "activeCount": active_count,
        "version": 1,
    }
    if label is not None:
        slot["label"] = label
    return slot


def _seed_event(
    event_id: str,
    *,
    start_at: str = F_1200,
    end_at: str = F_1500,
    status: str = "SCHEDULED",
    version: int = 1,
    slots: Optional[List[Dict[str, Any]]] = None,
    product_ids: Optional[List[str]] = None,
    location_name: str = "Community Hall",
    address: Optional[str] = None,
    split_method: str = "EQUAL",
    we_owe: bool = False,
    latest_finalization_id: Optional[str] = None,
) -> None:
    """Seed one EVENT# row plus its locating POINTER row; slots/productIds/address ride only when given."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"EVENT#{event_id}",
        "showAndSellId": event_id,
        "unitId": UNIT,
        "unitCampaignId": UC_ID,
        "locationName": location_name,
        "startAt": start_at,
        "endAt": end_at,
        "status": status,
        "splitMethod": split_method,
        "weOweEnabled": we_owe,
        "version": version,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if address is not None:
        item["address"] = address
    if slots is not None:
        item["slots"] = slots
    if product_ids is not None:
        item["productIds"] = product_ids
    if latest_finalization_id is not None:
        item["latestFinalizationId"] = latest_finalization_id
    tables.unit_campaign_ledger.put_item(Item=item)
    tables.unit_campaign_ledger.put_item(
        Item={"pk": f"EVENT_LOOKUP#{event_id}", "sk": "POINTER", "unitId": UNIT, "unitCampaignId": UC_ID}
    )


def _seed_alloc(
    event_id: str,
    *,
    product_id: str = PRODUCT,
    status: str = "OPEN",
    allocated: int = 0,
    sold: int = 0,
    released: int = 0,
    remaining: int = 0,
    version: int = 1,
    start_at: str = F_1200,
    end_at: str = F_1500,
) -> None:
    """Seed one ALLOC#<productId>#<eventId> row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"ALLOC#{product_id}#{event_id}",
            "productId": product_id,
            "showAndSellId": event_id,
            "unitCampaignId": UC_ID,
            "status": status,
            "allocatedQty": allocated,
            "soldQty": sold,
            "releasedQty": released,
            "remainingQty": remaining,
            "version": version,
            "startAt": start_at,
            "endAt": end_at,
            "updatedAt": SEED_TS,
        }
    )


def _seed_signup(
    event_id: str,
    slot_id: str,
    profile_id: str,
    *,
    status: str = "ACTIVE",
    actual_minutes: int = 0,
    version: int = 1,
    slot_start: str = F_1200,
    slot_end: str = F_1330,
    confirmed_at: Optional[str] = None,
) -> None:
    """Seed one SIGNUP# row in the ledger."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"SIGNUP#{event_id}#{slot_id}#{profile_id}",
        "status": status,
        "actualMinutes": actual_minutes,
        "version": version,
        "campaignId": CAMPAIGN_ID,
        "profileId": profile_id,
        "showAndSellId": event_id,
        "slotId": slot_id,
        "unitCampaignId": UC_ID,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if confirmed_at is not None:
        item["confirmedAt"] = confirmed_at
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_commitment(profile_id: str, event_id: str, slot_id: str, *, start_at: str, end_at: str) -> None:
    """Seed one ACTIVE commitment row for a scout's slot window."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{profile_id}",
            "sk": f"COMMIT#{start_at}#{event_id}#{slot_id}",
            "status": "ACTIVE",
            "startAt": start_at,
            "endAt": end_at,
            "showAndSellId": event_id,
            "slotId": slot_id,
        }
    )


def _seed_membership(*, profile_id: str = PROFILE_ID, campaign_id: str = CAMPAIGN_ID) -> None:
    """Seed one ACTIVE membership row tying a scout profile to the unit campaign."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"{UC_SK}#MEMBER#{profile_id}",
            "profileId": profile_id,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "campaignId": campaign_id,
            "status": "ACTIVE",
            "version": 1,
        }
    )


def _seed_scout_stack() -> None:
    """The grant-less scout stack: unit metadata + campaign row, the scout's own
    profile row, and their membership -- no admin grant for ``SCOUT_SUB``.
    """
    _seed_metadata()
    _seed_uc_row()
    tables.profiles.put_item(
        Item={"ownerAccountId": SCOUT_DB_CALLER, "profileId": SCOUT_PROFILE, "sellerName": "Scout Sam"}
    )
    _seed_membership(profile_id=SCOUT_PROFILE)


def _seed_sale(event_id: str, sale_id: str, *, status: str = "ACTIVE", we_owe_qty: int = 0) -> None:
    """Seed one SALE#<eventId>#<saleId> row carrying a single We Owe line item."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"SALE#{event_id}#{sale_id}",
        "saleId": sale_id,
        "showAndSellId": event_id,
        "saleAt": SEED_TS,
        "status": status,
        "revision": 1,
        "totalCents": 1500,
        "version": 1,
        "buyerName": "Sam Buyer",
        "lineItems": [{"productId": PRODUCT, "weOweQty": we_owe_qty, "immediateQty": 1, "subtotalCents": 1500}],
    }
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_obligation(
    event_id: str, we_owe_id: str, *, status: str = "OPEN", close_reason: Optional[str] = None, remaining: int = 5
) -> None:
    """Seed one WE_OWE# obligation row tied to the event.

    The status rides the domain vocabulary (OPEN blocks a cancel; CLOSED with
    a FULFILLED/CANCELLED close reason does not), and ``remaining`` mirrors the
    quantity the status implies so the row reads like a real obligation.
    """
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"WE_OWE#{we_owe_id}",
        "weOweId": we_owe_id,
        "showAndSellId": event_id,
        "productId": PRODUCT,
        "status": status,
        "remainingQty": remaining,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if close_reason is not None:
        item["closeReason"] = close_reason
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_finalization(
    event_id: str,
    *,
    version_number: int = 1,
    status: str = "APPROVED",
    return_lines: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Seed one FINAL#<eventId>#<version> row carrying the given reconciliation lines.

    Each line's ``varianceQty`` is the incremental physical adjustment the
    finalization applied to its product's BAL# row, so the guard's net-per-
    product sum is exactly what these rows record.
    """
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"FINAL#{event_id}#{version_number:04d}",
        "finalizationId": f"final-{event_id}-{version_number}",
        "showAndSellId": event_id,
        "unitCampaignId": UC_ID,
        "versionNumber": version_number,
        "status": status,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if return_lines is not None:
        item["returnLines"] = return_lines
    tables.unit_campaign_ledger.put_item(Item=item)


def _ledger_row(sk: str) -> Optional[Dict[str, Any]]:
    """Read one base-table ledger row under the campaign partition; None when missing."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(Key={"pk": LEDGER_PK, "sk": sk}).get("Item")
    return item


def _lookup_row(event_id: str) -> Optional[Dict[str, Any]]:
    """Read the EVENT_LOOKUP#<id>/POINTER row that locates one event."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": f"EVENT_LOOKUP#{event_id}", "sk": "POINTER"}
    ).get("Item")
    return item


def _guard_row(profile_id: str) -> Optional[Dict[str, Any]]:
    """Read one scout's GUARD version row."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": f"SCOUT_COMMIT#{profile_id}", "sk": "GUARD"}
    ).get("Item")
    return item


def _idem_marker(operation: str, idem_key: str) -> Optional[Dict[str, Any]]:
    """Read the caller's idempotency marker row (scope is the idempotency key)."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": f"IDEM#{DB_CALLER}#{operation}#{idem_key}", "sk": "IDEM"}
    ).get("Item")
    return item


def _movements() -> List[Dict[str, Any]]:
    """Every MOV# row in the campaign's ledger partition."""
    return tables.unit_campaign_ledger.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
        ExpressionAttributeValues={":pk": LEDGER_PK, ":p": "MOV#"},
    ).get("Items", [])


def _event_rows() -> List[Dict[str, Any]]:
    """Every EVENT# row in the campaign's ledger partition."""
    return tables.unit_campaign_ledger.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
        ExpressionAttributeValues={":pk": LEDGER_PK, ":p": "EVENT#"},
    ).get("Items", [])


def _create_input(*, key: str = "create-1", **overrides: Any) -> Dict[str, Any]:
    """A createShowAndSell payload with the given overrides applied."""
    args: Dict[str, Any] = {
        "unitCampaignId": UC_ID,
        "startAt": F_1200,
        "endAt": F_1500,
        "locationName": "Community Hall",
        "idempotencyKey": key,
    }
    args.update(overrides)
    return args


def _update_input(event_id: str, *, key: str, expected: int = 1, **overrides: Any) -> Dict[str, Any]:
    """An updateShowAndSell payload with the given overrides applied."""
    args: Dict[str, Any] = {"showAndSellId": event_id, "expectedVersion": expected, "idempotencyKey": key}
    args.update(overrides)
    return args


def _cancel_input(
    event_id: str, *, key: str, expected: int = 1, reason: Optional[str] = "rain canceled the fair"
) -> Dict[str, Any]:
    """A cancelShowAndSell payload; a None reason omits the field entirely (the reason is optional)."""
    args: Dict[str, Any] = {"showAndSellId": event_id, "expectedVersion": expected, "idempotencyKey": key}
    if reason is not None:
        args["reason"] = reason
    return args


def _assign_input(
    event_id: str, *, key: str, expected: int = 1, quantity: int = 4, product_id: str = PRODUCT
) -> Dict[str, Any]:
    """An assignShowAndSellInventory payload carrying a one-product batch."""
    return {
        "showAndSellId": event_id,
        "expectedVersion": expected,
        "items": [{"productId": product_id, "quantity": quantity}],
        "idempotencyKey": key,
    }


def _signup_input(
    event_id: str,
    *,
    key: str = "signup-1",
    profile: str = "p1",
    slot: str = "slot-1",
    campaign: str = "camp-1",
) -> Dict[str, Any]:
    """signupScoutForShowAndSellSlot arguments for one scout slot."""
    return {
        "showAndSellId": event_id,
        "profileId": profile,
        "campaignId": campaign,
        "slotId": slot,
        "idempotencyKey": key,
    }


def _cancel_signup_input(
    event_id: str,
    *,
    key: str = "cancel-signup-1",
    expected: int = 1,
    profile: str = "p1",
    slot: str = "slot-1",
) -> Dict[str, Any]:
    """cancelShowAndSellSignup arguments for one scout signup."""
    return {
        "showAndSellId": event_id,
        "profileId": profile,
        "slotId": slot,
        "expectedVersion": expected,
        "idempotencyKey": key,
    }


def _confirm_work_input(
    event_id: str,
    *,
    key: str = "confirm-1",
    expected: int = 1,
    work: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """confirmShowAndSellWork arguments; the default confirms one zero-minute entry."""
    return {
        "showAndSellId": event_id,
        "work": work if work is not None else [{"slotId": "slot-1", "profileId": "p1", "actualMinutes": 0}],
        "expectedVersion": expected,
        "idempotencyKey": key,
    }


def _create_slots_input(
    event_id: str,
    *,
    key: str = "slots-1",
    expected: int = 1,
    items: Any = None,
) -> Dict[str, Any]:
    """createShowAndSellSlots arguments; the default carries three one-hour slots
    inside the default three-hour event window.
    """
    default_items: List[Dict[str, Any]] = [
        {"label": "Morning", "startAt": F_1200, "endAt": F_1300, "capacity": 5},
        {"startAt": F_1300, "endAt": F_1400, "capacity": 3},
        {"label": "  Afternoon  ", "startAt": F_1400, "endAt": F_1500, "capacity": 2},
    ]
    return {
        "showAndSellId": event_id,
        "slots": items if items is not None else default_items,
        "expectedEventVersion": expected,
        "idempotencyKey": key,
    }


def _scout_input(*, include_past: Optional[bool] = None) -> Dict[str, Any]:
    """A scoutCampaignOpportunities payload; includePast rides only when given."""
    args: Dict[str, Any] = {"campaignId": "camp-1"}
    if include_past is not None:
        args["includePast"] = include_past
    return args


class TestStorePureHelpers:
    """The pure store helpers: int coercion, the non-negative guard, key shapes, version clauses."""

    def test_int_of_variants(self) -> None:
        assert store._int_of(True) == 0  # bool is not a quantity
        assert store._int_of(False) == 0
        assert store._int_of(7) == 7
        assert store._int_of(Decimal("7")) == 7
        assert store._int_of("7") == 0
        assert store._int_of(None) == 0
        assert store._int_of(3.5) == 0

    def test_require_non_neg_int(self) -> None:
        assert store._require_non_neg_int(0, "expectedVersion") == 0
        assert store._require_non_neg_int(5, "expectedVersion") == 5
        for raw in (True, -1, "5", 2.5, None):
            error = _expect_app_error(
                ErrorCode.INVALID_INPUT, lambda raw=raw: store._require_non_neg_int(raw, "expectedVersion")
            )
            assert error.message == "expectedVersion must be a non-negative integer"

    def test_key_helper_shapes(self) -> None:
        assert store._event_key(LEDGER_PK, "evt-1") == {"pk": LEDGER_PK, "sk": "EVENT#evt-1"}
        assert store._lookup_key("evt-1") == {"pk": "EVENT_LOOKUP#evt-1", "sk": "POINTER"}
        assert store._alloc_sk(PRODUCT, "evt-1") == f"ALLOC#{PRODUCT}#evt-1"
        assert store._signup_sk("evt-1", "s1", PROFILE_ID) == f"SIGNUP#evt-1#s1#{PROFILE_ID}"
        assert store._signup_key(LEDGER_PK, "evt-1", "s1", PROFILE_ID) == {
            "pk": LEDGER_PK,
            "sk": f"SIGNUP#evt-1#s1#{PROFILE_ID}",
        }
        assert store._commit_pk(PROFILE_ID) == f"SCOUT_COMMIT#{PROFILE_ID}"
        assert store._commit_sk(QUEUE_TS, "evt-1", "s1") == f"COMMIT#{QUEUE_TS}#evt-1#s1"
        assert store._guard_key(PROFILE_ID) == {"pk": f"SCOUT_COMMIT#{PROFILE_ID}", "sk": "GUARD"}
        assert store._bal_sk(PRODUCT) == f"BAL#{PRODUCT}"
        assert store._mov_sk(QUEUE_TS, "m1") == f"MOV#{QUEUE_TS}#m1"

    def test_version_clause_zero_and_positive(self) -> None:
        assert store._version_clause(0) == "(attribute_not_exists(#v) OR #v = :expectedVersion)"
        assert store._version_clause(3) == "#v = :expectedVersion"

    def test_now_canonical(self) -> None:
        _assert_canonical_ts(store._now_canonical())


class _FakeLedger:
    """A stand-in ledger table whose query() serves canned pages in order."""

    def __init__(self, pages: List[Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]]) -> None:
        self._pages = list(pages)
        self.seen: List[Dict[str, Any]] = []

    def query(self, **kwargs: Any) -> Dict[str, Any]:
        self.seen.append(kwargs)
        items, key = self._pages.pop(0)
        response: Dict[str, Any] = {"Items": items}
        if key is not None:
            response["LastEvaluatedKey"] = key
        return response


class TestStorePrefixRowsPagination:
    """The prefix query walks LastEvaluatedKey pages to completion."""

    def test_collects_across_pages(self, monkeypatch: pytest.MonkeyPatch) -> None:
        pages: List[Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]] = [
            (
                [{"pk": LEDGER_PK, "sk": "EVENT#1"}, {"pk": LEDGER_PK, "sk": "EVENT#2"}],
                {"pk": LEDGER_PK, "sk": "EVENT#2"},
            ),
            ([{"pk": LEDGER_PK, "sk": "EVENT#3"}], None),
        ]
        fake = _FakeLedger(pages)
        monkeypatch.setattr(store, "_ledger", lambda: fake)
        rows = store._prefix_rows(LEDGER_PK, "EVENT#")
        assert [row["sk"] for row in rows] == ["EVENT#1", "EVENT#2", "EVENT#3"]
        assert fake.seen[0]["KeyConditionExpression"] == "pk = :pk AND begins_with(sk, :prefix)"
        assert fake.seen[0]["ConsistentRead"] is True
        assert "ExclusiveStartKey" not in fake.seen[0]
        assert fake.seen[1]["ExclusiveStartKey"] == {"pk": LEDGER_PK, "sk": "EVENT#2"}
        assert fake.seen[1]["KeyConditionExpression"] == fake.seen[0]["KeyConditionExpression"]


class TestStoreQueueBuilders:
    """The queue builders: the version-guarded event update, the slots rewrite, and the guard bump."""

    def _queued_update(self, build: Callable[[Any], None]) -> Dict[str, Any]:
        """Queue one write through a fresh unit and return the queued Update operation."""
        unit = uow.TransactUnitOfWork()
        build(unit)
        return unit._items[0]["Update"]

    def test_fields_update_empty_and_populated(self) -> None:
        empty = self._queued_update(
            lambda unit: store._queue_event_fields_update(unit, LEDGER_PK, "evt-1", {}, 0, QUEUE_TS)
        )
        assert empty["UpdateExpression"] == "SET #updatedAt = :now, #v = #v + :one"
        assert empty["ConditionExpression"] == "(attribute_not_exists(#v) OR #v = :expectedVersion)"
        assert empty["ExpressionAttributeNames"]["#v"] == "version"
        assert empty["ExpressionAttributeValues"][":expectedVersion"] == {"N": "0"}
        populated = self._queued_update(
            lambda unit: store._queue_event_fields_update(
                unit, LEDGER_PK, "evt-1", {"locationName": "Hall A"}, 2, QUEUE_TS
            )
        )
        assert populated["UpdateExpression"] == "SET #locationName = :locationName, #updatedAt = :now, #v = #v + :one"
        assert populated["ConditionExpression"] == "#v = :expectedVersion"
        assert populated["ExpressionAttributeNames"]["#locationName"] == "locationName"
        assert populated["ExpressionAttributeValues"][":locationName"] == {"S": "Hall A"}
        assert populated["Key"] == {"pk": {"S": LEDGER_PK}, "sk": {"S": "EVENT#evt-1"}}

    def test_slots_version_update(self) -> None:
        operation = self._queued_update(
            lambda unit: store._queue_event_slots_version(unit, LEDGER_PK, "evt-1", [{"slotId": "s1"}], 1, QUEUE_TS)
        )
        assert "#slots = :slots" in operation["UpdateExpression"]
        assert operation["ConditionExpression"] == "#v = :expectedVersion"
        assert operation["ExpressionAttributeValues"][":slots"]["L"][0]["M"]["slotId"] == {"S": "s1"}

    def test_guard_bump(self) -> None:
        operation = self._queued_update(lambda unit: store._queue_commit_guard_bump(unit, PROFILE_ID, 0, QUEUE_TS))
        assert operation["UpdateExpression"] == "SET #v = if_not_exists(#v, :zero) + :one, #updatedAt = :now"
        assert operation["ConditionExpression"] == "(attribute_not_exists(#v) OR #v = :expectedVersion)"
        assert operation["Key"] == {"pk": {"S": f"SCOUT_COMMIT#{PROFILE_ID}"}, "sk": {"S": "GUARD"}}
        assert operation["ExpressionAttributeValues"][":expectedVersion"] == {"N": "0"}


class TestStoreCommitRowsAndGuards:
    """The scout commitment reads: the paginated COMMIT# rows and the GUARD version."""

    def test_commit_rows_and_guard_versions(self, dynamodb_table: Any) -> None:
        assert store._read_commit_guard(PROFILE_ID) == {}  # never bumped
        assert store._guard_version(PROFILE_ID) == 0
        assert store._commit_rows(PROFILE_ID) == []
        tables.unit_campaign_ledger.put_item(
            Item={"pk": f"SCOUT_COMMIT#{PROFILE_ID}", "sk": "GUARD", "version": 3, "updatedAt": SEED_TS}
        )
        assert store._guard_version(PROFILE_ID) == 3
        assert store._read_commit_guard(PROFILE_ID)["version"] == 3
        tables.unit_campaign_ledger.put_item(
            Item={"pk": f"SCOUT_COMMIT#{PROFILE_ID}", "sk": f"COMMIT#{F_1200}#evt-1#s1", "status": "ACTIVE"}
        )
        tables.unit_campaign_ledger.put_item(
            Item={"pk": f"SCOUT_COMMIT#{PROFILE_ID}", "sk": f"COMMIT#{F_1330}#evt-1#s2", "status": "ACTIVE"}
        )
        rows = store._commit_rows(PROFILE_ID)
        assert [row["sk"] for row in rows] == [f"COMMIT#{F_1200}#evt-1#s1", f"COMMIT#{F_1330}#evt-1#s2"]


class TestStoreEventBundle:
    """The missing-row arcs of ``_load_event_bundle`` and the admin context stacked on top."""

    def test_missing_pointer_and_missing_event(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: store._load_event_bundle("evt-gone"))
        assert error.message == "Show & Sell event not found"
        tables.unit_campaign_ledger.put_item(
            Item={"pk": "EVENT_LOOKUP#evt-orphan", "sk": "POINTER", "unitId": UNIT, "unitCampaignId": UC_ID}
        )
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: store._load_event_bundle("evt-orphan"))
        assert error.message == "Show & Sell event not found"

    def test_missing_metadata(self, dynamodb_table: Any) -> None:
        _seed_uc_row()  # the campaign row exists; only the METADATA row is missing
        tables.unit_campaign_ledger.put_item(
            Item={"pk": "EVENT_LOOKUP#evt-no-meta", "sk": "POINTER", "unitId": UNIT, "unitCampaignId": UC_ID}
        )
        tables.unit_campaign_ledger.put_item(
            Item={"pk": LEDGER_PK, "sk": "EVENT#evt-no-meta", "showAndSellId": "evt-no-meta", "status": "SCHEDULED"}
        )
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: store._load_event_bundle("evt-no-meta"))
        assert error.message == "Unit not found"

    def test_happy_path_and_admin_context(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-1")
        tables.unit_campaign_ledger.put_item(
            Item={"pk": "EVENT_LOOKUP#evt-1", "sk": "POINTER", "unitId": UNIT, "unitCampaignId": UC_ID}
        )
        bundle = store._load_event_bundle("evt-1")
        assert bundle["event"]["showAndSellId"] == "evt-1"
        assert bundle["unitId"] == UNIT
        assert bundle["ucSk"] == UC_SK
        assert bundle["ucId"] == UC_ID
        assert bundle["catalogId"] == CATALOG_ID
        assert bundle["metadata"]["unitType"] == "Pack"
        assert bundle["pk"] == LEDGER_PK
        admin = store._event_admin_context("evt-1", SUB)
        assert admin["event"]["showAndSellId"] == "evt-1"
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: store._event_admin_context("evt-1", "other-sub"))
        assert error.message == "Unit not found"


class TestStoreUnitCampaignContext:
    """The unit-campaign context: the happy path, a malformed id, and the non-admin gate."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        ctx = store._unit_campaign_context(UC_ID, SUB)
        assert ctx["unitId"] == UNIT
        assert ctx["ucSk"] == UC_SK
        assert ctx["ucId"] == UC_ID
        assert ctx["catalogId"] == CATALOG_ID
        assert ctx["metadata"]["unitType"] == "Pack"
        assert ctx["pk"] == LEDGER_PK

    def test_invalid_id(self) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: store._unit_campaign_context("unit-1", SUB))
        assert error.message == "Invalid unit campaign id"

    def test_non_admin(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: store._unit_campaign_context(UC_ID, "other-sub"))
        assert error.message == "Unit not found"


class TestStoreWriteAuthorization:
    """``_authorize_unit_or_profile_write``: admin, owner fallback, foreign caller, blank unit id."""

    def test_admin_short_circuits(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        assert store._authorize_unit_or_profile_write(UNIT, PROFILE_ID, SUB) is True

    def test_owner_without_grant_falls_back(self, dynamodb_table: Any) -> None:
        _seed_profile()  # the caller owns the profile but holds no grant on the unit
        assert store._authorize_unit_or_profile_write(UNIT, PROFILE_ID, SUB) is False

    def test_foreign_caller_is_forbidden(self, dynamodb_table: Any) -> None:
        _seed_profile(profile_id=OTHER_PROFILE, owner="ACCOUNT#someone-else")
        error = _expect_app_error(
            ErrorCode.FORBIDDEN, lambda: store._authorize_unit_or_profile_write(UNIT, OTHER_PROFILE, SUB)
        )
        assert error.message == "You do not have WRITE access to this profile"

    def test_blank_unit_id_reraises(self) -> None:
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: store._authorize_unit_or_profile_write("", PROFILE_ID, SUB)
        )
        assert error.message == "Unit id must not be blank"


class TestUnitCampaignShowAndSells:
    """The event-list read: window-derived statuses, ordering, and the bare/rich row shapes."""

    def test_ordered_views_with_derived_statuses(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        start, end = _now_window()
        _seed_event("evt-past", start_at=P_0900, end_at=P_1200)
        _seed_event("evt-now", start_at=start, end_at=end)
        _seed_event("evt-early", start_at=F_1200, end_at=F_1500)  # bare: no slots/productIds/address
        _seed_event(
            "evt-late",
            start_at=FAR_FUTURE,
            end_at=FAR_END,
            slots=[_slot("s1", F_1200, F_1330, capacity=4, active_count=2, label="Morning")],
            product_ids=[PRODUCT],
            address="12 Main St",
        )
        views = _call("unitCampaignShowAndSells", {"unitCampaignId": UC_ID})
        assert [view["showAndSellId"] for view in views] == ["evt-past", "evt-now", "evt-early", "evt-late"]
        assert [view["effectiveStatus"] for view in views] == ["ENDED", "ACTIVE", "SCHEDULED", "SCHEDULED"]
        bare = views[2]
        assert bare["slots"] == []
        assert bare["productIds"] == []
        assert bare["address"] is None
        assert bare["weOweEnabled"] is False
        rich = views[3]
        assert rich["slots"] == [
            {
                "slotId": "s1",
                "label": "Morning",
                "startAt": F_1200,
                "endAt": F_1330,
                "capacity": 4,
                "activeCount": 2,
                "version": 1,
            }
        ]
        assert rich["productIds"] == [PRODUCT]
        assert rich["address"] == "12 Main St"
        assert rich["status"] == "SCHEDULED"

    def test_non_admin(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        message = _expect_error(
            ErrorCode.NOT_FOUND, _call("unitCampaignShowAndSells", {"unitCampaignId": UC_ID}, sub="other-sub")
        )
        assert message == "Unit not found"


class TestShowAndSellSchedule:
    """The schedule view: the event, its own allocations only, and every signup with seller names."""

    def test_schedule_view(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event(
            "evt-sched",
            slots=[_slot("s1", F_1200, F_1330, capacity=4), _slot("s2", F_1330, F_1500, capacity=2)],
            product_ids=[PRODUCT],
            address="12 Main St",
        )
        _seed_alloc("evt-sched", allocated=4, sold=0, released=0, remaining=4, version=1)
        _seed_alloc("evt-other", product_id=OTHER_PRODUCT, allocated=1, remaining=1)  # another event: excluded
        _seed_signup("evt-sched", "s1", PROFILE_ID, actual_minutes=30)
        _seed_signup("evt-sched", "s2", OTHER_PROFILE)
        _seed_profile(profile_id=OTHER_PROFILE, seller_name=None)  # no sellerName on this profile
        view = ops.show_and_sell_schedule({"showAndSellId": "evt-sched"}, SUB)
        assert view["event"]["showAndSellId"] == "evt-sched"
        assert view["event"]["effectiveStatus"] == "SCHEDULED"
        assert view["event"]["address"] == "12 Main St"
        assert view["unitTimezone"] == "America/Chicago"
        assert [alloc["productId"] for alloc in view["allocations"]] == [PRODUCT]
        assert view["allocations"][0]["productName"] == "Widget"
        assert view["allocations"][0]["remainingQty"] == 4
        assert view["allocations"][0]["version"] == 1
        assert [signup["profileId"] for signup in view["signups"]] == [PROFILE_ID, OTHER_PROFILE]
        assert view["signups"][0]["sellerName"] == "Sam Seller"
        assert view["signups"][0]["actualMinutes"] == 30
        assert view["signups"][1]["sellerName"] is None

    def test_non_admin(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-sched")
        message = _expect_error(
            ErrorCode.NOT_FOUND, _call("showAndSellSchedule", {"showAndSellId": "evt-sched"}, sub="other-sub")
        )
        assert message == "Unit not found"


class TestScoutCampaignOpportunities:
    """The scout opportunity list: campaign gates, join gates, window filters, and projections."""

    def test_campaign_not_found(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.scout_campaign_opportunities(_scout_input(), SUB))
        assert error.message == "Campaign not found"

    def test_foreign_profile_forbidden(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign(profile_id=OTHER_PROFILE)
        _seed_profile(profile_id=OTHER_PROFILE, owner="ACCOUNT#someone-else")
        error = _expect_app_error(ErrorCode.FORBIDDEN, lambda: ops.scout_campaign_opportunities(_scout_input(), SUB))
        assert error.message == "You do not have READ access to this profile"

    def test_unjoined_campaign_returns_empty(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign()
        _seed_profile()
        assert ops.scout_campaign_opportunities(_scout_input(), SUB) == []  # no join guard at all
        _seed_join_guard(active_uc_id="")  # a guard row that carries no pointer
        assert ops.scout_campaign_opportunities(_scout_input(), SUB) == []

    def test_missing_unit_metadata(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign()
        _seed_profile()
        _seed_join_guard()
        _seed_uc_row()  # the uc row loads; the METADATA row is what is missing
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.scout_campaign_opportunities(_scout_input(), SUB))
        assert error.message == "Unit not found"

    def test_unit_display_name_fallback(self) -> None:
        meta = {"unitType": "Pack", "unitNumber": 12, "displayName": "Alpha Pack"}
        assert ops._unit_display_name(meta) == "Alpha Pack"
        assert ops._unit_display_name({"unitType": "Pack", "unitNumber": 12}) == "Pack 12"
        assert ops._unit_display_name({"unitType": "Pack", "unitNumber": 12, "displayName": "   "}) == "Pack 12"

    def test_inactive_payment_methods_are_never_exposed(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        # Re-put the METADATA row carrying one active and one archived custom
        # method; the participant view must drop the archived one.
        _seed_metadata(
            payment_methods=[
                {"paymentMethodId": "PM#venmo", "displayName": "Venmo", "isBuiltIn": False, "isActive": True},
                {"paymentMethodId": "PM#archived", "displayName": "Old Zelle", "isBuiltIn": False, "isActive": False},
            ]
        )
        _seed_seller_campaign()
        _seed_join_guard()
        _seed_event("evt-only")
        opportunities = ops.scout_campaign_opportunities(_scout_input(), SUB)
        exposed = [method["paymentMethodId"] for method in opportunities[0]["unitPaymentMethods"]]
        # The built-ins ride along (always active); the custom active method
        # rides along; the archived one never reaches a participant.
        assert exposed == ["BUILTIN#CASH", "BUILTIN#CHECK", "BUILTIN#OTHER", "PM#venmo"]
        assert all(method["isActive"] for method in opportunities[0]["unitPaymentMethods"])

    def test_joined_campaign_without_events_reads_no_catalog(self, dynamodb_table: Any) -> None:
        # The booth-sheet extras load only when an event actually renders: a
        # joined campaign with no events answers [] without touching the
        # catalog, even when the campaign's catalog row is missing.
        _seed_metadata()
        _seed_seller_campaign()
        _seed_profile()
        _seed_join_guard()
        _seed_uc_row()  # catalogId points at a catalog that was never seeded
        assert ops.scout_campaign_opportunities(_scout_input(), SUB) == []

    def test_missing_catalog_for_an_eventful_campaign(self, dynamodb_table: Any) -> None:
        _seed_metadata()
        _seed_seller_campaign()
        _seed_profile()
        _seed_join_guard()
        _seed_uc_row()
        _seed_event("evt-catalog-gap")
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.scout_campaign_opportunities(_scout_input(), SUB))
        assert error.message == "Catalog not found"

    def test_live_and_include_past_views(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_seller_campaign()
        _seed_join_guard()
        start, end = _now_window()
        _seed_event("evt-cancelled", start_at=P_0900, end_at=P_1200, status="CANCELLED")
        _seed_event("evt-ended", start_at="2000-01-10T06:00:00.000000Z", end_at=P_0900)
        _seed_event("evt-now", start_at=start, end_at=end, slots=[_slot("s1", F_1200, F_1330, capacity=4)])
        _seed_event("evt-live", start_at=F_1200, end_at=F_1500)
        _seed_event("evt-final", start_at=FAR_FUTURE, end_at=FAR_END, status="FINALIZED")
        _seed_signup("evt-now", "s1", PROFILE_ID, actual_minutes=15)
        _seed_signup("evt-now", "s1", OTHER_PROFILE)  # another scout: excluded from mySignups
        _seed_signup("evt-now", "s2", PROFILE_ID, status="CANCELLED")  # not active: excluded
        live = ops.scout_campaign_opportunities(_scout_input(), SUB)
        assert [opp["showAndSellId"] for opp in live] == ["evt-now", "evt-live"]
        past = ops.scout_campaign_opportunities(_scout_input(include_past=True), SUB)
        assert [opp["showAndSellId"] for opp in past] == ["evt-ended", "evt-now", "evt-live", "evt-final"]
        opp = live[0]
        assert set(opp.keys()) == {
            "showAndSellId",
            "unitId",
            "unitCampaignId",
            "locationName",
            "address",
            "startAt",
            "endAt",
            "slots",
            "unitDisplayName",
            "unitTimezone",
            "campaignName",
            "effectiveStatus",
            "mySignups",
            "weOweEnabled",
            "catalogProducts",
            "unitPaymentMethods",
        }
        assert opp["unitDisplayName"] == "Pack 12"
        assert opp["unitTimezone"] == "America/Chicago"
        assert opp["campaignName"] == "Spring Festival"  # the hosting unit campaign's name, not the seller's
        assert opp["effectiveStatus"] == "ACTIVE"
        assert opp["weOweEnabled"] is False  # the seeded event carries no we-owe flag
        # The booth-sheet extras: the catalog's two products (sorted by sortOrder,
        # then name) and the unit's built-in payment methods only (the seeded
        # METADATA row carries no custom methods).
        assert opp["catalogProducts"] == [
            {
                "productId": OTHER_PRODUCT,
                "productName": "Gadget",
                "description": None,
                "priceCents": 2500,
                "sortOrder": 0,
            },
            {"productId": PRODUCT, "productName": "Widget", "description": None, "priceCents": 1500, "sortOrder": 0},
        ]
        assert opp["unitPaymentMethods"] == [
            {
                "paymentMethodId": "BUILTIN#CASH",
                "displayName": "Cash",
                "isBuiltIn": True,
                "isActive": True,
                "hasQrCode": False,
            },
            {
                "paymentMethodId": "BUILTIN#CHECK",
                "displayName": "Check",
                "isBuiltIn": True,
                "isActive": True,
                "hasQrCode": False,
            },
            {
                "paymentMethodId": "BUILTIN#OTHER",
                "displayName": "Other",
                "isBuiltIn": True,
                "isActive": True,
                "hasQrCode": False,
            },
        ]
        assert opp["slots"] == [
            {
                "slotId": "s1",
                "label": None,
                "startAt": F_1200,
                "endAt": F_1330,
                "capacity": 4,
                "activeCount": 0,
                "version": 1,
            }
        ]
        signup = opp["mySignups"][0]
        assert len(opp["mySignups"]) == 1
        assert len(signup) == 8  # the participant whitelist and nothing else
        assert signup["actualMinutes"] == 15
        assert signup["version"] == 1
        assert signup["profileId"] == PROFILE_ID
        assert signup["status"] == "ACTIVE"
        assert "sellerName" not in signup
        assert "confirmedByAccountId" not in signup
        assert "confirmedAt" not in signup
        assert "createdAt" not in signup
        assert "updatedAt" not in signup
        assert live[1]["slots"] == []  # the slots-absent arc of the opportunity projection
        assert live[1]["mySignups"] == []
        assert live[1]["effectiveStatus"] == "SCHEDULED"


class TestCreateShowAndSell:
    """The create mutation: defaults, explicit fields, the pointer/marker rows, replay, and the fingerprint clash."""

    def test_create_defaults_and_rows(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        view = ops.create_show_and_sell(_create_input(key="create-1"), SUB)
        event_id = view["showAndSellId"]
        assert view["status"] == "SCHEDULED"
        assert view["splitMethod"] == "TIME_WORKED"  # the metadata's splitDefault
        assert view["address"] is None
        assert view["weOweEnabled"] is False
        assert view["slots"] == []
        assert view["productIds"] == []
        assert view["version"] == 1
        _assert_canonical_ts(view["createdAt"])
        _assert_canonical_ts(view["updatedAt"])
        row = _ledger_row(f"EVENT#{event_id}")
        assert row is not None
        assert row["unitId"] == UNIT
        assert row["unitCampaignId"] == UC_ID
        assert row["locationName"] == "Community Hall"
        ptr = _lookup_row(event_id)
        assert ptr is not None
        assert ptr["unitId"] == UNIT
        assert ptr["unitCampaignId"] == UC_ID
        marker = _idem_marker("createShowAndSell", "create-1")
        assert marker is not None
        assert marker["resultId"] == event_id
        assert marker["resultPayload"] == view

    def test_create_explicit_fields(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        view = ops.create_show_and_sell(
            _create_input(key="create-2", splitMethod="EQUAL", address="12 Main St", weOweEnabled=True), SUB
        )
        assert view["splitMethod"] == "EQUAL"
        assert view["address"] == "12 Main St"
        assert view["weOweEnabled"] is True
        row = _ledger_row(f"EVENT#{view['showAndSellId']}")
        assert row["splitMethod"] == "EQUAL"
        assert row["address"] == "12 Main St"
        assert row["weOweEnabled"] is True

    def test_create_replay_and_fingerprint_clash(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        first = ops.create_show_and_sell(_create_input(key="create-3"), SUB)
        second = ops.create_show_and_sell(_create_input(key="create-3"), SUB)
        assert second == first  # the stored view, Decimals and all, equals the fresh one
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.create_show_and_sell(_create_input(key="create-3", locationName="Hall B"), SUB),
        )
        assert error.message == "Idempotency key reused with different parameters"


class TestUpdateShowAndSell:
    """The update mutation: field edits under the version guard, the lock gates, replay, and the stale clash."""

    def test_update_address_and_version_tracking(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-upd", address="12 Main St")
        view = ops.update_show_and_sell(_update_input("evt-upd", key="upd-1", expected=1, locationName="Hall B"), SUB)
        assert view["locationName"] == "Hall B"
        assert view["address"] == "12 Main St"  # untouched by this edit
        assert view["version"] == 2
        row = _ledger_row("EVENT#evt-upd")
        assert row["locationName"] == "Hall B"
        assert row["version"] == 2
        # A null address clears it; the version keeps tracking.
        view2 = ops.update_show_and_sell(_update_input("evt-upd", key="upd-2", expected=2, address=None), SUB)
        assert view2["address"] is None
        assert view2["version"] == 3
        row = _ledger_row("EVENT#evt-upd")
        assert row["address"] is None
        assert row["version"] == 3

    def test_update_split_and_we_owe(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-split", split_method="EQUAL", we_owe=True)
        view = ops.update_show_and_sell(
            _update_input("evt-split", key="upd-3", expected=1, splitMethod="TIME_WORKED"), SUB
        )
        assert view["splitMethod"] == "TIME_WORKED"
        view2 = ops.update_show_and_sell(_update_input("evt-split", key="upd-4", expected=2, weOweEnabled=False), SUB)
        assert view2["weOweEnabled"] is False
        assert view2["splitMethod"] == "TIME_WORKED"  # untouched

    def test_update_empty_bumps_version_only(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-empty", location_name="Community Hall")
        view = ops.update_show_and_sell(_update_input("evt-empty", key="upd-5", expected=1), SUB)
        assert view["version"] == 2
        assert view["locationName"] == "Community Hall"
        _assert_canonical_ts(view["updatedAt"])
        row = _ledger_row("EVENT#evt-empty")
        assert row["version"] == 2
        assert row["locationName"] == "Community Hall"

    def test_update_locked_events_conflict(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-locked", status="FINALIZED", start_at=FAR_FUTURE, end_at=FAR_END)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.update_show_and_sell(_update_input("evt-locked", key="upd-6"), SUB)
        )
        assert error.message == "Cannot update a FINALIZED Show & Sell event"
        _seed_event("evt-gone-upd", status="CANCELLED")
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.update_show_and_sell(_update_input("evt-gone-upd", key="upd-7"), SUB)
        )
        assert error.message == "Cannot update a CANCELLED Show & Sell event"

    def test_update_stale_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-stale", version=2)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(_update_input("evt-stale", key="upd-8", expected=1), SUB),
        )
        assert error.message == "Concurrent modification conflict"
        row = _ledger_row("EVENT#evt-stale")
        assert row["version"] == 2  # nothing landed
        assert _idem_marker("updateShowAndSell", "upd-8") is None

    def test_update_replay(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-replay", location_name="Community Hall")
        payload = _update_input("evt-replay", key="upd-9", expected=1, locationName="Hall B")
        first = ops.update_show_and_sell(payload, SUB)
        second = ops.update_show_and_sell(
            _update_input("evt-replay", key="upd-9", expected=1, locationName="Hall B"), SUB
        )
        assert second == first
        row = _ledger_row("EVENT#evt-replay")
        assert row["version"] == 2  # the replay did not bump it again

    def test_update_cannot_disable_we_owe_with_active_sale(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-owe-sale", we_owe=True)
        _seed_sale("evt-owe-sale", "sale-1", we_owe_qty=2)
        payload = _update_input("evt-owe-sale", key="upd-10", expected=1, weOweEnabled=False)
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.update_show_and_sell(payload, SUB))
        assert error.message == "Cannot disable We Owe while the event has We Owe sales or obligations"
        row = _ledger_row("EVENT#evt-owe-sale")
        assert row["weOweEnabled"] is True  # the guard fired before any write
        assert row["version"] == 1

    def test_update_cannot_disable_we_owe_with_obligation(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-owe-debt", we_owe=True)
        _seed_sale("evt-owe-debt", "sale-2", we_owe_qty=0)  # an ACTIVE sale with nothing owed
        _seed_obligation("evt-owe-debt", "owe-1")
        payload = _update_input("evt-owe-debt", key="upd-11", expected=1, weOweEnabled=False)
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.update_show_and_sell(payload, SUB))
        assert error.message == "Cannot disable We Owe while the event has We Owe sales or obligations"
        row = _ledger_row("EVENT#evt-owe-debt")
        assert row["weOweEnabled"] is True

    def test_update_disables_we_owe_when_only_voided_activity(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-owe-void", we_owe=True)
        _seed_sale("evt-owe-void", "sale-3", status="VOIDED", we_owe_qty=2)  # voided: never counted
        _seed_sale("evt-owe-void", "sale-4", we_owe_qty=0)  # active, but nothing owed
        payload = _update_input("evt-owe-void", key="upd-12", expected=1, weOweEnabled=False)
        view = ops.update_show_and_sell(payload, SUB)
        assert view["weOweEnabled"] is False


class TestUpdateShowAndSellReschedule:
    """The reschedule path: startAt+endAt move the window, the slots, the commitments, and the allocations."""

    def test_reschedule_window_only_with_no_other_fields(self, dynamodb_table: Any) -> None:
        """A reschedule needs no other field: startAt/endAt alone move the window under the version guard."""
        _seed_full_stack()
        _seed_event("evt-reschedule-only")
        view = ops.update_show_and_sell(
            _update_input("evt-reschedule-only", key="only-1", startAt=F_1000, endAt=F_1600), SUB
        )
        assert view["startAt"] == F_1000
        assert view["endAt"] == F_1600
        assert view["version"] == 2
        row = _ledger_row("EVENT#evt-reschedule-only")
        assert row["startAt"] == F_1000
        assert row["endAt"] == F_1600
        assert row["version"] == 2

    def test_reschedule_to_the_current_window_is_a_version_only_bump(self, dynamodb_table: Any) -> None:
        """Re-supplying the stored window moves nothing: the version still tracks, no slots or allocations move."""
        _seed_full_stack()
        _seed_event("evt-reschedule-same")
        view = ops.update_show_and_sell(
            _update_input("evt-reschedule-same", key="same-1", startAt=F_1200, endAt=F_1500), SUB
        )
        assert view["startAt"] == F_1200
        assert view["endAt"] == F_1500
        assert view["version"] == 2
        assert _movements() == []

    def test_reschedule_tightened_window_excluding_a_slot_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-reschedule-tight", slots=[_slot("s1", F_1200, F_1330, capacity=2)])
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input("evt-reschedule-tight", key="tight-1", startAt=F_0900, endAt=F_1200), SUB
            ),
        )
        assert error.message == "Every slot must fall within the updated Show & Sell window"
        row = _ledger_row("EVENT#evt-reschedule-tight")
        assert row["startAt"] == F_1200  # nothing landed
        assert row["version"] == 1
        assert _idem_marker("updateShowAndSell", "tight-1") is None

    def test_reschedule_rewrites_open_allocation_windows(self, dynamodb_table: Any) -> None:
        """The OPEN allocation's window rides the new event window; a RELEASED row stays untouched.

        The event also carries a slot: the reschedule stays on the same local
        day, so the slot is left completely untouched (version 1) while the
        allocations are rewritten. The product's BAL# row rides a delta-0 CAS
        (the ARCH-1 CAS write): its version tracks, its quantities never move.
        """
        _seed_full_stack()
        _seed_event("evt-reschedule-alloc", slots=[_slot("s1", F_1200, F_1330, capacity=2)])
        _seed_balance(kernel=10, sold=0, version=1)  # sellable 10 covers the 3-unit allocation
        _seed_alloc("evt-reschedule-alloc", allocated=3, remaining=3, version=1)  # OPEN, defaults F_1200/F_1500
        _seed_alloc(
            "evt-reschedule-alloc", product_id=OTHER_PRODUCT, status="RELEASED", allocated=1, remaining=0, version=1
        )
        view = ops.update_show_and_sell(
            _update_input("evt-reschedule-alloc", key="alloc-1", startAt=F_1000, endAt=F_1600), SUB
        )
        assert view["startAt"] == F_1000
        assert view["slots"][0]["startAt"] == F_1200  # same-day: the slot did not move
        assert view["slots"][0]["version"] == 1
        alloc = _ledger_row(store._alloc_sk(PRODUCT, "evt-reschedule-alloc"))
        assert alloc["startAt"] == F_1000
        assert alloc["endAt"] == F_1600
        assert alloc["version"] == 2
        assert alloc["remainingQty"] == 3  # quantities untouched
        assert alloc["status"] == "OPEN"
        other = _ledger_row(store._alloc_sk(OTHER_PRODUCT, "evt-reschedule-alloc"))
        assert other["version"] == 1
        bal = _ledger_row(store._bal_sk(PRODUCT))
        assert bal["version"] == 2  # the delta-0 BAL# CAS write landed
        assert bal["kernelPhysicalQty"] == 10  # the reschedule moves windows, never quantities

    def test_reschedule_cross_day_shifts_slots_and_signups(self, dynamodb_table: Any) -> None:
        """A local-date change shifts the slot onto the new date and replaces the scout's commitment.

        The unit's timezone is America/Chicago (the seeded default): the event
        spans local Oct 30-31 (CDT) and moves to local Nov 2 (CST), so the
        slot's local 02:00-04:00 wall time lands on Nov 2 at 08:00-10:00Z.
        """
        _seed_full_stack()
        _seed_event(
            "evt-shift",
            start_at="2026-10-30T06:00:00.000000Z",
            end_at="2026-11-01T06:00:00.000000Z",
            slots=[
                _slot("s1", "2026-10-30T07:00:00.000000Z", "2026-10-30T09:00:00.000000Z", capacity=2, active_count=1)
            ],
        )
        _seed_signup("evt-shift", "s1", PROFILE_ID)
        _seed_commitment(
            PROFILE_ID, "evt-shift", "s1", start_at="2026-10-30T07:00:00.000000Z", end_at="2026-10-30T09:00:00.000000Z"
        )
        tables.unit_campaign_ledger.put_item(
            Item={"pk": f"SCOUT_COMMIT#{PROFILE_ID}", "sk": "GUARD", "version": 1, "updatedAt": SEED_TS}
        )
        _seed_balance(kernel=5, sold=0, version=1)  # sellable 5 covers the 2-unit allocation
        _seed_alloc(
            "evt-shift",
            allocated=2,
            remaining=2,
            version=1,
            start_at="2026-10-30T06:00:00.000000Z",
            end_at="2026-11-01T06:00:00.000000Z",
        )
        view = ops.update_show_and_sell(
            _update_input(
                "evt-shift",
                key="shift-1",
                expected=1,
                startAt="2026-11-02T07:00:00.000000Z",
                endAt="2026-11-02T15:00:00.000000Z",
            ),
            SUB,
        )
        assert view["startAt"] == "2026-11-02T07:00:00.000000Z"
        assert view["endAt"] == "2026-11-02T15:00:00.000000Z"
        assert view["version"] == 2
        slot = view["slots"][0]
        assert slot["startAt"] == "2026-11-02T08:00:00.000000Z"  # local Nov 2 02:00 CST
        assert slot["endAt"] == "2026-11-02T10:00:00.000000Z"
        assert slot["version"] == 2
        # The old-window commitment is gone; the new-window one landed in its place.
        commits = store._commit_rows(PROFILE_ID)
        assert len(commits) == 1
        assert commits[0]["sk"] == "COMMIT#2026-11-02T08:00:00.000000Z#evt-shift#s1"
        assert commits[0]["startAt"] == "2026-11-02T08:00:00.000000Z"
        assert commits[0]["endAt"] == "2026-11-02T10:00:00.000000Z"
        assert _guard_row(PROFILE_ID)["version"] == 2
        alloc = _ledger_row(store._alloc_sk(PRODUCT, "evt-shift"))
        assert alloc["startAt"] == "2026-11-02T07:00:00.000000Z"
        assert alloc["endAt"] == "2026-11-02T15:00:00.000000Z"
        assert alloc["version"] == 2
        bal = _ledger_row(store._bal_sk(PRODUCT))
        assert bal["version"] == 2  # the delta-0 BAL# CAS write landed
        assert bal["kernelPhysicalQty"] == 5  # the reschedule moves windows, never quantities

    def test_reschedule_double_booking_guard_refuses_a_double_booked_scout(self) -> None:
        """The pairwise guard refuses a scout whose moved slots' NEW windows overlap.

        Under the own-date shift two slots keep their date offsets, so the
        guard's overlap arc is defensive -- it is exercised directly here:
        overlapping new windows refuse, disjoint (adjacent) windows pass.
        """
        overlapping = [
            {"profileId": PROFILE_ID, "slotId": "s1", "newStartAt": F_1200, "newEndAt": F_1500},
            {"profileId": PROFILE_ID, "slotId": "s2", "newStartAt": F_1330, "newEndAt": F_1600},
        ]
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops._require_no_moved_slot_conflicts(overlapping))
        assert error.message == "The scout is already double-booked across the rescheduled event's slots"
        disjoint = [
            {"profileId": PROFILE_ID, "slotId": "s1", "newStartAt": F_1200, "newEndAt": F_1330},
            {"profileId": PROFILE_ID, "slotId": "s2", "newStartAt": F_1330, "newEndAt": F_1500},
        ]
        ops._require_no_moved_slot_conflicts(disjoint)

    def test_reschedule_with_only_one_window_end_is_refused(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-half-window")
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.update_show_and_sell(_update_input("evt-half-window", key="half-1", startAt=F_1000), SUB),
        )
        assert error.message == "Event startAt and endAt must be provided together"
        row = _ledger_row("EVENT#evt-half-window")
        assert row["startAt"] == F_1200  # nothing landed
        assert _idem_marker("updateShowAndSell", "half-1") is None

    def test_reschedule_refuses_oversized_transaction(self, dynamodb_table: Any) -> None:
        """49 OPEN allocations land exactly on the 100-op bound (2 + 2*49); the 50th refuses.

        The reschedule queues the event-row update plus the idempotency marker
        (2 fixed ops), an ALLOC# rewrite plus a BAL# CAS write per OPEN
        allocation, and commitment ops per moved signup; a cascade past the
        bound is a retryable CONFLICT, never the uow's INVALID_INPUT.
        """
        _seed_full_stack()
        _seed_event("evt-reschedule-fits", version=1)
        for index in range(49):
            _seed_alloc("evt-reschedule-fits", product_id=f"PROD#fits{index}", allocated=1, remaining=1, version=1)
            _seed_balance(kernel=1, version=1, product_id=f"PROD#fits{index}")
        view = ops.update_show_and_sell(
            _update_input("evt-reschedule-fits", key="fits-1", startAt=F_1000, endAt=F_1600), SUB
        )
        assert view["startAt"] == F_1000
        _seed_event("evt-reschedule-big", version=1)
        for index in range(50):
            _seed_alloc("evt-reschedule-big", product_id=f"PROD#big{index}", allocated=1, remaining=1, version=1)
            _seed_balance(kernel=1, version=1, product_id=f"PROD#big{index}")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input("evt-reschedule-big", key="big-1", startAt=F_1000, endAt=F_1600), SUB
            ),
        )
        assert error.message == (
            "This event has too many open allocations and active signups to reschedule in a single "
            "transaction; move some signups or clear allocations first and retry"
        )
        assert _ledger_row("EVENT#evt-reschedule-big")["version"] == 1
        assert _idem_marker("updateShowAndSell", "big-1") is None

    def test_reschedule_refuses_concurrent_over_capacity_allocation(self, dynamodb_table: Any) -> None:
        """A reschedule re-checks the OPEN allocations against the product's sellable stock (ARCH-1).

        The event's 3-unit allocation overlaps its own new window (peak 3), but
        only 1 unit of sellable kernel stock exists: the reschedule is a
        CONFLICT and nothing lands -- the same sweep-line rule the assignment
        mutation enforces.
        """
        _seed_full_stack()
        _seed_event("evt-reschedule-cap", slots=[_slot("s1", F_1200, F_1330, capacity=2)])
        _seed_balance(kernel=1, sold=0, version=1)
        _seed_alloc("evt-reschedule-cap", allocated=3, remaining=3, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input("evt-reschedule-cap", key="cap-1", startAt=F_1000, endAt=F_1600), SUB
            ),
        )
        assert "concurrently assigned" in error.message
        assert "only 1 sellable" in error.message
        row = _ledger_row("EVENT#evt-reschedule-cap")
        assert row["version"] == 1  # nothing landed
        assert _ledger_row(store._alloc_sk(PRODUCT, "evt-reschedule-cap"))["version"] == 1
        assert _ledger_row(store._bal_sk(PRODUCT))["version"] == 1
        assert _idem_marker("updateShowAndSell", "cap-1") is None

    def test_reschedule_lets_sequential_over_assignment_pass(self, dynamodb_table: Any) -> None:
        """A sequential (non-overlapping) over-assignment only warns: the reschedule proceeds.

        The event's 2-unit allocation and another event's 2-unit allocation sit
        in sequential windows (09:00-13:30 and 13:30-15:00): together they
        over-assign the 3 units of stock, but they never overlap, so the
        sweep-line rule warns instead of refusing and the reschedule lands.
        """
        _seed_full_stack()
        _seed_event(
            "evt-reschedule-seq", start_at=F_0900, end_at=F_1500, slots=[_slot("s1", F_1000, F_1200, capacity=2)]
        )
        _seed_event("evt-reschedule-seq-other", start_at=F_1330, end_at=F_1500)
        _seed_balance(kernel=3, sold=0, version=1)
        _seed_alloc("evt-reschedule-seq", allocated=2, remaining=2, version=1, start_at=F_0900, end_at=F_1500)
        _seed_alloc("evt-reschedule-seq-other", allocated=2, remaining=2, version=1, start_at=F_1330, end_at=F_1500)
        view = ops.update_show_and_sell(
            _update_input("evt-reschedule-seq", key="seq-1", startAt=F_0900, endAt=F_1330), SUB
        )
        assert view["startAt"] == F_0900
        alloc = _ledger_row(store._alloc_sk(PRODUCT, "evt-reschedule-seq"))
        assert alloc["startAt"] == F_0900 and alloc["endAt"] == F_1330
        other_alloc = _ledger_row(store._alloc_sk(PRODUCT, "evt-reschedule-seq-other"))
        assert other_alloc["version"] == 1  # the other event's allocation is untouched

    def test_reschedule_transaction_fits_counts_end_only_move_as_one_op(self) -> None:
        """An endAt-only move reuses the commitment's sort key: one op (the Put), not two.

        The bound: 2 fixed + 96 allocation ops + 2 end-only commitment puts =
        100 fits exactly; the same shape with moving starts queues 2 ops per
        signup and refuses at 102.
        """
        allocs = [{"productId": PRODUCT}] * 48
        signups = [{"slotId": "s1"}, {"slotId": "s2"}]
        end_only = [
            ({"slotId": "s1", "startAt": F_1200}, {"slotId": "s1", "startAt": F_1200}),
            ({"slotId": "s2", "startAt": F_1200}, {"slotId": "s2", "startAt": F_1200}),
        ]
        ops._require_reschedule_transaction_fits(allocs, signups, {}, end_only)  # 100: fits
        start_moves = [
            ({"slotId": "s1", "startAt": F_1200}, {"slotId": "s1", "startAt": F_1330}),
            ({"slotId": "s2", "startAt": F_1200}, {"slotId": "s2", "startAt": F_1330}),
        ]
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops._require_reschedule_transaction_fits(allocs, signups, {}, start_moves)
        )
        assert error.message == (
            "This event has too many open allocations and active signups to reschedule in a single "
            "transaction; move some signups or clear allocations first and retry"
        )

    def test_reschedule_refuses_a_reopened_event(self, dynamodb_table: Any) -> None:
        """A REOPENED event carries prior finalization history: re-finalize it before moving the window."""
        _seed_full_stack()
        _seed_event("evt-reschedule-reopen", status="REOPENED")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input("evt-reschedule-reopen", key="reopen-1", startAt=F_1000, endAt=F_1600), SUB
            ),
        )
        assert error.message == (
            "An event with prior finalization history cannot be rescheduled: re-finalize it before moving its window"
        )
        row = _ledger_row("EVENT#evt-reschedule-reopen")
        assert row["startAt"] == F_1200  # nothing landed
        assert row["version"] == 1
        assert _idem_marker("updateShowAndSell", "reopen-1") is None

    def test_reschedule_refuses_an_event_with_finalization_history(self, dynamodb_table: Any) -> None:
        """Any event still carrying a finalization id is gated the same way, whatever its derived status."""
        _seed_full_stack()
        _seed_event("evt-reschedule-fin", status="ENDED", latest_finalization_id="FIN#f1")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input("evt-reschedule-fin", key="fin-1", startAt=F_1000, endAt=F_1600), SUB
            ),
        )
        assert error.message == (
            "An event with prior finalization history cannot be rescheduled: re-finalize it before moving its window"
        )
        assert _ledger_row("EVENT#evt-reschedule-fin")["version"] == 1

    def test_reschedule_refuses_active_sales(self, dynamodb_table: Any) -> None:
        """A live (non-voided) sale strands financial state: the reschedule is a CONFLICT."""
        _seed_full_stack()
        _seed_event("evt-reschedule-sale")
        _seed_sale("evt-reschedule-sale", "sale-active", status="ACTIVE")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input("evt-reschedule-sale", key="sale-1", startAt=F_1000, endAt=F_1600), SUB
            ),
        )
        assert error.message == (
            "An event with active sales cannot be rescheduled: void mistaken sales first, "
            "or finalize the event to settle real sales"
        )
        assert _ledger_row("EVENT#evt-reschedule-sale")["version"] == 1
        assert _idem_marker("updateShowAndSell", "sale-1") is None

    def test_reschedule_refuses_open_we_owe_obligations(self, dynamodb_table: Any) -> None:
        """An open We Owe obligation strands fulfillment state: the reschedule is a CONFLICT."""
        _seed_full_stack()
        _seed_event("evt-reschedule-owe")
        _seed_obligation("evt-reschedule-owe", "owe-open", status="OPEN", remaining=5)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input("evt-reschedule-owe", key="owe-1", startAt=F_1000, endAt=F_1600), SUB
            ),
        )
        assert error.message == (
            "An event with open We Owe obligations cannot be rescheduled: fulfill the obligations "
            "or void the sales that created them first"
        )
        assert _ledger_row("EVENT#evt-reschedule-owe")["version"] == 1

    def test_reschedule_refuses_confirmed_work_into_the_future(self, dynamodb_table: Any) -> None:
        """Confirmed scout work anchors the event's current window: moving into the future is a CONFLICT.

        Both confirmation markers refuse the move -- logged minutes
        (actualMinutes) and the confirmedAt audit stamp.
        """
        _seed_full_stack()
        _seed_event("evt-reschedule-work", slots=[_slot("s1", F_1200, F_1330, capacity=2)])
        _seed_signup("evt-reschedule-work", "s1", PROFILE_ID, actual_minutes=60)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input("evt-reschedule-work", key="work-1", startAt=F_1000, endAt=F_1600), SUB
            ),
        )
        assert error.message == (
            "An event with confirmed scout work cannot be rescheduled into the future: "
            "the confirmed work anchors the event's current window"
        )
        assert _ledger_row("EVENT#evt-reschedule-work")["version"] == 1
        _seed_event("evt-reschedule-stamp", slots=[_slot("s2", F_1200, F_1330, capacity=2)])
        _seed_signup("evt-reschedule-stamp", "s2", PROFILE_ID, confirmed_at=QUEUE_TS)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input("evt-reschedule-stamp", key="stamp-1", startAt=F_1000, endAt=F_1600), SUB
            ),
        )
        assert error.message == (
            "An event with confirmed scout work cannot be rescheduled into the future: "
            "the confirmed work anchors the event's current window"
        )

    def test_reschedule_allows_unconfirmed_signup_into_the_future_and_skips_signup_scan_when_unmoved(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unconfirmed signup passes the future work gate, and an unmoved reschedule skips the signup scan."""
        _seed_full_stack()
        _seed_event("evt-unconfirmed", slots=[_slot("s1", F_1200, F_1330, capacity=2, active_count=1)])
        _seed_signup("evt-unconfirmed", "s1", PROFILE_ID)  # actualMinutes=0, no confirmedAt
        _seed_signup("evt-unconfirmed", "s-other", "PROFILE#scout-other")  # unmoved slot id for _moved_signups filter
        # _moved_signups skips signups whose slotId is not in the moved map.
        moved_only = ops._moved_signups(LEDGER_PK, "evt-unconfirmed", {"s1": _slot("s1", F_1000, F_1600, capacity=2)})
        assert [row["slotId"] for row in moved_only] == ["s1"]
        # A same-day reschedule into the future passes _require_reschedule_work_free
        # (unconfirmed signups allowed) and short-circuits _reschedule_signup_moves
        # without re-scanning SIGNUP# rows.
        calls: List[str] = []
        real_active_signups = ops.schedule._active_signups

        def _tracking_signups(pk: str, prefix: str) -> List[Dict[str, Any]]:
            calls.append(prefix)
            return real_active_signups(pk, prefix)

        monkeypatch.setattr(ops.schedule, "_active_signups", _tracking_signups)
        view = ops.update_show_and_sell(
            _update_input("evt-unconfirmed", key="unconfirmed-1", startAt=F_1000, endAt=F_1600), SUB
        )
        assert view["version"] == 2
        # Only _require_reschedule_work_free scanned signups (1 call); _reschedule_signup_moves skipped it.
        assert len(calls) == 1

    def test_reschedule_allows_confirmed_work_when_not_moving_into_the_future(self, dynamodb_table: Any) -> None:
        """An event moving within or past its current window keeps the scouts' confirmed work."""
        _seed_full_stack()
        moment = datetime.now(timezone.utc)
        _seed_event(
            "evt-reschedule-keep",
            start_at=store.canonical_utc_iso(moment - timedelta(hours=1)),
            end_at=store.canonical_utc_iso(moment + timedelta(hours=1)),
            status="ACTIVE",
        )
        _seed_signup("evt-reschedule-keep", "s1", PROFILE_ID, actual_minutes=30)
        view = ops.update_show_and_sell(
            _update_input(
                "evt-reschedule-keep",
                key="keep-1",
                startAt=store.canonical_utc_iso(moment - timedelta(hours=2)),
                endAt=store.canonical_utc_iso(moment + timedelta(hours=2)),
            ),
            SUB,
        )
        assert view["version"] == 2
        row = _ledger_row("EVENT#evt-reschedule-keep")
        assert row["version"] == 2
        signup = _ledger_row(f"SIGNUP#evt-reschedule-keep#s1#{PROFILE_ID}")
        assert signup is not None and signup["actualMinutes"] == 30  # the confirmation is untouched

    def test_non_window_edit_stays_open_on_a_reopened_event(self, dynamodb_table: Any) -> None:
        """The reschedule gate guards the window only: location edits stay open on a REOPENED event."""
        _seed_full_stack()
        _seed_event("evt-reschedule-edit", status="REOPENED", location_name="Old Hall")
        view = ops.update_show_and_sell(
            _update_input("evt-reschedule-edit", key="edit-1", locationName="New Hall"), SUB
        )
        assert view["locationName"] == "New Hall"
        row = _ledger_row("EVENT#evt-reschedule-edit")
        assert row["locationName"] == "New Hall"
        assert row["version"] == 2
        assert row["startAt"] == F_1200  # the window did not move

    def test_reschedule_refuses_a_slot_shrunk_below_confirmed_work(self, dynamodb_table: Any) -> None:
        """A DST spring-forward shift shrinks the slot's UTC window below the scout's confirmed work.

        America/Chicago springs forward 2026-03-08 at 02:00: the slot's local
        01:00-03:00 wall window spans 2 hours on Mar 6 (CST) but only 1 hour
        on Mar 8 (01:00 CST -> 03:00 CDT). The 90 confirmed work minutes no
        longer fit: the reschedule is a CONFLICT. The move is in the past, so
        the confirmed-work gate does not fire first.
        """
        _seed_full_stack()
        _seed_event(
            "evt-shrink",
            start_at="2026-03-06T06:00:00.000000Z",
            end_at="2026-03-06T12:00:00.000000Z",
            slots=[_slot("s1", "2026-03-06T07:00:00.000000Z", "2026-03-06T09:00:00.000000Z", capacity=2)],
        )
        _seed_signup("evt-shrink", "s1", PROFILE_ID, actual_minutes=90)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input(
                    "evt-shrink",
                    key="shrink-1",
                    startAt="2026-03-08T06:00:00.000000Z",
                    endAt="2026-03-08T12:00:00.000000Z",
                ),
                SUB,
            ),
        )
        assert error.message == (
            "Slot window cannot drop below 90 confirmed work minutes: the new window spans 60 minutes"
        )
        row = _ledger_row("EVENT#evt-shrink")
        assert row["startAt"] == "2026-03-06T06:00:00.000000Z"  # nothing landed
        assert row["version"] == 1

    def test_queue_moved_commitment_skips_the_delete_when_the_start_is_unchanged(self, dynamodb_table: Any) -> None:
        """An endAt-only move reuses the commitment's sort key: Put without Delete.

        Queueing both on one key would make TransactWriteItems reject the whole
        transaction, so the delete fires only when the slot's start moves. The
        start-move variant queues Delete then Put, as before.
        """
        event = {"slots": [_slot("s1", F_1200, F_1330, capacity=2)]}
        signup = {"profileId": PROFILE_ID, "slotId": "s1", "newStartAt": F_1200, "newEndAt": F_1500}
        unit = uow.TransactUnitOfWork()
        ops._queue_moved_commitment(unit, event, "evt-end-only", signup)
        assert [next(iter(operation)) for operation in unit._items] == ["Put"]
        moved_unit = uow.TransactUnitOfWork()
        ops._queue_moved_commitment(moved_unit, event, "evt-start-move", {**signup, "newStartAt": F_1330})
        assert [next(iter(operation)) for operation in moved_unit._items] == ["Delete", "Put"]

    def test_reschedule_moved_slots_ignore_their_own_old_windows(self, dynamodb_table: Any) -> None:
        """A scout holding two moving slots is not refused by the slots' own old windows.

        Slot s1's NEW window (Nov 1 15:00-17:00Z) overlaps slot s2's OLD
        window (Nov 1 16:00-18:00Z), but the reschedule deletes s2's old
        commitment row in the same transaction -- scanning it would be a false
        CONFLICT. The moved slots' new windows sit on different dates, so the
        pairwise guard stays clear and the reschedule lands.
        """
        _seed_full_stack()
        _seed_event(
            "evt-intra",
            start_at="2026-10-31T06:00:00.000000Z",
            end_at="2026-11-02T06:00:00.000000Z",
            slots=[
                _slot("s1", "2026-10-31T14:00:00.000000Z", "2026-10-31T16:00:00.000000Z", capacity=2),
                _slot("s2", "2026-11-01T16:00:00.000000Z", "2026-11-01T18:00:00.000000Z", capacity=2),
            ],
        )
        _seed_signup("evt-intra", "s1", PROFILE_ID)
        _seed_signup("evt-intra", "s2", PROFILE_ID)
        _seed_commitment(
            PROFILE_ID, "evt-intra", "s1", start_at="2026-10-31T14:00:00.000000Z", end_at="2026-10-31T16:00:00.000000Z"
        )
        _seed_commitment(
            PROFILE_ID, "evt-intra", "s2", start_at="2026-11-01T16:00:00.000000Z", end_at="2026-11-01T18:00:00.000000Z"
        )
        tables.unit_campaign_ledger.put_item(
            Item={"pk": f"SCOUT_COMMIT#{PROFILE_ID}", "sk": "GUARD", "version": 1, "updatedAt": SEED_TS}
        )
        view = ops.update_show_and_sell(
            _update_input(
                "evt-intra",
                key="intra-1",
                expected=1,
                startAt="2026-11-01T12:00:00.000000Z",
                endAt="2026-11-02T21:00:00.000000Z",
            ),
            SUB,
        )
        assert view["startAt"] == "2026-11-01T12:00:00.000000Z"
        commits = store._commit_rows(PROFILE_ID)
        assert len(commits) == 2
        assert {(commit["slotId"], commit["startAt"]) for commit in commits} == {
            ("s1", "2026-11-01T15:00:00.000000Z"),  # local Nov 1 09:00 CST
            ("s2", "2026-11-02T16:00:00.000000Z"),  # local Nov 2 10:00 CST
        }
        assert _guard_row(PROFILE_ID)["version"] == 2

    def test_reschedule_refuses_an_external_commitment_conflict(self, dynamodb_table: Any) -> None:
        """A scout's OTHER commitment overlapping a moved slot's new window refuses the reschedule.

        The scout's commitment on a different event stays in the conflict scan
        (only this event's moved slots' own rows are excluded): its window
        overlaps s1's new window, so the reschedule is a CONFLICT and nothing
        lands.
        """
        _seed_full_stack()
        _seed_event(
            "evt-ext",
            start_at="2026-10-30T06:00:00.000000Z",
            end_at="2026-11-01T06:00:00.000000Z",
            slots=[_slot("s1", "2026-10-30T07:00:00.000000Z", "2026-10-30T09:00:00.000000Z", capacity=2)],
        )
        _seed_signup("evt-ext", "s1", PROFILE_ID)
        # The scout's commitment on a DIFFERENT event: 09:00-11:00Z on Nov 2,
        # overlapping s1's new window (Nov 2 08:00-10:00Z after the shift).
        _seed_commitment(
            PROFILE_ID,
            "evt-ext-other",
            "sX",
            start_at="2026-11-02T09:00:00.000000Z",
            end_at="2026-11-02T11:00:00.000000Z",
        )
        tables.unit_campaign_ledger.put_item(
            Item={"pk": f"SCOUT_COMMIT#{PROFILE_ID}", "sk": "GUARD", "version": 1, "updatedAt": SEED_TS}
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell(
                _update_input(
                    "evt-ext",
                    key="ext-1",
                    expected=1,
                    startAt="2026-11-02T07:00:00.000000Z",
                    endAt="2026-11-02T15:00:00.000000Z",
                ),
                SUB,
            ),
        )
        assert error.message == "Scout PROFILE#p1 already has a commitment overlapping this window"
        row = _ledger_row("EVENT#evt-ext")
        assert row["version"] == 1  # nothing landed
        assert _idem_marker("updateShowAndSell", "ext-1") is None

    def test_reschedule_skips_the_capacity_check_for_zero_remaining_allocations(self, dynamodb_table: Any) -> None:
        """An OPEN allocation with no remaining quantity carries no capacity decision.

        The row still rides the transaction (window rewrite + BAL# CAS write),
        but the sweep-line capacity check only guards windows that still assign
        stock -- a fully sold allocation reschedules freely even against zero
        sellable kernel stock.
        """
        _seed_full_stack()
        _seed_event("evt-reschedule-zero", slots=[_slot("s1", F_1200, F_1330, capacity=2)])
        _seed_balance(kernel=0, sold=0, version=1)  # zero sellable stock
        _seed_alloc("evt-reschedule-zero", allocated=2, sold=2, released=0, remaining=0, version=1)
        view = ops.update_show_and_sell(
            _update_input("evt-reschedule-zero", key="zero-1", startAt=F_1000, endAt=F_1600), SUB
        )
        assert view["startAt"] == F_1000
        alloc = _ledger_row(store._alloc_sk(PRODUCT, "evt-reschedule-zero"))
        assert alloc["version"] == 2 and alloc["remainingQty"] == 0
        bal = _ledger_row(store._bal_sk(PRODUCT))
        assert bal["version"] == 2  # the CAS write still rides the transaction


class TestCancelShowAndSell:
    """The cancel mutation: the release/cancel cascade, the slot zeroing, the gates, replay, and the stale clash."""

    def test_cancel_cascade(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event(
            "evt-cancel",
            slots=[_slot("s1", F_1200, F_1330, capacity=4, active_count=2), _slot("s2", F_1330, F_1500, capacity=2)],
            product_ids=[PRODUCT],
        )
        _seed_alloc("evt-cancel", allocated=5, sold=0, released=1, remaining=2, version=1)  # OPEN: released
        _seed_alloc("evt-cancel", product_id=OTHER_PRODUCT, status="RELEASED", allocated=2, remaining=0, version=1)
        _seed_signup("evt-cancel", "s1", PROFILE_ID, version=3, actual_minutes=20)
        _seed_signup("evt-cancel", "s1", OTHER_PROFILE, version=1, actual_minutes=10)
        _seed_signup("evt-cancel", "s2", OTHER_PROFILE, version=2)
        _seed_signup("evt-cancel", "s1", "PROFILE#p3", status="CANCELLED", version=5, actual_minutes=45)
        _seed_commitment(PROFILE_ID, "evt-cancel", "s1", start_at=F_1200, end_at=F_1330)
        _seed_commitment(OTHER_PROFILE, "evt-cancel", "s1", start_at=F_1200, end_at=F_1330)
        _seed_commitment(OTHER_PROFILE, "evt-cancel", "s2", start_at=F_1330, end_at=F_1500)
        tables.unit_campaign_ledger.put_item(
            Item={"pk": f"SCOUT_COMMIT#{PROFILE_ID}", "sk": "GUARD", "version": 1, "updatedAt": SEED_TS}
        )
        tables.unit_campaign_ledger.put_item(
            Item={"pk": f"SCOUT_COMMIT#{OTHER_PROFILE}", "sk": "GUARD", "version": 1, "updatedAt": SEED_TS}
        )
        view = ops.cancel_show_and_sell(_cancel_input("evt-cancel", key="cancel-1"), SUB)
        assert view["status"] == "CANCELLED"
        assert view["cancellationReason"] == "rain canceled the fair"
        assert view["version"] == 2
        assert [slot["activeCount"] for slot in view["slots"]] == [0, 0]
        row = _ledger_row("EVENT#evt-cancel")
        assert row["status"] == "CANCELLED"
        assert row["version"] == 2
        assert [slot["activeCount"] for slot in row["slots"]] == [0, 0]
        # The OPEN allocation is released whole; the RELEASED one is untouched.
        alloc = _ledger_row(store._alloc_sk(PRODUCT, "evt-cancel"))
        assert alloc["status"] == "CANCELLED"
        assert alloc["remainingQty"] == 0
        assert alloc["releasedQty"] == 3  # the 1 released before plus the 2 remaining
        assert alloc["version"] == 2
        other = _ledger_row(store._alloc_sk(OTHER_PRODUCT, "evt-cancel"))
        assert other["status"] == "RELEASED"
        assert other["version"] == 1
        # Every ACTIVE signup is cancelled; the already-CANCELLED one keeps its minutes.
        p1 = _ledger_row(store._signup_sk("evt-cancel", "s1", PROFILE_ID))
        assert p1["status"] == "CANCELLED"
        assert p1["actualMinutes"] == 0
        assert p1["version"] == 4
        p2a = _ledger_row(store._signup_sk("evt-cancel", "s1", OTHER_PROFILE))
        assert p2a["status"] == "CANCELLED"
        assert p2a["version"] == 2
        p2b = _ledger_row(store._signup_sk("evt-cancel", "s2", OTHER_PROFILE))
        assert p2b["status"] == "CANCELLED"
        assert p2b["version"] == 3
        p3 = _ledger_row(store._signup_sk("evt-cancel", "s1", "PROFILE#p3"))
        assert p3["actualMinutes"] == 45  # untouched
        assert p3["version"] == 5
        # The three commitments are deleted; each guard bumps exactly once despite p2's two slots.
        assert store._commit_rows(PROFILE_ID) == []
        assert store._commit_rows(OTHER_PROFILE) == []
        assert _guard_row(PROFILE_ID)["version"] == 2
        assert _guard_row(OTHER_PROFILE)["version"] == 2
        # Exactly one release movement, and the marker names the event.
        movements = _movements()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "EVENT_RELEASE"
        assert _idem_marker("cancelShowAndSell", "cancel-1")["resultId"] == "evt-cancel"

    def test_cancel_gates(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-finalized", status="FINALIZED")
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell(_cancel_input("evt-finalized", key="cancel-2"), SUB)
        )
        assert error.message == "Cannot cancel a FINALIZED Show & Sell event"
        _seed_event("evt-cancelled", status="CANCELLED")
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell(_cancel_input("evt-cancelled", key="cancel-3"), SUB)
        )
        assert error.message == "Cannot cancel a CANCELLED Show & Sell event"
        # The reason is optional: an omitted reason cancels cleanly and records None.
        _seed_event("evt-reason")
        view = ops.cancel_show_and_sell(_cancel_input("evt-reason", key="cancel-4", reason=None), SUB)
        assert view["status"] == "CANCELLED"
        assert view["cancellationReason"] is None
        assert _ledger_row("EVENT#evt-reason").get("cancellationReason") is None

    def test_cancel_with_blank_reason_records_none(self, dynamodb_table: Any) -> None:
        """A whitespace-only reason is blank, not text: it records None like an omitted one."""
        _seed_full_stack()
        _seed_event("evt-blank-reason")
        view = ops.cancel_show_and_sell(_cancel_input("evt-blank-reason", key="blank-1", reason="   "), SUB)
        assert view["status"] == "CANCELLED"
        assert view["cancellationReason"] is None
        assert _ledger_row("EVENT#evt-blank-reason").get("cancellationReason") is None

    def test_cancel_state_matrix(self, dynamodb_table: Any) -> None:
        """Every unlocked status cancels; the locked pair refuses without touching the row.

        SCHEDULED (window not open), ACTIVE (window straddles now), ENDED
        (window closed, not finalized), and REOPENED (finalization suspended)
        all absorb the cancellation; FINALIZED and CANCELLED answer CONFLICT
        and keep their stored state untouched.
        """
        _seed_full_stack()
        active_start, active_end = _now_window()
        _seed_event("evt-m-scheduled", start_at=FAR_FUTURE, end_at=FAR_END)
        _seed_event("evt-m-active", start_at=active_start, end_at=active_end)
        _seed_event("evt-m-ended", start_at=P_0900, end_at=P_1200)
        _seed_event("evt-m-reopened", status="REOPENED")
        now = store._now_canonical()
        expected = {
            "evt-m-scheduled": "SCHEDULED",
            "evt-m-active": "ACTIVE",
            "evt-m-ended": "ENDED",
            "evt-m-reopened": "REOPENED",
        }
        for event_id, status in expected.items():
            assert store._effective_status(_ledger_row(f"EVENT#{event_id}") or {}, now) == status
            view = ops.cancel_show_and_sell(_cancel_input(event_id, key=f"matrix-{event_id}"), SUB)
            assert view["status"] == "CANCELLED"
            assert _ledger_row(f"EVENT#{event_id}")["status"] == "CANCELLED"
        _seed_event("evt-m-finalized", status="FINALIZED")
        _seed_event("evt-m-cancelled", status="CANCELLED")
        for event_id, status in (("evt-m-finalized", "FINALIZED"), ("evt-m-cancelled", "CANCELLED")):
            error = _expect_app_error(
                ErrorCode.CONFLICT,
                lambda: ops.cancel_show_and_sell(_cancel_input(event_id, key=f"matrix-{event_id}"), SUB),
            )
            assert error.message == f"Cannot cancel a {status} Show & Sell event"
            row = _ledger_row(f"EVENT#{event_id}")
            assert row["status"] == status  # the refused write changed nothing
        assert _movements() == []  # none of the refused writes released stock

    def test_cancel_refuses_a_second_cancellation(self, dynamodb_table: Any) -> None:
        """A CANCELLED event offers no duplicate work: a fresh key is refused, not replayed."""
        _seed_full_stack()
        _seed_event("evt-cancel-twice")
        _seed_alloc("evt-cancel-twice", allocated=2, remaining=2, version=1)
        first = ops.cancel_show_and_sell(_cancel_input("evt-cancel-twice", key="twice-1"), SUB)
        assert first["status"] == "CANCELLED"
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell(_cancel_input("evt-cancel-twice", key="twice-2"), SUB)
        )
        assert error.message == "Cannot cancel a CANCELLED Show & Sell event"
        row = _ledger_row("EVENT#evt-cancel-twice")
        assert row["status"] == "CANCELLED"
        assert row["version"] == 2  # the refused second write changed nothing
        assert len(_movements()) == 1  # the allocation was not released twice

    def test_cancel_allocation_race_surfaces_as_a_retryable_conflict(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A concurrent allocation rewrite between the read and the commit fails the CAS.

        The stale-read stub reports every allocation one version behind the
        stored row — the shape a concurrent sale write leaves behind — so the
        guarded release put's condition cannot match: the whole transaction
        aborts (event row, movements, and idempotency marker all stay unwritten)
        and the caller sees the retryable conflict.
        """
        _seed_full_stack()
        _seed_event("evt-cancel-race")
        _seed_alloc("evt-cancel-race", allocated=3, remaining=3, version=2)
        real = ops._event_allocations

        def stale_read(pk: str, event_id: str) -> List[Dict[str, Any]]:
            """Every allocation row one version behind the stored row."""
            return [{**row, "version": store._int_of(row.get("version")) - 1} for row in real(pk, event_id)]

        monkeypatch.setattr(ops, "_event_allocations", stale_read)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell(_cancel_input("evt-cancel-race", key="race-1"), SUB)
        )
        assert error.message == "Concurrent modification conflict"
        row = _ledger_row("EVENT#evt-cancel-race")
        assert row["status"] == "SCHEDULED"  # the whole transaction aborted
        assert row["version"] == 1
        assert _ledger_row(store._alloc_sk(PRODUCT, "evt-cancel-race"))["version"] == 2
        assert _movements() == []
        assert _idem_marker("cancelShowAndSell", "race-1") is None

    def test_cancel_event_without_slots(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-plain")  # no slots, no allocations, no signups
        view = ops.cancel_show_and_sell(_cancel_input("evt-plain", key="cancel-5"), SUB)
        assert view["status"] == "CANCELLED"
        assert view["slots"] == []
        assert view["version"] == 2
        assert _movements() == []

    def test_cancel_stale_version_and_replay(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-cancel-stale", version=2)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.cancel_show_and_sell(_cancel_input("evt-cancel-stale", key="cancel-6", expected=1), SUB),
        )
        assert error.message == "Concurrent modification conflict"
        row = _ledger_row("EVENT#evt-cancel-stale")
        assert row["status"] == "SCHEDULED"  # nothing landed
        assert row["version"] == 2
        assert _movements() == []
        assert _idem_marker("cancelShowAndSell", "cancel-6") is None
        _seed_event("evt-cancel-replay")
        _seed_alloc("evt-cancel-replay", allocated=2, remaining=2, version=1)
        first = ops.cancel_show_and_sell(_cancel_input("evt-cancel-replay", key="cancel-7"), SUB)
        second = ops.cancel_show_and_sell(_cancel_input("evt-cancel-replay", key="cancel-7"), SUB)
        assert second == first
        assert len(_movements()) == 1  # the replay did not release again
        assert _ledger_row("EVENT#evt-cancel-replay")["version"] == 2

    def test_cancel_refuses_active_sales(self, dynamodb_table: Any) -> None:
        """An event with a live (non-voided) sale is not cancellable: void it or finalize instead."""
        _seed_full_stack()
        _seed_event("evt-live-sale")
        _seed_alloc("evt-live-sale", allocated=3, remaining=3, version=1)
        _seed_sale("evt-live-sale", "sale-live", status="ACTIVE")
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell(_cancel_input("evt-live-sale", key="live-1"), SUB)
        )
        assert error.message == (
            "An event with active sales cannot be cancelled: void mistaken sales first, "
            "or finalize the event to settle real sales"
        )
        assert _ledger_row("EVENT#evt-live-sale")["status"] == "SCHEDULED"  # the refused cancel changed nothing
        assert _ledger_row(store._alloc_sk(PRODUCT, "evt-live-sale"))["version"] == 1
        assert _movements() == []
        assert _idem_marker("cancelShowAndSell", "live-1") is None

    def test_cancel_refuses_open_we_owe_obligations(self, dynamodb_table: Any) -> None:
        """An event with an open We Owe obligation is not cancellable: fulfill or void it first."""
        _seed_full_stack()
        _seed_event("evt-open-owe")
        _seed_obligation("evt-open-owe", "owe-open", status="OPEN", remaining=5)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell(_cancel_input("evt-open-owe", key="owe-1"), SUB)
        )
        assert error.message == (
            "An event with open We Owe obligations cannot be cancelled: fulfill the obligations "
            "or void the sales that created them first"
        )
        assert _ledger_row("EVENT#evt-open-owe")["status"] == "SCHEDULED"
        assert _idem_marker("cancelShowAndSell", "owe-1") is None

    def test_cancel_refuses_reopened_with_return_variance(self, dynamodb_table: Any) -> None:
        """A reopened event whose finalizations left net BAL# variance must re-finalize, not cancel.

        Each FINAL# row records the incremental varianceQty it applied to its
        product's BAL# row, so the guard sums per product across all
        finalizations: a single +2 refuses, and +2 on one product with -2 on
        another refuses too (both products strand their own adjustment even
        though the global sum is zero).
        """
        _seed_full_stack()
        _seed_event("evt-variance", status="REOPENED")
        _seed_finalization("evt-variance", status="SUSPENDED", return_lines=[{"productId": PRODUCT, "varianceQty": 2}])
        message = (
            "A reopened event with prior stock return variance cannot be cancelled: "
            "re-finalize the event to settle the return variance first"
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell(_cancel_input("evt-variance", key="var-1"), SUB)
        )
        assert error.message == message
        assert _ledger_row("EVENT#evt-variance")["status"] == "REOPENED"
        # Per-product granularity: +2 on one product and -2 on another strands BOTH.
        _seed_event("evt-variance-mixed", status="REOPENED")
        _seed_finalization(
            "evt-variance-mixed",
            status="SUSPENDED",
            return_lines=[
                {"productId": PRODUCT, "varianceQty": 2},
                {"productId": OTHER_PRODUCT, "varianceQty": -2},
            ],
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell(_cancel_input("evt-variance-mixed", key="var-2"), SUB)
        )
        assert error.message == message

    def test_cancel_succeeds_when_sales_voided_and_obligations_closed(self, dynamodb_table: Any) -> None:
        """Voided sales and CLOSED (fulfilled/cancelled) obligations are the non-blocking shapes."""
        _seed_full_stack()
        _seed_event("evt-settled")
        _seed_sale("evt-settled", "sale-void", status="VOIDED")
        _seed_obligation("evt-settled", "owe-fulfilled", status="CLOSED", close_reason="FULFILLED", remaining=0)
        _seed_obligation("evt-settled", "owe-cancelled", status="CLOSED", close_reason="CANCELLED", remaining=0)
        view = ops.cancel_show_and_sell(_cancel_input("evt-settled", key="settled-1"), SUB)
        assert view["status"] == "CANCELLED"
        assert _ledger_row("EVENT#evt-settled")["status"] == "CANCELLED"

    def test_cancel_succeeds_with_zero_net_return_variance(self, dynamodb_table: Any) -> None:
        """Offsetting finalization variances net to zero, so no BAL# adjustment strands."""
        _seed_full_stack()
        _seed_event("evt-net-zero", status="REOPENED")
        _seed_finalization(
            "evt-net-zero",
            version_number=1,
            status="SUPERSEDED",
            return_lines=[{"productId": PRODUCT, "varianceQty": 3}],
        )
        _seed_finalization(
            "evt-net-zero",
            version_number=2,
            status="SUSPENDED",
            return_lines=[{"productId": PRODUCT, "varianceQty": -3}],
        )
        view = ops.cancel_show_and_sell(_cancel_input("evt-net-zero", key="net-1"), SUB)
        assert view["status"] == "CANCELLED"
        assert _ledger_row("EVENT#evt-net-zero")["status"] == "CANCELLED"

    def test_cancel_succeeds_with_finalization_lacking_return_lines(self, dynamodb_table: Any) -> None:
        """A FINAL# row without returnLines contributes no variance (the guard's empty-list fallback)."""
        _seed_full_stack()
        _seed_event("evt-no-returns", status="REOPENED")
        _seed_finalization("evt-no-returns", status="SUSPENDED", return_lines=None)
        view = ops.cancel_show_and_sell(_cancel_input("evt-no-returns", key="no-returns-1"), SUB)
        assert view["status"] == "CANCELLED"

    def test_cancel_refuses_oversized_transaction(self, dynamodb_table: Any) -> None:
        """A cascade past the 100-op TransactWriteItems bound is a CONFLICT, not the uow's INVALID_INPUT.

        49 open allocations land exactly on the bound (2 + 2*49 = 100 ops) and
        cancel cleanly; the 50th pushes it to 102 and the cancel is refused
        before the transaction is built, so the caller can shed work and retry.
        """
        _seed_full_stack()
        _seed_event("evt-fits", version=1)
        for index in range(49):
            _seed_alloc("evt-fits", product_id=f"PROD#p{index}", allocated=1, remaining=1, version=1)
        assert ops.cancel_show_and_sell(_cancel_input("evt-fits", key="fits-1"), SUB)["status"] == "CANCELLED"
        _seed_event("evt-too-big", version=1)
        for index in range(50):
            _seed_alloc("evt-too-big", product_id=f"PROD#p{index}", allocated=1, remaining=1, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell(_cancel_input("evt-too-big", key="big-1"), SUB)
        )
        assert error.message == (
            "This event has too many open allocations and active signups to cancel in a single "
            "transaction; cancel some signups or clear allocations first and retry"
        )
        assert error.error_code == ErrorCode.CONFLICT  # the retryable code, never the uow's INVALID_INPUT
        assert _ledger_row("EVENT#evt-too-big")["status"] == "SCHEDULED"
        assert _ledger_row(store._alloc_sk("PROD#p0", "evt-too-big"))["version"] == 1  # untouched
        assert _idem_marker("cancelShowAndSell", "big-1") is None

    def test_cancel_clears_confirmation_and_rounding_draft(self, dynamodb_table: Any) -> None:
        """A cancelled signup drops its work confirmation, and the event drops any rounding draft."""
        _seed_full_stack()
        _seed_event("evt-confirm", slots=[_slot("s1", F_1200, F_1330, capacity=4, active_count=1)])
        tables.unit_campaign_ledger.update_item(
            Key={"pk": LEDGER_PK, "sk": "EVENT#evt-confirm"},
            UpdateExpression="SET #draft = :draft",
            ExpressionAttributeNames={"#draft": "roundingDraftByProfileId"},
            ExpressionAttributeValues={":draft": {PROFILE_ID: 50}},
        )
        # A CONFIRMED signup: the work-confirmation audit pair the cancel must clear.
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": LEDGER_PK,
                "sk": store._signup_sk("evt-confirm", "s1", PROFILE_ID),
                "status": "ACTIVE",
                "actualMinutes": 30,
                "version": 1,
                "campaignId": CAMPAIGN_ID,
                "profileId": PROFILE_ID,
                "showAndSellId": "evt-confirm",
                "slotId": "s1",
                "unitCampaignId": UC_ID,
                "confirmedAt": SEED_TS,
                "confirmedByAccountId": DB_CALLER,
                "createdAt": SEED_TS,
                "updatedAt": SEED_TS,
            }
        )
        view = ops.cancel_show_and_sell(_cancel_input("evt-confirm", key="confirm-1"), SUB)
        assert view["status"] == "CANCELLED"
        assert view["roundingDraft"] == []
        signup = _ledger_row(store._signup_sk("evt-confirm", "s1", PROFILE_ID))
        assert signup["status"] == "CANCELLED"
        assert signup["actualMinutes"] == 0
        assert signup["confirmedAt"] is None
        assert signup["confirmedByAccountId"] is None
        assert _ledger_row("EVENT#evt-confirm")["roundingDraftByProfileId"] == {}

    def test_cancel_reads_no_catalog_or_seller_name(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """The cancel cascade reads neither the catalog nor the seller-name GSI (PERF-1)."""
        _seed_full_stack()
        _seed_event("evt-no-reads", slots=[_slot("s1", F_1200, F_1330, capacity=2, active_count=1)])
        _seed_alloc("evt-no-reads", allocated=2, remaining=2, version=1)
        _seed_signup("evt-no-reads", "s1", PROFILE_ID, version=1)
        _seed_commitment(PROFILE_ID, "evt-no-reads", "s1", start_at=F_1200, end_at=F_1330)

        def forbidden(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("the cancel cascade must not read the catalog or seller names")

        monkeypatch.setattr(ops.ledger, "_catalog_products", forbidden)
        monkeypatch.setattr(ops.ledger, "_seller_name", forbidden)
        view = ops.cancel_show_and_sell(_cancel_input("evt-no-reads", key="no-reads-1"), SUB)
        assert view["status"] == "CANCELLED"


class TestAssignShowAndSellInventory:
    """The assign mutation: the three-way allocation plan, the sweep-line guards, the locks, replay, and the stale clash."""

    def test_initial_assign_writes_row_movement_and_balance(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-assign", product_ids=[])
        _seed_balance(kernel=10, sold=0, version=2)
        view = ops.assign_show_and_sell_inventory(
            _assign_input("evt-assign", key="assign-1", expected=1, quantity=4), SUB
        )
        assert view["event"]["version"] == 2
        assert view["event"]["productIds"] == [PRODUCT]
        assert view["warnings"] == []
        alloc = view["allocations"][0]
        assert alloc["status"] == "OPEN"
        assert alloc["allocatedQty"] == 4
        assert alloc["remainingQty"] == 4
        assert alloc["version"] == 1
        assert alloc["productName"] == "Widget"
        position = view["positions"][0]
        assert position["assignedOpenQty"] == 4
        assert position["unassignedKernelQty"] == 6
        assert position["sellableKernelQty"] == 10
        assert position["assignmentOverageQty"] == 0
        assert position["version"] == 3
        row = _ledger_row(store._alloc_sk(PRODUCT, "evt-assign"))
        assert row["status"] == "OPEN"
        assert row["remainingQty"] == 4
        assert row["version"] == 1
        movements = _movements()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "EVENT_ASSIGN"
        bal = _ledger_row(store._bal_sk(PRODUCT))
        assert bal["version"] == 3
        assert bal["kernelPhysicalQty"] == 10  # the assign delta is zero; only the version moves
        assert _idem_marker("assignShowAndSellInventory", "assign-1")["resultId"] == "evt-assign"

    def test_release_down_keeps_the_row_open(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-release", product_ids=[PRODUCT])
        _seed_alloc("evt-release", allocated=5, released=0, remaining=5, version=1)
        _seed_balance(kernel=10, sold=0, version=1)
        view = ops.assign_show_and_sell_inventory(
            _assign_input("evt-release", key="assign-2", expected=1, quantity=3), SUB
        )
        alloc = view["allocations"][0]
        assert alloc["status"] == "OPEN"
        assert alloc["releasedQty"] == 2
        assert alloc["remainingQty"] == 3
        assert alloc["version"] == 2
        assert len(_movements()) == 1
        assert _movements()[0]["movementType"] == "EVENT_RELEASE"

    def test_release_to_zero_marks_the_row_released(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-zero", product_ids=[PRODUCT])
        _seed_alloc("evt-zero", allocated=4, released=0, remaining=4, version=1)
        _seed_balance(kernel=10, sold=0, version=1)
        view = ops.assign_show_and_sell_inventory(
            _assign_input("evt-zero", key="assign-3", expected=1, quantity=0), SUB
        )
        alloc = view["allocations"][0]
        assert alloc["status"] == "RELEASED"
        assert alloc["releasedQty"] == 4
        assert alloc["remainingQty"] == 0
        assert alloc["version"] == 2
        assert len(_movements()) == 1
        assert _movements()[0]["movementType"] == "EVENT_RELEASE"

    def test_noop_target_equals_remaining(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-noop", product_ids=[PRODUCT])
        _seed_alloc("evt-noop", allocated=3, released=0, remaining=3, version=1)
        _seed_balance(kernel=10, sold=0, version=1)
        view = ops.assign_show_and_sell_inventory(
            _assign_input("evt-noop", key="assign-4", expected=1, quantity=3), SUB
        )
        alloc = view["allocations"][0]
        assert alloc["status"] == "OPEN"
        assert alloc["remainingQty"] == 3
        assert alloc["version"] == 1  # no rewrite: the version did not move
        assert _movements() == []  # a no-op records no movement
        assert _ledger_row(store._alloc_sk(PRODUCT, "evt-noop"))["version"] == 1
        assert view["event"]["version"] == 2  # the event still moves
        assert view["warnings"] == []
        assert _ledger_row(store._bal_sk(PRODUCT))["version"] == 2  # the delta-0 balance write still bumps

    def test_zero_target_without_prior_row(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-no-row", product_ids=[PRODUCT])
        _seed_balance(kernel=0, sold=0, version=0)
        view = ops.assign_show_and_sell_inventory(
            _assign_input("evt-no-row", key="assign-5", expected=1, quantity=0), SUB
        )
        alloc = view["allocations"][0]
        assert alloc["status"] == "RELEASED"  # the zero fallback row, never written
        assert alloc["remainingQty"] == 0
        assert alloc["version"] == 0
        assert view["warnings"] == []
        assert _ledger_row(store._alloc_sk(PRODUCT, "evt-no-row")) is None
        assert _movements() == []
        assert view["event"]["version"] == 2
        assert _ledger_row(store._bal_sk(PRODUCT))["version"] == 1

    def test_sequential_over_assignment_warns(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        # Adjacent windows [09:00, 12:00) and [12:00, 15:00) never overlap, so the
        # total of 6 over 4 sellable is a warning, not a conflict.
        _seed_event("evt-seq", start_at=F_1200, end_at=F_1500, product_ids=[PRODUCT])
        _seed_alloc("evt-seq-other", allocated=3, remaining=3, version=1, start_at=F_0900, end_at=F_1200)
        _seed_balance(kernel=4, sold=0, version=1)
        view = ops.assign_show_and_sell_inventory(_assign_input("evt-seq", key="assign-6", expected=1, quantity=3), SUB)
        warning = view["warnings"][0]
        assert warning["code"] == "SEQUENTIAL_OVER_ASSIGNMENT"
        assert warning["productId"] == PRODUCT
        assert warning["productName"] == "Widget"
        assert warning["sellableKernelQty"] == 4
        assert warning["totalAssignedQty"] == 6
        assert warning["overageQty"] == 2
        assert isinstance(warning["sellableKernelQty"], int)
        assert isinstance(warning["totalAssignedQty"], int)
        assert isinstance(warning["overageQty"], int)
        json.dumps(view["warnings"])  # every value is JSON-serializable for GraphQL
        position = view["positions"][0]
        assert position["assignedOpenQty"] == 6
        assert position["sellableKernelQty"] == 4
        assert position["unassignedKernelQty"] == 0
        assert position["assignmentOverageQty"] == 2

    def test_concurrent_over_assignment_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        # The overlapping windows [09:00, 15:00) and [10:00, 16:00) peak at 6 > 4.
        _seed_event("evt-conc", start_at=F_1000, end_at=F_1600, product_ids=[PRODUCT])
        _seed_alloc("evt-conc-other", allocated=3, remaining=3, version=1, start_at=F_0900, end_at=F_1500)
        _seed_balance(kernel=4, sold=0, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.assign_show_and_sell_inventory(
                _assign_input("evt-conc", key="assign-7", expected=1, quantity=3), SUB
            ),
        )
        assert "concurrently assigned" in error.message
        assert "only 4 sellable" in error.message
        # Nothing landed: the event, the balance, and the ledger are untouched.
        row = _ledger_row("EVENT#evt-conc")
        assert row["version"] == 1
        assert _ledger_row(store._alloc_sk(PRODUCT, "evt-conc")) is None
        assert _movements() == []
        assert _ledger_row(store._bal_sk(PRODUCT))["version"] == 1
        assert _idem_marker("assignShowAndSellInventory", "assign-7") is None

    def test_non_open_allocations_are_ignored(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-not-open", product_ids=[PRODUCT])
        _seed_alloc("evt-not-open-a", status="RELEASED", allocated=2, released=2, remaining=0, version=1)
        _seed_alloc("evt-not-open-b", status="CANCELLED", allocated=1, remaining=1, version=1)
        _seed_balance(kernel=4, sold=0, version=1)
        view = ops.assign_show_and_sell_inventory(
            _assign_input("evt-not-open", key="assign-8", expected=1, quantity=3), SUB
        )
        assert view["warnings"] == []  # the excluded rows do not count toward the total
        alloc = view["allocations"][0]
        assert alloc["status"] == "OPEN"
        assert alloc["remainingQty"] == 3

    def test_assign_locked_events_conflict(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-finalized", status="FINALIZED", start_at=FAR_FUTURE, end_at=FAR_END)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.assign_show_and_sell_inventory(_assign_input("evt-finalized", key="assign-9"), SUB),
        )
        assert error.message == "Cannot assign inventory a FINALIZED Show & Sell event"
        _seed_event("evt-cancelled-assign", status="CANCELLED")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.assign_show_and_sell_inventory(_assign_input("evt-cancelled-assign", key="assign-10"), SUB),
        )
        assert error.message == "Cannot assign inventory a CANCELLED Show & Sell event"

    def test_assign_stale_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-assign-stale", version=2, product_ids=[PRODUCT])
        _seed_balance(kernel=10, sold=0, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.assign_show_and_sell_inventory(
                _assign_input("evt-assign-stale", key="assign-11", expected=1, quantity=4), SUB
            ),
        )
        assert error.message == "Concurrent modification conflict"
        row = _ledger_row("EVENT#evt-assign-stale")
        assert row["version"] == 2  # nothing landed
        assert _ledger_row(store._alloc_sk(PRODUCT, "evt-assign-stale")) is None
        assert _movements() == []
        assert _ledger_row(store._bal_sk(PRODUCT))["version"] == 1

    def test_assign_replay(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-assign-replay", product_ids=[])
        _seed_balance(kernel=10, sold=0, version=2)
        payload = _assign_input("evt-assign-replay", key="assign-12", expected=1, quantity=4)
        first = ops.assign_show_and_sell_inventory(payload, SUB)
        second = ops.assign_show_and_sell_inventory(payload, SUB)
        assert second == first
        assert _ledger_row(store._alloc_sk(PRODUCT, "evt-assign-replay"))["version"] == 1
        assert len(_movements()) == 1
        assert _ledger_row(store._bal_sk(PRODUCT))["version"] == 3
        assert _ledger_row("EVENT#evt-assign-replay")["version"] == 2


class TestCreateShowAndSellSlots:
    """createShowAndSellSlots: the atomic bulk slot-creation mutation.

    One version-guarded event-row update carries every new slot; the whole
    batch validates before anything is queued, and the idempotency marker
    makes a retried request replay the stored result instead of appending the
    batch a second time.
    """

    def test_happy_path_creates_every_slot_atomically(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-slots", start_at=F_0900, end_at=F_1700, slots=[])
        items = [
            {"label": "Shift 1", "startAt": F_0900, "endAt": F_1100, "capacity": 4},
            {"startAt": F_1100, "endAt": F_1300, "capacity": 4},
            {"label": "  Shift 3  ", "startAt": F_1300, "endAt": F_1500, "capacity": 4},
            {"startAt": F_1500, "endAt": F_1700, "capacity": 4},
        ]
        result = schedule_ops.create_show_and_sell_slots(_create_slots_input("evt-slots", items=items), SUB)
        assert result["version"] == 2
        assert len(result["slots"]) == 4
        for slot in result["slots"]:
            assert slot["activeCount"] == 0
            assert slot["version"] == 1
            assert _CANONICAL_TS.match(slot["startAt"])
            assert _CANONICAL_TS.match(slot["endAt"])
        assert result["slots"][0]["label"] == "Shift 1"
        assert result["slots"][1]["label"] is None
        assert result["slots"][2]["label"] == "Shift 3"  # trimmed, like the single-slot path
        assert result["slots"][3]["label"] is None
        assert len({slot["slotId"] for slot in result["slots"]}) == 4  # unique ids
        row = _ledger_row("EVENT#evt-slots")
        assert row is not None
        assert len(row["slots"]) == 4
        assert row["version"] == 2
        assert _idem_marker("createShowAndSellSlots", "slots-1") is not None

    def test_replay_returns_the_stored_result(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-slots-replay", slots=[])
        payload = _create_slots_input("evt-slots-replay")
        first = schedule_ops.create_show_and_sell_slots(payload, SUB)
        second = schedule_ops.create_show_and_sell_slots(payload, SUB)
        assert second == first
        row = _ledger_row("EVENT#evt-slots-replay")
        assert row is not None
        assert len(row["slots"]) == 3  # the replay did not append the batch again
        assert row["version"] == 2

    def test_stale_expected_event_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-slots-stale", version=1, slots=[])
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.create_show_and_sell_slots(_create_slots_input("evt-slots-stale", expected=0), SUB),
        )
        assert error.message == "Concurrent modification conflict"
        row = _ledger_row("EVENT#evt-slots-stale")
        assert row is not None
        assert row["version"] == 1  # nothing landed
        assert not row.get("slots")

    def test_locked_event_refuses(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-slots-locked", status="FINALIZED", slots=[])
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.create_show_and_sell_slots(_create_slots_input("evt-slots-locked"), SUB),
        )
        assert error.message == "Cannot create slots on a FINALIZED Show & Sell event"

    def test_empty_or_missing_slot_list_refused(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-slots-empty", slots=[])
        for items in ([], "09:00-10:00", None):
            payload = _create_slots_input("evt-slots-empty", items=items)
            if items is None:
                payload.pop("slots")  # a missing "slots" argument resolves to None
            error = _expect_app_error(
                ErrorCode.INVALID_INPUT,
                lambda: schedule_ops.create_show_and_sell_slots(payload, SUB),
            )
            assert error.message == "At least one slot is required"

    def test_non_dict_item_refused(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-slots-bad-item", slots=[])
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: schedule_ops.create_show_and_sell_slots(
                _create_slots_input("evt-slots-bad-item", items=["nope"]), SUB
            ),
        )
        assert error.message == "Each slot item must be an object"

    def test_over_max_slots_refused(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        full = [_slot(f"slot-{i}", F_1200, F_1300, capacity=1) for i in range(20)]
        _seed_event("evt-slots-full", slots=full)
        one_item = [{"startAt": F_1300, "endAt": F_1400, "capacity": 2}]
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: schedule_ops.create_show_and_sell_slots(_create_slots_input("evt-slots-full", items=one_item), SUB),
        )
        assert error.message == "Show & Sell events support at most 20 slots"

    def test_item_outside_event_window_refused(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-slots-window", slots=[])
        outside = [{"startAt": F_1000, "endAt": F_1200, "capacity": 2}]  # starts before the event window
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: schedule_ops.create_show_and_sell_slots(
                _create_slots_input("evt-slots-window", items=outside), SUB
            ),
        )
        assert error.message == "Slot window must run forward and sit inside the event window"

    def test_non_admin_caller_denied(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-slots-no-grant", slots=[])
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: schedule_ops.create_show_and_sell_slots(_create_slots_input("evt-slots-no-grant"), "no-grant-sub"),
        )
        assert error.message == "Unit not found"
        row = _ledger_row("EVENT#evt-slots-no-grant")
        assert row is not None
        assert row["version"] == 1  # the denial wrote nothing


class TestScheduleMutationGuards:
    """The signup/cancel/confirm-work guard branches and the replay paths of the
    schedule mutations: the failure arcs the happy-path suites never reach.
    """

    def test_signup_happy_path_admin(self, dynamodb_table: Any) -> None:
        # A unit admin signs a scout up on any unlocked event: the self-service
        # window gate returns immediately for the admin path.
        _seed_full_stack()
        _seed_membership()
        _seed_event("evt-signup", slots=[_slot("slot-1", F_1200, F_1300, capacity=5)])
        view = schedule_ops.signup_scout_for_show_and_sell_slot(_signup_input("evt-signup"), SUB)
        assert view["status"] == "ACTIVE"
        assert view["version"] == 1
        assert view["profileId"] == PROFILE_ID
        row = _ledger_row("EVENT#evt-signup")
        assert row is not None
        assert row["slots"][0]["activeCount"] == 1

    def test_signup_without_membership_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-signup-no-membership", slots=[_slot("slot-1", F_1200, F_1300, capacity=5)])
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: schedule_ops.signup_scout_for_show_and_sell_slot(_signup_input("evt-signup-no-membership"), SUB),
        )
        assert error.message == "Scout is not an active member of this unit campaign"

    def test_signup_membership_of_a_different_campaign_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_membership(campaign_id="CAMPAIGN#camp-2")
        _seed_event("evt-signup-foreign-campaign", slots=[_slot("slot-1", F_1200, F_1300, capacity=5)])
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.signup_scout_for_show_and_sell_slot(_signup_input("evt-signup-foreign-campaign"), SUB),
        )
        assert error.message == "The scout's membership is tied to a different seller campaign"

    def test_signup_over_an_existing_active_signup_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_membership()
        _seed_event("evt-signup-dupe", slots=[_slot("slot-1", F_1200, F_1300, capacity=5, active_count=1)])
        _seed_signup("evt-signup-dupe", "slot-1", PROFILE_ID)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.signup_scout_for_show_and_sell_slot(_signup_input("evt-signup-dupe"), SUB),
        )
        assert error.message == "The scout is already signed up for this slot"

    def test_signup_for_a_missing_or_full_slot_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_membership()
        _seed_event("evt-signup-full", slots=[_slot("slot-1", F_1200, F_1300, capacity=1, active_count=1)])
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.signup_scout_for_show_and_sell_slot(_signup_input("evt-signup-full"), SUB),
        )
        assert error.message == "The slot does not exist or is already full"
        # A slot the event does not carry refuses the same way.
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.signup_scout_for_show_and_sell_slot(
                _signup_input("evt-signup-full", slot="ghost"), SUB
            ),
        )
        assert error.message == "The slot does not exist or is already full"

    def test_signup_overlapping_another_commitment_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_membership()
        _seed_event("evt-signup-conflict", slots=[_slot("slot-1", F_1200, F_1300, capacity=5)])
        _seed_commitment(PROFILE_ID, "other-event", "other-slot", start_at=F_1200, end_at=F_1500)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.signup_scout_for_show_and_sell_slot(_signup_input("evt-signup-conflict"), SUB),
        )
        assert error.message == f"Scout {PROFILE_ID} already has a commitment overlapping this window"

    def test_signup_replay(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_membership()
        _seed_event("evt-signup-replay", slots=[_slot("slot-1", F_1200, F_1300, capacity=5)])
        payload = _signup_input("evt-signup-replay")
        first = schedule_ops.signup_scout_for_show_and_sell_slot(payload, SUB)
        second = schedule_ops.signup_scout_for_show_and_sell_slot(payload, SUB)
        assert second == first
        row = _ledger_row("EVENT#evt-signup-replay")
        assert row is not None
        assert row["slots"][0]["activeCount"] == 1  # the replay did not double-count

    def test_scout_signup_on_an_ended_event_is_refused(self, dynamodb_table: Any) -> None:
        # The scout's own write needs a SCHEDULED or ACTIVE event: a past window
        # (ENDED) refuses even though the event is not locked.
        _seed_scout_stack()
        _seed_event(
            "evt-signup-ended",
            start_at=P_0900,
            end_at=P_1200,
            slots=[_slot("slot-1", P_0900, P_1000, capacity=5)],
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.signup_scout_for_show_and_sell_slot(
                _signup_input("evt-signup-ended", profile="scout-1"), SCOUT_SUB
            ),
        )
        assert error.message == "Scouts can only sign up on a SCHEDULED or ACTIVE Show & Sell event, not ENDED"

    def test_scout_signup_for_a_started_slot_is_refused(self, dynamodb_table: Any) -> None:
        # An ACTIVE event accepts admin writes, but a scout's own signup needs a
        # slot whose start is still ahead.
        _seed_scout_stack()
        start_at, end_at = _now_window()
        started = store.canonical_utc_iso(datetime.now(timezone.utc) - timedelta(minutes=30))
        ahead = store.canonical_utc_iso(datetime.now(timezone.utc) + timedelta(minutes=30))
        _seed_event(
            "evt-signup-started", start_at=start_at, end_at=end_at, slots=[_slot("slot-1", started, ahead, capacity=5)]
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.signup_scout_for_show_and_sell_slot(
                _signup_input("evt-signup-started", profile="scout-1"), SCOUT_SUB
            ),
        )
        assert error.message == "Scouts can only sign up for a slot that has not started yet"

    def test_cancel_of_a_missing_or_stale_signup_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_membership()
        _seed_event("evt-cancel-missing", slots=[_slot("slot-1", F_1200, F_1300, capacity=5)])
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.cancel_show_and_sell_signup(_cancel_signup_input("evt-cancel-missing"), SUB),
        )
        assert error.message == "The signup is missing, already cancelled, or its version has changed"
        # A stale expectedVersion refuses the same way.
        _seed_signup("evt-cancel-missing", "slot-1", PROFILE_ID)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: schedule_ops.cancel_show_and_sell_signup(
                _cancel_signup_input("evt-cancel-missing", expected=0), SUB
            ),
        )
        assert error.message == "The signup is missing, already cancelled, or its version has changed"

    def test_cancel_of_an_orphaned_signup_stays_available(self, dynamodb_table: Any) -> None:
        # The event no longer carries the slot: an orphaned signup is still
        # cancellable by its scout (there is no start to judge), and the
        # commitment delete is skipped because the slot's window is unknown.
        _seed_scout_stack()
        _seed_event("evt-cancel-orphan", slots=[])
        _seed_signup("evt-cancel-orphan", "slot-gone", SCOUT_PROFILE)
        view = schedule_ops.cancel_show_and_sell_signup(
            _cancel_signup_input("evt-cancel-orphan", profile="scout-1", slot="slot-gone"), SCOUT_SUB
        )
        assert view["status"] == "CANCELLED"
        assert view["version"] == 2

    def test_cancel_replay(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_membership()
        _seed_event("evt-cancel-replay", slots=[_slot("slot-1", F_1200, F_1300, capacity=5, active_count=1)])
        _seed_signup("evt-cancel-replay", "slot-1", PROFILE_ID)
        payload = _cancel_signup_input("evt-cancel-replay")
        first = schedule_ops.cancel_show_and_sell_signup(payload, SUB)
        second = schedule_ops.cancel_show_and_sell_signup(payload, SUB)
        assert second == first
        assert second["status"] == "CANCELLED"

    def test_confirm_work_without_an_active_signup_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event(
            "evt-confirm-missing", start_at=P_0900, end_at=P_1200, slots=[_slot("slot-1", P_0900, P_1000, capacity=5)]
        )
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: schedule_ops.confirm_show_and_sell_work(_confirm_work_input("evt-confirm-missing"), SUB),
        )
        assert error.message == "No active signup for slot slot-1"

    def test_confirm_work_views_every_active_signup_once_per_scout(self, dynamodb_table: Any) -> None:
        # The same scout holds two slots of the event: the seller-name lookup
        # runs once, and the second view hits the memoized cache.
        _seed_full_stack()
        _seed_event(
            "evt-confirm-two",
            start_at=P_0900,
            end_at=P_1200,
            slots=[
                _slot("slot-1", P_0900, P_1000, capacity=5, active_count=1),
                _slot("slot-2", P_1000, P_1100, capacity=5, active_count=1),
            ],
        )
        _seed_signup("evt-confirm-two", "slot-1", PROFILE_ID)
        _seed_signup("evt-confirm-two", "slot-2", PROFILE_ID)
        payload = _confirm_work_input(
            "evt-confirm-two",
            work=[
                {"slotId": "slot-1", "profileId": "p1", "actualMinutes": 30},
                {"slotId": "slot-2", "profileId": "p1", "actualMinutes": 30},
            ],
        )
        signups = schedule_ops.confirm_show_and_sell_work(payload, SUB)
        assert len(signups) == 2
        assert {signup["slotId"] for signup in signups} == {"slot-1", "slot-2"}
        assert all(signup["actualMinutes"] == 30 for signup in signups)

    def test_confirm_work_replay(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event(
            "evt-confirm-replay",
            start_at=P_0900,
            end_at=P_1200,
            slots=[_slot("slot-1", P_0900, P_1000, capacity=5, active_count=1)],
        )
        _seed_signup("evt-confirm-replay", "slot-1", PROFILE_ID)
        payload = _confirm_work_input(
            "evt-confirm-replay", work=[{"slotId": "slot-1", "profileId": "p1", "actualMinutes": 30}]
        )
        first = schedule_ops.confirm_show_and_sell_work(payload, SUB)
        second = schedule_ops.confirm_show_and_sell_work(payload, SUB)
        assert second == first
        assert len(second) == 1

    def test_upsert_replay(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-upsert-replay", slots=[])
        payload = {
            "showAndSellId": "evt-upsert-replay",
            "label": "Morning",
            "startAt": F_1200,
            "endAt": F_1300,
            "capacity": 5,
            "expectedEventVersion": 1,
            "idempotencyKey": "upsert-1",
        }
        first = schedule_ops.upsert_show_and_sell_slot(payload, SUB)
        second = schedule_ops.upsert_show_and_sell_slot(payload, SUB)
        assert second == first
        row = _ledger_row("EVENT#evt-upsert-replay")
        assert row is not None
        assert len(row["slots"]) == 1  # the replay did not append again

    def test_delete_replay(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_event("evt-delete-replay", slots=[_slot("slot-1", F_1200, F_1300, capacity=5)])
        payload = {
            "showAndSellId": "evt-delete-replay",
            "slotId": "slot-1",
            "expectedVersion": 1,
            "idempotencyKey": "delete-1",
        }
        first = schedule_ops.delete_show_and_sell_slot(payload, SUB)
        second = schedule_ops.delete_show_and_sell_slot(payload, SUB)
        assert second == first
        row = _ledger_row("EVENT#evt-delete-replay")
        assert row is not None
        assert row["slots"] == []
        assert row["version"] == 2

    def test_slot_move_of_the_end_only_reuses_the_commitment_key(self, dynamodb_table: Any) -> None:
        # A same-start window edit moves only the slot's end: the commitment's
        # sort key carries the start, so no delete fires -- the put replaces it.
        _seed_full_stack()
        _seed_membership()
        _seed_event("evt-slot-end-only-move", slots=[_slot("slot-1", F_1200, F_1330, capacity=5, active_count=1)])
        _seed_signup("evt-slot-end-only-move", "slot-1", PROFILE_ID, actual_minutes=30)
        _seed_commitment(PROFILE_ID, "evt-slot-end-only-move", "slot-1", start_at=F_1200, end_at=F_1330)
        payload = {
            "showAndSellId": "evt-slot-end-only-move",
            "slotId": "slot-1",
            "startAt": F_1200,
            "endAt": F_1300,
            "capacity": 5,
            "expectedSlotVersion": 1,
            "expectedEventVersion": 1,
            "idempotencyKey": "slot-end-only-move-1",
        }
        view = schedule_ops.upsert_show_and_sell_slot(payload, SUB)
        slot = view["slots"][0]
        assert slot["startAt"] == F_1200
        assert slot["endAt"] == F_1300
        assert slot["version"] == 2
        row = _ledger_row("EVENT#evt-slot-end-only-move")
        assert row is not None
        assert row["version"] == 2

    def test_slot_window_cannot_drop_below_confirmed_work(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_membership()
        _seed_event("evt-slot-shrink", slots=[_slot("slot-1", F_1200, F_1330, capacity=5, active_count=1)])
        _seed_signup("evt-slot-shrink", "slot-1", PROFILE_ID, actual_minutes=90)
        payload = {
            "showAndSellId": "evt-slot-shrink",
            "slotId": "slot-1",
            "startAt": F_1200,
            "endAt": F_1300,
            "capacity": 5,
            "expectedSlotVersion": 1,
            "expectedEventVersion": 1,
            "idempotencyKey": "slot-shrink-1",
        }
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: schedule_ops.upsert_show_and_sell_slot(payload, SUB))
        assert (
            error.message == "Slot window cannot drop below 90 confirmed work minutes: the new window spans 60 minutes"
        )


class TestLambdaHandlerRouter:
    """The decorated router: the caller gate, unknown fields, argument shapes, and query/mutation unwrapping."""

    def test_unauthenticated_callers(self) -> None:
        message = _expect_error(
            ErrorCode.UNAUTHORIZED,
            ops.lambda_handler({"arguments": {}, "info": {"fieldName": "unitCampaignShowAndSells"}}, None),
        )
        assert message == "You must be signed in to use Show & Sell operations"
        message = _expect_error(
            ErrorCode.UNAUTHORIZED,
            ops.lambda_handler({"arguments": {}, "identity": "nope", "info": {"fieldName": "createShowAndSell"}}, None),
        )
        assert message == "You must be signed in to use Show & Sell operations"

    def test_unknown_field(self) -> None:
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            ops.lambda_handler(
                {"arguments": {}, "identity": {"sub": SUB}, "info": {"fieldName": "totallyUnknownField"}}, None
            ),
        )
        assert message == "Unsupported operation: totallyUnknownField"

    def test_missing_input(self) -> None:
        # A mutation with empty arguments carries no "input" object.
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            ops.lambda_handler(
                {"arguments": {}, "identity": {"sub": SUB}, "info": {"fieldName": "createShowAndSell"}}, None
            ),
        )
        assert message == "Missing input"
        # An event with no "arguments" key at all resolves to the same empty mapping.
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            ops.lambda_handler({"identity": {"sub": SUB}, "info": {"fieldName": "updateShowAndSell"}}, None),
        )
        assert message == "Missing input"

    def test_query_takes_direct_arguments(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign()
        _seed_profile()
        result = ops.lambda_handler(
            {
                "arguments": {"campaignId": "camp-1"},
                "identity": {"sub": SUB},
                "info": {"fieldName": "scoutCampaignOpportunities"},
            },
            None,
        )
        assert result == []  # the scout's campaign joins no unit campaign

    def test_query_missing_required_argument(self) -> None:
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            ops.lambda_handler(
                {"arguments": {}, "identity": {"sub": SUB}, "info": {"fieldName": "unitCampaignShowAndSells"}}, None
            ),
        )
        assert message == "Argument 'unitCampaignId' is required"

    def test_mutation_unwraps_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        result = ops.lambda_handler(
            {
                "arguments": {
                    "input": {
                        "unitCampaignId": UC_ID,
                        "startAt": F_1200,
                        "endAt": F_1500,
                        "locationName": "Community Hall",
                        "idempotencyKey": "route-1",
                    }
                },
                "identity": {"sub": SUB},
                "info": {"fieldName": "createShowAndSell"},
            },
            None,
        )
        assert result["status"] == "SCHEDULED"
        assert _lookup_row(result["showAndSellId"]) is not None

    def test_create_show_and_sell_slots_dispatches_through_the_router(self, dynamodb_table: Any) -> None:
        # The bulk slot-creation field rides the same input-wrapped dispatch as
        # every other schedule mutation.
        _seed_full_stack()
        _seed_event("evt-route-slots", slots=[])
        result = ops.lambda_handler(
            {
                "arguments": {
                    "input": {
                        "showAndSellId": "evt-route-slots",
                        "slots": [{"startAt": F_1200, "endAt": F_1300, "capacity": 5}],
                        "expectedEventVersion": 1,
                        "idempotencyKey": "route-slots-1",
                    }
                },
                "identity": {"sub": SUB},
                "info": {"fieldName": "createShowAndSellSlots"},
            },
            None,
        )
        assert len(result["slots"]) == 1
        assert result["version"] == 2
        row = _ledger_row("EVENT#evt-route-slots")
        assert row is not None and len(row["slots"]) == 1
