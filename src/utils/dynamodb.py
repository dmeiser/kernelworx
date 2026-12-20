import os
import time
from typing import TYPE_CHECKING, Any, Callable, Optional, cast

import boto3
from botocore.exceptions import ClientError

from .errors import AppError, ErrorCode
from .logging import get_logger
from .pagination import BASE_BACKOFF_SECONDS, MAX_RETRY_ATTEMPTS

if TYPE_CHECKING:
    from mypy_boto3_dynamodb import DynamoDBServiceResource
    from mypy_boto3_dynamodb.client import DynamoDBClient
    from mypy_boto3_dynamodb.service_resource import Table


EMAIL_SEARCH_KEY = "EMAIL"

_logger = get_logger(__name__)

BATCH_GET_CHUNK_SIZE: int = 100

_THROTTLING_ERROR_CODES = frozenset(
    {
        "ProvisionedThroughputExceededException",
        "ThrottlingException",
        "TooManyRequestsException",
        "RequestLimitExceeded",
    }
)

TRANSIENT_ERROR_CODES = frozenset(
    {"ProvisionedThroughputExceededException", "ThrottlingException", "TooManyRequestsException"}
)


def is_transient_client_error(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code", "") in TRANSIENT_ERROR_CODES


_table_overrides: dict[str, Optional["Table"]] = {}

_dynamodb_resource: Optional["DynamoDBServiceResource"] = None

_dynamodb_client: Optional["DynamoDBClient"] = None


def get_required_env(name: str, default: Optional[str] = None) -> str:
    value = os.getenv(name, default)
    if value is None:
        raise ValueError(f"Required environment variable '{name}' is not set")
    return value


def _get_dynamodb() -> "DynamoDBServiceResource":
    global _dynamodb_resource
    if _dynamodb_resource is None:
        _dynamodb_resource = boto3.resource("dynamodb", endpoint_url=os.getenv("DYNAMODB_ENDPOINT"))
    return _dynamodb_resource


def get_dynamodb_client() -> "DynamoDBClient":
    global _dynamodb_client
    if _dynamodb_client is None:
        _dynamodb_client = boto3.client("dynamodb", endpoint_url=os.getenv("DYNAMODB_ENDPOINT"))
    return _dynamodb_client


def get_dynamodb_resource() -> "DynamoDBServiceResource":
    return _get_dynamodb()


def _unprocessed_keys(response: Any, table_name: str) -> list[dict[str, Any]]:
    unprocessed = response.get("UnprocessedKeys", {}).get(table_name, {}).get("Keys", [])
    return list(unprocessed)


def _batch_get_attempt(
    table_name: str,
    keys: list[dict[str, Any]],
    on_item: Callable[[dict[str, Any]], None],
    consistent_read: bool,
    log: Any,
) -> list[dict[str, Any]]:
    key_spec: dict[str, Any] = {"Keys": keys}
    if consistent_read:
        key_spec["ConsistentRead"] = True

    try:
        response: Any = get_dynamodb_resource().batch_get_item(RequestItems=cast(Any, {table_name: key_spec}))
    except ClientError as exc:
        error_code = exc.response.get("Error", {}).get("Code", "")
        if error_code in _THROTTLING_ERROR_CODES:
            log.warning("BatchGetItem throttled", error=str(exc), error_code=error_code, table_name=table_name)
            raise AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to load data. Please retry.") from exc
        log.error("BatchGetItem failed", error=str(exc), error_code=error_code, table_name=table_name)
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to load data") from exc
    except Exception as exc:
        log.error("BatchGetItem failed unexpectedly", error=str(exc), table_name=table_name)
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to load data") from exc

    for item in response.get("Responses", {}).get(table_name, []):
        on_item(item)
    return _unprocessed_keys(response, table_name)


def batch_get_chunked(
    table_name: str,
    keys: list[dict[str, Any]],
    on_item: Callable[[dict[str, Any]], None],
    *,
    consistent_read: bool = True,
    max_attempts: int = MAX_RETRY_ATTEMPTS,
    logger: Any = None,
) -> None:
    if not keys:
        return

    log = logger if logger is not None else _logger
    for start in range(0, len(keys), BATCH_GET_CHUNK_SIZE):
        pending: list[dict[str, Any]] = list(keys[start : start + BATCH_GET_CHUNK_SIZE])
        for attempt in range(max_attempts):
            if not pending:
                break
            pending = _batch_get_attempt(table_name, pending, on_item, consistent_read, log)
            if pending and attempt < max_attempts - 1:
                log.warning(
                    "Unprocessed keys, retrying",
                    table_name=table_name,
                    attempt=attempt + 1,
                    count=len(pending),
                )
                time.sleep(BASE_BACKOFF_SECONDS * (2**attempt))
        if pending:
            raise AppError(
                ErrorCode.RESOURCE_BUSY,
                f"DynamoDB BatchGetItem failed to return {len(pending)} keys after retries",
            )


class TableAccessor:
    _instance: Optional["TableAccessor"] = None
    _tables: dict[str, "Table"]

    def __new__(cls) -> "TableAccessor":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._tables = {}
        return cls._instance

    def _get_table(self, table_name_key: str) -> "Table":
        if override := _table_overrides.get(table_name_key):
            return override
        if table_name_key not in self._tables:
            table_name = get_required_env(f"{table_name_key.upper()}_TABLE_NAME")
            self._tables[table_name_key] = _get_dynamodb().Table(table_name)
        return self._tables[table_name_key]

    @property
    def accounts(self) -> "Table":
        return self._get_table("accounts")

    @property
    def profiles(self) -> "Table":
        return self._get_table("profiles")

    @property
    def campaigns(self) -> "Table":
        return self._get_table("campaigns")

    @property
    def orders(self) -> "Table":
        return self._get_table("orders")

    @property
    def shares(self) -> "Table":
        return self._get_table("shares")

    @property
    def catalogs(self) -> "Table":
        return self._get_table("catalogs")

    @property
    def invites(self) -> "Table":
        return self._get_table("invites")

    @property
    def shared_campaigns(self) -> "Table":
        return self._get_table("shared_campaigns")

    @property
    def units(self) -> "Table":
        return self._get_table("units")

    @property
    def unit_campaigns(self) -> "Table":
        return self._get_table("unit_campaigns")

    @property
    def inventory(self) -> "Table":
        return self._get_table("inventory")

    @property
    def show_and_sells(self) -> "Table":
        return self._get_table("show_and_sells")

    @property
    def order_fulfillments(self) -> "Table":
        return self._get_table("order_fulfillments")

    @property
    def public_order_throttles(self) -> "Table":
        return self._get_table("public_order_throttles")


tables = TableAccessor()


def override_table(table_name: str, table: Optional["Table"]) -> None:
    _table_overrides[table_name] = table


def clear_all_overrides() -> None:
    _table_overrides.clear()


def reset_singleton() -> None:
    if TableAccessor._instance is not None:
        TableAccessor._instance._tables = {}
    tables._tables = {}
    TableAccessor._instance = None


def reset_dynamodb_resource() -> None:
    global _dynamodb_resource, _dynamodb_client
    _dynamodb_resource = None
    _dynamodb_client = None
