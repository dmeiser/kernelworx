from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

__all__ = [
    "GraphQLError",
    "base_url",
    "client_id",
    "error_summaries",
    "gql",
    "gql_raw",
    "identity_env_keys",
    "my_profiles",
    "my_units",
    "pool_id",
    "publish_base_url",
    "qa_identities",
    "region",
    "sign_in",
    "unit_admins",
    "unit_campaign_roster",
]

PERSONAS: tuple[str, ...] = ("admin", "admin2", "scout", "outside")

_EMAIL_VARS = {
    "admin": "TEST_QA_SHOW_SELL_ADMIN_EMAIL",
    "admin2": "TEST_QA_SHOW_SELL_ADMIN2_EMAIL",
    "scout": "TEST_QA_SHOW_SELL_SCOUT_EMAIL",
    "outside": "TEST_QA_SHOW_SELL_OUTSIDE_EMAIL",
}
_PASSWORD_VARS = {
    "admin": "TEST_QA_SHOW_SELL_ADMIN_PASSWORD",
    "admin2": "TEST_QA_SHOW_SELL_ADMIN2_PASSWORD",
    "scout": "TEST_QA_SHOW_SELL_SCOUT_PASSWORD",
    "outside": "TEST_QA_SHOW_SELL_OUTSIDE_PASSWORD",
}

_BASE_URL_VARS = ("TEST_QA_SHOW_SELL_BASE_URL", "E2E_BASE_URL")
_CLIENT_ID_VARS = ("TEST_USER_POOL_CLIENT_ID", "TEST_QA_SHOW_SELL_CLIENT_ID")
_REGION_VARS = ("TEST_REGION", "AWS_REGION")
_POOL_ID_VARS = ("TEST_USER_POOL_ID",)


def identity_env_keys() -> tuple[str, ...]:
    return (*_EMAIL_VARS.values(), *_PASSWORD_VARS.values())


class GraphQLError(RuntimeError):
    def __init__(self, message: str, codes: list[str], payload: dict[str, Any]) -> None:
        super().__init__(message)
        self.codes = codes
        self.payload = payload


def _first_env(names: tuple[str, ...]) -> str:
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def _require_env(names: tuple[str, ...], why: str) -> str:
    value = _first_env(names)
    if not value:
        raise EnvironmentError(f"{why}: set one of {' or '.join(names)}")
    return value


def qa_identities() -> dict[str, dict[str, str]]:
    keys = [*_EMAIL_VARS.values(), *_PASSWORD_VARS.values()]
    missing = [key for key in keys if not os.getenv(key, "").strip()]
    if missing:
        raise EnvironmentError(
            "the QA fixture identities are not in this environment: set "
            + ", ".join(missing)
            + " (the fixture script publishes them; see tests/e2e/README.md)"
        )
    return {
        persona: {"email": os.environ[_EMAIL_VARS[persona]], "password": os.environ[_PASSWORD_VARS[persona]]}
        for persona in PERSONAS
    }


def base_url() -> str:
    return _require_env(_BASE_URL_VARS, "the acceptance run needs the deployed app URL").rstrip("/")


def publish_base_url() -> str:
    origin = base_url()
    os.environ["E2E_BASE_URL"] = origin
    return origin


def client_id() -> str:
    return _require_env(_CLIENT_ID_VARS, "the acceptance run needs the app client id")


def region() -> str:
    return _first_env(_REGION_VARS) or "us-east-1"


def pool_id() -> str:
    return _first_env(_POOL_ID_VARS)


def _cognito_error(body: bytes) -> str:
    try:
        parsed = json.loads(body.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return body[:400].decode("utf-8", errors="replace")
    error_type = str(parsed.get("__type", "")).rsplit("#", 1)[-1] or "CognitoError"
    message = str(parsed.get("message") or parsed.get("msg") or "no message")
    return f"{error_type}: {message}"


def sign_in(email: str, password: str, app_client_id: str, pool_region: str) -> str:
    endpoint = f"https://cognito-idp.{pool_region}.amazonaws.com/"
    payload = {
        "AuthFlow": "USER_PASSWORD_AUTH",
        "ClientId": app_client_id,
        "AuthParameters": {"USERNAME": email, "PASSWORD": password},
    }
    request = urllib.request.Request(  # noqa: S310 - the host is the fixed Cognito endpoint
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/x-amz-json-1.1",
            "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = _cognito_error(exc.read())
        raise RuntimeError(f"sign-in as {email} failed: {detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"sign-in as {email} could not reach Cognito in {pool_region}: {exc}") from exc
    token = str((body.get("AuthenticationResult") or {}).get("IdToken") or "")
    if not token:
        raise RuntimeError(
            f"sign-in as {email} returned no ID token (challenge: {body.get('ChallengeName') or 'none'})"
        )
    return token


def error_summaries(payload: dict[str, Any]) -> list[dict[str, str]]:
    summaries = []
    for error in payload.get("errors") or []:
        extensions = error.get("extensions") or {}
        error_info = error.get("errorInfo") or {}
        code = (
            extensions.get("code")
            or extensions.get("errorCode")
            or extensions.get("errorType")
            or error.get("errorType")
            or error_info.get("errorCode")
            or ""
        )
        summaries.append({"message": str(error.get("message", "")), "code": str(code)})
    return summaries


def gql_raw(token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    body = {"query": query, "variables": variables or {}}
    request = urllib.request.Request(  # noqa: S310 - same-origin GraphQL over the deployed app
        f"{base_url()}/graphql",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read().decode("utf-8") or "{}")


def gql(token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = gql_raw(token, query, variables)
    errors = payload.get("errors") or []
    if errors:
        messages = "; ".join(str(error.get("message", "")) for error in errors)
        codes = [entry["code"] for entry in error_summaries(payload)]
        raise GraphQLError(messages, codes, payload)
    return payload.get("data") or {}


def my_profiles(token: str) -> list[dict[str, Any]]:
    data = gql(token, "query { listMyProfiles(limit: 100) { profiles { profileId sellerName } } }")
    return list(((data.get("listMyProfiles") or {}).get("profiles")) or [])


def my_units(token: str) -> list[dict[str, Any]]:
    data = gql(
        token,
        "query { myUnits(page: {limit: 50}) { items { unitId unitType unitNumber city state displayName } } }",
    )
    return [dict(item) for item in ((data.get("myUnits") or {}).get("items")) or []]


def unit_admins(token: str, unit_id: str) -> list[dict[str, Any]]:
    data = gql(
        token,
        """query Admins($unitId: ID!) {
            unitAdmins(unitId: $unitId, page: {limit: 50}) { items { accountId email role } }
          }""",
        {"unitId": unit_id},
    )
    return [dict(item) for item in ((data.get("unitAdmins") or {}).get("items")) or []]


def unit_campaign_roster(token: str, unit_campaign_id: str) -> list[dict[str, Any]]:
    data = gql(
        token,
        """query Roster($unitCampaignId: ID!) {
            unitCampaignRoster(unitCampaignId: $unitCampaignId, page: {limit: 50}) {
              items { campaignId profileId status guardVersion }
            }
          }""",
        {"unitCampaignId": unit_campaign_id},
    )
    return list(((data.get("unitCampaignRoster") or {}).get("items")) or [])
