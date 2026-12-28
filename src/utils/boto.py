"""Shared boto3 client factories with validated endpoint overrides (#523, #575)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any, Optional, cast
from urllib.parse import ParseResult, urlparse

import boto3
from botocore.config import Config

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_s3.client import S3Client

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_s3_clients: dict[tuple[str | None, str | None, str | None], "S3Client"] = {}


def _validate_endpoint_host(env_name: str, parsed: ParseResult) -> None:
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Invalid {env_name}: must be an http(s) URL with a host")
    if parsed.scheme == "http" and parsed.hostname.lower() not in _LOOPBACK_HOSTS:
        raise ValueError(f"Invalid {env_name}: http is only allowed for loopback hosts")


def _validate_endpoint_parts(env_name: str, parsed: ParseResult) -> None:
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"Invalid {env_name}: credentials are not allowed in endpoint URL")
    if parsed.query or parsed.fragment:
        raise ValueError(f"Invalid {env_name}: query and fragment are not allowed in endpoint URL")


def validated_endpoint_override(env_name: str) -> Optional[str]:
    value = os.getenv(env_name)
    if value is None:
        return None
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValueError(f"Invalid {env_name}: whitespace and control characters are not allowed in endpoint URL")
    try:
        parsed = urlparse(value)
        # Access port eagerly so urlparse validates numeric and range bounds.
        _ = parsed.port
    except ValueError:
        raise ValueError(f"Invalid {env_name}: malformed endpoint URL") from None
    _validate_endpoint_host(env_name, parsed)
    _validate_endpoint_parts(env_name, parsed)
    return value


_validated_endpoint_override = validated_endpoint_override


def get_cognito_client() -> Any:
    return boto3.client("cognito-idp", endpoint_url=validated_endpoint_override("COGNITO_ENDPOINT"))


def reset_s3_client() -> None:
    _s3_clients.clear()


def get_s3_client(override: Any = None) -> "S3Client":
    if override is not None:
        return cast("S3Client", override)
    endpoint_url = validated_endpoint_override("S3_ENDPOINT")
    cache_key = (endpoint_url, os.getenv("AWS_DEFAULT_REGION"), os.getenv("AWS_REGION"))
    if cache_key in _s3_clients:
        return _s3_clients[cache_key]
    if endpoint_url is not None:
        # Emulators on loopback require SigV4 path-style bucket addressing.
        client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
    else:
        client = boto3.client("s3", endpoint_url=None)
    _s3_clients[cache_key] = client
    return client
