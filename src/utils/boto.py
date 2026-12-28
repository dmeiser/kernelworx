"""
Centralized boto3 client factories with endpoint-override validation (#523, #575).

The single construction path for the S3 and admin-Cognito clients that #575
consolidated, so retry/botocore config or endpoint handling changes once, in
one reviewed place. Endpoint overrides (S3_ENDPOINT, COGNITO_ENDPOINT) are
validated here rather than at each call site: a set value must be an http(s)
URL with a host.

The pre-token-generation trigger builds its Cognito client once at module scope
on purpose (warm-start connection reuse, #458), so that site is not routed
through here. The DYNAMODB_ENDPOINT override remains unvalidated (#523).

``DEFAULT_BOTO_CONFIG`` bounds every socket this module hands out: a hung
connection fails fast (3s connect, 5s read) and standard-mode retries kick in,
so no Lambda invocation can stall indefinitely on a silent peer.
"""

import os
from typing import TYPE_CHECKING, Any, Optional, cast
from urllib.parse import urlparse

import boto3
from botocore.config import Config

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_s3.client import S3Client

# The shared botocore config for every client built here and for the DynamoDB
# resource/client in utils.dynamodb and storage.uow (SHOULD-2): bounded socket
# timeouts plus standard-mode retries (1 initial attempt + 3 retries) instead
# of botocore's defaults.
#
# The retries dict uses botocore's normalized ``total_max_attempts`` spelling
# on purpose: the first real client build rewrites a ``max_attempts`` key IN
# PLACE (pops it, sets ``total_max_attempts = value + 1``), so a shared Config
# spelled ``max_attempts`` would permanently mutate after the first client
# build. ``total_max_attempts`` survives client builds untouched and means the
# same thing: four total attempts, standard mode.
DEFAULT_BOTO_CONFIG = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 4, "mode": "standard"})


def _validated_endpoint_override(env_name: str) -> Optional[str]:
    """Read a service endpoint override from the environment and validate it.

    Args:
        env_name: Name of the environment variable holding the override

    Returns:
        The override value, or None when the variable is unset

    Raises:
        ValueError: If the variable is set but is not an http(s) URL with a host
    """
    value = os.getenv(env_name)
    if value is None:
        return None
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid {env_name} '{value}': must be an http(s) URL with a host")
    return value


def get_cognito_client() -> Any:
    """Get a Cognito IDP client, honoring the COGNITO_ENDPOINT override."""
    return boto3.client(
        "cognito-idp", endpoint_url=_validated_endpoint_override("COGNITO_ENDPOINT"), config=DEFAULT_BOTO_CONFIG
    )


def get_s3_client(override: Any = None) -> "S3Client":
    """Get an S3 client, honoring the S3_ENDPOINT override.

    Args:
        override: Test slot — when set, returned as-is instead of
            constructing a real client

    Returns:
        The override when provided, otherwise a boto3 S3 client
    """
    if override is not None:
        return cast("S3Client", override)
    return boto3.client("s3", endpoint_url=_validated_endpoint_override("S3_ENDPOINT"), config=DEFAULT_BOTO_CONFIG)
