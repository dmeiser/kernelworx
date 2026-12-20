from functools import lru_cache
from typing import Any, Dict

import boto3

try:  # pragma: no cover
    from utils.logging import get_logger
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.logging import get_logger

logger = get_logger(__name__)

SOFTWARE_TOKEN_MFA = "SOFTWARE_TOKEN_MFA"
SMS_MFA = "SMS_MFA"
WEB_AUTHN_MFA = "WEB_AUTHN_MFA"
MFA_PREFERENCES = frozenset({SOFTWARE_TOKEN_MFA, SMS_MFA, WEB_AUTHN_MFA})
# Must stay "mfa" (see ADR-0005; read by frontend and enforcement guard).
MFA_CLAIM = "mfa"


@lru_cache(maxsize=1)
def _cognito_client() -> Any:
    return boto3.client("cognito-idp")


def _is_federated(user_attributes: Dict[str, Any]) -> bool:
    identities = user_attributes.get("identities")
    if not identities:
        return False
    if isinstance(identities, str):
        return bool(identities.strip() and identities.strip() != "[]")
    if isinstance(identities, (list, dict)):
        return bool(identities)
    return True


def _resolve_mfa(event: Dict[str, Any]) -> bool:
    user_attributes = event.get("request", {}).get("userAttributes", {})
    if _is_federated(user_attributes):
        logger.info("pre-token-generation: federated identity -> mfa=false")
        return False

    user_pool_id = event.get("userPoolId", "")
    sub = user_attributes.get("sub")
    username = sub or event.get("userName", "")
    if not user_pool_id or not username:
        logger.warning("pre-token-generation: missing userPoolId or sub; setting mfa=false")
        return False
    try:
        response = _cognito_client().admin_get_user(UserPoolId=user_pool_id, Username=username)
    except Exception:
        logger.warning(
            "pre-token-generation: AdminGetUser failed; setting mfa=false (fail-closed)",
            sub=sub,
            exc_info=True,
        )
        return False
    return _has_enabled_mfa(response)


def _has_enabled_mfa(admin_get_user_response: Dict[str, Any]) -> bool:
    preferred: str | None = admin_get_user_response.get("PreferredMfaSetting")
    if preferred in MFA_PREFERENCES:
        return True
    return bool(admin_get_user_response.get("UserMFASettingList"))


def _set_mfa_claim(event: Dict[str, Any], value: bool) -> None:
    claims = {MFA_CLAIM: value}
    override: Dict[str, Any] = {
        "idTokenGeneration": {"claimsToAddOrOverride": claims},
        "accessTokenGeneration": {"claimsToAddOrOverride": claims},
    }
    group_configuration = event.get("request", {}).get("groupConfiguration")
    if group_configuration is not None:
        override["groupOverrideDetails"] = group_configuration
    event.setdefault("response", {})["claimsAndScopeOverrideDetails"] = override


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    value = False
    try:
        value = _resolve_mfa(event)
        _set_mfa_claim(event, value)
    except Exception:
        logger.warning("pre-token-generation: unexpected error; failing closed (mfa=false)", exc_info=True)
        value = False
        try:
            _set_mfa_claim(event, False)
        except Exception:
            logger.warning(
                "pre-token-generation: could not set mfa=false; returning event unmodified",
                exc_info=True,
            )
    # Static message: CodeQL taint-tracks trigger-event-derived values in logs.
    logger.info("pre-token-generation: mfa claim set on issued tokens")
    return event
