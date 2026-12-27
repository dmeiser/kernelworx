"""Unit tests for the Show & Sell finalize write path and the reopen suspend path.

Direct op-function calls riding moto DynamoDB through the conftest
``dynamodb_table`` fixture, with ``uow._default_client`` patched to a plain
``boto3.client("dynamodb")`` so ``TransactUnitOfWork.commit`` lands in the
mock, mirroring the We Owe and dataset suites. Every write is asserted at three
layers: the returned view, the stored rows, and the idempotency marker. The
finalize happy path pins the cash reconciliation, the EQUAL-split scout credits
with their leftover rounding cent, the allocation release, and the credit-summary
mint; the variance arc pins the dual-balance movement and both stock floors; the
SS-SM-05 arc pins the later-event automatic reductions (3 -> 2 and reduce-to-0);
the re-finalization arc pins the superseded prior row and the credit-entry
replacement; the reopen arc pins the suspended finalization, the rounding-draft
seed, and the credit rollback with zero stock movement.
"""

import re
from typing import Any, Dict, List, Optional

import boto3
import pytest

from src.handlers import show_and_sell_finalize_ops as ops
from src.storage import uow
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-1"
ADMIN_SUB = "admin-sub-1"
DB_CALLER = f"ACCOUNT#{ADMIN_SUB}"
OUTSIDER_SUB = "outsider-sub-9"
CATALOG_ID = "CATALOG#cat-1"
PRODUCT = "PROD#widget-1"
OTHER_PRODUCT = "PROD#gadget-1"
PRICE_CENTS = 1500
UC_SK = "UC#row-1"
UC_ID = "UC#unit-1#row-1"
LEDGER_PK = UC_ID  # ledger_pk() keeps the UC#-prefixed spelling as-is
EVENT_ID = "ss-event-1"
LATER_EVENT_ID = "ss-event-2"
PROFILE_ID = "PROFILE#p1"
OTHER_PROFILE = "PROFILE#p2"
THIRD_PROFILE = "PROFILE#p3"
DB_CAMPAIGN_ID = "CAMPAIGN#camp-1"
SEED_TS = "2026-01-15T10:00:00.000000Z"
PAST_START = "2000-01-10T09:00:00.000000Z"  # a far-past window derives ENDED
PAST_END = "2000-01-10T12:00:00.000000Z"
LATER_START = PAST_END  # the later event's window opens exactly when ours closes
LATER_END = "2000-01-10T15:00:00.000000Z"
FAR_FUTURE = "2099-03-01T09:00:00.000000Z"  # a far-future window derives SCHEDULED
FAR_END = "2099-03-01T12:00:00.000000Z"
SALE_TS = "2026-01-10T00:00:00.000000Z"
PRIOR_FINAL_ID = "fid-1"
OTHER_FINAL_ID = "fid-0"
ADJUSTMENT_REASON = "Cash drawer counted short"
DISCREPANCY_EXPLANATION = "Cashier counted short by fifty cents"
REOPEN_REASON = "Buyer disputed one sale line"
RETURN_REASON = "One extra widget came back from a buyer"
VARIANCE_CONFLICT = "Return variance would reduce kernel physical stock below zero or sold-in-possession stock"
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
_UUID_SHAPE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@pytest.fixture(autouse=True)
def _moto_default_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point TransactUnitOfWork's low-level client at moto's in-memory DynamoDB."""
    monkeypatch.setattr(uow, "_default_client", lambda: boto3.client("dynamodb"))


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


def _assert_uuid(value: Any) -> None:
    """A server-minted id: the UUID4 shape, nothing more."""
    assert isinstance(value, str)
    assert _UUID_SHAPE.match(value), f"not a UUID4: {value!r}"


def _seed_unit_stack() -> None:
    """Seed METADATA, the admin's GRANT, and the unit-campaign row (the authz stack)."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": "METADATA",
            "unitType": "Pack",
            "unitNumber": 158,
            "displayName": "Pack 158",
            "adminCount": 1,
            "version": 1,
        }
    )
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
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "catalogId": CATALOG_ID,
            "isActive": True,
            "version": 1,
        }
    )


def _seed_catalog() -> None:
    """Seed the unit campaign's catalog row with the two sale-able products."""
    tables.catalogs.put_item(
        Item={
            "catalogId": CATALOG_ID,
            "products": [
                {"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS, "sortOrder": 2},
                {"productId": OTHER_PRODUCT, "productName": "Gadget", "priceCents": 2500, "sortOrder": 1},
            ],
        }
    )


def _seed_profiles() -> None:
    """Seed the three scouts' profiles so the signup views resolve seller names."""
    for profile_id, seller_name in (
        (PROFILE_ID, "Sam Seller"),
        (OTHER_PROFILE, "Zeta Seller"),
        (THIRD_PROFILE, "Alpha Seller"),
    ):
        tables.profiles.put_item(Item={"ownerAccountId": DB_CALLER, "profileId": profile_id, "sellerName": seller_name})


def _seed_event(
    event_id: str = EVENT_ID,
    *,
    status: str = "SCHEDULED",
    version: int = 1,
    start_at: str = PAST_START,
    end_at: str = PAST_END,
    split_method: str = "EQUAL",
    approved_finalization_id: Optional[str] = None,
    latest_finalization_id: Optional[str] = None,
    rounding_draft: Optional[Dict[str, Any]] = None,
) -> None:
    """Seed one EVENT# row plus its locating POINTER row."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"EVENT#{event_id}",
        "showAndSellId": event_id,
        "unitId": UNIT,
        "unitCampaignId": UC_ID,
        "locationName": "Community Hall",
        "startAt": start_at,
        "endAt": end_at,
        "status": status,
        "splitMethod": split_method,
        "weOweEnabled": True,
        "version": version,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if approved_finalization_id is not None:
        item["approvedFinalizationId"] = approved_finalization_id
    if latest_finalization_id is not None:
        item["latestFinalizationId"] = latest_finalization_id
    if rounding_draft is not None:
        item["roundingDraftByProfileId"] = rounding_draft
    tables.unit_campaign_ledger.put_item(Item=item)
    tables.unit_campaign_ledger.put_item(
        Item={"pk": f"EVENT_LOOKUP#{event_id}", "sk": "POINTER", "unitId": UNIT, "unitCampaignId": UC_ID}
    )


def _seed_signup(
    event_id: str,
    slot_id: str,
    profile_id: str,
    *,
    status: str = "ACTIVE",
    actual_minutes: int = 30,
) -> None:
    """Seed one SIGNUP# row carrying its campaign id (the credit-summary key)."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"SIGNUP#{event_id}#{slot_id}#{profile_id}",
            "status": status,
            "actualMinutes": actual_minutes,
            "version": 1,
            "campaignId": DB_CAMPAIGN_ID,
            "profileId": profile_id,
            "showAndSellId": event_id,
            "slotId": slot_id,
            "unitCampaignId": UC_ID,
            "createdAt": SEED_TS,
            "updatedAt": SEED_TS,
        }
    )


def _seed_sale(
    sale_id: str = "sale-1",
    *,
    event_id: str = EVENT_ID,
    sale_at: str = SALE_TS,
    total_cents: int = 1000,
    qty: int = 1,
    product_id: str = PRODUCT,
) -> None:
    """Seed one SALE# row carrying both the view shape and the preview shape."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"SALE#{event_id}#{sale_id}",
        "saleId": sale_id,
        "showAndSellId": event_id,
        "saleAt": sale_at,
        "status": "ACTIVE",
        "revision": 1,
        "totalCents": total_cents,
        "version": 1,
        "buyerName": "Sam Buyer",
        "paymentMethodSnapshot": {"methodCode": "CASH", "displayName": "Cash", "otherDetails": None},
        "lineItems": [
            {
                "productId": product_id,
                "productNameSnapshot": "Widget",
                "unitPriceCentsSnapshot": total_cents,
                "immediateQty": qty,
                "weOweQty": 0,
                "subtotalCents": total_cents,
            }
        ],
        "lines": [{"productId": product_id, "immediateQty": qty, "weOweQty": 0}],
    }
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_balance(*, kernel: int = 10, sold: int = 0, version: int = 5) -> None:
    """Seed the product's BAL# row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{PRODUCT}",
            "productId": PRODUCT,
            "kernelPhysicalQty": kernel,
            "soldInPossessionQty": sold,
            "councilOnOrderQty": 0,
            "version": version,
            "updatedAt": SEED_TS,
        }
    )


def _seed_allocation(
    event_id: str = EVENT_ID,
    *,
    status: str = "OPEN",
    remaining: int = 2,
    released: int = 0,
    version: int = 1,
) -> None:
    """Seed one ALLOC#<productId>#<eventId> row under the ledger partition."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"ALLOC#{PRODUCT}#{event_id}",
            "productId": PRODUCT,
            "showAndSellId": event_id,
            "unitCampaignId": UC_ID,
            "status": status,
            "allocatedQty": remaining + released,
            "soldQty": 0,
            "releasedQty": released,
            "remainingQty": remaining,
            "version": version,
            "startAt": PAST_START,
            "endAt": PAST_END,
            "updatedAt": SEED_TS,
        }
    )


def _seed_later_allocation(*, remaining: int = 3, version: int = 1) -> None:
    """Seed the LATER event's OPEN allocation whose window opens after ours closes."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"ALLOC#{PRODUCT}#{LATER_EVENT_ID}",
            "productId": PRODUCT,
            "showAndSellId": LATER_EVENT_ID,
            "unitCampaignId": UC_ID,
            "status": "OPEN",
            "allocatedQty": remaining,
            "soldQty": 0,
            "releasedQty": 0,
            "remainingQty": remaining,
            "version": version,
            "startAt": LATER_START,
            "endAt": LATER_END,
            "updatedAt": SEED_TS,
        }
    )


def _credit_row(
    profile_id: str,
    seller_name: str,
    actual_minutes: int,
    base_cents: int,
    rounding_cents: int,
) -> Dict[str, Any]:
    """One payout credit row in the FINAL# credits shape."""
    return {
        "profileId": profile_id,
        "campaignId": DB_CAMPAIGN_ID,
        "sellerName": seller_name,
        "actualMinutes": actual_minutes,
        "baseShareCents": base_cents,
        "roundingCents": rounding_cents,
        "totalCreditCents": base_cents + rounding_cents,
    }


def _credit_rows() -> List[Dict[str, Any]]:
    """The standard EQUAL-split credits: pool 1000 over three scouts, one cent to p2."""
    return [
        _credit_row(PROFILE_ID, "Sam Seller", 30, 333, 0),
        _credit_row(OTHER_PROFILE, "Zeta Seller", 10, 333, 1),
        _credit_row(THIRD_PROFILE, "Alpha Seller", 20, 333, 0),
    ]


def _summary_entry(
    amount_cents: int,
    actual_minutes: int,
    *,
    show_and_sell_id: str = EVENT_ID,
    finalization_id: str = PRIOR_FINAL_ID,
) -> Dict[str, Any]:
    """One CREDIT_SUMMARY entry in the stored shape."""
    return {
        "showAndSellId": show_and_sell_id,
        "finalizationId": finalization_id,
        "amountCents": amount_cents,
        "actualMinutes": actual_minutes,
    }


def _stored_summary_entries() -> List[Dict[str, Any]]:
    """The credit summary's stored entries: one later-event entry plus this event's three."""
    return [
        _summary_entry(500, 15, show_and_sell_id=LATER_EVENT_ID, finalization_id=OTHER_FINAL_ID),
        _summary_entry(333, 30),
        _summary_entry(334, 10),
        _summary_entry(333, 20),
    ]


def _sale_snapshot_entry() -> Dict[str, Any]:
    """One stored-sale-shaped salesSnapshot entry for the re-finalization baseline."""
    return {
        "saleId": "sale-1",
        "saleAt": "2025-12-01T00:00:00.000000Z",
        "status": "ACTIVE",
        "revision": 1,
        "totalCents": 1000,
        "version": 1,
        "paymentMethodSnapshot": {"methodCode": "CASH"},
        "lines": [{"productId": PRODUCT, "immediateQty": 1, "weOweQty": 0}],
        "lineItems": [
            {
                "productId": PRODUCT,
                "productNameSnapshot": "Widget",
                "unitPriceCentsSnapshot": 1000,
                "immediateQty": 1,
                "weOweQty": 0,
                "subtotalCents": 1000,
            }
        ],
        "priorRevisions": [],
    }


def _seed_finalization(
    version_number: int = 1,
    *,
    finalization_id: str = PRIOR_FINAL_ID,
    status: str = "APPROVED",
    credits: Optional[List[Dict[str, Any]]] = None,
    return_lines: Optional[List[Dict[str, Any]]] = None,
    sales_snapshot: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Seed one FINAL#<eventId>#<version> row; the optional payloads ride only when given."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"FINAL#{EVENT_ID}#{version_number:04d}",
        "finalizationId": finalization_id,
        "showAndSellId": EVENT_ID,
        "versionNumber": version_number,
        "sourceEventVersion": version_number,
        "wholePoolCents": 1000,
        "saleCount": 1,
        "totalConfirmedMinutes": 60,
        "status": status,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if credits is not None:
        item["credits"] = credits
    if return_lines is not None:
        item["returnLines"] = return_lines
    if sales_snapshot is not None:
        item["salesSnapshot"] = sales_snapshot
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_credit_summary(
    *,
    version: int = 1,
    entries: Optional[List[Dict[str, Any]]] = None,
    approved: int = 1500,
    profile_id: str = OTHER_PROFILE,
    seller_name: str = "Zeta Seller",
) -> None:
    """Seed one CREDIT_SUMMARY# row under the ledger partition, keyed by campaign id."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"CREDIT_SUMMARY#{DB_CAMPAIGN_ID}",
        "profileId": profile_id,
        "sellerName": seller_name,
        "approvedAmountCents": approved,
        "version": version,
    }
    if entries is not None:
        item["entries"] = entries
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_finalize_stack(
    *,
    kernel: int = 10,
    sold: int = 0,
    alloc_remaining: int = 2,
    event_status: str = "SCHEDULED",
    start_at: str = PAST_START,
    end_at: str = PAST_END,
) -> None:
    """The full finalize stack: an ENDED event, three scouts, one cash sale, one OPEN allocation."""
    _seed_unit_stack()
    _seed_catalog()
    _seed_profiles()
    _seed_event(status=event_status, start_at=start_at, end_at=end_at)
    _seed_signup(EVENT_ID, "slot-1", PROFILE_ID, actual_minutes=30)
    _seed_signup(EVENT_ID, "slot-2", OTHER_PROFILE, actual_minutes=10)
    _seed_signup(EVENT_ID, "slot-3", THIRD_PROFILE, actual_minutes=20)
    _seed_sale()
    _seed_balance(kernel=kernel, sold=sold)
    _seed_allocation(remaining=alloc_remaining)


def _seed_sale_only_stack() -> None:
    """A sale with scouts but no allocation row: the variance-without-own-plan shape."""
    _seed_unit_stack()
    _seed_catalog()
    _seed_profiles()
    _seed_event()
    _seed_signup(EVENT_ID, "slot-1", PROFILE_ID, actual_minutes=30)
    _seed_signup(EVENT_ID, "slot-2", OTHER_PROFILE, actual_minutes=10)
    _seed_signup(EVENT_ID, "slot-3", THIRD_PROFILE, actual_minutes=20)
    _seed_sale()
    _seed_balance(kernel=5, sold=0)


def _seed_re_finalize_stack() -> None:
    """The re-finalization stack: a REOPENED event with a suspended prior finalization."""
    _seed_unit_stack()
    _seed_catalog()
    _seed_profiles()
    _seed_event(
        status="REOPENED",
        version=3,
        latest_finalization_id=PRIOR_FINAL_ID,
        rounding_draft={OTHER_PROFILE: 1},
    )
    _seed_signup(EVENT_ID, "slot-1", PROFILE_ID, actual_minutes=30)
    _seed_signup(EVENT_ID, "slot-2", OTHER_PROFILE, actual_minutes=10)
    _seed_signup(EVENT_ID, "slot-3", THIRD_PROFILE, actual_minutes=20)
    _seed_sale()
    _seed_balance()
    _seed_allocation(status="RELEASED", remaining=0, released=2, version=2)
    _seed_finalization(
        version_number=1,
        finalization_id=PRIOR_FINAL_ID,
        status="SUSPENDED",
        credits=_credit_rows(),
        return_lines=[
            {
                "productId": PRODUCT,
                "productName": "Widget",
                "expectedReturnQty": 2,
                "actualReturnQty": 2,
                "varianceQty": 0,
                "reason": None,
            }
        ],
        sales_snapshot=[_sale_snapshot_entry()],
    )
    _seed_credit_summary(entries=_stored_summary_entries())


def _seed_reopen_stack(*, with_credit_summary: bool = True) -> None:
    """The reopen stack: a FINALIZED event with its APPROVED finalization and credits."""
    _seed_unit_stack()
    _seed_event(
        status="FINALIZED",
        version=2,
        approved_finalization_id=PRIOR_FINAL_ID,
        latest_finalization_id=PRIOR_FINAL_ID,
    )
    _seed_finalization(
        version_number=1,
        finalization_id=PRIOR_FINAL_ID,
        status="APPROVED",
        credits=_credit_rows(),
        return_lines=[
            {
                "productId": PRODUCT,
                "productName": "Widget",
                "expectedReturnQty": 2,
                "actualReturnQty": 2,
                "varianceQty": 0,
                "reason": None,
            }
        ],
        sales_snapshot=[_sale_snapshot_entry()],
    )
    _seed_balance()
    _seed_allocation(status="RELEASED", remaining=0, released=2, version=2)
    if with_credit_summary:
        _seed_credit_summary(entries=_stored_summary_entries())


def _event_row(event_id: str = EVENT_ID) -> Optional[Dict[str, Any]]:
    """Read one stored EVENT# row; None when missing."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"EVENT#{event_id}"}
    ).get("Item")
    return item


def _finalization_rows() -> List[Dict[str, Any]]:
    """Every stored FINAL# row of the event, in version order."""
    response = tables.unit_campaign_ledger.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
        ExpressionAttributeValues={":pk": LEDGER_PK, ":p": f"FINAL#{EVENT_ID}#"},
    )
    rows: List[Dict[str, Any]] = response.get("Items", [])
    return sorted(rows, key=lambda row: int(row.get("versionNumber", 0)))


def _credit_summary_row() -> Optional[Dict[str, Any]]:
    """Read the stored CREDIT_SUMMARY# row; None when it was never minted."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"CREDIT_SUMMARY#{DB_CAMPAIGN_ID}"}
    ).get("Item")
    return item


def _balance_row() -> Optional[Dict[str, Any]]:
    """Read the stored BAL# row."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"BAL#{PRODUCT}"}
    ).get("Item")
    return item


def _allocation_row(event_id: str = EVENT_ID) -> Optional[Dict[str, Any]]:
    """Read one stored ALLOC# row; None when missing."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"ALLOC#{PRODUCT}#{event_id}"}
    ).get("Item")
    return item


def _mov_rows() -> List[Dict[str, Any]]:
    """Every MOV# ledger movement row of the partition."""
    response = tables.unit_campaign_ledger.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
        ExpressionAttributeValues={":pk": LEDGER_PK, ":p": "MOV#"},
    )
    rows: List[Dict[str, Any]] = response.get("Items", [])
    return rows


def _movements_of_kind(kind: str) -> List[Dict[str, Any]]:
    """The stored movements of one kind (the MOV sort order is a random uuid tail)."""
    return [row for row in _mov_rows() if row.get("movementType") == kind]


def _marker(operation: str, scope: str) -> Optional[Dict[str, Any]]:
    """Read one idempotency marker row; None when the write never committed."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": f"IDEM#{DB_CALLER}#{operation}#{scope}", "sk": "IDEM"}
    ).get("Item")
    return item


def _finalize_args(**overrides: Any) -> Dict[str, Any]:
    """A valid finalize payload: version 1, one rounding cent, cash short by 50, returns exact."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "expectedVersion": 1,
        "idempotencyKey": "finalize-1",
        "roundingAssignments": [{"profileId": OTHER_PROFILE, "cents": 1}],
        "manualCashAdjustmentCents": -50,
        "manualCashAdjustmentReason": ADJUSTMENT_REASON,
        "actualCashCents": 900,
        "cashDiscrepancyExplanation": DISCREPANCY_EXPLANATION,
        "returns": [{"productId": PRODUCT, "actualReturnQty": 2}],
    }
    args.update(overrides)
    return args


def _reopen_args(**overrides: Any) -> Dict[str, Any]:
    """A valid reopen payload: version 2 and a non-blank reason."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "expectedVersion": 2,
        "idempotencyKey": "reopen-1",
        "reason": REOPEN_REASON,
    }
    args.update(overrides)
    return args


class TestFinalizeFirstEvent:
    """finalizeShowAndSell on a first finalization: the full write plan and every guard."""

    def test_happy_path_writes_the_approved_finalization_and_releases_the_allocation(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack()
        result = ops.finalize_show_and_sell(_finalize_args(), ADMIN_SUB)
        assert set(result) == {"event", "finalization", "warnings", "positions"}
        # The cash reconciliation: 1000 calculated, -50 manual, 900 actual, -50 discrepancy.
        cash = result["finalization"]["cash"]
        assert cash["calculatedExpectedCashCents"] == 1000
        assert cash["manualAdjustmentCents"] == -50
        assert cash["manualAdjustmentReason"] == ADJUSTMENT_REASON
        assert cash["actualCashCents"] == 900
        assert cash["discrepancyCents"] == -50
        assert cash["discrepancyExplanation"] == DISCREPANCY_EXPLANATION
        assert cash["adjustedExpectedCashCents"] == 950
        # The credits: an EQUAL split of 1000 over three scouts, the leftover cent to p2.
        credits = result["finalization"]["credits"]
        assert [(c["profileId"], c["totalCreditCents"], c["actualMinutes"]) for c in credits] == [
            (PROFILE_ID, 333, 30),
            (OTHER_PROFILE, 334, 10),
            (THIRD_PROFILE, 333, 20),
        ]
        assert credits[1]["roundingCents"] == 1
        # The finalization stamp.
        finalization = result["finalization"]
        assert finalization["status"] == "APPROVED"
        assert finalization["versionNumber"] == 1
        assert finalization["previousFinalizationId"] is None
        assert finalization["sourceEventVersion"] == 1
        assert finalization["wholePoolCents"] == 1000
        assert finalization["saleCount"] == 1
        assert finalization["totalConfirmedMinutes"] == 60
        assert finalization["warnings"] == []
        assert finalization["approvedByAccountId"] == DB_CALLER
        _assert_canonical_ts(finalization["approvedAt"])
        assert finalization["suspendedByAccountId"] is None
        assert finalization["suspendedAt"] is None
        assert finalization["suspensionReason"] is None
        assert finalization["splitMethod"] == "EQUAL"
        assert "salesSnapshot" not in finalization  # the snapshot rides stored, not the view
        assert "pk" not in finalization and "sk" not in finalization
        _assert_uuid(str(finalization["finalizationId"]))
        # The event view: FINALIZED, the new finalization id, the rounding draft applied.
        event = result["event"]
        assert event["status"] == "FINALIZED"
        assert event["effectiveStatus"] == "FINALIZED"
        assert event["version"] == 2
        assert event["approvedFinalizationId"] == finalization["finalizationId"]
        assert event["latestFinalizationId"] == finalization["finalizationId"]
        assert event["roundingDraft"] == [{"profileId": OTHER_PROFILE, "cents": 1}]
        assert result["warnings"] == []
        # The position: the release clears the allocation; the balance stands (variance 0).
        position = result["positions"][0]
        assert position["productId"] == PRODUCT
        assert position["productName"] == "Widget"
        assert position["kernelPhysicalQty"] == 10
        assert position["assignedOpenQty"] == 0
        assert position["sellableKernelQty"] == 10
        assert position["version"] == 5
        assert position["updatedAt"] == SEED_TS
        # The stored rows moved exactly once each.
        stored_event = _event_row()
        assert stored_event is not None
        assert stored_event["status"] == "FINALIZED"
        assert stored_event["version"] == 2
        assert stored_event["approvedFinalizationId"] == finalization["finalizationId"]
        final_rows = _finalization_rows()
        assert len(final_rows) == 1
        assert final_rows[0]["sk"] == f"FINAL#{EVENT_ID}#0001"
        assert final_rows[0]["versionNumber"] == 1
        assert final_rows[0]["status"] == "APPROVED"
        assert len(final_rows[0]["credits"]) == 3
        assert len(final_rows[0]["salesSnapshot"]) == 1  # the snapshot rides the stored row
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["status"] == "RELEASED"
        assert allocation["remainingQty"] == 0
        assert allocation["releasedQty"] == 2
        assert allocation["version"] == 2
        # The credit summary was minted at version 1, carrying exactly these credits.
        summary = _credit_summary_row()
        assert summary is not None
        assert summary["version"] == 1
        assert summary["approvedAmountCents"] == 1000
        assert summary["profileId"] == PROFILE_ID
        assert summary["sellerName"] == "Sam Seller"
        assert summary["campaignId"] == DB_CAMPAIGN_ID
        assert summary["unitCampaignId"] == UC_ID
        entries = summary["entries"]
        assert len(entries) == 3
        assert [(e["showAndSellId"], e["amountCents"], e["actualMinutes"]) for e in entries] == [
            (EVENT_ID, 333, 30),
            (EVENT_ID, 334, 10),
            (EVENT_ID, 333, 20),
        ]
        assert entries[0]["finalizationId"] == finalization["finalizationId"]
        # ONE movement: the release, with every delta zero and no reason.
        movements = _mov_rows()
        assert len(movements) == 1
        movement = movements[0]
        assert movement["movementType"] == "EVENT_RELEASE"
        assert _UUID_SHAPE.match(str(movement["movementId"]))
        assert movement["productId"] == PRODUCT
        assert movement["unitCampaignId"] == UC_ID
        assert movement["showAndSellId"] == EVENT_ID
        assert movement["physicalDelta"] == 0
        assert movement["soldInPossessionDelta"] == 0
        assert "reason" not in movement  # a release carries no reason
        assert movement["actorAccountId"] == DB_CALLER
        assert movement["idempotencyKey"] == "finalize-1"
        _assert_canonical_ts(movement["occurredAt"])
        # The marker carries the finalization id as its result id.
        marker = _marker("finalizeShowAndSell", "finalize-1")
        assert marker is not None
        assert marker["resultId"] == finalization["finalizationId"]

    def test_idempotency_replay_returns_the_stored_payload(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack()
        args = _finalize_args(idempotencyKey="finalize-replay")
        first = ops.finalize_show_and_sell(args, ADMIN_SUB)
        # The replay runs with the now-stale expectedVersion and still answers from the marker.
        second = ops.finalize_show_and_sell(args, ADMIN_SUB)
        assert second == first
        stored_event = _event_row()
        assert stored_event is not None
        assert stored_event["version"] == 2  # applied exactly once
        assert len(_finalization_rows()) == 1
        assert len(_mov_rows()) == 1
        summary = _credit_summary_row()
        assert summary is not None
        assert summary["version"] == 1  # minted once, never rewritten

    def test_stale_expected_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack()
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.finalize_show_and_sell(_finalize_args(expectedVersion=0), ADMIN_SUB)
        )
        assert error.message == "Show & Sell event version changed; re-read and retry"
        assert _mov_rows() == []
        assert _finalization_rows() == []
        assert _marker("finalizeShowAndSell", "finalize-1") is None

    def test_non_admin_caller_is_denied(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.finalize_show_and_sell(_finalize_args(), OUTSIDER_SUB)
        )
        assert error.message == "Unit not found"  # no GRANT row for the outsider

    @pytest.mark.parametrize(
        ("stored_status", "start_at", "end_at", "effective"),
        [
            ("SCHEDULED", FAR_FUTURE, FAR_END, "SCHEDULED"),  # window not open yet
            ("SCHEDULED", PAST_START, FAR_END, "ACTIVE"),  # window open now
            ("FINALIZED", PAST_START, PAST_END, "FINALIZED"),  # explicit, already locked
        ],
    )
    def test_non_ended_status_conflicts(
        self, dynamodb_table: Any, stored_status: str, start_at: str, end_at: str, effective: str
    ) -> None:
        _seed_finalize_stack(event_status=stored_status, start_at=start_at, end_at=end_at)
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.finalize_show_and_sell(_finalize_args(), ADMIN_SUB))
        assert error.message == f"Only an ENDED or REOPENED Show & Sell event can be finalized, not {effective}"
        assert _mov_rows() == []
        assert _finalization_rows() == []


class TestFinalizeReturnVariance:
    """The return-variance arc: stock moves up or down, and the two stock-floor conflicts."""

    def test_positive_variance_moves_stock_up(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack()
        args = _finalize_args(
            returns=[{"productId": PRODUCT, "actualReturnQty": 3, "reason": RETURN_REASON}],
            idempotencyKey="finalize-up",
        )
        result = ops.finalize_show_and_sell(args, ADMIN_SUB)
        line = result["finalization"]["returnLines"][0]
        assert line["expectedReturnQty"] == 2  # the allocation's whole remaining qty
        assert line["actualReturnQty"] == 3
        assert line["varianceQty"] == 1
        assert line["reason"] == RETURN_REASON
        # The position reflects the queued dual-balance write: kernel up, version bumped.
        position = result["positions"][0]
        assert position["kernelPhysicalQty"] == 11
        assert position["version"] == 6
        _assert_canonical_ts(position["updatedAt"])
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 11
        assert balance["version"] == 6
        # TWO movements: the release plus the variance carry.
        assert len(_mov_rows()) == 2
        variance_moves = _movements_of_kind("EVENT_RETURN_VARIANCE")
        assert len(variance_moves) == 1
        assert variance_moves[0]["physicalDelta"] == 1
        assert variance_moves[0]["soldInPossessionDelta"] == 0
        assert variance_moves[0]["reason"] == RETURN_REASON
        assert variance_moves[0]["showAndSellId"] == EVENT_ID
        assert len(_movements_of_kind("EVENT_RELEASE")) == 1

    def test_negative_variance_moves_stock_down(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack(kernel=5, sold=0)
        args = _finalize_args(
            returns=[{"productId": PRODUCT, "actualReturnQty": 0, "reason": RETURN_REASON}],
            idempotencyKey="finalize-down",
        )
        result = ops.finalize_show_and_sell(args, ADMIN_SUB)
        line = result["finalization"]["returnLines"][0]
        assert line["expectedReturnQty"] == 2
        assert line["varianceQty"] == -2
        assert line["reason"] == RETURN_REASON
        position = result["positions"][0]
        assert position["kernelPhysicalQty"] == 3  # 5 - 2
        assert position["version"] == 6
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 3
        assert balance["version"] == 6
        assert len(_mov_rows()) == 2
        variance_moves = _movements_of_kind("EVENT_RETURN_VARIANCE")
        assert len(variance_moves) == 1
        assert variance_moves[0]["physicalDelta"] == -2
        assert variance_moves[0]["reason"] == RETURN_REASON

    def test_variance_below_sold_in_possession_conflicts(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack(kernel=5, sold=3, alloc_remaining=3)
        args = _finalize_args(
            returns=[{"productId": PRODUCT, "actualReturnQty": 0, "reason": RETURN_REASON}],
            idempotencyKey="finalize-sip",
        )
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.finalize_show_and_sell(args, ADMIN_SUB))
        assert error.message == VARIANCE_CONFLICT  # post 2 < sold-in-possession 3
        assert _marker("finalizeShowAndSell", "finalize-sip") is None
        assert _mov_rows() == []
        assert _finalization_rows() == []
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 5  # nothing moved
        assert balance["version"] == 5

    def test_variance_below_zero_conflicts(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack(kernel=2, sold=0, alloc_remaining=3)
        args = _finalize_args(
            returns=[{"productId": PRODUCT, "actualReturnQty": 0, "reason": RETURN_REASON}],
            idempotencyKey="finalize-zero",
        )
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.finalize_show_and_sell(args, ADMIN_SUB))
        assert error.message == VARIANCE_CONFLICT  # post -1 < 0
        assert _marker("finalizeShowAndSell", "finalize-zero") is None
        assert _mov_rows() == []
        assert _finalization_rows() == []

    def test_variance_without_an_allocation_row_emits_only_the_variance_movement(self, dynamodb_table: Any) -> None:
        _seed_sale_only_stack()
        args = _finalize_args(
            returns=[{"productId": PRODUCT, "actualReturnQty": 1, "reason": RETURN_REASON}],
            idempotencyKey="finalize-no-plan",
        )
        result = ops.finalize_show_and_sell(args, ADMIN_SUB)
        line = result["finalization"]["returnLines"][0]
        assert line["expectedReturnQty"] == 0  # no allocation row: nothing was expected back
        assert line["varianceQty"] == 1
        assert result["positions"][0]["kernelPhysicalQty"] == 6
        assert result["positions"][0]["version"] == 6
        assert len(_mov_rows()) == 1  # no own plan: only the variance movement
        assert _movements_of_kind("EVENT_RELEASE") == []
        assert _allocation_row() is None  # the finalize minted no allocation row
        assert _credit_summary_row() is not None  # the credits still mint a summary


class TestFinalizeScoutAndRoundingGuards:
    """The pool guards: a zero pool finalizes bare, a non-zero pool needs a scout, rounding must be complete."""

    def test_zero_pool_finalizes_with_empty_credits(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        args = _finalize_args(
            roundingAssignments=[],
            manualCashAdjustmentCents=0,
            manualCashAdjustmentReason=None,
            actualCashCents=0,
            cashDiscrepancyExplanation=None,
            returns=[],
            idempotencyKey="finalize-bare",
        )
        result = ops.finalize_show_and_sell(args, ADMIN_SUB)
        assert result["finalization"]["credits"] == []
        assert result["finalization"]["wholePoolCents"] == 0
        assert result["finalization"]["saleCount"] == 0
        assert result["finalization"]["totalConfirmedMinutes"] == 0
        assert result["finalization"]["returnLines"] == []
        assert result["finalization"]["cash"]["adjustedExpectedCashCents"] == 0
        assert result["positions"] == []
        assert result["warnings"] == []
        assert result["event"]["status"] == "FINALIZED"
        assert result["event"]["version"] == 2
        # Nothing inventory-shaped was written: no allocation, no balance, no movement, no summary.
        assert _allocation_row() is None
        assert _balance_row() is None
        assert _mov_rows() == []
        assert _credit_summary_row() is None
        marker = _marker("finalizeShowAndSell", "finalize-bare")
        assert marker is not None
        _assert_uuid(str(marker["resultId"]))

    def test_non_zero_pool_without_a_confirmed_scout_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_sale()
        _seed_signup(EVENT_ID, "slot-1", PROFILE_ID, status="CANCELLED", actual_minutes=45)
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.finalize_show_and_sell(_finalize_args(), ADMIN_SUB))
        assert error.message == "A non-zero whole pool requires at least one confirmed scout"
        assert _marker("finalizeShowAndSell", "finalize-1") is None
        assert _finalization_rows() == []

    def test_incomplete_rounding_assignment_conflicts(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack()
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.finalize_show_and_sell(_finalize_args(roundingAssignments=[]), ADMIN_SUB),
        )
        assert error.message == "1 unassigned cent(s) remain; assign all rounding cents before finalizing"
        assert _mov_rows() == []
        assert _finalization_rows() == []


class TestFinalizeLaterEventReductions:
    """The SS-SM-05 arc: finalizing frees stock and trims later events' over-committed allocations."""

    def test_later_allocation_is_trimmed_from_three_to_two(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack(kernel=2, sold=0, alloc_remaining=2)
        _seed_later_allocation(remaining=3)
        result = ops.finalize_show_and_sell(_finalize_args(idempotencyKey="finalize-trim"), ADMIN_SUB)
        assert result["warnings"] == [
            {
                "code": "AUTOMATIC_ALLOCATION_REDUCTION",
                "productId": PRODUCT,
                "productName": "Widget",
                "sellableKernelQty": 2,
                "totalAssignedQty": 3,
                "overageQty": 1,
                "message": "Product Widget allocation for event ss-event-2 is automatically reduced from 3 to 2",
            }
        ]
        # The later row stays OPEN, trimmed to the cap, with the overage released.
        later = _allocation_row(LATER_EVENT_ID)
        assert later is not None
        assert later["status"] == "OPEN"
        assert later["remainingQty"] == 2
        assert later["releasedQty"] == 1
        assert later["version"] == 2
        # The own allocation released in full.
        own = _allocation_row()
        assert own is not None
        assert own["status"] == "RELEASED"
        assert own["remainingQty"] == 0
        assert own["releasedQty"] == 2
        assert own["version"] == 2
        # TWO movements: the release plus the auto-reduce carrying the later event's id.
        assert len(_mov_rows()) == 2
        reduce_moves = _movements_of_kind("EVENT_AUTO_REDUCE")
        assert len(reduce_moves) == 1
        assert reduce_moves[0]["showAndSellId"] == LATER_EVENT_ID
        assert (
            reduce_moves[0]["reason"]
            == "Product Widget allocation for event ss-event-2 is automatically reduced from 3 to 2"
        )
        assert reduce_moves[0]["physicalDelta"] == 0
        assert len(_movements_of_kind("EVENT_RELEASE")) == 1
        # The position: 5 assigned - 2 released - 1 reduced = 2 open; the balance stands.
        position = result["positions"][0]
        assert position["assignedOpenQty"] == 2
        assert position["kernelPhysicalQty"] == 2
        assert position["version"] == 5
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 2
        assert balance["version"] == 5

    def test_later_allocation_is_reduced_to_zero_and_released(self, dynamodb_table: Any) -> None:
        _seed_finalize_stack(kernel=2, sold=2, alloc_remaining=2)
        _seed_later_allocation(remaining=3)
        result = ops.finalize_show_and_sell(_finalize_args(idempotencyKey="finalize-zero-out"), ADMIN_SUB)
        assert result["warnings"] == [
            {
                "code": "AUTOMATIC_ALLOCATION_REDUCTION",
                "productId": PRODUCT,
                "productName": "Widget",
                "sellableKernelQty": 0,
                "totalAssignedQty": 3,
                "overageQty": 3,
                "message": "Product Widget allocation for event ss-event-2 is automatically reduced from 3 to 0",
            }
        ]
        # Driven to zero: the later row is fully RELEASED.
        later = _allocation_row(LATER_EVENT_ID)
        assert later is not None
        assert later["status"] == "RELEASED"
        assert later["remainingQty"] == 0
        assert later["releasedQty"] == 3
        assert later["version"] == 2
        own = _allocation_row()
        assert own is not None
        assert own["status"] == "RELEASED"
        assert own["remainingQty"] == 0
        assert own["releasedQty"] == 2
        assert len(_mov_rows()) == 2
        assert len(_movements_of_kind("EVENT_AUTO_REDUCE")) == 1
        assert len(_movements_of_kind("EVENT_RELEASE")) == 1
        # 5 assigned - 2 released - 3 reduced = 0 open; the balance stands.
        position = result["positions"][0]
        assert position["assignedOpenQty"] == 0
        assert position["kernelPhysicalQty"] == 2


class TestFinalizeAfterReopen:
    """Re-finalization after a reopen: the prior row is superseded and its credit entries replaced."""

    def test_re_finalization_supersedes_the_prior_row_and_replaces_its_credit_entries(
        self, dynamodb_table: Any
    ) -> None:
        _seed_re_finalize_stack()
        args = _finalize_args(
            expectedVersion=3,
            idempotencyKey="finalize-again",
            manualCashAdjustmentCents=0,
            manualCashAdjustmentReason=None,
            actualCashCents=1000,
            cashDiscrepancyExplanation=None,
        )
        result = ops.finalize_show_and_sell(args, ADMIN_SUB)
        assert set(result) == {"event", "finalization", "warnings", "positions"}
        finalization = result["finalization"]
        assert finalization["versionNumber"] == 2
        assert finalization["previousFinalizationId"] == PRIOR_FINAL_ID
        assert finalization["sourceEventVersion"] == 3
        assert finalization["status"] == "APPROVED"
        _assert_uuid(str(finalization["finalizationId"]))
        # The cash reconciles bare: 1000 calculated, 1000 actual, no discrepancy.
        assert finalization["cash"]["calculatedExpectedCashCents"] == 1000
        assert finalization["cash"]["manualAdjustmentCents"] == 0
        assert finalization["cash"]["actualCashCents"] == 1000
        assert finalization["cash"]["discrepancyCents"] == 0
        assert finalization["cash"]["adjustedExpectedCashCents"] == 1000
        # The expected returns shrink by whatever sold since the prior finalization: nothing sold.
        line = finalization["returnLines"][0]
        assert line["expectedReturnQty"] == 2
        assert line["actualReturnQty"] == 2
        assert line["varianceQty"] == 0
        # The event moves on: version 4, FINALIZED, the new finalization id.
        event = result["event"]
        assert event["status"] == "FINALIZED"
        assert event["version"] == 4
        assert event["approvedFinalizationId"] == finalization["finalizationId"]
        assert event["latestFinalizationId"] == finalization["finalizationId"]
        # The prior row is superseded, its payload untouched.
        rows = _finalization_rows()
        assert len(rows) == 2
        prior = rows[0]
        assert prior["sk"] == f"FINAL#{EVENT_ID}#0001"
        assert prior["status"] == "SUPERSEDED"
        assert prior["finalizationId"] == PRIOR_FINAL_ID
        assert len(prior["credits"]) == 3  # the prior credits ride on
        current = rows[1]
        assert current["sk"] == f"FINAL#{EVENT_ID}#0002"
        assert current["versionNumber"] == 2
        assert current["previousFinalizationId"] == PRIOR_FINAL_ID
        # The credit summary: version 2, the other event's entry kept, this event's three replaced.
        summary = _credit_summary_row()
        assert summary is not None
        assert summary["version"] == 2
        assert summary["approvedAmountCents"] == 1500  # 500 + 333 + 334 + 333
        assert summary["profileId"] == PROFILE_ID  # the rewrite re-points at the first credit
        assert summary["sellerName"] == "Sam Seller"
        entries = summary["entries"]
        assert [(e["showAndSellId"], e["finalizationId"], e["amountCents"], e["actualMinutes"]) for e in entries] == [
            (LATER_EVENT_ID, OTHER_FINAL_ID, 500, 15),
            (EVENT_ID, finalization["finalizationId"], 333, 30),
            (EVENT_ID, finalization["finalizationId"], 334, 10),
            (EVENT_ID, finalization["finalizationId"], 333, 20),
        ]
        # The own allocation was already RELEASED: no own plan, zero inventory writes.
        own = _allocation_row()
        assert own is not None
        assert own["status"] == "RELEASED"
        assert own["version"] == 2  # untouched
        assert _mov_rows() == []
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 10
        assert balance["version"] == 5  # untouched
        marker = _marker("finalizeShowAndSell", "finalize-again")
        assert marker is not None
        _assert_uuid(str(marker["resultId"]))

    def test_re_finalization_subtracts_reserved_we_owe_fulfillments_after_prior_approved_at(
        self, dynamodb_table: Any
    ) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profiles()
        _seed_event(
            status="REOPENED",
            version=3,
            latest_finalization_id=PRIOR_FINAL_ID,
            rounding_draft={OTHER_PROFILE: 1},
        )
        _seed_signup(EVENT_ID, "slot-1", PROFILE_ID, actual_minutes=30)
        _seed_signup(EVENT_ID, "slot-2", OTHER_PROFILE, actual_minutes=10)
        _seed_signup(EVENT_ID, "slot-3", THIRD_PROFILE, actual_minutes=20)
        _seed_sale()
        _seed_balance()
        _seed_allocation(status="RELEASED", remaining=0, released=2, version=2)
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": LEDGER_PK,
                "sk": f"FINAL#{EVENT_ID}#0001",
                "finalizationId": PRIOR_FINAL_ID,
                "showAndSellId": EVENT_ID,
                "versionNumber": 1,
                "sourceEventVersion": 1,
                "wholePoolCents": 1000,
                "saleCount": 1,
                "totalConfirmedMinutes": 60,
                "status": "SUSPENDED",
                "approvedAt": "2026-01-15T10:00:00.000000Z",
                "credits": _credit_rows(),
                "returnLines": [
                    {
                        "productId": PRODUCT,
                        "productName": "Widget",
                        "expectedReturnQty": 4,
                        "actualReturnQty": 4,
                        "varianceQty": 0,
                        "reason": None,
                    }
                ],
                "salesSnapshot": [_sale_snapshot_entry()],
                "createdAt": SEED_TS,
                "updatedAt": SEED_TS,
            }
        )
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": LEDGER_PK,
                "sk": "WE_OWE#owe-1",
                "weOweId": "owe-1",
                "showAndSellId": EVENT_ID,
                "productId": PRODUCT,
                "status": "OPEN",
                "unitPriceCentsSnapshot": PRICE_CENTS,
                "originalQty": 2,
                "fulfilledQty": 2,
                "cancelledQty": 0,
                "remainingQty": 0,
                "reservedQty": 0,
                "version": 2,
                "createdAt": SEED_TS,
                "updatedAt": SEED_TS,
                "fulfillments": [
                    {
                        "fulfillmentId": "f-1",
                        "source": "RESERVED_KERNEL",
                        "quantity": 2,
                        "occurredAt": "2026-01-16T10:00:00.000000Z",
                    }
                ],
            }
        )
        _seed_credit_summary(entries=_stored_summary_entries())
        result = ops.finalize_show_and_sell(
            _finalize_args(
                expectedVersion=3,
                idempotencyKey="finalize-we-owe",
                manualCashAdjustmentCents=0,
                manualCashAdjustmentReason=None,
                actualCashCents=1000,
                cashDiscrepancyExplanation=None,
                returns=[{"productId": PRODUCT, "actualReturnQty": 2}],
            ),
            ADMIN_SUB,
        )
        line = result["finalization"]["returnLines"][0]
        assert line["expectedReturnQty"] == 2
        assert line["varianceQty"] == 0


class TestReopen:
    """reopenShowAndSell: suspend the APPROVED finalization, seed the rounding draft, roll back credits."""

    def test_happy_path_suspends_the_finalization_and_rolls_back_its_credits(self, dynamodb_table: Any) -> None:
        _seed_reopen_stack()
        result = ops.reopen_show_and_sell(_reopen_args(), ADMIN_SUB)
        assert set(result) == {"event", "finalization"}
        event = result["event"]
        assert event["status"] == "REOPENED"
        assert event["effectiveStatus"] == "REOPENED"
        assert event["version"] == 3
        assert event["approvedFinalizationId"] is None  # cleared
        assert event["latestFinalizationId"] == PRIOR_FINAL_ID  # untouched
        assert event["roundingDraft"] == [{"profileId": OTHER_PROFILE, "cents": 1}]  # seeded from credits
        finalization = result["finalization"]
        assert finalization["status"] == "SUSPENDED"
        assert finalization["suspendedByAccountId"] == DB_CALLER
        _assert_canonical_ts(finalization["suspendedAt"])
        assert finalization["suspensionReason"] == REOPEN_REASON
        assert finalization["versionNumber"] == 1
        assert len(finalization["credits"]) == 3  # the credits ride on the suspended row
        assert "salesSnapshot" not in finalization
        assert "pk" not in finalization and "sk" not in finalization
        # The stored event: version 3, the approved id cleared.
        stored_event = _event_row()
        assert stored_event is not None
        assert stored_event["status"] == "REOPENED"
        assert stored_event["version"] == 3
        assert stored_event.get("approvedFinalizationId") is None
        # The stored finalization row: SUSPENDED with its stamp, credits preserved.
        rows = _finalization_rows()
        assert len(rows) == 1
        stored_final = rows[0]
        assert stored_final["status"] == "SUSPENDED"
        assert stored_final["suspendedByAccountId"] == DB_CALLER
        assert stored_final["suspensionReason"] == REOPEN_REASON
        assert len(stored_final["credits"]) == 3
        assert len(stored_final["returnLines"]) == 1  # the payload rides on untouched
        # The credit summary: version 2, only the other event's entry remains.
        summary = _credit_summary_row()
        assert summary is not None
        assert summary["version"] == 2
        assert summary["approvedAmountCents"] == 500
        assert summary["profileId"] == OTHER_PROFILE  # the existing row's identity
        assert summary["sellerName"] == "Zeta Seller"
        entries = summary["entries"]
        assert len(entries) == 1
        assert entries[0]["showAndSellId"] == LATER_EVENT_ID
        assert entries[0]["finalizationId"] == OTHER_FINAL_ID
        assert entries[0]["amountCents"] == 500
        assert entries[0]["actualMinutes"] == 15
        # ZERO stock movement: reopen touches no inventory row at all.
        assert _mov_rows() == []
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 10
        assert balance["version"] == 5
        assert balance["updatedAt"] == SEED_TS
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["status"] == "RELEASED"
        assert allocation["version"] == 2
        assert allocation["remainingQty"] == 0
        # The marker's result id is the event id.
        marker = _marker("reopenShowAndSell", "reopen-1")
        assert marker is not None
        assert marker["resultId"] == EVENT_ID

    def test_missing_credit_summary_row_is_skipped(self, dynamodb_table: Any) -> None:
        _seed_reopen_stack(with_credit_summary=False)
        result = ops.reopen_show_and_sell(_reopen_args(idempotencyKey="reopen-no-summary"), ADMIN_SUB)
        assert result["event"]["status"] == "REOPENED"
        assert result["finalization"]["status"] == "SUSPENDED"
        # No CREDIT_SUMMARY row existed: nothing to roll back, none minted.
        assert _credit_summary_row() is None
        assert _mov_rows() == []
        marker = _marker("reopenShowAndSell", "reopen-no-summary")
        assert marker is not None
        assert marker["resultId"] == EVENT_ID

    def test_non_finalized_status_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(status="SCHEDULED", version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.reopen_show_and_sell(_reopen_args(expectedVersion=1), ADMIN_SUB)
        )
        assert error.message == "Only a FINALIZED Show & Sell event can be reopened, not SCHEDULED"

    @pytest.mark.parametrize("blank", [None, "", "   "])
    def test_blank_reason_is_invalid_input(self, dynamodb_table: Any, blank: Any) -> None:
        _seed_unit_stack()
        _seed_event(status="FINALIZED", version=1)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.reopen_show_and_sell(_reopen_args(expectedVersion=1, reason=blank), ADMIN_SUB),
        )
        assert error.message == "Reopen reason must be non-blank text"

    def test_missing_approved_finalization_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(status="FINALIZED", version=1, approved_finalization_id="fid-ghost")
        _seed_finalization(version_number=1, finalization_id="fid-other", status="APPROVED")
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.reopen_show_and_sell(_reopen_args(expectedVersion=1), ADMIN_SUB)
        )
        assert error.message == "Approved finalization not found"

    def test_stale_expected_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_reopen_stack()
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.reopen_show_and_sell(_reopen_args(expectedVersion=1), ADMIN_SUB)
        )
        assert error.message == "Show & Sell event version changed; re-read and retry"
        assert _mov_rows() == []

    def test_idempotency_replay_returns_the_stored_payload(self, dynamodb_table: Any) -> None:
        _seed_reopen_stack()
        args = _reopen_args(idempotencyKey="reopen-replay")
        first = ops.reopen_show_and_sell(args, ADMIN_SUB)
        # The replay runs with the now-stale expectedVersion and still answers from the marker.
        second = ops.reopen_show_and_sell(args, ADMIN_SUB)
        assert second == first
        stored_event = _event_row()
        assert stored_event is not None
        assert stored_event["version"] == 3  # applied exactly once
        rows = _finalization_rows()
        assert len(rows) == 1
        assert rows[0]["status"] == "SUSPENDED"
        summary = _credit_summary_row()
        assert summary is not None
        assert summary["version"] == 2  # rolled back once

    def test_non_admin_caller_is_denied(self, dynamodb_table: Any) -> None:
        _seed_reopen_stack()
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.reopen_show_and_sell(_reopen_args(), OUTSIDER_SUB))
        assert error.message == "Unit not found"
