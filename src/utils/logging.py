import json
import logging
import os
import sys
import traceback
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional, TextIO, cast

_SENSITIVE_KEYS = frozenset(
    {"email", "username", "phone", "customerphone", "address", "qrcodeurl", "password", "sharedcampaigncode"}
)
_MASKABLE_KEYS = frozenset({"email", "username"})


def _redact_value(key: str, value: Any) -> Any:
    normalized = key.lower()
    if normalized in _SENSITIVE_KEYS and "mask" not in normalized:
        return mask_email(value) if normalized in _MASKABLE_KEYS else "***"
    return _redact_nested(value)


def _redact_nested(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _redact_value(key, item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_nested(item) for item in value]
    return value


def _redact_sensitive(entry: Dict[str, Any]) -> Dict[str, Any]:
    return cast(Dict[str, Any], _redact_nested(entry))


class _StdoutHandler(logging.StreamHandler[TextIO]):
    @property
    def stream(self) -> TextIO:
        return sys.stdout

    @stream.setter
    def stream(self, value: TextIO) -> None:
        pass


_handler = _StdoutHandler(sys.stdout)
_handler.setFormatter(logging.Formatter("%(message)s"))


class StructuredLogger:
    def __init__(self, name: str, correlation_id: Optional[str] = None) -> None:
        self.logger = logging.getLogger(name)
        self.logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))
        if _handler not in self.logger.handlers:
            self.logger.addHandler(_handler)
        self.correlation_id = correlation_id or str(uuid.uuid4())

    def _log(self, level: str, message: str, **kwargs: Any) -> None:
        level_num = logging.getLevelName(level)
        if not isinstance(level_num, int):
            level_num = logging.INFO
        if not self.logger.isEnabledFor(level_num):
            return

        log_entry: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": level,
            "message": message,
            "correlationId": self.correlation_id,
        }

        exc_info = kwargs.pop("exc_info", None)
        extra = kwargs.pop("extra", None)
        if isinstance(extra, dict):
            log_entry.update(extra)
        log_entry.update(kwargs)
        log_entry = _redact_sensitive(log_entry)

        if exc_info:
            if exc_info is True:
                exc_info = sys.exc_info()
            elif isinstance(exc_info, BaseException):
                exc_info = (type(exc_info), exc_info, exc_info.__traceback__)
            if exc_info and exc_info[0] is not None:
                log_entry["traceback"] = "".join(traceback.format_exception(*exc_info))

        log_entry = {k: v for k, v in log_entry.items() if v is not None}

        self.logger.log(level_num, json.dumps(log_entry, default=str))

    def info(self, message: str, **kwargs: Any) -> None:
        self._log("INFO", message, **kwargs)

    def warning(self, message: str, **kwargs: Any) -> None:
        self._log("WARNING", message, **kwargs)

    def error(self, message: str, **kwargs: Any) -> None:
        self._log("ERROR", message, **kwargs)

    def debug(self, message: str, **kwargs: Any) -> None:
        self._log("DEBUG", message, **kwargs)


def get_correlation_id(event: Dict[str, Any]) -> str:
    if "requestContext" in event and "requestId" in event.get("requestContext", {}):
        return str(event["requestContext"]["requestId"])

    headers = event.get("request", {}).get("headers", {})
    if "x-correlation-id" in headers:
        return str(headers["x-correlation-id"])

    return str(uuid.uuid4())


def get_logger(name: str, correlation_id: Optional[str] = None) -> StructuredLogger:
    return StructuredLogger(name, correlation_id)


def mask_email(email: Optional[str]) -> str:
    if not isinstance(email, str) or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if not local:
        return f"***@{domain}"
    if len(local) == 1:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"


def redact_secrets(exc: Exception, secret: Optional[str]) -> Exception:
    text = str(exc)
    if isinstance(secret, str) and secret and secret in text:
        exc.args = (text.replace(secret, "[redacted]"),)
    return exc
