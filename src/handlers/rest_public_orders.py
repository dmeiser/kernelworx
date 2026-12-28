from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.money import compute_line_subtotal_cents, parse_stored_cents
    from src.storage.uow import TransactUnitOfWork
    from src.utils.dynamodb import TRANSIENT_ERROR_CODES, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.ids import ensure_campaign_id, ensure_profile_id, strip_prefix
    from src.utils.logging import get_logger, redact_secrets
    from src.utils.order_keys import build_order_id
    from src.utils.payment_methods import RESERVED_NAMES
    from src.utils.tokens import constant_time_token_match
else:  # pragma: no cover
    try:
        from domain.money import compute_line_subtotal_cents, parse_stored_cents
        from storage.uow import TransactUnitOfWork
        from utils.dynamodb import TRANSIENT_ERROR_CODES, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.ids import ensure_campaign_id, ensure_profile_id, strip_prefix
        from utils.logging import get_logger, redact_secrets
        from utils.order_keys import build_order_id
        from utils.payment_methods import RESERVED_NAMES
        from utils.tokens import constant_time_token_match
    except ModuleNotFoundError:
        from ..domain.money import compute_line_subtotal_cents, parse_stored_cents
        from ..storage.uow import TransactUnitOfWork
        from ..utils.dynamodb import TRANSIENT_ERROR_CODES, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.ids import ensure_campaign_id, ensure_profile_id, strip_prefix
        from ..utils.logging import get_logger, redact_secrets
        from ..utils.order_keys import build_order_id
        from ..utils.payment_methods import RESERVED_NAMES
        from ..utils.tokens import constant_time_token_match

from .public_order_emails import SEND_ORDER_EMAILS_OPERATION, handle_send_order_emails
from .public_orders_offer import (
    _load_campaign,
    _load_catalog,
    _load_profile,
    _public_payment_methods,
    _settings_blob,
    _sort_key,
    _stored_methods,
)
from .public_orders_receipt import _embedded_campaign_matches, _order_within_ttl
from .rest_campaigns_orders import _ASCII_ZIP_RE, resolve_active_unit_origin
from .ui_public_orders import (
    parse_buyer_order_body,
    render_offer_htmx,
    render_order_success_htmx,
    render_receipt_error_htmx,
    render_receipt_htmx,
    render_submit_error_htmx,
    render_unavailable_htmx,
)

PUBLIC_ORDER_CAP = 500
OFFER_UNAVAILABLE_MESSAGE = "Offer not available"
RECEIPT_UNAVAILABLE_MESSAGE = "Receipt not available"
LIMIT_EXCEEDED_MESSAGE = "Too many orders; please try again shortly"
METHOD_UNAVAILABLE_MESSAGE = "Payment method is not available for this seller"

MAX_NAME_LENGTH = 100
MAX_NOTES_LENGTH = 500
MAX_EMAIL_LENGTH = 254
MAX_ADDRESS_FIELD_LENGTH = 400
MAX_LINE_ITEMS = 20
MAX_QUANTITY = 999
MAX_PRODUCT_ID_LENGTH = 200

WINDOW_SECONDS = 60
MAX_CREATES_PER_WINDOW = 5
THROTTLE_TTL_PADDING_SECONDS = 120

_ADDRESS_FIELDS = ("street", "city", "state", "zipCode")
_TRANSIENT_CLIENT_ERROR_CODES = TRANSIENT_ERROR_CODES | {"TransactionConflictException"}
_OFFER_HTMX_ERROR_STATUS = {
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.PUBLIC_ORDER_LIMIT_EXCEEDED: 429,
    ErrorCode.RATE_LIMIT_EXCEEDED: 429,
    ErrorCode.RESOURCE_BUSY: 503,
}
_FORBIDDEN_PRICE_FIELDS = frozenset(
    {
        "price",
        "pricePerUnit",
        "priceCents",
        "pricePerUnitCents",
        "subtotal",
        "subtotalCents",
        "totalAmount",
        "totalAmountCents",
    }
)

router = Router()
lambda_handler = router.as_lambda_handler()


def _offer_unavailable() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, OFFER_UNAVAILABLE_MESSAGE)


def _receipt_unavailable() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, RECEIPT_UNAVAILABLE_MESSAGE)


def _limit_exceeded() -> AppError:
    return AppError(ErrorCode.PUBLIC_ORDER_LIMIT_EXCEEDED, LIMIT_EXCEEDED_MESSAGE)


def _method_unavailable() -> AppError:
    return AppError(ErrorCode.INVALID_INPUT, METHOD_UNAVAILABLE_MESSAGE)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, (int, Decimal)) and not isinstance(value, bool):
        return int(value)
    return None


def _confirm_public_campaign(raw_campaign_id: str, token: str) -> tuple[dict[str, Any], str]:
    db_campaign_id = ensure_campaign_id(raw_campaign_id)
    if not db_campaign_id or "#" in strip_prefix(db_campaign_id):
        raise _offer_unavailable()
    logger = get_logger(__name__)
    campaign = _load_campaign(db_campaign_id, logger)
    blob = _settings_blob(campaign)
    if blob.get("enabled") is not True:
        raise _offer_unavailable()
    if not constant_time_token_match(blob.get("token"), token):
        logger.error("PUBLIC_ORDER_TOKEN_MISMATCH")
        raise _offer_unavailable()
    return campaign, db_campaign_id


def _campaign_count(campaign: dict[str, Any]) -> int:
    return max(0, _int_or_none(campaign.get("publicOrderCount")) or 0)


def _offer_product(item: dict[str, Any]) -> dict[str, Any] | None:
    product_id = item.get("productId")
    name = item.get("productName")
    if not isinstance(product_id, str) or not product_id or not isinstance(name, str):
        return None
    return {
        "productId": product_id,
        "productName": name,
        "priceCents": parse_stored_cents(item.get("priceCents")),
        "description": item.get("description") if isinstance(item.get("description"), str) else None,
        "sortOrder": _int_or_none(item.get("sortOrder")),
    }


def _offer_products(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    raw = catalog.get("products")
    items = [entry for entry in raw if isinstance(entry, dict)] if isinstance(raw, list) else []
    items.sort(key=_sort_key)
    shaped: list[dict[str, Any]] = []
    for item in items:
        product = _offer_product(item)
        if product is not None:
            shaped.append(product)
    return shaped


def _offer_payload(
    campaign: dict[str, Any], db_campaign_id: str, profile: dict[str, Any], catalog: dict[str, Any]
) -> dict[str, Any]:
    count = _campaign_count(campaign)
    seller_name = _text(profile.get("sellerName"))
    return {
        "sellerName": seller_name,
        "campaignId": strip_prefix(db_campaign_id),
        "campaignName": _text(campaign.get("campaignName")),
        "products": _offer_products(catalog),
        "paymentMethods": _public_payment_methods(profile, _settings_blob(campaign), get_logger(__name__)),
        "remainingOrders": max(0, PUBLIC_ORDER_CAP - count),
        "isSoldOut": count >= PUBLIC_ORDER_CAP,
    }


def _load_offer_payload(request: HttpRequest, token: str) -> dict[str, Any]:
    campaign, db_campaign_id = _confirm_public_campaign(request.path_params["campaignId"], token)
    profile_id = ensure_profile_id(campaign.get("profileId"))
    if not profile_id:
        raise _offer_unavailable()
    profile = _load_profile(profile_id, get_logger(__name__))
    catalog = _load_catalog(campaign)
    return _offer_payload(campaign, db_campaign_id, profile, catalog)


def _is_htmx(request: HttpRequest) -> bool:
    return bool(getattr(request, "is_htmx", False))


def _is_transient_client_error(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code", "") in _TRANSIENT_CLIENT_ERROR_CODES


def _handle_client_error(
    request: HttpRequest,
    exc: ClientError,
    secret: str,
    on_htmx_busy: Callable[[AppError], HttpResponse],
) -> HttpResponse:
    scrubbed = redact_secrets(exc, secret)
    if _is_htmx(request) and _is_transient_client_error(exc):
        return on_htmx_busy(AppError(ErrorCode.RESOURCE_BUSY, "Service is temporarily busy"))
    raise scrubbed from None


def _get_offer(request: HttpRequest) -> HttpResponse:
    token = request.path_params["token"]
    try:
        payload = _load_offer_payload(request, token)
        return render_offer_htmx(payload, token) if _is_htmx(request) else json_response(payload)
    except AppError as exc:
        if _is_htmx(request):
            status = _OFFER_HTMX_ERROR_STATUS.get(exc.error_code)
            if status is not None:
                return render_unavailable_htmx(status_code=status)
        raise
    except ClientError as exc:
        return _handle_client_error(request, exc, token, lambda _err: render_unavailable_htmx(status_code=503))
    except Exception as exc:
        raise redact_secrets(exc, token) from None


def _mapping(value: Any, message: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise AppError(ErrorCode.INVALID_INPUT, message)
    return value


def _reject_price_fields(mapping: dict[str, Any]) -> None:
    if _FORBIDDEN_PRICE_FIELDS & mapping.keys():
        raise AppError(ErrorCode.INVALID_INPUT, "Client-supplied prices or totals are not accepted")


def _validate_name(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is required")
    trimmed = value.strip()
    if not 1 <= len(trimmed) <= MAX_NAME_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be between 1 and {MAX_NAME_LENGTH} characters")
    return trimmed


def _digits_only(value: str) -> str:
    return "".join(ch for ch in value if "0" <= ch <= "9")


def _normalize_us_phone(raw: str) -> str:
    digits = _digits_only(raw)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise AppError(ErrorCode.INVALID_INPUT, "Phone number must be a valid 10-digit US number")
    return f"+1{digits}"


def _validate_phone(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Phone number must be a string")
    if not value.strip():
        return None
    return _normalize_us_phone(value)


def _address_field(data: dict[str, Any], field: str) -> str:
    raw = data.get(field)
    if not isinstance(raw, str) or not raw.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Address is missing required fields")
    cleaned = raw.strip()
    if len(cleaned) > MAX_ADDRESS_FIELD_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, f"Address fields must be at most {MAX_ADDRESS_FIELD_LENGTH} characters")
    return cleaned


def _validate_address(value: Any) -> dict[str, str] | None:
    if value is None:
        return None
    data = _mapping(value, "Address must be an object")
    address = {field: _address_field(data, field) for field in _ADDRESS_FIELDS}
    if not _ASCII_ZIP_RE.fullmatch(address["zipCode"]):
        raise AppError(ErrorCode.INVALID_INPUT, "ZIP code must be 5 or 9 digits")
    return address


def _email_domain_valid(domain: str) -> bool:
    labels = domain.split(".")
    return len(labels) >= 2 and all(labels)


def _email_shape_valid(email: str) -> bool:
    parts = email.split("@")
    if len(parts) != 2 or not parts[0]:
        return False
    return _email_domain_valid(parts[1])


def _validate_email(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > MAX_EMAIL_LENGTH or not _email_shape_valid(value.strip()):
        raise AppError(ErrorCode.INVALID_INPUT, "Email address is not valid")
    return value.strip()


def _validate_notes(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > MAX_NOTES_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, f"Notes must be at most {MAX_NOTES_LENGTH} characters")
    return value


def _validate_quantity(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_QUANTITY:
        raise AppError(ErrorCode.INVALID_INPUT, f"Quantity must be an integer between 1 and {MAX_QUANTITY}")
    return value


def _validate_line_item(item: Any) -> dict[str, Any]:
    data = _mapping(item, "Line items must carry a product id and a quantity")
    _reject_price_fields(data)
    product_id = data.get("productId")
    if not isinstance(product_id, str) or not 1 <= len(product_id) <= MAX_PRODUCT_ID_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, f"Product id must be between 1 and {MAX_PRODUCT_ID_LENGTH} characters")
    return {"productId": product_id, "quantity": _validate_quantity(data.get("quantity"))}


def _validate_line_items(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_LINE_ITEMS:
        raise AppError(ErrorCode.INVALID_INPUT, f"Order must have between 1 and {MAX_LINE_ITEMS} line items")
    return [_validate_line_item(item) for item in value]


def _validate_payment_method(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method is required")
    return value.strip()


def _validate_buyer_order(body: Any) -> dict[str, Any]:
    data = _mapping(body, "Order input is required")
    _reject_price_fields(data)
    if data.get("acknowledgementsAccepted") is not True:
        raise AppError(ErrorCode.INVALID_INPUT, "The public order terms must be accepted")
    first_name = _validate_name(data.get("firstName"), "First name")
    last_name = _validate_name(data.get("lastName"), "Last name")
    payment_method = _validate_payment_method(data.get("paymentMethod"))
    phone = _validate_phone(data.get("phone"))
    address = _validate_address(data.get("address"))
    if not phone and address is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Please provide a phone number or a complete address")
    return {
        "firstName": first_name,
        "lastName": last_name,
        "paymentMethod": payment_method,
        "phone": phone,
        "address": address,
        "email": _validate_email(data.get("email")),
        "notes": _validate_notes(data.get("notes")),
        "lineItems": _validate_line_items(data.get("lineItems")),
    }


def _allowlist_keys(blob: dict[str, Any]) -> set[str]:
    allowed = blob.get("allowedPaymentMethods")
    if not isinstance(allowed, list):
        return set()
    return {name.strip().lower() for name in allowed if isinstance(name, str)}


def _verify_payment_method(profile: dict[str, Any], blob: dict[str, Any], payment_method: str) -> None:
    key = payment_method.lower()
    if key not in _allowlist_keys(blob):
        raise _method_unavailable()
    if key in RESERVED_NAMES:
        return
    if key not in _stored_methods(profile.get("ownerAccountId")):
        raise _method_unavailable()


def _catalog_products_map(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = catalog.get("products")
    items = raw if isinstance(raw, list) else []
    return {p["productId"]: p for p in items if isinstance(p, dict) and isinstance(p.get("productId"), str)}


def _price_line(products: dict[str, dict[str, Any]], line: dict[str, Any]) -> tuple[dict[str, Any], int]:
    product_id = line["productId"]
    quantity = line["quantity"]
    product = products.get(product_id)
    if product is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Product {product_id} not found in catalog")
    price_cents = parse_stored_cents(product.get("priceCents"))
    subtotal_cents = compute_line_subtotal_cents(price_cents, quantity)
    shaped = {
        "lineItemId": str(uuid.uuid4()),
        "productId": product_id,
        "productName": _text(product.get("productName")),
        "quantity": quantity,
        "pricePerUnitCents": price_cents,
        "subtotalCents": subtotal_cents,
        "fulfilledQuantity": 0,
    }
    return shaped, subtotal_cents


def _price_lines(catalog: dict[str, Any], lines: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    products = _catalog_products_map(catalog)
    priced: list[dict[str, Any]] = []
    total_cents = 0
    for line in lines:
        shaped, subtotal = _price_line(products, line)
        priced.append(shaped)
        total_cents += subtotal
    return priced, total_cents


def _optional_contact_fields(order_input: dict[str, Any]) -> dict[str, Any]:
    mapping = {
        "customerEmail": order_input["email"],
        "customerPhone": order_input["phone"],
        "customerAddress": order_input["address"],
        "notes": order_input["notes"],
    }
    return {key: value for key, value in mapping.items() if value is not None}


def _build_order_item(
    campaign: dict[str, Any],
    profile: dict[str, Any],
    db_campaign_id: str,
    catalog: dict[str, Any],
    order_input: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    suffix = str(uuid.uuid4())
    order_id = f"ORDER#{strip_prefix(db_campaign_id)}#{suffix}"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    priced_lines, total_cents = _price_lines(catalog, order_input["lineItems"])
    item = {
        "campaignId": db_campaign_id,
        "orderId": order_id,
        "orderSortKey": f"{now}#{order_id}",
        "profileId": campaign.get("profileId"),
        "customerName": f"{order_input['firstName']} {order_input['lastName']}",
        "customerFirstName": order_input["firstName"],
        "customerLastName": order_input["lastName"],
        "sellerName": _text(profile.get("sellerName")),
        "orderDate": now,
        "paymentMethod": order_input["paymentMethod"],
        "lineItems": priced_lines,
        "totalAmountCents": total_cents,
        "orderSource": "PUBLIC",
        "status": "NEW",
        "receiptToken": secrets.token_urlsafe(24),
        "fulfillmentVersion": 0,
        "fulfillments": [],
        "createdAt": now,
        "updatedAt": now,
        **_optional_contact_fields(order_input),
        **resolve_active_unit_origin(db_campaign_id, campaign),
    }
    return item, suffix


def _enforce_create_throttle(token: str) -> None:
    window_start = (int(time.time()) // WINDOW_SECONDS) * WINDOW_SECONDS
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    try:
        tables.public_order_throttles.update_item(
            Key={"key": f"{token_hash}#{window_start}"},
            UpdateExpression="ADD #cnt :one SET #expiresAt = :expiresAt",
            ConditionExpression="attribute_not_exists(#cnt) OR #cnt < :limit",
            ExpressionAttributeNames={"#cnt": "cnt", "#expiresAt": "expiresAt"},
            ExpressionAttributeValues={
                ":one": 1,
                ":expiresAt": window_start + THROTTLE_TTL_PADDING_SECONDS,
                ":limit": MAX_CREATES_PER_WINDOW,
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code", "") != "ConditionalCheckFailedException":
            raise
        get_logger(__name__).warning("PUBLIC_ORDER_CAP_REJECTED")
        raise _limit_exceeded() from None


def _fresh_offer_matches(campaign: dict[str, Any], token: str) -> bool:
    fresh = tables.campaigns.get_item(
        Key={"profileId": campaign.get("profileId"), "campaignId": campaign.get("campaignId")},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(fresh, dict):
        return False
    blob = _settings_blob(fresh)
    return (
        fresh.get("isActive") is not False
        and blob.get("enabled") is True
        and bool(constant_time_token_match(blob.get("token"), token))
    )


def _commit_order_transaction(
    campaign: dict[str, Any], order_item: dict[str, Any], token: str, order_amount_cents: int
) -> None:
    uow = TransactUnitOfWork()
    uow.put(tables.orders.name, order_item, condition_expression="attribute_not_exists(orderId)")
    uow.update(
        tables.campaigns.name,
        {"profileId": campaign.get("profileId"), "campaignId": campaign.get("campaignId")},
        "ADD #poCount :one, #totOrders :one, #totRevCents :rev",
        condition_expression=(
            "publicOrders.enabled = :true AND publicOrders.#tok = :tok "
            "AND (attribute_not_exists(isActive) OR isActive = :true) "
            "AND (attribute_not_exists(#poCount) OR #poCount < :cap)"
        ),
        expression_attribute_names={
            "#poCount": "publicOrderCount",
            "#totOrders": "totalOrders",
            "#totRevCents": "totalRevenueCents",
            "#tok": "token",
        },
        expression_attribute_values={
            ":one": 1,
            ":rev": order_amount_cents,
            ":true": True,
            ":tok": token,
            ":cap": PUBLIC_ORDER_CAP,
        },
    )
    try:
        uow.commit()
    except AppError as exc:
        if exc.error_code != ErrorCode.CONFLICT:
            raise
        if not _fresh_offer_matches(campaign, token):
            raise _offer_unavailable() from None
        get_logger(__name__).warning("PUBLIC_ORDER_CAP_REJECTED")
        raise _limit_exceeded() from None


def _send_emails_best_effort(
    order_item: dict[str, Any], profile: dict[str, Any], campaign: dict[str, Any], receipt_url: str, context: Any
) -> bool:
    payload = {
        "operation": SEND_ORDER_EMAILS_OPERATION,
        "order": order_item,
        "ownerAccountId": profile.get("ownerAccountId"),
        "campaignName": campaign.get("campaignName"),
        "receiptUrl": receipt_url,
    }
    try:
        result = handle_send_order_emails(payload, context)
    except Exception:
        return False
    return isinstance(result, dict) and result.get("confirmationEmailSent") is True


def _execute_create_order(request: HttpRequest, token: str) -> tuple[dict[str, Any], str, bool, bool]:
    raw_body = parse_buyer_order_body(request) if _is_htmx(request) else request.json_body
    order_input = _validate_buyer_order(raw_body)
    campaign, db_campaign_id = _confirm_public_campaign(request.path_params["campaignId"], token)
    if _campaign_count(campaign) >= PUBLIC_ORDER_CAP:
        get_logger(__name__).warning("PUBLIC_ORDER_CAP_REJECTED")
        raise _limit_exceeded()
    _enforce_create_throttle(token)
    profile_id = ensure_profile_id(campaign.get("profileId"))
    if not profile_id:
        raise _offer_unavailable()
    profile = _load_profile(profile_id, get_logger(__name__))
    _verify_payment_method(profile, _settings_blob(campaign), order_input["paymentMethod"])
    catalog = _load_catalog(campaign)
    order_item, suffix = _build_order_item(campaign, profile, db_campaign_id, catalog, order_input)
    _commit_order_transaction(campaign, order_item, token, order_item["totalAmountCents"])
    receipt_url = f"/r/{strip_prefix(db_campaign_id)}/{suffix}/{order_item['receiptToken']}"
    confirmation_sent = _send_emails_best_effort(order_item, profile, campaign, receipt_url, None)
    return order_item, receipt_url, bool(order_input["email"]), confirmation_sent


def _create_order(request: HttpRequest) -> HttpResponse:
    token = request.path_params["token"]
    try:
        order_item, receipt_url, email_provided, confirmation_sent = _execute_create_order(request, token)
        if _is_htmx(request):
            return render_order_success_htmx(order_item, receipt_url, confirmation_sent)
        return json_response(
            {
                "orderId": order_item["orderId"],
                "receiptUrl": receipt_url,
                "totalAmountCents": order_item["totalAmountCents"],
                "buyerEmailProvided": email_provided,
                "confirmationEmailSent": confirmation_sent,
            },
            status_code=201,
        )
    except AppError as exc:
        if _is_htmx(request):
            return render_submit_error_htmx(exc)
        raise
    except ClientError as exc:
        return _handle_client_error(request, exc, token, render_submit_error_htmx)
    except Exception as exc:
        raise redact_secrets(exc, token) from None


def _receipt_line_items(order: dict[str, Any]) -> list[dict[str, Any]]:
    raw = order.get("lineItems")
    items = raw if isinstance(raw, list) else []
    shaped: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            shaped.append(
                {
                    "productId": _text(item.get("productId")),
                    "productName": _text(item.get("productName")),
                    "quantity": int(item.get("quantity") or 0),
                    "pricePerUnitCents": parse_stored_cents(item.get("pricePerUnitCents")),
                    "subtotalCents": parse_stored_cents(item.get("subtotalCents")),
                }
            )
    return shaped


def _receipt_status(order: dict[str, Any]) -> str:
    status = order.get("status")
    return status if status in ("NEW", "CONFIRMED") else "NEW"


def _receipt_payload(order: dict[str, Any], order_id: str) -> dict[str, Any]:
    return {
        "sellerName": _text(order.get("sellerName")),
        "orderId": order_id,
        "orderDate": _text(order.get("orderDate")),
        "lineItems": _receipt_line_items(order),
        "totalAmountCents": parse_stored_cents(order.get("totalAmountCents")),
        "paymentMethodName": _text(order.get("paymentMethod")),
        "status": _receipt_status(order),
        "buyerFirstName": _text(order.get("customerFirstName")),
        "buyerLastName": _text(order.get("customerLastName")),
    }


def _load_receipt_payload(request: HttpRequest, receipt_token: str) -> dict[str, Any]:
    campaign_id = ensure_campaign_id(request.path_params["campaignId"])
    order_id = build_order_id(campaign_id, request.path_params["orderSuffix"])
    if not campaign_id or not order_id:
        raise _receipt_unavailable()
    order = tables.orders.get_item(Key={"campaignId": campaign_id, "orderId": order_id}, ConsistentRead=True).get(
        "Item"
    )
    if not isinstance(order, dict) or not constant_time_token_match(order.get("receiptToken"), receipt_token):
        raise _receipt_unavailable()
    if not _embedded_campaign_matches(order, campaign_id) or not _order_within_ttl(order):
        raise _receipt_unavailable()
    return _receipt_payload(order, order_id)


def _get_receipt(request: HttpRequest) -> HttpResponse:
    receipt_token = request.path_params["receiptToken"]
    try:
        payload = _load_receipt_payload(request, receipt_token)
        return render_receipt_htmx(payload) if _is_htmx(request) else json_response(payload)
    except AppError as exc:
        if _is_htmx(request):
            return render_receipt_error_htmx(request, exc)
        raise
    except ClientError as exc:
        return _handle_client_error(request, exc, receipt_token, lambda err: render_receipt_error_htmx(request, err))
    except Exception as exc:
        raise redact_secrets(exc, receipt_token) from None


router.route("GET", "/api/public/offers/{campaignId}/{token}", auth="public", cache_control="no-store")(_get_offer)
router.route("POST", "/api/public/offers/{campaignId}/{token}/orders", auth="public", cache_control="no-store")(
    _create_order
)
router.route(
    "GET", "/api/public/receipts/{campaignId}/{orderSuffix}/{receiptToken}", auth="public", cache_control="no-store"
)(_get_receipt)
