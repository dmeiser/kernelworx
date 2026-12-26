from __future__ import annotations

import base64
import copy
import json
import re
import time
import uuid
from typing import Any, Callable, Dict, List, Mapping, NoReturn, Optional, Sequence, Tuple

from . import inventory_models
from .dynamodb import batch_get_chunked, tables
from .errors import AppError, ErrorCode
from .mutations import wire_key, wire_value
from .pagination import (
    _call_with_retry,
    decode_page_cursor,
    encode_page_cursor,
    paginate_page,
    parse_page_cursor,
    parse_page_limit,
    query_all_items,
)
from .show_and_sell_models import (
    CREDIT_SK_PREFIX,
    FINALIZATION_SK_PREFIX,
    SHOW_AND_SELL_PK_PREFIX,
    SPLIT_METHOD_EQUAL,
    SPLIT_METHOD_TIME_WORKED,
    query_partition_prefix_rows,
    query_partition_prefix_rows_page,
    show_and_sell_pk,
)
from .show_and_sell_sale_models import (
    BUYER_EMAIL_ATTRIBUTE,
    BUYER_NAME_ATTRIBUTE,
    BUYER_PHONE_ATTRIBUTE,
    ENTERED_BY_ATTRIBUTE,
    LINE_ITEMS_ATTRIBUTE,
    MAX_MONEY_CENTS,
    MAX_SALE_REASON_LENGTH,
    PAYMENT_SNAPSHOT_ATTRIBUTE,
    REVISION_ATTRIBUTE,
    SALE_AT_ATTRIBUTE,
    SALE_ID_ATTRIBUTE,
    SALE_STATUS_ACTIVE,
    normalize_money_cents,
    normalize_sale_key_id,
    sale_line_payload,
)
from .unit_campaign_models import SCOUT_CAMPAIGN_PK_PREFIX, UNIT_CAMPAIGN_PK_PREFIX
from .unit_models import (
    MAX_CAMPAIGN_ID_LENGTH,
    MAX_ID_LENGTH,
    invalid_input,
    normalize_enum,
    normalize_optional_text,
    normalize_required_text,
)

FINALIZATION_ENTITY_TYPE = "ShowAndSellFinalization"
RETURN_LINE_ENTITY_TYPE = "ShowAndSellFinalizationReturnLine"
SALE_SNAPSHOT_ENTITY_TYPE = "FinalizationSaleSnapshot"
WORK_SNAPSHOT_ENTITY_TYPE = "FinalizationWorkSnapshot"
CREDIT_ENTITY_TYPE = "ScoutSalesAllocation"
TOTAL_ENTITY_TYPE = "ScoutCampaignShowAndSellTotal"

FINALIZATION_STATUS_APPROVED = "APPROVED"
FINALIZATION_STATUS_SUSPENDED = "SUSPENDED"
FINALIZATION_STATUS_SUPERSEDED = "SUPERSEDED"
FINALIZATION_STATUSES: frozenset[str] = frozenset(
    {FINALIZATION_STATUS_APPROVED, FINALIZATION_STATUS_SUSPENDED, FINALIZATION_STATUS_SUPERSEDED}
)

ALLOCATION_STATUS_APPROVED = FINALIZATION_STATUS_APPROVED
ALLOCATION_STATUS_SUSPENDED = FINALIZATION_STATUS_SUSPENDED
ALLOCATION_STATUS_SUPERSEDED = FINALIZATION_STATUS_SUPERSEDED
ALLOCATION_STATUSES: frozenset[str] = FINALIZATION_STATUSES


RETURN_SK_MARKER = "#RETURN#"
SALE_SNAPSHOT_SK_MARKER = "#SALE#"
WORK_SNAPSHOT_SK_MARKER = "#WORK#"

SHOW_AND_SELL_TOTAL_SK = "SHOW_AND_SELL_TOTAL"


FINALIZATION_ID_ATTRIBUTE = "finalizationId"
ALLOCATION_ID_ATTRIBUTE = "allocationId"
VERSION_NUMBER_ATTRIBUTE = "versionNumber"
WHOLE_POOL_CENTS_ATTRIBUTE = "wholePoolCents"
SPLIT_METHOD_ATTRIBUTE = "splitMethod"
RETURN_LINES_ATTRIBUTE = "returnLines"
CASH_ATTRIBUTE = "cash"
PREVIOUS_FINALIZATION_ID_ATTRIBUTE = "previousFinalizationId"
APPROVED_BY_ATTRIBUTE = "approvedByAccountId"
APPROVED_AT_ATTRIBUTE = "approvedAt"
SUSPENDED_BY_ATTRIBUTE = "suspendedByAccountId"
SUSPENDED_AT_ATTRIBUTE = "suspendedAt"
SUSPENSION_REASON_ATTRIBUTE = "suspensionReason"
SOURCE_EVENT_VERSION_ATTRIBUTE = "sourceEventVersion"
WARNINGS_ATTRIBUTE = "warnings"

PRODUCT_ID_ATTRIBUTE = "productId"
ALLOCATED_QTY_ATTRIBUTE = "allocatedQty"
EXPECTED_QTY_ATTRIBUTE = "expectedQty"
ACTUAL_QTY_ATTRIBUTE = "actualQty"
VARIANCE_QTY_ATTRIBUTE = "varianceQty"
NET_STOCK_EFFECT_QTY_ATTRIBUTE = "netStockEffectQty"
RECONCILIATION_MOVEMENT_ID_ATTRIBUTE = "reconciliationMovementId"
REASON_ATTRIBUTE = "reason"
TOTAL_CENTS_ATTRIBUTE = "totalCents"

CALCULATED_EXPECTED_CENTS_ATTRIBUTE = "calculatedExpectedCents"
MANUAL_ADJUSTMENT_CENTS_ATTRIBUTE = "manualAdjustmentCents"
MANUAL_ADJUSTMENT_REASON_ATTRIBUTE = "manualAdjustmentReason"
ADJUSTED_EXPECTED_CENTS_ATTRIBUTE = "adjustedExpectedCents"
ACTUAL_CASH_CENTS_ATTRIBUTE = "actualCashCents"
DISCREPANCY_CENTS_ATTRIBUTE = "discrepancyCents"
DISCREPANCY_EXPLANATION_ATTRIBUTE = "discrepancyExplanation"

SLOT_ID_ATTRIBUTE = "slotId"
PROFILE_ID_ATTRIBUTE = "profileId"
CAMPAIGN_ID_ATTRIBUTE = "campaignId"
UNIT_CAMPAIGN_ID_ATTRIBUTE = "unitCampaignId"
SHOW_AND_SELL_ID_ATTRIBUTE = "showAndSellId"
ACTUAL_MINUTES_ATTRIBUTE = "actualMinutes"
SOURCE_SIGNUP_VERSION_ATTRIBUTE = "sourceSignupVersion"

BASE_AMOUNT_CENTS_ATTRIBUTE = "baseAmountCents"
ROUNDING_CREDIT_CENTS_ATTRIBUTE = "roundingCreditCents"
AMOUNT_CENTS_ATTRIBUTE = "amountCents"
STATUS_ATTRIBUTE = "status"
CREATED_AT_ATTRIBUTE = "createdAt"
UPDATED_AT_ATTRIBUTE = "updatedAt"
VERSION_ATTRIBUTE = "version"
APPROVED_AMOUNT_CENTS_ATTRIBUTE = "approvedAmountCents"


FINALIZATION_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        FINALIZATION_ID_ATTRIBUTE,
        SHOW_AND_SELL_ID_ATTRIBUTE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE,
        VERSION_NUMBER_ATTRIBUTE,
        STATUS_ATTRIBUTE,
        WHOLE_POOL_CENTS_ATTRIBUTE,
        SPLIT_METHOD_ATTRIBUTE,
        CASH_ATTRIBUTE,
        PREVIOUS_FINALIZATION_ID_ATTRIBUTE,
        APPROVED_BY_ATTRIBUTE,
        APPROVED_AT_ATTRIBUTE,
        SUSPENDED_BY_ATTRIBUTE,
        SUSPENDED_AT_ATTRIBUTE,
        SUSPENSION_REASON_ATTRIBUTE,
        SOURCE_EVENT_VERSION_ATTRIBUTE,
        WARNINGS_ATTRIBUTE,
    }
)

RETURN_LINE_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        FINALIZATION_ID_ATTRIBUTE,
        PRODUCT_ID_ATTRIBUTE,
        ALLOCATED_QTY_ATTRIBUTE,
        EXPECTED_QTY_ATTRIBUTE,
        ACTUAL_QTY_ATTRIBUTE,
        VARIANCE_QTY_ATTRIBUTE,
        NET_STOCK_EFFECT_QTY_ATTRIBUTE,
        RECONCILIATION_MOVEMENT_ID_ATTRIBUTE,
        REASON_ATTRIBUTE,
    }
)

SALE_SNAPSHOT_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        FINALIZATION_ID_ATTRIBUTE,
        SALE_ID_ATTRIBUTE,
        SALE_AT_ATTRIBUTE,
        BUYER_NAME_ATTRIBUTE,
        BUYER_PHONE_ATTRIBUTE,
        BUYER_EMAIL_ATTRIBUTE,
        ENTERED_BY_ATTRIBUTE,
        LINE_ITEMS_ATTRIBUTE,
        TOTAL_CENTS_ATTRIBUTE,
        PAYMENT_SNAPSHOT_ATTRIBUTE,
        REVISION_ATTRIBUTE,
    }
)

WORK_SNAPSHOT_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        FINALIZATION_ID_ATTRIBUTE,
        SLOT_ID_ATTRIBUTE,
        PROFILE_ID_ATTRIBUTE,
        CAMPAIGN_ID_ATTRIBUTE,
        ACTUAL_MINUTES_ATTRIBUTE,
        SOURCE_SIGNUP_VERSION_ATTRIBUTE,
    }
)

CREDIT_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        ALLOCATION_ID_ATTRIBUTE,
        FINALIZATION_ID_ATTRIBUTE,
        SHOW_AND_SELL_ID_ATTRIBUTE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE,
        CAMPAIGN_ID_ATTRIBUTE,
        PROFILE_ID_ATTRIBUTE,
        ACTUAL_MINUTES_ATTRIBUTE,
        BASE_AMOUNT_CENTS_ATTRIBUTE,
        ROUNDING_CREDIT_CENTS_ATTRIBUTE,
        AMOUNT_CENTS_ATTRIBUTE,
        STATUS_ATTRIBUTE,
        CREATED_AT_ATTRIBUTE,
        UPDATED_AT_ATTRIBUTE,
    }
)

TOTAL_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        "entityType",
        CAMPAIGN_ID_ATTRIBUTE,
        PROFILE_ID_ATTRIBUTE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE,
        APPROVED_AMOUNT_CENTS_ATTRIBUTE,
        VERSION_ATTRIBUTE,
        UPDATED_AT_ATTRIBUTE,
    }
)

CASH_MAP_KEYS: frozenset[str] = frozenset(
    {
        CALCULATED_EXPECTED_CENTS_ATTRIBUTE,
        MANUAL_ADJUSTMENT_CENTS_ATTRIBUTE,
        MANUAL_ADJUSTMENT_REASON_ATTRIBUTE,
        ADJUSTED_EXPECTED_CENTS_ATTRIBUTE,
        ACTUAL_CASH_CENTS_ATTRIBUTE,
        DISCREPANCY_CENTS_ATTRIBUTE,
        DISCREPANCY_EXPLANATION_ATTRIBUTE,
    }
)


CASH_ADJUSTMENT_REASON_REQUIRED = "CASH_ADJUSTMENT_REASON_REQUIRED"
CASH_DISCREPANCY_EXPLANATION_REQUIRED = "CASH_DISCREPANCY_EXPLANATION_REQUIRED"
CASH_REASON_WITHOUT_ADJUSTMENT = "CASH_REASON_WITHOUT_ADJUSTMENT"
CASH_EXPLANATION_WITHOUT_DISCREPANCY = "CASH_EXPLANATION_WITHOUT_DISCREPANCY"
ADJUSTED_EXPECTED_NEGATIVE = "ADJUSTED_EXPECTED_NEGATIVE"
CASH_ARITHMETIC_BROKEN = "CASH_ARITHMETIC_BROKEN"
RETURN_VARIANCE_UNADJUSTED = "RETURN_VARIANCE_UNADJUSTED"
STOCK_ADJUSTMENT_WITHOUT_VARIANCE = "STOCK_ADJUSTMENT_WITHOUT_VARIANCE"
SNAPSHOT_INPUT_INCOMPLETE = "SNAPSHOT_INPUT_INCOMPLETE"
VERSION_NUMBER_INVALID = "VERSION_NUMBER_INVALID"
DUPLICATE_ROUNDING_PARTICIPANT = "DUPLICATE_ROUNDING_PARTICIPANT"
ROUNDING_PARTICIPANT_INELIGIBLE = "ROUNDING_PARTICIPANT_INELIGIBLE"
ROUNDING_OVERSUM = "ROUNDING_OVERSUM"
CREDIT_POOL_MISMATCH = "CREDIT_POOL_MISMATCH"
TIME_WORKED_MINUTES_REQUIRED = "TIME_WORKED_MINUTES_REQUIRED"
TOTAL_NOT_FOUND = "TOTAL_NOT_FOUND"
TOTAL_SCOPE_MISMATCH = "TOTAL_SCOPE_MISMATCH"
TOTAL_CREDIT_UNDERFLOW = "TOTAL_CREDIT_UNDERFLOW"
DETAIL_TOTAL_MISMATCH = "DETAIL_TOTAL_MISMATCH"
FINALIZATION_STATE_INVALID = "FINALIZATION_STATE_INVALID"


def _refuse(code: str, message: str, **details: Any) -> NoReturn:
    raise AppError(ErrorCode.CONFLICT, message, details={"subcode": code, **details})


def new_finalization_id() -> str:
    return str(uuid.uuid4())


def new_allocation_id() -> str:
    return str(uuid.uuid4())


def normalize_finalization_id(value: Any, field: str = FINALIZATION_ID_ATTRIBUTE) -> str:
    text = normalize_required_text(value, field, MAX_ID_LENGTH)
    if "#" in text:
        raise invalid_input(field, "must not contain #")
    return text


def normalize_finalization_status(value: Any, field: str = STATUS_ATTRIBUTE) -> str:
    return normalize_enum(value, field, FINALIZATION_STATUSES)


def normalize_allocation_status(value: Any, field: str = STATUS_ATTRIBUTE) -> str:
    return normalize_enum(value, field, ALLOCATION_STATUSES)


def normalize_split_method(value: Any, field: str = SPLIT_METHOD_ATTRIBUTE) -> str:
    return normalize_enum(value, field, frozenset({SPLIT_METHOD_EQUAL, SPLIT_METHOD_TIME_WORKED}))


def normalize_version_number(value: Any, field: str = VERSION_NUMBER_ATTRIBUTE) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        _refuse(
            VERSION_NUMBER_INVALID,
            f"{field} must be a positive integer counting this event's approvals",
            field=field,
        )
    return value


def normalize_signed_cents(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise invalid_input(field, "must be an integer number of cents")
    if value > MAX_MONEY_CENTS or value < -MAX_MONEY_CENTS:
        raise invalid_input(field, f"must be between {-MAX_MONEY_CENTS} and {MAX_MONEY_CENTS} cents")
    return value


def finalization_sk(finalization_id: str) -> str:
    return f"{FINALIZATION_SK_PREFIX}#{normalize_finalization_id(finalization_id)}"


def finalization_key(show_and_sell_id: str, finalization_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": finalization_sk(finalization_id)}


def return_line_sk(finalization_id: str, product_id: str) -> str:
    return (
        f"{finalization_sk(finalization_id)}{RETURN_SK_MARKER}{normalize_sale_key_id(product_id, PRODUCT_ID_ATTRIBUTE)}"
    )


def return_line_key(show_and_sell_id: str, finalization_id: str, product_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": return_line_sk(finalization_id, product_id)}


def sale_snapshot_sk(finalization_id: str, sale_id: str) -> str:
    return f"{finalization_sk(finalization_id)}{SALE_SNAPSHOT_SK_MARKER}{normalize_sale_key_id(sale_id, SALE_ID_ATTRIBUTE)}"


def sale_snapshot_key(show_and_sell_id: str, finalization_id: str, sale_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": sale_snapshot_sk(finalization_id, sale_id)}


def work_snapshot_sk(finalization_id: str, slot_id: str, profile_id: str) -> str:
    slot = normalize_sale_key_id(slot_id, SLOT_ID_ATTRIBUTE)
    profile = normalize_required_text(profile_id, PROFILE_ID_ATTRIBUTE, MAX_ID_LENGTH)
    return f"{finalization_sk(finalization_id)}{WORK_SNAPSHOT_SK_MARKER}{slot}#{profile}"


def work_snapshot_key(show_and_sell_id: str, finalization_id: str, slot_id: str, profile_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": work_snapshot_sk(finalization_id, slot_id, profile_id)}


def credit_sk(finalization_id: str, profile_id: str) -> str:
    profile = normalize_required_text(profile_id, PROFILE_ID_ATTRIBUTE, MAX_ID_LENGTH)
    return f"{CREDIT_SK_PREFIX}#{normalize_finalization_id(finalization_id)}#{profile}"


def credit_key(show_and_sell_id: str, finalization_id: str, profile_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": credit_sk(finalization_id, profile_id)}


def total_key(unit_campaign_id: str, campaign_id: str) -> Dict[str, str]:
    unit = normalize_sale_key_id(unit_campaign_id, UNIT_CAMPAIGN_ID_ATTRIBUTE)
    campaign = normalize_sale_key_id(campaign_id, CAMPAIGN_ID_ATTRIBUTE, MAX_CAMPAIGN_ID_LENGTH)
    return {
        "pk": f"{UNIT_CAMPAIGN_PK_PREFIX}#{unit}#{SCOUT_CAMPAIGN_PK_PREFIX}#{campaign}",
        "sk": SHOW_AND_SELL_TOTAL_SK,
    }


def cash_reconciliation(
    *,
    calculated_expected_cents: Any,
    manual_adjustment_cents: Any = 0,
    manual_adjustment_reason: Any = None,
    actual_cash_cents: Any,
    discrepancy_explanation: Any = None,
) -> Dict[str, Any]:
    calculated = normalize_money_cents(calculated_expected_cents, CALCULATED_EXPECTED_CENTS_ATTRIBUTE)
    adjustment = normalize_signed_cents(manual_adjustment_cents, MANUAL_ADJUSTMENT_CENTS_ATTRIBUTE)
    actual = normalize_money_cents(actual_cash_cents, ACTUAL_CASH_CENTS_ATTRIBUTE)
    adjusted = calculated + adjustment
    if adjusted < 0:
        _refuse(
            ADJUSTED_EXPECTED_NEGATIVE,
            "the expected-cash adjustment cannot take adjusted expected cash below zero",
            calculatedExpectedCents=calculated,
            manualAdjustmentCents=adjustment,
        )
    discrepancy = actual - adjusted
    reason = normalize_optional_text(
        manual_adjustment_reason, MANUAL_ADJUSTMENT_REASON_ATTRIBUTE, MAX_SALE_REASON_LENGTH
    )
    explanation = normalize_optional_text(
        discrepancy_explanation, DISCREPANCY_EXPLANATION_ATTRIBUTE, MAX_SALE_REASON_LENGTH
    )
    if adjustment != 0 and reason is None:
        _refuse(CASH_ADJUSTMENT_REASON_REQUIRED, "a nonzero expected-cash adjustment must carry its reason")
    if adjustment == 0 and reason is not None:
        _refuse(CASH_REASON_WITHOUT_ADJUSTMENT, "an expected-cash reason requires a nonzero adjustment")
    if discrepancy != 0 and explanation is None:
        _refuse(
            CASH_DISCREPANCY_EXPLANATION_REQUIRED,
            "a nonzero cash discrepancy must carry an explanation before approval",
            discrepancyCents=discrepancy,
        )
    if discrepancy == 0 and explanation is not None:
        _refuse(CASH_EXPLANATION_WITHOUT_DISCREPANCY, "a cash explanation requires a nonzero discrepancy")
    return {
        CALCULATED_EXPECTED_CENTS_ATTRIBUTE: calculated,
        MANUAL_ADJUSTMENT_CENTS_ATTRIBUTE: adjustment,
        MANUAL_ADJUSTMENT_REASON_ATTRIBUTE: reason,
        ADJUSTED_EXPECTED_CENTS_ATTRIBUTE: adjusted,
        ACTUAL_CASH_CENTS_ATTRIBUTE: actual,
        DISCREPANCY_CENTS_ATTRIBUTE: discrepancy,
        DISCREPANCY_EXPLANATION_ATTRIBUTE: explanation,
    }


def validate_cash_reconciliation(cash: Mapping[str, Any]) -> Dict[str, Any]:
    if set(cash) != set(CASH_MAP_KEYS):
        raise invalid_input(CASH_ATTRIBUTE, f"must carry exactly {', '.join(sorted(CASH_MAP_KEYS))}")
    recomputed = cash_reconciliation(
        calculated_expected_cents=cash[CALCULATED_EXPECTED_CENTS_ATTRIBUTE],
        manual_adjustment_cents=cash[MANUAL_ADJUSTMENT_CENTS_ATTRIBUTE],
        manual_adjustment_reason=cash[MANUAL_ADJUSTMENT_REASON_ATTRIBUTE],
        actual_cash_cents=cash[ACTUAL_CASH_CENTS_ATTRIBUTE],
        discrepancy_explanation=cash[DISCREPANCY_EXPLANATION_ATTRIBUTE],
    )
    if recomputed != dict(cash):
        _refuse(
            CASH_ARITHMETIC_BROKEN,
            "the stored cash record's adjusted and discrepancy values do not follow from its inputs",
        )
    return dict(cash)


def expected_return_qty(allocated_qty: Any, sold_qty: Any) -> int:
    allocated = inventory_models.normalize_quantity(allocated_qty, ALLOCATED_QTY_ATTRIBUTE)
    sold = inventory_models.normalize_quantity(sold_qty, EXPECTED_QTY_ATTRIBUTE)
    if sold > allocated:
        _refuse(
            "SOLD_ABOVE_ALLOCATED",
            "recorded sales exceed the event's allocation; correct the sale before finalizing",
            allocatedQty=allocated,
            soldQty=sold,
        )
    return allocated - sold


def _validate_stock_adjustment_link(
    *,
    product_id: Any,
    variance: int,
    prior_variance: int,
    informational_variance: bool,
    movement_id: Optional[str],
    line_reason: Optional[str],
) -> None:
    varied = variance != 0 or prior_variance != 0
    if not informational_variance and movement_id is None and varied:
        _refuse(
            RETURN_VARIANCE_UNADJUSTED,
            "a return variance changes stock only through a linked stock-only adjustment with a reason",
            productId=product_id,
            varianceQty=variance,
        )
    if (movement_id is not None or line_reason is not None) and not varied:
        _refuse(
            STOCK_ADJUSTMENT_WITHOUT_VARIANCE,
            "a stock-only adjustment requires a nonzero return variance",
            productId=product_id,
        )
    if movement_id is not None and line_reason is None:
        raise invalid_input(REASON_ATTRIBUTE, "is required with a stock-only adjustment")


def build_return_line_row(
    *,
    show_and_sell_id: str,
    finalization_id: str,
    product_id: Any,
    allocated_qty: Any,
    expected_qty: Any,
    actual_qty: Any,
    reconciliation_movement_id: Any = None,
    reason: Any = None,
    informational_variance: bool = False,
    prior_variance_qty: Any = 0,
) -> Dict[str, Any]:
    allocated = inventory_models.normalize_quantity(allocated_qty, ALLOCATED_QTY_ATTRIBUTE)
    expected = inventory_models.normalize_quantity(expected_qty, EXPECTED_QTY_ATTRIBUTE)
    actual = inventory_models.normalize_quantity(actual_qty, ACTUAL_QTY_ATTRIBUTE)
    variance = actual - expected
    net_stock_effect = actual - allocated
    movement_id = normalize_optional_text(
        reconciliation_movement_id, RECONCILIATION_MOVEMENT_ID_ATTRIBUTE, MAX_ID_LENGTH
    )
    line_reason = normalize_optional_text(reason, REASON_ATTRIBUTE, MAX_SALE_REASON_LENGTH)
    _validate_stock_adjustment_link(
        product_id=product_id,
        variance=variance,
        prior_variance=int(prior_variance_qty),
        informational_variance=informational_variance,
        movement_id=movement_id,
        line_reason=line_reason,
    )
    return {
        "pk": show_and_sell_pk(show_and_sell_id),
        "sk": return_line_sk(finalization_id, product_id),
        "entityType": RETURN_LINE_ENTITY_TYPE,
        FINALIZATION_ID_ATTRIBUTE: normalize_finalization_id(finalization_id),
        PRODUCT_ID_ATTRIBUTE: normalize_sale_key_id(product_id, PRODUCT_ID_ATTRIBUTE),
        ALLOCATED_QTY_ATTRIBUTE: allocated,
        EXPECTED_QTY_ATTRIBUTE: expected,
        ACTUAL_QTY_ATTRIBUTE: actual,
        VARIANCE_QTY_ATTRIBUTE: variance,
        NET_STOCK_EFFECT_QTY_ATTRIBUTE: net_stock_effect,
        RECONCILIATION_MOVEMENT_ID_ATTRIBUTE: movement_id,
        REASON_ATTRIBUTE: line_reason,
    }


_LINE_SNAPSHOT_FIELDS: Tuple[str, ...] = (
    "lineItemId",
    "productId",
    "productNameSnapshot",
    "unitPriceCentsSnapshot",
    "immediateQty",
    "weOweQty",
    "subtotalCents",
)


def _require_snapshot_sale_shape(sale: Mapping[str, Any]) -> None:
    missing = [
        name
        for name in (
            SALE_ID_ATTRIBUTE,
            SALE_AT_ATTRIBUTE,
            ENTERED_BY_ATTRIBUTE,
            LINE_ITEMS_ATTRIBUTE,
            TOTAL_CENTS_ATTRIBUTE,
            PAYMENT_SNAPSHOT_ATTRIBUTE,
            REVISION_ATTRIBUTE,
            STATUS_ATTRIBUTE,
        )
        if name not in sale
    ]
    if missing:
        _refuse(
            SNAPSHOT_INPUT_INCOMPLETE,
            "a sale snapshot requires the complete stored sale, not a projection of it",
            missing=missing,
        )
    if sale[STATUS_ATTRIBUTE] != SALE_STATUS_ACTIVE:
        _refuse(
            SNAPSHOT_INPUT_INCOMPLETE,
            "only an ACTIVE sale enters a finalization's inputs; a voided sale is not part of the pool",
            saleId=sale[SALE_ID_ATTRIBUTE],
            status=sale[STATUS_ATTRIBUTE],
        )
    snapshot = sale[PAYMENT_SNAPSHOT_ATTRIBUTE]
    snapshot_missing = [
        name
        for name in ("methodCode", "displayName")
        if not isinstance(snapshot, Mapping) or not str(snapshot.get(name) or "").strip()
    ]
    if snapshot_missing:
        _refuse(
            SNAPSHOT_INPUT_INCOMPLETE,
            "the payment snapshot must carry its methodCode and displayName; a later rename never reaches this version",
            saleId=sale[SALE_ID_ATTRIBUTE],
            missing=snapshot_missing,
        )


def _validated_snapshot_line_items(sale: Mapping[str, Any]) -> List[Any]:
    line_items = sale[LINE_ITEMS_ATTRIBUTE]
    if not isinstance(line_items, list):
        _refuse(
            SNAPSHOT_INPUT_INCOMPLETE,
            "a sale snapshot's line items must be the stored list",
            saleId=sale[SALE_ID_ATTRIBUTE],
        )
    for index, line in enumerate(line_items):
        line_missing = [name for name in _LINE_SNAPSHOT_FIELDS if name not in line]
        if line_missing:
            _refuse(
                SNAPSHOT_INPUT_INCOMPLETE,
                "every snapshot line must carry its complete stored line",
                saleId=sale[SALE_ID_ATTRIBUTE],
                lineIndex=index,
                missing=line_missing,
            )
    subtotal_sum = sum(int(line["subtotalCents"]) for line in line_items)
    if subtotal_sum != int(sale[TOTAL_CENTS_ATTRIBUTE]):
        _refuse(
            SNAPSHOT_INPUT_INCOMPLETE,
            "the snapshot's line subtotals do not sum to its sale total",
            saleId=sale[SALE_ID_ATTRIBUTE],
            subtotalSum=subtotal_sum,
            totalCents=sale[TOTAL_CENTS_ATTRIBUTE],
        )
    return line_items


def build_sale_snapshot_row(finalization_id: str, sale: Mapping[str, Any], *, show_and_sell_id: str) -> Dict[str, Any]:
    fid = normalize_finalization_id(finalization_id)
    _require_snapshot_sale_shape(sale)
    line_items = _validated_snapshot_line_items(sale)
    row: Dict[str, Any] = {
        "pk": show_and_sell_pk(show_and_sell_id),
        "sk": sale_snapshot_sk(fid, str(sale[SALE_ID_ATTRIBUTE])),
        "entityType": SALE_SNAPSHOT_ENTITY_TYPE,
        FINALIZATION_ID_ATTRIBUTE: fid,
        SALE_ID_ATTRIBUTE: sale[SALE_ID_ATTRIBUTE],
        SALE_AT_ATTRIBUTE: sale[SALE_AT_ATTRIBUTE],
        BUYER_NAME_ATTRIBUTE: sale.get(BUYER_NAME_ATTRIBUTE),
        BUYER_PHONE_ATTRIBUTE: sale.get(BUYER_PHONE_ATTRIBUTE),
        BUYER_EMAIL_ATTRIBUTE: sale.get(BUYER_EMAIL_ATTRIBUTE),
        ENTERED_BY_ATTRIBUTE: sale.get(ENTERED_BY_ATTRIBUTE),
        LINE_ITEMS_ATTRIBUTE: copy.deepcopy(line_items),
        TOTAL_CENTS_ATTRIBUTE: sale[TOTAL_CENTS_ATTRIBUTE],
        PAYMENT_SNAPSHOT_ATTRIBUTE: copy.deepcopy(sale[PAYMENT_SNAPSHOT_ATTRIBUTE]),
        REVISION_ATTRIBUTE: sale[REVISION_ATTRIBUTE],
    }
    return row


def build_work_snapshot_row(
    *,
    finalization_id: str,
    show_and_sell_id: str,
    slot_id: Any,
    profile_id: Any,
    campaign_id: Any,
    actual_minutes: Any,
    source_signup_version: Any,
) -> Dict[str, Any]:
    fid = normalize_finalization_id(finalization_id)
    minutes = inventory_models.normalize_quantity(actual_minutes, ACTUAL_MINUTES_ATTRIBUTE, minimum=1)
    version = inventory_models.normalize_quantity(source_signup_version, SOURCE_SIGNUP_VERSION_ATTRIBUTE, minimum=1)
    return {
        "pk": show_and_sell_pk(show_and_sell_id),
        "sk": work_snapshot_sk(fid, str(slot_id), str(profile_id)),
        "entityType": WORK_SNAPSHOT_ENTITY_TYPE,
        FINALIZATION_ID_ATTRIBUTE: fid,
        SLOT_ID_ATTRIBUTE: normalize_sale_key_id(slot_id, SLOT_ID_ATTRIBUTE),
        PROFILE_ID_ATTRIBUTE: normalize_required_text(profile_id, PROFILE_ID_ATTRIBUTE, MAX_ID_LENGTH),
        CAMPAIGN_ID_ATTRIBUTE: normalize_sale_key_id(campaign_id, CAMPAIGN_ID_ATTRIBUTE, MAX_CAMPAIGN_ID_LENGTH),
        ACTUAL_MINUTES_ATTRIBUTE: minutes,
        SOURCE_SIGNUP_VERSION_ATTRIBUTE: version,
    }


def build_finalization_row(
    *,
    show_and_sell_id: str,
    unit_campaign_id: str,
    finalization_id: str,
    version_number: Any,
    whole_pool_cents: Any,
    split_method: str,
    cash: Mapping[str, Any],
    previous_finalization_id: Any = None,
    approved_by_account_id: Any,
    approved_at: Any,
    source_event_version: Any,
    warnings: Sequence[Mapping[str, Any]] = (),
) -> Dict[str, Any]:
    fid = normalize_finalization_id(finalization_id)
    previous = normalize_optional_text(previous_finalization_id, PREVIOUS_FINALIZATION_ID_ATTRIBUTE, MAX_ID_LENGTH)
    if previous is not None:
        normalize_finalization_id(previous, PREVIOUS_FINALIZATION_ID_ATTRIBUTE)
    row: Dict[str, Any] = {
        "pk": show_and_sell_pk(show_and_sell_id),
        "sk": finalization_sk(fid),
        "entityType": FINALIZATION_ENTITY_TYPE,
        FINALIZATION_ID_ATTRIBUTE: fid,
        SHOW_AND_SELL_ID_ATTRIBUTE: show_and_sell_id,
        UNIT_CAMPAIGN_ID_ATTRIBUTE: unit_campaign_id,
        VERSION_NUMBER_ATTRIBUTE: normalize_version_number(version_number),
        STATUS_ATTRIBUTE: FINALIZATION_STATUS_APPROVED,
        WHOLE_POOL_CENTS_ATTRIBUTE: normalize_money_cents(whole_pool_cents, WHOLE_POOL_CENTS_ATTRIBUTE),
        SPLIT_METHOD_ATTRIBUTE: normalize_split_method(split_method),
        CASH_ATTRIBUTE: validate_cash_reconciliation(cash),
        PREVIOUS_FINALIZATION_ID_ATTRIBUTE: previous,
        APPROVED_BY_ATTRIBUTE: approved_by_account_id,
        APPROVED_AT_ATTRIBUTE: approved_at,
        SUSPENDED_BY_ATTRIBUTE: None,
        SUSPENDED_AT_ATTRIBUTE: None,
        SUSPENSION_REASON_ATTRIBUTE: None,
        SOURCE_EVENT_VERSION_ATTRIBUTE: inventory_models.normalize_quantity(
            source_event_version, SOURCE_EVENT_VERSION_ATTRIBUTE, minimum=1
        ),
        WARNINGS_ATTRIBUTE: [dict(warning) for warning in warnings],
    }
    _require_row_shape(row, FINALIZATION_ROW_ATTRIBUTES)
    return row


def mark_finalization_suspended(
    row: Mapping[str, Any],
    *,
    suspended_by_account_id: Any,
    suspended_at: Any,
    suspension_reason: Any,
) -> Dict[str, Any]:
    current = normalize_finalization_status(row[STATUS_ATTRIBUTE])
    if current != FINALIZATION_STATUS_APPROVED:
        _refuse(
            FINALIZATION_STATE_INVALID,
            "only an APPROVED finalization can be suspended",
            finalizationId=row[FINALIZATION_ID_ATTRIBUTE],
            status=current,
        )
    reason = normalize_required_text(suspension_reason, SUSPENSION_REASON_ATTRIBUTE, MAX_SALE_REASON_LENGTH)
    updated = dict(row)
    updated[STATUS_ATTRIBUTE] = FINALIZATION_STATUS_SUSPENDED
    updated[SUSPENDED_BY_ATTRIBUTE] = suspended_by_account_id
    updated[SUSPENDED_AT_ATTRIBUTE] = suspended_at
    updated[SUSPENSION_REASON_ATTRIBUTE] = reason
    _require_row_shape(updated, FINALIZATION_ROW_ATTRIBUTES)
    return updated


def mark_finalization_superseded(row: Mapping[str, Any]) -> Dict[str, Any]:
    current = normalize_finalization_status(row[STATUS_ATTRIBUTE])
    if current != FINALIZATION_STATUS_SUSPENDED:
        _refuse(
            FINALIZATION_STATE_INVALID,
            "only a SUSPENDED finalization is superseded; a reopened event's version is suspended before the new approval retires it",
            finalizationId=row[FINALIZATION_ID_ATTRIBUTE],
            status=current,
        )
    updated = dict(row)
    updated[STATUS_ATTRIBUTE] = FINALIZATION_STATUS_SUPERSEDED
    _require_row_shape(updated, FINALIZATION_ROW_ATTRIBUTES)
    return updated


def _status_transition_action(
    key: Mapping[str, str],
    *,
    from_status: str,
    to_status: str,
    sets: Mapping[str, Any],
) -> Tuple[str, Dict[str, Any]]:
    names: Dict[str, str] = {"#status": STATUS_ATTRIBUTE}
    values: Dict[str, Any] = {":fromStatus": from_status, ":toStatus": to_status}
    set_parts = ["#status = :toStatus"]
    for attribute, value in sets.items():
        names[f"#{attribute}"] = attribute
        values[f":{attribute}"] = value
        set_parts.append(f"#{attribute} = :{attribute}")
    return (
        "Update",
        {
            "TableName": tables.show_and_sells.table_name,
            "Key": wire_key(dict(key)),
            "UpdateExpression": "SET " + ", ".join(set_parts),
            "ConditionExpression": "#status = :fromStatus",
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": {name: wire_value(value) for name, value in values.items()},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def suspend_finalization_action(
    *,
    row: Mapping[str, Any],
    suspended_by_account_id: Any,
    suspended_at: Any,
    suspension_reason: Any,
) -> Tuple[str, Dict[str, Any]]:
    updated = mark_finalization_suspended(
        row,
        suspended_by_account_id=suspended_by_account_id,
        suspended_at=suspended_at,
        suspension_reason=suspension_reason,
    )
    return _status_transition_action(
        finalization_key(str(row[SHOW_AND_SELL_ID_ATTRIBUTE]), str(row[FINALIZATION_ID_ATTRIBUTE])),
        from_status=FINALIZATION_STATUS_APPROVED,
        to_status=FINALIZATION_STATUS_SUSPENDED,
        sets={
            SUSPENDED_BY_ATTRIBUTE: updated[SUSPENDED_BY_ATTRIBUTE],
            SUSPENDED_AT_ATTRIBUTE: updated[SUSPENDED_AT_ATTRIBUTE],
            SUSPENSION_REASON_ATTRIBUTE: updated[SUSPENSION_REASON_ATTRIBUTE],
        },
    )


def supersede_finalization_action(row: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    mark_finalization_superseded(row)
    return _status_transition_action(
        finalization_key(str(row[SHOW_AND_SELL_ID_ATTRIBUTE]), str(row[FINALIZATION_ID_ATTRIBUTE])),
        from_status=FINALIZATION_STATUS_SUSPENDED,
        to_status=FINALIZATION_STATUS_SUPERSEDED,
        sets={},
    )


def _credit_status_action(
    row: Mapping[str, Any], *, from_status: str, to_status: str, updated_at: Any
) -> Tuple[str, Dict[str, Any]]:
    return _status_transition_action(
        credit_key(
            str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
            str(row[FINALIZATION_ID_ATTRIBUTE]),
            str(row[PROFILE_ID_ATTRIBUTE]),
        ),
        from_status=from_status,
        to_status=to_status,
        sets={UPDATED_AT_ATTRIBUTE: updated_at},
    )


def suspend_credit_action(row: Mapping[str, Any], *, updated_at: Any) -> Tuple[str, Dict[str, Any]]:
    return _credit_status_action(
        row,
        from_status=ALLOCATION_STATUS_APPROVED,
        to_status=ALLOCATION_STATUS_SUSPENDED,
        updated_at=updated_at,
    )


def supersede_credit_action(row: Mapping[str, Any], *, updated_at: Any) -> Tuple[str, Dict[str, Any]]:
    return _credit_status_action(
        row,
        from_status=ALLOCATION_STATUS_SUSPENDED,
        to_status=ALLOCATION_STATUS_SUPERSEDED,
        updated_at=updated_at,
    )


def _require_row_shape(row: Mapping[str, Any], allowed: frozenset[str]) -> None:
    extra = sorted(set(row) - allowed)
    missing = sorted(allowed - set(row))
    if extra or missing:
        _refuse(
            SNAPSHOT_INPUT_INCOMPLETE,
            "the row does not match the shape the data model declares",
            entityType=row.get("entityType"),
            extra=extra,
            missing=missing,
        )


def whole_pool_cents(active_sales: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        int(sale[TOTAL_CENTS_ATTRIBUTE]) for sale in active_sales if sale.get(STATUS_ATTRIBUTE) == SALE_STATUS_ACTIVE
    )


def base_shares(
    *,
    whole_pool_cents: int,
    split_method: str,
    eligible_work: Sequence[Tuple[Any, int]],
) -> Dict[str, int]:
    method = normalize_split_method(split_method)
    pool = normalize_money_cents(whole_pool_cents, WHOLE_POOL_CENTS_ATTRIBUTE)
    weights: Dict[str, int] = {}
    for profile_id, minutes in eligible_work:
        profile = normalize_required_text(profile_id, PROFILE_ID_ATTRIBUTE, MAX_ID_LENGTH)
        if profile in weights:
            _refuse(
                DUPLICATE_ROUNDING_PARTICIPANT, "one participant cannot hold two shares of one pool", profileId=profile
            )
        weight = int(minutes)
        if method == SPLIT_METHOD_TIME_WORKED and weight < 1:
            _refuse(
                TIME_WORKED_MINUTES_REQUIRED,
                "a TIME_WORKED participant must have confirmed minutes above zero",
                profileId=profile,
            )
        weights[profile] = weight
    if not weights:
        return {}
    if method == SPLIT_METHOD_TIME_WORKED:
        total_weight = sum(weights.values())
        return {profile: pool * weight // total_weight for profile, weight in weights.items()}
    headcount = len(weights)
    return {profile: pool // headcount for profile in weights}


def unassigned_cents(whole_pool_cents: int, shares: Mapping[str, int]) -> int:
    return int(whole_pool_cents) - sum(int(value) for value in shares.values())


def normalize_rounding_assignments(assignments: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    result: Dict[str, int] = {}
    for entry in assignments:
        profile = normalize_required_text(entry.get(PROFILE_ID_ATTRIBUTE), PROFILE_ID_ATTRIBUTE, MAX_ID_LENGTH)
        cents = normalize_money_cents(entry.get("cents"), "rounding.cents")
        if profile in result:
            _refuse(
                DUPLICATE_ROUNDING_PARTICIPANT,
                "one participant cannot appear twice in one rounding draft",
                profileId=profile,
            )
        result[profile] = cents
    return result


def validate_rounding_draft(
    assignments: Mapping[str, int],
    *,
    eligible_profile_ids: Sequence[str],
    unassigned: int,
) -> None:
    eligible = set(eligible_profile_ids)
    total = 0
    for profile, cents in assignments.items():
        if profile not in eligible:
            _refuse(
                ROUNDING_PARTICIPANT_INELIGIBLE,
                "rounding cents can only be assigned to an eligible confirmed participant",
                profileId=profile,
            )
        total += int(cents)
    if total > unassigned:
        _refuse(
            ROUNDING_OVERSUM,
            "the rounding draft cannot assign more cents than the split left unassigned",
            assignedCents=total,
            unassignedCents=unassigned,
        )


def build_credit_row(
    *,
    finalization: Mapping[str, Any],
    campaign_id: Any,
    profile_id: Any,
    actual_minutes: Any,
    base_amount_cents: Any,
    rounding_credit_cents: Any,
    created_at: Any,
    updated_at: Any,
    status: str = ALLOCATION_STATUS_APPROVED,
) -> Dict[str, Any]:
    fid = normalize_finalization_id(finalization[FINALIZATION_ID_ATTRIBUTE])
    profile = normalize_required_text(profile_id, PROFILE_ID_ATTRIBUTE, MAX_ID_LENGTH)
    base = normalize_money_cents(base_amount_cents, BASE_AMOUNT_CENTS_ATTRIBUTE)
    rounding = normalize_money_cents(rounding_credit_cents, ROUNDING_CREDIT_CENTS_ATTRIBUTE)
    minutes = inventory_models.normalize_quantity(actual_minutes, ACTUAL_MINUTES_ATTRIBUTE)
    row: Dict[str, Any] = {
        "pk": show_and_sell_pk(str(finalization[SHOW_AND_SELL_ID_ATTRIBUTE])),
        "sk": credit_sk(fid, profile),
        "entityType": CREDIT_ENTITY_TYPE,
        ALLOCATION_ID_ATTRIBUTE: new_allocation_id(),
        FINALIZATION_ID_ATTRIBUTE: fid,
        SHOW_AND_SELL_ID_ATTRIBUTE: finalization[SHOW_AND_SELL_ID_ATTRIBUTE],
        UNIT_CAMPAIGN_ID_ATTRIBUTE: finalization[UNIT_CAMPAIGN_ID_ATTRIBUTE],
        CAMPAIGN_ID_ATTRIBUTE: normalize_sale_key_id(campaign_id, CAMPAIGN_ID_ATTRIBUTE, MAX_CAMPAIGN_ID_LENGTH),
        PROFILE_ID_ATTRIBUTE: profile,
        ACTUAL_MINUTES_ATTRIBUTE: minutes,
        BASE_AMOUNT_CENTS_ATTRIBUTE: base,
        ROUNDING_CREDIT_CENTS_ATTRIBUTE: rounding,
        AMOUNT_CENTS_ATTRIBUTE: base + rounding,
        STATUS_ATTRIBUTE: normalize_allocation_status(status),
        CREATED_AT_ATTRIBUTE: created_at,
        UPDATED_AT_ATTRIBUTE: updated_at,
    }
    _require_row_shape(row, CREDIT_ROW_ATTRIBUTES)
    return row


def validate_credit_set(finalization: Mapping[str, Any], credit_rows: Sequence[Mapping[str, Any]]) -> None:
    pool = int(finalization[WHOLE_POOL_CENTS_ATTRIBUTE])
    approved = [row for row in credit_rows if row.get(STATUS_ATTRIBUTE) == ALLOCATION_STATUS_APPROVED]
    for row in approved:
        if int(row[AMOUNT_CENTS_ATTRIBUTE]) != int(row[BASE_AMOUNT_CENTS_ATTRIBUTE]) + int(
            row[ROUNDING_CREDIT_CENTS_ATTRIBUTE]
        ):
            _refuse(
                CREDIT_POOL_MISMATCH,
                "an allocation's amount does not equal its base plus rounding cents",
                allocationId=row.get(ALLOCATION_ID_ATTRIBUTE),
            )
    total = sum(int(row[AMOUNT_CENTS_ATTRIBUTE]) for row in approved)
    if total != pool:
        _refuse(
            CREDIT_POOL_MISMATCH,
            "approved allocations must equal the whole-event pool exactly",
            wholePoolCents=pool,
            allocationTotalCents=total,
        )


def build_total_row(
    *,
    campaign_id: Any,
    profile_id: Any,
    unit_campaign_id: Any,
    approved_amount_cents: Any,
    version: Any,
    updated_at: Any,
) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        **total_key(str(unit_campaign_id), str(campaign_id)),
        "entityType": TOTAL_ENTITY_TYPE,
        CAMPAIGN_ID_ATTRIBUTE: normalize_sale_key_id(campaign_id, CAMPAIGN_ID_ATTRIBUTE, MAX_CAMPAIGN_ID_LENGTH),
        PROFILE_ID_ATTRIBUTE: normalize_required_text(profile_id, PROFILE_ID_ATTRIBUTE, MAX_ID_LENGTH),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: normalize_sale_key_id(unit_campaign_id, UNIT_CAMPAIGN_ID_ATTRIBUTE),
        APPROVED_AMOUNT_CENTS_ATTRIBUTE: normalize_money_cents(approved_amount_cents, APPROVED_AMOUNT_CENTS_ATTRIBUTE),
        VERSION_ATTRIBUTE: inventory_models.normalize_quantity(version, VERSION_ATTRIBUTE, minimum=1),
        UPDATED_AT_ATTRIBUTE: updated_at,
    }
    _require_row_shape(row, TOTAL_ROW_ATTRIBUTES)
    return row


def load_campaign_total(unit_campaign_id: str, campaign_id: str) -> Optional[Dict[str, Any]]:
    item = tables.unit_campaigns.get_item(Key=total_key(unit_campaign_id, campaign_id), ConsistentRead=True)
    row = item.get("Item")
    return dict(row) if row else None


def apply_approved_credit(
    total: Optional[Mapping[str, Any]],
    *,
    credit: Mapping[str, Any],
    updated_at: Any,
) -> Dict[str, Any]:
    if total is None:
        return build_total_row(
            campaign_id=credit[CAMPAIGN_ID_ATTRIBUTE],
            profile_id=credit[PROFILE_ID_ATTRIBUTE],
            unit_campaign_id=credit[UNIT_CAMPAIGN_ID_ATTRIBUTE],
            approved_amount_cents=credit[AMOUNT_CENTS_ATTRIBUTE],
            version=1,
            updated_at=updated_at,
        )
    _require_total_scope(total, credit)
    row = dict(total)
    row[APPROVED_AMOUNT_CENTS_ATTRIBUTE] = int(total[APPROVED_AMOUNT_CENTS_ATTRIBUTE]) + int(
        credit[AMOUNT_CENTS_ATTRIBUTE]
    )
    row[VERSION_ATTRIBUTE] = int(total[VERSION_ATTRIBUTE]) + 1
    row[UPDATED_AT_ATTRIBUTE] = updated_at
    return row


def reverse_approved_credit(total: Mapping[str, Any], *, amount_cents: Any, updated_at: Any) -> Dict[str, Any]:
    amount = normalize_money_cents(amount_cents, APPROVED_AMOUNT_CENTS_ATTRIBUTE)
    remaining = int(total[APPROVED_AMOUNT_CENTS_ATTRIBUTE]) - amount
    if remaining < 0:
        _refuse(
            TOTAL_CREDIT_UNDERFLOW,
            "the scoped total cannot give back more credit than it holds",
            approvedAmountCents=int(total[APPROVED_AMOUNT_CENTS_ATTRIBUTE]),
            reversingCents=amount,
        )
    row = dict(total)
    row[APPROVED_AMOUNT_CENTS_ATTRIBUTE] = remaining
    row[VERSION_ATTRIBUTE] = int(total[VERSION_ATTRIBUTE]) + 1
    row[UPDATED_AT_ATTRIBUTE] = updated_at
    return row


def _require_total_scope(total: Mapping[str, Any], credit: Mapping[str, Any]) -> None:
    for name in (CAMPAIGN_ID_ATTRIBUTE, UNIT_CAMPAIGN_ID_ATTRIBUTE):
        if str(total.get(name)) != str(credit.get(name)):
            _refuse(
                TOTAL_SCOPE_MISMATCH,
                "a credit may only move the total of its own Scout Campaign in its own Unit Campaign",
                attribute=name,
                totalScope=total.get(name),
                creditScope=credit.get(name),
            )


def reconcile_total_with_credits(total: Mapping[str, Any], credit_rows: Sequence[Mapping[str, Any]]) -> None:
    total_cents = 0
    for row in credit_rows:
        if str(row.get(CAMPAIGN_ID_ATTRIBUTE)) != str(total[CAMPAIGN_ID_ATTRIBUTE]) or str(
            row.get(UNIT_CAMPAIGN_ID_ATTRIBUTE)
        ) != str(total[UNIT_CAMPAIGN_ID_ATTRIBUTE]):
            if row.get(STATUS_ATTRIBUTE) == ALLOCATION_STATUS_APPROVED:
                _refuse(
                    TOTAL_SCOPE_MISMATCH,
                    "a credit in another scope was offered to this total's reconciliation",
                    allocationId=row.get(ALLOCATION_ID_ATTRIBUTE),
                )
            continue
        if row.get(STATUS_ATTRIBUTE) == ALLOCATION_STATUS_APPROVED:
            total_cents += int(row[AMOUNT_CENTS_ATTRIBUTE])
    if total_cents != int(total[APPROVED_AMOUNT_CENTS_ATTRIBUTE]):
        _refuse(
            DETAIL_TOTAL_MISMATCH,
            "the scoped total disagrees with its currently approved allocation detail",
            approvedAmountCents=int(total[APPROVED_AMOUNT_CENTS_ATTRIBUTE]),
            detailTotalCents=total_cents,
        )


def finalization_rows(show_and_sell_id: str) -> List[Dict[str, Any]]:
    return query_partition_prefix_rows(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{FINALIZATION_SK_PREFIX}#",
        entity_type=FINALIZATION_ENTITY_TYPE,
    )


def read_finalization(show_and_sell_id: str, finalization_id: str) -> Optional[Dict[str, Any]]:
    item = tables.show_and_sells.get_item(Key=finalization_key(show_and_sell_id, finalization_id), ConsistentRead=True)
    row = item.get("Item")
    return dict(row) if row else None


def finalization_return_line_rows(show_and_sell_id: str, finalization_id: str) -> List[Dict[str, Any]]:
    return query_partition_prefix_rows(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{finalization_sk(finalization_id)}{RETURN_SK_MARKER}",
        entity_type=RETURN_LINE_ENTITY_TYPE,
    )


def finalization_return_line_rows_page(
    show_and_sell_id: str,
    finalization_id: str,
    *,
    limit: int,
    start_sk: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    return query_partition_prefix_rows_page(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{finalization_sk(finalization_id)}{RETURN_SK_MARKER}",
        limit=limit,
        start_sk=start_sk,
    )


def finalization_sale_snapshot_rows(show_and_sell_id: str, finalization_id: str) -> List[Dict[str, Any]]:
    return query_partition_prefix_rows(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{finalization_sk(finalization_id)}{SALE_SNAPSHOT_SK_MARKER}",
        entity_type=SALE_SNAPSHOT_ENTITY_TYPE,
    )


def finalization_sale_snapshot_rows_page(
    show_and_sell_id: str,
    finalization_id: str,
    *,
    limit: int,
    start_sk: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    return query_partition_prefix_rows_page(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{finalization_sk(finalization_id)}{SALE_SNAPSHOT_SK_MARKER}",
        limit=limit,
        start_sk=start_sk,
    )


def finalization_work_snapshot_rows(show_and_sell_id: str, finalization_id: str) -> List[Dict[str, Any]]:
    return query_partition_prefix_rows(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{finalization_sk(finalization_id)}{WORK_SNAPSHOT_SK_MARKER}",
        entity_type=WORK_SNAPSHOT_ENTITY_TYPE,
    )


def finalization_work_snapshot_rows_page(
    show_and_sell_id: str,
    finalization_id: str,
    *,
    limit: int,
    start_sk: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    return query_partition_prefix_rows_page(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{finalization_sk(finalization_id)}{WORK_SNAPSHOT_SK_MARKER}",
        limit=limit,
        start_sk=start_sk,
    )


def finalization_credit_rows(show_and_sell_id: str, finalization_id: str) -> List[Dict[str, Any]]:
    return query_partition_prefix_rows(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{CREDIT_SK_PREFIX}#{normalize_finalization_id(finalization_id)}#",
        entity_type=CREDIT_ENTITY_TYPE,
    )


def finalization_credit_rows_page(
    show_and_sell_id: str,
    finalization_id: str,
    *,
    limit: int,
    start_sk: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    return query_partition_prefix_rows_page(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{CREDIT_SK_PREFIX}#{normalize_finalization_id(finalization_id)}#",
        limit=limit,
        start_sk=start_sk,
    )


def _whole(value: Any) -> int:
    return int(value)


def _text(value: Any) -> Optional[str]:
    return None if value is None else str(value)


def cash_reconciliation_payload(cash: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        CALCULATED_EXPECTED_CENTS_ATTRIBUTE: _whole(cash[CALCULATED_EXPECTED_CENTS_ATTRIBUTE]),
        MANUAL_ADJUSTMENT_CENTS_ATTRIBUTE: _whole(cash[MANUAL_ADJUSTMENT_CENTS_ATTRIBUTE]),
        MANUAL_ADJUSTMENT_REASON_ATTRIBUTE: _text(cash.get(MANUAL_ADJUSTMENT_REASON_ATTRIBUTE)),
        ADJUSTED_EXPECTED_CENTS_ATTRIBUTE: _whole(cash[ADJUSTED_EXPECTED_CENTS_ATTRIBUTE]),
        ACTUAL_CASH_CENTS_ATTRIBUTE: _whole(cash[ACTUAL_CASH_CENTS_ATTRIBUTE]),
        DISCREPANCY_CENTS_ATTRIBUTE: _whole(cash[DISCREPANCY_CENTS_ATTRIBUTE]),
        DISCREPANCY_EXPLANATION_ATTRIBUTE: _text(cash.get(DISCREPANCY_EXPLANATION_ATTRIBUTE)),
    }


def finalization_summary_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        FINALIZATION_ID_ATTRIBUTE: str(row[FINALIZATION_ID_ATTRIBUTE]),
        VERSION_NUMBER_ATTRIBUTE: _whole(row[VERSION_NUMBER_ATTRIBUTE]),
        STATUS_ATTRIBUTE: str(row[STATUS_ATTRIBUTE]),
        APPROVED_AT_ATTRIBUTE: str(row[APPROVED_AT_ATTRIBUTE]),
        PREVIOUS_FINALIZATION_ID_ATTRIBUTE: _text(row.get(PREVIOUS_FINALIZATION_ID_ATTRIBUTE)),
    }


def finalization_detail_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        FINALIZATION_ID_ATTRIBUTE: str(row[FINALIZATION_ID_ATTRIBUTE]),
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(row[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        VERSION_NUMBER_ATTRIBUTE: _whole(row[VERSION_NUMBER_ATTRIBUTE]),
        STATUS_ATTRIBUTE: str(row[STATUS_ATTRIBUTE]),
        WHOLE_POOL_CENTS_ATTRIBUTE: _whole(row[WHOLE_POOL_CENTS_ATTRIBUTE]),
        SPLIT_METHOD_ATTRIBUTE: str(row[SPLIT_METHOD_ATTRIBUTE]),
        CASH_ATTRIBUTE: cash_reconciliation_payload(row[CASH_ATTRIBUTE]),
        PREVIOUS_FINALIZATION_ID_ATTRIBUTE: _text(row.get(PREVIOUS_FINALIZATION_ID_ATTRIBUTE)),
        APPROVED_BY_ATTRIBUTE: _text(row.get(APPROVED_BY_ATTRIBUTE)),
        APPROVED_AT_ATTRIBUTE: _text(row.get(APPROVED_AT_ATTRIBUTE)),
        SUSPENDED_BY_ATTRIBUTE: _text(row.get(SUSPENDED_BY_ATTRIBUTE)),
        SUSPENDED_AT_ATTRIBUTE: _text(row.get(SUSPENDED_AT_ATTRIBUTE)),
        SUSPENSION_REASON_ATTRIBUTE: _text(row.get(SUSPENSION_REASON_ATTRIBUTE)),
        SOURCE_EVENT_VERSION_ATTRIBUTE: _whole(row[SOURCE_EVENT_VERSION_ATTRIBUTE]),
    }


def finalization_return_line_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        FINALIZATION_ID_ATTRIBUTE: str(row[FINALIZATION_ID_ATTRIBUTE]),
        PRODUCT_ID_ATTRIBUTE: str(row[PRODUCT_ID_ATTRIBUTE]),
        ALLOCATED_QTY_ATTRIBUTE: _whole(row[ALLOCATED_QTY_ATTRIBUTE]),
        EXPECTED_QTY_ATTRIBUTE: _whole(row[EXPECTED_QTY_ATTRIBUTE]),
        ACTUAL_QTY_ATTRIBUTE: _whole(row[ACTUAL_QTY_ATTRIBUTE]),
        VARIANCE_QTY_ATTRIBUTE: _whole(row[VARIANCE_QTY_ATTRIBUTE]),
        NET_STOCK_EFFECT_QTY_ATTRIBUTE: _whole(row[NET_STOCK_EFFECT_QTY_ATTRIBUTE]),
        RECONCILIATION_MOVEMENT_ID_ATTRIBUTE: _text(row.get(RECONCILIATION_MOVEMENT_ID_ATTRIBUTE)),
        REASON_ATTRIBUTE: _text(row.get(REASON_ATTRIBUTE)),
    }


def finalization_sale_snapshot_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        FINALIZATION_ID_ATTRIBUTE: str(row[FINALIZATION_ID_ATTRIBUTE]),
        SALE_ID_ATTRIBUTE: str(row[SALE_ID_ATTRIBUTE]),
        SALE_AT_ATTRIBUTE: str(row[SALE_AT_ATTRIBUTE]),
        ENTERED_BY_ATTRIBUTE: str(row[ENTERED_BY_ATTRIBUTE]),
        BUYER_NAME_ATTRIBUTE: _text(row.get(BUYER_NAME_ATTRIBUTE)),
        BUYER_PHONE_ATTRIBUTE: _text(row.get(BUYER_PHONE_ATTRIBUTE)),
        BUYER_EMAIL_ATTRIBUTE: _text(row.get(BUYER_EMAIL_ATTRIBUTE)),
        LINE_ITEMS_ATTRIBUTE: [sale_line_payload(line) for line in row[LINE_ITEMS_ATTRIBUTE]],
        TOTAL_CENTS_ATTRIBUTE: _whole(row[TOTAL_CENTS_ATTRIBUTE]),
        PAYMENT_SNAPSHOT_ATTRIBUTE: {
            "methodCode": str(dict(row[PAYMENT_SNAPSHOT_ATTRIBUTE])["methodCode"]),
            "displayName": _text(dict(row[PAYMENT_SNAPSHOT_ATTRIBUTE]).get("displayName")),
            "otherDetails": _text(dict(row[PAYMENT_SNAPSHOT_ATTRIBUTE]).get("otherDetails")),
        },
        REVISION_ATTRIBUTE: _whole(row[REVISION_ATTRIBUTE]),
    }


def finalization_work_snapshot_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        FINALIZATION_ID_ATTRIBUTE: str(row[FINALIZATION_ID_ATTRIBUTE]),
        SLOT_ID_ATTRIBUTE: str(row[SLOT_ID_ATTRIBUTE]),
        PROFILE_ID_ATTRIBUTE: str(row[PROFILE_ID_ATTRIBUTE]),
        CAMPAIGN_ID_ATTRIBUTE: str(row[CAMPAIGN_ID_ATTRIBUTE]),
        ACTUAL_MINUTES_ATTRIBUTE: _whole(row[ACTUAL_MINUTES_ATTRIBUTE]),
        SOURCE_SIGNUP_VERSION_ATTRIBUTE: _whole(row[SOURCE_SIGNUP_VERSION_ATTRIBUTE]),
    }


def finalization_credit_payload(row: Mapping[str, Any], version_number: int) -> Dict[str, Any]:
    return {
        ALLOCATION_ID_ATTRIBUTE: str(row[ALLOCATION_ID_ATTRIBUTE]),
        FINALIZATION_ID_ATTRIBUTE: str(row[FINALIZATION_ID_ATTRIBUTE]),
        VERSION_NUMBER_ATTRIBUTE: normalize_version_number(version_number),
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(row[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        CAMPAIGN_ID_ATTRIBUTE: str(row[CAMPAIGN_ID_ATTRIBUTE]),
        PROFILE_ID_ATTRIBUTE: str(row[PROFILE_ID_ATTRIBUTE]),
        ACTUAL_MINUTES_ATTRIBUTE: _whole(row[ACTUAL_MINUTES_ATTRIBUTE]),
        BASE_AMOUNT_CENTS_ATTRIBUTE: _whole(row[BASE_AMOUNT_CENTS_ATTRIBUTE]),
        ROUNDING_CREDIT_CENTS_ATTRIBUTE: _whole(row[ROUNDING_CREDIT_CENTS_ATTRIBUTE]),
        AMOUNT_CENTS_ATTRIBUTE: _whole(row[AMOUNT_CENTS_ATTRIBUTE]),
        STATUS_ATTRIBUTE: str(row[STATUS_ATTRIBUTE]),
        CREATED_AT_ATTRIBUTE: str(row[CREATED_AT_ATTRIBUTE]),
        UPDATED_AT_ATTRIBUTE: str(row[UPDATED_AT_ATTRIBUTE]),
    }


CREDIT_UNIT_CAMPAIGN_INDEX = "unitCampaignId-status-index"
CREDIT_CAMPAIGN_INDEX = "campaignId-status-index"


def _credit_candidates(index: str, scope_attribute: str, scope_id: str) -> List[Tuple[str, str, str]]:
    triples: set[Tuple[str, str, str]] = set()
    for state in sorted(ALLOCATION_STATUSES):
        rows = query_all_items(
            tables.show_and_sells,
            {
                "IndexName": index,
                "KeyConditionExpression": "#scope = :scope AND #status = :status",
                "ExpressionAttributeNames": {"#scope": scope_attribute, "#status": STATUS_ATTRIBUTE},
                "ExpressionAttributeValues": {":scope": scope_id, ":status": state},
            },
        )
        for row in rows:
            if row.get("entityType") != CREDIT_ENTITY_TYPE:
                continue
            event_id = str(row.get(SHOW_AND_SELL_ID_ATTRIBUTE) or "")
            finalization = str(row.get(FINALIZATION_ID_ATTRIBUTE) or "")
            profile = str(row.get(PROFILE_ID_ATTRIBUTE) or "")
            if event_id and finalization and profile:
                triples.add((event_id, finalization, profile))
    return sorted(triples)


def _scoped_credit_rows(index: str, scope_attribute: str, scope_id: str, status: Optional[str]) -> List[Dict[str, Any]]:
    candidates = _credit_candidates(index, scope_attribute, scope_id)
    rows: List[Dict[str, Any]] = []
    batch_get_chunked(
        tables.show_and_sells.table_name,
        [credit_key(event_id, finalization, profile) for event_id, finalization, profile in candidates],
        rows.append,
        consistent_read=True,
    )
    return _credit_rows_at_status(rows, status)


def _credit_rows_at_status(rows: List[Dict[str, Any]], status: Optional[str]) -> List[Dict[str, Any]]:
    wanted = None if status is None else normalize_allocation_status(status)
    credited = [row for row in rows if row.get("entityType") == CREDIT_ENTITY_TYPE and _at_status(row, wanted)]
    return sorted(credited, key=_credit_identity)


def _at_status(row: Mapping[str, Any], wanted: Optional[str]) -> bool:
    return wanted is None or str(row.get(STATUS_ATTRIBUTE) or "") == wanted


def _credit_identity(row: Mapping[str, Any]) -> Tuple[str, str, str]:
    return (
        str(row.get(SHOW_AND_SELL_ID_ATTRIBUTE) or ""),
        str(row.get(FINALIZATION_ID_ATTRIBUTE) or ""),
        str(row.get(PROFILE_ID_ATTRIBUTE) or ""),
    )


def _credit_item_entry(row: Mapping[str, Any]) -> Optional[Tuple[Tuple[str, str], Dict[str, str], Optional[str]]]:
    event_id = str(row.get(SHOW_AND_SELL_ID_ATTRIBUTE) or "")
    finalization = str(row.get(FINALIZATION_ID_ATTRIBUTE) or "")
    profile = str(row.get(PROFILE_ID_ATTRIBUTE) or "")
    if not (event_id and finalization and profile):
        return None
    key = credit_key(event_id, finalization, profile)
    raw_status = row.get(STATUS_ATTRIBUTE)
    return (key["pk"], key["sk"]), key, (None if raw_status is None else str(raw_status))


def _ordered_credit_entries(
    items: Sequence[Mapping[str, Any]],
) -> List[Tuple[Tuple[str, str], Dict[str, str], Optional[str]]]:
    ordered: List[Tuple[Tuple[str, str], Dict[str, str], Optional[str]]] = []
    seen: set[Tuple[str, str]] = set()
    for item in items:
        entry = _credit_item_entry(item)
        if entry is None or entry[0] in seen:
            continue
        seen.add(entry[0])
        ordered.append(entry)
    return ordered


def _credit_page_start_key(
    scope_attribute: str,
    scope_id: str,
    status: Optional[str],
    cursor_pk: Optional[str],
    cursor_sk: Optional[str],
    cursor_status: Optional[str] = None,
) -> Optional[Dict[str, str]]:
    if cursor_pk is None or cursor_sk is None:
        return None
    if not cursor_pk.startswith(f"{SHOW_AND_SELL_PK_PREFIX}#") or not cursor_sk.startswith(f"{CREDIT_SK_PREFIX}#"):
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    key_status = status if status is not None else cursor_status
    if key_status is None:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    return {
        scope_attribute: scope_id,
        "status": normalize_allocation_status(key_status),
        "pk": cursor_pk,
        "sk": cursor_sk,
    }


def _credit_query_kwargs(
    index: str,
    scope_attribute: str,
    scope_id: str,
    status: Optional[str],
) -> Dict[str, Any]:
    names = {"#scope": scope_attribute, "#entityType": "entityType"}
    values: Dict[str, Any] = {":scope": scope_id, ":creditType": CREDIT_ENTITY_TYPE}
    key_condition = "#scope = :scope"
    if status is not None:
        names["#status"] = STATUS_ATTRIBUTE
        values[":status"] = status
        key_condition = f"{key_condition} AND #status = :status"
    return {
        "IndexName": index,
        "KeyConditionExpression": key_condition,
        "FilterExpression": "#entityType = :creditType",
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
    }


def _credit_status_allowed(
    row_status: str,
    gsi_status: Optional[str],
    wanted: Optional[str],
    allowed: Optional[frozenset[str]],
    authoritative_status: bool = False,
) -> bool:
    if not authoritative_status and gsi_status is not None and row_status != gsi_status:
        return False
    if wanted is not None and row_status != wanted:
        return False
    return allowed is None or row_status in allowed


def _credit_row_matches(
    row: Optional[Dict[str, Any]],
    gsi_status: Optional[str],
    wanted: Optional[str],
    allowed: Optional[frozenset[str]],
    row_filter: Optional[Callable[[Dict[str, Any]], bool]],
    authoritative_status: bool = False,
) -> bool:
    if row is None or row.get("entityType") != CREDIT_ENTITY_TYPE:
        return False
    if not _credit_status_allowed(
        str(row.get(STATUS_ATTRIBUTE) or ""), gsi_status, wanted, allowed, authoritative_status
    ):
        return False
    return row_filter is None or row_filter(row)


def _credit_cursor_boundary(identity: Tuple[str, str], gsi_status: Optional[str], row: Mapping[str, Any]) -> List[str]:
    return [identity[0], identity[1], gsi_status or str(row.get(STATUS_ATTRIBUTE) or "")]


def _collect_credit_chunk(
    items: Sequence[Mapping[str, Any]],
    wanted: Optional[str],
    allowed: Optional[frozenset[str]],
    matched: List[Dict[str, Any]],
    limit: int,
    row_filter: Optional[Callable[[Dict[str, Any]], bool]],
    *,
    matched_cursors: Optional[List[List[str]]] = None,
    authoritative_status: bool = False,
) -> bool:
    offset = 0
    while offset < len(items):
        batch_size = min(100, max(limit + 1 - len(matched), 25))
        ordered = _ordered_credit_entries(items[offset : offset + batch_size])
        offset += batch_size
        fetched: Dict[Tuple[str, str], Dict[str, Any]] = {}
        if ordered:
            batch_get_chunked(
                tables.show_and_sells.table_name,
                [entry[1] for entry in ordered],
                lambda row: fetched.__setitem__((str(row["pk"]), str(row["sk"])), row),
                consistent_read=True,
            )
        # Preserve GSI physical order so ExclusiveStartKey resumes without omitting rows.
        for identity, _key, gsi_status in ordered:
            row = fetched.get(identity)
            if _credit_row_matches(row, gsi_status, wanted, allowed, row_filter, authoritative_status):
                matched.append(row)  # type: ignore[arg-type]
                if matched_cursors is not None:
                    matched_cursors.append(_credit_cursor_boundary(identity, gsi_status, row))  # type: ignore[arg-type]
                if len(matched) > limit:
                    return True
    return False


def _drain_credit_partition(
    method: Callable[..., Dict[str, Any]],
    kwargs: Dict[str, Any],
    wanted: Optional[str],
    allowed: Optional[frozenset[str]],
    matched: List[Dict[str, Any]],
    limit: int,
    row_filter: Optional[Callable[[Dict[str, Any]], bool]],
    *,
    matched_cursors: Optional[List[List[str]]] = None,
    authoritative_status: bool = False,
) -> bool:
    while True:
        remaining = limit + 1 - len(matched)
        kwargs["Limit"] = max(remaining * 4, 100)
        response = _call_with_retry(method, kwargs, "query")
        if _collect_credit_chunk(
            response.get("Items", []),
            wanted,
            allowed,
            matched,
            limit,
            row_filter,
            matched_cursors=matched_cursors,
            authoritative_status=authoritative_status,
        ):
            return True
        last_evaluated_key = response.get("LastEvaluatedKey")
        if last_evaluated_key is None:
            return False
        kwargs["ExclusiveStartKey"] = last_evaluated_key


def _credit_status_walk_plan(
    wanted: Optional[str],
    allowed: Optional[frozenset[str]],
    start_key: Optional[Dict[str, str]],
) -> List[Optional[str]]:
    if wanted is not None:
        return [wanted]
    if allowed is None:
        return [None]
    ordered_states = sorted(allowed)
    if start_key is None:
        return list(ordered_states)
    resume_status = start_key["status"]
    if resume_status not in ordered_states:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    return [state for state in ordered_states if state >= resume_status]


def _store_credit_cursor(cursor_out: Optional[List[str]], matched_cursors: Sequence[List[str]], limit: int) -> None:
    if cursor_out is not None and limit > 0:
        cursor_out[:] = matched_cursors[limit - 1]


def _scoped_credit_rows_page(
    index: str,
    scope_attribute: str,
    scope_id: str,
    status: Optional[str],
    *,
    limit: int,
    cursor_pk: Optional[str] = None,
    cursor_sk: Optional[str] = None,
    cursor_status: Optional[str] = None,
    allowed_statuses: Optional[Sequence[str]] = None,
    row_filter: Optional[Callable[[Dict[str, Any]], bool]] = None,
    authoritative_status: bool = False,
    cursor_out: Optional[List[str]] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    wanted = None if status is None else normalize_allocation_status(status)
    allowed = None if allowed_statuses is None else frozenset(normalize_allocation_status(s) for s in allowed_statuses)
    start_key = _credit_page_start_key(scope_attribute, scope_id, wanted, cursor_pk, cursor_sk, cursor_status)
    walk_states = _credit_status_walk_plan(wanted, allowed, start_key)
    matched: List[Dict[str, Any]] = []
    matched_cursors: List[List[str]] = []
    method = getattr(tables.show_and_sells, "query")
    # DynamoDB forbids indexing sort key attributes in FilterExpression; query each
    # allowed status via KeyConditionExpression and track resume state per partition.
    for state in walk_states:
        kwargs = _credit_query_kwargs(index, scope_attribute, scope_id, state)
        if start_key is not None and (state is None or state == start_key["status"]):
            kwargs["ExclusiveStartKey"] = start_key
        if _drain_credit_partition(
            method,
            kwargs,
            wanted,
            allowed,
            matched,
            limit,
            row_filter,
            matched_cursors=matched_cursors,
            authoritative_status=authoritative_status,
        ):
            _store_credit_cursor(cursor_out, matched_cursors, limit)
            return matched[:limit], True
    return matched, False


def unit_campaign_credit_rows_page(
    unit_campaign_id: str,
    status: Optional[str],
    *,
    limit: int,
    cursor_pk: Optional[str] = None,
    cursor_sk: Optional[str] = None,
    cursor_status: Optional[str] = None,
    allowed_statuses: Optional[Sequence[str]] = None,
    row_filter: Optional[Callable[[Dict[str, Any]], bool]] = None,
    authoritative_status: bool = False,
    cursor_out: Optional[List[str]] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    return _scoped_credit_rows_page(
        CREDIT_UNIT_CAMPAIGN_INDEX,
        UNIT_CAMPAIGN_ID_ATTRIBUTE,
        unit_campaign_id,
        status,
        limit=limit,
        cursor_pk=cursor_pk,
        cursor_sk=cursor_sk,
        cursor_status=cursor_status,
        allowed_statuses=allowed_statuses,
        row_filter=row_filter,
        authoritative_status=authoritative_status,
        cursor_out=cursor_out,
    )


def campaign_credit_rows_page(
    campaign_id: str,
    status: Optional[str],
    *,
    limit: int,
    cursor_pk: Optional[str] = None,
    cursor_sk: Optional[str] = None,
    cursor_status: Optional[str] = None,
    allowed_statuses: Optional[Sequence[str]] = None,
    row_filter: Optional[Callable[[Dict[str, Any]], bool]] = None,
    authoritative_status: bool = False,
    cursor_out: Optional[List[str]] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    return _scoped_credit_rows_page(
        CREDIT_CAMPAIGN_INDEX,
        CAMPAIGN_ID_ATTRIBUTE,
        campaign_id,
        status,
        limit=limit,
        cursor_pk=cursor_pk,
        cursor_sk=cursor_sk,
        cursor_status=cursor_status,
        allowed_statuses=allowed_statuses,
        row_filter=row_filter,
        authoritative_status=authoritative_status,
        cursor_out=cursor_out,
    )


def unit_campaign_credit_rows(unit_campaign_id: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
    return _scoped_credit_rows(CREDIT_UNIT_CAMPAIGN_INDEX, UNIT_CAMPAIGN_ID_ATTRIBUTE, unit_campaign_id, status)


def campaign_credit_rows(campaign_id: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
    return _scoped_credit_rows(CREDIT_CAMPAIGN_INDEX, CAMPAIGN_ID_ATTRIBUTE, campaign_id, status)


def participant_credit_payload(row: Mapping[str, Any], event_version: int) -> Dict[str, Any]:
    return {
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(row[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        CAMPAIGN_ID_ATTRIBUTE: str(row[CAMPAIGN_ID_ATTRIBUTE]),
        PROFILE_ID_ATTRIBUTE: str(row[PROFILE_ID_ATTRIBUTE]),
        ACTUAL_MINUTES_ATTRIBUTE: _whole(row[ACTUAL_MINUTES_ATTRIBUTE]),
        AMOUNT_CENTS_ATTRIBUTE: _whole(row[AMOUNT_CENTS_ATTRIBUTE]),
        "creditState": str(row[STATUS_ATTRIBUTE]),
        "eventVersion": event_version,
        UPDATED_AT_ATTRIBUTE: str(row[UPDATED_AT_ATTRIBUTE]),
    }


def pending_allocation_payload(
    *,
    show_and_sell_id: str,
    unit_campaign_id: str,
    campaign_id: str,
    profile_id: str,
    pending_amount_cents: int,
    event_version: int,
    computed_at: str,
) -> Dict[str, Any]:
    return {
        SHOW_AND_SELL_ID_ATTRIBUTE: show_and_sell_id,
        UNIT_CAMPAIGN_ID_ATTRIBUTE: unit_campaign_id,
        CAMPAIGN_ID_ATTRIBUTE: campaign_id,
        PROFILE_ID_ATTRIBUTE: profile_id,
        "pendingAmountCents": pending_amount_cents,
        "eventVersion": event_version,
        "computedAt": computed_at,
    }


UNIT_PENDING_SNAPSHOT_PK_PREFIX = "UNIT_PENDING_SNAPSHOT"
UNIT_PENDING_SNAPSHOT_ENTITY_TYPE = "UnitCampaignPendingSnapshot"
UNIT_PENDING_SNAPSHOT_TTL_SECONDS = 900
UNIT_PENDING_SNAPSHOT_CHUNK_SIZE = 50
_SNAPSHOT_ID_PATTERN = re.compile(r"[0-9a-f]{32}")


def _epoch_now() -> int:
    return int(time.time())


def _unit_pending_snapshot_sk(chunk_index: int) -> str:
    return f"CHUNK#{chunk_index:08d}"


def _write_unit_pending_snapshot(
    unit_campaign_id: str, snapshot_id: str, rows: Sequence[Mapping[str, Any]], now_epoch: int
) -> None:
    pk = f"{UNIT_PENDING_SNAPSHOT_PK_PREFIX}#{snapshot_id}"
    expires_at_epoch = now_epoch + UNIT_PENDING_SNAPSHOT_TTL_SECONDS
    for chunk_index, start in enumerate(range(0, len(rows), UNIT_PENDING_SNAPSHOT_CHUNK_SIZE)):
        chunk = [dict(row) for row in rows[start : start + UNIT_PENDING_SNAPSHOT_CHUNK_SIZE]]
        tables.show_and_sells.put_item(
            Item={
                "pk": pk,
                "sk": _unit_pending_snapshot_sk(chunk_index),
                "entityType": UNIT_PENDING_SNAPSHOT_ENTITY_TYPE,
                UNIT_CAMPAIGN_ID_ATTRIBUTE: unit_campaign_id,
                "totalRows": len(rows),
                "rows": chunk,
                "expiresAtEpoch": expires_at_epoch,
            }
        )


def _stale_snapshot_cursor() -> NoReturn:
    raise AppError(
        ErrorCode.INVALID_INPUT,
        "page.cursor snapshot is no longer available; start the report again",
        details={"subcode": "CURSOR_STALE"},
    )


def _snapshot_cursor_scope(cursor: str) -> str:
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor.encode("utf-8")).decode("utf-8"))
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("s"), str):
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    return str(payload["s"])


def _unit_pending_cursor_position(scope_base: str, cursor: str) -> Tuple[str, str, int]:
    cursor_scope = _snapshot_cursor_scope(cursor)
    prefix = f"{scope_base}#"
    if not cursor_scope.startswith(prefix):
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor was issued for a different request")
    snapshot_id = cursor_scope[len(prefix) :]
    if _SNAPSHOT_ID_PATTERN.fullmatch(snapshot_id) is None:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor was issued for a different request")
    return cursor_scope, snapshot_id, decode_page_cursor(cursor_scope, cursor)


def _query_unit_pending_chunks(snapshot_id: str, first_chunk: int, last_chunk: int) -> List[Dict[str, Any]]:
    return query_all_items(
        tables.show_and_sells,
        {
            "KeyConditionExpression": "#pk = :pk AND #sk BETWEEN :start_sk AND :end_sk",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ExpressionAttributeValues": {
                ":pk": f"{UNIT_PENDING_SNAPSHOT_PK_PREFIX}#{snapshot_id}",
                ":start_sk": _unit_pending_snapshot_sk(first_chunk),
                ":end_sk": _unit_pending_snapshot_sk(last_chunk),
            },
            "ConsistentRead": True,
        },
    )


def _require_snapshot_chunk(item: Mapping[str, Any], unit_campaign_id: str, now_epoch: int) -> None:
    if str(item[UNIT_CAMPAIGN_ID_ATTRIBUTE]) != unit_campaign_id:
        _stale_snapshot_cursor()
    if int(item["expiresAtEpoch"]) < now_epoch:
        _stale_snapshot_cursor()


def _unit_pending_row_from_snapshot(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(row[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        CAMPAIGN_ID_ATTRIBUTE: str(row[CAMPAIGN_ID_ATTRIBUTE]),
        PROFILE_ID_ATTRIBUTE: str(row[PROFILE_ID_ATTRIBUTE]),
        "pendingAmountCents": int(row["pendingAmountCents"]),
        "eventVersion": int(row["eventVersion"]),
        "computedAt": str(row["computedAt"]),
    }


def _read_unit_pending_snapshot_page(
    scope_base: str, unit_campaign_id: str, page: Optional[Mapping[str, Any]], now_epoch: int
) -> Optional[Dict[str, Any]]:
    raw_cursor = parse_page_cursor(page)
    if raw_cursor is None:
        return None
    limit = parse_page_limit(page)
    cursor_scope, snapshot_id, offset = _unit_pending_cursor_position(scope_base, raw_cursor)
    first_chunk = offset // UNIT_PENDING_SNAPSHOT_CHUNK_SIZE
    last_chunk = (offset + limit - 1) // UNIT_PENDING_SNAPSHOT_CHUNK_SIZE
    found = _query_unit_pending_chunks(snapshot_id, first_chunk, last_chunk)
    for item in found:
        _require_snapshot_chunk(item, unit_campaign_id, now_epoch)
    by_sk = {str(item["sk"]): item for item in found}
    first_item = by_sk.get(_unit_pending_snapshot_sk(first_chunk))
    if first_item is None:
        _stale_snapshot_cursor()
    total_rows = int(first_item["totalRows"])
    combined: List[Dict[str, Any]] = []
    for index in range(first_chunk, last_chunk + 1):
        chunk_item = by_sk.get(_unit_pending_snapshot_sk(index))
        if chunk_item is None:
            break
        combined.extend(chunk_item["rows"])
    start = offset - first_chunk * UNIT_PENDING_SNAPSHOT_CHUNK_SIZE
    window = combined[start : start + limit]
    if len(window) != max(0, min(limit, total_rows - offset)):
        _stale_snapshot_cursor()
    items = [_unit_pending_row_from_snapshot(row) for row in window]
    has_more = offset + len(items) < total_rows
    return {
        "items": items,
        "pageInfo": {
            "endCursor": encode_page_cursor(cursor_scope, offset + len(items)) if has_more else None,
            "hasNextPage": has_more,
        },
    }


def paginate_unit_campaign_pending(
    scope_base: str,
    unit_campaign_id: str,
    page: Optional[Mapping[str, Any]],
    compute_rows: Callable[[], List[Dict[str, Any]]],
) -> Dict[str, Any]:
    now_epoch = _epoch_now()
    snapshot_page = _read_unit_pending_snapshot_page(scope_base, unit_campaign_id, page, now_epoch)
    if snapshot_page is not None:
        return snapshot_page
    rows = compute_rows()
    snapshot_id = uuid.uuid4().hex
    cursor_scope = f"{scope_base}#{snapshot_id}"
    result = dict(paginate_page(rows, cursor_scope, page))
    if result["pageInfo"]["hasNextPage"]:
        _write_unit_pending_snapshot(unit_campaign_id, snapshot_id, rows, now_epoch)
    return result
