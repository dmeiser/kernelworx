"""Single source of truth for the ``ORDER#<campaignId>#<suffix>`` sort-key grammar.

The orders table is keyed ``{campaignId, orderId}``, and the sort key embeds the
campaign's bare id so a buyer-facing link can address one order with a single
strongly consistent ``GetItem`` — no GSI fallback, because a capability lookup
that reads an eventually consistent index turns a typo into a disclosure race.
The same grammar is minted by the write path and re-derived by the receipt read,
so it has exactly one owner here (DRY-11).

Grammar:

- ``ORDER#`` then the campaign id with its ``CAMPAIGN#`` prefix stripped, then
  ``#``, then the suffix the write path minted (``util.autoId()`` in
  ``create_order_fn.js``).
- Legacy rows carry only ``ORDER#<uuid>``. They have no embedded campaign id, so
  they cannot be addressed through the campaign-keyed path at all; the parser
  returns ``None`` for them rather than guessing a campaign.

Both helpers accept the prefixed and the bare spelling of a campaign id, because
both cross the AppSync payload boundary; neither spelling is ever rejected.
"""

from datetime import datetime, timezone
from typing import Any, Optional, Tuple

from .ids import ensure_campaign_id, strip_prefix

#: The sort-key prefix for an order row.
ORDER_ID_PREFIX = "ORDER"

#: A campaign-keyed order id splits into exactly three ``#``-separated parts.
_ORDER_ID_PARTS = 3


def build_order_id(campaign_id: Any, suffix: Any) -> Optional[str]:
    """Return the orders sort key for one campaign + suffix, or ``None``.

    ``None`` means the segments cannot form a key: a missing/empty campaign id or
    suffix, or a segment carrying its own ``#``. The second rule is what keeps a
    caller who concatenates a whole order id into one URL segment from producing
    a plausible-looking key.
    """
    campaign_bare = strip_prefix(ensure_campaign_id(campaign_id))
    if not campaign_bare or "#" in campaign_bare:
        return None
    if not isinstance(suffix, str) or not suffix or "#" in suffix:
        return None
    return f"{ORDER_ID_PREFIX}#{campaign_bare}#{suffix}"


def parse_order_id(order_id: Any) -> Optional[Tuple[str, str]]:
    """Split a campaign-keyed order id into ``(bare campaign id, suffix)``.

    ``None`` means the value is not a campaign-keyed order id: not a string, not
    an ``ORDER#`` row, a legacy two-part id, or a segment that is empty.
    """
    if not isinstance(order_id, str) or not order_id.startswith(f"{ORDER_ID_PREFIX}#"):
        return None
    parts = order_id.split("#")
    if len(parts) != _ORDER_ID_PARTS or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


#: The range-key attribute on the reporting-only GSI ``unitCampaignId-orderSortKey-index``.
ORDER_SORT_KEY_ATTRIBUTE = "orderSortKey"

#: The fixed-width UTC instant a missing or unparseable ``orderDate`` sorts as
#: (``datetime.min`` in UTC), matching ``unit_operations._order_sort_instant``.
MIN_ORDER_INSTANT_ISO = "0001-01-01T00:00:00.000000Z"


def build_order_sort_key(order_date: Any, order_id: Any) -> str:
    """Return the normalized ``<utc-instant>#<orderId>`` sort key for an Order row.

    The instant is rendered as fixed-width UTC ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` so
    DynamoDB's byte-wise sort-key order equals chronological order, and ``orderId``
    breaks ties between Orders taken in the same microsecond. ``orderDate`` arrives
    with mixed ISO-8601 offsets (``Z``, ``+00:00``, other offsets, or naive UTC), so
    comparing the stored string orders by offset text rather than by instant. A
    missing or malformed date sorts at ``datetime.min`` UTC, keeping it at the end
    of a newest-first report, exactly as ``unit_operations._order_sort_instant``
    places it. ``lib/order_sort_key.js`` is the JS writer half of this grammar.

    Parsed here rather than via ``unit_models.parse_timestamp`` so this key
    grammar stays free of table accessors (``public_orders_receipt`` imports it,
    and importing ``unit_models`` would pull ``tables.units`` into the
    public-orders Lambda's closure).
    """
    parsed: Optional[datetime] = None
    if isinstance(order_date, str):
        try:
            parsed = datetime.fromisoformat(order_date)
        except ValueError:
            parsed = None
    if parsed is None:
        moment = datetime.min.replace(tzinfo=timezone.utc)
    else:
        moment = parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    try:
        utc_moment = moment.astimezone(timezone.utc)
    except OverflowError:
        # An offset that pushes the instant past year 1 or year 9999 (e.g.
        # 0001-01-01T00:00:00+01:00) clamps to datetime.min in the JS writer too.
        utc_moment = datetime.min.replace(tzinfo=timezone.utc)
    iso = utc_moment.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return f"{iso}#{order_id}"
