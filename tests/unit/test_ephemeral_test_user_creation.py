from __future__ import annotations

import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

RUN_ID = "pr-628"
POOL_ID = "us-east-1_ExamplePool"
CLIENT_ID = "1example23client45id6789"
OWNER_EMAIL = f"{RUN_ID}-owner@kernelworx.test"
CONTRIBUTOR_EMAIL = f"{RUN_ID}-contributor@kernelworx.test"
READONLY_EMAIL = f"{RUN_ID}-readonly@kernelworx.test"
TOTP_SECRET = "JBSWY3DPEHPK3PXP"

MOCK_AWS = """\
#!/bin/bash
op="$1 $2"
printf '%s\\n' "$op" >> "$MOCK_AWS_LOG"

# The email the operation targets, so a failure can be aimed at one user.
username=""
prev=""
for arg in "$@"; do
  if [ "$prev" = "--username" ]; then username="$arg"; fi
  prev="$arg"
done

fail() {
  if [ "$username" = "$1" ] && [ -n "$2" ]; then
    echo "aws: [ERROR]: An error occurred ($2) when calling the $3 operation: $4" >&2
    exit 254
  fi
}

case "$op" in
  "cognito-idp admin-create-user")
    fail "${MOCK_AWS_CREATE_ERROR_USERNAME:-}" "${MOCK_AWS_CREATE_ERROR_CODE:-}" \\
      "AdminCreateUser" "${MOCK_AWS_CREATE_ERROR_MESSAGE:-simulated failure}"
    ;;
  "cognito-idp admin-set-user-password")
    fail "${MOCK_AWS_PASSWORD_ERROR_USERNAME:-}" "${MOCK_AWS_PASSWORD_ERROR_CODE:-}" \\
      "AdminSetUserPassword" "${MOCK_AWS_PASSWORD_ERROR_MESSAGE:-User does not exist.}"
    ;;
esac
exit 0
"""

TOTP_STUB = """\
#!/bin/bash
echo "provisioning TOTP for $3" >&2
echo "__TOTP_SECRET__"
"""


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture
def harness(tmp_path: Path, repo_root: Path) -> dict[str, object]:
    scripts_dir = tmp_path / "scripts"
    shutil.copytree(repo_root / "scripts", scripts_dir, ignore=shutil.ignore_patterns("__pycache__"))

    totp_stub = scripts_dir / "provision-user-totp.sh"
    totp_stub.write_text(TOTP_STUB.replace("__TOTP_SECRET__", TOTP_SECRET))
    totp_stub.chmod(0o755)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    mock_aws = bin_dir / "aws"
    mock_aws.write_text(MOCK_AWS)
    mock_aws.chmod(0o755)
    no_sleep = bin_dir / "sleep"
    no_sleep.write_text("#!/bin/bash\nexit 0\n")
    no_sleep.chmod(0o755)

    return {"scripts_dir": scripts_dir, "bin_dir": bin_dir, "log": tmp_path / "aws.log"}


def run_script(harness: dict[str, object], **env: str) -> subprocess.CompletedProcess[str]:
    log = harness["log"]  # type: ignore[index]
    log.write_text("")
    return subprocess.run(
        [
            "bash",
            str(harness["scripts_dir"] / "create-ephemeral-test-users.sh"),  # type: ignore[index]
            RUN_ID,
            POOL_ID,
            CLIENT_ID,
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "PATH": f"{harness['bin_dir']}{os.pathsep}{os.environ['PATH']}",  # type: ignore[index]
            "AWS_REGION": "us-east-1",
            "MOCK_AWS_LOG": str(log),
            **env,
        },
    )


def operations(harness: dict[str, object]) -> list[str]:
    log: Path = harness["log"]  # type: ignore[assignment]
    return [line for line in log.read_text().splitlines() if line]


def count(harness: dict[str, object], operation: str) -> int:
    return operations(harness).count(operation)


def exported_credentials(result: subprocess.CompletedProcess[str]) -> list[str]:
    return [line for line in result.stdout.splitlines() if line.startswith("export ")]


class TestCreateUserFailureIsReported:
    def test_owner_creation_failure_aborts_and_prints_the_real_error(self, harness: dict[str, object]) -> None:
        result = run_script(
            harness,
            MOCK_AWS_CREATE_ERROR_USERNAME=OWNER_EMAIL,
            MOCK_AWS_CREATE_ERROR_CODE="LimitExceededException",
            MOCK_AWS_CREATE_ERROR_MESSAGE="Daily message quota for this user pool has been exceeded.",
        )

        assert result.returncode != 0, result.stderr
        assert "LimitExceededException" in result.stderr
        assert "Daily message quota for this user pool has been exceeded." in result.stderr
        assert "may already exist" not in result.stderr

    def test_contributor_creation_failure_is_not_reported_as_already_existing(self, harness: dict[str, object]) -> None:
        result = run_script(
            harness,
            MOCK_AWS_CREATE_ERROR_USERNAME=CONTRIBUTOR_EMAIL,
            MOCK_AWS_CREATE_ERROR_CODE="InvalidParameterException",
            MOCK_AWS_CREATE_ERROR_MESSAGE="Email address is not verified.",
        )

        assert result.returncode != 0, result.stderr
        assert "Setting up Owner user" in result.stderr
        assert "InvalidParameterException" in result.stderr
        assert CONTRIBUTOR_EMAIL in result.stderr
        assert "may already exist" not in result.stderr
        assert "Setting up Read-only user" not in result.stderr

    def test_no_password_attempt_after_a_creation_failure(self, harness: dict[str, object]) -> None:
        result = run_script(
            harness,
            MOCK_AWS_CREATE_ERROR_USERNAME=OWNER_EMAIL,
            MOCK_AWS_CREATE_ERROR_CODE="LimitExceededException",
            MOCK_AWS_CREATE_ERROR_MESSAGE="Daily message quota for this user pool has been exceeded.",
        )

        assert result.returncode != 0, result.stderr
        assert count(harness, "cognito-idp admin-set-user-password") == 0
        assert not exported_credentials(result)


class TestUsernameExistsContinues:
    def test_existing_user_continues_to_the_password_step(self, harness: dict[str, object]) -> None:
        result = run_script(
            harness,
            MOCK_AWS_CREATE_ERROR_USERNAME=OWNER_EMAIL,
            MOCK_AWS_CREATE_ERROR_CODE="UsernameExistsException",
            MOCK_AWS_CREATE_ERROR_MESSAGE="User account already exists",
        )

        assert result.returncode == 0, result.stderr
        assert "already exists" in result.stderr
        assert "ERROR:" not in result.stderr
        assert count(harness, "cognito-idp admin-set-user-password") == 4
        exports = exported_credentials(result)
        assert len(exports) == 9, exports
        assert f"export TEST_OWNER_EMAIL={OWNER_EMAIL}" in exports
        assert f"export TEST_OWNER_TOTP_SECRET={TOTP_SECRET}" in exports


class TestPasswordStepFailure:
    def test_missing_user_fails_immediately_instead_of_retrying(self, harness: dict[str, object]) -> None:
        result = run_script(
            harness,
            MOCK_AWS_PASSWORD_ERROR_USERNAME=OWNER_EMAIL,
            MOCK_AWS_PASSWORD_ERROR_CODE="UserNotFoundException",
            MOCK_AWS_PASSWORD_ERROR_MESSAGE="User does not exist.",
        )

        assert result.returncode != 0, result.stderr
        assert "UserNotFoundException" in result.stderr
        assert "no user" in result.stderr
        assert count(harness, "cognito-idp admin-set-user-password") == 1
        assert "Attempt 1/5" not in result.stderr
        assert not exported_credentials(result)

    def test_transient_password_failure_still_retries(self, harness: dict[str, object]) -> None:
        result = run_script(
            harness,
            MOCK_AWS_PASSWORD_ERROR_USERNAME=OWNER_EMAIL,
            MOCK_AWS_PASSWORD_ERROR_CODE="TooManyRequestsException",
            MOCK_AWS_PASSWORD_ERROR_MESSAGE="Rate exceeded",
        )

        assert result.returncode != 0, result.stderr
        assert count(harness, "cognito-idp admin-set-user-password") == 5
        assert "Attempt 5/5" in result.stderr
        assert "Refusing to export test credentials" in result.stderr
        assert not exported_credentials(result)


class TestErrorCodesMatchWholeCliCodes:
    def test_create_failure_message_mentioning_username_exists_still_aborts(self, harness: dict[str, object]) -> None:
        result = run_script(
            harness,
            MOCK_AWS_CREATE_ERROR_USERNAME=CONTRIBUTOR_EMAIL,
            MOCK_AWS_CREATE_ERROR_CODE="InvalidParameterException",
            MOCK_AWS_CREATE_ERROR_MESSAGE="Malformed attribute (UsernameExistsException) hint in request.",
        )

        assert result.returncode != 0, result.stderr
        assert "InvalidParameterException" in result.stderr
        assert "User already exists" not in result.stderr
        assert "may already exist" not in result.stderr

    def test_password_failure_message_mentioning_user_not_found_still_retries(self, harness: dict[str, object]) -> None:
        result = run_script(
            harness,
            MOCK_AWS_PASSWORD_ERROR_USERNAME=OWNER_EMAIL,
            MOCK_AWS_PASSWORD_ERROR_CODE="TooManyRequestsException",
            MOCK_AWS_PASSWORD_ERROR_MESSAGE="Rate exceeded; cached (UserNotFoundException) verdict replayed.",
        )

        assert result.returncode != 0, result.stderr
        assert "no user" not in result.stderr
        assert count(harness, "cognito-idp admin-set-user-password") == 5
        assert "Attempt 5/5" in result.stderr


def test_script_is_shellcheck_clean(repo_root: Path) -> None:
    result = subprocess.run(
        ["shellcheck", str(repo_root / "scripts" / "create-ephemeral-test-users.sh")],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 127:  # pragma: no cover - shellcheck is optional locally
        pytest.skip("shellcheck is not installed")

    assert result.returncode == 0, textwrap.indent(result.stdout + result.stderr, "  ")
