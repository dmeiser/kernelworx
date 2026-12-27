from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.dynamodb import EMAIL_SEARCH_KEY, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.validation import validate_unit_number
else:  # pragma: no cover
    try:
        from utils.dynamodb import EMAIL_SEARCH_KEY, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.validation import validate_unit_number
    except ModuleNotFoundError:
        from ..utils.dynamodb import EMAIL_SEARCH_KEY, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.validation import validate_unit_number

router = Router()

_ALLOWED_PROFILE_FIELDS = ("givenName", "familyName", "city", "state", "unitType", "unitNumber")


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _require_dict_body(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    return body


def _get_account_consistent(account_id: str) -> dict[str, Any] | None:
    response = tables.accounts.get_item(Key={"accountId": account_id}, ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def _get_or_create_account(account_id: str, claims: Mapping[str, Any]) -> dict[str, Any]:
    existing = _get_account_consistent(account_id)
    if existing is not None:
        return existing

    now = _utc_now_iso()
    email = claims.get("email")
    new_item: dict[str, Any] = {
        "accountId": account_id,
        "email": str(email) if isinstance(email, str) else "",
        "emailSearchKey": EMAIL_SEARCH_KEY,
        "preferences": {},
        "createdAt": now,
        "updatedAt": now,
    }
    try:
        tables.accounts.put_item(
            Item=new_item,
            ConditionExpression="attribute_not_exists(accountId)",
        )
        return new_item
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        reread = _get_account_consistent(account_id)
        return reread if reread is not None else new_item


def _float_to_decimal(value: float) -> Decimal:
    if not math.isfinite(value):
        raise AppError(ErrorCode.INVALID_INPUT, "Preferences numbers must be finite")
    return Decimal(str(value))


def _normalize_preference_dict(value: Mapping[str, Any]) -> dict[str, Any]:
    return {key: _normalize_preference_value(item) for key, item in value.items()}


def _normalize_preference_value(value: Any) -> Any:
    if isinstance(value, float):
        return _float_to_decimal(value)
    if isinstance(value, dict):
        return _normalize_preference_dict(value)
    if isinstance(value, list):
        return [_normalize_preference_value(item) for item in value]
    return value


def _validate_profile_unit_number(value: Any) -> int | None:
    if isinstance(value, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "unitNumber must be a valid integer")
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise AppError(ErrorCode.INVALID_INPUT, "unitNumber must be a valid integer")
        value = int(value)
    return validate_unit_number(value, required=False)


def _extract_profile_updates(body: Mapping[str, Any]) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    for field in _ALLOWED_PROFILE_FIELDS:
        if field not in body or body[field] is None:
            continue
        value = body[field]
        if field == "unitNumber":
            validated = _validate_profile_unit_number(value)
            if validated is not None:
                updates[field] = validated
        else:
            if not isinstance(value, str):
                raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a string")
            updates[field] = value.strip()
    if not updates:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "At least one field must be provided (givenName, familyName, city, state, unitType, or unitNumber)",
        )
    return updates


def _build_profile_update_params(updates: Mapping[str, Any]) -> tuple[str, dict[str, str], dict[str, Any]]:
    names: dict[str, str] = {"#updatedAt": "updatedAt"}
    values: dict[str, Any] = {":updatedAt": _utc_now_iso()}
    clauses = ["#updatedAt = :updatedAt"]
    for field, value in updates.items():
        names[f"#{field}"] = field
        values[f":{field}"] = value
        clauses.append(f"#{field} = :{field}")
    return f"SET {', '.join(clauses)}", names, values


def _build_display_name(account: Mapping[str, Any]) -> str:
    given = str(account.get("givenName") or "").strip()
    family = str(account.get("familyName") or "").strip()
    full_name = f"{given} {family}".strip()
    return full_name or str(account.get("email") or "")


@router.route("GET", "/api/v1/account/me", auth="cognito", require_mfa=False, cache_control="no-store")
@router.route("GET", "/api/ui/account/me", auth="cognito", require_mfa=False, cache_control="no-store")
def get_me(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    return json_response(_get_or_create_account(req.caller_account_id, req.claims))


@router.route(
    "GET",
    "/api/ui/account/shell",
    auth="cognito",
    require_mfa=False,
    cache_control="private, max-age=60, stale-while-revalidate=120",
)
def get_shell(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    account = _get_or_create_account(req.caller_account_id, req.claims)
    owned_count = int(
        tables.profiles.query(
            KeyConditionExpression=Key("ownerAccountId").eq(req.caller_account_id),
            Select="COUNT",
        ).get("Count", 0)
    )
    shared_count = int(
        tables.shares.query(
            IndexName="targetAccountId-index",
            KeyConditionExpression=Key("targetAccountId").eq(req.caller_account_id),
            Select="COUNT",
        ).get("Count", 0)
    )
    return json_response(
        {
            "accountId": req.caller_account_id,
            "email": str(account.get("email") or ""),
            "displayName": _build_display_name(account),
            "isAdmin": req.is_admin,
            "hasMfa": req.has_mfa,
            "ownedProfileCount": owned_count,
            "sharedProfileCount": shared_count,
        }
    )


@router.route("PATCH", "/api/v1/account/profile", auth="cognito", require_mfa=False, cache_control="no-store")
def update_profile(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    updates = _extract_profile_updates(_require_dict_body(req.json_body))
    update_expression, expression_names, expression_values = _build_profile_update_params(updates)
    try:
        response = tables.accounts.update_item(
            Key={"accountId": req.caller_account_id},
            UpdateExpression=update_expression,
            ExpressionAttributeNames=expression_names,
            ExpressionAttributeValues=expression_values,
            ConditionExpression="attribute_exists(accountId)",
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise AppError(ErrorCode.NOT_FOUND, "Account not found") from exc
        raise
    return json_response(response["Attributes"])


@router.route("PATCH", "/api/v1/account/preferences", auth="cognito", require_mfa=False, cache_control="no-store")
def update_preferences(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    body = _require_dict_body(req.json_body)
    if "paymentMethods" in body:
        raise AppError(ErrorCode.INVALID_INPUT, "paymentMethods must be managed via /api/v1/payments/methods")
    existing = _get_account_consistent(req.caller_account_id)
    if existing is None:
        raise AppError(ErrorCode.NOT_FOUND, "Account not found")

    read_prefs = existing.get("preferences")
    new_prefs = _normalize_preference_value(body)
    if isinstance(read_prefs, dict) and "paymentMethods" in read_prefs:
        new_prefs["paymentMethods"] = read_prefs["paymentMethods"]

    values: dict[str, Any] = {":preferences": new_prefs, ":updatedAt": _utc_now_iso()}
    if read_prefs is not None:
        condition = "attribute_exists(accountId) AND preferences = :readPrefs"
        values[":readPrefs"] = read_prefs
    else:
        condition = "attribute_exists(accountId) AND attribute_not_exists(preferences)"

    try:
        response = tables.accounts.update_item(
            Key={"accountId": req.caller_account_id},
            UpdateExpression="SET preferences = :preferences, updatedAt = :updatedAt",
            ExpressionAttributeValues=values,
            ConditionExpression=condition,
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise AppError(
                ErrorCode.CONFLICT,
                "Preferences were modified by another request. Please retry.",
            ) from exc
        raise
    return json_response(response["Attributes"])


lambda_handler = router.as_lambda_handler()
