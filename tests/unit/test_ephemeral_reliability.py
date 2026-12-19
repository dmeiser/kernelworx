"""Focused tests for ephemeral teardown/recovery reliability changes.

These tests exercise the shell helpers in scripts/ephemeral-recover-common.sh and
the teardown behavior in scripts/ephemeral-env.sh by driving them with mocked AWS
and OpenTofu executables. They also validate the workflow dispatch surface and the
Lambda module's static for_each keys.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture
def tmp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Provide an isolated temp directory prepended to PATH."""
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    write_mock(tmp_path, "npm", "#!/bin/bash\nexit 0")
    return tmp_path


def write_mock(tmp_env: Path, name: str, body: str) -> Path:
    path = tmp_env / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body).strip() + "\n")
    path.chmod(0o755)
    return path


def run_bash(repo_root: Path, script: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", script],
        cwd=repo_root,
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
        check=False,
    )


class TestBashSyntax:
    def test_all_shell_scripts_parse(self, repo_root: Path) -> None:
        scripts = [
            repo_root / "scripts" / "appsync-ensure-resolver-order.sh",
            repo_root / "scripts" / "build-lambda-layer.sh",
            repo_root / "scripts" / "ephemeral-env.sh",
            repo_root / "scripts" / "ephemeral-recover-common.sh",
            repo_root / "scripts" / "recover-deploy.sh",
            repo_root / "scripts" / "recover-destroy.sh",
            repo_root / "scripts" / "create-ephemeral-test-users.sh",
            repo_root / "scripts" / "provision-user-totp.sh",
            repo_root / "tofu" / "application" / "scripts" / "deploy.sh",
        ]
        for script in scripts:
            result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
            assert result.returncode == 0, f"{script.name} failed bash syntax check: {result.stderr}"


class TestRunIdValidation:
    """RUN_ID reaches S3 state keys and -var values, so all three entry
    points reject anything outside [A-Za-z0-9._-] before any AWS call."""

    INVALID_RUN_IDS = ["../prod", "pr-1/x", "pr-1/../../application/prod", "pr 1", "pr-1;rm", ""]

    # Both actions interpolate RUN_ID into the S3 state key, the -var value, and
    # (for down) the log-group/bucket cleanup suffix, so both must reject first.
    @pytest.mark.parametrize("action", ["up", "down"])
    @pytest.mark.parametrize("run_id", INVALID_RUN_IDS)
    def test_ephemeral_env_rejects_invalid_run_id(
        self, repo_root: Path, tmp_env: Path, tmp_path: Path, action: str, run_id: str
    ) -> None:
        recorded = tmp_env / "aws_calls.txt"
        write_mock(tmp_env, "aws", f'#!/bin/bash\necho "$@" >> "{recorded}"\nexit 0')
        write_mock(tmp_env, "tofu", f'#!/bin/bash\necho "$@" >> "{recorded}"\nexit 0')
        build_dir = tmp_path / "lambda-layer"
        script = f"""
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            export KERNELWORX_TEST_LAYER_DIR="{build_dir}"
            scripts/ephemeral-env.sh {action} {shlex.quote(run_id)}
        """
        result = run_bash(repo_root, script)
        assert result.returncode != 0, result.stderr
        # The empty case is caught by the pre-existing non-empty check.
        assert "Invalid run-id" in result.stderr or run_id == "", result.stderr
        assert not recorded.exists(), f"validation must precede any AWS/tofu call: {recorded.read_text()}"

    @pytest.mark.parametrize("run_id", INVALID_RUN_IDS)
    def test_recover_deploy_rejects_invalid_run_id(self, repo_root: Path, tmp_env: Path, run_id: str) -> None:
        recorded = tmp_env / "aws_calls.txt"
        write_mock(tmp_env, "aws", f'#!/bin/bash\necho "$@" >> "{recorded}"\nexit 0')
        write_mock(tmp_env, "tofu", f'#!/bin/bash\necho "$@" >> "{recorded}"\nexit 0')
        result = run_bash(repo_root, f"scripts/recover-deploy.sh {shlex.quote(run_id)}")
        assert result.returncode != 0, result.stderr
        assert "Invalid run-id" in result.stderr
        assert not recorded.exists(), f"validation must precede any AWS/tofu call: {recorded.read_text()}"

    @pytest.mark.parametrize("run_id", INVALID_RUN_IDS)
    def test_recover_destroy_rejects_invalid_run_id(self, repo_root: Path, tmp_env: Path, run_id: str) -> None:
        recorded = tmp_env / "aws_calls.txt"
        write_mock(tmp_env, "aws", f'#!/bin/bash\necho "$@" >> "{recorded}"\nexit 0')
        write_mock(tmp_env, "tofu", f'#!/bin/bash\necho "$@" >> "{recorded}"\nexit 0')
        result = run_bash(repo_root, f"scripts/recover-destroy.sh {shlex.quote(run_id)}")
        assert result.returncode != 0, result.stderr
        assert "Invalid run-id" in result.stderr
        assert not recorded.exists(), f"validation must precede any AWS/tofu call: {recorded.read_text()}"

    def test_valid_run_id_is_accepted(self, repo_root: Path, tmp_env: Path, tmp_path: Path) -> None:
        write_mock(tmp_env, "aws", "#!/bin/bash\nexit 0")
        write_mock(tmp_env, "tofu", "#!/bin/bash\nexit 0")
        build_dir = tmp_path / "lambda-layer"
        script = f"""
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            export KERNELWORX_TEST_LAYER_DIR="{build_dir}"
            scripts/ephemeral-env.sh down pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        assert "Invalid run-id" not in result.stderr


class TestCreateEphemeralTestUsersRunIdValidation:
    """The test-user script takes the run-id from the same workflow inputs as
    the state-touching ephemeral entry points, so it rejects anything outside
    [A-Za-z0-9._-] before the first Cognito call (#583)."""

    INVALID_RUN_IDS = ["pr-1/../x", "../prod", "pr 1", "pr-1;rm", "owner@evil.test", ""]

    def _run(self, repo_root: Path, tmp_env: Path, run_id: str) -> subprocess.CompletedProcess[str]:
        recorded = tmp_env / "aws_calls.txt"
        write_mock(tmp_env, "aws", f'#!/bin/bash\necho "$@" >> "{recorded}"\nexit 0')
        # provision-user-totp.sh waits for the next TOTP window; skip the wait.
        write_mock(tmp_env, "sleep", "#!/bin/bash\nexit 0")
        return run_bash(
            repo_root,
            f"scripts/create-ephemeral-test-users.sh {shlex.quote(run_id)} pool-123 client-456",
        )

    @pytest.mark.parametrize("run_id", INVALID_RUN_IDS)
    def test_invalid_run_id_rejected_before_any_aws_call(self, repo_root: Path, tmp_env: Path, run_id: str) -> None:
        result = self._run(repo_root, tmp_env, run_id)
        assert result.returncode != 0, result.stderr
        recorded = tmp_env / "aws_calls.txt"
        assert not recorded.exists(), f"validation must precede any Cognito call: {recorded.read_text()}"

    def test_valid_run_id_creates_scoped_test_users(self, repo_root: Path, tmp_env: Path) -> None:
        result = self._run(repo_root, tmp_env, "pr-999")
        assert result.returncode == 0, result.stderr
        calls = (tmp_env / "aws_calls.txt").read_text()
        for suffix in ("owner", "contributor", "readonly", "smoke"):
            assert f"pr-999-{suffix}@kernelworx.test" in calls


class TestCreateEphemeralTestUsersPasswordProvisioning:
    """The exported TEST_*_PASSWORD values are the credentials the integration
    and e2e suites sign in with, so the script must never export a password
    Cognito did not accept. It used to swallow a failed AdminSetUserPassword
    ("(Could not set password)") and export the generated password anyway, so
    a transient control-plane failure produced a whole suite of
    "Incorrect username or password" failures followed by Cognito's
    "Password attempts exceeded" backoff instead of a provisioning error.
    """

    def _run(self, repo_root: Path, tmp_env: Path, failing_set_password_calls: int) -> subprocess.CompletedProcess[str]:
        counter = tmp_env / "set-password-calls.txt"
        recorded = tmp_env / "aws_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            f"""
            #!/bin/bash
            printf '%s\\n' "$*" >> "{recorded}"
            case "$1 $2" in
              "cognito-idp admin-set-user-password")
                echo call >> "{counter}"
                if [ "$(wc -l < "{counter}")" -le {failing_set_password_calls} ]; then
                  echo "An error occurred (ThrottlingException) when calling the AdminSetUserPassword operation" >&2
                  exit 254
                fi
                ;;
              "cognito-idp admin-get-user") echo "None" ;;
              "cognito-idp initiate-auth") echo "an-access-token" ;;
              "cognito-idp associate-software-token") echo "JBSWY3DPEHPK3PXP" ;;
            esac
            exit 0
            """,
        )
        # provision-user-totp.sh waits for the next TOTP window; skip the wait.
        write_mock(tmp_env, "sleep", "#!/bin/bash\nexit 0")
        return run_bash(repo_root, "scripts/create-ephemeral-test-users.sh pr-999 pool-123 client-456")

    def _set_password_calls(self, tmp_env: Path) -> list[str]:
        calls = (tmp_env / "aws_calls.txt").read_text().splitlines()
        return [line for line in calls if line.startswith("cognito-idp admin-set-user-password")]

    def test_transient_set_password_failure_is_retried(self, repo_root: Path, tmp_env: Path) -> None:
        result = self._run(repo_root, tmp_env, failing_set_password_calls=3)
        assert result.returncode == 0, result.stderr
        owner_calls = [call for call in self._set_password_calls(tmp_env) if "pr-999-owner@" in call]
        assert len(owner_calls) > 1, "a rejected password must be retried, not exported as-is"
        for user in ("OWNER", "CONTRIBUTOR", "READONLY", "SMOKE"):
            assert f"TEST_{user}_PASSWORD=" in result.stdout

    def test_password_never_accepted_fails_without_exporting(self, repo_root: Path, tmp_env: Path) -> None:
        result = self._run(repo_root, tmp_env, failing_set_password_calls=1000)
        assert result.returncode != 0, result.stdout
        assert "Refusing to export test credentials" in result.stderr
        assert "TEST_OWNER_PASSWORD" not in result.stdout
        assert not any(line.startswith("export ") for line in result.stdout.splitlines())
        # The retry is bounded: it gives up instead of looping forever.
        owner_calls = [call for call in self._set_password_calls(tmp_env) if "pr-999-owner@" in call]
        assert 1 < len(owner_calls) <= 10


class TestCleanupStaleLock:
    def _source_and_call(
        self,
        repo_root: Path,
        tmp_env: Path,
        aws_body: str,
        run_id: str = "pr-999",
    ) -> subprocess.CompletedProcess[str]:
        write_mock(tmp_env, "aws", aws_body)
        write_mock(tmp_env, "tofu", '#!/bin/bash\necho "tofu $1"')
        script = f"""
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            source scripts/ephemeral-recover-common.sh
            cleanup_stale_lock "{run_id}"
        """
        return run_bash(repo_root, script)

    def test_no_lock_object_returns_cleanly(self, repo_root: Path, tmp_env: Path) -> None:
        result = self._source_and_call(
            repo_root,
            tmp_env,
            """
            #!/bin/bash
            if [ "$1" = "s3api" ] && [ "$2" = "head-object" ]; then
                exit 1
            fi
            exit 0
            """,
        )
        assert result.returncode == 0, result.stderr
        assert "No lock object found" in result.stderr

    def test_different_host_fresh_lock_is_left(self, repo_root: Path, tmp_env: Path) -> None:
        recorded = tmp_env / "aws_calls.txt"
        lock = {
            "Created": (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat(),
            "Who": "runner@other-host",
        }
        result = self._source_and_call(
            repo_root,
            tmp_env,
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            case "$1 $2" in
              "s3api head-object")
                exit 0
                ;;
              "s3 cp")
                echo '{json.dumps(lock)}'
                ;;
              "s3 rm")
                echo "removed"
                ;;
            esac
            exit 0
            """,
        )
        assert result.returncode == 0, result.stderr
        assert "Lock appears fresh" in result.stderr
        rm_calls = [line for line in recorded.read_text().splitlines() if line.startswith("s3 rm")]
        assert not rm_calls, "Fresh lock from a different host must not be deleted"

    def test_different_host_stale_lock_is_removed(self, repo_root: Path, tmp_env: Path) -> None:
        recorded = tmp_env / "aws_calls.txt"
        lock = {
            "Created": (datetime.now(timezone.utc) - timedelta(seconds=900)).isoformat(),
            "Who": "runner@other-host",
        }
        result = self._source_and_call(
            repo_root,
            tmp_env,
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            case "$1 $2" in
              "s3api head-object")
                exit 0
                ;;
              "s3 cp")
                echo '{json.dumps(lock)}'
                ;;
              "s3 rm")
                echo "removed"
                ;;
            esac
            exit 0
            """,
        )
        assert result.returncode == 0, result.stderr
        assert "Lock is older than threshold" in result.stderr
        rm_calls = [line for line in recorded.read_text().splitlines() if line.startswith("s3 rm")]
        assert rm_calls, "Stale lock from a different host must be deleted"

    def test_same_host_fresh_lock_is_left(self, repo_root: Path, tmp_env: Path) -> None:
        recorded = tmp_env / "aws_calls.txt"
        this_host = os.uname().nodename
        lock = {
            "Created": (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat(),
            "Who": f"runner@{this_host}",
        }
        result = self._source_and_call(
            repo_root,
            tmp_env,
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            case "$1 $2" in
              "s3api head-object")
                exit 0
                ;;
              "s3 cp")
                echo '{json.dumps(lock)}'
                ;;
              "s3 rm")
                echo "removed"
                ;;
            esac
            exit 0
            """,
        )
        assert result.returncode == 0, result.stderr
        assert "Lock appears fresh" in result.stderr
        rm_calls = [line for line in recorded.read_text().splitlines() if line.startswith("s3 rm")]
        assert not rm_calls, "Fresh lock from the same host must not be deleted"

    def test_same_host_stale_lock_is_removed(self, repo_root: Path, tmp_env: Path) -> None:
        recorded = tmp_env / "aws_calls.txt"
        this_host = os.uname().nodename
        lock = {
            "Created": (datetime.now(timezone.utc) - timedelta(seconds=900)).isoformat(),
            "Who": f"runner@{this_host}",
        }
        result = self._source_and_call(
            repo_root,
            tmp_env,
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            case "$1 $2" in
              "s3api head-object")
                exit 0
                ;;
              "s3 cp")
                echo '{json.dumps(lock)}'
                ;;
              "s3 rm")
                echo "removed"
                ;;
            esac
            exit 0
            """,
        )
        assert result.returncode == 0, result.stderr
        assert "Lock is older than threshold" in result.stderr
        rm_calls = [line for line in recorded.read_text().splitlines() if line.startswith("s3 rm")]
        assert rm_calls, "Stale lock from the same host must be deleted"

    def test_crafted_lock_timestamp_is_data_not_python_source(self, repo_root: Path, tmp_env: Path) -> None:
        """`Created` comes from the S3 `.tflock` object body, so it must reach the age
        snippet as an argument, never as interpolated Python source (#730): crafted
        content must not be able to run code, and an unparseable timestamp must fall
        back to "fresh" rather than deleting the lock."""
        recorded = tmp_env / "aws_calls.txt"
        marker = tmp_env / "pwned"
        lock_file = tmp_env / "lock.json"
        payload = f'2024-01-01T00:00:00Z" + __import__("os").popen("touch {marker}").read() + "'
        lock_file.write_text(json.dumps({"Created": payload, "Who": "runner@other-host"}))
        result = self._source_and_call(
            repo_root,
            tmp_env,
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            case "$1 $2" in
              "s3api head-object")
                exit 0
                ;;
              "s3 cp")
                cat "{lock_file}"
                ;;
              "s3 rm")
                echo "removed"
                ;;
            esac
            exit 0
            """,
        )
        assert result.returncode == 0, result.stderr
        assert not marker.exists(), "lock content must never be evaluated as Python source"
        assert "Lock appears fresh" in result.stderr
        rm_calls = [line for line in recorded.read_text().splitlines() if line.startswith("s3 rm")]
        assert not rm_calls, "an unparseable lock timestamp must not be treated as stale"


class TestRecoverStateIfMissing:
    """recover_state_if_missing is exercised through ephemeral-env.sh down,
    recover-deploy.sh, and recover-destroy.sh."""

    @pytest.fixture
    def build_dir(self, tmp_path: Path) -> Path:
        """Provide an isolated Lambda layer build directory."""
        return tmp_path / "lambda-layer"

    def _run_down(
        self,
        repo_root: Path,
        tmp_env: Path,
        aws_body: str,
        tofu_body: str,
        build_dir: Path,
    ) -> subprocess.CompletedProcess[str]:
        write_mock(tmp_env, "aws", aws_body)
        write_mock(tmp_env, "tofu", tofu_body)
        if build_dir.exists():
            shutil.rmtree(build_dir)
        script = f"""
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            export KERNELWORX_TEST_LAYER_DIR="{build_dir}"
            scripts/ephemeral-env.sh down pr-999
        """
        return run_bash(repo_root, script)

    def test_existing_state_is_not_recovered(self, repo_root: Path, tmp_env: Path, build_dir: Path) -> None:
        result = self._run_down(
            repo_root,
            tmp_env,
            """
            #!/bin/bash
            case "$1 $2" in
              "s3api head-object")
                echo "exists"
                exit 0
                ;;
              "s3 rm")
                exit 0
                ;;
            esac
            exit 0
            """,
            """
            #!/bin/bash
            if [ "$1" = "destroy" ]; then
                exit 0
            fi
            exit 0
            """,
            build_dir,
        )
        assert result.returncode == 0, result.stderr
        assert "State object exists" in result.stderr
        assert "No previous state version found" not in result.stderr

    def test_missing_state_restores_latest_version(self, repo_root: Path, tmp_env: Path, build_dir: Path) -> None:
        result = self._run_down(
            repo_root,
            tmp_env,
            """
            #!/bin/bash
            case "$1 $2" in
              "s3api head-object")
                exit 1
                ;;
              "s3api list-object-versions")
                echo 'v123'
                ;;
              "s3api copy-object")
                echo 'copied'
                ;;
              "s3 rm")
                exit 0
                ;;
            esac
            exit 0
            """,
            """
            #!/bin/bash
            if [ "$1" = "destroy" ]; then
                exit 0
            fi
            exit 0
            """,
            build_dir,
        )
        assert result.returncode == 0, result.stderr
        assert "Restoring state from version v123" in result.stderr

    def test_missing_state_no_version_continues(self, repo_root: Path, tmp_env: Path, build_dir: Path) -> None:
        result = self._run_down(
            repo_root,
            tmp_env,
            """
            #!/bin/bash
            case "$1 $2" in
              "s3api head-object")
                exit 1
                ;;
              "s3api list-object-versions")
                echo 'None'
                ;;
              "s3 rm")
                exit 0
                ;;
            esac
            exit 0
            """,
            """
            #!/bin/bash
            if [ "$1" = "destroy" ]; then
                exit 0
            fi
            exit 0
            """,
            build_dir,
        )
        assert result.returncode == 0, result.stderr
        assert "No previous state version found" in result.stderr


class TestRecoverDeploy:
    """recover-deploy.sh restores S3 state before importing resources."""

    def test_recover_deploy_restores_missing_state_before_import(
        self,
        repo_root: Path,
        tmp_env: Path,
    ) -> None:
        recorded = tmp_env / "tofu_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            case "$1 $2" in
              "s3api head-object")
                exit 1
                ;;
              "s3api list-object-versions")
                echo 'v789'
                ;;
              "s3api copy-object")
                exit 0
                ;;
              "s3api head-bucket" | "dynamodb describe-table")
                exit 1
                ;;
            esac
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            exit 0
            """,
        )

        script = """
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            scripts/recover-deploy.sh pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        assert "Restoring state from version v789" in result.stderr
        tofu_calls = recorded.read_text().splitlines()
        assert tofu_calls and tofu_calls[0].startswith("init"), f"tofu init should be first, got: {tofu_calls}"


class TestRecoverDestroy:
    """recover-destroy.sh restores S3 state before importing and destroying."""

    def test_recover_destroy_restores_missing_state(
        self,
        repo_root: Path,
        tmp_env: Path,
    ) -> None:
        recorded = tmp_env / "tofu_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            case "$1 $2" in
              "s3api head-object")
                exit 1
                ;;
              "s3api list-object-versions")
                echo 'v456'
                ;;
              "s3api copy-object")
                exit 0
                ;;
              "s3 rm")
                exit 0
                ;;
              "s3api head-bucket" | "dynamodb describe-table")
                exit 1
                ;;
            esac
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            exit 0
            """,
        )

        script = """
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            scripts/recover-destroy.sh pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        assert "Restoring state from version v456" in result.stderr
        tofu_calls = recorded.read_text().splitlines()
        assert tofu_calls and tofu_calls[0].startswith("init"), f"tofu init should be first, got: {tofu_calls}"
        assert any(c.startswith("destroy") for c in tofu_calls), f"tofu destroy should run, got: {tofu_calls}"


class TestImportEphemeralResources:
    """import_ephemeral_resources issues imports for state-tracked sub-resources."""

    def test_static_iam_and_s3_imports_are_issued(
        self,
        repo_root: Path,
        tmp_env: Path,
    ) -> None:
        recorded = tmp_env / "tofu_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            case "$1 $2" in
              "s3api head-bucket")
                exit 0
                ;;
              "dynamodb describe-table")
                exit 0
                ;;
              "cognito-idp list-user-pools")
                echo '{"UserPools": [{"Name": "kernelworx-users-ue1-pr-999", "Id": "us-east-1_POOL"}]}'
                ;;
              "cognito-idp list-user-pool-clients")
                echo '{"UserPoolClients": [{"ClientName": "KernelWorx-Web", "ClientId": "client123"}]}'
                ;;
              "appsync list-graphql-apis")
                echo '{"graphqlApis": [{"name": "kernelworx-api-ue1-pr-999", "apiId": "api123"}]}'
                ;;
              "appsync list-api-keys")
                # SEC-3 two-slot rotation model: recovery distinguishes the
                # slots by their description tags and imports each existing
                # one at its counted address.
                echo '{"apiKeys": [{"id": "key123", "description": "Public orders slot A (campaign-scoped share tokens)"}, {"id": "key456", "description": "Public orders rotation slot B (campaign-scoped share tokens)"}]}'
                ;;
              "appsync list-data-sources" | "appsync list-functions")
                echo '{"dataSources": [], "functions": []}'
                ;;
              "appsync list-resolvers")
                echo '{"resolvers": []}'
                ;;
              "lambda list-layer-versions")
                echo '{"LayerVersions": []}'
                ;;
              "lambda list-functions")
                echo '{"Functions": []}'
                ;;
            esac
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            exit 0
            """,
        )

        script = """
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            source scripts/ephemeral-recover-common.sh
            import_ephemeral_resources pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        calls = recorded.read_text()
        # #355 retired the monolithic shared role (module.iam.aws_iam_role.lambda_execution)
        # and its policies; the post-auth scoped role replaces it in recovery imports.
        assert "module.iam.aws_iam_role.lambda_execution" not in calls
        assert "module.iam.aws_iam_role.lambda_post_auth_execution" in calls
        assert "module.iam.aws_iam_role.lambda_admin_execution" in calls
        assert "module.iam.aws_iam_role_policy_attachment.lambda_post_auth_basic" in calls
        assert "module.iam.aws_iam_role_policy_attachment.lambda_admin_basic" in calls
        assert "module.iam.aws_iam_role_policy.lambda_post_auth_dynamodb" in calls
        assert "module.iam.aws_iam_role_policy.lambda_admin_dynamodb" in calls
        assert "module.iam.aws_iam_role_policy.lambda_admin_s3" in calls
        assert "module.iam.aws_iam_role_policy.lambda_admin_cloudfront" in calls
        assert "module.cognito.aws_iam_role_policy.lambda_cognito_admin" in calls
        assert "kernelworx-lambda-admin-exec-ue1-pr-999:cognito-admin" in calls
        assert "module.appsync.aws_iam_role_policy.appsync_logging" in calls
        # The public-orders API keys (#679 rev 7, SEC-3 two-slot rotation) are
        # NOT covered by the dynamic AppSync discovery below (datasources/
        # functions/resolvers only), so their import lines in
        # scripts/ephemeral-recover-common.sh are manual: slot A always (counted
        # address) and slot B whenever it exists (rotation window).
        assert "module.appsync.aws_appsync_api_key.public_orders[0]" in calls
        assert "module.appsync.aws_appsync_api_key.public_orders_rotation[0]" in calls
        assert "api123:key123" in calls, "the slot-A key import id must be <api_id>:<key_id>"
        assert "api123:key456" in calls, "the rotation slot-B key must be imported too when it exists"
        assert "module.s3.aws_s3_bucket_versioning.static" in calls
        assert "module.s3.aws_s3_bucket_cors_configuration.exports" in calls

    def test_import_continues_on_error(
        self,
        repo_root: Path,
        tmp_env: Path,
    ) -> None:
        recorded = tmp_env / "tofu_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            case "$1 $2" in
              "s3api head-bucket")
                exit 0
                ;;
              "dynamodb describe-table")
                exit 0
                ;;
              "cognito-idp list-user-pools")
                exit 1
                ;;
              "appsync list-graphql-apis")
                exit 1
                ;;
              "lambda list-layer-versions" | "lambda list-functions")
                exit 1
                ;;
            esac
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            # Fail the first import, succeed on others
            if echo "$@" | grep -q "module.dynamodb.aws_dynamodb_table.accounts"; then
                exit 1
            fi
            exit 0
            """,
        )

        script = """
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            source scripts/ephemeral-recover-common.sh
            import_ephemeral_resources pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        assert "Import of module.dynamodb.aws_dynamodb_table.accounts" in result.stderr
        calls = recorded.read_text()
        # Despite accounts failing, subsequent tables and resources should still have been imported
        assert "module.dynamodb.aws_dynamodb_table.catalogs" in calls
        assert "module.iam.aws_iam_role.lambda_post_auth_execution" in calls

    def test_appsync_list_functions_follows_next_token(
        self,
        repo_root: Path,
        tmp_env: Path,
    ) -> None:
        """When AWS CLI AppSync list-functions output is truncated, it returns
        NextToken; recovery must resume with --starting-token so later functions
        are imported, not recreated."""
        aws_calls = tmp_env / "aws_calls.txt"
        tofu_calls = tmp_env / "tofu_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            f"""
            #!/bin/bash
            echo "$@" >> "{aws_calls}"
            case "$1 $2" in
              "appsync list-data-sources")
                echo '{{"dataSources": []}}'
                ;;
              "appsync list-functions")
                case " $* " in
                  *" --starting-token fn-page-2 "*)
                    echo '{{"functions": [{{"name": "CreateOrderFn_pr_999", "functionId": "fn_page2"}}]}}'
                    ;;
                  *" --next-token "* | *" --starting-token "*)
                    echo "unexpected pagination argument" >&2
                    exit 1
                    ;;
                  *)
                    echo '{{"functions": [{{"name": "LookupOrderFn_pr_999", "functionId": "fn_page1"}}], "NextToken": "fn-page-2"}}'
                    ;;
                esac
                ;;
              "appsync list-resolvers")
                echo '{{"resolvers": []}}'
                ;;
            esac
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            echo "$@" >> "{tofu_calls}"
            exit 0
            """,
        )

        script = """
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            source scripts/ephemeral-recover-common.sh
            import_ephemeral_appsync_resources pr-999 api-paged
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr

        aws_lines = aws_calls.read_text().splitlines()
        fn_lines = [line for line in aws_lines if line.startswith("appsync list-functions")]
        assert len(fn_lines) == 2, f"expected 2 list-functions calls (page 1 and page 2), got: {fn_lines}"
        assert "--starting-token" not in fn_lines[0]
        assert "--starting-token fn-page-2" in fn_lines[1]

        imports = tofu_calls.read_text().splitlines()
        assert any("module.appsync.aws_appsync_function.lookup_order api-paged-fn_page1" in line for line in imports)
        assert any(
            "module.appsync.aws_appsync_function.create_order api-paged-fn_page2" in line for line in imports
        ), "function on page 2 must be imported"

    def test_appsync_list_resolvers_follows_next_token(
        self,
        repo_root: Path,
        tmp_env: Path,
    ) -> None:
        """When AWS CLI AppSync list-resolvers output is truncated, it returns
        NextToken per type; recovery must resume with --starting-token so later
        resolvers are imported, not recreated."""
        aws_calls = tmp_env / "aws_calls.txt"
        tofu_calls = tmp_env / "tofu_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            f"""
            #!/bin/bash
            echo "$@" >> "{aws_calls}"
            case "$1 $2" in
              "appsync list-data-sources")
                echo '{{"dataSources": []}}'
                ;;
              "appsync list-functions")
                echo '{{"functions": []}}'
                ;;
              "appsync list-resolvers")
                case " $* " in
                  *" --type-name Query "*)
                    case " $* " in
                      *" --starting-token res-page-2 "*)
                        echo '{{"resolvers": [{{"typeName": "Query", "fieldName": "getProfile"}}]}}'
                        ;;
                      *" --next-token "* | *" --starting-token "*)
                        echo "unexpected pagination argument" >&2
                        exit 1
                        ;;
                      *)
                        echo '{{"resolvers": [{{"typeName": "Query", "fieldName": "getMyAccount"}}], "NextToken": "res-page-2"}}'
                        ;;
                    esac
                    ;;
                  *)
                    echo '{{"resolvers": []}}'
                    ;;
                esac
                ;;
            esac
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            echo "$@" >> "{tofu_calls}"
            exit 0
            """,
        )

        script = """
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            source scripts/ephemeral-recover-common.sh
            import_ephemeral_appsync_resources pr-999 api-paged
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr

        aws_lines = aws_calls.read_text().splitlines()
        query_lines = [
            line for line in aws_lines if line.startswith("appsync list-resolvers") and "--type-name Query" in line
        ]
        assert len(query_lines) == 2, f"expected 2 list-resolvers calls for Query, got: {query_lines}"
        assert "--starting-token" not in query_lines[0]
        assert "--starting-token res-page-2" in query_lines[1]

        imports = tofu_calls.read_text().splitlines()
        assert any("module.appsync.aws_appsync_resolver.get_my_account api-paged-Query-getMyAccount" in line for line in imports)
        assert any(
            "module.appsync.aws_appsync_resolver.get_profile api-paged-Query-getProfile" in line for line in imports
        ), "resolver on page 2 must be imported"


class TestEmptyEphemeralS3Buckets:
    def test_empty_s3_buckets_deletes_versions_and_markers(
        self,
        repo_root: Path,
        tmp_env: Path,
    ) -> None:
        recorded_aws = tmp_env / "aws_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded_aws}"
            case "$1 $2" in
              "s3api head-bucket")
                exit 0
                ;;
              "s3api list-object-versions")
                echo '{{"Versions": [{{"Key": "file1.txt", "VersionId": "v1"}}], "DeleteMarkers": [{{"Key": "file2.txt", "VersionId": "v2"}}]}}'
                ;;
              "s3api delete-objects")
                exit 0
                ;;
              "s3 rm")
                exit 0
                ;;
            esac
            exit 0
            """,
        )

        script = """
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            source scripts/ephemeral-recover-common.sh
            empty_ephemeral_s3_buckets pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        assert "Emptying S3 buckets for run: pr-999" in result.stderr
        calls = recorded_aws.read_text()
        assert "s3api delete-objects" in calls
        assert "s3 rm s3://kernelworx-static-ue1-pr-999" in calls
        assert "s3 rm s3://kernelworx-exports-ue1-pr-999" in calls

    def test_empty_s3_buckets_skips_nonexistent_buckets(
        self,
        repo_root: Path,
        tmp_env: Path,
    ) -> None:
        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            if [ "$1" = "s3api" ] && [ "$2" = "head-bucket" ]; then
                exit 1
            fi
            exit 0
            """,
        )

        script = """
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            source scripts/ephemeral-recover-common.sh
            empty_ephemeral_s3_buckets pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        assert "Emptying S3 buckets for run: pr-999" in result.stderr


class TestEphemeralEnvDown:
    def test_down_skips_layer_build_and_uses_placeholder(self, repo_root: Path, tmp_env: Path, tmp_path: Path) -> None:
        recorded = tmp_env / "tofu_calls.txt"
        build_dir = tmp_path / "lambda-layer"

        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            case "$1 $2" in
              "s3api head-object")
                exit 1
                ;;
              "s3api list-object-versions")
                echo 'None'
                ;;
              "s3api head-bucket")
                exit 1
                ;;
              "s3 rm")
                exit 0
                ;;
            esac
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            echo "tofu $1" >> "{recorded}"
            if [ "$1" = "destroy" ]; then
                exit 0
            fi
            exit 0
            """,
        )

        script = f"""
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            export KERNELWORX_TEST_LAYER_DIR="{build_dir}"
            rm -f "{recorded}"
            scripts/ephemeral-env.sh down pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        assert (build_dir / "python" / ".placeholder").exists()
        assert "placeholder" in (build_dir / "python" / ".placeholder").read_text()
        tofu_calls = recorded.read_text()
        assert "tofu init" in tofu_calls
        assert "tofu destroy" in tofu_calls
        assert "Building Lambda layer" not in result.stderr


class TestInitReconfigure:
    """The sweep tears down many run-ids from one runner workspace, so every
    ``tofu init`` after the first passes a state key that differs from the backend
    config the previous init saved. OpenTofu aborts with ``Backend configuration
    changed`` unless init re-configures, which failed 29 of the 30 teardown attempts
    in sweep run 40170048037."""

    def test_down_inits_the_backend_with_reconfigure(self, repo_root: Path, tmp_env: Path, tmp_path: Path) -> None:
        recorded = tmp_env / "tofu_calls.txt"
        build_dir = tmp_path / "lambda-layer"
        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            case "$1 $2" in
              "s3api head-object")
                exit 1
                ;;
              "s3api list-object-versions")
                echo 'None'
                ;;
              "s3api head-bucket")
                exit 1
                ;;
              "s3 rm")
                exit 0
                ;;
            esac
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            exit 0
            """,
        )

        script = f"""
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            export KERNELWORX_TEST_LAYER_DIR="{build_dir}"
            scripts/ephemeral-env.sh down pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        init_calls = [c for c in recorded.read_text().splitlines() if c.startswith("init ")]
        assert len(init_calls) == 1, f"down must init the backend exactly once, got: {init_calls}"
        init = shlex.split(init_calls[0])
        assert "-reconfigure" in init, f"down init must re-configure the backend, got: {init}"
        # -migrate-state would copy the state to the new key instead of re-pointing
        # the backend at this run's own state object.
        assert "-migrate-state" not in init, f"down init must not migrate state, got: {init}"
        assert "-backend-config=key=application/ephemeral/pr-999/terraform.tfstate" in init, (
            f"backend-config overrides must be unchanged, got: {init}"
        )
        assert "-backend-config=bucket=test-bucket" in init, f"got: {init}"
        assert "-backend-config=region=us-east-1" in init, f"got: {init}"

    def test_env_inits_the_backend_with_reconfigure(self, repo_root: Path, tmp_env: Path, tmp_path: Path) -> None:
        """`env` only reads `tofu output`, but the workspace's saved backend-config
        may point at another run-id's state (or at nothing). It must re-init the
        backend before reading output, or it fails or exports the wrong stack's
        endpoints (#727)."""
        recorded = tmp_env / "tofu_calls.txt"
        build_dir = tmp_path / "lambda-layer"
        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            echo "$@" >> "{recorded}"
            exit 0
            """,
        )

        script = f"""
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            export KERNELWORX_TEST_LAYER_DIR="{build_dir}"
            rm -f "{recorded}"
            scripts/ephemeral-env.sh env pr-999
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        calls = [line for line in recorded.read_text().splitlines() if line.strip()]
        init_idx = next((i for i, c in enumerate(calls) if c.startswith("init ")), None)
        output_indices = [i for i, c in enumerate(calls) if c.startswith("output ")]
        assert init_idx is not None, f"env must init the backend before reading output, got: {calls}"
        init = shlex.split(calls[init_idx])
        assert output_indices, f"env must read `tofu output`, got: {calls}"
        assert "-reconfigure" in init, f"env init must re-configure the backend, got: {init}"
        assert "-migrate-state" not in init, f"env init must not migrate state, got: {init}"
        assert "-backend-config=key=application/ephemeral/pr-999/terraform.tfstate" in init, (
            f"backend-config overrides must be unchanged, got: {init}"
        )
        assert "-backend-config=bucket=test-bucket" in init, f"got: {init}"
        assert "-backend-config=region=us-east-1" in init, f"got: {init}"
        # The init must precede every `tofu output`: reading output from an
        # uninitialized or wrong-run-id backend is exactly what #727 reports.
        assert init_idx < min(output_indices), f"env must init the backend before reading output, got: {calls}"

    def test_every_tofu_init_in_ephemeral_env_reconfigures(self, repo_root: Path) -> None:
        """All three entry points (up, env, and down) can follow an init for a
        different run-id in the same workspace, so every init must pass
        -reconfigure."""
        source = (repo_root / "scripts" / "ephemeral-env.sh").read_text()
        joined = re.sub(r"\\\n\s*", " ", source)
        init_calls = [line.strip() for line in joined.splitlines() if "tofu init " in line]
        assert len(init_calls) == 3, f"expected the up, env, and down init calls, got: {init_calls}"
        for call in init_calls:
            assert "-reconfigure" in call, f"tofu init must pass -reconfigure: {call}"
            assert "-migrate-state" not in call, f"tofu init must not migrate state: {call}"


class TestEphemeralEnvTableExports:
    """`up` and `env` hand-write their export lines; direct-SDK test and
    cleanup helpers fall back to dev table names when a table env var is
    unset, so both blocks must export all five Show & Sell table names."""

    EXPECTED_TABLES = {
        "ACCOUNTS_TABLE_NAME": "accounts",
        "PROFILES_TABLE_NAME": "profiles",
        "CAMPAIGNS_TABLE_NAME": "campaigns",
        "ORDERS_TABLE_NAME": "orders",
        "SHARES_TABLE_NAME": "shares",
        "CATALOGS_TABLE_NAME": "catalogs",
        "INVITES_TABLE_NAME": "invites",
        "SHARED_CAMPAIGNS_TABLE_NAME": "shared-campaigns",
        "UNITS_TABLE_NAME": "units",
        "UNIT_CAMPAIGNS_TABLE_NAME": "unit-campaigns",
        "INVENTORY_TABLE_NAME": "inventory",
        "ORDER_FULFILLMENTS_TABLE_NAME": "order-fulfillments",
        "SHOW_AND_SELLS_TABLE_NAME": "show-and-sells",
    }

    def test_env_exports_ephemeral_tables_and_direct_sdk_helpers_resolve_them(
        self, repo_root: Path, tmp_env: Path, tmp_path: Path
    ) -> None:
        write_mock(
            tmp_env,
            "tofu",
            """
            #!/bin/bash
            if [ "$1" = "output" ]; then
              case "$3" in
                appsync_api_url) echo "https://example.appsync-api.us-east-1.amazonaws.com/graphql" ;;
                cognito_domain) echo "example.auth.us-east-1.amazoncognito.com" ;;
              esac
            fi
            exit 0
            """,
        )
        run_id = "pr-576"
        build_dir = tmp_path / "lambda-layer"
        keys_json = json.dumps(list(self.EXPECTED_TABLES))
        probe = (
            "import json, os; "
            "from tests.e2e.utils.show_sell_stage3_support import show_and_sells_table, unit_campaigns_table; "
            f"print(json.dumps({{'env': {{k: os.environ.get(k) for k in {keys_json}}}, "
            "'show_and_sells': show_and_sells_table(), 'unit_campaigns': unit_campaigns_table()}))"
        )
        script = f"""
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            export KERNELWORX_TEST_LAYER_DIR="{build_dir}"
            unset UNITS_TABLE_NAME UNIT_CAMPAIGNS_TABLE_NAME INVENTORY_TABLE_NAME ORDER_FULFILLMENTS_TABLE_NAME SHOW_AND_SELLS_TABLE_NAME
            eval "$(scripts/ephemeral-env.sh env {run_id})"
            python -c {shlex.quote(probe)}
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr
        observed = json.loads(result.stdout.strip().splitlines()[-1])
        expected = {key: f"kernelworx-{suffix}-ue1-{run_id}" for key, suffix in self.EXPECTED_TABLES.items()}
        assert observed["env"] == expected
        assert observed["show_and_sells"] == expected["SHOW_AND_SELLS_TABLE_NAME"]
        assert observed["unit_campaigns"] == expected["UNIT_CAMPAIGNS_TABLE_NAME"]

    def test_up_and_env_blocks_export_matching_show_and_sell_tables(self, repo_root: Path) -> None:
        source = (repo_root / "scripts" / "ephemeral-env.sh").read_text()
        lines = source.splitlines()
        label_indexes = [i for i, line in enumerate(lines) if re.match(r"^  (up|env|down)\)$", line)]
        esac_index = next(i for i, line in enumerate(lines) if line == "esac")
        blocks: dict[str, list[str]] = {}
        for i, start in enumerate(label_indexes):
            label = lines[start].strip().rstrip(")")
            end = label_indexes[i + 1] if i + 1 < len(label_indexes) else esac_index
            blocks[label] = lines[start:end]

        export_re = re.compile(r'^\s*echo "export ([A-Z_]+)_TABLE_NAME=kernelworx-([a-z-]+)-ue1-\$\{RUN_ID\}"$')
        per_block: dict[str, dict[str, str]] = {}
        for label, block in blocks.items():
            per_block[label] = {
                f"{var}_TABLE_NAME": suffix
                for match in (export_re.match(line) for line in block)
                if match
                for var, suffix in [match.groups()]
            }
        for key, suffix in self.EXPECTED_TABLES.items():
            assert per_block["up"].get(key) == suffix, f"up block must export {key}=kernelworx-{suffix}-ue1-${{RUN_ID}}"
            assert per_block["env"].get(key) == suffix, (
                f"env block must export {key}=kernelworx-{suffix}-ue1-${{RUN_ID}}"
            )
        assert "down" not in per_block or not per_block["down"]

        dynamodb_tf = (repo_root / "tofu" / "application" / "modules" / "dynamodb" / "main.tf").read_text()
        for resource in ("units", "unit_campaigns", "inventory", "order_fulfillments", "show_and_sells"):
            match = re.search(
                rf'resource "aws_dynamodb_table" "{resource}" \{{\s*name\s*=\s*"\$\{{var\.name_prefix\}}-([a-z-]+)\$\{{local\.table_suffix\}}"',
                dynamodb_tf,
            )
            assert match, f"dynamodb module must declare table {resource} with the standard name pattern"
            assert per_block["up"][f"{resource.upper()}_TABLE_NAME"] == match.group(1)
            assert per_block["env"][f"{resource.upper()}_TABLE_NAME"] == match.group(1)


class TestWorkflowDispatchSurface:
    def _load_workflow(self, repo_root: Path, filename: str = "ephemeral-test.yml") -> dict:
        """Load workflow YAML preserving the ``on`` key as a string."""
        workflow_path = repo_root / ".github" / "workflows" / filename
        # PyYAML resolves ``on`` as the boolean True by default.
        workflow = yaml.safe_load(workflow_path.read_text())
        on_value = workflow.pop(True, None)
        if on_value is None:
            on_value = workflow.get("on")
        workflow["on"] = on_value
        return workflow

    @staticmethod
    def _if_gates_on_mode(expression: str, expected_mode: str) -> bool:
        """Check that a GitHub Actions `if` expression gates on the expected mode."""
        normalized = expression.replace("${{", "").replace("}}", "").replace(" ", "")
        return (
            f"github.event.inputs.mode=='{expected_mode}'" in normalized
            or f"inputs.mode=='{expected_mode}'" in normalized
        )

    @staticmethod
    def _normalize_if_expression(expression: str) -> str:
        """Normalize a GitHub Actions `if` expression for semantic comparison."""
        return re.sub(r"\s+", " ", expression.replace("${{", "").replace("}}", "")).strip()

    @staticmethod
    def _extract_command_args(script: str, basename: str, subcommand: str) -> list[str]:
        """Parse a shell script and return the args of the first matching command."""
        for line in script.splitlines():
            segment = line.split("|", 1)[0].strip()
            if not segment:
                continue
            parts = shlex.split(segment)
            if len(parts) >= 2 and parts[0].endswith(basename) and parts[1] == subcommand:
                return parts
        raise AssertionError(f"Could not find {basename} {subcommand} command in script")

    def test_ephemeral_test_has_no_manual_jobs(self, repo_root: Path) -> None:
        workflow = self._load_workflow(repo_root)
        jobs = workflow.get("jobs", {})
        assert set(jobs) == {"ephemeral-test", "sweep"}
        assert "workflow_dispatch" not in (workflow.get("on") or {})

    def test_ephemeral_test_job_only_runs_on_pull_request(self, repo_root: Path) -> None:
        workflow = self._load_workflow(repo_root)
        job_if = workflow["jobs"]["ephemeral-test"].get("if", "")
        normalized = self._normalize_if_expression(job_if)
        assert normalized == (
            "github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository"
        ), f"ephemeral-test job must be gated to same-repo pull_request events, got: {job_if!r}"

    def test_ephemeral_test_uses_valid_pr_run_id(self, repo_root: Path) -> None:
        workflow = self._load_workflow(repo_root)
        up_step = next(s for s in workflow["jobs"]["ephemeral-test"]["steps"] if s.get("id") == "ephemeral_up")
        run_script = up_step["run"]
        args = self._extract_command_args(run_script, "ephemeral-env.sh", "up")
        assert args[2] == "pr-${PR_NUMBER}", (
            "ephemeral-env.sh up must use a PR-numbered run-id"
        )
        assert up_step.get("env", {}).get("PR_NUMBER") == "${{ github.event.pull_request.number }}", (
            "PR number must be bound via env, not interpolated into the shell"
        )

    def test_sweep_job_has_ephemeral_environment(self, repo_root: Path) -> None:
        workflow = self._load_workflow(repo_root)
        sweep_job = workflow["jobs"]["sweep"]
        assert sweep_job.get("environment") == "ephemeral", (
            "sweep job must use the ephemeral environment so it can assume the AWS role"
        )

    def test_sweep_job_only_runs_on_schedule(self, repo_root: Path) -> None:
        workflow = self._load_workflow(repo_root)
        job_if = workflow["jobs"]["sweep"].get("if", "")
        normalized = self._normalize_if_expression(job_if)
        assert normalized == "github.event_name == 'schedule'", (
            f"sweep job must be gated to schedule events, got: {job_if!r}"
        )

    def test_manual_teardown_workflow(self, repo_root: Path) -> None:
        workflow = self._load_workflow(repo_root, "manual-teardown.yml")
        inputs = workflow.get("on", {}).get("workflow_dispatch", {}).get("inputs", {})
        assert "pr_number" in inputs
        assert inputs["pr_number"]["required"] is True

        concurrency = workflow.get("concurrency", {})
        assert "manual-teardown-" in concurrency.get("group", "")
        assert "inputs.pr_number" in concurrency.get("group", "")

        jobs = workflow.get("jobs", {})
        assert set(jobs) == {"manual-teardown"}
        assert "if" not in jobs["manual-teardown"]

    def test_recover_environment_workflow(self, repo_root: Path) -> None:
        workflow = self._load_workflow(repo_root, "recover-environment.yml")
        inputs = workflow.get("on", {}).get("workflow_dispatch", {}).get("inputs", {})
        assert "pr_number" in inputs
        assert inputs["pr_number"]["required"] is True
        assert set(inputs["mode"]["options"]) == {"recover-deploy", "recover-destroy"}

        concurrency = workflow.get("concurrency", {})
        assert "recover-environment-" in concurrency.get("group", "")
        assert "inputs.pr_number" in concurrency.get("group", "")

        jobs = workflow.get("jobs", {})
        assert set(jobs) == {"recover"}

    def test_ci_infra_job_installs_dependencies_and_builds_resolvers_before_opentofu(self, repo_root: Path) -> None:
        workflow = self._load_workflow(repo_root, "ci.yml")
        infra_job = workflow.get("jobs", {}).get("infra")
        assert infra_job is not None, "CI workflow must define an 'infra' job"

        steps = infra_job.get("steps", [])
        step_names = [s.get("name") for s in steps]

        setup_node_idx = next((i for i, s in enumerate(steps) if "actions/setup-node" in s.get("uses", "")), -1)
        npm_ci_idx = next((i for i, s in enumerate(steps) if (s.get("run") or "").strip() == "npm ci"), -1)
        build_resolvers_idx = next(
            (i for i, s in enumerate(steps) if (s.get("run") or "").strip() == "npm run build:resolvers"), -1
        )
        setup_opentofu_idx = next(
            (i for i, s in enumerate(steps) if "opentofu/setup-opentofu" in s.get("uses", "")), -1
        )

        assert setup_node_idx != -1, f"Expected Node.js setup step in infra job steps: {step_names}"
        assert npm_ci_idx != -1, f"Expected 'npm ci' step in infra job steps: {step_names}"
        assert build_resolvers_idx != -1, f"Expected 'npm run build:resolvers' step in infra job steps: {step_names}"
        assert setup_opentofu_idx != -1, f"Expected OpenTofu setup step in infra job steps: {step_names}"

        # Invariant: Node setup -> npm ci -> build:resolvers -> setup-opentofu / tofu operations
        assert setup_node_idx < npm_ci_idx, "Node.js setup must precede npm ci"
        assert npm_ci_idx < build_resolvers_idx, "npm ci must precede building resolvers"
        assert build_resolvers_idx < setup_opentofu_idx, "Building resolvers must precede OpenTofu setup and operations"

    def test_sweep_skips_open_and_unknown_pr_states(self, repo_root: Path, tmp_env: Path) -> None:
        workflow = self._load_workflow(repo_root)
        sweep_step = workflow["jobs"]["sweep"]["steps"][-1]
        run_script = sweep_step["run"]

        teardown_calls = tmp_env / "teardown_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            if [ "$1" = "s3" ] && [ "$2" = "ls" ]; then
                echo "2026-08-23 00:00:00 1234 application/ephemeral/pr-7/terraform.tfstate"
                echo "2026-08-23 00:00:00 1234 application/ephemeral/pr-42/terraform.tfstate"
                echo "2026-08-23 00:00:00 1234 application/ephemeral/pr-99/terraform.tfstate"
            fi
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "gh",
            """
            #!/bin/bash
            if echo "$*" | grep -q "\\b7\\b"; then
                echo "OPEN"
            else
                echo "UNKNOWN"
            fi
            exit 0
            """,
        )
        write_mock(
            tmp_env,
            "scripts/ephemeral-env.sh",
            f"""
            #!/bin/bash
            echo "$@" >> "{teardown_calls}"
            exit 1
            """,
        )

        result = subprocess.run(
            ["bash", "-c", run_script],
            cwd=tmp_env,
            capture_output=True,
            text=True,
            env={**os.environ, "GH_TOKEN": "test-token"},
            check=False,
        )
        assert result.returncode == 0, result.stderr
        calls = teardown_calls.read_text().splitlines() if teardown_calls.exists() else []
        assert calls == [], f"Expected no teardown calls for OPEN/UNKNOWN states, got: {calls}"

    def test_sweep_fails_when_teardown_fails(self, repo_root: Path, tmp_env: Path) -> None:
        workflow = self._load_workflow(repo_root)
        sweep_step = workflow["jobs"]["sweep"]["steps"][-1]
        run_script = sweep_step["run"]

        teardown_calls = tmp_env / "teardown_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            if [ "$1" = "s3" ] && [ "$2" = "ls" ]; then
                echo "2026-08-23 00:00:00 1234 application/ephemeral/pr-7/terraform.tfstate"
                echo "2026-08-23 00:00:00 1234 application/ephemeral/pr-42/terraform.tfstate"
            fi
            exit 0
            """,
        )
        write_mock(tmp_env, "gh", '#!/bin/bash\necho "CLOSED"')
        write_mock(
            tmp_env,
            "scripts/ephemeral-env.sh",
            f"""
            #!/bin/bash
            echo "$@" >> "{teardown_calls}"
            exit 1
            """,
        )

        result = subprocess.run(
            ["bash", "-c", run_script],
            cwd=tmp_env,
            capture_output=True,
            text=True,
            env={**os.environ, "GH_TOKEN": "test-token"},
            check=False,
        )
        assert result.returncode == 1, result.stderr
        calls = set(teardown_calls.read_text().splitlines())
        assert calls == {"down pr-7", "down pr-42"}

    def test_sweep_continues_after_partial_failure(self, repo_root: Path, tmp_env: Path) -> None:
        workflow = self._load_workflow(repo_root)
        sweep_step = workflow["jobs"]["sweep"]["steps"][-1]
        run_script = sweep_step["run"]

        teardown_calls = tmp_env / "teardown_calls.txt"
        write_mock(
            tmp_env,
            "aws",
            """
            #!/bin/bash
            if [ "$1" = "s3" ] && [ "$2" = "ls" ]; then
                echo "2026-08-23 00:00:00 1234 application/ephemeral/pr-7/terraform.tfstate"
                echo "2026-08-23 00:00:00 1234 application/ephemeral/pr-42/terraform.tfstate"
            fi
            exit 0
            """,
        )
        write_mock(tmp_env, "gh", '#!/bin/bash\necho "CLOSED"')
        write_mock(
            tmp_env,
            "scripts/ephemeral-env.sh",
            f"""
            #!/bin/bash
            echo "$@" >> "{teardown_calls}"
            if echo "$@" | grep -q "pr-7"; then
                exit 1
            fi
            exit 0
            """,
        )

        result = subprocess.run(
            ["bash", "-c", run_script],
            cwd=tmp_env,
            capture_output=True,
            text=True,
            env={**os.environ, "GH_TOKEN": "test-token"},
            check=False,
        )
        assert result.returncode == 1, result.stderr
        calls = set(teardown_calls.read_text().splitlines())
        assert calls == {"down pr-7", "down pr-42"}


class TestLambdaLogGroupStaticForEach:
    def test_lambda_module_validates(self, repo_root: Path, tmp_path: Path) -> None:
        tofu_bin = shutil.which("tofu")
        if tofu_bin is None:
            pytest.skip("OpenTofu (tofu) is not installed in this environment")

        module_dir = repo_root / "tofu" / "application" / "modules" / "lambda"
        # Run init/validate in a temp copy so the worktree is not polluted.
        work_dir = tmp_path / "lambda-module"
        shutil.copytree(module_dir, work_dir)
        result = subprocess.run(
            [tofu_bin, "init", "-backend=false", "-input=false"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"tofu init failed: {result.stderr}"
        result = subprocess.run(
            [tofu_bin, "validate"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"tofu validate failed: {result.stderr}"


class TestEphemeralResourceImportCoverage:
    """Dynamic test ensuring every resource declared in OpenTofu for ephemeral
    environments is covered by the recovery import logic in scripts/ephemeral-recover-common.sh."""

    @staticmethod
    def _extract_map_keys(content: str, map_name: str) -> list[str]:
        import re

        pattern = re.compile(r"\b" + map_name + r"\s*=\s*\{")
        m = pattern.search(content)
        if not m:
            return []
        start = m.end() - 1
        depth = 0
        i = start
        block = ""
        while i < len(content):
            if content[i] == "{":
                depth += 1
            elif content[i] == "}":
                depth -= 1
                if depth == 0:
                    block = content[start + 1 : i]
                    break
            i += 1
        return re.findall(r'^\s*"([a-z0-9-]+)"\s*=', block, re.MULTILINE)

    @classmethod
    def get_declared_ephemeral_resources(cls, repo_root: Path) -> set[str]:
        import re

        modules_dir = repo_root / "tofu" / "application" / "modules"

        # 1. DynamoDB
        dynamodb_tf = (modules_dir / "dynamodb" / "main.tf").read_text()
        tables = re.findall(r'resource\s+"aws_dynamodb_table"\s+"([^"]+)"', dynamodb_tf)
        dynamodb_res = {f"module.dynamodb.aws_dynamodb_table.{t}" for t in tables}

        # 2. S3
        s3_tf = (modules_dir / "s3" / "main.tf").read_text()
        s3_res = set()
        for m in re.finditer(r'resource\s+"([^"]+)"\s+"([^"]+)"', s3_tf):
            s3_res.add(f"module.s3.{m.group(1)}.{m.group(2)}")

        # 3. IAM (ephemeral stack has cloudfront_distribution_arn = null, so cloudfront invalidation policies are omitted)
        iam_tf = (modules_dir / "iam" / "main.tf").read_text()
        iam_res = set()
        for m in re.finditer(
            r'resource\s+"([^"]+)"\s+"([^"]+)"(.*?)(?=\n(?:resource|data|locals|variable|output)\s|\Z)',
            iam_tf,
            re.DOTALL,
        ):
            rtype, rname, block = m.group(1), m.group(2), m.group(3)
            if "cloudfront" in rname:
                continue
            idx = "[0]" if re.search(r"^\s*count\s*=", block, re.MULTILINE) else ""
            iam_res.add(f"module.iam.{rtype}.{rname}{idx}")

        # 4. Cognito (ephemeral uses prefix domain and lambda triggers)
        cognito_tf = (modules_dir / "cognito" / "main.tf").read_text()
        cognito_res = set()
        for m in re.finditer(r'resource\s+"([^"]+)"\s+"([^"]+)"', cognito_tf):
            rtype, rname = m.group(1), m.group(2)
            if not rtype.startswith("aws_") or "custom" in rname or "google" in rname:
                continue
            if rtype == "aws_cognito_user_pool_domain" and rname == "prefix":
                cognito_res.add(f"module.cognito.{rtype}.{rname}[0]")
            elif rtype == "aws_lambda_permission":
                cognito_res.add(f"module.cognito.{rtype}.{rname}[0]")
            else:
                cognito_res.add(f"module.cognito.{rtype}.{rname}")

        # 5. Lambda (shared layer, plus functions and log groups for functions and trigger_functions)
        lambda_tf = (modules_dir / "lambda" / "main.tf").read_text()
        func_keys = cls._extract_map_keys(lambda_tf, "functions")
        trigger_func_keys = cls._extract_map_keys(lambda_tf, "trigger_functions")

        lambda_res = {"module.lambda.aws_lambda_layer_version.shared"}
        for fk in func_keys:
            lambda_res.add(f'module.lambda.aws_lambda_function.functions["{fk}"]')
            lambda_res.add(f'module.lambda.aws_cloudwatch_log_group.functions["{fk}"]')
        for tfk in trigger_func_keys:
            lambda_res.add(f'module.lambda.aws_lambda_function.trigger_functions["{tfk}"]')
            lambda_res.add(f'module.lambda.aws_cloudwatch_log_group.trigger_functions["{tfk}"]')

        # 6. AppSync (static: api, logging role, logging policy, cloudwatch log group; dynamic: datasources, functions, resolvers)
        appsync_res = {
            "module.appsync.aws_appsync_graphql_api.main",
            "module.appsync.aws_iam_role.appsync_logging",
            "module.appsync.aws_iam_role_policy.appsync_logging",
            "module.appsync.aws_cloudwatch_log_group.appsync",
        }
        for tf_file in sorted((modules_dir / "appsync").glob("*.tf")):
            content = tf_file.read_text()
            for m in re.finditer(
                r'resource\s+"(aws_appsync_datasource|aws_appsync_function|aws_appsync_resolver)"\s+"([^"]+)"', content
            ):
                appsync_res.add(f"module.appsync.{m.group(1)}.{m.group(2)}")

        return dynamodb_res | s3_res | iam_res | cognito_res | lambda_res | appsync_res

    def test_dynamic_resource_import_coverage(self, repo_root: Path, tmp_env: Path) -> None:
        import re

        declared_resources = self.get_declared_ephemeral_resources(repo_root)
        assert len(declared_resources) > 0, "Declared ephemeral resources must not be empty"

        recorded = tmp_env / "tofu_calls.txt"

        lambda_tf = (repo_root / "tofu" / "application" / "modules" / "lambda" / "main.tf").read_text()
        func_keys = self._extract_map_keys(lambda_tf, "functions")
        trigger_func_keys = self._extract_map_keys(lambda_tf, "trigger_functions")

        all_func_names = [f"kernelworx-{fk}-ue1-pr-coverage" for fk in func_keys] + [
            f"kernelworx-{tfk}-ue1-pr-coverage" for tfk in trigger_func_keys
        ]
        functions_json = json.dumps({"Functions": [{"FunctionName": fn} for fn in all_func_names]})

        appsync_dir = repo_root / "tofu" / "application" / "modules" / "appsync"
        appsync_tf_content = "".join(f.read_text() + "\n" for f in sorted(appsync_dir.glob("*.tf")))

        ds_names = re.findall(
            r'resource\s+"aws_appsync_datasource"\s+"([^"]+)".*?name\s*=\s*"([^"]+)"',
            appsync_tf_content,
            re.DOTALL,
        )
        ds_json = json.dumps({"dataSources": [{"name": aws_name} for _, aws_name in ds_names]})

        fn_matches = re.findall(
            r'resource\s+"aws_appsync_function"\s+"([^"]+)".*?name\s*=\s*"([^"]+)"',
            appsync_tf_content,
            re.DOTALL,
        )
        fn_list = []
        for i, (_, raw_name) in enumerate(fn_matches):
            fn_name = raw_name.replace("${local.env_suffix}", "_pr_coverage")
            fn_list.append({"name": fn_name, "functionId": f"fn_{i}"})
        fn_json = json.dumps({"functions": fn_list})

        res_matches = re.findall(
            r'resource\s+"aws_appsync_resolver"\s+"([^"]+)".*?type\s*=\s*"([^"]+)".*?field\s*=\s*"([^"]+)"',
            appsync_tf_content,
            re.DOTALL,
        )
        resolvers_by_type: dict[str, list[dict]] = {}
        for _, type_name, field_name in res_matches:
            resolvers_by_type.setdefault(type_name, []).append({"typeName": type_name, "fieldName": field_name})

        resolvers_map_file = tmp_env / "resolvers.json"
        resolvers_map_file.write_text(json.dumps(resolvers_by_type))

        write_mock(
            tmp_env,
            "aws",
            f"""
            #!/bin/bash
            case "$1 $2" in
              "s3api head-bucket")
                exit 0
                ;;
              "dynamodb describe-table")
                exit 0
                ;;
              "cognito-idp list-user-pools")
                echo '{json.dumps({"UserPools": [{"Name": "kernelworx-users-ue1-pr-coverage", "Id": "us-east-1_COVERAGE"}]})}'
                ;;
              "cognito-idp list-user-pool-clients")
                echo '{json.dumps({"UserPoolClients": [{"ClientName": "KernelWorx-Web", "ClientId": "client-coverage"}]})}'
                ;;
              "lambda get-function")
                exit 0
                ;;
              "appsync list-graphql-apis")
                echo '{json.dumps({"graphqlApis": [{"name": "kernelworx-api-ue1-pr-coverage", "apiId": "api-coverage"}]})}'
                ;;
              "appsync list-data-sources")
                echo '{ds_json}'
                ;;
              "appsync list-functions")
                echo '{fn_json}'
                ;;
              "appsync list-resolvers")
                type_name=""
                while [ $# -gt 0 ]; do
                  if [ "$1" = "--type-name" ]; then
                    type_name="$2"
                    shift 2
                  else
                    shift
                  fi
                done
                python3 -c "import sys, json; m=json.load(open('{resolvers_map_file}')); print(json.dumps({{'resolvers': m.get('$type_name', [])}}))"
                ;;
              "lambda list-layer-versions")
                echo '{json.dumps({"LayerVersions": [{"Version": 1}]})}'
                ;;
              "lambda get-layer-version")
                echo "arn:aws:lambda:us-east-1:123456789012:layer:kernelworx-deps-ue1-pr-coverage:1"
                ;;
              "lambda list-functions")
                echo '{functions_json}'
                ;;
            esac
            exit 0
            """,
        )

        write_mock(
            tmp_env,
            "tofu",
            f"""
            #!/bin/bash
            if [ "$1" = "import" ]; then
                echo "$4" >> "{recorded}"
            fi
            exit 0
            """,
        )

        script = """
            set -e
            export STATE_BUCKET="test-bucket"
            export STATE_REGION="us-east-1"
            export TF_VAR_encryption_passphrase="not-used"
            source scripts/ephemeral-recover-common.sh
            import_ephemeral_resources pr-coverage
        """
        result = run_bash(repo_root, script)
        assert result.returncode == 0, result.stderr

        imported_addresses = set(recorded.read_text().splitlines()) if recorded.exists() else set()
        missing = declared_resources - imported_addresses

        assert not missing, (
            f"The following {len(missing)} OpenTofu ephemeral resource(s) are declared in modules "
            f"but lack corresponding recovery import logic in scripts/ephemeral-recover-common.sh:\n"
            + "\n".join(sorted(missing))
        )
