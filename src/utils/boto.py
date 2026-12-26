import os
from typing import TYPE_CHECKING, Any, Optional, cast
from urllib.parse import urlparse

import boto3

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_s3.client import S3Client


def _validated_endpoint_override(env_name: str) -> Optional[str]:
    value = os.getenv(env_name)
    if value is None:
        return None
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid {env_name} '{value}': must be an http(s) URL with a host")
    return value


def get_cognito_client() -> Any:
    return boto3.client("cognito-idp", endpoint_url=_validated_endpoint_override("COGNITO_ENDPOINT"))


def get_s3_client(override: Any = None) -> "S3Client":
    if override is not None:
        return cast("S3Client", override)
    return boto3.client("s3", endpoint_url=_validated_endpoint_override("S3_ENDPOINT"))
