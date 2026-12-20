from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, cast

from boto3.dynamodb.conditions import Key

try:  # pragma: no cover
    from utils.appsync_types import as_float
    from utils.dynamodb import tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import (
        ensure_account_id,
        ensure_campaign_id,
        ensure_catalog_id,
        ensure_profile_id,
        strip_prefix,
    )
    from utils.logging import get_logger, redact_secrets
    from utils.payment_methods import RESERVED_NAMES, generate_presigned_get_url
    from utils.tokens import constant_time_token_match
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import as_float
    from ..utils.dynamodb import tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import (
        ensure_account_id,
        ensure_campaign_id,
        ensure_catalog_id,
        ensure_profile_id,
        strip_prefix,
    )
    from ..utils.logging import get_logger, redact_secrets
    from ..utils.payment_methods import RESERVED_NAMES, generate_presigned_get_url
    from ..utils.tokens import constant_time_token_match

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling

from .public_orders_router import route as _route  # noqa: E402

QR_URL_EXPIRY_SECONDS = 900

OFFER_UNAVAILABLE_MESSAGE = "Offer not available"

OFFER_FIELD = "publicGetOrderOffer"

handler = with_error_handling(error_message=OFFER_UNAVAILABLE_MESSAGE)(_route)


def _offer_unavailable() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, OFFER_UNAVAILABLE_MESSAGE)


def _load_campaign(db_campaign_id: str, logger: Any) -> Dict[str, Any]:
    response = tables.campaigns.query(
        IndexName="campaignId-index",
        KeyConditionExpression="campaignId = :campaignId",
        ExpressionAttributeValues={":campaignId": db_campaign_id},
        Limit=2,
    )
    items = [item for item in response.get("Items", []) if isinstance(item, dict)]
    if not items:
        logger.info("No campaignId-index projection", campaign_id=db_campaign_id)
        raise _offer_unavailable()
    if len(items) > 1:
        logger.warning("Ambiguous campaignId-index projection", campaign_id=db_campaign_id, projections=len(items))
        raise _offer_unavailable()

    candidate = items[0]
    profile_id = candidate.get("profileId")
    if not isinstance(profile_id, str) or not profile_id:
        raise _offer_unavailable()

    confirmed = tables.campaigns.get_item(
        Key={"profileId": profile_id, "campaignId": db_campaign_id},
        ConsistentRead=True,
    )
    campaign = confirmed.get("Item")
    if not isinstance(campaign, dict) or not _campaign_is_active(campaign):
        raise _offer_unavailable()
    return campaign


def _profile_projections(db_profile_id: str) -> List[Dict[str, Any]]:
    response = tables.profiles.query(
        IndexName="profileId-index",
        KeyConditionExpression=Key("profileId").eq(db_profile_id),
    )
    items = response.get("Items", [])
    return [item for item in items if isinstance(item, dict)]


def _consistent_profile(owner_account_id: Optional[str], db_profile_id: str) -> Optional[Dict[str, Any]]:
    if not owner_account_id:
        return None
    response = tables.profiles.get_item(
        Key={"ownerAccountId": owner_account_id, "profileId": db_profile_id},
        ConsistentRead=True,
    )
    item = response.get("Item")
    return item if isinstance(item, dict) else None


def _resolve_ambiguous_projection(
    projections: List[Dict[str, Any]], db_profile_id: str, logger: Any
) -> Optional[Dict[str, Any]]:
    owners = {str(item.get("ownerAccountId")) for item in projections if item.get("ownerAccountId")}
    confirmed = [profile for profile in (_consistent_profile(owner, db_profile_id) for owner in owners) if profile]
    if len(confirmed) != 1:
        logger.warning(
            "Ambiguous profileId-index projection",
            profile_id=db_profile_id,
            projections=len(projections),
            confirmed=len(confirmed),
        )
        return None
    return confirmed[0]


def _load_profile(db_profile_id: str, logger: Any) -> Dict[str, Any]:
    projections = _profile_projections(db_profile_id)
    if not projections:
        raise _offer_unavailable()

    if len(projections) == 1:
        profile = _consistent_profile(projections[0].get("ownerAccountId"), db_profile_id)
    else:
        profile = _resolve_ambiguous_projection(projections, db_profile_id, logger)

    if profile is None:
        raise _offer_unavailable()
    return profile


def _settings_blob(campaign: Dict[str, Any]) -> Dict[str, Any]:
    blob = campaign.get("publicOrders")
    return blob if isinstance(blob, dict) else {}


def _token_matches(blob: Dict[str, Any], token: Any) -> bool:
    if blob.get("enabled") is not True:
        return False
    stored = blob.get("token")
    return bool(constant_time_token_match(stored, token))


def _campaign_is_active(campaign: Dict[str, Any]) -> bool:
    value = campaign.get("isActive")
    return True if value is None else value is True


def _load_catalog(campaign: Dict[str, Any]) -> Dict[str, Any]:
    catalog_id = ensure_catalog_id(campaign.get("catalogId"))
    if not catalog_id:
        raise _offer_unavailable()

    response = tables.catalogs.get_item(Key={"catalogId": catalog_id})
    catalog = response.get("Item")
    if not isinstance(catalog, dict) or catalog.get("isDeleted") is True:
        raise _offer_unavailable()
    return catalog


def _as_int(value: Any) -> Optional[int]:
    number = as_float(value)
    return None if number is None else int(number)


def _sort_key(product: Dict[str, Any]) -> Tuple[int, float]:
    order = as_float(product.get("sortOrder"))
    return (0, order) if order is not None else (1, 0.0)


def _public_product(product: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    product_id = product.get("productId")
    name = product.get("productName")
    if not isinstance(product_id, str) or not product_id or not isinstance(name, str):
        return None
    price = as_float(product.get("price"))
    if price is None:
        return None

    description = product.get("description")
    return {
        "productId": product_id,
        "productName": name,
        "price": price,
        "description": description if isinstance(description, str) else None,
        "sortOrder": _as_int(product.get("sortOrder")),
    }


def _public_products(catalog: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = catalog.get("products")
    products = [item for item in (raw or []) if isinstance(item, dict)]
    products.sort(key=_sort_key)
    return [shaped for shaped in (_public_product(product) for product in products) if shaped]


def _stored_methods(owner_account_id: Any) -> Dict[str, Dict[str, Any]]:
    account_id = ensure_account_id(owner_account_id) if isinstance(owner_account_id, str) else None
    if not account_id:
        return {}
    response = tables.accounts.get_item(Key={"accountId": account_id})
    account = response.get("Item")
    preferences = account.get("preferences") if isinstance(account, dict) else None
    methods = preferences.get("paymentMethods") if isinstance(preferences, dict) else None

    by_name: Dict[str, Dict[str, Any]] = {}
    for method in methods or []:
        if isinstance(method, dict) and isinstance(method.get("name"), str):
            by_name.setdefault(method["name"].strip().lower(), method)
    return by_name


def _extract_s3_key(value: str) -> str:
    if not value.startswith("http"):
        return value
    path_start = value.find("/", 8)
    return value[path_start + 1 :] if path_start > 0 else value


def _signed_qr_url(owner_account_id: Any, method: Dict[str, Any], logger: Any) -> Optional[str]:
    stored = method.get("qrCodeUrl")
    if not isinstance(stored, str) or not stored:
        return None

    s3_key = _extract_s3_key(stored)
    if not s3_key:
        return None
    try:
        signed = generate_presigned_get_url(
            strip_prefix(owner_account_id),
            method.get("name") if isinstance(method.get("name"), str) else "",
            s3_key=s3_key,
            expiry_seconds=QR_URL_EXPIRY_SECONDS,
        )
        return cast(Optional[str], signed)
    except AppError as exc:
        if exc.error_code != ErrorCode.FORBIDDEN:
            raise
        logger.warning(
            "Skipping QR key that failed ownership validation",
            method=method.get("name"),
        )
        return None


def _allowlist_pairs(blob: Dict[str, Any]) -> List[Tuple[str, str]]:
    allowed = blob.get("allowedPaymentMethods")
    names = [name for name in allowed if isinstance(name, str)] if isinstance(allowed, list) else []
    return [(name, name.strip().lower()) for name in names]


def _stored_for_allowlist(profile: Dict[str, Any], pairs: List[Tuple[str, str]]) -> Dict[str, Dict[str, Any]]:
    if all(key in RESERVED_NAMES for _, key in pairs):
        return {}
    return _stored_methods(profile.get("ownerAccountId"))


def _shaped_method(
    profile: Dict[str, Any], name: str, key: str, stored: Dict[str, Dict[str, Any]], logger: Any
) -> Optional[Dict[str, Any]]:
    method = stored.get(key)
    if method:
        return {
            "name": method["name"],
            "qrCodeUrl": _signed_qr_url(profile.get("ownerAccountId"), method, logger),
        }
    if key in RESERVED_NAMES:
        return {"name": name, "qrCodeUrl": None}
    return None


def _public_payment_methods(profile: Dict[str, Any], blob: Dict[str, Any], logger: Any) -> List[Dict[str, Any]]:
    pairs = _allowlist_pairs(blob)
    stored = _stored_for_allowlist(profile, pairs)

    methods: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for name, key in pairs:
        if key in seen:
            continue
        seen.add(key)
        shaped = _shaped_method(profile, name, key, stored, logger)
        if shaped is not None:
            methods.append(shaped)
    return methods


def _build_offer(event: Dict[str, Any]) -> Dict[str, Any]:
    logger = get_logger(__name__)
    arguments = event.get("arguments") or {}

    campaign_id = arguments.get("campaignId")
    db_campaign_id = ensure_campaign_id(campaign_id) if isinstance(campaign_id, str) else None
    if not db_campaign_id:
        raise _offer_unavailable()

    campaign = _load_campaign(db_campaign_id, logger)
    blob = _settings_blob(campaign)
    if not _token_matches(blob, arguments.get("token")):
        raise _offer_unavailable()

    profile_id = ensure_profile_id(campaign.get("profileId"))
    if not profile_id:
        raise _offer_unavailable()
    profile = _load_profile(profile_id, logger)

    catalog = _load_catalog(campaign)
    products = _public_products(catalog)
    payment_methods = _public_payment_methods(profile, blob, logger)

    logger.info(
        "Public order offer served",
        campaign_id=db_campaign_id,
        products=len(products),
        payment_methods=len(payment_methods),
    )

    public_order_count = campaign.get("publicOrderCount")
    if isinstance(public_order_count, (int, Decimal)):
        count = int(public_order_count)
        remaining = max(0, 500 - count)
        is_sold_out = count >= 500
    else:
        remaining = 500
        is_sold_out = False

    return {
        "sellerName": profile.get("sellerName") if isinstance(profile.get("sellerName"), str) else "",
        "campaignId": strip_prefix(campaign.get("campaignId")),
        "campaignName": campaign.get("campaignName") if isinstance(campaign.get("campaignName"), str) else "",
        "products": products,
        "paymentMethods": payment_methods,
        "remainingOrders": remaining,
        "isSoldOut": is_sold_out,
    }


def _run_guarded(event: Dict[str, Any]) -> Dict[str, Any]:
    token = (event.get("arguments") or {}).get("token")
    try:
        return _build_offer(event)
    except AppError:
        raise
    except Exception as exc:
        raise redact_secrets(exc, token if isinstance(token, str) else None) from None
