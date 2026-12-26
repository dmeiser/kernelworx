from datetime import datetime, timezone
from typing import Any, Optional, Tuple

from .ids import ensure_campaign_id, strip_prefix

ORDER_ID_PREFIX = "ORDER"

_ORDER_ID_PARTS = 3


def build_order_id(campaign_id: Any, suffix: Any) -> Optional[str]:
    campaign_bare = strip_prefix(ensure_campaign_id(campaign_id))
    if not campaign_bare or "#" in campaign_bare:
        return None
    if not isinstance(suffix, str) or not suffix or "#" in suffix:
        return None
    return f"{ORDER_ID_PREFIX}#{campaign_bare}#{suffix}"


def parse_order_id(order_id: Any) -> Optional[Tuple[str, str]]:
    if not isinstance(order_id, str) or not order_id.startswith(f"{ORDER_ID_PREFIX}#"):
        return None
    parts = order_id.split("#")
    if len(parts) != _ORDER_ID_PARTS or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


ORDER_SORT_KEY_ATTRIBUTE = "orderSortKey"

MIN_ORDER_INSTANT_ISO = "0001-01-01T00:00:00.000000Z"


def build_order_sort_key(order_date: Any, order_id: Any) -> str:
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
        utc_moment = datetime.min.replace(tzinfo=timezone.utc)
    iso = utc_moment.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return f"{iso}#{order_id}"
