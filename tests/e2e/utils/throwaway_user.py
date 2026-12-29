# cspell:ignore pwchange
"""Shared lifecycle for throwaway Cognito users in isolated smoke flows.

The password-change (FLOW-AUTH-06) and account-deletion (FLOW-ADMIN-06)
proofs must never mutate the shared TEST_OWNER/CONTRIBUTOR/READONLY
identities, so each run creates its own disposable Cognito user, drives the
flow against it, and removes every trace of it afterwards. This module is
the single implementation of that lifecycle; both flows consume it through
:func:`throwaway_cognito_user` so the provisioning-and-cleanup contract
exists in exactly one place (``tests/unit/test_smoke_pass_change_provisioning.py``
guards its Cognito call shapes offline, and
``tests/unit/test_smoke_throwaway_user_lifecycle.py`` exercises its cleanup
and error paths against fakes).

Contract
--------
* Creation mirrors ``scripts/create-ephemeral-test-users.sh``:
  ``admin_create_user`` with ``MessageAction="SUPPRESS"`` (no welcome email,
  no daily-quota burn) followed by ``admin_set_user_password(...,
  Permanent=True)`` carrying the SAME password the caller signs in with.
* The email is ``smoke+<label>-<suffix>@example-test.invalid`` — deliberately
  inside the conftest ``email ^= "smoke+"`` sweep, so a crash between create
  and delete leaks at most one user that the NEXT run's pre-suite cleanup
  removes (the backstop both flows relied on before this helper existed).
* Creation happens inside ``try``/``finally``: once ``admin_create_user``
  returns, the user exists, and the ``finally`` ALWAYS runs cleanup — even
  when the permanent-password set, the flow itself, or an assertion phase
  raised.
* Cleanup is best effort and never masks an in-flight failure:

    1. the profile rows owned by ``ACCOUNT#<sub>`` (profiles table,
       ``ownerAccountId``/``profileId`` keys — the same locator the server-side
       deletion cascade uses),
    2. the ``ACCOUNT#<sub>`` row the post-authentication trigger created on
       first sign-in (accounts table, ``accountId`` key),
    3. the Cognito user itself.

  Each phase swallows and warns on its own failure, so the flow's original
  exception — the one a maintainer needs to see — always propagates. A
  ``UserNotFoundException`` on the Cognito user is benign and silent: the
  account-deletion flow deletes the user itself, and that is exactly what the
  flow's proof asserts.
* Table names resolve through ``resolve_table_name`` (the live-API suite's
  resolver): the ``ACCOUNTS_TABLE_NAME``/``PROFILES_TABLE_NAME`` exports win
  (ephemeral PR stacks export them), otherwise the naming convention covers
  dev/prod/local, so the same helper works on every stack shape.
* The helper only ever touches the user it created: it reads no shared
  TEST_* identity credentials, and the shared identities are never mutated.
"""

from __future__ import annotations

import os
import random
import re
import string
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any

import boto3
from botocore.exceptions import ClientError

from tests.live_api.conftest import resolve_table_name

#: The throwaway email domain. ``.invalid`` is reserved (RFC 2606) so the
#: address can never reach a real mailbox, and the ``smoke+`` prefix keeps
#: every leaked user inside the conftest ``email ^= "smoke+"`` sweep filter.
_EMAIL_DOMAIN = "example-test.invalid"


@dataclass(frozen=True)
class ThrowawayUser:
    """A per-run disposable Cognito user plus everything cleanup needs."""

    #: Login username; always ``smoke+<label>-<suffix>@example-test.invalid``.
    email: str
    #: The known initial password the caller signs in with.
    password: str
    #: The Cognito ``sub`` captured at creation; ``""`` only when the
    #: create response carried none (cleanup then skips the DynamoDB phases).
    sub: str
    #: The user pool the user lives in.
    pool_id: str
    #: The cognito-idp client, so a flow can run its own verification reads
    #: (e.g. account deletion asserting ``UserNotFoundException``).
    cognito: Any


def _random_suffix() -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=8))


def _extract_sub(response: dict[str, Any]) -> str:
    """Pull the ``sub`` attribute out of an ``admin_create_user`` response."""
    for attribute in response.get("User", {}).get("Attributes", []):
        if attribute.get("Name") == "sub":
            return str(attribute.get("Value", ""))
    return ""


def _cleanup(
    cognito: Any,
    dynamodb: Any,
    *,
    email: str,
    sub: str,
    pool_id: str,
) -> None:
    """Best-effort removal of every trace of the throwaway user.

    Never raises: each phase warns on failure and the next phase still runs,
    so cleanup can neither mask the flow's original exception nor strand the
    remaining phases behind one failed call. The conftest ``smoke+`` sweep is
    the backstop for anything that still leaks.
    """
    if sub:
        account_id = f"ACCOUNT#{sub}"

        # Phase 1: profile rows owned by the throwaway account. A throwaway
        # user creates at most a couple of profiles in these flows, so one
        # query page is sufficient; anything left over is swept by the
        # canonical TypeScript cleanup / the smoke+ backstop.
        try:
            profiles = dynamodb.Table(resolve_table_name("PROFILES_TABLE_NAME", "profiles"))
            found = profiles.query(
                KeyConditionExpression="ownerAccountId = :owner",
                ExpressionAttributeValues={":owner": account_id},
            )
            for item in found.get("Items", []):
                profiles.delete_item(Key={"ownerAccountId": item["ownerAccountId"], "profileId": item["profileId"]})
        except Exception as exc:  # noqa: BLE001 - best effort by contract
            warnings.warn(f"throwaway-user cleanup: profile-row deletion failed: {exc}", stacklevel=2)

        # Phase 2: the ACCOUNT#<sub> row the post-authentication trigger
        # creates on first sign-in. Deleting an already-gone row is a no-op.
        try:
            accounts = dynamodb.Table(resolve_table_name("ACCOUNTS_TABLE_NAME", "accounts"))
            accounts.delete_item(Key={"accountId": account_id})
        except Exception as exc:  # noqa: BLE001 - best effort by contract
            warnings.warn(f"throwaway-user cleanup: ACCOUNT row deletion failed: {exc}", stacklevel=2)

    # Phase 3: the Cognito user. UserNotFoundException is the EXPECTED end
    # state of the account-deletion flow (the UI cascade deletes the user
    # itself), so it is silent; anything else is a real leak signal.
    try:
        cognito.admin_delete_user(UserPoolId=pool_id, Username=email)
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "UserNotFoundException":
            warnings.warn(f"throwaway-user cleanup: Cognito user deletion failed: {exc}", stacklevel=2)
    except Exception as exc:  # noqa: BLE001 - best effort by contract
        warnings.warn(f"throwaway-user cleanup: Cognito user deletion failed: {exc}", stacklevel=2)


@contextmanager
def throwaway_cognito_user(
    label: str,
    password: str,
    *,
    pool_id: str | None = None,
    region: str | None = None,
    cognito: Any | None = None,
    dynamodb: Any | None = None,
) -> Iterator[ThrowawayUser]:
    """Yield a freshly provisioned, known-password Cognito user; clean up after.

    Args:
        label: Short flow tag embedded in the email (``del``, ``pwchange``);
            the address stays ``smoke+<label>-<suffix>@example-test.invalid``
            so the conftest sweep keeps catching leaks.
        password: The known initial password (caller owns the pool-policy
            requirements; the helper never generates or stores one beyond the
            Cognito call that sets it).
        pool_id: Overrides ``TEST_USER_POOL_ID`` (tests inject a pool id).
        region: Overrides ``TEST_REGION`` (defaults to ``us-east-1``).
        cognito: Injectable cognito-idp client (tests inject a fake).
        dynamodb: Injectable DynamoDB resource (tests inject a fake).

    Yields:
        The :class:`ThrowawayUser` to drive the flow against.

    Raises:
        AssertionError: ``TEST_USER_POOL_ID`` is unset — the same precise
            failure the flows had before this helper, never a silent skip.
        RuntimeError: the create response carried no ``sub``; the just-created
            user is deleted in the ``finally`` before this propagates, so a
            user without a sub can never leak.
    """
    resolved_pool = pool_id or os.environ.get("TEST_USER_POOL_ID", "")
    if not resolved_pool:
        raise AssertionError("TEST_USER_POOL_ID must be set (see tests/e2e/README.md prerequisites)")
    resolved_region = region or os.environ.get("TEST_REGION") or "us-east-1"
    client = cognito if cognito is not None else boto3.client("cognito-idp", region_name=resolved_region)
    resource = dynamodb if dynamodb is not None else boto3.resource("dynamodb", region_name=resolved_region)

    if not re.fullmatch(r"[a-z0-9]+", label):
        raise ValueError(f"label must be [a-z0-9]+ (keeps the email inside the smoke+ sweep shape), got {label!r}")

    email = f"smoke+{label}-{_random_suffix()}@{_EMAIL_DOMAIN}"
    user = ThrowawayUser(email=email, password=password, sub="", pool_id=resolved_pool, cognito=client)
    created = False
    try:
        response = client.admin_create_user(
            UserPoolId=resolved_pool,
            Username=email,
            UserAttributes=[{"Name": "email", "Value": email}],
            TemporaryPassword=password,
            # Singular + string: Cognito's AdminCreateUser parameter is
            # ``MessageAction`` (scripts/create-ephemeral-test-users.sh passes
            # ``--message-action SUPPRESS``). The plural list form was rejected
            # by botocore's client-side param validation on the first live
            # ephemeral run (PR #1259, run 52427338150) before any network I/O.
            MessageAction="SUPPRESS",
        )
        # From here the user EXISTS in Cognito: every later failure (missing
        # sub, password set, the flow itself) must still reach the finally.
        created = True
        sub = _extract_sub(response)
        if not sub:
            raise RuntimeError(
                f"admin_create_user response carried no sub attribute for {email}; "
                "cleanup cannot scope the DynamoDB phases, refusing to leak the user"
            )
        user = replace(user, sub=sub)
        client.admin_set_user_password(UserPoolId=resolved_pool, Username=email, Password=password, Permanent=True)
        yield user
    finally:
        if created:
            _cleanup(client, resource, email=email, sub=user.sub, pool_id=resolved_pool)


__all__ = ["ThrowawayUser", "throwaway_cognito_user"]
