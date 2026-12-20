import json
import threading
from typing import Any, Mapping

try:  # pragma: no cover
    from utils.errors import AppError, ErrorCode
    from utils.logging import get_logger
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.errors import AppError, ErrorCode
    from ..utils.logging import get_logger

logger = get_logger(__name__)

APPSYNC_RESPONSE_LIMIT_BYTES = 5_000_000

REPORT_LAMBDA_MEMORY_BYTES = 512 * 1024 * 1024

MAX_UNIT_REPORT_GRAPH_BYTES = (2 * APPSYNC_RESPONSE_LIMIT_BYTES) // 5

MAX_CAMPAIGN_REPORT_GRAPH_BYTES = REPORT_LAMBDA_MEMORY_BYTES // 8


def order_graph_bytes(record: Mapping[str, Any]) -> int:
    return len(json.dumps(record, default=str).encode("utf-8"))


def report_too_large_error(subject: str, max_bytes: int) -> AppError:
    return AppError(
        ErrorCode.RESOURCE_BUSY,
        f"{subject} report is too large to generate: its order details exceed {max_bytes / 1_000_000:.1f} MB.",
    )


class OrderGraphBudget:
    def __init__(self, subject: str, max_bytes: int) -> None:
        self._subject = subject
        self._max_bytes = max_bytes
        self._spent = 0
        self._lock = threading.Lock()

    def admit(self, record: Mapping[str, Any]) -> None:
        with self._lock:
            self._spent += order_graph_bytes(record)
            if self._spent > self._max_bytes:
                logger.warning(
                    "Report order-graph ceiling reached",
                    subject=self._subject,
                    spentBytes=self._spent,
                    maxBytes=self._max_bytes,
                )
                raise report_too_large_error(self._subject, self._max_bytes)
