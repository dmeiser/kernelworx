import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Dict

from botocore.exceptions import ClientError

try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.auth import require_admin_mfa
    from utils.dynamodb import tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id
    from utils.logging import get_logger
    from utils.show_and_sell_sale_models import unit_price_cents
    from utils.unit_models import MAX_NAME_LENGTH
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.auth import require_admin_mfa
    from ..utils.dynamodb import tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id
    from ..utils.logging import get_logger
    from ..utils.show_and_sell_sale_models import unit_price_cents
    from ..utils.unit_models import MAX_NAME_LENGTH

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


def _parse_product_price(price: Any) -> Decimal:
    if price is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Valid product price is required")

    try:
        price_decimal = Decimal(str(price))
    except InvalidOperation, ValueError, TypeError:
        raise AppError(ErrorCode.INVALID_INPUT, "Product price must be a valid number")

    if not price_decimal.is_finite():
        raise AppError(ErrorCode.INVALID_INPUT, "Product price must be a valid number")

    if price_decimal < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "Valid product price is required")
    unit_price_cents(price_decimal)
    return price_decimal


def _validate_and_process_product(product: Dict[str, Any]) -> Dict[str, Any]:
    product_name = product.get("productName", "").strip()

    if not product_name:
        raise AppError(ErrorCode.INVALID_INPUT, "Product name is required")
    if len(product_name) > MAX_NAME_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, f"Product name must not exceed {MAX_NAME_LENGTH} characters")

    processed_product: Dict[str, Any] = {
        "productId": f"PRODUCT#{uuid.uuid4()}",
        "productName": product_name,
        "price": _parse_product_price(product.get("price")),
        "sortOrder": product.get("sortOrder", 0),
    }

    description = product.get("description", "").strip()
    if description:
        processed_product["description"] = description

    return processed_product


def _validate_catalog_input(catalog_input: Dict[str, Any]) -> tuple[str, bool, list[Dict[str, Any]]]:
    catalog_name = catalog_input.get("catalogName", "").strip()
    is_public = catalog_input.get("isPublic", True)
    products = catalog_input.get("products", [])

    if not catalog_name:
        raise AppError(ErrorCode.INVALID_INPUT, "Catalog name is required")
    if not products:
        raise AppError(ErrorCode.INVALID_INPUT, "Products array cannot be empty")

    return catalog_name, is_public, products


def _build_catalog_item(
    catalog_id: str,
    catalog_name: str,
    is_public: bool,
    caller_id: str,
    processed_products: list[Dict[str, Any]],
    now: str,
) -> Dict[str, Any]:
    return {
        "catalogId": catalog_id,
        "catalogName": catalog_name,
        "catalogType": "ADMIN_MANAGED",
        "ownerAccountId": ensure_account_id(caller_id),
        "isPublic": is_public,
        "isPublicStr": "true" if is_public else "false",
        "products": processed_products,
        "createdAt": now,
        "updatedAt": now,
    }


def _persist_catalog(catalog_item: Dict[str, Any], logger: Any) -> None:
    try:
        tables.catalogs.put_item(Item=catalog_item)
    except ClientError as e:
        logger.error("Failed to create catalog", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to create catalog")


def _require_admin_and_get_actor_sub(event: Dict[str, Any]) -> str:
    require_admin_mfa(event)

    caller_id = get_caller_id(event)
    if not caller_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Authentication required")

    return str(caller_id)


@with_error_handling(error_message="Failed to create catalog")
def create_managed_catalog(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    logger = get_logger(__name__)

    caller_id = _require_admin_and_get_actor_sub(event)

    arguments = event.get("arguments", {})
    catalog_input = arguments.get("input", {})

    catalog_name, is_public, products = _validate_catalog_input(catalog_input)

    catalog_id = f"CATALOG#{uuid.uuid4()}"
    now = datetime.now(timezone.utc).isoformat()

    processed_products = [_validate_and_process_product(product) for product in products]

    catalog_item = _build_catalog_item(catalog_id, catalog_name, is_public, caller_id, processed_products, now)

    _persist_catalog(catalog_item, logger)

    logger.info(
        "Created managed catalog",
        catalog_id=catalog_id,
        catalog_name=catalog_name,
        actor_sub=caller_id,
    )

    return catalog_item
