"""Public buyer order offer read: ``publicGetOrderOffer`` (campaign-keyed rework).

The anonymous read behind the public order URL ``/o/<campaignId>/<token>``. There
is no caller identity on this auth mode — AppSync admits the request with the
public API key and ``identity`` is null — so the share token IS the
authorization, and this handler must never call ``get_caller_id``.

The campaign is the locator and the authorization anchor (#679 campaign-level
rework). The read is:

1. Locate the campaign through the ``campaignId-index`` GSI. A campaign belongs
   to exactly one profile, so the GSI projects it under one partition key; a
   second projection is a corrupt index and is refused, never guessed.
2. Strongly consistent GetItem on ``{profileId, campaignId}`` to confirm the
   campaign row and read its ``publicOrders`` blob (the share token, the
   allowlist, the ack). The GSI is a locator only, never the authorization
   (#545 rule): a consistent read of the confirmed row is what authorizes.
3. The token in the URL is compared against ``campaign.publicOrders.token`` in
   constant time; a mismatch, a disabled blob, or an inactive campaign each
   raise the identical NOT_FOUND so probing a campaign id cannot distinguish
   "never enabled" from "bad token".
4. GetItem the campaign's profile — ``{ownerAccountId, profileId}`` via the
   ``profileId-index`` GSI, confirmed with a consistent read — solely for the
   owner account id (the payment-method account read) and the seller display
   name (denormalized into the order by the write path).
5. GetItem the campaign's catalog and shape its products in catalog order.
6. GetItem the owner account and intersect the allowlist with the still-existing
   payment methods, pre-signing each QR image the seller uploaded.

Every negative branch raises the identical NOT_FOUND, so an attacker probing a
campaign id cannot tell "never enabled" from "bad token". The share token is
scrubbed from any unexpected-exception message before it can reach a log line.
"""

from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, cast

from boto3.dynamodb.conditions import Key

try:  # pragma: no cover
    from utils.appsync_types import as_cents, as_float, dollars_to_cents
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
    from ..utils.appsync_types import as_cents, as_float, dollars_to_cents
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

# The dispatcher for every public-orders surface lives in ``public_orders_router``
# (PRIN-5); the deployed entry point is assembled from it below, because Terraform
# wires ``handlers.public_orders_offer.handler``
# (``tofu/application/modules/lambda/main.tf``) and the generic-failure message
# that names this surface is defined here. The router imports this module only
# inside its own function, which is what keeps the pair acyclic.
from .public_orders_router import route as _route  # noqa: E402

# Pre-signed QR image lifetime, matching the authenticated batch path (#330).
# A minted URL stays fetchable this long after a disable or a token rotation;
# that is stated behavior, not an immediate revocation.
QR_URL_EXPIRY_SECONDS = 900

# One message for every negative branch. Distinct messages per reason would turn
# the offer into an oracle over which campaigns exist and which enabled the
# feature.
OFFER_UNAVAILABLE_MESSAGE = "Offer not available"

# The field this module answers. The public-orders Lambda routes every public
# field through the same unit resolver, so a new public field means a new branch
# in ``public_orders_router.handler`` AND a matching entry in the hand-maintained
# EXPECTED_UNIT_FIELDS map of tests/unit/test_lambda_unit_resolver_wiring.py.
OFFER_FIELD = "publicGetOrderOffer"

# The deployed Lambda entry point: the router's dispatcher wrapped with this
# surface's generic-failure message. The attribute name must stay here — that is
# the handler string Terraform registers.
handler = with_error_handling(error_message=OFFER_UNAVAILABLE_MESSAGE)(_route)


def _offer_unavailable() -> AppError:
    """Return the single NOT_FOUND every negative branch raises."""
    return AppError(ErrorCode.NOT_FOUND, OFFER_UNAVAILABLE_MESSAGE)


# ---------------------------------------------------------------------------
# Step 1-2: locate the campaign, then confirm it consistently
# ---------------------------------------------------------------------------


def _load_campaign(db_campaign_id: str, logger: Any) -> Dict[str, Any]:
    """Locate the campaign via the ``campaignId-index`` GSI and confirm it.

    A campaign belongs to exactly one profile, so the GSI projects it under one
    partition key. A consistent GetItem keyed ``{profileId, campaignId}`` is the
    confirmation (#545): the row the GSI points at is the row that authorizes,
    and an inactive campaign or a corrupt projection is unavailable, never a
    guess. The ``profileId`` the GSI returns is the partition key the consistent
    read and the later profile read both key off.
    """
    response = tables.campaigns.query(
        IndexName="campaignId-index",
        KeyConditionExpression="campaignId = :campaignId",
        ExpressionAttributeValues={":campaignId": db_campaign_id},
        Limit=2,
    )
    items = [item for item in response.get("Items", []) if isinstance(item, dict)]
    if not items:
        # Zero projections is the NORMAL shape of a stale share link or an
        # anonymous token probe, not an index anomaly, so it logs at INFO; only
        # a corrupt multi-projection read is worth a WARNING.
        logger.info("No campaignId-index projection", campaign_id=db_campaign_id)
        raise _offer_unavailable()
    if len(items) > 1:
        # Two projections for one campaign id is a corrupt index; it is not served.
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


# ---------------------------------------------------------------------------
# Step 4: the profile, for the owner account id and the seller display name
# ---------------------------------------------------------------------------


def _profile_projections(db_profile_id: str) -> List[Dict[str, Any]]:
    """Query the ``profileId-index`` GSI for rows projecting this profile id."""
    response = tables.profiles.query(
        IndexName="profileId-index",
        KeyConditionExpression=Key("profileId").eq(db_profile_id),
    )
    items = response.get("Items", [])
    return [item for item in items if isinstance(item, dict)]


def _consistent_profile(owner_account_id: Optional[str], db_profile_id: str) -> Optional[Dict[str, Any]]:
    """Return the profile item iff a strongly consistent base-table read finds it.

    The base-table key ``{ownerAccountId, profileId}`` is what proves the owner:
    an item returned under that hash key belongs to that account right now,
    which the eventually consistent GSI projection cannot show (#438/#545).
    """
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
    """Resolve a multi-projection GSI read with consistent reads per candidate.

    A profile transfer leaves both the old and the new owner's row projected for
    a few seconds. Exactly one candidate surviving a consistent read means the
    transfer finished and that row is current; zero or several is ambiguous and
    is reported as unavailable rather than guessed at.
    """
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
    """Locate the profile through the GSI and confirm it with a consistent read."""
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


# ---------------------------------------------------------------------------
# Step 3: the token is the authorization
# ---------------------------------------------------------------------------


def _settings_blob(campaign: Dict[str, Any]) -> Dict[str, Any]:
    """Return the campaign's ``publicOrders`` blob, or {} when it never enabled."""
    blob = campaign.get("publicOrders")
    return blob if isinstance(blob, dict) else {}


def _token_matches(blob: Dict[str, Any], token: Any) -> bool:
    """Constant-time compare the request token against the stored share token.

    A non-string or empty token is a mismatch, not INVALID_INPUT: the schema
    marks the argument non-null, so a caller who strips it must land on the same
    NOT_FOUND as a wrong token instead of learning the campaign exists.
    """
    if blob.get("enabled") is not True:
        return False
    stored = blob.get("token")
    return bool(constant_time_token_match(stored, token))


# ---------------------------------------------------------------------------
# Step 5: the catalog and its products
# ---------------------------------------------------------------------------


def _campaign_is_active(campaign: Dict[str, Any]) -> bool:
    """Back-compat active check: campaigns written before ``isActive`` existed are active."""
    value = campaign.get("isActive")
    return True if value is None else value is True


def _load_catalog(campaign: Dict[str, Any]) -> Dict[str, Any]:
    """GetItem the campaign's catalog; missing or soft-deleted is unavailable.

    Soft deletion is catalog-level only: ``Product`` has no ``isDeleted`` field
    and ``updateCatalog`` replaces the products array wholesale, so there is no
    per-product tombstone to filter here.
    """
    catalog_id = ensure_catalog_id(campaign.get("catalogId"))
    if not catalog_id:
        raise _offer_unavailable()

    response = tables.catalogs.get_item(Key={"catalogId": catalog_id})
    catalog = response.get("Item")
    if not isinstance(catalog, dict) or catalog.get("isDeleted") is True:
        raise _offer_unavailable()
    return catalog


# ---------------------------------------------------------------------------
# Offer shaping: products in catalog order
# ---------------------------------------------------------------------------


def _as_int(value: Any) -> Optional[int]:
    """Coerce a stored number to int, or None when it is not a number."""
    number = as_float(value)
    return None if number is None else int(number)


def _sort_key(product: Dict[str, Any]) -> Tuple[int, float]:
    """Catalog order; a product without a usable ``sortOrder`` sorts last."""
    order = as_float(product.get("sortOrder"))
    return (0, order) if order is not None else (1, 0.0)


def _money_cents(item: Dict[str, Any], cents_key: str, dollars_key: str) -> Optional[int]:
    """Read a money attribute as whole cents, or None when it is not money.

    The rebuilt contract stores ``*Cents`` integers; pre-rebuild rows store
    dollars. A stored value is one or the other, never both, so the cents
    field wins and the legacy dollar field is the fallback for rows written
    before the migration. Either way, a value that is not money (a malformed
    or negative number) yields None -- the caller drops the item rather than
    serving a coercion error.
    """
    cents: Optional[int] = as_cents(item.get(cents_key))
    if cents is not None:
        return cents
    legacy: Optional[int] = dollars_to_cents(item.get(dollars_key))
    return legacy


def _public_product(product: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Shape one stored product for ``PublicProduct``, or None if unusable.

    ``priceCents`` is a non-null Int, so a product whose price is not money is
    dropped rather than served as a coercion error for the whole offer.
    """
    product_id = product.get("productId")
    name = product.get("productName")
    if not isinstance(product_id, str) or not product_id or not isinstance(name, str):
        return None
    price_cents = _money_cents(product, "priceCents", "price")
    if price_cents is None:
        return None

    description = product.get("description")
    return {
        "productId": product_id,
        "productName": name,
        "priceCents": price_cents,
        "description": description if isinstance(description, str) else None,
        "sortOrder": _as_int(product.get("sortOrder")),
    }


def _public_products(catalog: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The catalog's products in catalog order. An empty list is a valid offer."""
    raw = catalog.get("products")
    products = [item for item in (raw or []) if isinstance(item, dict)]
    products.sort(key=_sort_key)
    return [shaped for shaped in (_public_product(product) for product in products) if shaped]


# ---------------------------------------------------------------------------
# Step 6: payment methods, and the pre-signed QR images
# ---------------------------------------------------------------------------


def _stored_methods(owner_account_id: Any) -> Dict[str, Dict[str, Any]]:
    """The account's stored payment methods keyed by lowercased name.

    The id is normalized before it becomes a partition key: the accounts table
    stores the ``ACCOUNT#``-prefixed form, while a profile row's
    ``ownerAccountId`` can carry the bare legacy spelling, and a verbatim read
    for that spelling returns nothing and silently empties the offer's payment
    methods. Both spellings resolve to the same row; neither is rejected.
    """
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
    """Python equivalent of ``batch_qr_urls_fn.js``'s ``extractS3Key``.

    New rows store the raw S3 key; legacy rows can hold the full object URL, so
    the key is taken from the path after the host. Mirrors the JS exactly —
    including passing a non-URL value through untouched.
    """
    if not value.startswith("http"):
        return value
    path_start = value.find("/", 8)  # skip the scheme, then the host
    return value[path_start + 1 :] if path_start > 0 else value


def _signed_qr_url(owner_account_id: Any, method: Dict[str, Any], logger: Any) -> Optional[str]:
    """Pre-sign one method's stored QR key, or None when it cannot be signed.

    The key is passed EXPLICITLY: the helper's no-key path probes deterministic
    slug-shaped keys that can never match the UUID-shaped keys actually stored,
    costing up to three ``head_object`` calls to fail. The helper also validates
    the key itself and raises FORBIDDEN on a mismatch, comparing the key's second
    path segment to the id it is given — so the bare account form goes in
    (``batch_qr_urls_fn.js`` precedent), and a foreign or malformed key yields a
    null URL and a warning instead of failing the whole offer. The warning never
    names the key.
    """
    stored = method.get("qrCodeUrl")
    if not isinstance(stored, str) or not stored:
        return None

    s3_key = _extract_s3_key(stored)
    if not s3_key:
        # A URL with no path (a truncated legacy value) has nothing to sign.
        # Falling through would hand the helper an empty key, which is falsy
        # and would take its no-key probe path.
        return None
    try:
        # No log-suppression wrapper around the call. The helper's own success
        # line carries ``s3_key``, and that key is not a secret on this path:
        # the pre-signed URL returned to the buyer embeds the same key, and the
        # values that ARE secrets (buyer PII, the stored ``qrCodeUrl`` attribute)
        # are redacted structurally by field name in ``utils.logging``. The old
        # runtime ``logging.Filter`` attached to the helper module's logger
        # mutated another module's global state for the duration of each call
        # and raced with concurrent invocations in the same container.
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
    """The allowlist as ``(display name, lookup key)`` pairs; non-strings dropped.

    A non-list ``allowedPaymentMethods`` (a hand-edited or partially migrated
    blob) is an empty allowlist, not an error.
    """
    allowed = blob.get("allowedPaymentMethods")
    names = [name for name in allowed if isinstance(name, str)] if isinstance(allowed, list) else []
    return [(name, name.strip().lower()) for name in names]


def _stored_for_allowlist(profile: Dict[str, Any], pairs: List[Tuple[str, str]]) -> Dict[str, Dict[str, Any]]:
    """The account's stored methods, read only when the allowlist can name one.

    The accounts-table read is deferred (PERF-6): ``Cash`` and ``Check`` are
    global pseudo-methods that never live in ``preferences.paymentMethods``
    (``_validate_name`` rejects reserved names), so a cash/check-only allowlist
    cannot hit a stored entry at all, and reading the account for it would add a
    DynamoDB round trip to every such offer.
    """
    if all(key in RESERVED_NAMES for _, key in pairs):
        return {}
    return _stored_methods(profile.get("ownerAccountId"))


def _shaped_method(
    profile: Dict[str, Any], name: str, key: str, stored: Dict[str, Dict[str, Any]], logger: Any
) -> Optional[Dict[str, Any]]:
    """Shape one allowlisted method for the offer, or None when it no longer exists.

    A stored method keeps its own display name and gets its QR image pre-signed.
    A reserved pseudo-method resolves to the allowlisted spelling with no QR
    image. Anything else is a method the seller allowlisted and has since
    deleted, so it drops out.
    """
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
    """Allowlist intersected with the account's still-existing methods.

    Case-insensitive, in allowlist order, de-duplicated. A method the seller
    allowlisted but has since deleted drops out; if that empties the list the
    offer still succeeds with an empty list.

    ``Cash`` and ``Check`` are global pseudo-methods that never live in
    ``preferences.paymentMethods``, so they count as existing without a stored
    entry — but they are NOT force-added: they appear only because the seller
    allowlisted them.
    """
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


# ---------------------------------------------------------------------------
# Offer assembly
# ---------------------------------------------------------------------------


def _build_offer(event: Dict[str, Any]) -> Dict[str, Any]:
    """Assemble the offer for one ``publicGetOrderOffer`` request."""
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

    # ARCH-7-BE: add remainingOrders and isSoldOut to the offer
    # The campaign's publicOrderCount is the lifetime count (includes deleted orders).
    # The cap is 500 (PUBLIC_ORDER_CAP).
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
    """Run the offer read with the share token scrubbed from unexpected errors."""
    token = (event.get("arguments") or {}).get("token")
    try:
        return _build_offer(event)
    except AppError:
        raise
    except Exception as exc:
        raise redact_secrets(exc, token if isinstance(token, str) else None) from None
