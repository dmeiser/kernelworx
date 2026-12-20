from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Tuple

try:  # pragma: no cover
    from utils.appsync_types import as_float
    from utils.dynamodb import tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_campaign_id
    from utils.logging import get_logger, redact_secrets
    from utils.order_keys import build_order_id, parse_order_id
    from utils.tokens import constant_time_token_match
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import as_float
    from ..utils.dynamodb import tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_campaign_id
    from ..utils.logging import get_logger, redact_secrets
    from ..utils.order_keys import build_order_id, parse_order_id
    from ..utils.tokens import constant_time_token_match

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling

RECEIPT_UNAVAILABLE_MESSAGE = "Receipt not available"

RECEIPT_FIELD = "publicGetOrderReceipt"

RECEIPT_TTL_DAYS = 365


def _receipt_unavailable() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, RECEIPT_UNAVAILABLE_MESSAGE)


def _order_key(arguments: Dict[str, Any]) -> Tuple[str, str]:
    campaign_id = ensure_campaign_id(arguments.get("campaignId"))
    order_id = build_order_id(campaign_id, arguments.get("orderSuffix"))

    if not campaign_id or not order_id:
        raise _receipt_unavailable()

    return campaign_id, order_id


def _load_order(campaign_id: str, order_id: str) -> Dict[str, Any]:
    item = tables.orders.get_item(Key={"campaignId": campaign_id, "orderId": order_id}, ConsistentRead=True).get("Item")
    if not isinstance(item, dict):
        raise _receipt_unavailable()
    return item


def _token_matches(order: Dict[str, Any], submitted: Any) -> bool:
    stored = order.get("receiptToken")
    return bool(constant_time_token_match(stored, submitted))


def _embedded_campaign_matches(order: Dict[str, Any], campaign_id: str) -> bool:
    order_id = order.get("orderId")
    embedded = parse_order_id(order_id)
    if embedded is None:
        return False
    return bool(ensure_campaign_id(embedded[0]) == campaign_id)


def _order_within_ttl(order: Dict[str, Any]) -> bool:
    order_date_str = order.get("orderDate")
    if not isinstance(order_date_str, str) or not order_date_str:
        return False
    try:
        order_dt = datetime.fromisoformat(order_date_str.replace("Z", "+00:00"))
    except ValueError:
        return False
    if order_dt.tzinfo is None:
        order_dt = order_dt.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    delta = now - order_dt
    return delta.days < RECEIPT_TTL_DAYS


def _line_items(order: Dict[str, Any]) -> List[Dict[str, Any]]:
    shaped = []
    for item in order.get("lineItems") or []:
        if not isinstance(item, dict):
            continue
        product_id = item.get("productId")
        name = item.get("productName")
        quantity = as_float(item.get("quantity"))
        price = as_float(item.get("pricePerUnit"))
        subtotal = as_float(item.get("subtotal"))
        if not isinstance(product_id, str) or quantity is None or price is None or subtotal is None:
            continue
        shaped.append(
            {
                "productId": product_id,
                "productName": name if isinstance(name, str) else "",
                "quantity": int(quantity),
                "pricePerUnit": price,
                "subtotal": subtotal,
            }
        )
    return shaped


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _status(order: Dict[str, Any]) -> str:
    status = order.get("status")
    return status if status in ("NEW", "CONFIRMED") else "NEW"


def _build_receipt(event: Dict[str, Any]) -> Dict[str, Any]:
    logger = get_logger(__name__)
    arguments = event.get("arguments") or {}

    campaign_id, order_id = _order_key(arguments)
    order = _load_order(campaign_id, order_id)

    if not _token_matches(order, arguments.get("receiptToken")):
        raise _receipt_unavailable()
    if not _embedded_campaign_matches(order, campaign_id):
        raise _receipt_unavailable()
    if not _order_within_ttl(order):
        raise _receipt_unavailable()

    logger.info("Public order receipt served", order_id=order_id, line_items=len(order.get("lineItems") or []))

    return {
        "sellerName": _text(order.get("sellerName")),
        "orderId": order_id,
        "orderDate": _text(order.get("orderDate")),
        "lineItems": _line_items(order),
        "totalAmount": as_float(order.get("totalAmount")) or 0.0,
        "paymentMethodName": _text(order.get("paymentMethod")),
        "status": _status(order),
        "buyerFirstName": _text(order.get("customerFirstName")),
        "buyerLastName": _text(order.get("customerLastName")),
    }


def run_receipt(event: Dict[str, Any]) -> Dict[str, Any]:
    token = (event.get("arguments") or {}).get("receiptToken")
    try:
        return _build_receipt(event)
    except AppError:
        raise
    except Exception as exc:
        raise redact_secrets(exc, token if isinstance(token, str) else None) from None


@with_error_handling(error_message=RECEIPT_UNAVAILABLE_MESSAGE)
def handle_receipt(event: Dict[str, Any], context: Any) -> Any:
    return run_receipt(event)
