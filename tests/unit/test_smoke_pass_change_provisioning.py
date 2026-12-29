# cspell:ignore elts
"""Offline regression guard: the throwaway-user provisioning helpers must
match the real Cognito service model.

Both throwaway-user helpers that share one provisioning sequence are under
guard:

* ``tests/e2e/test_smoke_pass_change.py`` (FLOW-AUTH-06) — the original
  victim of the plural-param bug;
* ``tests/e2e/test_smoke_account_deletion.py`` (FLOW-ADMIN-06) — its helper
  was written by copying the pre-fix pass_change helper, so it carried the
  SAME ``MessageActions`` bug into the account-deletion proof (commit
  67baf779, fixed in the follow-up). One guard, both sources, so neither
  helper can regress the parameter names the live client validates.

The first live ephemeral proof run (PR #1259, run 52427338150, artifact
``frontend-proof-evidence`` 18107672761) failed at step 0 of
``test_password_change_flow``: the throwaway-user helper called
``admin_create_user(..., MessageActions=["SUPPRESS"])``, but Cognito's
``AdminCreateUser`` parameter is ``MessageAction`` — singular, a string
(``scripts/create-ephemeral-test-users.sh`` passes
``--message-action SUPPRESS``). botocore's client-side
``ParamValidationError`` ("Unknown parameter in input") killed the test before
any network I/O, so the throwaway user was never created and the flow never
started.

Nothing offline could catch that before: the proof lane's worktree has no
live Cognito (blocker B1 in docs/FRONTEND_HAPPY_PATH_PROOF.md), and the e2e
test only executes against a deployed stack. This guard parses the helper's
source with ``ast`` and validates every ``admin_*`` call's parameter names
against botocore's real service model — the same shape check the client runs
before sending — so the parameter-name class of bug fails in
``pytest tests/unit`` in under a second.

Why static instead of importing the helper and replaying its calls through a
fake client: ``tests/e2e/test_smoke_pass_change.py`` applies
``@pytest.mark.smoke`` at module level, and ``pytest.mark.<name>`` is
validated the moment the attribute is accessed — under the root config's
``--strict-markers`` (pyproject.toml), where only ``tests/e2e/pytest.ini``
registers ``smoke``. Any import of the module (collection-time OR lazy)
therefore raises ``'smoke' not found in `markers` configuration option``
before a single assertion runs. Parsing the source sidesteps that entirely
and still validates exactly what the live call would send.
"""

from __future__ import annotations

import ast
from pathlib import Path

import boto3
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]

#: The throwaway-user helpers under guard, keyed by short id (the
#: parametrize ids). Both run the same provisioning sequence (create with a
#: suppressed message action + permanent password, delete in finally), so a
#: new throwaway-user e2e module must be added here to have its admin_*
#: calls validated offline.
_SOURCES: dict[str, Path] = {
    "account_deletion": _REPO_ROOT / "tests" / "e2e" / "test_smoke_account_deletion.py",
    "pass_change": _REPO_ROOT / "tests" / "e2e" / "test_smoke_pass_change.py",
}

# The expected admin_* call sequence per source, in source-line order.
# The provisioning prefix mirrors scripts/create-ephemeral-test-users.sh:
# create with a suppressed message action + temporary password, set it
# permanent, delete in the finally block. The account-deletion module adds
# the verification read (admin_get_user after the UI flow deleted the user)
# and its definition order puts admin_delete_user (defined in the helper
# block) before the happy path's admin_get_user. A new admin_* call in
# either helper must be added here explicitly — silent drift fails the guard.
_EXPECTED_SEQUENCES: dict[str, list[str]] = {
    "pass_change": ["admin_create_user", "admin_set_user_password", "admin_delete_user"],
    "account_deletion": [
        "admin_create_user",
        "admin_set_user_password",
        "admin_delete_user",
        "admin_get_user",
    ],
}


def _admin_calls(source: Path) -> list[tuple[str, int, dict[str, ast.expr]]]:
    """Every ``<client>.admin_*(...)`` call in *source*, in source order.

    Returns ``(operation, lineno, keyword->value-node)`` tuples.
    """
    tree = ast.parse(source.read_text(encoding="utf-8"))
    calls: list[tuple[str, int, dict[str, ast.expr]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr.startswith("admin_"):
            keywords = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            calls.append((node.func.attr, node.lineno, keywords))
    calls.sort(key=lambda item: item[1])
    return calls


def _client():
    """The real cognito-idp client (construction is offline; no call is made)."""
    return boto3.client(
        "cognito-idp",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def _call_named(source: Path, operation: str) -> dict[str, ast.expr]:
    matches = [(lineno, kwargs) for op, lineno, kwargs in _admin_calls(source) if op == operation]
    assert len(matches) == 1, f"expected exactly one {operation} call, got {len(matches)}"
    return matches[0][1]


def _is_literal(node: ast.expr, value: object) -> bool:
    return isinstance(node, ast.Constant) and node.value == value


@pytest.mark.parametrize("source_id", sorted(_SOURCES))
def test_admin_calls_match_the_cognito_service_model(source_id: str) -> None:
    """Every parameter the helper sends exists in the real Admin* input shapes.

    This is the guard that would have caught run 52427338150's
    ``Unknown parameter in input: "MessageActions"`` offline — for BOTH
    throwaway-user helpers.
    """
    client = _client()
    model = client.meta.service_model
    # The service model keys operations by API name (``AdminCreateUser``);
    # this mapping is exactly what the client itself uses to resolve a method.
    api_names = client.meta.method_to_api_mapping
    calls = _admin_calls(_SOURCES[source_id])
    assert [op for op, _, _ in calls] == _EXPECTED_SEQUENCES[source_id], (
        f"provisioning sequence drifted: {[op for op, _, _ in calls]}"
    )
    for operation, lineno, keywords in calls:
        assert operation in api_names, f"{operation} is not a cognito-idp client method"
        shape = model.operation_model(api_names[operation]).input_shape
        unknown = [name for name in keywords if name not in shape.members]
        assert not unknown, (
            f"line {lineno}: {operation} would be rejected by botocore before the "
            f"live call — unknown parameter(s) {unknown}; valid: {sorted(shape.members)}"
        )


@pytest.mark.parametrize("source_id", sorted(_SOURCES))
def test_create_user_suppresses_messages_with_the_singular_param(source_id: str) -> None:
    """``MessageAction="SUPPRESS"`` scalar; no plural form, no delivery media.

    The SUPPRESS contract is "no message at all": a delivery-mediums list
    alongside it would either be rejected or quietly re-enable messaging, and
    the daily-email-quota guarantee in the test's docstring depends on it.
    """
    create = _call_named(_SOURCES[source_id], "admin_create_user")
    assert "MessageActions" not in create, "the plural list form is what killed run 52427338150"
    assert _is_literal(create.get("MessageAction"), "SUPPRESS"), (
        'MessageAction must be the scalar string "SUPPRESS" '
        "(scripts/create-ephemeral-test-users.sh passes --message-action SUPPRESS)"
    )
    assert "DesiredDeliveryMediums" not in create


@pytest.mark.parametrize("source_id", sorted(_SOURCES))
def test_password_is_provisioned_permanently_and_consistently(source_id: str) -> None:
    """The temporary and permanent passwords are the SAME value, set permanent.

    A mismatch (or a non-permanent set) would leave the user in
    FORCE_CHANGE_PASSWORD, and step (1) of the flow — signing in with the
    initial password — would fail with a new-password challenge instead of
    reaching /home.
    """
    source = _SOURCES[source_id]
    create = _call_named(source, "admin_create_user")
    set_password = _call_named(source, "admin_set_user_password")
    assert _is_literal(set_password.get("Permanent"), True), "admin_set_user_password must set Permanent=True"
    temp = create.get("TemporaryPassword")
    final = set_password.get("Password")
    assert isinstance(temp, ast.Name) and isinstance(final, ast.Name), (
        "both passwords must reference the same helper parameter (variable identity, "
        f"not literals): TemporaryPassword={ast.dump(temp) if temp else None}, "
        f"Password={ast.dump(final) if final else None}"
    )
    assert temp.id == final.id, (
        f"creation and the permanent set must share one password value, got {temp.id!r} and {final.id!r}"
    )


@pytest.mark.parametrize("source_id", sorted(_SOURCES))
def test_user_attributes_carry_the_email_identity(source_id: str) -> None:
    """The email attribute is the caller-supplied identity (login username)."""
    create = _call_named(_SOURCES[source_id], "admin_create_user")
    attrs = create.get("UserAttributes")
    assert isinstance(attrs, ast.List) and len(attrs.elts) == 1, (
        "UserAttributes must be exactly one attribute (the email)"
    )
    entry = attrs.elts[0]
    assert isinstance(entry, ast.Dict)
    names = {k.value: v for k, v in zip(entry.keys, entry.values) if isinstance(k, ast.Constant)}
    assert names.get("Name") is not None and _is_literal(names["Name"], "email")
    value = names.get("Value")
    assert isinstance(value, ast.Name) and value.id == "email", (
        "the email attribute value must be the helper's email parameter"
    )
