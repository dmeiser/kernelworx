import base64
import json
import time
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_dynamodb.service_resource import Table

from .errors import AppError, ErrorCode
from .logging import get_logger

logger = get_logger(__name__)

MAX_RETRY_ATTEMPTS: int = 3
BASE_BACKOFF_SECONDS: float = 0.05


def _b64decode(token: str) -> str:
    return base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8")


def _b64encode(payload: str) -> bytes:
    return base64.urlsafe_b64encode(payload.encode("utf-8"))


def _is_throughput_error(exc: BaseException) -> bool:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return False
    # Lazy import avoids circular import (dynamodb.py imports this module).
    from .dynamodb import is_transient_client_error

    return is_transient_client_error(exc)  # type: ignore[arg-type]


def _calculate_backoff(attempt: int) -> float:
    return float(BASE_BACKOFF_SECONDS * (2**attempt))


def _call_with_retry(
    method: Callable[..., Dict[str, Any]],
    kwargs: Dict[str, Any],
    log_label: str,
) -> Dict[str, Any]:
    attempt = 0
    while True:
        try:
            return method(**kwargs)
        except ClientError as exc:
            if _is_throughput_error(exc) and attempt < MAX_RETRY_ATTEMPTS:
                backoff = _calculate_backoff(attempt)
                attempt += 1
                logger.warning(
                    f"DynamoDB {log_label} throttled, retrying",
                    attempt=attempt,
                    backoff=backoff,
                )
                time.sleep(backoff)
                continue
            raise


def _reached_limit(yielded: int, max_items: Optional[int]) -> bool:
    return max_items is not None and yielded >= max_items


def _paginated(
    table: "Table",
    method_name: str,
    kwargs: Dict[str, Any],
    max_items: Optional[int] = None,
    log_label: str = "query",
) -> Iterable[Dict[str, Any]]:
    method = getattr(table, method_name)
    query_kwargs = dict(kwargs)
    yielded = 0

    while True:
        response = _call_with_retry(method, query_kwargs, log_label)

        for item in response.get("Items", []):
            if _reached_limit(yielded, max_items):
                return
            yield item
            yielded += 1

        last_evaluated_key = response.get("LastEvaluatedKey")
        if last_evaluated_key is None:
            break
        query_kwargs["ExclusiveStartKey"] = last_evaluated_key


def _paginated_query(
    table: "Table",
    query_kwargs: Dict[str, Any],
    max_items: Optional[int] = None,
) -> Iterable[Dict[str, Any]]:
    yield from _paginated(table, "query", query_kwargs, max_items=max_items, log_label="query")


def query_all_items(
    table: "Table",
    query_kwargs: Dict[str, Any],
    max_items: Optional[int] = None,
) -> List[Dict[str, Any]]:
    return list(_paginated_query(table, query_kwargs, max_items=max_items))


def scan_all_items(
    table: "Table",
    scan_kwargs: Dict[str, Any],
    max_items: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Execute a DynamoDB scan and follow pagination to return all matching items.

    Unlike a GSI query, a scan with ``ConsistentRead=True`` reads the base
    table authoritatively, so a just-committed row cannot be missed behind
    index propagation lag. Use a narrow ``FilterExpression`` and
    ``ProjectionExpression`` to bound the read.
    """
    return list(_paginated(table, "scan", scan_kwargs, max_items=max_items, log_label="scan"))


def query_all_items_iter(
    table: "Table",
    query_kwargs: Dict[str, Any],
    max_items: Optional[int] = None,
) -> Iterable[Dict[str, Any]]:
    yield from _paginated_query(table, query_kwargs, max_items=max_items)


DEFAULT_PAGE_LIMIT: int = 50
MAX_PAGE_LIMIT: int = 100

_CURSOR_VERSION = 1
_CURSOR_MAX_LENGTH = 512


def _parse_page_limit_int(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, str, Decimal)):
        raise AppError(ErrorCode.INVALID_INPUT, "page.limit must be an integer")
    if isinstance(raw, Decimal):
        if not raw.is_finite() or raw != raw.to_integral_value():
            raise AppError(ErrorCode.INVALID_INPUT, "page.limit must be an integer")
        return int(raw)
    try:
        return int(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "page.limit must be an integer") from None


def parse_page_limit(page: Optional[Mapping[str, Any]]) -> int:
    if page is None:
        return DEFAULT_PAGE_LIMIT
    raw = page.get("limit")
    if raw is None:
        return DEFAULT_PAGE_LIMIT
    limit = _parse_page_limit_int(raw)
    if limit < 1 or limit > MAX_PAGE_LIMIT:
        raise AppError(ErrorCode.INVALID_INPUT, f"page.limit must be between 1 and {MAX_PAGE_LIMIT}")
    return limit


def parse_page_cursor(page: Optional[Mapping[str, Any]]) -> Optional[str]:
    if page is None:
        return None
    raw = page.get("cursor")
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw or len(raw) > _CURSOR_MAX_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    return raw


def encode_page_cursor(scope: str, offset: int) -> str:
    return _b64encode(json.dumps({"v": _CURSOR_VERSION, "s": scope, "o": offset}, separators=(",", ":"))).decode()


def decode_page_cursor(scope: str, cursor: Optional[str]) -> int:
    if cursor is None:
        return 0
    try:
        payload = json.loads(_b64decode(cursor))
    except ValueError, UnicodeDecodeError:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor") from None
    if not isinstance(payload, dict) or payload.get("v") != _CURSOR_VERSION or payload.get("s") != scope:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor was issued for a different request")
    offset = payload.get("o")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    return offset


def encode_keyset_cursor(scope: str, boundary: Sequence[Any]) -> str:
    payload = {"v": _CURSOR_VERSION, "s": scope, "k": list(boundary)}
    return _b64encode(json.dumps(payload, separators=(",", ":"))).decode()


def decode_keyset_cursor(scope: str, cursor: Optional[str]) -> Optional[List[Any]]:
    if cursor is None:
        return None
    payload = _keyset_payload(cursor)
    if payload is None:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    if payload.get("s") != scope:
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor was issued for a different request")
    boundary = payload.get("k")
    if not isinstance(boundary, list) or not boundary or not all(_is_position_value(v) for v in boundary):
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    return list(boundary)


def _is_position_value(value: Any) -> bool:
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


def _keyset_payload(cursor: str) -> Optional[Dict[str, Any]]:
    try:
        payload = json.loads(_b64decode(cursor))
    except ValueError, UnicodeDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("v") != _CURSOR_VERSION:
        return None
    return payload


def paginate_keyset_page(
    items: Sequence[Any],
    *,
    key_of: Callable[[Any], Sequence[Any]],
    scope: str,
    page: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    limit = parse_page_limit(page)
    boundary = decode_keyset_cursor(scope, parse_page_cursor(page))
    remaining = list(items) if boundary is None else [item for item in items if list(key_of(item)) < boundary]
    window = remaining[:limit]
    has_more = len(remaining) > limit
    end_cursor = encode_keyset_cursor(scope, key_of(window[-1])) if has_more and window else None
    return {"items": window, "pageInfo": {"endCursor": end_cursor, "hasNextPage": has_more}}


def paginate_page(items: Sequence[Any], scope: str, page: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    limit = parse_page_limit(page)
    offset = decode_page_cursor(scope, parse_page_cursor(page))
    window = list(items[offset : offset + limit])
    has_more = offset + len(window) < len(items)
    end_cursor = encode_page_cursor(scope, offset + len(window)) if has_more else None
    return {"items": window, "pageInfo": {"endCursor": end_cursor, "hasNextPage": has_more}}
