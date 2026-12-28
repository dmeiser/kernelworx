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

from .ui_account import register_ui_routes, render_shell_html

router = Router()

_ALLOWED_PROFILE_FIELDS = ("givenName", "familyName", "city", "state", "unitType", "unitNumber")
_BOOL_PREF_VALUES: dict[str, bool] = {
    "true": True,
    "1": True,
    "on": True,
    "yes": True,
    "false": False,
    "0": False,
    "off": False,
    "no": False,
    "": False,
}


def _normalize_show_read_only(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = _BOOL_PREF_VALUES.get(value.strip().lower())
        if normalized is not None:
            return normalized
    raise AppError(ErrorCode.INVALID_INPUT, "showReadOnlyProfiles must be a boolean")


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


def _project_account(item: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k != "emailSearchKey"}


def _get_or_create_account(account_id: str, claims: Mapping[str, Any]) -> dict[str, Any]:
    existing = _get_account_consistent(account_id)
    if existing is not None:
        return existing

    now = _utc_now_iso()
    raw_email = claims.get("email")
    email = raw_email.strip() if isinstance(raw_email, str) else ""
    new_item: dict[str, Any] = {
        "accountId": account_id,
        "preferences": {},
        "createdAt": now,
        "updatedAt": now,
    }
    if email:
        new_item["email"] = email
        new_item["emailSearchKey"] = EMAIL_SEARCH_KEY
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


def _extract_unit_number_field(value: Any, updates: dict[str, Any], remove_fields: list[str]) -> None:
    if value is None or (isinstance(value, str) and not value.strip()):
        remove_fields.append("unitNumber")
        return
    validated = validate_unit_number(value, required=True)
    assert validated is not None
    updates["unitNumber"] = validated


def _extract_profile_updates(body: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    updates: dict[str, Any] = {}
    remove_fields: list[str] = []
    for field in _ALLOWED_PROFILE_FIELDS:
        if field not in body:
            continue
        value = body[field]
        if field == "unitNumber":
            _extract_unit_number_field(value, updates, remove_fields)
        elif value is not None:
            if not isinstance(value, str):
                raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a string")
            updates[field] = value.strip()
    if not updates and not remove_fields:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "At least one field must be provided (givenName, familyName, city, state, unitType, or unitNumber)",
        )
    return updates, remove_fields


def _build_profile_update_params(
    updates: Mapping[str, Any],
    remove_fields: list[str] | None = None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    names: dict[str, str] = {"#updatedAt": "updatedAt"}
    values: dict[str, Any] = {":updatedAt": _utc_now_iso()}
    clauses = ["#updatedAt = :updatedAt"]
    for field, value in updates.items():
        names[f"#{field}"] = field
        values[f":{field}"] = value
        clauses.append(f"#{field} = :{field}")
    expression = f"SET {', '.join(clauses)}"
    if remove_fields:
        remove_clauses = []
        for field in remove_fields:
            names[f"#{field}"] = field
            remove_clauses.append(f"#{field}")
        expression = f"{expression} REMOVE {', '.join(remove_clauses)}"
    return expression, names, values


def _build_display_name(account: Mapping[str, Any]) -> str:
    given = str(account.get("givenName") or "").strip()
    family = str(account.get("familyName") or "").strip()
    full_name = f"{given} {family}".strip()
    return full_name or str(account.get("email") or "")


@router.route("GET", "/api/v1/account/me", auth="cognito", require_mfa=False, cache_control="no-store")
@router.route("GET", "/api/ui/account/me", auth="cognito", require_mfa=False, cache_control="no-store")
def get_me(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    return json_response(_project_account(_get_or_create_account(req.caller_account_id, req.claims)))


@router.route(
    "GET",
    "/api/ui/account/shell",
    auth="cognito",
    require_mfa=False,
    cache_control="no-store",
)
def get_shell(req: HttpRequest) -> HttpResponse:
    if req.is_htmx:
        return render_shell_html(req)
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


def _apply_profile_update(account_id: str, body: Any) -> dict[str, Any]:
    updates, remove_fields = _extract_profile_updates(_require_dict_body(body))
    update_expression, expression_names, expression_values = _build_profile_update_params(updates, remove_fields)
    try:
        response = tables.accounts.update_item(
            Key={"accountId": account_id},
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
    return _project_account(response["Attributes"])


@router.route("PATCH", "/api/v1/account/profile", auth="cognito", require_mfa=False, cache_control="no-store")
def update_profile(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    return json_response(_apply_profile_update(req.caller_account_id, req.json_body))


def _apply_preferences_update(account_id: str, body: Any) -> dict[str, Any]:
    data = _require_dict_body(body)
    if "paymentMethods" in data:
        raise AppError(ErrorCode.INVALID_INPUT, "paymentMethods must be managed via /api/v1/payments/methods")
    existing = _get_account_consistent(account_id)
    if existing is None:
        raise AppError(ErrorCode.NOT_FOUND, "Account not found")

    read_prefs = existing.get("preferences")
    new_prefs = _normalize_preference_value(data)
    if "showReadOnlyProfiles" in new_prefs:
        new_prefs["showReadOnlyProfiles"] = _normalize_show_read_only(new_prefs["showReadOnlyProfiles"])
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
            Key={"accountId": account_id},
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
    return _project_account(response["Attributes"])


@router.route("PATCH", "/api/v1/account/preferences", auth="cognito", require_mfa=False, cache_control="no-store")
def update_preferences(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    return json_response(_apply_preferences_update(req.caller_account_id, req.json_body))


register_ui_routes(router)

lambda_handler = router.as_lambda_handler()
