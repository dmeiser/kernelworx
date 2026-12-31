"""Unit tests for the reporting dataset reads (slice 6A).

Direct op-function calls riding moto DynamoDB through the conftest
``dynamodb_table`` fixture, mirroring the Show & Sell dataset suite: the
unit-campaign admin bundle and its PII-redacted order lines, plus the
participant-safe scout dataset. The roster's multi-page collection and the
order page's empty-intermediate-page step ride canned ``ledger._query_page``
pages (a live table cannot produce an empty page that still carries a
cursor); every other branch rides the seeded stack. The scout dataset ends
with a recursive walk proving no admin, actor, buyer, cash, finalization,
or other-scout field ever leaves the handler.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

import pytest

from src.domain import inventory as inventory_rules
from src.handlers import inventory_ledger_ops as ledger
from src.handlers import reporting_dataset_ops as ops
from src.handlers import show_and_sell_store as store
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-1"
ADMIN_SUB = "admin-sub-1"
DB_CALLER = f"ACCOUNT#{ADMIN_SUB}"
SELLER_SUB = "seller-sub-2"
DB_SELLER = f"ACCOUNT#{SELLER_SUB}"
STRANGER_SUB = "stranger-sub-3"
READER_SUB = "reader-sub-4"
DB_READER = f"ACCOUNT#{READER_SUB}"
CATALOG_ID = "CATALOG#cat-1"
CATALOG_NAME = "Fall Catalog"
PRODUCT = "PROD#widget-1"
OTHER_PRODUCT = "PROD#gadget-1"
ALPHA_PRODUCT = "PROD#alpha-1"
UC_SK = "UC#row-1"
UC_ID = "UC#unit-1#row-1"
FOREIGN_UC_ID = "UC#unit-1#row-2"
LEDGER_PK = UC_ID  # ledger_pk() keeps the UC#-prefixed spelling as-is
EVENT_A = "ss-event-a"
EVENT_B = "ss-event-b"
EVENT_C = "ss-event-c"
EVENT_D = "ss-event-d"
PROFILE_P1 = "PROFILE#p1"
PROFILE_P2 = "PROFILE#p2"
PROFILE_P3 = "PROFILE#p3"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
OTHER_CAMPAIGN = "CAMPAIGN#camp-2"
GHOST_CAMPAIGN = "CAMPAIGN#camp-9"
SEED_TS = "2026-01-15T10:00:00.000000Z"
PAST_START = "2000-01-10T09:00:00.000000Z"  # a far-past window derives ENDED
PAST_END = "2000-01-10T12:00:00.000000Z"
LATER_PAST_START = "2000-01-10T13:00:00.000000Z"
LATER_PAST_END = "2000-01-10T16:00:00.000000Z"
FUTURE_START = "2027-06-01T09:00:00.000000Z"
FUTURE_END = "2027-06-01T12:00:00.000000Z"
SALE_TS = "2026-01-10T00:00:00.000000Z"
LATER_TS = "2026-02-01T00:00:00.000000Z"
OBE_1_TS = "2026-01-01T00:00:00.000000Z"
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")

# The 27 keys the admin bundle answers with, and the exact 13-key
# ShowAndSellOpportunity projection and 12-key order-line projection.
_BUNDLE_FIELDS = frozenset(
    {
        "unitId",
        "unitDisplayName",
        "unitType",
        "city",
        "state",
        "splitDefault",
        "councilNeedBasis",
        "unitNumber",
        "unitTimezone",
        "unitCampaignId",
        "campaignName",
        "campaignYear",
        "isActive",
        "catalogId",
        "catalogName",
        "catalogProducts",
        "roster",
        "inventoryPositions",
        "custodyBalances",
        "events",
        "allocations",
        "signups",
        "sales",
        "finalizations",
        "weOweObligations",
        "creditSummaries",
        "snapshotAt",
    }
)
_OPPORTUNITY_FIELDS = frozenset(
    {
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
        # The booth-sheet extras the shared projection always emits: we-owe
        # derives from the event row, while the catalog products and the
        # strictly-active payment methods load once per joined dataset.
        "weOweEnabled",
        "catalogProducts",
        "unitPaymentMethods",
    }
)
_ORDER_LINE_FIELDS = frozenset(
    {
        "orderId",
        "lineItemId",
        "profileId",
        "campaignId",
        "sellerName",
        "orderDate",
        "productId",
        "productName",
        "quantity",
        "fulfilledQuantity",
        "pricePerUnitCents",
        "subtotalCents",
    }
)

# The scout dataset must never carry these keys or values anywhere in its tree.
_FORBIDDEN_KEYS = frozenset(
    {
        "buyerName",
        "customerName",
        "customerPhone",
        "customerAddress",
        "email",
        "notes",
        "paymentMethod",
        "paymentMethodSnapshot",
        "actorAccountId",
        "confirmedByAccountId",
        "confirmedAt",
        "joinedByAccountId",
        "removedByAccountId",
        "idempotencyKey",
        "cash",
        "finalizationId",
        "salesSnapshot",
        "roundingDraftByProfileId",
        "approvedAmountCents",
        "wholePoolCents",
        "calculatedExpectedCashCents",
        "manualAdjustmentCents",
        "adjustedExpectedCashCents",
        "actualCashCents",
        "discrepancyCents",
        "unassignedCents",
        "totalCreditCents",
        "baseShareCents",
        "roundingCents",
    }
)
_FORBIDDEN_VALUES = frozenset(
    {
        "Jane Buyer",
        "Sam Buyer",
        PROFILE_P2,
        "Zeta Seller",
        "+15551234567",
        "jane@example.com",
        "Gift wrap",
        "Visa",
        "ss-event-ghost",
        "FINAL#ss-event-a#0001",
    }
)


def _expect_app_error(code: str, call: Any) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == code
    return raised.value


def _assert_canonical_ts(ts: Any) -> None:
    """The handlers stamp canonical UTC instants; assert the shape, not the value."""
    assert isinstance(ts, str)
    assert _CANONICAL_TS.match(ts), f"not a canonical UTC instant: {ts!r}"


def _collect_tree_values(node: Any, out: List[Any]) -> None:
    """Every dict key and every string in ``node``, recursively."""
    if isinstance(node, dict):
        for key, value in node.items():
            out.append(key)
            _collect_tree_values(value, out)
    elif isinstance(node, list):
        for item in node:
            _collect_tree_values(item, out)
    elif isinstance(node, str):
        out.append(node)


def _assert_no_leakage(result: Dict[str, Any]) -> None:
    """The recursive guard: no forbidden key or value anywhere in the tree."""
    values: List[Any] = []
    _collect_tree_values(result, values)
    for value in values:
        assert value not in _FORBIDDEN_KEYS, f"forbidden key leaked: {value!r}"
        assert value not in _FORBIDDEN_VALUES, f"forbidden value leaked: {value!r}"


def _patch_query_pages(
    monkeypatch: pytest.MonkeyPatch, pages: List[Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]]
) -> List[Dict[str, Any]]:
    """Serve canned ``ledger._query_page`` pages in order; return the kwargs each call saw."""
    seen: List[Dict[str, Any]] = []
    queue = list(pages)

    def fake(table: Any, kwargs: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        items, key = queue.pop(0)
        seen.append(kwargs)
        return items, key

    monkeypatch.setattr(ledger, "_query_page", fake)
    return seen


def _patch_order_query_pages(
    monkeypatch: pytest.MonkeyPatch, pages: List[Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]]
) -> List[Dict[str, Any]]:
    """Canned pages for the orders GSI only; every other query rides the real table."""
    real_query_page = ledger._query_page
    seen: List[Dict[str, Any]] = []
    queue = list(pages)

    def fake(table: Any, kwargs: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        if kwargs.get("IndexName") == ledger._ORDERS_GSI:
            seen.append(kwargs)
            return queue.pop(0)
        return real_query_page(table, kwargs)

    monkeypatch.setattr(ledger, "_query_page", fake)
    return seen


def _seed_metadata(payment_methods: Optional[List[Dict[str, Any]]] = None) -> None:
    """The unit's METADATA row: every text field the admin bundle reads."""
    item: Dict[str, Any] = {
        "pk": f"UNIT#{UNIT}",
        "sk": "METADATA",
        "unitType": "Pack",
        "unitNumber": 158,
        "displayName": "Pack 158",
        "city": "Springfield",
        "state": "IL",
        "splitDefault": "EQUAL",
        "councilNeedBasis": "PHYSICAL_STOCK",
        "timezone": "America/Chicago",
        "adminCount": 1,
        "version": 1,
    }
    if payment_methods is not None:
        item["paymentMethods"] = payment_methods
    tables.units.put_item(Item=item)


def _seed_grant() -> None:
    """The admin caller's GRANT row (the unit-admin proof)."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"GRANT#{DB_CALLER}",
            "accountId": DB_CALLER,
            "unitId": UNIT,
            "role": "ADMIN",
            "version": 1,
        }
    )


def _seed_uc_row() -> None:
    """The unit-campaign row the ledger context and the scout join both load."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "catalogId": CATALOG_ID,
            "campaignName": "Fall Festival",
            "campaignYear": 2026,
            "isActive": True,
            "version": 1,
        }
    )


def _seed_unit_stack() -> None:
    """The admin stack: metadata, grant, and the unit-campaign row."""
    _seed_metadata()
    _seed_grant()
    _seed_uc_row()


def _seed_catalog() -> None:
    """The catalog row with its name and three products, seeded out of sort order."""
    tables.catalogs.put_item(
        Item={
            "catalogId": CATALOG_ID,
            "catalogName": CATALOG_NAME,
            "products": [
                {"productId": OTHER_PRODUCT, "productName": "Gadget", "priceCents": 2500, "sortOrder": 1},
                {
                    "productId": PRODUCT,
                    "productName": "Widget",
                    "priceCents": 1500,
                    "sortOrder": 2,
                    "description": "A sturdy widget",
                },
                {"productId": ALPHA_PRODUCT, "productName": "Alpha", "priceCents": 100, "sortOrder": 1},
            ],
        }
    )


def _seed_member(profile_id: str, campaign_id: str, *, seller_name: Optional[str] = None) -> None:
    """One roster membership row under the unit campaign's partition."""
    item: Dict[str, Any] = {
        "pk": f"UNIT#{UNIT}",
        "sk": f"{UC_SK}#MEMBER#{profile_id}",
        "profileId": profile_id,
        "campaignId": campaign_id,
        "status": "ACTIVE",
        "joinedAt": SEED_TS,
        "version": 1,
    }
    if seller_name is not None:
        item["sellerName"] = seller_name
    tables.units.put_item(Item=item)


def _seed_profile(profile_id: str, *, seller_name: Any = "Sam Seller") -> None:
    """A profiles row owned by the seller account, for the seller-name lookups."""
    item: Dict[str, Any] = {"ownerAccountId": DB_SELLER, "profileId": profile_id}
    if seller_name is not None:
        item["sellerName"] = seller_name
    tables.profiles.put_item(Item=item)


def _seed_campaign_row(profile_id: str, campaign_id: str, *, name: str = "Fall Festival", year: int = 2026) -> None:
    """The campaigns-table row the campaignId GSI resolves."""
    tables.campaigns.put_item(
        Item={
            "profileId": profile_id,
            "campaignId": campaign_id,
            "campaignName": name,
            "campaignYear": year,
            "catalogId": CATALOG_ID,
        }
    )


def _seed_join_guard(campaign_id: str = CAMPAIGN_ID, uc_id: str = UC_ID) -> None:
    """The seller campaign's active-membership guard row."""
    tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{campaign_id}", "sk": "GUARD", "activeUnitCampaignId": uc_id})


def _seed_read_share(profile_id: str, target_sub: str) -> None:
    """A READ share of the profile onto another account."""
    tables.shares.put_item(
        Item={
            "profileId": profile_id,
            "targetAccountId": f"ACCOUNT#{target_sub}",
            "permissions": ["READ"],
            "ownerAccountId": DB_SELLER,
        }
    )


# Extra vocabulary for the event matrix: the slot windows, the cancelled
# event's earlier window, and the earlier obligation stamp.
SLOT_1_START = "2000-01-10T10:00:00.000000Z"
SLOT_1_END = "2000-01-10T11:00:00.000000Z"
SLOT_2_START = "2000-01-10T13:00:00.000000Z"
SLOT_2_END = "2000-01-10T14:00:00.000000Z"
EVENT_B_START = "2000-01-10T08:00:00.000000Z"
EVENT_B_END = "2000-01-10T09:30:00.000000Z"
OBE_2_TS = "2025-12-31T00:00:00.000000Z"


def _slot(slot_id: str, label: str, start_at: str, end_at: str, *, active: int = 1) -> Dict[str, Any]:
    """One stored event slot dict."""
    return {
        "slotId": slot_id,
        "label": label,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": 2,
        "activeCount": active,
        "version": 1,
    }


def _seed_event(
    event_id: str,
    *,
    status: str,
    start_at: str,
    end_at: str,
    slots: Optional[List[Dict[str, Any]]] = None,
    cancellation: Optional[str] = None,
    location: str = "Community Hall",
) -> None:
    """One ledger EVENT# row; omitted slots/cancellation mirror a sparse stored row."""
    row: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"EVENT#{event_id}",
        "showAndSellId": event_id,
        "unitId": UNIT,
        "unitCampaignId": UC_ID,
        "locationName": location,
        "address": "123 Main St",
        "startAt": start_at,
        "endAt": end_at,
        "status": status,
        "splitMethod": "EQUAL",
        "weOweEnabled": True,
        "productIds": [PRODUCT],
        "version": 1,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if cancellation is not None:
        row["cancellationReason"] = cancellation
    if slots is not None:
        row["slots"] = slots
    tables.unit_campaign_ledger.put_item(Item=row)


def _seed_signup(
    event_id: str,
    slot_id: str,
    profile_id: str,
    *,
    minutes: int,
    status: str = "ACTIVE",
    campaign_id: str = CAMPAIGN_ID,
) -> None:
    """One ledger SIGNUP# row carrying the admin-visible audit fields."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"SIGNUP#{event_id}#{slot_id}#{profile_id}",
            "showAndSellId": event_id,
            "slotId": slot_id,
            "unitCampaignId": UC_ID,
            "profileId": profile_id,
            "campaignId": campaign_id,
            "status": status,
            "actualMinutes": minutes,
            "confirmedByAccountId": DB_CALLER,
            "confirmedAt": SEED_TS,
            "version": 1,
            "createdAt": SEED_TS,
            "updatedAt": SEED_TS,
        }
    )


def _seed_allocation(event_id: str, product_id: str, *, remaining: int = 1) -> None:
    """One ledger ALLOC# row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"ALLOC#{product_id}#{event_id}",
            "unitCampaignId": UC_ID,
            "showAndSellId": event_id,
            "productId": product_id,
            "startAt": PAST_START,
            "endAt": PAST_END,
            "status": "OPEN",
            "allocatedQty": 2,
            "soldQty": 1,
            "releasedQty": 0,
            "remainingQty": remaining,
            "version": 1,
            "updatedAt": SEED_TS,
        }
    )


def _seed_balance(product_id: str, *, physical: int = 10, sold: int = 2, council: int = 3) -> None:
    """One ledger BAL# row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{product_id}",
            "kernelPhysicalQty": physical,
            "soldInPossessionQty": sold,
            "councilOnOrderQty": council,
            "version": 2,
            "updatedAt": SEED_TS,
        }
    )


def _seed_custody(profile_id: str, product_id: str, *, campaign_id: str = CAMPAIGN_ID, qty: int = 1) -> None:
    """One ledger CUSTODY# row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"CUSTODY#{profile_id}#{product_id}",
            "profileId": profile_id,
            "campaignId": campaign_id,
            "productId": product_id,
            "withScoutQty": qty,
            "version": 1,
            "updatedAt": SEED_TS,
        }
    )


def _seed_sale(event_id: str, sale_id: str, *, sale_at: str, total_cents: int) -> None:
    """One ledger SALE# row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"SALE#{event_id}#{sale_id}",
            "saleId": sale_id,
            "saleAt": sale_at,
            "showAndSellId": event_id,
            "status": "RECORDED",
            "totalCents": total_cents,
            "revision": 0,
            "version": 1,
            "lineItems": [
                {
                    "productId": PRODUCT,
                    "unitPriceCentsSnapshot": total_cents,
                    "immediateQty": 1,
                    "weOweQty": 0,
                    "subtotalCents": total_cents,
                }
            ],
        }
    )


def _seed_obligation(we_owe_id: str, *, created_at: str, remaining: int, reserved: int) -> None:
    """One ledger WE_OWE# obligation row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"WE_OWE#{we_owe_id}",
            "weOweId": we_owe_id,
            "showAndSellId": EVENT_A,
            "productId": PRODUCT,
            "createdAt": created_at,
            "unitPriceCentsSnapshot": 500,
            "originalQty": 2,
            "fulfilledQty": 0,
            "cancelledQty": 0,
            "remainingQty": remaining,
            "reservedQty": reserved,
            "version": 1,
            "fulfillments": [],
        }
    )


def _seed_finalization(event_id: str, version_number: int) -> None:
    """One ledger FINAL# row with the cash and credit vocabulary the views coerce."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"FINAL#{event_id}#{version_number:04d}",
            "showAndSellId": event_id,
            "versionNumber": version_number,
            "sourceEventVersion": 3,
            "wholePoolCents": 3500,
            "saleCount": 2,
            "totalConfirmedMinutes": 105,
            "cash": {
                "calculatedExpectedCashCents": 3500,
                "manualAdjustmentCents": 0,
                "adjustedExpectedCashCents": 3500,
                "actualCashCents": 3400,
                "discrepancyCents": -100,
            },
            "returnLines": [],
            "credits": [
                {
                    "showAndSellId": event_id,
                    "actualMinutes": 45,
                    "baseShareCents": 300,
                    "roundingCents": 0,
                    "totalCreditCents": 300,
                }
            ],
            "warnings": [],
            "salesSnapshot": [{"saleId": "sale-1", "totalCents": 1500}],
        }
    )


def _seed_credit_summary(entries: List[Dict[str, Any]], *, campaign_id: str = CAMPAIGN_ID) -> None:
    """One ledger CREDIT_SUMMARY# row for the seller campaign."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"CREDIT_SUMMARY#{campaign_id}",
            "profileId": PROFILE_P1,
            "sellerName": "Sam Seller",
            "approvedAmountCents": 300,
            "version": 1,
            "entries": entries,
        }
    )


def _seed_ledger_stack(*, credit_row: bool = True) -> None:
    """The full ledger partition under the shared event matrix.

    The four events span the status arcs (a past SCHEDULED window deriving
    ENDED, a CANCELLED row, a FINALIZED row, a future SCHEDULED row with no
    slots); the signups give the caller one ACTIVE row per worked event plus
    one other-scout row; the sales and obligations are seeded out of their
    view-sort order so the sorts are proven, not assumed. The credit row
    pairs one entry with a real event and one with a ghost event id; the
    ``credit_row=False`` variant drops it entirely for the ``or {}`` arc.
    """
    _seed_event(
        EVENT_A,
        status="SCHEDULED",
        start_at=PAST_START,
        end_at=PAST_END,
        slots=[
            _slot("slot-1", "Morning", SLOT_1_START, SLOT_1_END),
            _slot("slot-2", "Afternoon", SLOT_2_START, SLOT_2_END),
        ],
    )
    _seed_event(EVENT_B, status="CANCELLED", start_at=EVENT_B_START, end_at=EVENT_B_END, cancellation="Weather hold")
    _seed_event(
        EVENT_C,
        status="FINALIZED",
        start_at=LATER_PAST_START,
        end_at=LATER_PAST_END,
        slots=[_slot("slot-1", "Morning", SLOT_1_START, SLOT_1_END)],
    )
    _seed_event(EVENT_D, status="SCHEDULED", start_at=FUTURE_START, end_at=FUTURE_END, location="Riverside Annex")
    _seed_signup(EVENT_A, "slot-1", PROFILE_P1, minutes=45)
    _seed_signup(EVENT_C, "slot-9", PROFILE_P1, minutes=60)
    _seed_signup(EVENT_B, "slot-1", PROFILE_P2, minutes=10)
    _seed_allocation(EVENT_A, PRODUCT)
    _seed_balance(PRODUCT)
    _seed_custody(PROFILE_P1, PRODUCT, qty=2)
    _seed_custody(PROFILE_P1, ALPHA_PRODUCT, qty=1)
    _seed_custody(PROFILE_P1, OTHER_PRODUCT, campaign_id=OTHER_CAMPAIGN, qty=3)
    _seed_custody(PROFILE_P2, PRODUCT, qty=1)
    _seed_sale(EVENT_A, "sale-1", sale_at=LATER_TS, total_cents=2000)
    _seed_sale(EVENT_A, "sale-2", sale_at=SALE_TS, total_cents=1500)
    _seed_obligation("we-owe-1", created_at=OBE_1_TS, remaining=2, reserved=1)
    _seed_obligation("we-owe-2", created_at=OBE_2_TS, remaining=1, reserved=0)
    _seed_finalization(EVENT_A, 1)
    if credit_row:
        _seed_credit_summary(
            [
                {
                    "showAndSellId": EVENT_A,
                    "amountCents": 300,
                    "actualMinutes": 45,
                    "finalizationId": "FINAL#ss-event-a#0001",
                },
                {"showAndSellId": "ss-event-ghost", "amountCents": 500},
            ]
        )


def _member_row(profile_id: str, campaign_id: str, *, seller_name: Optional[str] = None) -> Dict[str, Any]:
    """One membership row dict, for the canned roster pages."""
    row: Dict[str, Any] = {
        "profileId": profile_id,
        "campaignId": campaign_id,
        "status": "ACTIVE",
        "joinedAt": SEED_TS,
        "version": 1,
    }
    if seller_name is not None:
        row["sellerName"] = seller_name
    return row


def _patch_roster_query_pages(
    monkeypatch: pytest.MonkeyPatch, pages: List[Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]]
) -> List[Dict[str, Any]]:
    """Canned pages for the units base-table roster walk; the GSI reads ride the real table."""
    seen: List[Dict[str, Any]] = []
    queue = list(pages)

    def fake_query(**kwargs: Any) -> Dict[str, Any]:
        seen.append(kwargs)
        items, key = queue.pop(0)
        response: Dict[str, Any] = {"Items": items}
        if key is not None:
            response["LastEvaluatedKey"] = key
        return response

    monkeypatch.setattr(tables.units, "query", fake_query)
    return seen


def _seed_order(
    order_id: str, *, sort_key: str, profile_id: str, lines: Optional[List[Dict[str, Any]]] = None, pii: bool = False
) -> None:
    """One orders row under the unit campaign's GSI, with optional PII fields."""
    item: Dict[str, Any] = {
        "campaignId": CAMPAIGN_ID,
        "orderId": f"ORDER#camp-1#{order_id}",
        "unitCampaignId": UC_ID,
        "orderSortKey": sort_key,
        "profileId": profile_id,
        "orderDate": SEED_TS,
    }
    if lines is not None:
        item["lineItems"] = lines
    if pii:
        item.update(
            {
                "customerName": "Jane Buyer",
                "customerPhone": "+15551234567",
                "customerAddress": "456 Oak Ave",
                "email": "jane@example.com",
                "notes": "Gift wrap",
                "paymentMethod": "Visa",
                "buyerName": "Sam Buyer",
                "totalAmountCents": 4500,
            }
        )
    tables.orders.put_item(Item=item)


def _seed_orders_stack() -> None:
    """Three orders under the unit campaign -- two for p1 and one for p2 -- so the
    seller-name cache resolves two profiles across three rows, and the GSI
    descending order (order-3, order-2, order-1) differs from the sk order."""
    _seed_order(
        "order-1",
        sort_key=f"{SEED_TS}#ORDER#camp-1#order-1",
        profile_id=PROFILE_P1,
        pii=True,
        lines=[
            {
                "lineItemId": "line-1a",
                "productId": PRODUCT,
                "productName": "Widget",
                "quantity": 2,
                "fulfilledQuantity": 1,
                "pricePerUnitCents": 1500,
                "subtotalCents": 3000,
            }
        ],
    )
    _seed_order(
        "order-2",
        sort_key=f"{LATER_TS}#ORDER#camp-1#order-2",
        profile_id=PROFILE_P1,
        lines=[
            {
                "productId": OTHER_PRODUCT,
                "quantity": 1,
                "fulfilledQuantity": 0,
                "pricePerUnitCents": 2500,
                "subtotalCents": 2500,
            }
        ],
    )
    _seed_order(
        "order-3",
        sort_key=f"{LATER_TS}#ORDER#camp-1#order-3",
        profile_id=PROFILE_P2,
        lines=[
            {
                "lineItemId": "line-3a",
                "productId": ALPHA_PRODUCT,
                "productName": "Alpha",
                "quantity": 3,
                "fulfilledQuantity": 3,
                "pricePerUnitCents": 100,
                "subtotalCents": 300,
            }
        ],
    )


def _seed_redaction_stack() -> None:
    """One PII-laden order with a line, plus one order carrying no lineItems at all."""
    _seed_order(
        "order-pii",
        sort_key=f"{SEED_TS}#ORDER#camp-1#order-pii",
        profile_id=PROFILE_P1,
        pii=True,
        lines=[
            {
                "lineItemId": "line-pii",
                "productId": PRODUCT,
                "productName": "Widget",
                "quantity": 1,
                "fulfilledQuantity": 1,
                "pricePerUnitCents": 1500,
                "subtotalCents": 1500,
            }
        ],
    )
    _seed_order("order-empty", sort_key=f"{LATER_TS}#ORDER#camp-1#order-empty", profile_id=PROFILE_P1, pii=True)
    _seed_profile(PROFILE_P1)


class TestRosterRows:
    """The roster collection: the multi-page walk and the single-page walk."""

    def test_multi_page_collection(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """A live table cannot page a three-row prefix, so the walk rides canned pages."""
        _seed_catalog()
        _seed_profile(PROFILE_P1)
        _seed_campaign_row(PROFILE_P1, CAMPAIGN_ID)
        _seed_profile(PROFILE_P3, seller_name=42)
        _seed_campaign_row(PROFILE_P3, CAMPAIGN_ID)
        cursor: Dict[str, Any] = {"pk": f"UNIT#{UNIT}", "sk": f"{UC_SK}#MEMBER#{PROFILE_P1}"}
        prefix = f"{UC_SK}#MEMBER#"
        seen = _patch_roster_query_pages(
            monkeypatch,
            [
                ([_member_row(PROFILE_P1, CAMPAIGN_ID)], cursor),
                (
                    [
                        _member_row(PROFILE_P3, CAMPAIGN_ID),
                        _member_row(PROFILE_P2, GHOST_CAMPAIGN, seller_name="Zeta Fallback"),
                    ],
                    None,
                ),
            ],
        )
        roster = ops._roster_views(f"UNIT#{UNIT}", prefix, {})
        assert [member["profileId"] for member in roster] == [PROFILE_P3, PROFILE_P1, PROFILE_P2]
        assert len(seen) == 2
        assert "ExclusiveStartKey" not in seen[0]
        assert seen[1]["ExclusiveStartKey"] == cursor
        assert seen[0]["ExpressionAttributeValues"][":prefix"] == prefix
        assert seen[0]["ConsistentRead"] is True
        fallback = next(member for member in roster if member["profileId"] == PROFILE_P2)
        assert fallback["sellerName"] == "Zeta Fallback"
        assert fallback["campaignName"] is None
        assert fallback["scoutCampaignCatalogId"] is None


class TestUnitCampaignDataset:
    """The admin bundle: the full 27-key snapshot, the roster arcs, and the admin gate."""

    def _seed_stack(self) -> None:
        """The full admin stack: unit rows, catalog, ledger matrix, and the three-member roster."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_ledger_stack()
        _seed_member(PROFILE_P1, CAMPAIGN_ID)
        _seed_profile(PROFILE_P1)
        _seed_campaign_row(PROFILE_P1, CAMPAIGN_ID)
        # p2 carries no profile row and no campaign row: the roster falls back
        # to the member-row seller name and reports the missing campaign as None.
        _seed_member(PROFILE_P2, GHOST_CAMPAIGN, seller_name="Zeta Fallback")
        # p3's profile sellerName is a number, so both seller-name sources are
        # unusable and the view reports None.
        _seed_member(PROFILE_P3, CAMPAIGN_ID)
        _seed_profile(PROFILE_P3, seller_name=42)
        _seed_campaign_row(PROFILE_P3, CAMPAIGN_ID)

    def test_full_snapshot(self, dynamodb_table: Any) -> None:
        """The 27-key bundle with every scalar the metadata and campaign rows carry."""
        self._seed_stack()
        bundle = ops.unit_campaign_dataset({"unitCampaignId": UC_ID}, ADMIN_SUB)
        assert set(bundle) == _BUNDLE_FIELDS
        assert bundle["unitId"] == UNIT
        assert bundle["unitDisplayName"] == "Pack 158"
        assert bundle["unitType"] == "Pack"
        assert bundle["city"] == "Springfield"
        assert bundle["state"] == "IL"
        assert bundle["splitDefault"] == "EQUAL"
        assert bundle["councilNeedBasis"] == "PHYSICAL_STOCK"
        assert bundle["unitNumber"] == 158
        assert type(bundle["unitNumber"]) is int
        assert bundle["unitTimezone"] == "America/Chicago"
        assert bundle["unitCampaignId"] == UC_ID
        assert bundle["campaignName"] == "Fall Festival"
        assert bundle["campaignYear"] == 2026
        assert type(bundle["campaignYear"]) is int
        assert bundle["isActive"] is True
        assert bundle["catalogId"] == CATALOG_ID
        assert bundle["catalogName"] == CATALOG_NAME
        _assert_canonical_ts(bundle["snapshotAt"])

    def test_catalog_products_sorted(self, dynamodb_table: Any) -> None:
        """catalogProducts answers in (sortOrder, productName, productId) order with int cents."""
        self._seed_stack()
        bundle = ops.unit_campaign_dataset({"unitCampaignId": UC_ID}, ADMIN_SUB)
        products = bundle["catalogProducts"]
        assert [(p["productName"], p["sortOrder"], p["priceCents"]) for p in products] == [
            ("Alpha", 1, 100),
            ("Gadget", 1, 2500),
            ("Widget", 2, 1500),
        ]
        assert all(type(p["priceCents"]) is int and type(p["sortOrder"]) is int for p in products)
        assert next(p for p in products if p["productName"] == "Widget")["description"] == "A sturdy widget"
        assert next(p for p in products if p["productName"] == "Alpha")["description"] is None

    def test_inventory_positions(self, dynamodb_table: Any) -> None:
        """Every catalog product answers with its position; the balance-less ones read zero."""
        self._seed_stack()
        bundle = ops.unit_campaign_dataset({"unitCampaignId": UC_ID}, ADMIN_SUB)
        positions = bundle["inventoryPositions"]
        assert len(positions) == 3
        widget = next(p for p in positions if p["productId"] == PRODUCT)
        assert widget["productName"] == "Widget"
        assert widget["kernelPhysicalQty"] == 10
        assert widget["soldInPossessionQty"] == 2
        assert widget["sellableKernelQty"] == 8
        assert widget["assignedOpenQty"] == 1
        assert widget["withScoutQty"] == 3
        assert widget["uncoveredWeOweQty"] == 2
        assert widget["unfulfilledIndividualQty"] == 0
        assert widget["actualCouncilDemandQty"] == 2
        assert widget["version"] == 2
        assert widget["updatedAt"] == SEED_TS
        gadget = next(p for p in positions if p["productId"] == OTHER_PRODUCT)
        assert gadget["kernelPhysicalQty"] == 0
        assert gadget["withScoutQty"] == 3
        assert gadget["assignedOpenQty"] == 0

    def test_roster_sort_and_fallbacks(self, dynamodb_table: Any) -> None:
        """The roster sorts by seller name then profile id, with both fallback arcs."""
        self._seed_stack()
        bundle = ops.unit_campaign_dataset({"unitCampaignId": UC_ID}, ADMIN_SUB)
        roster = bundle["roster"]
        assert [member["profileId"] for member in roster] == [PROFILE_P3, PROFILE_P1, PROFILE_P2]
        unnamed = roster[0]
        assert unnamed["sellerName"] is None
        assert unnamed["campaignName"] == "Fall Festival"
        assert unnamed["scoutCampaignCatalogId"] == CATALOG_ID
        assert unnamed["removedAt"] is None
        assert type(unnamed["version"]) is int
        named = roster[1]
        assert named["sellerName"] == "Sam Seller"
        assert named["campaignName"] == "Fall Festival"
        fallback = roster[2]
        assert fallback["sellerName"] == "Zeta Fallback"
        assert fallback["campaignName"] is None
        assert fallback["scoutCampaignCatalogId"] is None
        assert fallback["campaignId"] == GHOST_CAMPAIGN
        assert fallback["status"] == "ACTIVE"

    def test_event_ledger_views(self, dynamodb_table: Any) -> None:
        """Events, allocations, signups, sales, finalizations, obligations, and credits."""
        self._seed_stack()
        bundle = ops.unit_campaign_dataset({"unitCampaignId": UC_ID}, ADMIN_SUB)
        events = bundle["events"]
        assert [event["showAndSellId"] for event in events] == [EVENT_B, EVENT_A, EVENT_C, EVENT_D]
        assert [event["effectiveStatus"] for event in events] == ["CANCELLED", "ENDED", "FINALIZED", "SCHEDULED"]
        assert events[1]["slots"][0]["slotId"] == "slot-1"
        assert events[3]["slots"] == []
        assert events[0]["cancellationReason"] == "Weather hold"
        assert events[1]["productIds"] == [PRODUCT]
        assert type(events[1]["version"]) is int
        allocations = bundle["allocations"]
        assert len(allocations) == 1
        assert allocations[0]["productName"] == "Widget"
        assert allocations[0]["allocatedQty"] == 2
        assert allocations[0]["soldQty"] == 1
        assert allocations[0]["remainingQty"] == 1
        assert allocations[0]["status"] == "OPEN"
        assert type(allocations[0]["allocatedQty"]) is int
        signups = bundle["signups"]
        assert len(signups) == 3
        own = next(s for s in signups if s["profileId"] == PROFILE_P1 and s["showAndSellId"] == EVENT_A)
        assert own["sellerName"] == "Sam Seller"
        assert own["confirmedByAccountId"] == DB_CALLER
        assert own["actualMinutes"] == 45
        other = next(s for s in signups if s["profileId"] == PROFILE_P2)
        assert other["sellerName"] is None
        assert other["actualMinutes"] == 10
        sales = bundle["sales"]
        assert [sale["saleId"] for sale in sales] == ["sale-2", "sale-1"]
        assert sales[0]["saleAt"] == SALE_TS
        assert sales[1]["saleAt"] == LATER_TS
        assert sales[0]["totalCents"] == 1500
        assert type(sales[0]["totalCents"]) is int
        assert sales[0]["lineItems"][0]["subtotalCents"] == 1500
        finalizations = bundle["finalizations"]
        assert len(finalizations) == 1
        finalization = finalizations[0]
        assert finalization["showAndSellId"] == EVENT_A
        assert finalization["versionNumber"] == 1
        assert type(finalization["versionNumber"]) is int
        assert finalization["cash"]["actualCashCents"] == 3400
        assert type(finalization["cash"]["actualCashCents"]) is int
        assert "salesSnapshot" not in finalization
        assert finalization["credits"][0]["totalCreditCents"] == 300
        assert finalization["totalConfirmedMinutes"] == 105
        obligations = bundle["weOweObligations"]
        assert [obligation["weOweId"] for obligation in obligations] == ["we-owe-2", "we-owe-1"]
        assert obligations[0]["createdAt"] == OBE_2_TS
        assert obligations[0]["uncoveredQty"] == 1
        assert obligations[1]["uncoveredQty"] == 1
        assert obligations[0]["totalValueCents"] == 1000
        assert type(obligations[0]["remainingQty"]) is int
        credits = bundle["creditSummaries"]
        assert len(credits) == 1
        assert credits[0]["profileId"] == PROFILE_P1
        assert credits[0]["sellerName"] == "Sam Seller"
        assert credits[0]["approvedAmountCents"] == 300
        assert type(credits[0]["approvedAmountCents"]) is int
        assert len(credits[0]["entries"]) == 2
        assert credits[0]["entries"][0]["amountCents"] == 300
        assert type(credits[0]["entries"][0]["amountCents"]) is int
        assert credits[0]["entries"][1]["showAndSellId"] == "ss-event-ghost"

    def test_custody_balances(self, dynamodb_table: Any) -> None:
        """Every custody row of the unit campaign, resolved through the seller names."""
        self._seed_stack()
        bundle = ops.unit_campaign_dataset({"unitCampaignId": UC_ID}, ADMIN_SUB)
        custody = bundle["custodyBalances"]
        assert len(custody) == 4
        widget = next(v for v in custody if v["profileId"] == PROFILE_P1 and v["productId"] == PRODUCT)
        assert widget["sellerName"] == "Sam Seller"
        assert widget["productName"] == "Widget"
        assert widget["withScoutQty"] == 2
        assert widget["unitCampaignId"] == UC_ID
        assert widget["campaignId"] == CAMPAIGN_ID
        assert type(widget["withScoutQty"]) is int
        stranger = next(v for v in custody if v["profileId"] == PROFILE_P2)
        assert stranger["sellerName"] is None

    def test_seller_name_memoized_once_per_profile(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """Roster, signups, and custody balances share one seller-name lookup per distinct profile."""
        self._seed_stack()
        real = ledger._seller_name
        calls: List[str] = []

        def counting(profile_id: str) -> Optional[str]:
            calls.append(profile_id)
            return real(profile_id)

        monkeypatch.setattr(ledger, "_seller_name", counting)
        bundle = ops.unit_campaign_dataset({"unitCampaignId": UC_ID}, ADMIN_SUB)
        assert len(bundle["roster"]) == 3
        # Signups resolve p1 then p2 (p1's second signup rides the cache), the roster adds
        # only p3, and every custody row hits the cache: three profiles, three lookups.
        assert calls == [PROFILE_P1, PROFILE_P2, PROFILE_P3]
        assert ledger._seller_name is counting  # the memo block restored the original

    def test_seller_name_restored_after_a_memo_block_error(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failure inside the memoized block still restores ledger._seller_name (the finally arc)."""
        self._seed_stack()
        real = ledger._seller_name

        def boom(row: Dict[str, Any]) -> Dict[str, Any]:
            raise RuntimeError("signup view exploded")

        monkeypatch.setattr(store, "_signup_view", boom)
        with pytest.raises(RuntimeError):
            ops.unit_campaign_dataset({"unitCampaignId": UC_ID}, ADMIN_SUB)
        assert ledger._seller_name is real

    def test_non_admin_denied(self, dynamodb_table: Any) -> None:
        """A caller without the unit's GRANT row cannot read the bundle."""
        _seed_unit_stack()
        _seed_catalog()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.unit_campaign_dataset({"unitCampaignId": UC_ID}, STRANGER_SUB)
        )
        assert error.message == "Unit not found"


class TestUnitCampaignOrderLines:
    """The order-line page: GSI pagination, the empty-page step, the seller cache, and the redaction."""

    def test_pagination_limit_one(self, dynamodb_table: Any) -> None:
        """limit=1 walks the GSI descending, one order per page, chaining tokens."""
        _seed_unit_stack()
        _seed_orders_stack()
        _seed_profile(PROFILE_P1)
        _seed_profile(PROFILE_P2, seller_name="Zeta Seller")
        first = ops.unit_campaign_order_lines({"unitCampaignId": UC_ID, "limit": 1}, ADMIN_SUB)
        assert len(first["items"]) == 1
        assert first["items"][0]["orderId"] == "ORDER#camp-1#order-3"
        assert first["items"][0]["sellerName"] == "Zeta Seller"
        assert first["nextToken"] is not None
        second = ops.unit_campaign_order_lines(
            {"unitCampaignId": UC_ID, "limit": 1, "nextToken": first["nextToken"]}, ADMIN_SUB
        )
        assert len(second["items"]) == 1
        assert second["items"][0]["orderId"] == "ORDER#camp-1#order-2"
        # The line without a lineItemId falls back to "<orderId>#<idx>", and the
        # line without a productName reads the empty string.
        assert second["items"][0]["lineItemId"] == "ORDER#camp-1#order-2#0"
        assert second["items"][0]["productName"] == ""
        assert second["items"][0]["sellerName"] == "Sam Seller"
        assert second["nextToken"] is not None
        third = ops.unit_campaign_order_lines(
            {"unitCampaignId": UC_ID, "limit": 1, "nextToken": second["nextToken"]}, ADMIN_SUB
        )
        assert len(third["items"]) == 1
        assert third["items"][0]["orderId"] == "ORDER#camp-1#order-1"
        assert third["items"][0]["lineItemId"] == "line-1a"
        assert third["items"][0]["productName"] == "Widget"
        assert third["nextToken"] is None
        line = third["items"][0]
        assert line["quantity"] == 2 and type(line["quantity"]) is int
        assert line["fulfilledQuantity"] == 1 and type(line["fulfilledQuantity"]) is int
        assert line["pricePerUnitCents"] == 1500 and type(line["pricePerUnitCents"]) is int
        assert line["subtotalCents"] == 3000 and type(line["subtotalCents"]) is int

    def test_empty_intermediate_page(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """A page with no rows but a cursor steps past it to the next page."""
        _seed_unit_stack()
        _seed_profile(PROFILE_P1)
        cursor: Dict[str, Any] = {
            "campaignId": CAMPAIGN_ID,
            "orderId": "ORDER#camp-1#order-x",
            "unitCampaignId": UC_ID,
            "orderSortKey": "2026-01-20T00:00:00.000000Z#ORDER#camp-1#order-x",
        }
        seen = _patch_order_query_pages(
            monkeypatch,
            [
                ([], cursor),
                (
                    [
                        {
                            "campaignId": CAMPAIGN_ID,
                            "orderId": "ORDER#camp-1#order-1",
                            "unitCampaignId": UC_ID,
                            "orderSortKey": "2026-01-19T00:00:00.000000Z#ORDER#camp-1#order-1",
                            "profileId": PROFILE_P1,
                            "orderDate": SEED_TS,
                            "lineItems": [
                                {
                                    "productId": PRODUCT,
                                    "productName": "Widget",
                                    "quantity": 1,
                                    "fulfilledQuantity": 1,
                                    "pricePerUnitCents": 1500,
                                    "subtotalCents": 1500,
                                }
                            ],
                        }
                    ],
                    None,
                ),
            ],
        )
        result = ops.unit_campaign_order_lines({"unitCampaignId": UC_ID, "limit": 5}, ADMIN_SUB)
        assert len(result["items"]) == 1
        assert result["items"][0]["orderId"] == "ORDER#camp-1#order-1"
        assert result["items"][0]["sellerName"] == "Sam Seller"
        assert result["nextToken"] is None
        assert len(seen) == 2
        assert "ExclusiveStartKey" not in seen[0]
        assert seen[1]["ExclusiveStartKey"] == cursor

    def test_empty_stack(self, dynamodb_table: Any) -> None:
        """No orders under the unit campaign answers with an empty page and no token."""
        _seed_unit_stack()
        result = ops.unit_campaign_order_lines({"unitCampaignId": UC_ID}, ADMIN_SUB)
        assert result == {"items": [], "nextToken": None}

    def test_seller_name_cache(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """Three orders across two profiles resolve the seller name twice, not three times."""
        _seed_unit_stack()
        _seed_orders_stack()
        _seed_profile(PROFILE_P1)
        _seed_profile(PROFILE_P2, seller_name="Zeta Seller")
        real_seller_name = ledger._seller_name
        calls: List[str] = []

        def counting(profile_id: str) -> Optional[str]:
            calls.append(profile_id)
            return real_seller_name(profile_id)

        monkeypatch.setattr(ledger, "_seller_name", counting)
        result = ops.unit_campaign_order_lines({"unitCampaignId": UC_ID}, ADMIN_SUB)
        assert len(result["items"]) == 3
        # Descending GSI order is p2, p1, p1: the third row hits the cache.
        assert calls == [PROFILE_P2, PROFILE_P1]

    def test_pii_redaction(self, dynamodb_table: Any) -> None:
        """The order-line view is exactly the twelve redacted keys; buyer PII never rides."""
        _seed_unit_stack()
        _seed_redaction_stack()
        result = ops.unit_campaign_order_lines({"unitCampaignId": UC_ID}, ADMIN_SUB)
        # The order without lineItems contributes no line at all.
        assert len(result["items"]) == 1
        item = result["items"][0]
        assert set(item) == _ORDER_LINE_FIELDS
        assert item["orderId"] == "ORDER#camp-1#order-pii"
        assert item["lineItemId"] == "line-pii"
        assert item["profileId"] == PROFILE_P1
        assert item["campaignId"] == CAMPAIGN_ID
        assert item["sellerName"] == "Sam Seller"
        assert item["orderDate"] == SEED_TS
        assert item["productId"] == PRODUCT
        assert item["productName"] == "Widget"
        assert item["quantity"] == 1 and type(item["quantity"]) is int
        assert item["fulfilledQuantity"] == 1 and type(item["fulfilledQuantity"]) is int
        assert item["pricePerUnitCents"] == 1500 and type(item["pricePerUnitCents"]) is int
        assert item["subtotalCents"] == 1500 and type(item["subtotalCents"]) is int
        strings: List[Any] = []
        _collect_tree_values(result, strings)
        pii = {"Jane Buyer", "Sam Buyer", "+15551234567", "jane@example.com", "Gift wrap", "Visa", "456 Oak Ave"}
        for value in strings:
            assert value not in _FORBIDDEN_KEYS, f"forbidden key leaked: {value!r}"
            assert value not in pii, f"buyer PII leaked: {value!r}"

    def test_cross_unit_token(self, dynamodb_table: Any) -> None:
        """A cursor bound to another unit campaign is refused, not replayed."""
        _seed_unit_stack()
        token = inventory_rules.encode_cursor(
            FOREIGN_UC_ID, {"campaignId": CAMPAIGN_ID, "orderId": "ORDER#camp-1#order-1"}
        )
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.unit_campaign_order_lines({"unitCampaignId": UC_ID, "nextToken": token}, ADMIN_SUB),
        )
        assert error.message == "Pagination cursor belongs to a different unit campaign"

    def test_non_admin_denied(self, dynamodb_table: Any) -> None:
        """A caller without the unit's GRANT row cannot read the order lines."""
        _seed_unit_stack()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.unit_campaign_order_lines({"unitCampaignId": UC_ID}, STRANGER_SUB)
        )
        assert error.message == "Unit not found"


# The 18 keys the scout dataset answers with, joined or unjoined.
_SCOUT_FIELDS = frozenset(
    {
        "profileId",
        "sellerName",
        "campaignId",
        "campaignName",
        "campaignYear",
        "isJoinedToUnitCampaign",
        "unitId",
        "unitDisplayName",
        "unitTimezone",
        "unitCampaignId",
        "unitCampaignName",
        "custodyScopes",
        "opportunities",
        "commitments",
        "approvedCredits",
        "approvedCreditTotalCents",
        "pendingAllocations",
        "snapshotAt",
    }
)


class TestScoutCampaignDataset:
    """The participant-safe scout dataset: the gates, the empty view, and the joined matrix."""

    def _seed_scout_stack(
        self,
        *,
        credit_row: bool = True,
        metadata: bool = True,
        payment_methods: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """The seller campaign, its profile, the join guard, and the ledger matrix.

        The other scout's profile carries a seller name so the leakage guard
        proves the filters drop the data, not that the name never existed.
        """
        _seed_campaign_row(PROFILE_P1, CAMPAIGN_ID)
        _seed_profile(PROFILE_P1)
        _seed_profile(PROFILE_P2, seller_name="Zeta Seller")
        _seed_join_guard()
        if metadata:
            _seed_metadata(payment_methods=payment_methods)
        _seed_uc_row()
        _seed_catalog()
        _seed_ledger_stack(credit_row=credit_row)

    def test_missing_campaign(self, dynamodb_table: Any) -> None:
        """A campaign id with no campaigns-table row is NOT_FOUND."""
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.scout_campaign_dataset({"campaignId": "camp-ghost"}, SELLER_SUB)
        )
        assert error.message == "Campaign not found"

    def test_stranger_forbidden(self, dynamodb_table: Any) -> None:
        """A caller with no ownership or share of the profile is refused."""
        _seed_campaign_row(PROFILE_P1, CAMPAIGN_ID)
        _seed_profile(PROFILE_P1)
        error = _expect_app_error(
            ErrorCode.FORBIDDEN, lambda: ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, STRANGER_SUB)
        )
        assert error.message == "You do not have READ access to this profile"

    def test_unjoined_empty_view(self, dynamodb_table: Any) -> None:
        """Without a join guard the dataset answers the empty participant view."""
        _seed_campaign_row(PROFILE_P1, CAMPAIGN_ID)
        _seed_profile(PROFILE_P1)
        result = ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, SELLER_SUB)
        assert set(result) == _SCOUT_FIELDS
        assert result["profileId"] == PROFILE_P1
        assert result["sellerName"] == "Sam Seller"
        assert result["campaignId"] == CAMPAIGN_ID
        assert result["campaignName"] == "Fall Festival"
        assert result["campaignYear"] == 2026
        assert type(result["campaignYear"]) is int
        assert result["isJoinedToUnitCampaign"] is False
        assert result["unitId"] is None
        assert result["unitDisplayName"] is None
        assert result["unitTimezone"] is None
        assert result["unitCampaignId"] is None
        assert result["unitCampaignName"] is None
        assert result["custodyScopes"] == []
        assert result["opportunities"] == []
        assert result["commitments"] == []
        assert result["approvedCredits"] == []
        assert result["approvedCreditTotalCents"] == 0
        assert result["pendingAllocations"] == []
        _assert_canonical_ts(result["snapshotAt"])

    def test_unjoined_recovers_credits_and_custody_from_the_profile_ledger_rows(self, dynamodb_table: Any) -> None:
        """With the membership removed, the dataset recovers this campaign's credits and custody
        scopes from the profileId GSI, skipping unrelated campaigns and unrelated sort keys."""
        _seed_campaign_row(PROFILE_P1, CAMPAIGN_ID)
        _seed_profile(PROFILE_P1)
        _seed_profile(PROFILE_P2, seller_name="Zeta Seller")
        _seed_uc_row()
        _seed_catalog()
        _seed_ledger_stack(credit_row=False)
        # The guard row exists but no longer points at a live unit campaign: membership removed.
        tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "sk": "GUARD"})
        # Two credit entries seeded out of window order; recovery re-sorts by (startAt, showAndSellId).
        _seed_credit_summary(
            [
                {"showAndSellId": EVENT_C, "amountCents": 400, "actualMinutes": 60},
                {"showAndSellId": EVENT_A, "amountCents": 300, "actualMinutes": 45},
            ]
        )
        # Another campaign's credit summary shares the profile: its sk never matches, so it is skipped.
        _seed_credit_summary(
            [{"showAndSellId": EVENT_D, "amountCents": 250, "actualMinutes": 30}], campaign_id=OTHER_CAMPAIGN
        )
        result = ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, SELLER_SUB)
        assert result["isJoinedToUnitCampaign"] is False
        assert result["unitId"] is None
        assert result["opportunities"] == []
        assert result["commitments"] == []
        assert result["pendingAllocations"] == []
        credits = result["approvedCredits"]
        assert [(c["showAndSellId"], c["startAt"]) for c in credits] == [
            (EVENT_A, PAST_START),
            (EVENT_C, LATER_PAST_START),
        ]
        assert credits[0] == {
            "showAndSellId": EVENT_A,
            "locationName": "Community Hall",
            "startAt": PAST_START,
            "endAt": PAST_END,
            "amountCents": 300,
            "actualMinutes": 45,
        }
        assert credits[1]["amountCents"] == 400
        assert type(credits[1]["amountCents"]) is int
        assert result["approvedCreditTotalCents"] == 700
        # Custody scopes: the caller's same-campaign rows only, ordered by product name; the
        # other campaign's Gadget row and the SIGNUP#/other-credit sk prefixes never ride.
        scopes = result["custodyScopes"]
        assert [(s["productName"], s["withScoutQty"]) for s in scopes] == [("Alpha", 1), ("Widget", 2)]
        assert scopes[1]["productId"] == PRODUCT
        assert type(scopes[1]["withScoutQty"]) is int
        values: List[Any] = []
        _collect_tree_values(result, values)
        assert OTHER_CAMPAIGN not in values
        assert "Gadget" not in values
        _assert_no_leakage(result)

    def test_removed_from_one_unit_and_joined_to_another_merges_both(self, dynamodb_table: Any) -> None:
        """A campaign removed from UC#1 and joined to UC#2 answers with both partitions' credits
        and custody: UC#1's is recovered through the profileId GSI, UC#2's rides the active
        partition's strongly consistent read, and UC#2's own rows appear exactly once (the GSI
        walk excludes the active pk)."""
        UC2_ID = "UC#unit-2#row-1"
        UC2_EVENT = "ss-event-uc2"
        UC2_START = "2000-01-10T11:00:00.000000Z"  # sorts between the EVENT_A and EVENT_C windows
        UC2_END = "2000-01-10T12:30:00.000000Z"
        _seed_campaign_row(PROFILE_P1, CAMPAIGN_ID)
        _seed_profile(PROFILE_P1)
        _seed_uc_row()  # UC#1's row: the removed partition still resolves its catalog for recovery
        _seed_catalog()
        # The old UC#1 partition: this campaign's credit summary and custody rows stay behind.
        _seed_event(EVENT_A, status="SCHEDULED", start_at=PAST_START, end_at=PAST_END)
        _seed_event(EVENT_C, status="FINALIZED", start_at=LATER_PAST_START, end_at=LATER_PAST_END)
        _seed_credit_summary(
            [
                {"showAndSellId": EVENT_A, "amountCents": 300, "actualMinutes": 45},
                {"showAndSellId": EVENT_C, "amountCents": 400, "actualMinutes": 60},
            ]
        )
        _seed_custody(PROFILE_P1, PRODUCT, qty=2)
        _seed_custody(PROFILE_P1, ALPHA_PRODUCT, qty=1)
        # The new UC#2 partition: the hosting unit's rows, its event, credit summary, and custody.
        tables.units.put_item(
            Item={
                "pk": "UNIT#unit-2",
                "sk": "METADATA",
                "unitType": "Pack",
                "unitNumber": 159,
                "displayName": "Pack 159",
                "version": 1,
            }
        )
        tables.units.put_item(
            Item={
                "pk": "UNIT#unit-2",
                "sk": "UC#row-1",
                "unitCampaignId": UC2_ID,
                "catalogId": CATALOG_ID,
                "campaignName": "Spring Fling",
                "isActive": True,
                "version": 1,
            }
        )
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": UC2_ID,
                "sk": f"EVENT#{UC2_EVENT}",
                "showAndSellId": UC2_EVENT,
                "unitId": "unit-2",
                "unitCampaignId": UC2_ID,
                "locationName": "Community Hall",
                "address": "123 Main St",
                "startAt": UC2_START,
                "endAt": UC2_END,
                "status": "SCHEDULED",
                "splitMethod": "EQUAL",
                "weOweEnabled": True,
                "productIds": [PRODUCT],
                "version": 1,
                "createdAt": SEED_TS,
                "updatedAt": SEED_TS,
            }
        )
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": UC2_ID,
                "sk": f"CREDIT_SUMMARY#{CAMPAIGN_ID}",
                "profileId": PROFILE_P1,
                "sellerName": "Sam Seller",
                "approvedAmountCents": 500,
                "version": 1,
                "entries": [{"showAndSellId": UC2_EVENT, "amountCents": 500, "actualMinutes": 50}],
            }
        )
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": UC2_ID,
                "sk": f"CUSTODY#{PROFILE_P1}#{PRODUCT}",
                "profileId": PROFILE_P1,
                "campaignId": CAMPAIGN_ID,
                "productId": PRODUCT,
                "withScoutQty": 1,
                "version": 1,
                "updatedAt": SEED_TS,
            }
        )
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": UC2_ID,
                "sk": f"CUSTODY#{PROFILE_P1}#{OTHER_PRODUCT}",
                "profileId": PROFILE_P1,
                "campaignId": CAMPAIGN_ID,
                "productId": OTHER_PRODUCT,
                "withScoutQty": 3,
                "version": 1,
                "updatedAt": SEED_TS,
            }
        )
        # The join guard now points at UC#2: the UC#1 membership was removed.
        _seed_join_guard(uc_id=UC2_ID)
        result = ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, SELLER_SUB)
        assert result["isJoinedToUnitCampaign"] is True
        assert result["unitId"] == "unit-2"
        assert result["unitCampaignId"] == UC2_ID
        # Credits: both partitions merged in (startAt, showAndSellId) order; UC#2's entry rides once.
        credits = result["approvedCredits"]
        assert [(c["showAndSellId"], c["startAt"], c["amountCents"]) for c in credits] == [
            (EVENT_A, PAST_START, 300),
            (UC2_EVENT, UC2_START, 500),
            (EVENT_C, LATER_PAST_START, 400),
        ]
        assert sum(1 for c in credits if c["showAndSellId"] == UC2_EVENT) == 1  # no UC#2 duplication
        assert result["approvedCreditTotalCents"] == 1200
        # Custody scopes: both partitions merged in (productName, productId) order; UC#2's ride once.
        scopes = result["custodyScopes"]
        assert [(s["productName"], s["productId"], s["withScoutQty"]) for s in scopes] == [
            ("Alpha", ALPHA_PRODUCT, 1),
            ("Gadget", OTHER_PRODUCT, 3),
            ("Widget", PRODUCT, 2),  # the removed UC#1 custody
            ("Widget", PRODUCT, 1),  # the joined UC#2 custody
        ]
        _assert_no_leakage(result)

    def test_missing_unit_metadata(self, dynamodb_table: Any) -> None:
        """A joined campaign whose unit has no METADATA row is NOT_FOUND."""
        self._seed_scout_stack(metadata=False)
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, SELLER_SUB)
        )
        assert error.message == "Unit not found"

    def test_joined_full_dataset(self, dynamodb_table: Any) -> None:
        """The joined dataset carries the caller's own windows, slots, credits, and scopes."""
        self._seed_scout_stack()
        result = ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, SELLER_SUB)
        assert set(result) == _SCOUT_FIELDS
        assert result["isJoinedToUnitCampaign"] is True
        assert result["unitId"] == UNIT
        assert result["unitDisplayName"] == "Pack 158"
        assert result["unitTimezone"] == "America/Chicago"
        assert result["unitCampaignId"] == UC_ID
        assert result["unitCampaignName"] == "Fall Festival"
        assert result["sellerName"] == "Sam Seller"
        assert result["campaignYear"] == 2026
        _assert_canonical_ts(result["snapshotAt"])
        # Opportunities: the cancelled event is excluded; the rest answer in start-time order.
        opportunities = result["opportunities"]
        assert len(opportunities) == 3
        assert [o["showAndSellId"] for o in opportunities] == [EVENT_A, EVENT_C, EVENT_D]
        assert all(set(o) == _OPPORTUNITY_FIELDS for o in opportunities)
        morning = opportunities[0]
        assert morning["effectiveStatus"] == "ENDED"
        assert morning["locationName"] == "Community Hall"
        assert morning["address"] == "123 Main St"
        assert len(morning["slots"]) == 2
        assert morning["mySignups"][0]["slotId"] == "slot-1"
        assert morning["mySignups"][0]["actualMinutes"] == 45
        assert type(morning["mySignups"][0]["actualMinutes"]) is int
        assert set(morning["mySignups"][0]) == {
            "showAndSellId",
            "slotId",
            "unitCampaignId",
            "profileId",
            "campaignId",
            "status",
            "actualMinutes",
            "version",
        }
        finalized = opportunities[1]
        assert finalized["effectiveStatus"] == "FINALIZED"
        assert finalized["mySignups"][0]["actualMinutes"] == 60
        future = opportunities[2]
        assert future["effectiveStatus"] == "SCHEDULED"
        assert future["slots"] == []
        assert future["mySignups"] == []
        # Commitments: the signup with a missing slot sorts first (empty startAt), the keyed one second.
        commitments = result["commitments"]
        assert len(commitments) == 2
        assert [c["showAndSellId"] for c in commitments] == [EVENT_C, EVENT_A]
        assert set(commitments[0]) == {
            "showAndSellId",
            "slotId",
            "slotLabel",
            "locationName",
            "address",
            "unitDisplayName",
            "unitTimezone",
            "startAt",
            "endAt",
            "actualMinutes",
            "status",
        }
        missing_slot = commitments[0]
        assert missing_slot["slotId"] == "slot-9"
        assert missing_slot["slotLabel"] is None
        assert missing_slot["startAt"] == ""
        assert missing_slot["endAt"] == ""
        assert missing_slot["actualMinutes"] == 60
        assert missing_slot["status"] == "ACTIVE"
        keyed = commitments[1]
        assert keyed["slotLabel"] == "Morning"
        assert keyed["startAt"] == SLOT_1_START
        assert keyed["endAt"] == SLOT_1_END
        assert keyed["unitDisplayName"] == "Pack 158"
        assert keyed["unitTimezone"] == "America/Chicago"
        # Approved credits: only the entry paired with a real event survives.
        credits = result["approvedCredits"]
        assert len(credits) == 1
        credit = credits[0]
        assert credit == {
            "showAndSellId": EVENT_A,
            "locationName": "Community Hall",
            "startAt": PAST_START,
            "endAt": PAST_END,
            "amountCents": 300,
            "actualMinutes": 45,
        }
        assert type(credit["amountCents"]) is int
        assert type(credit["actualMinutes"]) is int
        assert result["approvedCreditTotalCents"] == 300
        # Pending allocations: the finalized event is excluded; the future event worked zero minutes.
        pending = result["pendingAllocations"]
        assert len(pending) == 1
        alloc = pending[0]
        assert alloc["showAndSellId"] == EVENT_A
        assert alloc["locationName"] == "Community Hall"
        assert alloc["startAt"] == PAST_START
        assert alloc["endAt"] == PAST_END
        assert alloc["effectiveStatus"] == "ENDED"
        assert alloc["actualMinutes"] == 45
        # Custody scopes: the caller's rows for this campaign, ordered by product name.
        scopes = result["custodyScopes"]
        assert len(scopes) == 2
        assert [s["productName"] for s in scopes] == ["Alpha", "Widget"]
        assert scopes[0]["productId"] == ALPHA_PRODUCT
        assert scopes[0]["withScoutQty"] == 1
        assert scopes[1]["productId"] == PRODUCT
        assert scopes[1]["withScoutQty"] == 2
        assert type(scopes[1]["withScoutQty"]) is int
        assert scopes[1]["updatedAt"] == SEED_TS
        _assert_no_leakage(result)

    def test_joined_booth_sheet_extras(self, dynamodb_table: Any) -> None:
        """The joined opportunities carry the booth-sheet extras the shared
        ShowAndSellOpportunity fragment advertises: the unit campaign's catalog
        products, the hosting unit's strictly-active payment methods, and the
        per-event we-owe flag."""
        self._seed_scout_stack(
            payment_methods=[
                {"paymentMethodId": "PM#active", "displayName": "Active Method", "isActive": True},
                {"paymentMethodId": "PM#inactive", "displayName": "Inactive Method", "isActive": False},
            ]
        )
        result = ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, SELLER_SUB)
        opportunities = result["opportunities"]
        assert len(opportunities) == 3
        for opportunity in opportunities:
            catalog_products = [
                (product["productName"], product["priceCents"]) for product in opportunity["catalogProducts"]
            ]
            assert catalog_products == [("Alpha", 100), ("Gadget", 2500), ("Widget", 1500)]
            method_ids = [method["paymentMethodId"] for method in opportunity["unitPaymentMethods"]]
            assert all(method["isActive"] for method in opportunity["unitPaymentMethods"])
            assert "PM#inactive" not in method_ids, "an inactive method must never ride the sheet"
            assert "PM#active" in method_ids
            assert "BUILTIN#CASH" in method_ids
            assert opportunity["weOweEnabled"] is True
        _assert_no_leakage(result)

    def test_joined_without_events(self, dynamodb_table: Any) -> None:
        """A joined campaign whose ledger partition carries no events answers empty
        opportunities: the early return skips the catalog and payment-method reads."""
        _seed_campaign_row(PROFILE_P1, CAMPAIGN_ID)
        _seed_profile(PROFILE_P1)
        _seed_join_guard()
        _seed_metadata()
        _seed_uc_row()
        _seed_catalog()
        result = ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, SELLER_SUB)
        assert result["isJoinedToUnitCampaign"] is True
        assert result["unitId"] == UNIT
        assert result["opportunities"] == []
        assert result["commitments"] == []
        assert result["pendingAllocations"] == []
        assert result["approvedCredits"] == []
        assert result["custodyScopes"] == []
        _assert_no_leakage(result)

    def test_joined_without_credit_row(self, dynamodb_table: Any) -> None:
        """Without the credit summary row the participant answers zero credits."""
        self._seed_scout_stack(credit_row=False)
        result = ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, SELLER_SUB)
        assert result["isJoinedToUnitCampaign"] is True
        assert result["approvedCredits"] == []
        assert result["approvedCreditTotalCents"] == 0
        assert len(result["opportunities"]) == 3
        _assert_no_leakage(result)

    def test_foreign_campaign_signup_of_the_same_profile_is_ignored(self, dynamodb_table: Any) -> None:
        """An ACTIVE signup of the caller's profile under ANOTHER seller campaign never rides."""
        self._seed_scout_stack()
        _seed_signup(EVENT_A, "slot-x", PROFILE_P1, minutes=30, campaign_id=OTHER_CAMPAIGN)
        result = ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, SELLER_SUB)
        morning = next(o for o in result["opportunities"] if o["showAndSellId"] == EVENT_A)
        assert len(morning["mySignups"]) == 1
        assert morning["mySignups"][0]["actualMinutes"] == 45
        # The commitments and the pending allocation only count the caller's own campaign rows.
        assert len(result["commitments"]) == 2
        assert [c["showAndSellId"] for c in result["commitments"]] == [EVENT_C, EVENT_A]
        assert result["pendingAllocations"][0]["actualMinutes"] == 45
        values: List[Any] = []
        _collect_tree_values(result, values)
        assert OTHER_CAMPAIGN not in values
        _assert_no_leakage(result)

    def test_read_share_collaborator_allowed(self, dynamodb_table: Any) -> None:
        """A READ-share collaborator reads the joined dataset like the owner."""
        self._seed_scout_stack()
        _seed_read_share(PROFILE_P1, READER_SUB)
        result = ops.scout_campaign_dataset({"campaignId": CAMPAIGN_ID}, READER_SUB)
        assert result["isJoinedToUnitCampaign"] is True
        assert result["sellerName"] == "Sam Seller"
        assert len(result["opportunities"]) == 3
        assert result["approvedCreditTotalCents"] == 300
        _assert_no_leakage(result)
