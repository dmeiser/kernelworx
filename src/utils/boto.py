"""Shared boto3 client factories with validated endpoint overrides (#523, #575)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any, Optional, cast
from urllib.parse import urlparse

import boto3
from botocore.config import Config

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_s3.client import S3Client


def validated_endpoint_override(env_name: str) -> Optional[str]:
    value = os.getenv(env_name)
    if value is None:
        return None
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid {env_name} '{value}': must be an http(s) URL with a host")
    return value


_validated_endpoint_override = validated_endpoint_override


def get_cognito_client() -> Any:
    return boto3.client("cognito-idp", endpoint_url=validated_endpoint_override("COGNITO_ENDPOINT"))


def get_s3_client(override: Any = None) -> "S3Client":
    if override is not None:
        return cast("S3Client", override)
    endpoint_url = validated_endpoint_override("S3_ENDPOINT")
    if endpoint_url is not None:
        # Emulators on loopback require SigV4 path-style bucket addressing.
        return boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
    return boto3.client("s3", endpoint_url=None)
