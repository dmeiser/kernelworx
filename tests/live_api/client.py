"""Shared client for the live HTTPS security-contract suite (``tests/live_api/``).

These tests pin the wire-level security posture of a DEPLOYED stack over
HTTPS — AppSync auth-mode exclusivity, resolver-level isolation, and the
error-code vocabulary — so everything here talks to real endpoints using the
same header rules as the TS integration suite
(``tests/integration/setup/apolloClient.ts``):

* Cognito callers send the RAW ID token in ``Authorization`` (no ``Bearer``
  prefix — AppSync Cognito auth expects the raw token);
* the API-key mode sends ``x-api-key`` and never a session;
* anonymous sends neither.

Sign-in mirrors ``tests/integration/setup/cognitoAuth.ts``: USER_PASSWORD_AUTH
against the KernelWorx-Web client, answering a SOFTWARE_TOKEN_MFA challenge
with the provisioned TOTP secret (#336).
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any

import boto3

from tests.e2e.utils.totp import generate_totp

# The tofu-managed web app client (tofu/application/modules/cognito/main.tf).
# list_user_pool_clients returns clients in pool order and index 0 is not
# necessarily this one — a separately created client without
# ALLOW_USER_PASSWORD_AUTH has been observed there, so resolution must select
# by name and never fall back to a positional pick (#567).
WEB_CLIENT_NAME = "KernelWorx-Web"

# One timeout for every live call: enough for a cold CloudFront edge to answer
# without letting a stuck connection hang the whole suite.
_REQUEST_TIMEOUT_SECONDS = 30.0


def security_contract(*contract_ids: str) -> Callable[..., Any]:
    """Mark a test as covering the named security contracts.

    Repeatable: decoration merges the new IDs with any already recorded on
    the function, so one test can satisfy several contracts without losing
    earlier marks.
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        func.__security_contracts__ = tuple(
            sorted(set(getattr(func, "__security_contracts__", ())) | set(contract_ids))
        )
        return func

    return decorator


@dataclass(frozen=True)
class GraphQLResult:
    """The outcome of one GraphQL call, exactly as the wire delivered it."""

    status_code: int
    data: dict[str, Any] | None
    errors: list[dict[str, Any]]
    raw_body: str

    @property
    def error_codes(self) -> list[str]:
        """Every non-empty error-code token carried by this result's errors.

        AppSync surfaces codes in several shapes depending on the failure
        path (``extensions.errorCode`` from resolvers, ``extensions.code``
        from some mapping templates, ``errorInfo.errorCode``, and the raw
        ``errorType``), so all four are collected.
        """
        tokens: list[str] = []
        for err in self.errors:
            extensions = err.get("extensions")
            error_info = err.get("errorInfo")
            candidates: list[Any] = []
            if isinstance(extensions, dict):
                candidates.append(extensions.get("errorCode"))
                candidates.append(extensions.get("code"))
            if isinstance(error_info, dict):
                candidates.append(error_info.get("errorCode"))
            candidates.append(err.get("errorType"))
            tokens.extend(candidate for candidate in candidates if isinstance(candidate, str) and candidate)
        return tokens

    @property
    def error_messages(self) -> list[str]:
        """The ``message`` of every error that carries one."""
        return [err["message"] for err in self.errors if isinstance(err.get("message"), str)]

    @property
    def is_ok(self) -> bool:
        """True when the call succeeded end to end: HTTP 200, no GraphQL errors, data present."""
        return self.status_code == 200 and not self.errors and self.data is not None


def expect_data(result: GraphQLResult, field: str) -> Any:
    """Assert the call succeeded and return ``result.data[field]``."""
    assert result.status_code == 200, f"expected HTTP 200, got {result.status_code}: {result.raw_body[:500]}"
    assert not result.errors, f"expected no GraphQL errors, got {result.errors!r}"
    assert result.data is not None, "expected a data object in the response body"
    assert field in result.data, f"expected field {field!r} among {sorted(result.data)}"
    return result.data[field]


def _code_matches(code: str, allowed: str) -> bool:
    """Case-insensitive match when either token contains the other as a substring.

    Covers the exact-vocabulary case (``FORBIDDEN`` == ``FORBIDDEN``), the
    wrapped case (``unauthorized`` inside ``unauthorizedException``), and an
    abbreviated reported code inside a full allowed token.
    """
    return allowed.lower() in code.lower() or code.lower() in allowed.lower()


def expect_denied(
    result: GraphQLResult,
    allowed_codes: Collection[str] | None = None,
    *,
    allow_null_field: str | None = None,
) -> None:
    """Assert the call was denied, optionally pinning the expected code vocabulary.

    AppSync isolates unauthorized reads two ways: some fields simply return
    ``null`` (the resolver refuses to reveal existence — pass
    *allow_null_field* for those, e.g. ``getProfile``), while refusals for
    authenticated callers surface as GraphQL errors or bare HTTP 401/403.
    When *allowed_codes* is given and the result carries GraphQL errors, at
    least one reported code (or ``errorType``) must match the vocabulary —
    or, when ``UNAUTHORIZED`` is among the allowed codes, an HTTP 401/403
    status alone counts as the denial.
    """
    if (
        allow_null_field is not None
        and result.status_code == 200
        and not result.errors
        and result.data is not None
        and result.data.get(allow_null_field) is None
    ):
        return

    assert result.status_code in (401, 403) or bool(result.errors), (
        f"expected a denial (HTTP 401/403 or GraphQL errors), got status {result.status_code} "
        f"with body {result.raw_body[:500]}"
    )
    if allowed_codes is None or not result.errors:
        return
    tokens = result.error_codes  # already includes every errorType token
    if any(_code_matches(token, allowed) for token in tokens for allowed in allowed_codes):
        return
    unauthorized_allowed = any(allowed.lower() == "unauthorized" for allowed in allowed_codes)
    assert unauthorized_allowed and result.status_code in (401, 403), (
        f"denied, but error codes {tokens!r} match none of {sorted(allowed_codes)!r} (HTTP {result.status_code})"
    )


def decode_jwt_payload(token: str) -> dict[str, Any]:
    """Decode a JWT's payload segment (the signature is NOT verified — test-only)."""
    payload = token.split(".")[1]
    # Cognito emits base64url without padding; urlsafe_b64decode requires RFC 4648 padding.
    padded = payload + "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(padded))


def resolve_web_client_id(cognito_client: Any, user_pool_id: str, explicit_client_id: str | None = None) -> str:
    """Resolve the KernelWorx-Web app client ID for *user_pool_id*.

    Uses *explicit_client_id* when given. Otherwise pages through
    ``list_user_pool_clients`` and selects by name, never positionally: the
    pool's first client is not necessarily the tofu-managed web client, and
    a wrong pick yields a client without ALLOW_USER_PASSWORD_AUTH (#567).
    """
    if explicit_client_id:
        return explicit_client_id
    paginator = cognito_client.get_paginator("list_user_pool_clients")
    for page in paginator.paginate(UserPoolId=user_pool_id, PaginationConfig={"PageSize": 60}):
        for client in page.get("UserPoolClients", []):
            if client.get("ClientName") == WEB_CLIENT_NAME:
                client_id = client.get("ClientId")
                if client_id:
                    return str(client_id)
    raise RuntimeError(
        f"user pool {user_pool_id} has no '{WEB_CLIENT_NAME}' app client; refusing to guess "
        "a client ID (the pool's first client is not necessarily the web client)"
    )


@dataclass(frozen=True)
class CognitoSession:
    """A completed Cognito USER_PASSWORD_AUTH sign-in."""

    id_token: str
    access_token: str
    sub: str
    email: str
    account_id: str


def sign_in_cognito(
    email: str,
    password: str,
    *,
    region: str,
    user_pool_id: str,
    client_id: str | None = None,
    totp_secret: str | None = None,
) -> CognitoSession:
    """Sign a test user in through Cognito and return the session tokens.

    The ID token is decoded for ``sub`` and ``email``; the account ID is
    ``ACCOUNT#<sub>``. The owner admin user has a provisioned TOTP device
    (#336), so *totp_secret* must be supplied for that user — Cognito answers
    their password auth with a SOFTWARE_TOKEN_MFA challenge instead of tokens.
    """
    cognito_client = boto3.client("cognito-idp", region_name=region)
    resolved_client_id = resolve_web_client_id(cognito_client, user_pool_id, client_id)
    response = cognito_client.initiate_auth(
        AuthFlow="USER_PASSWORD_AUTH",
        ClientId=resolved_client_id,
        AuthParameters={"USERNAME": email, "PASSWORD": password},
    )
    if response.get("ChallengeName") == "SOFTWARE_TOKEN_MFA":
        if not totp_secret:
            raise RuntimeError(
                f"Cognito challenged {email} with SOFTWARE_TOKEN_MFA but no TOTP secret was "
                "provided (set TEST_OWNER_TOTP_SECRET; provisioned by scripts/create-test-users.sh)"
            )
        session = response.get("Session")
        if not session:
            raise RuntimeError(f"Cognito returned a SOFTWARE_TOKEN_MFA challenge for {email} without a session")
        response = cognito_client.respond_to_auth_challenge(
            ClientId=resolved_client_id,
            ChallengeName="SOFTWARE_TOKEN_MFA",
            Session=session,
            ChallengeResponses={"USERNAME": email, "SOFTWARE_TOKEN_MFA_CODE": generate_totp(totp_secret)},
        )
    auth_result = response.get("AuthenticationResult") or {}
    id_token = auth_result.get("IdToken")
    if not id_token:
        raise RuntimeError(f"Cognito returned no tokens for {email}")
    payload = decode_jwt_payload(id_token)
    sub = str(payload.get("sub") or "")
    return CognitoSession(
        id_token=id_token,
        access_token=str(auth_result.get("AccessToken") or ""),
        sub=sub,
        email=str(payload.get("email") or ""),
        account_id=f"ACCOUNT#{sub}",
    )


def _result_from_body(status_code: int, raw_body: str) -> GraphQLResult:
    """Build a GraphQLResult from a wire body, tolerating non-JSON responses."""
    try:
        parsed = json.loads(raw_body)
    except json.JSONDecodeError:
        parsed = None
    if not isinstance(parsed, dict):
        return GraphQLResult(status_code=status_code, data=None, errors=[], raw_body=raw_body)
    data = parsed.get("data")
    errors = parsed.get("errors")
    return GraphQLResult(
        status_code=status_code,
        data=data if isinstance(data, dict) else None,
        errors=[err for err in errors if isinstance(err, dict)] if isinstance(errors, list) else [],
        raw_body=raw_body,
    )


@dataclass(frozen=True)
class LiveGraphQLClient:
    """A thin HTTP client for one auth posture against the deployed AppSync.

    The header rules mirror ``tests/integration/setup/apolloClient.ts``:
    Cognito-authenticated callers send the RAW ID token in ``Authorization``
    (no ``Bearer`` prefix — AppSync Cognito auth expects the raw token); the
    API-key mode sends ``x-api-key`` and never a session; anonymous sends
    neither.
    """

    endpoint: str
    mode: str
    id_token: str | None = None
    access_token: str | None = None
    api_key: str | None = None
    sub: str | None = None
    account_id: str | None = None
    email: str | None = None
    timeout: float = _REQUEST_TIMEOUT_SECONDS

    def execute(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        operation_name: str | None = None,
    ) -> GraphQLResult:
        """POST *query* and return the wire result; HTTP statuses never raise."""
        payload: dict[str, Any] = {"query": query}
        if variables:
            payload["variables"] = variables
        if operation_name:
            payload["operationName"] = operation_name
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if self.id_token:
            # AppSync Cognito auth expects the raw ID token — no "Bearer " prefix
            # (matching apolloClient.ts's authLink, which sends tokens.idToken as-is).
            request.add_header("Authorization", self.id_token)
        elif self.api_key:
            request.add_header("x-api-key", self.api_key)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status_code = response.status
                raw_body = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            status_code = error.code
            raw_body = error.read().decode("utf-8", errors="replace")
        return _result_from_body(status_code, raw_body)


def s3_presigned_post_upload(
    upload_url: str,
    fields: Mapping[str, str],
    content_bytes: bytes,
    content_type: str,
    filename: str = "qr.png",
) -> tuple[int, str]:
    """Upload *content_bytes* to a pre-signed S3 POST; return ``(status_code, body)``.

    Every form field from *fields* is written BEFORE the ``file`` part: S3
    evaluates the POST conditions in order and rejects a request whose file
    part precedes a condition field.
    """
    boundary = uuid.uuid4().hex
    body = bytearray()
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        body.extend(value.encode("utf-8"))
        body.extend(b"\r\n")
    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode("utf-8"))
    body.extend(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
    body.extend(content_bytes)
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode("utf-8"))
    request = urllib.request.Request(
        upload_url,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=_REQUEST_TIMEOUT_SECONDS) as response:
            return response.status, response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", errors="replace")
