# cspell:ignore pwchange
"""Behavioral guards for the shared throwaway-user lifecycle.

``tests/e2e/utils/throwaway_user.py`` is the ONE lifecycle the isolated
password-change (FLOW-AUTH-06) and account-deletion (FLOW-ADMIN-06) proofs
run through. The service-model shape of its Cognito calls is guarded
statically in ``test_smoke_pass_change_provisioning.py``; this file exercises
its BEHAVIOR against fake Cognito/DynamoDB clients:

* the happy path provisions with ``MessageAction="SUPPRESS"`` + a permanent
  password and, on exit, removes the profile rows owned by ``ACCOUNT#<sub>``,
  the ``ACCOUNT#<sub>`` row the post-authentication trigger creates on first
  sign-in, and the Cognito user — the rows the old ``admin_delete_user``-only
  cleanup left behind in persistent dev/prod;
* a flow failure propagates UNMASKED even when cleanup itself fails (the
  maintainer needs the flow's exception, not a cleanup warning);
* cleanup failures warn but never raise (best effort by contract; the
  conftest ``smoke+`` sweep is the backstop);
* ``UserNotFoundException`` on the Cognito delete is the EXPECTED end state
  of the account-deletion flow (the UI cascade deletes the user itself) and
  must stay silent;
* a create response without ``sub`` refuses to yield but still deletes the
  just-created user (a user without a sub can never leak);
* table names resolve through ``resolve_table_name``: the
  ``ACCOUNTS_TABLE_NAME``/``PROFILES_TABLE_NAME`` exports win (ephemeral PR
  stacks), otherwise the naming convention covers dev/prod/local.
"""

from __future__ import annotations

import re
import warnings
from typing import Any

import pytest
from botocore.exceptions import ClientError

from tests.e2e.utils.throwaway_user import throwaway_cognito_user

POOL_ID = "us-east-1_ExamplePool"
REGION = "us-east-1"
PASSWORD = "E2eInitPw!2026x"
SUB = "11111111-2222-3333-4444-555555555555"
ACCOUNT_ID = f"ACCOUNT#{SUB}"
PROFILE_ID = "PROFILE#deadbeef-0000-1111-2222-333344445555"

ACCOUNTS_TABLE = "kernelworx-accounts-ue1-dev"
PROFILES_TABLE = "kernelworx-profiles-ue1-dev"


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "AdminDeleteUser")


class FakeCognito:
    """Records every admin_* call; failures are injected per operation."""

    def __init__(
        self,
        *,
        sub: str | None = SUB,
        delete_error: Exception | None = None,
        create_error: Exception | None = None,
    ) -> None:
        self.sub = sub
        self.delete_error = delete_error
        self.create_error = create_error
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.deleted_users: list[str] = []

    def _record(self, operation: str, kwargs: dict[str, Any]) -> None:
        self.calls.append((operation, kwargs))

    def admin_create_user(self, **kwargs: Any) -> dict[str, Any]:
        self._record("admin_create_user", kwargs)
        if self.create_error is not None:
            raise self.create_error
        attributes: list[dict[str, str]] = [{"Name": "email", "Value": kwargs["Username"]}]
        if self.sub is not None:
            attributes.append({"Name": "sub", "Value": self.sub})
        return {
            "User": {"Username": kwargs["Username"], "Attributes": attributes, "UserStatus": "FORCE_CHANGE_PASSWORD"}
        }

    def admin_set_user_password(self, **kwargs: Any) -> dict[str, Any]:
        self._record("admin_set_user_password", kwargs)
        return {}

    def admin_delete_user(self, **kwargs: Any) -> dict[str, Any]:
        self._record("admin_delete_user", kwargs)
        if self.delete_error is not None:
            raise self.delete_error
        self.deleted_users.append(kwargs["Username"])
        return {}

    def operations(self) -> list[str]:
        return [op for op, _ in self.calls]


class FakeTable:
    """Records queries/deletes; keyed like the real accounts/profiles tables."""

    def __init__(self, name: str, calls: list[tuple[str, dict[str, Any]]], items: list[dict[str, Any]]) -> None:
        self.name = name
        self.calls = calls
        self.items = items
        self.error: Exception | None = None

    def query(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append((f"query:{self.name}", kwargs))
        if self.error is not None:
            raise self.error
        return {"Items": self.items}

    def delete_item(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append((f"delete_item:{self.name}", kwargs))
        if self.error is not None:
            raise self.error
        return {}


class FakeDynamoDB:
    def __init__(self, items_by_table: dict[str, list[dict[str, Any]]]) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._items = items_by_table
        self.tables: dict[str, FakeTable] = {}

    def Table(self, name: str) -> FakeTable:  # noqa: N802 - mirrors boto3's resource API
        if name not in self.tables:
            self.tables[name] = FakeTable(name, self.calls, self._items.get(name, []))
        return self.tables[name]


@pytest.fixture
def stack_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stack addressing env the helper resolves against (override names win)."""
    monkeypatch.setenv("TEST_USER_POOL_ID", POOL_ID)
    monkeypatch.setenv("TEST_REGION", REGION)
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", ACCOUNTS_TABLE)
    monkeypatch.setenv("PROFILES_TABLE_NAME", PROFILES_TABLE)


def _profile_item(owner: str = ACCOUNT_ID, profile_id: str = PROFILE_ID) -> dict[str, str]:
    return {"ownerAccountId": owner, "profileId": profile_id}


def test_happy_path_provisions_and_cleans_up_everything(stack_env: None) -> None:
    """Create (SUPPRESS + permanent password) then remove rows, account, user."""
    cognito = FakeCognito()
    dynamodb = FakeDynamoDB({PROFILES_TABLE: [_profile_item()], ACCOUNTS_TABLE: []})

    with throwaway_cognito_user("del", PASSWORD, cognito=cognito, dynamodb=dynamodb) as user:
        assert re.fullmatch(r"smoke\+del-[a-z0-9]{8}@example-test\.invalid", user.email), user.email
        assert user.sub == SUB
        assert user.pool_id == POOL_ID
        assert user.password == PASSWORD
        assert user.cognito is cognito

    calls = dict(cognito.calls)
    create_kwargs = next(kwargs for op, kwargs in cognito.calls if op == "admin_create_user")
    assert create_kwargs["MessageAction"] == "SUPPRESS"
    assert create_kwargs["TemporaryPassword"] == PASSWORD
    assert create_kwargs["UserAttributes"] == [{"Name": "email", "Value": user.email}]
    assert create_kwargs["UserPoolId"] == POOL_ID

    set_kwargs = calls["admin_set_user_password"]
    assert set_kwargs["Permanent"] is True
    assert set_kwargs["Password"] == create_kwargs["TemporaryPassword"]

    # Profiles: one query on the caller's ACCOUNT#<sub>, one delete per row.
    query = next(kwargs for tag, kwargs in dynamodb.calls if tag == f"query:{PROFILES_TABLE}")
    assert query == {
        "KeyConditionExpression": "ownerAccountId = :owner",
        "ExpressionAttributeValues": {":owner": ACCOUNT_ID},
    }
    profile_deletes = [kwargs for tag, kwargs in dynamodb.calls if tag == f"delete_item:{PROFILES_TABLE}"]
    assert profile_deletes == [{"Key": {"ownerAccountId": ACCOUNT_ID, "profileId": PROFILE_ID}}]

    # The ACCOUNT#<sub> row the post-auth trigger created on first sign-in.
    account_deletes = [kwargs for tag, kwargs in dynamodb.calls if tag == f"delete_item:{ACCOUNTS_TABLE}"]
    assert account_deletes == [{"Key": {"accountId": ACCOUNT_ID}}]

    # The Cognito user itself.
    delete_kwargs = calls["admin_delete_user"]
    assert delete_kwargs == {"UserPoolId": POOL_ID, "Username": user.email}
    assert cognito.deleted_users == [user.email]


def test_flow_failure_propagates_unmasked_after_cleanup(stack_env: None) -> None:
    """The flow's exception — not a cleanup detail — is what the runner sees."""
    cognito = FakeCognito()
    dynamodb = FakeDynamoDB({PROFILES_TABLE: [_profile_item()], ACCOUNTS_TABLE: []})

    with pytest.raises(RuntimeError, match="flow exploded"):
        with throwaway_cognito_user("pwchange", PASSWORD, cognito=cognito, dynamodb=dynamodb) as user:
            assert re.fullmatch(r"smoke\+pwchange-[a-z0-9]{8}@example-test\.invalid", user.email)
            raise RuntimeError("flow exploded")

    assert cognito.deleted_users, "cleanup must still delete the user after a flow failure"
    assert any(tag == f"delete_item:{ACCOUNTS_TABLE}" for tag, _ in dynamodb.calls)


def test_cleanup_failure_never_masks_the_original_exception(stack_env: None) -> None:
    """Every cleanup phase failing still leaves the flow's exception in charge."""
    cognito = FakeCognito(delete_error=_client_error("ThrottlingException"))
    dynamodb = FakeDynamoDB({PROFILES_TABLE: [], ACCOUNTS_TABLE: []})
    # Both DynamoDB phases fail: the warning set must show every phase ran
    # independently, and the flow's own exception must still win.
    dynamodb.Table(PROFILES_TABLE).error = _client_error("AccessDeniedException")
    dynamodb.Table(ACCOUNTS_TABLE).error = _client_error("AccessDeniedException")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(RuntimeError, match="flow exploded"):
            with throwaway_cognito_user("del", PASSWORD, cognito=cognito, dynamodb=dynamodb):
                raise RuntimeError("flow exploded")

    messages = " | ".join(str(w.message) for w in caught)
    assert "profile-row deletion failed" in messages
    assert "ACCOUNT row deletion failed" in messages
    assert "Cognito user deletion failed" in messages


def test_user_not_found_on_delete_is_benign_and_silent(stack_env: None) -> None:
    """The account-deletion flow deletes the user itself; that is the proof."""
    cognito = FakeCognito(delete_error=_client_error("UserNotFoundException"))
    dynamodb = FakeDynamoDB({PROFILES_TABLE: [], ACCOUNTS_TABLE: []})

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with throwaway_cognito_user("del", PASSWORD, cognito=cognito, dynamodb=dynamodb):
            pass

    assert not [w for w in caught if "cleanup" in str(w.message)], (
        "UserNotFoundException on the Cognito delete is the expected end state and must not warn"
    )


def test_other_cognito_delete_failure_warns_but_does_not_raise(stack_env: None) -> None:
    """A real leak signal warns; the run still completes (sweep is the backstop)."""
    cognito = FakeCognito(delete_error=_client_error("ThrottlingException"))
    dynamodb = FakeDynamoDB({PROFILES_TABLE: [], ACCOUNTS_TABLE: []})

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with throwaway_cognito_user("del", PASSWORD, cognito=cognito, dynamodb=dynamodb):
            pass

    assert any("Cognito user deletion failed" in str(w.message) for w in caught)


def test_account_row_failure_does_not_strand_the_cognito_delete(stack_env: None) -> None:
    """Phases are independent: a DynamoDB fault must not skip the user delete."""
    cognito = FakeCognito()
    dynamodb = FakeDynamoDB({PROFILES_TABLE: [], ACCOUNTS_TABLE: []})
    dynamodb.Table(ACCOUNTS_TABLE).error = _client_error("AccessDeniedException")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with throwaway_cognito_user("del", PASSWORD, cognito=cognito, dynamodb=dynamodb):
            pass

    assert cognito.deleted_users, "the Cognito user must still be deleted after an ACCOUNT-row failure"
    assert any("ACCOUNT row deletion failed" in str(w.message) for w in caught)


def test_missing_sub_deletes_the_user_and_refuses_to_yield(stack_env: None) -> None:
    """No sub means unscoped DynamoDB cleanup — fail loudly, but never leak."""
    cognito = FakeCognito(sub=None)
    dynamodb = FakeDynamoDB({PROFILES_TABLE: [_profile_item()], ACCOUNTS_TABLE: []})

    with pytest.raises(RuntimeError, match="carried no sub attribute"):
        with throwaway_cognito_user("del", PASSWORD, cognito=cognito, dynamodb=dynamodb):
            pytest.fail("must not yield when the create response carries no sub")

    assert cognito.deleted_users, "the just-created user must be deleted even when sub is missing"
    assert not [tag for tag, _ in dynamodb.calls if tag.startswith(("query:", "delete_item:"))], (
        "with no sub the rows cannot be scoped; cleanup must not guess table rows"
    )


def test_missing_pool_id_fails_with_the_precise_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing pool id is a hard failure, never a silent skip."""
    monkeypatch.delenv("TEST_USER_POOL_ID", raising=False)
    monkeypatch.setenv("TEST_REGION", REGION)

    with pytest.raises(AssertionError, match="TEST_USER_POOL_ID must be set"):
        with throwaway_cognito_user("del", PASSWORD, cognito=FakeCognito(), dynamodb=FakeDynamoDB({})):
            pytest.fail("must not create anything without a pool id")


def test_table_names_fall_back_to_the_naming_convention(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the exports, resolve_table_name's convention names the tables.

    Ephemeral PR stacks export ACCOUNTS_TABLE_NAME/PROFILES_TABLE_NAME; dev,
    prod and local runs rely on the ``kernelworx-<type>-<region>-<env>``
    convention. Both shapes must reach the same cleanup phases.
    """
    monkeypatch.setenv("TEST_USER_POOL_ID", POOL_ID)
    monkeypatch.setenv("TEST_REGION", "us-east-1")
    monkeypatch.setenv("TEST_ENVIRONMENT", "dev")
    monkeypatch.delenv("ACCOUNTS_TABLE_NAME", raising=False)
    monkeypatch.delenv("PROFILES_TABLE_NAME", raising=False)

    cognito = FakeCognito()
    # Seed one owned profile row under the CONVENTION-resolved name so the
    # per-row delete phase is observable too.
    dynamodb = FakeDynamoDB({"kernelworx-profiles-ue1-dev": [_profile_item()]})

    with throwaway_cognito_user("del", PASSWORD, cognito=cognito, dynamodb=dynamodb):
        pass

    queried = {tag for tag, _ in dynamodb.calls if tag.startswith("query:")}
    deleted = {tag for tag, _ in dynamodb.calls if tag.startswith("delete_item:")}
    assert queried == {"query:kernelworx-profiles-ue1-dev"}
    assert deleted == {"delete_item:kernelworx-profiles-ue1-dev", "delete_item:kernelworx-accounts-ue1-dev"}


def test_bad_label_is_refused_before_any_aws_call(stack_env: None) -> None:
    """The email shape (and therefore the smoke+ sweep backstop) is invariant."""
    cognito = FakeCognito()
    with pytest.raises(ValueError, match=r"\[a-z0-9\]\+"):
        with throwaway_cognito_user("Bad_Label", PASSWORD, cognito=cognito, dynamodb=FakeDynamoDB({})):
            pytest.fail("must refuse a label that breaks the sweep shape")
    assert cognito.calls == []


def test_create_failure_leaves_nothing_behind(stack_env: None) -> None:
    """A failed admin_create_user means no user exists; cleanup has nothing to do."""
    cognito = FakeCognito(create_error=_client_error("UsernameExistsException"))
    dynamodb = FakeDynamoDB({})

    with pytest.raises(ClientError):
        with throwaway_cognito_user("del", PASSWORD, cognito=cognito, dynamodb=dynamodb):
            pytest.fail("must not yield when creation failed")

    assert cognito.operations() == ["admin_create_user"]
    assert not dynamodb.calls
