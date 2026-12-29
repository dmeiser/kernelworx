# cspell:ignore elts
"""Offline regression guard: the throwaway-user lifecycle must match the real
Cognito service model — now in exactly ONE shared helper.

Both throwaway-user flows (``tests/e2e/test_smoke_pass_change.py``,
FLOW-AUTH-06, and ``tests/e2e/test_smoke_account_deletion.py``, FLOW-ADMIN-06)
once carried their OWN copy of the provisioning sequence. The account-deletion
helper was written by copying the pre-fix pass_change helper, so it carried
the SAME plural-``MessageActions`` bug into the account-deletion proof
(commit 67baf779, fixed in the follow-up): botocore's client-side
``ParamValidationError`` ("Unknown parameter in input") killed the test before
any network I/O on the first live ephemeral run (PR #1259, run 52427338150,
artifact ``frontend-proof-evidence`` 18107672761). Nothing offline could catch
that before: the proof lane's worktree has no live Cognito (blocker B1 in
docs/FRONTEND_HAPPY_PATH_PROOF.md), and the e2e test only executes against a
deployed stack.

The two copies are now ONE shared lifecycle — ``throwaway_cognito_user`` in
``tests/e2e/utils/throwaway_user.py`` — so the parameter-name class of bug
has a single source to guard, and the flows cannot drift apart again. This
guard parses the helper's source with ``ast`` and validates every ``admin_*``
call's parameter names against botocore's real service model — the same shape
check the client runs before sending — so the bug fails in
``pytest tests/unit`` in under a second. A second guard asserts the flows
delegate to the helper and keep no private lifecycle calls (the account-
deletion flow keeps exactly one ``admin_get_user`` VERIFICATION read, which
is its proof assertion, not a lifecycle mutation).

Why static instead of importing the helper and replaying its calls through a
fake client: the e2e test modules apply ``@pytest.mark.smoke`` at module level,
and ``pytest.mark.<name>`` is validated the moment the attribute is accessed —
under the root config's ``--strict-markers`` (pyproject.toml), where only
``tests/e2e/pytest.ini`` registers ``smoke``. Any import of the modules
(collection-time OR lazy) therefore raises ``'smoke' not found in `markers`
configuration option`` before a single assertion runs. Parsing the source
sidesteps that entirely and still validates exactly what the live call would
send. The helper module itself imports cleanly (it applies no markers), but
the behavioral cleanup/error-path coverage lives in
``tests/unit/test_smoke_throwaway_user_lifecycle.py``, which imports it
directly with fake clients.
"""

from __future__ import annotations

import ast
from pathlib import Path

import boto3
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]

#: The ONE shared throwaway-user lifecycle under service-model guard.
#: Every admin_* call the flows make now lives here; a new admin_* call in
#: the helper must be added to _EXPECTED_SEQUENCES — silent drift fails the
#: guard.
_HELPER = _REPO_ROOT / "tests" / "e2e" / "utils" / "throwaway_user.py"

#: The two flows that consume the helper, keyed by short id. Each must
#: delegate its lifecycle to the helper and keep no private provisioning or
#: deletion calls of its own.
_FLOW_MODULES: dict[str, Path] = {
    "account_deletion": _REPO_ROOT / "tests" / "e2e" / "test_smoke_account_deletion.py",
    "pass_change": _REPO_ROOT / "tests" / "e2e" / "test_smoke_pass_change.py",
}

#: Lifecycle mutations that belong ONLY to the shared helper. A flow module
#: calling any of these directly is bypassing the safe lifecycle (and would
#: leak rows the helper's cleanup exists to remove).
_HELPER_ONLY_OPERATIONS = frozenset({"admin_create_user", "admin_set_user_password", "admin_delete_user"})

#: The expected admin_* call sequence in the helper, in source-line order.
#: The provisioning prefix mirrors scripts/create-ephemeral-test-users.sh:
#: create with a suppressed message action + temporary password, set it
#: permanent. The best-effort cleanup (admin_delete_user, in the module's
#: _cleanup helper defined above the context manager) sorts first by line.
#: A new admin_* call in the helper must be added here explicitly.
_EXPECTED_SEQUENCE: list[str] = [
    "admin_delete_user",  # _cleanup phase 3 (defined first in the module)
    "admin_create_user",
    "admin_set_user_password",
]

#: Shared test identities the helper must never read or mutate (they belong
#: to scripts/create-test-users.sh / create-ephemeral-test-users.sh and are
#: reused across runs). Static check, no import needed.
_SHARED_IDENTITY_ENV_PREFIXES = ("TEST_OWNER_", "TEST_CONTRIBUTOR_", "TEST_READONLY_", "TEST_SMOKE_")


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


def test_admin_calls_match_the_cognito_service_model() -> None:
    """Every parameter the helper sends exists in the real Admin* input shapes.

    This is the guard that would have caught run 52427338150's
    ``Unknown parameter in input: "MessageActions"`` offline — for the ONE
    shared lifecycle both flows now run through.
    """
    client = _client()
    model = client.meta.service_model
    # The service model keys operations by API name (``AdminCreateUser``);
    # this mapping is exactly what the client itself uses to resolve a method.
    api_names = client.meta.method_to_api_mapping
    calls = _admin_calls(_HELPER)
    assert [op for op, _, _ in calls] == _EXPECTED_SEQUENCE, (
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


def test_create_user_suppresses_messages_with_the_singular_param() -> None:
    """``MessageAction="SUPPRESS"`` scalar; no plural form, no delivery media.

    The SUPPRESS contract is "no message at all": a delivery-mediums list
    alongside it would either be rejected or quietly re-enable messaging, and
    the daily-email-quota guarantee in the helper's docstring depends on it.
    """
    create = _call_named(_HELPER, "admin_create_user")
    assert "MessageActions" not in create, "the plural list form is what killed run 52427338150"
    assert _is_literal(create.get("MessageAction"), "SUPPRESS"), (
        'MessageAction must be the scalar string "SUPPRESS" '
        "(scripts/create-ephemeral-test-users.sh passes --message-action SUPPRESS)"
    )
    assert "DesiredDeliveryMediums" not in create


def test_password_is_provisioned_permanently_and_consistently() -> None:
    """The temporary and permanent passwords are the SAME value, set permanent.

    A mismatch (or a non-permanent set) would leave the user in
    FORCE_CHANGE_PASSWORD, and step (1) of either flow — signing in with the
    initial password — would fail with a new-password challenge instead of
    reaching /home.
    """
    create = _call_named(_HELPER, "admin_create_user")
    set_password = _call_named(_HELPER, "admin_set_user_password")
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


def test_user_attributes_carry_the_email_identity() -> None:
    """The email attribute is the caller-supplied identity (login username)."""
    create = _call_named(_HELPER, "admin_create_user")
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


@pytest.mark.parametrize("flow_id", sorted(_FLOW_MODULES))
def test_flow_delegates_its_lifecycle_to_the_shared_helper(flow_id: str) -> None:
    """The flows keep no private provisioning/deletion calls and import the helper.

    The account-deletion flow legitimately keeps exactly one ``admin_get_user``
    call — the post-deletion VERIFICATION read that is its proof assertion
    ("the Cognito user is actually gone"). Everything that creates, sets a
    password for, or deletes a user must go through the shared helper, whose
    ``finally`` also removes the profile rows and the ACCOUNT#<sub> row the
    post-authentication trigger creates on first sign-in.
    """
    source = _FLOW_MODULES[flow_id]
    text = source.read_text(encoding="utf-8")
    operations = [op for op, _, _ in _admin_calls(source)]
    assert not set(operations) & _HELPER_ONLY_OPERATIONS, (
        f"{flow_id} calls lifecycle operations directly ({operations}); "
        "the shared throwaway_cognito_user helper owns create/set-password/delete"
    )
    assert set(operations) <= {"admin_get_user"}, (
        f"{flow_id} has admin_* calls that are not the verification read: {operations}"
    )
    assert "throwaway_cognito_user" in text, f"{flow_id} must consume the shared helper"
    assert "from tests.e2e.utils.throwaway_user import" in text, (
        f"{flow_id} must import the helper from tests.e2e.utils.throwaway_user"
    )


def test_helper_never_reads_shared_identity_credentials() -> None:
    """The shared TEST_* identities are off-limits to the throwaway lifecycle.

    The helper may read TEST_USER_POOL_ID / TEST_REGION (stack addressing),
    never a shared identity's email or password: those users are reused
    across runs and a mid-test mutation can lock a maintainer out.
    """
    text = _HELPER.read_text(encoding="utf-8")
    for prefix in _SHARED_IDENTITY_ENV_PREFIXES:
        assert prefix not in text, f"the helper references shared identity env {prefix}*"


def test_helper_email_stays_inside_the_conftest_sweep_shape() -> None:
    """The throwaway email keeps the ``smoke+`` prefix and the .invalid domain.

    The conftest pre-suite cleanup sweeps ``email ^= "smoke+"`` regardless of
    confirmation state — the crash backstop for a user leaked between create
    and delete. A renamed prefix or a deliverable domain would silently
    disable it.
    """
    text = _HELPER.read_text(encoding="utf-8")
    assert "smoke+" in text, "the throwaway email prefix must stay inside the conftest sweep filter"
    assert "example-test.invalid" in text, "the throwaway email domain must stay RFC-2606 .invalid"
