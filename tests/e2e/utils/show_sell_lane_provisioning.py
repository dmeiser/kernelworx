from __future__ import annotations

import json
import os
import re
import secrets
import stat
import string
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from tests.e2e.utils.show_sell_lane_ids import (
    DEFAULT_WORKERS,
    MAX_LANES,
    RUN_ID_PATTERN,
    format_lane_id,
)

__all__ = [
    "DEFAULT_DEV_DOMAIN",
    "DEFAULT_EPHEMERAL_DOMAIN",
    "DEFAULT_WORKERS",
    "GLOBAL_ADMIN_GROUP",
    "LANE_PERSONAS",
    "MAX_LANES",
    "PERSONA_DISPLAY_TEMPLATES",
    "LaneAccount",
    "LaneApiSession",
    "LanePool",
    "LaneProvisioningError",
    "PoolMode",
    "ProvisionedLane",
    "RevocableShareHandle",
    "SecretLeakError",
    "SharePermission",
    "assert_no_global_admin",
    "authenticate_lane_sessions",
    "build_lane_specs",
    "generate_strong_password",
    "load_credentials_from_env",
    "load_credentials_from_secrets_file",
    "provision_lane_pool",
    "provision_pool_before_workers",
    "scan_for_secrets",
    "setup_revocable_share",
]

LANE_PERSONAS: tuple[str, ...] = ("alex", "casey", "morgan", "riley", "taylor")
GLOBAL_ADMIN_GROUP = "ADMIN"
DEFAULT_DEV_DOMAIN = "example.com"
DEFAULT_EPHEMERAL_DOMAIN = "kernelworx.test"

PERSONA_DISPLAY_TEMPLATES: dict[str, str] = {
    "alex": "Alex Kernel {lane_id}",
    "casey": "Casey Kernel {lane_id}",
    "morgan": "Morgan Parent {lane_id}",
    "riley": "Riley Outsider {lane_id}",
    "taylor": "Taylor Collaborator {lane_id}",
}

_PASSWORD_ALPHABET = string.ascii_letters + string.digits + "!@#$%^&*-_+="
_SECRET_KEY_NAMES: frozenset[str] = frozenset({"password", "secret", "id_token", "access_token", "refresh_token"})
# Names that merely embed a secret word (temporaryPassword, clientSecret, bearerToken,
# user_password) or carry an authorization header leak secrets just like the exact names above.
_SECRET_KEY_SUFFIXES: tuple[str, ...] = ("password", "secret", "token", "authorization")
# Pagination cursors are not credentials, and boolean flags (rotateToken: False/True) carry no
# capability either: neither may be flagged as a leaked secret.
_NON_SECRET_KEY_NAMES: frozenset[str] = frozenset({"next_token", "pagination_token"})
_CAMEL_BOUNDARY = re.compile(r"([a-z0-9])([A-Z])")


class PoolMode(StrEnum):
    PERSISTENT_DEV = "persistent_dev"
    EPHEMERAL = "ephemeral"


class SharePermission(StrEnum):
    READ = "READ"
    WRITE = "WRITE"


class LaneProvisioningError(RuntimeError): ...


class SecretLeakError(LaneProvisioningError): ...


class CognitoAdminClient(Protocol):
    def admin_create_user(self, **kwargs: Any) -> dict[str, Any]: ...

    def admin_set_user_password(self, **kwargs: Any) -> dict[str, Any]: ...

    def admin_update_user_attributes(self, **kwargs: Any) -> dict[str, Any]: ...

    def admin_list_groups_for_user(self, **kwargs: Any) -> dict[str, Any]: ...


@dataclass(frozen=True)
class LaneAccount:
    lane_id: str
    lane_index: int
    persona: str
    username: str
    display_name: str
    pool_mode: PoolMode
    run_id: str | None = None
    is_global_admin: bool = False
    confirmed: bool = False

    def __post_init__(self) -> None:
        if self.persona not in LANE_PERSONAS:
            raise LaneProvisioningError(f"unknown lane persona {self.persona!r}")
        if self.is_global_admin:
            raise LaneProvisioningError(
                f"lane persona {self.username!r} must never be configured as global {GLOBAL_ADMIN_GROUP}"
            )

    def public_summary(self) -> dict[str, Any]:
        return {
            "laneId": self.lane_id,
            "laneIndex": self.lane_index,
            "persona": self.persona,
            "username": self.username,
            "displayName": self.display_name,
            "poolMode": self.pool_mode.value,
            "runId": self.run_id,
            "isGlobalAdmin": False,
            "confirmed": self.confirmed,
        }


@dataclass(frozen=True)
class ProvisionedLane:
    lane_id: str
    lane_index: int
    pool_mode: PoolMode
    accounts: dict[str, LaneAccount]
    run_id: str | None = None

    def public_summary(self) -> dict[str, Any]:
        return {
            "laneId": self.lane_id,
            "laneIndex": self.lane_index,
            "poolMode": self.pool_mode.value,
            "runId": self.run_id,
            "accounts": {persona: acct.public_summary() for persona, acct in sorted(self.accounts.items())},
        }


@dataclass
class LanePool:
    user_pool_id: str
    pool_mode: PoolMode
    lanes: dict[str, ProvisionedLane]
    run_id: str | None = None
    provisioned_before_workers: bool = False
    _credentials: dict[str, str] = field(default_factory=dict, repr=False)

    def __repr__(self) -> str:
        return (
            f"LanePool(user_pool_id={self.user_pool_id!r}, pool_mode={self.pool_mode.value!r}, "
            f"lane_count={len(self.lanes)}, run_id={self.run_id!r}, "
            f"provisioned_before_workers={self.provisioned_before_workers!r}, credentials='***')"
        )

    def credential_for(self, username: str) -> str:
        secret = self._credentials.get(username)
        if not secret:
            raise LaneProvisioningError(f"missing credential for lane user {username!r}")
        return secret

    def all_secrets(self) -> tuple[str, ...]:
        return tuple(value for value in self._credentials.values() if value)

    def all_usernames(self) -> tuple[str, ...]:
        names: list[str] = []
        for lane in sorted(self.lanes.values(), key=lambda item: item.lane_index):
            for persona in LANE_PERSONAS:
                if persona in lane.accounts:
                    names.append(lane.accounts[persona].username)
        return tuple(names)

    def public_manifest(self) -> dict[str, Any]:
        manifest = {
            "userPoolId": self.user_pool_id,
            "poolMode": self.pool_mode.value,
            "runId": self.run_id,
            "laneCount": len(self.lanes),
            "provisionedBeforeWorkers": self.provisioned_before_workers,
            "lanes": {lid: lane.public_summary() for lid, lane in sorted(self.lanes.items())},
        }
        scan_for_secrets(manifest, self.all_secrets())
        return manifest


class LaneApiSession:
    def __init__(
        self,
        *,
        lane_id: str,
        persona: str,
        username: str,
        token: str,
        gql_fn: Callable[[str, str, dict[str, Any] | None], dict[str, Any]],
    ) -> None:
        if not token:
            raise LaneProvisioningError(f"empty bearer token for {lane_id}/{persona}")
        self.lane_id = lane_id
        self.persona = persona
        self.username = username
        self._token = token
        self._gql_fn = gql_fn

    def __repr__(self) -> str:
        return (
            f"LaneApiSession(lane_id={self.lane_id!r}, persona={self.persona!r}, "
            f"username={self.username!r}, token='***')"
        )

    @property
    def token(self) -> str:
        return self._token

    def query(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._gql_fn(self._token, query, variables)


@dataclass
class RevocableShareHandle:
    lane_id: str
    owner_persona: str
    target_persona: str
    target_account_id: str
    profile_id: str
    permission: SharePermission
    share_id: str
    revoke_fn: Callable[[], dict[str, Any]] = field(repr=False)
    revoked: bool = False
    revocation_count: int = 0

    def revoke(self) -> dict[str, Any]:
        if self.revoked:
            return {"alreadyRevoked": True, "shareId": self.share_id}
        result = self.revoke_fn()
        self.revoked = True
        self.revocation_count += 1
        return result


def generate_strong_password(length: int = 24) -> str:
    if length < 16:
        raise LaneProvisioningError("lane passwords must be at least 16 characters long")
    while True:
        candidate = "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(length))
        if (
            any(ch.islower() for ch in candidate)
            and any(ch.isupper() for ch in candidate)
            and any(ch.isdigit() for ch in candidate)
            and any(not ch.isalnum() for ch in candidate)
        ):
            return candidate


def _validate_pool_config(lane_count: int, pool_mode: PoolMode, run_id: str | None) -> None:
    if isinstance(lane_count, bool) or not isinstance(lane_count, int):
        raise LaneProvisioningError(f"lane_count must be an int, got {lane_count!r}")
    if not 1 <= lane_count <= MAX_LANES:
        raise LaneProvisioningError(f"lane_count must be between 1 and {MAX_LANES}, got {lane_count}")
    if pool_mode == PoolMode.EPHEMERAL:
        if not run_id or not RUN_ID_PATTERN.fullmatch(run_id):
            raise LaneProvisioningError(
                f"ephemeral lane pools require a valid RUN_ID matching <epoch>-<6-hex>, got {run_id!r}"
            )


def _lane_username(
    lane_index: int,
    persona: str,
    pool_mode: PoolMode,
    *,
    max_lanes: int,
    run_id: str | None,
    domain: str,
) -> str:
    width = max(2, len(str(max_lanes)))
    padded = f"{lane_index:0{width}d}"
    if pool_mode == PoolMode.EPHEMERAL:
        return f"ss-{run_id}-lane-{padded}-{persona}@{domain}"
    return f"ss-lane-{padded}-{persona}@{domain}"


def build_lane_specs(
    *,
    lane_count: int = DEFAULT_WORKERS,
    pool_mode: PoolMode = PoolMode.PERSISTENT_DEV,
    run_id: str | None = None,
    domain: str | None = None,
) -> dict[str, ProvisionedLane]:
    _validate_pool_config(lane_count, pool_mode, run_id)
    resolved_domain = domain or (DEFAULT_EPHEMERAL_DOMAIN if pool_mode == PoolMode.EPHEMERAL else DEFAULT_DEV_DOMAIN)
    lanes: dict[str, ProvisionedLane] = {}
    for idx in range(1, lane_count + 1):
        lane_id = format_lane_id(idx, max_lanes=lane_count)
        accounts = {
            persona: LaneAccount(
                lane_id=lane_id,
                lane_index=idx,
                persona=persona,
                username=_lane_username(
                    idx,
                    persona,
                    pool_mode,
                    max_lanes=lane_count,
                    run_id=run_id,
                    domain=resolved_domain,
                ),
                display_name=PERSONA_DISPLAY_TEMPLATES[persona].format(lane_id=lane_id),
                pool_mode=pool_mode,
                run_id=run_id,
                is_global_admin=False,
                confirmed=False,
            )
            for persona in LANE_PERSONAS
        }
        lanes[lane_id] = ProvisionedLane(
            lane_id=lane_id,
            lane_index=idx,
            pool_mode=pool_mode,
            accounts=accounts,
            run_id=run_id,
        )
    return lanes


def load_credentials_from_env(
    lanes: Mapping[str, ProvisionedLane],
    env: Mapping[str, str] | None = None,
    *,
    prefix: str = "SS_LANE",
) -> dict[str, str]:
    source = os.environ if env is None else env
    credentials: dict[str, str] = {}
    missing: list[str] = []
    for lane in sorted(lanes.values(), key=lambda item: item.lane_index):
        for persona in LANE_PERSONAS:
            acct = lane.accounts[persona]
            key = f"{prefix}_{lane.lane_id}_{persona.upper()}_PASSWORD"
            value = source.get(key, "").strip()
            if not value:
                missing.append(key)
            else:
                credentials[acct.username] = value
    if missing:
        raise LaneProvisioningError("missing lane credential environment variables: " + ", ".join(missing))
    return credentials


def load_credentials_from_secrets_file(path: Path) -> dict[str, str]:
    resolved = Path(path)
    if not resolved.exists():
        raise LaneProvisioningError(f"secrets file not found: {resolved}")
    mode = stat.S_IMODE(resolved.stat().st_mode)
    if mode & 0o077:
        raise LaneProvisioningError(f"secrets file {resolved} has overly permissive mode {oct(mode)}; require 0o600")
    raw = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise LaneProvisioningError(f"secrets file {resolved} must contain a JSON object")
    credentials: dict[str, str] = {}
    for username, password in raw.items():
        if not isinstance(username, str) or not isinstance(password, str) or not password.strip():
            raise LaneProvisioningError(f"invalid credential entry for {username!r}")
        credentials[username] = password
    return credentials


def _scan_node(node: Any, secret_values: tuple[str, ...], path: str) -> None:
    if isinstance(node, Mapping):
        for key, value in node.items():
            normalized_key = _CAMEL_BOUNDARY.sub(r"\1_\2", str(key)).lower()
            is_secret_key = normalized_key in _SECRET_KEY_NAMES or normalized_key.endswith(_SECRET_KEY_SUFFIXES)
            if (
                is_secret_key
                and normalized_key not in _NON_SECRET_KEY_NAMES
                and not isinstance(value, bool)
                and value not in (None, "", "***")
            ):
                raise SecretLeakError(f"secret key {key!r} exposed at {path}.{key}")
            _scan_node(value, secret_values, f"{path}.{key}")
        return
    if isinstance(node, (list, tuple, set)):
        for index, item in enumerate(node):
            _scan_node(item, secret_values, f"{path}[{index}]")
        return
    if isinstance(node, str):
        for secret in secret_values:
            if secret and secret in node:
                raise SecretLeakError(f"credential or token value leaked at {path}")


def scan_for_secrets(payload: Any, secret_values: Iterable[str]) -> None:
    values = tuple(value for value in secret_values if value)
    _scan_node(payload, values, "$")


def _is_username_exists_error(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    if isinstance(response, Mapping):
        code = str((response.get("Error") or {}).get("Code") or "")
        if code == "UsernameExistsException":
            return True
    return "UsernameExistsException" in type(exc).__name__ or "UsernameExistsException" in str(exc)


def assert_no_global_admin(
    cognito_client: CognitoAdminClient,
    user_pool_id: str,
    usernames: Sequence[str],
) -> None:
    for username in usernames:
        next_token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"UserPoolId": user_pool_id, "Username": username}
            if next_token:
                kwargs["NextToken"] = next_token
            response = cognito_client.admin_list_groups_for_user(**kwargs)
            groups = [str(group.get("GroupName", "")) for group in response.get("Groups") or []]
            if GLOBAL_ADMIN_GROUP in groups:
                raise LaneProvisioningError(
                    f"lane user {username!r} belongs to global {GLOBAL_ADMIN_GROUP} group; "
                    "lane personas must never carry global ADMIN privileges"
                )
            next_token = response.get("NextToken")
            if not next_token:
                break


def _provision_single_user(
    cognito_client: CognitoAdminClient,
    user_pool_id: str,
    account: LaneAccount,
    password: str,
) -> LaneAccount:
    try:
        cognito_client.admin_create_user(
            UserPoolId=user_pool_id,
            Username=account.username,
            MessageAction="SUPPRESS",
            TemporaryPassword=password,
            UserAttributes=[
                {"Name": "email", "Value": account.username},
                {"Name": "email_verified", "Value": "true"},
                {"Name": "name", "Value": account.display_name},
            ],
        )
    except Exception as exc:
        if not _is_username_exists_error(exc):
            raise LaneProvisioningError(f"failed to create lane user {account.username!r}: {exc}") from exc

    cognito_client.admin_set_user_password(
        UserPoolId=user_pool_id,
        Username=account.username,
        Password=password,
        Permanent=True,
    )
    cognito_client.admin_update_user_attributes(
        UserPoolId=user_pool_id,
        Username=account.username,
        UserAttributes=[
            {"Name": "email_verified", "Value": "true"},
            {"Name": "name", "Value": account.display_name},
        ],
    )
    return LaneAccount(
        lane_id=account.lane_id,
        lane_index=account.lane_index,
        persona=account.persona,
        username=account.username,
        display_name=account.display_name,
        pool_mode=account.pool_mode,
        run_id=account.run_id,
        is_global_admin=False,
        confirmed=True,
    )


def provision_lane_pool(
    *,
    cognito_client: CognitoAdminClient,
    user_pool_id: str,
    credentials: Mapping[str, str],
    lane_count: int = DEFAULT_WORKERS,
    pool_mode: PoolMode = PoolMode.PERSISTENT_DEV,
    run_id: str | None = None,
    domain: str | None = None,
) -> LanePool:
    if not user_pool_id.strip():
        raise LaneProvisioningError("user_pool_id must be non-empty")
    specs = build_lane_specs(
        lane_count=lane_count,
        pool_mode=pool_mode,
        run_id=run_id,
        domain=domain,
    )
    # Validate every required credential before touching Cognito: a partial pool is residue.
    missing_credentials = [
        lane.accounts[persona].username
        for lane in sorted(specs.values(), key=lambda item: item.lane_index)
        for persona in LANE_PERSONAS
        if not credentials.get(lane.accounts[persona].username, "")
    ]
    if missing_credentials:
        raise LaneProvisioningError(
            "missing secret credential for lane accounts: "
            + ", ".join(repr(username) for username in missing_credentials)
        )
    provisioned_lanes: dict[str, ProvisionedLane] = {}
    used_credentials: dict[str, str] = {}
    usernames: list[str] = []

    for lane_id, lane in sorted(specs.items(), key=lambda item: item[1].lane_index):
        confirmed_accounts: dict[str, LaneAccount] = {}
        for persona in LANE_PERSONAS:
            account = lane.accounts[persona]
            password = credentials.get(account.username, "")
            if not password:
                raise LaneProvisioningError(f"missing secret credential for lane account {account.username!r}")
            confirmed_accounts[persona] = _provision_single_user(
                cognito_client,
                user_pool_id,
                account,
                password,
            )
            used_credentials[account.username] = password
            usernames.append(account.username)
        provisioned_lanes[lane_id] = ProvisionedLane(
            lane_id=lane_id,
            lane_index=lane.lane_index,
            pool_mode=pool_mode,
            accounts=confirmed_accounts,
            run_id=run_id,
        )

    assert_no_global_admin(cognito_client, user_pool_id, usernames)

    return LanePool(
        user_pool_id=user_pool_id,
        pool_mode=pool_mode,
        lanes=provisioned_lanes,
        run_id=run_id,
        provisioned_before_workers=True,
        _credentials=used_credentials,
    )


def provision_pool_before_workers(
    *,
    provision_fn: Callable[[], LanePool],
    start_workers_fn: Callable[[LanePool], Any],
) -> Any:
    pool = provision_fn()
    if not pool.provisioned_before_workers:
        raise LaneProvisioningError("lane pool must complete Cognito provisioning before workers start")
    return start_workers_fn(pool)


def authenticate_lane_sessions(
    pool: LanePool,
    lane_id: str,
    *,
    auth_fn: Callable[[str, str], str],
    gql_fn: Callable[[str, str, dict[str, Any] | None], dict[str, Any]],
) -> dict[str, LaneApiSession]:
    lane = pool.lanes.get(lane_id)
    if lane is None:
        raise LaneProvisioningError(f"unknown lane {lane_id!r} in pool")
    sessions: dict[str, LaneApiSession] = {}
    for persona in LANE_PERSONAS:
        account = lane.accounts[persona]
        password = pool.credential_for(account.username)
        token = auth_fn(account.username, password)
        if not token:
            raise LaneProvisioningError(f"authentication returned empty token for {account.username!r}")
        sessions[persona] = LaneApiSession(
            lane_id=lane_id,
            persona=persona,
            username=account.username,
            token=token,
            gql_fn=gql_fn,
        )
    return sessions


def setup_revocable_share(
    *,
    owner_session: LaneApiSession,
    target_session: LaneApiSession,
    profile_id: str,
    permission: SharePermission,
) -> RevocableShareHandle:
    if owner_session.lane_id != target_session.lane_id:
        raise LaneProvisioningError(
            f"cannot configure cross-lane share: {owner_session.lane_id} -> {target_session.lane_id}"
        )
    if not profile_id.strip():
        raise LaneProvisioningError("profile_id must be non-empty")

    create_data = owner_session.query(
        """mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
            shareProfileDirect(input: $input) { shareId profileId targetAccountId permissions }
          }""",
        {
            "input": {
                "profileId": profile_id,
                "targetAccountEmail": target_session.username,
                "permissions": [permission.value],
            }
        },
    )
    share_payload = create_data.get("shareProfileDirect") or {}
    share_id = str(share_payload.get("shareId") or "")
    target_account_id = str(share_payload.get("targetAccountId") or "")
    if not share_id or not target_account_id:
        raise LaneProvisioningError(
            f"shareProfileDirect returned incomplete share for {owner_session.lane_id}/{target_session.persona}"
        )

    def _revoke() -> dict[str, Any]:
        result = owner_session.query(
            """mutation RevokeShare($input: RevokeShareInput!) {
                revokeShare(input: $input)
              }""",
            {"input": {"targetAccountId": target_account_id, "profileId": profile_id}},
        )
        revoked_ok = result.get("revokeShare")
        if revoked_ok is not True:
            raise LaneProvisioningError(
                f"revokeShare failed for share {share_id} on profile {profile_id} "
                f"target {target_account_id}: {revoked_ok!r}"
            )
        return {"revokeShare": revoked_ok, "shareId": share_id}

    return RevocableShareHandle(
        lane_id=owner_session.lane_id,
        owner_persona=owner_session.persona,
        target_persona=target_session.persona,
        target_account_id=target_account_id,
        profile_id=profile_id,
        permission=permission,
        share_id=share_id,
        revoke_fn=_revoke,
    )
