"""Unit tests for the Show & Sell dataset reads and the rounding-draft write.

Direct op-function calls riding moto DynamoDB through the conftest
``dynamodb_table`` fixture, with ``uow._default_client`` patched to a plain
``boto3.client("dynamodb")`` so ``TransactUnitOfWork.commit`` lands in the
mock, mirroring the We Owe suite. The pure row projections (row keys, draft
maps, cash/finalization/credit-summary views, payment-method summary) are
exercised directly with ``Decimal`` inputs so every coercion branch is
pinned; the event-scoped reads and the three public handlers ride the seeded
stack.

Stored SALE# rows carry both shapes on purpose: ``lineItems`` for the sale
view's numeric coercion and ``lines`` for the finalization preview's
product-union walk, which indexes ``sale["lines"]``.
"""

import re
from decimal import Decimal
from typing import Any, Dict, List, Optional

import boto3
import pytest

from src.handlers import show_and_sell_dataset_ops as ops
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
ALPHA_PRODUCT = "PROD#alpha-1"
PRICE_CENTS = 1500
UC_SK = "UC#row-1"
UC_ID = "UC#unit-1#row-1"
LEDGER_PK = UC_ID  # ledger_pk() keeps the UC#-prefixed spelling as-is
EVENT_ID = "ss-event-1"
OTHER_EVENT_ID = "ss-event-2"
PROFILE_ID = "PROFILE#p1"
OTHER_PROFILE = "PROFILE#p2"
THIRD_PROFILE = "PROFILE#p3"
DB_CAMPAIGN_ID = "CAMPAIGN#camp-1"
CAMPAIGN_ID = DB_CAMPAIGN_ID
SEED_TS = "2026-01-15T10:00:00.000000Z"
PAST_START = "2000-01-10T09:00:00.000000Z"  # a far-past window derives ENDED
PAST_END = "2000-01-10T12:00:00.000000Z"
SALE_TS = "2026-01-10T00:00:00.000000Z"
LATER_TS = "2026-02-01T00:00:00.000000Z"
NOW_ISO = "2026-06-01T00:00:00.000000Z"
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")

# The unit's payment methods: a built-in without a QR, a custom method with a
# well-formed attachments QR key, one whose QR key sits in the uploads/
# section (invalid for an attachment), and one without a paymentMethodId.
VALID_QR_KEY = f"payment-qr-codes/units/{UNIT}/scan-pay/attachments/{'c' * 64}-scan.png"
UPLOADS_QR_KEY = f"payment-qr-codes/units/{UNIT}/old-scan/uploads/{'d' * 64}-scan.png"
PAYMENT_METHODS = [
    {"paymentMethodId": "cash-tender", "displayName": "Cash", "isBuiltIn": True, "isActive": True},
    {
        "paymentMethodId": "scan-pay",
        "displayName": "Scan & Pay",
        "isBuiltIn": False,
        "isActive": True,
        "qrCodeS3Key": VALID_QR_KEY,
    },
    {
        "paymentMethodId": "old-scan",
        "displayName": "Old Scan",
        "isBuiltIn": False,
        "isActive": False,
        "qrCodeS3Key": UPLOADS_QR_KEY,
    },
    {"displayName": "Mystery", "qrCodeS3Key": VALID_QR_KEY},  # no paymentMethodId
]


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


def _seed_unit_stack(*, display_name: Optional[str] = "Pack 158") -> None:
    """Seed METADATA, the admin's GRANT, and the unit-campaign row (the authz stack)."""
    meta: Dict[str, Any] = {
        "pk": f"UNIT#{UNIT}",
        "sk": "METADATA",
        "unitType": "Pack",
        "unitNumber": 158,
        "adminCount": 1,
        "timezone": "America/Chicago",
        "paymentMethods": PAYMENT_METHODS,
        "version": 1,
    }
    if display_name is not None:
        meta["displayName"] = display_name
    tables.units.put_item(Item=meta)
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
            "campaignName": "Fall Festival",
            "campaignYear": 2026,
            "isActive": True,
            "version": 1,
        }
    )


def _seed_catalog(*, products: Optional[List[Dict[str, Any]]] = None) -> None:
    """Seed the unit campaign's catalog row; products may be omitted entirely."""
    item: Dict[str, Any] = {"catalogId": CATALOG_ID}
    if products is not None:
        item["products"] = products
    tables.catalogs.put_item(Item=item)


def _default_catalog_products() -> List[Dict[str, Any]]:
    """The three-product catalog every full stack sells from, seeded out of sort order."""
    return [
        {"productId": OTHER_PRODUCT, "productName": "Gadget", "priceCents": 2500, "sortOrder": 1},
        {
            "productId": PRODUCT,
            "productName": "Widget",
            "priceCents": PRICE_CENTS,
            "sortOrder": 2,
            "description": "A sturdy widget",
        },
        {"productId": ALPHA_PRODUCT, "productName": "Alpha", "priceCents": 100, "sortOrder": 1},
    ]


def _seed_event(
    event_id: str = EVENT_ID,
    *,
    status: str = "SCHEDULED",
    version: int = 1,
    split_method: str = "EQUAL",
    rounding_draft: Optional[Dict[str, Any]] = None,
) -> None:
    """Seed one EVENT# row plus its locating POINTER row; the far-past window derives ENDED."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"EVENT#{event_id}",
        "showAndSellId": event_id,
        "unitId": UNIT,
        "unitCampaignId": UC_ID,
        "locationName": "Community Hall",
        "startAt": PAST_START,
        "endAt": PAST_END,
        "status": status,
        "splitMethod": split_method,
        "version": version,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if rounding_draft is not None:
        item["roundingDraftByProfileId"] = rounding_draft
    tables.unit_campaign_ledger.put_item(Item=item)
    tables.unit_campaign_ledger.put_item(
        Item={"pk": f"EVENT_LOOKUP#{event_id}", "sk": "POINTER", "unitId": UNIT, "unitCampaignId": UC_ID}
    )


def _seed_allocation(event_id: str = EVENT_ID, *, product_id: str = PRODUCT, remaining: int = 2) -> None:
    """Seed one ALLOC#<productId>#<eventId> row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"ALLOC#{product_id}#{event_id}",
            "productId": product_id,
            "showAndSellId": event_id,
            "unitCampaignId": UC_ID,
            "status": "OPEN",
            "allocatedQty": remaining,
            "soldQty": 0,
            "releasedQty": 0,
            "remainingQty": remaining,
            "version": 1,
            "startAt": PAST_START,
            "endAt": PAST_END,
            "updatedAt": SEED_TS,
        }
    )


def _seed_signup(
    event_id: str, slot_id: str, profile_id: str, *, status: str = "ACTIVE", actual_minutes: int = 0
) -> None:
    """Seed one SIGNUP# row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"SIGNUP#{event_id}#{slot_id}#{profile_id}",
            "status": status,
            "actualMinutes": actual_minutes,
            "version": 1,
            "campaignId": CAMPAIGN_ID,
            "profileId": profile_id,
            "showAndSellId": event_id,
            "slotId": slot_id,
            "unitCampaignId": UC_ID,
            "createdAt": SEED_TS,
            "updatedAt": SEED_TS,
        }
    )


def _seed_profile(profile_id: str, seller_name: Optional[str] = "Sam Seller") -> None:
    """Seed a profiles row for the seller-name lookup behind the signup views."""
    item: Dict[str, Any] = {"ownerAccountId": DB_CALLER, "profileId": profile_id}
    if seller_name is not None:
        item["sellerName"] = seller_name
    tables.profiles.put_item(Item=item)


def _seed_sale(
    sale_id: str,
    *,
    event_id: str = EVENT_ID,
    status: str = "ACTIVE",
    sale_at: str = SALE_TS,
    total_cents: int = 1000,
    method_code: str = "CASH",
    payments: Optional[List[Dict[str, Any]]] = None,
    qty: int = 1,
    product_id: str = PRODUCT,
) -> None:
    """Seed one SALE# row carrying both the view shape (lineItems) and the preview shape (lines)."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"SALE#{event_id}#{sale_id}",
        "saleId": sale_id,
        "showAndSellId": event_id,
        "saleAt": sale_at,
        "status": status,
        "revision": 1,
        "totalCents": total_cents,
        "version": 1,
        "buyerName": "Sam Buyer",
        "paymentMethodSnapshot": {"methodCode": method_code, "displayName": None, "otherDetails": None},
        "lineItems": [
            {
                "productId": product_id,
                "productNameSnapshot": "Widget",
                "unitPriceCentsSnapshot": total_cents,
                "immediateQty": qty,
                "subtotalCents": total_cents,
            }
        ],
        "lines": [{"productId": product_id, "immediateQty": qty}],
    }
    if payments is not None:
        item["payments"] = payments
    tables.unit_campaign_ledger.put_item(Item=item)


def _sale_snapshot_entry(sale_id: str = "sale-old") -> Dict[str, Any]:
    """One stored-sale-shaped salesSnapshot entry, every numeric a Decimal."""
    return {
        "saleId": sale_id,
        "saleAt": "2025-12-01T00:00:00.000000Z",
        "status": "ACTIVE",
        "revision": Decimal("1"),
        "totalCents": Decimal(str(PRICE_CENTS)),
        "version": Decimal("2"),
        "paymentMethodSnapshot": {"methodCode": "CASH"},
        "lines": [{"productId": PRODUCT, "immediateQty": 1}],
        "lineItems": [
            {
                "productId": PRODUCT,
                "productNameSnapshot": "Widget",
                "unitPriceCentsSnapshot": Decimal(str(PRICE_CENTS)),
                "immediateQty": Decimal("1"),
                "subtotalCents": Decimal(str(PRICE_CENTS)),
            }
        ],
        "priorRevisions": [],
    }


def _seed_finalization(
    event_id: str = EVENT_ID,
    version_number: int = 1,
    *,
    cash: Optional[Dict[str, Any]] = None,
    return_lines: Optional[List[Dict[str, Any]]] = None,
    credits: Optional[List[Dict[str, Any]]] = None,
    warnings: Optional[List[Dict[str, Any]]] = None,
    sales_snapshot: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Seed one FINAL#<eventId>#<version> row; the optional payloads ride only when given."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"FINAL#{event_id}#{version_number:04d}",
        "versionNumber": version_number,
        "sourceEventVersion": version_number,
        "wholePoolCents": 1000,
        "saleCount": 1,
        "totalConfirmedMinutes": 60,
        "status": "APPROVED",
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if cash is not None:
        item["cash"] = cash
    if return_lines is not None:
        item["returnLines"] = return_lines
    if credits is not None:
        item["credits"] = credits
    if warnings is not None:
        item["warnings"] = warnings
    if sales_snapshot is not None:
        item["salesSnapshot"] = sales_snapshot
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_credit_summary(
    *,
    seller_name: Optional[str] = "Zeta Seller",
    profile_id: str = OTHER_PROFILE,
    approved: int = 500,
    version: int = 1,
    db_campaign_id: str = DB_CAMPAIGN_ID,
    entries: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Seed one CREDIT_SUMMARY# row under the ledger partition, keyed by campaign id."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"CREDIT_SUMMARY#{db_campaign_id}",
        "profileId": profile_id,
        "approvedAmountCents": approved,
        "version": version,
    }
    if seller_name is not None:
        item["sellerName"] = seller_name
    if entries is not None:
        item["entries"] = entries
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_dataset_stack(*, event_draft: Optional[Dict[str, Any]] = None) -> None:
    """The full read stack: unit, catalog, an ENDED event, allocation, signups, sales."""
    _seed_unit_stack()
    _seed_catalog(products=_default_catalog_products())
    _seed_event(rounding_draft=event_draft)
    _seed_allocation()
    _seed_signup(EVENT_ID, "s1", PROFILE_ID, actual_minutes=30)
    _seed_signup(EVENT_ID, "s2", OTHER_PROFILE, actual_minutes=10)
    _seed_signup(EVENT_ID, "s3", THIRD_PROFILE, actual_minutes=20)
    _seed_profile(PROFILE_ID, "Sam Seller")
    _seed_profile(OTHER_PROFILE, "Zeta Seller")
    _seed_profile(THIRD_PROFILE, "Alpha Seller")
    _seed_sale("sale-a", sale_at=SALE_TS, total_cents=1000)
    _seed_sale("sale-b", status="VOIDED", sale_at=LATER_TS, total_cents=5000, qty=2, product_id=OTHER_PRODUCT)


def _ledger_row(sk: str) -> Optional[Dict[str, Any]]:
    """Read one base-table ledger row; None when missing."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(Key={"pk": LEDGER_PK, "sk": sk}).get("Item")
    return item


def _marker(operation: str, scope: str) -> Optional[Dict[str, Any]]:
    """Read one idempotency marker row; None when the write never committed."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": f"IDEM#{DB_CALLER}#{operation}#{scope}", "sk": "IDEM"}
    ).get("Item")
    return item


def _dataset_args(**overrides: Any) -> Dict[str, Any]:
    """A dataset read payload with the given overrides applied."""
    args: Dict[str, Any] = {"showAndSellId": EVENT_ID}
    args.update(overrides)
    return args


def _draft_args(**overrides: Any) -> Dict[str, Any]:
    """A rounding-draft write payload: event version 1, idempotency key draft-1."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "expectedVersion": 1,
        "idempotencyKey": "draft-1",
    }
    args.update(overrides)
    return args


class TestRowKeys:
    """The finalization and credit-summary row-key builders."""

    def test_final_key_zero_pads_the_version(self) -> None:
        assert ops._final_key(LEDGER_PK, EVENT_ID, 2) == {"pk": LEDGER_PK, "sk": f"FINAL#{EVENT_ID}#0002"}
        assert ops._final_key(LEDGER_PK, "evt-9", 12) == {"pk": LEDGER_PK, "sk": "FINAL#evt-9#0012"}

    def test_credit_key(self) -> None:
        assert ops._credit_key(LEDGER_PK, DB_CAMPAIGN_ID) == {"pk": LEDGER_PK, "sk": f"CREDIT_SUMMARY#{DB_CAMPAIGN_ID}"}


class TestRoundingDraftViews:
    """The stored draft projection: missing/empty drafts, dropped non-positive entries, Decimal coercion, ordering."""

    def test_draft_map_drops_everything_non_positive(self) -> None:
        assert ops._rounding_draft_map({}) == {}
        assert ops._rounding_draft_map({"roundingDraftByProfileId": None}) == {}
        assert ops._rounding_draft_map({"roundingDraftByProfileId": {}}) == {}
        draft = ops._rounding_draft_map(
            {
                "roundingDraftByProfileId": {
                    PROFILE_ID: Decimal("5"),
                    OTHER_PROFILE: 0,
                    THIRD_PROFILE: -2,
                    "PROFILE#p4": True,  # bools degrade to zero and drop out
                }
            }
        )
        assert draft == {PROFILE_ID: 5}
        assert isinstance(draft[PROFILE_ID], int)

    def test_draft_list_sorts_by_profile(self) -> None:
        assert ops._rounding_draft_list({}) == []
        assert ops._rounding_draft_list({"roundingDraftByProfileId": {OTHER_PROFILE: 3, PROFILE_ID: 5}}) == [
            {"profileId": PROFILE_ID, "cents": 5},
            {"profileId": OTHER_PROFILE, "cents": 3},
        ]

    def test_event_view_carries_the_sorted_draft(self) -> None:
        row = {
            "showAndSellId": EVENT_ID,
            "unitId": UNIT,
            "unitCampaignId": UC_ID,
            "locationName": "Community Hall",
            "startAt": PAST_START,
            "endAt": PAST_END,
            "status": "SCHEDULED",
            "splitMethod": "EQUAL",
            "version": Decimal("3"),
            "createdAt": SEED_TS,
            "updatedAt": SEED_TS,
            "roundingDraftByProfileId": {OTHER_PROFILE: 1},
        }
        view = ops._event_view_with_draft(row, NOW_ISO)
        assert view["effectiveStatus"] == "ENDED"
        assert view["version"] == 3
        assert view["slots"] == []
        assert view["roundingDraft"] == [{"profileId": OTHER_PROFILE, "cents": 1}]


class TestUnitDisplayName:
    """The explicit display name wins; the type/number fallback covers missing and blank."""

    def test_explicit_and_fallback(self) -> None:
        assert ops._unit_display_name({"displayName": "Pack 158", "unitType": "Pack", "unitNumber": 158}) == "Pack 158"
        assert ops._unit_display_name({"displayName": "   ", "unitType": "Pack", "unitNumber": 12}) == "Pack 12"
        assert ops._unit_display_name({"unitType": "Pack", "unitNumber": 12}) == "Pack 12"
        assert ops._unit_display_name({}) == ""


class TestCashView:
    """The nested cash projection: Decimal coercion, absent fields zero, None cash."""

    def test_coercion_and_defaults(self) -> None:
        view = ops._cash_view(
            {
                "calculatedExpectedCashCents": Decimal("1000"),
                "manualAdjustmentCents": Decimal("-10"),
                "actualCashCents": 990,
            }
        )
        assert view == {
            "calculatedExpectedCashCents": 1000,
            "manualAdjustmentCents": -10,
            "adjustedExpectedCashCents": 0,
            "actualCashCents": 990,
            "discrepancyCents": 0,
        }
        assert all(isinstance(view[field], int) for field in ops._FINAL_CASH_FIELDS)

    def test_none_cash_is_all_zeros(self) -> None:
        assert ops._cash_view(None) == {field: 0 for field in ops._FINAL_CASH_FIELDS}


class TestFinalizationView:
    """The finalization projection: key stripping, nested cash, coerced lists, absent lists empty."""

    def test_rich_row(self) -> None:
        row = {
            "pk": LEDGER_PK,
            "sk": f"FINAL#{EVENT_ID}#0001",
            "salesSnapshot": [_sale_snapshot_entry()],
            "versionNumber": Decimal("1"),
            "sourceEventVersion": Decimal("2"),
            "wholePoolCents": Decimal("1000"),
            "saleCount": Decimal("1"),
            "totalConfirmedMinutes": Decimal("60"),
            "cash": {"calculatedExpectedCashCents": Decimal("1000"), "discrepancyCents": Decimal("-10")},
            "returnLines": [
                {
                    "productId": PRODUCT,
                    "expectedReturnQty": Decimal("2"),
                    "actualReturnQty": Decimal("1"),
                    "varianceQty": Decimal("-1"),
                }
            ],
            "credits": [
                {
                    "profileId": PROFILE_ID,
                    "baseShareCents": Decimal("333"),
                    "roundingCents": Decimal("1"),
                    "totalCreditCents": Decimal("334"),
                }
            ],
            "warnings": [
                {"sellableKernelQty": Decimal("3"), "totalAssignedQty": Decimal("4"), "overageQty": Decimal("1")}
            ],
        }
        view = ops._finalization_view(row)
        assert "pk" not in view and "sk" not in view and "salesSnapshot" not in view
        assert view["versionNumber"] == 1
        assert view["sourceEventVersion"] == 2
        assert view["wholePoolCents"] == 1000
        assert view["saleCount"] == 1
        assert view["totalConfirmedMinutes"] == 60
        assert view["cash"] == {
            "calculatedExpectedCashCents": 1000,
            "manualAdjustmentCents": 0,
            "adjustedExpectedCashCents": 0,
            "actualCashCents": 0,
            "discrepancyCents": -10,
        }
        # The cash fields live under `cash` only -- never spurious top-level keys.
        for field in ops._FINAL_CASH_FIELDS:
            assert field not in view
        assert view["returnLines"][0]["expectedReturnQty"] == 2
        assert view["returnLines"][0]["varianceQty"] == -1
        assert view["credits"][0]["totalCreditCents"] == 334
        assert view["warnings"][0]["overageQty"] == 1
        assert all(isinstance(entry[field], int) for entry in view["returnLines"] for field in ops._RETURN_QTY_FIELDS)

    def test_bare_row(self) -> None:
        view = ops._finalization_view({"versionNumber": Decimal("4")})
        assert view["versionNumber"] == 4
        assert view["cash"] == {field: 0 for field in ops._FINAL_CASH_FIELDS}
        assert view["returnLines"] == []
        assert view["credits"] == []
        assert view["warnings"] == []


class TestEventFinalizations:
    """The event-scoped finalization scan: prefix scoping and version ordering."""

    def test_rows_sort_by_version_and_other_events_excluded(self, dynamodb_table: Any) -> None:
        _seed_finalization(version_number=2, sales_snapshot=[_sale_snapshot_entry()])
        _seed_finalization(version_number=1)
        _seed_finalization(event_id=OTHER_EVENT_ID)
        views = ops._event_finalizations(LEDGER_PK, EVENT_ID)
        assert [view["versionNumber"] for view in views] == [1, 2]
        assert all("pk" not in view and "salesSnapshot" not in view for view in views)


class TestPriorForPreview:
    """The prior snapshot: None passes through; a stored row maps its salesSnapshot through the sale view."""

    def test_none_row(self) -> None:
        assert ops._prior_for_preview(None) is None

    def test_stored_row_coerces_and_strips(self) -> None:
        row = {
            "pk": LEDGER_PK,
            "sk": f"FINAL#{EVENT_ID}#0001",
            "versionNumber": 1,
            "salesSnapshot": [_sale_snapshot_entry()],
        }
        view = ops._prior_for_preview(row)
        assert view is not None
        assert "pk" not in view and "sk" not in view and "salesSnapshot" not in view
        assert view["sales"][0]["saleId"] == "sale-old"
        assert view["sales"][0]["totalCents"] == PRICE_CENTS
        assert isinstance(view["sales"][0]["totalCents"], int)
        assert "pk" not in view["sales"][0]
        assert view["sales"][0]["lineItems"][0]["subtotalCents"] == PRICE_CENTS
        # The bare snapshot projects one synthesized leg tendering the coerced total.
        assert view["sales"][0]["payments"] == [{"methodCode": "CASH", "amountCents": PRICE_CENTS}]
        assert view["returnLines"] == []  # the bare row's coerced empty lists

    def test_row_without_snapshot_has_no_sales(self) -> None:
        view = ops._prior_for_preview({"versionNumber": 1})
        assert view is not None
        assert view["sales"] == []


class TestCreditSummaryView:
    """The credit-summary projection: key stripping, Decimal coercion, entries mapping."""

    def test_rich_row(self) -> None:
        row = {
            "pk": LEDGER_PK,
            "sk": f"CREDIT_SUMMARY#{DB_CAMPAIGN_ID}",
            "sellerName": "Zeta Seller",
            "profileId": OTHER_PROFILE,
            "approvedAmountCents": Decimal("500"),
            "version": Decimal("2"),
            "entries": [{"profileId": PROFILE_ID, "amountCents": Decimal("300"), "actualMinutes": Decimal("10")}],
        }
        view = ops._credit_summary_view(row)
        assert "pk" not in view and "sk" not in view
        assert view["approvedAmountCents"] == 500
        assert isinstance(view["approvedAmountCents"], int)
        assert view["version"] == 2
        assert view["entries"][0]["amountCents"] == 300
        assert isinstance(view["entries"][0]["actualMinutes"], int)
        assert view["entries"][0]["actualMinutes"] == 10

    def test_bare_row(self) -> None:
        view = ops._credit_summary_view({"profileId": PROFILE_ID})
        assert view["entries"] == []
        assert view["approvedAmountCents"] == 0
        assert view["version"] == 0


class TestUnitPaymentMethodsSummary:
    """The payment-method summary: built-ins prepended and deduplicated; QR validity drives hasQrCode."""

    def test_no_methods(self) -> None:
        expected = [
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
        assert ops._unit_payment_methods_summary({}, UNIT) == expected
        assert ops._unit_payment_methods_summary({"paymentMethods": None}, UNIT) == expected

    def test_summary_rows(self) -> None:
        stored = [
            {"paymentMethodId": "BUILTIN#CASH", "displayName": "Cash Dup", "isBuiltIn": True, "isActive": False},
            *PAYMENT_METHODS,
        ]
        rows = ops._unit_payment_methods_summary({"paymentMethods": stored}, UNIT)
        assert rows == [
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
            {
                "paymentMethodId": "cash-tender",
                "displayName": "Cash",
                "isBuiltIn": True,
                "isActive": True,
                "hasQrCode": False,
            },
            {
                "paymentMethodId": "scan-pay",
                "displayName": "Scan & Pay",
                "isBuiltIn": False,
                "isActive": True,
                "hasQrCode": True,
            },
            {
                "paymentMethodId": "old-scan",
                "displayName": "Old Scan",
                "isBuiltIn": False,
                "isActive": False,
                "hasQrCode": False,
            },
            {
                # A key without a paymentMethodId to check it against: the
                # default-empty id keeps the prefix mismatch, so no QR.
                "paymentMethodId": None,
                "displayName": "Mystery",
                "isBuiltIn": False,
                "isActive": False,
                "hasQrCode": False,
            },
        ]


class TestEventScopedReads:
    """The event-scoped reads: allocations, product views, active sales, pool cents."""

    def test_allocations_filter_by_event(self, dynamodb_table: Any) -> None:
        # The sk order puts the gadget row before the widget row; the other
        # event's allocation row shares the product but not the event.
        _seed_allocation(product_id=OTHER_PRODUCT)
        _seed_allocation()
        _seed_allocation(event_id=OTHER_EVENT_ID)
        rows = ops._event_allocations(LEDGER_PK, EVENT_ID)
        assert [row["productId"] for row in rows] == [OTHER_PRODUCT, PRODUCT]

    def test_product_views_sort_and_project(self, dynamodb_table: Any) -> None:
        _seed_catalog(products=_default_catalog_products())
        views = ops._product_views(CATALOG_ID)
        assert [view["productId"] for view in views] == [ALPHA_PRODUCT, OTHER_PRODUCT, PRODUCT]
        assert all(
            set(view) == {"productId", "productName", "description", "priceCents", "sortOrder"} for view in views
        )
        assert views[2]["productName"] == "Widget"
        assert views[2]["description"] == "A sturdy widget"
        assert views[2]["priceCents"] == PRICE_CENTS
        assert isinstance(views[2]["priceCents"], int)
        assert isinstance(views[2]["sortOrder"], int)
        assert views[0]["description"] is None  # a product without a description

    def test_missing_catalog_is_not_found(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._product_views("CATALOG#ghost-9"))
        assert error.message == "Catalog not found"

    def test_active_sales_drop_voided_and_keep_status_less(self) -> None:
        sales = [
            {"saleId": "s1", "status": "ACTIVE", "totalCents": Decimal("1000")},
            {"saleId": "s2", "status": "VOIDED", "totalCents": Decimal("50")},
            {"saleId": "s3", "totalCents": Decimal("7")},  # no status: not VOIDED, kept
        ]
        active = ops._active_sales(sales)
        assert [sale["saleId"] for sale in active] == ["s1", "s3"]
        assert ops._pool_cents(sales) == 1007
        assert isinstance(ops._pool_cents(sales), int)


class TestShowAndSellDataset:
    """The full admin dataset bundle: every read rides the seeded stack."""

    def test_happy_path_bundle(self, dynamodb_table: Any) -> None:
        _seed_dataset_stack()
        result = ops.show_and_sell_dataset(_dataset_args(), ADMIN_SUB)
        assert result["unitId"] == UNIT
        assert result["unitDisplayName"] == "Pack 158"
        assert result["unitTimezone"] == "America/Chicago"
        assert result["unitCampaignId"] == UC_ID
        assert result["campaignName"] == "Fall Festival"
        assert result["campaignYear"] == 2026
        assert isinstance(result["campaignYear"], int)
        assert result["catalogId"] == CATALOG_ID
        # Catalog products in (sortOrder, productName, productId) order.
        assert [view["productId"] for view in result["catalogProducts"]] == [ALPHA_PRODUCT, OTHER_PRODUCT, PRODUCT]
        # The payment-method summary prepends built-ins before the seeded metadata.
        assert [row["paymentMethodId"] for row in result["unitPaymentMethods"]] == [
            "BUILTIN#CASH",
            "BUILTIN#CHECK",
            "BUILTIN#OTHER",
            "cash-tender",
            "scan-pay",
            "old-scan",
            None,
        ]
        assert [row["hasQrCode"] for row in result["unitPaymentMethods"]] == [
            False,
            False,
            False,
            False,
            True,
            False,
            False,
        ]
        # The event view: the far-past window derives ENDED, no draft stored.
        event = result["event"]
        assert event["status"] == "SCHEDULED"
        assert event["effectiveStatus"] == "ENDED"
        assert event["roundingDraft"] == []
        assert event["version"] == 1
        assert isinstance(event["version"], int)
        # The one allocation of this event, its product name resolved.
        assert len(result["allocations"]) == 1
        allocation = result["allocations"][0]
        assert allocation["productId"] == PRODUCT
        assert allocation["productName"] == "Widget"
        assert allocation["remainingQty"] == 2
        assert allocation["soldQty"] == 0
        assert allocation["releasedQty"] == 0
        # Signups in sort-key order, seller names resolved from profiles.
        assert [signup["profileId"] for signup in result["signups"]] == [PROFILE_ID, OTHER_PROFILE, THIRD_PROFILE]
        assert [signup["sellerName"] for signup in result["signups"]] == ["Sam Seller", "Zeta Seller", "Alpha Seller"]
        assert [signup["actualMinutes"] for signup in result["signups"]] == [30, 10, 20]
        # Sales sorted by (saleAt, saleId); the VOIDED sale rides the view too.
        assert [sale["saleId"] for sale in result["sales"]] == ["sale-a", "sale-b"]
        assert all("pk" not in sale and "sk" not in sale for sale in result["sales"])
        assert result["sales"][0]["lineItems"][0]["subtotalCents"] == 1000
        assert isinstance(result["sales"][0]["lineItems"][0]["subtotalCents"], int)
        # Legacy rows (no payments) project one synthesized leg tendering the whole total.
        assert result["sales"][0]["payments"] == [
            {"methodCode": "CASH", "displayName": None, "otherDetails": None, "amountCents": 1000}
        ]
        # The preview: pool 1000 (the VOIDED sale excluded), three scouts, one leftover cent.
        preview = result["finalizationPreview"]
        assert preview["wholePoolCents"] == 1000
        assert preview["calculatedExpectedCashCents"] == 1000  # both sales are CASH
        assert preview["splitMethod"] == "EQUAL"
        assert preview["totalConfirmedMinutes"] == 60
        assert preview["unassignedCents"] == 1
        assert preview["expectedReturns"] == [{"productId": PRODUCT, "productName": "Widget", "expectedReturnQty": 2}]
        assert "openWeOweCount" not in preview  # the We Owe counter is retired with the obligation rows
        assert preview["canFinalize"] is False
        assert preview["blockingReasons"] == [
            "1 unassigned cent(s) remain; assign all rounding cents before finalizing"
        ]
        # Scout previews: equal 333 base shares, no rounding cents yet.
        assert [row["profileId"] for row in preview["scoutPreviews"]] == [PROFILE_ID, OTHER_PROFILE, THIRD_PROFILE]
        assert [row["baseShareCents"] for row in preview["scoutPreviews"]] == [333, 333, 333]
        assert [row["totalCreditCents"] for row in preview["scoutPreviews"]] == [333, 333, 333]
        assert [row["actualMinutes"] for row in preview["scoutPreviews"]] == [30, 10, 20]
        assert all(row["roundingCents"] == 0 for row in preview["scoutPreviews"])
        # No finalizations stored yet.
        assert result["finalizations"] == []
        assert result["selectedFinalization"] is None

    def test_rounding_draft_rides_the_event_and_the_credits(self, dynamodb_table: Any) -> None:
        _seed_dataset_stack(event_draft={OTHER_PROFILE: 1})
        result = ops.show_and_sell_dataset(_dataset_args(), ADMIN_SUB)
        assert result["event"]["roundingDraft"] == [{"profileId": OTHER_PROFILE, "cents": 1}]
        preview = result["finalizationPreview"]
        # The draft lands on scout credits: p2 picks up the extra cent.
        assert [row["totalCreditCents"] for row in preview["scoutPreviews"]] == [333, 334, 333]
        assert preview["scoutPreviews"][1]["roundingCents"] == 1
        assert preview["scoutPreviews"][0]["roundingCents"] == 0
        # The raw remainder stays visible while the complete draft clears the blocker.
        assert preview["unassignedCents"] == 1
        assert preview["canFinalize"] is True
        assert preview["blockingReasons"] == []

    def test_stale_and_over_allocated_rounding_draft_is_sanitized_in_preview(self, dynamodb_table: Any) -> None:
        _seed_dataset_stack(event_draft={"PROFILE#ghost": 1, PROFILE_ID: 2, OTHER_PROFILE: 1})
        result = ops.show_and_sell_dataset(_dataset_args(), ADMIN_SUB)
        preview = result["finalizationPreview"]
        assert sum(row["totalCreditCents"] for row in preview["scoutPreviews"]) == preview["wholePoolCents"]
        assert [row["totalCreditCents"] for row in preview["scoutPreviews"]] == [333, 334, 333]
        assert preview["unassignedCents"] == 1
        assert preview["canFinalize"] is True
        assert preview["blockingReasons"] == []

    def test_finalization_history_and_version_selection(self, dynamodb_table: Any) -> None:
        _seed_dataset_stack()
        _seed_finalization(
            version_number=2,
            cash={"calculatedExpectedCashCents": Decimal("1000"), "discrepancyCents": Decimal("-10")},
            sales_snapshot=[_sale_snapshot_entry()],
        )
        _seed_finalization(version_number=1)
        _seed_finalization(event_id=OTHER_EVENT_ID)  # another event: excluded from the scan
        result = ops.show_and_sell_dataset(_dataset_args(), ADMIN_SUB)
        assert [view["versionNumber"] for view in result["finalizations"]] == [1, 2]
        rich = result["finalizations"][1]
        assert "pk" not in rich and "sk" not in rich and "salesSnapshot" not in rich
        assert rich["cash"]["calculatedExpectedCashCents"] == 1000
        assert isinstance(rich["cash"]["calculatedExpectedCashCents"], int)
        assert rich["cash"]["discrepancyCents"] == -10
        assert rich["cash"]["manualAdjustmentCents"] == 0  # absent cash fields zero
        assert rich["returnLines"] == []
        assert result["selectedFinalization"] is None  # omitted: no selection
        selected = ops.show_and_sell_dataset(_dataset_args(finalizationVersion=2), ADMIN_SUB)
        assert selected["selectedFinalization"]["versionNumber"] == 2
        assert selected["selectedFinalization"]["saleCount"] == 1
        missing = ops.show_and_sell_dataset(_dataset_args(finalizationVersion=9), ADMIN_SUB)
        assert missing["selectedFinalization"] is None  # no such version

    def test_invalid_finalization_version(self, dynamodb_table: Any) -> None:
        _seed_dataset_stack()
        for raw in (-1, True, "2"):  # negative, bool, and string are all refused
            error = _expect_app_error(
                ErrorCode.INVALID_INPUT,
                lambda raw=raw: ops.show_and_sell_dataset(_dataset_args(finalizationVersion=raw), ADMIN_SUB),
            )
            assert error.message == "finalizationVersion must be a non-negative integer"

    def test_prior_finalization_drives_the_expected_returns(self, dynamodb_table: Any) -> None:
        _seed_dataset_stack()
        _seed_sale("sale-c", sale_at=LATER_TS, total_cents=2000, qty=2)
        _seed_finalization(
            version_number=1,
            return_lines=[{"productId": PRODUCT, "expectedReturnQty": 4, "actualReturnQty": 4, "varianceQty": 0}],
            sales_snapshot=[_sale_snapshot_entry()],
        )
        result = ops.show_and_sell_dataset(_dataset_args(), ADMIN_SUB)
        # The prior actual (4) shrinks by what sold since the snapshot:
        # current sold 1 + 2 = 3, prior sold 1, so 4 - (3 - 1) = 2.
        assert result["finalizationPreview"]["expectedReturns"] == [
            {"productId": PRODUCT, "productName": "Widget", "expectedReturnQty": 2}
        ]
        assert result["finalizations"][0]["versionNumber"] == 1
        assert result["selectedFinalization"] is None

    def test_outsider_caller_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_dataset_stack()
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.show_and_sell_dataset(_dataset_args(), OUTSIDER_SUB))
        assert error.message == "Unit not found"  # no GRANT row for the outsider

    def test_missing_event_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog(products=_default_catalog_products())
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.show_and_sell_dataset(_dataset_args(), ADMIN_SUB))
        assert error.message == "Show & Sell event not found"  # the locating pointer is gone

    def test_split_sale_projects_coerced_legs_and_counts_only_its_cash_leg(self, dynamodb_table: Any) -> None:
        """A split sale's legs project with coerced amounts; the preview counts only the CASH leg."""
        _seed_dataset_stack()
        _seed_sale(
            "sale-a",
            sale_at=SALE_TS,
            total_cents=4500,
            method_code="SPLIT",
            payments=[
                {"methodCode": "CASH", "displayName": "Cash", "otherDetails": None, "amountCents": Decimal("2000")},
                {"methodCode": "CHECK", "displayName": "Check", "otherDetails": None, "amountCents": Decimal("2500")},
            ],
        )
        result = ops.show_and_sell_dataset(_dataset_args(), ADMIN_SUB)
        sale_a = result["sales"][0]
        assert sale_a["saleId"] == "sale-a"
        assert sale_a["paymentMethodSnapshot"]["methodCode"] == "SPLIT"
        assert sale_a["payments"] == [
            {"methodCode": "CASH", "displayName": "Cash", "otherDetails": None, "amountCents": 2000},
            {"methodCode": "CHECK", "displayName": "Check", "otherDetails": None, "amountCents": 2500},
        ]
        assert all(isinstance(leg["amountCents"], int) for leg in sale_a["payments"])  # Decimal coerced
        preview = result["finalizationPreview"]
        assert preview["wholePoolCents"] == 4500
        assert preview["calculatedExpectedCashCents"] == 2000  # the CASH leg, not the $45 total
        assert preview["unassignedCents"] == 0  # 4500 splits evenly over the three scouts


class TestUnitCampaignCreditSummaries:
    """The credit-summary read: empty, seller-then-profile sorted, non-admin denied."""

    def test_empty_stack(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        assert ops.unit_campaign_credit_summaries({"unitCampaignId": UC_ID}, ADMIN_SUB) == []

    def test_sorted_by_seller_then_profile(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        # One summary row per campaign id; a missing sellerName sorts first
        # (empty string), then by profileId.
        _seed_credit_summary(seller_name=None, profile_id=THIRD_PROFILE, db_campaign_id="CAMPAIGN#camp-3")
        _seed_credit_summary(
            seller_name="Alpha Seller",
            profile_id=PROFILE_ID,
            approved=100,
            version=2,
            db_campaign_id="CAMPAIGN#camp-1",
            entries=[{"profileId": PROFILE_ID, "amountCents": Decimal("60"), "actualMinutes": Decimal("10")}],
        )
        _seed_credit_summary(
            seller_name="Zeta Seller", profile_id=OTHER_PROFILE, approved=200, db_campaign_id="CAMPAIGN#camp-2"
        )
        views = ops.unit_campaign_credit_summaries({"unitCampaignId": UC_ID}, ADMIN_SUB)
        assert [(view.get("sellerName"), view["profileId"]) for view in views] == [
            (None, THIRD_PROFILE),
            ("Alpha Seller", PROFILE_ID),
            ("Zeta Seller", OTHER_PROFILE),
        ]
        assert all("pk" not in view and "sk" not in view for view in views)
        assert views[0]["approvedAmountCents"] == 500  # the default seed
        assert views[1]["approvedAmountCents"] == 100
        assert isinstance(views[1]["approvedAmountCents"], int)
        assert views[1]["version"] == 2
        assert isinstance(views[1]["version"], int)
        assert views[1]["entries"][0]["amountCents"] == 60
        assert isinstance(views[1]["entries"][0]["actualMinutes"], int)
        assert views[1]["entries"][0]["actualMinutes"] == 10

    def test_non_admin_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.unit_campaign_credit_summaries({"unitCampaignId": UC_ID}, OUTSIDER_SUB)
        )
        assert error.message == "Unit not found"  # no GRANT row for the outsider


def _seed_draft_stack(*, event_version: int = 1, status: str = "SCHEDULED") -> None:
    """The rounding-draft stack: pool 1001 over three scouts leaves 2 unassigned cents."""
    _seed_unit_stack()
    _seed_event(version=event_version, status=status)
    _seed_signup(EVENT_ID, "s1", PROFILE_ID, actual_minutes=30)
    _seed_signup(EVENT_ID, "s2", OTHER_PROFILE, actual_minutes=10)
    _seed_signup(EVENT_ID, "s3", THIRD_PROFILE, actual_minutes=20)
    _seed_sale("sale-a", total_cents=1001)


class TestUpdateRoundingDraft:
    """The rounding-draft write: happy path, replay, version guard, locks, money guards."""

    def test_happy_path_writes_the_draft_and_the_marker(self, dynamodb_table: Any) -> None:
        _seed_draft_stack()
        result = ops.update_show_and_sell_rounding_draft(
            _draft_args(roundingAssignments=[{"profileId": OTHER_PROFILE, "cents": 1}]), ADMIN_SUB
        )
        assert result["version"] == 2
        assert result["roundingDraft"] == [{"profileId": OTHER_PROFILE, "cents": 1}]
        assert result["effectiveStatus"] == "ENDED"
        _assert_canonical_ts(result["updatedAt"])
        stored = _ledger_row(f"EVENT#{EVENT_ID}")
        assert stored is not None
        assert stored["version"] == 2
        assert stored["roundingDraftByProfileId"] == {OTHER_PROFILE: 1}
        marker = _marker("updateShowAndSellRoundingDraft", "draft-1")
        assert marker is not None
        assert marker["resultId"] == EVENT_ID

    def test_replay_returns_the_stored_view(self, dynamodb_table: Any) -> None:
        _seed_draft_stack()
        args = _draft_args(roundingAssignments=[{"profileId": OTHER_PROFILE, "cents": 1}])
        first = ops.update_show_and_sell_rounding_draft(args, ADMIN_SUB)
        replay = ops.update_show_and_sell_rounding_draft(dict(args), ADMIN_SUB)
        assert replay == first  # the stored payload, numbers aside, is the same view
        stored = _ledger_row(f"EVENT#{EVENT_ID}")
        assert stored["version"] == 2  # the replay applied nothing
        assert stored["roundingDraftByProfileId"] == {OTHER_PROFILE: 1}

    def test_stale_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_draft_stack(event_version=3)  # the event moved on since the caller read it
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_show_and_sell_rounding_draft(
                _draft_args(expectedVersion=2, roundingAssignments=[{"profileId": OTHER_PROFILE, "cents": 1}]),
                ADMIN_SUB,
            ),
        )
        assert error.message == "Show & Sell event version changed; re-read and retry"
        assert _marker("updateShowAndSellRoundingDraft", "draft-1") is None  # nothing committed

    def test_locked_events_refuse_the_draft(self, dynamodb_table: Any) -> None:
        for status in ("FINALIZED", "CANCELLED"):
            _seed_draft_stack(status=status)  # expectedVersion 1 matches, so the lock check fires
            error = _expect_app_error(
                ErrorCode.CONFLICT,
                lambda: ops.update_show_and_sell_rounding_draft(
                    _draft_args(roundingAssignments=[{"profileId": OTHER_PROFILE, "cents": 1}]), ADMIN_SUB
                ),
            )
            assert error.message == f"Cannot update the rounding draft a {status} Show & Sell event"

    def test_overdraft_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_draft_stack()  # pool 1001, three scouts: 2 unassigned cents
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.update_show_and_sell_rounding_draft(
                _draft_args(roundingAssignments=[{"profileId": PROFILE_ID, "cents": 3}]), ADMIN_SUB
            ),
        )
        assert error.message == "Rounding assignments exceed unassigned cents"

    def test_ineligible_profile_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_draft_stack()
        _seed_signup(EVENT_ID, "s9", "PROFILE#ghost", status="CANCELLED", actual_minutes=45)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.update_show_and_sell_rounding_draft(
                _draft_args(roundingAssignments=[{"profileId": "PROFILE#ghost", "cents": 1}]), ADMIN_SUB
            ),
        )
        assert error.message == "Rounding assignment profile PROFILE#ghost is not an eligible scout"
