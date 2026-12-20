from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from .dynamodb import tables
from .errors import AppError, ErrorCode
from .mutations import wire_key
from .unit_models import normalize_required_text
from .unit_payment_models import (
    BUILTIN_PAYMENT_METHOD_IDS,
    BUILTIN_PAYMENT_METHODS,
    find_payment_by_id,
    version_and_owner_guard,
)

CUSTOM_METHOD_CODE_PREFIX = "CUSTOM:"

OTHER_DETAILS_MAX_CHARS = 250

BUILTIN_DISPLAY_NAMES: Mapping[str, str] = {
    str(method["paymentMethodId"]): str(method["displayName"]) for method in BUILTIN_PAYMENT_METHODS
}


def _refuse_unknown_method(text: str) -> str:
    raise AppError(
        ErrorCode.INVALID_INPUT,
        "paymentMethod.methodCode must be CASH, CHECK, OTHER, or CUSTOM:<paymentMethodId>.",
        details={"subcode": "UNKNOWN_PAYMENT_METHOD_CODE", "methodCode": text},
    )


def normalize_method_code(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "paymentMethod.methodCode is required; every sale records exactly one payment method.",
            details={"subcode": "PAYMENT_METHOD_REQUIRED"},
        )
    text = value.strip()
    if text.upper() in BUILTIN_PAYMENT_METHOD_IDS:
        return text.upper()
    if text.upper().startswith(CUSTOM_METHOD_CODE_PREFIX):
        payment_method_id = normalize_required_text(text[len(CUSTOM_METHOD_CODE_PREFIX) :], "paymentMethod.methodCode")
        return f"{CUSTOM_METHOD_CODE_PREFIX}{payment_method_id}"
    return _refuse_unknown_method(text)


def custom_method_id(method_code: str) -> Optional[str]:
    if method_code.startswith(CUSTOM_METHOD_CODE_PREFIX):
        return method_code[len(CUSTOM_METHOD_CODE_PREFIX) :]
    return None


def resolve_sale_payment(unit_id: str, method_code: str) -> Optional[Dict[str, Any]]:
    payment_method_id = custom_method_id(method_code)
    if payment_method_id is None:
        return None
    row = find_payment_by_id(unit_id, payment_method_id)
    return None if row is None else dict(row)


def _carries_details(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def normalize_other_details(method_code: str, value: Any) -> Optional[str]:
    if method_code != "OTHER":
        if _carries_details(value):
            raise AppError(
                ErrorCode.INVALID_INPUT,
                "paymentMethod.otherDetails is recorded only for the Other method.",
                details={"subcode": "OTHER_DETAILS_NOT_ALLOWED", "methodCode": method_code},
            )
        return None
    return normalize_required_text(value, "paymentMethod.otherDetails", OTHER_DETAILS_MAX_CHARS)


def _refuse_inactive_method(row: Mapping[str, Any]) -> None:
    raise AppError(
        ErrorCode.CONFLICT,
        "This payment method is no longer available for new sales. Reload and choose another.",
        details={
            "subcode": "PAYMENT_METHOD_NOT_ACTIVE",
            "paymentMethodId": str(row.get("paymentMethodId", "")),
            "displayName": str(row.get("displayName", "")),
        },
    )


def payment_method_condition_action(row: Mapping[str, Any]) -> Dict[str, Any]:
    guard = version_and_owner_guard(str(row["paymentMethodId"]), int(row["version"]))
    names = dict(guard["ExpressionAttributeNames"])
    values = dict(guard["ExpressionAttributeValues"])
    names["#isActive"] = "isActive"
    values[":isActive"] = {"BOOL": bool(row.get("isActive", True))}
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key({"pk": str(row["pk"]), "sk": str(row["sk"])}),
        "ConditionExpression": f"{guard['ConditionExpression']} AND #isActive = :isActive",
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
    }


def build_payment_method_snapshot(row: Mapping[str, Any], other_details: Optional[str]) -> Dict[str, Any]:
    return {
        "methodCode": f"{CUSTOM_METHOD_CODE_PREFIX}{row['paymentMethodId']}",
        "displayName": str(row["displayName"]),
        "otherDetails": other_details,
    }


def builtin_payment_method_snapshot(method_code: str, other_details: Optional[str]) -> Dict[str, Any]:
    return {"methodCode": method_code, "displayName": BUILTIN_DISPLAY_NAMES[method_code], "otherDetails": other_details}


def sale_payment_decision(
    *, unit_id: str, method_code: Any, other_details: Any = None, require_active: bool = True
) -> Dict[str, Any]:
    code = normalize_method_code(method_code)
    details = normalize_other_details(code, other_details)
    if custom_method_id(code) is None:
        return {"snapshot": builtin_payment_method_snapshot(code, details), "condition": None}

    row = resolve_sale_payment(unit_id, code)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit payment method not found")
    if require_active and not bool(row.get("isActive", True)):
        _refuse_inactive_method(row)
    return {"snapshot": build_payment_method_snapshot(row, details), "condition": payment_method_condition_action(row)}


def expected_cash_cents(payment_method_snapshot: Mapping[str, Any], total_cents: Any) -> int:
    cents = int(total_cents)
    if payment_method_snapshot.get("methodCode") != "CASH":
        return 0
    return cents
