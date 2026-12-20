import hmac
from typing import Any


def constant_time_token_match(stored: Any, submitted: Any) -> bool:
    if not isinstance(stored, str) or not stored or not isinstance(submitted, str) or not submitted:
        return False
    return hmac.compare_digest(submitted.encode("utf-8"), stored.encode("utf-8"))
