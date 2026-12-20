from typing import Any, Dict

try:  # pragma: no cover
    from handlers.public_order_emails import SEND_ORDER_EMAILS_OPERATION, handle_send_order_emails
    from handlers.public_orders_receipt import RECEIPT_FIELD, handle_receipt
    from utils.errors import AppError, ErrorCode
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.errors import AppError, ErrorCode
    from .public_order_emails import SEND_ORDER_EMAILS_OPERATION, handle_send_order_emails
    from .public_orders_receipt import RECEIPT_FIELD, handle_receipt


def route(event: Dict[str, Any], context: Any) -> Any:
    if event.get("operation") == SEND_ORDER_EMAILS_OPERATION:
        return handle_send_order_emails(event, context)

    from .public_orders_offer import OFFER_FIELD, _run_guarded

    field_name = (event.get("info") or {}).get("fieldName", "")
    if field_name == RECEIPT_FIELD:
        return handle_receipt(event, context)
    if field_name != OFFER_FIELD:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"Unsupported operation: {field_name}")
    return _run_guarded(event)
