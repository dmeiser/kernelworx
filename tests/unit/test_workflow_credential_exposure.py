# cspell:ignore JBSWY3DPEHPK3PXP
"""Public-workflow credential-exposure guards (PR #1259 lane 2, SEC-2).

This repository is PUBLIC. Two classes of live stack credentials used to reach
public job logs through the CI environment:

1. ``ephemeral-test.yml``'s "Start ephemeral environment" step pipes
   ``scripts/ephemeral-env.sh up``'s ``export`` lines straight into
   ``$GITHUB_ENV``. Those exports carry the generated test-user passwords, the
   owner's TOTP secret, and the AppSync API keys — and the runner only redacts
   a value from subsequent log output after a ``::add-mask::`` announcement.
   Without the announcement, any later step's env dump (or the artifact's
   pytest.log) would print live credentials for the stack's whole lifetime.
2. ``deploy-shared.yml``'s TOTP step wrote the freshly provisioned
   ``TEST_OWNER_TOTP_SECRET`` to ``$GITHUB_ENV`` with no mask announcement.

And one artifact class: the public ``frontend-proof-evidence`` upload used to
ship Playwright ``trace.zip`` captures (and would ship any ``*.har``), which
record network traffic verbatim — Cognito auth payloads, TOTP challenges, AppSync
API keys in headers.

The guards below pin, structurally AND by executing the real step scripts
against mocked ``scripts/`` entry points:

* every ``*PASSWORD*`` / ``*TOTP_SECRET*`` / ``*API_KEY*`` export is announced
  with ``::add-mask::`` BEFORE it is written to ``$GITHUB_ENV``, non-sensitive
  exports are never masked, and EVERY export still reaches ``$GITHUB_ENV``
  (the downstream steps' env contract is unchanged);
* a failed ``ephemeral-env.sh up`` still fails the step without writing env;
* the TOTP secret is masked before the export, and the mask precedes the
  ``$GITHUB_ENV`` write in the script;
* the proof artifact excludes ``trace.zip`` and ``*.har`` RECURSIVELY while
  keeping the summary/JUnit/log/screenshot evidence;
* ``ephemeral-teardown-on-merge.yml`` triggers for PRs against main AND dev,
  covers closed-unmerged same-repo PRs (not only ``merged == true``), keeps
  the ``ephemeral-env.sh down`` invocation (whose missing-state safety lives
  in the script: recover-latest-version, else empty state, tolerated missing
  object), checks out the TRUSTED BASE branch code (never the PR's own merge
  ref — a PR must not be able to substitute its teardown tooling), and joins
  the same per-PR concurrency queue as ``ephemeral-test.yml`` without
  cancelling a running up/E2E run.
"""

from __future__ import annotations

import os
import subprocess
import textwrap
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

# Fake, obviously-not-live credentials for the mocked exports. The TOTP value
# is the canonical test vector already used across this repo's suites.
FAKE_SECRET_VALUES = {
    "TEST_APPSYNC_API_KEY": "da2-fake-key-placeholder",
    "VITE_APPSYNC_API_KEY": "da2-fake-key-placeholder",
    "TEST_OWNER_PASSWORD": "FakeOwnerPw!2026aa",
    "TEST_OWNER_TOTP_SECRET": "JBSWY3DPEHPK3PXP",
    "TEST_CONTRIBUTOR_PASSWORD": "FakeContribPw!2026bb",
    "TEST_READONLY_PASSWORD": "FakeReadonlyPw!2026cc",
    # The smoke user's password rides the same export contract as the role
    # passwords (scripts/create-ephemeral-test-users.sh exports it), so the
    # *PASSWORD* mask must announce it too — a unique vector keeps the
    # masked-values assertion from passing on a sibling's value.
    "TEST_SMOKE_PASSWORD": "FakeSmokePw!2026dd",
}
FAKE_PLAIN_VALUES = {
    "TEST_APPSYNC_ENDPOINT": "https://fake123.appsync-api.us-east-1.amazonaws.com/graphql",
    "TEST_USER_POOL_ID": "us-east-1_FakePool",
    "TEST_OWNER_EMAIL": "pr-42-owner@example.com",
    "ACCOUNTS_TABLE_NAME": "kernelworx-accounts-ue1-pr-42",
    "E2E_BASE_URL": "http://localhost:4173",
}

# The full export set ephemeral-env.sh up emits for a fresh stack: sensitive
# AND plain, so a guard regression that masks everything or exports nothing
# fails here.
ALL_EXPORTS = {**FAKE_SECRET_VALUES, **FAKE_PLAIN_VALUES}


def _load_workflow(filename: str) -> dict:
    """Load a workflow YAML, preserving the ``on`` key (PyYAML reads it as True)."""
    workflow = yaml.safe_load((WORKFLOWS / filename).read_text())
    on_value = workflow.pop(True, None)
    if on_value is None:
        on_value = workflow.get("on")
    workflow["on"] = on_value
    return workflow


def _find_step(workflow: dict, *, name: str | None = None, step_id: str | None = None) -> dict:
    matches = [
        step
        for job in workflow.get("jobs", {}).values()
        for step in job.get("steps", [])
        if (name is None or step.get("name") == name) and (step_id is None or step.get("id") == step_id)
    ]
    assert len(matches) == 1, f"expected exactly one step (name={name!r}, id={step_id!r}), found {len(matches)}"
    return matches[0]


def _write_mock(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body).strip() + "\n")
    path.chmod(0o755)
    return path


def _run_step(script: str, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run a step script the way the runner does: ``bash -e`` (the default
    shell for ``run`` steps), with pipefail left to the script itself."""
    return subprocess.run(["bash", "-e", "-c", script], cwd=cwd, capture_output=True, text=True, check=False, env=env)


# ---------------------------------------------------------------------------
# ephemeral-test.yml: masked exports
# ---------------------------------------------------------------------------


class TestEphemeralExportMasking:
    EXPORT_SCRIPT = """\
        #!/bin/bash
        # Mock of scripts/ephemeral-env.sh up: logs go to stderr (the real
        # script's log() does too), the export block goes to stdout.
        echo "$@" > "$MOCK_ARGS_LOG"
        echo "📤 Environment exports (eval this output):" >&2
        echo "export TEST_APPSYNC_ENDPOINT=__TEST_APPSYNC_ENDPOINT__"
        echo "export TEST_APPSYNC_API_KEY=__TEST_APPSYNC_API_KEY__"
        echo "export TEST_USER_POOL_ID=__TEST_USER_POOL_ID__"
        echo "export TEST_OWNER_EMAIL=__TEST_OWNER_EMAIL__"
        echo "export TEST_OWNER_PASSWORD=__TEST_OWNER_PASSWORD__"
        echo "export TEST_OWNER_TOTP_SECRET=__TEST_OWNER_TOTP_SECRET__"
        echo "export TEST_CONTRIBUTOR_PASSWORD=__TEST_CONTRIBUTOR_PASSWORD__"
        echo "export TEST_READONLY_PASSWORD=__TEST_READONLY_PASSWORD__"
        echo "export TEST_SMOKE_PASSWORD=__TEST_SMOKE_PASSWORD__"
        echo "export VITE_APPSYNC_API_KEY=__VITE_APPSYNC_API_KEY__"
        echo "export ACCOUNTS_TABLE_NAME=__ACCOUNTS_TABLE_NAME__"
        echo "export E2E_BASE_URL=__E2E_BASE_URL__"
        exit ${MOCK_EXIT:-0}
        """

    def _materialize(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
        script = self.EXPORT_SCRIPT
        for key, value in ALL_EXPORTS.items():
            script = script.replace(f"__{key}__", value)
        args_log = tmp_path / "mock_args.log"
        monkeypatch.setenv("MOCK_ARGS_LOG", str(args_log))
        _write_mock(tmp_path / "scripts" / "ephemeral-env.sh", script)
        github_env = tmp_path / "github_env"
        github_env.touch()
        return github_env, args_log, Path(tmp_path)

    def test_every_export_survives_and_sensitive_values_are_masked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The env contract is preserved AND every sensitive value is announced."""
        github_env, args_log, cwd = self._materialize(tmp_path, monkeypatch)
        workflow = _load_workflow("ephemeral-test.yml")
        script = _find_step(workflow, step_id="ephemeral_up")["run"]

        result = _run_step(
            script,
            cwd,
            {
                **os.environ,
                "GITHUB_ENV": str(github_env),
                "PR_NUMBER": "42",
            },
        )

        assert result.returncode == 0, result.stderr
        # The run-id contract: the PR-numbered stack id, bound via env.
        assert args_log.read_text().strip() == "up pr-42"

        # EVERY export still reaches $GITHUB_ENV — masking must not drop or
        # alter any line (downstream steps depend on the full set).
        written = github_env.read_text().splitlines()
        assert set(written) == {f"{k}={v}" for k, v in ALL_EXPORTS.items()}
        assert len(written) == len(ALL_EXPORTS), f"expected one line per export, got: {written}"

        # Exactly the sensitive values are announced — once per sensitive
        # export (TEST_APPSYNC_API_KEY and VITE_APPSYNC_API_KEY carry the
        # same fake value, so the announcement count matters) — no more
        # (masking a table name would be harmless but signals a too-broad
        # pattern) and no less (an unannounced credential leaks into every
        # later log).
        mask_lines = [line for line in result.stdout.splitlines() if line.startswith("::add-mask::")]
        masked_values = sorted(line.removeprefix("::add-mask::") for line in mask_lines)
        assert masked_values == sorted(FAKE_SECRET_VALUES.values()), f"mask announcements drifted: {masked_values}"

    def test_sensitive_value_is_masked_before_it_is_written_to_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Structural: the ::add-mask:: printf precedes the $GITHUB_ENV append."""
        workflow = _load_workflow("ephemeral-test.yml")
        script = _find_step(workflow, step_id="ephemeral_up")["run"]
        mask_idx = script.index("::add-mask::")
        env_write_idx = script.index('>> "$GITHUB_ENV"')
        assert mask_idx < env_write_idx, "the mask announcement must come before the env write"
        # The full sensitive family from the task contract is covered.
        for pattern in ("*PASSWORD*", "*TOTP_SECRET*", "*API_KEY*"):
            assert pattern in script, f"missing sensitive-key pattern {pattern}"

    def test_failed_up_fails_the_step_without_writing_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """pipefail survives: a failed ephemeral-env.sh up is still a failure."""
        github_env, _args_log, cwd = self._materialize(tmp_path, monkeypatch)
        monkeypatch.setenv("MOCK_EXIT", "1")
        workflow = _load_workflow("ephemeral-test.yml")
        script = _find_step(workflow, step_id="ephemeral_up")["run"]

        result = _run_step(
            script,
            cwd,
            {**os.environ, "GITHUB_ENV": str(github_env), "PR_NUMBER": "42"},
        )

        assert result.returncode != 0, "a failed up must fail the step"
        assert github_env.read_text() == "", "no exports may be written when up failed"
        assert "::add-mask::" not in result.stdout


# ---------------------------------------------------------------------------
# deploy-shared.yml: masked TOTP secret
# ---------------------------------------------------------------------------


class TestDeployTotpSecretMasking:
    TOTP_SECRET = "JBSWY3DPEHPK3PXP"

    def _step(self) -> dict:
        workflow = _load_workflow("deploy-shared.yml")
        return _find_step(workflow, name="Ensure owner test user has TOTP MFA")

    def test_mask_announcement_precedes_the_env_write(self) -> None:
        """Structural: ::add-mask:: is announced before the secret rides $GITHUB_ENV."""
        script = self._step()["run"]
        mask_idx = script.index("::add-mask::")
        env_write_idx = script.index('echo "TEST_OWNER_TOTP_SECRET=$TOTP_SECRET" >> "$GITHUB_ENV"')
        assert mask_idx < env_write_idx, "the secret must be masked before it is exported to the env"

    def test_provisioned_secret_is_masked_and_still_exported(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The real step script: stub provisioning, assert mask + env write."""
        _write_mock(
            tmp_path / "scripts" / "provision-user-totp.sh",
            f"""\
            #!/bin/bash
            # Stub: prints the freshly provisioned secret on stdout, like the
            # real scripts/provision-user-totp.sh.
            echo "{self.TOTP_SECRET}"
            """,
        )
        github_env = tmp_path / "github_env"
        github_env.touch()
        script = self._step()["run"]

        result = _run_step(
            script,
            tmp_path,
            {
                **os.environ,
                "GITHUB_ENV": str(github_env),
                "TEST_OWNER_EMAIL": "owner@example.com",
                "TEST_OWNER_PASSWORD": "Sup3rSecret-Pa55word",
                "TEST_USER_POOL_ID": "us-east-1_ExamplePool",
                "AWS_REGION": "us-east-1",
                # A resolved deploy-output client id: the step must not need
                # the aws CLI name lookup in this test.
                "CLIENT_ID": "1a2b3c4d5e6f7a8b9c0d1e2f3a4",
            },
        )

        assert result.returncode == 0, result.stderr
        assert f"::add-mask::{self.TOTP_SECRET}" in result.stdout.splitlines(), (
            "the provisioned TOTP secret must be announced with ::add-mask::"
        )
        assert github_env.read_text().splitlines() == [f"TEST_OWNER_TOTP_SECRET={self.TOTP_SECRET}"], (
            "the secret must still be exported for the smoke steps (env contract unchanged)"
        )
        # The password never rides the env file or the log.
        assert "Sup3rSecret-Pa55word" not in github_env.read_text()
        assert "Sup3rSecret-Pa55word" not in result.stdout


# ---------------------------------------------------------------------------
# ephemeral-teardown-on-merge.yml: trigger parity
# ---------------------------------------------------------------------------


class TestTeardownTriggerParity:
    def test_triggers_on_closed_prs_against_main_and_dev(self) -> None:
        """Both integration targets must be listed — a dropped base leaks stacks."""
        workflow = _load_workflow("ephemeral-teardown-on-merge.yml")
        pr_trigger = (workflow.get("on") or {}).get("pull_request") or {}
        types = pr_trigger.get("types") or []
        assert "closed" in types, f"teardown must trigger on closed PRs, got: {types!r}"
        branches = pr_trigger.get("branches") or []
        assert "main" in branches and "dev" in branches, (
            f"teardown must trigger for PRs against both main and dev, got: {branches!r}"
        )
        # PR-event-only: the nightly sweep (ephemeral-test.yml) and the manual
        # workflow_dispatch teardown remain the other entry points.
        on = workflow.get("on") or {}
        assert "schedule" not in on and "workflow_dispatch" not in on

    def test_covers_closed_unmerged_same_repo_prs(self) -> None:
        """ANY closed same-repo PR tears down — not only merged ones.

        A closed-unmerged PR ran `ephemeral-env.sh up` while open, so gating
        on `merged == true` leaked its stack (nightly sweep at best, forever
        at worst). Fork PRs never get a stack and cannot assume the role.
        """
        workflow = _load_workflow("ephemeral-teardown-on-merge.yml")
        job = workflow["jobs"]["teardown"]
        job_if = job.get("if", "")
        assert "merged" not in job_if, f"teardown must not gate on merged: {job_if!r}"
        normalized = " ".join(job_if.replace("${{", "").replace("}}", "").split())
        assert normalized == "github.event.pull_request.head.repo.full_name == github.repository", (
            f"teardown must be gated to same-repo PRs, got: {job_if!r}"
        )
        assert job.get("environment") == "ephemeral"

    def test_teardown_still_runs_ephemeral_env_down(self) -> None:
        """The missing-state-safe teardown command itself is unchanged."""
        workflow = _load_workflow("ephemeral-teardown-on-merge.yml")
        step = _find_step(workflow, name="Tear down ephemeral environment")
        assert step["run"].strip() == 'scripts/ephemeral-env.sh down "pr-${PR_NUMBER}"'
        assert step.get("env", {}).get("PR_NUMBER") == "${{ github.event.pull_request.number }}"


class TestTeardownCheckoutAndConcurrency:
    """Post-PR1259 hardening: trusted code + no up/down race for the teardown."""

    def test_checkout_pins_the_trusted_base_ref(self) -> None:
        """Checkout must run the PR's BASE branch code, not the merge ref.

        The job now also fires for closed-UNMERGED PRs, and a pull_request
        event's default checkout is the PR's merge ref — the HEAD side's code.
        Teardown executes ``scripts/ephemeral-env.sh`` against the PR's stack,
        so it must run the trusted base side's script: the PR being torn down
        must not be able to substitute its own version of the teardown
        tooling (or of anything else the job executes).
        """
        workflow = _load_workflow("ephemeral-teardown-on-merge.yml")
        checkout = _find_step(workflow, name="Checkout repository")
        assert checkout.get("uses", "").startswith("actions/checkout"), f"not a checkout step: {checkout!r}"
        ref = (checkout.get("with") or {}).get("ref")
        assert ref == "${{ github.event.pull_request.base.ref }}", (
            f"checkout must pin the trusted base ref, got: {ref!r}"
        )

    def test_concurrency_shares_the_ephemeral_test_per_pr_queue_without_cancelling(self) -> None:
        """A ``closed`` event can fire while the PR's last up/E2E run is still
        executing; the teardown must WAIT for that run, never race or cancel it.
        """
        teardown = _load_workflow("ephemeral-teardown-on-merge.yml")
        concurrency = teardown.get("concurrency") or {}
        group = concurrency.get("group")
        assert group == "ephemeral-${{ github.event.pull_request.number }}", (
            f"teardown must join the per-PR ephemeral queue (no run-id fallback: "
            f"the job only fires on PR events), got: {group!r}"
        )
        assert concurrency.get("cancel-in-progress") is False, (
            "a queued teardown must never cancel a running proof run — and must "
            "not be cancelled itself; it waits its turn"
        )
        # Cross-file parity: ephemeral-test.yml must key its group on the SAME
        # per-PR number, or the two workflows never serialize at all.
        ephemeral_test = _load_workflow("ephemeral-test.yml")
        test_group = (ephemeral_test.get("concurrency") or {}).get("group", "")
        shared_queue_key = "ephemeral-${{ github.event.pull_request.number"
        assert test_group.startswith(shared_queue_key), (
            f"ephemeral-test.yml must share the teardown's per-PR queue key, got: {test_group!r}"
        )

    @pytest.mark.parametrize(
        "filename",
        ["ephemeral-teardown-on-merge.yml", "ephemeral-test.yml"],
    )
    def test_named_workflows_end_with_a_newline(self, filename: str) -> None:
        """Hygiene: a missing EOF newline is a diff wart and a YAML-parse edge
        in some tools (the teardown workflow shipped without one until the
        post-PR1259 lane)."""
        content = (WORKFLOWS / filename).read_bytes()
        assert content.endswith(b"\n"), f"{filename} must end with a newline"
        assert not content.endswith(b"\n\n"), f"{filename} must not end with a blank line"


# ---------------------------------------------------------------------------
# ephemeral-test.yml: proof artifact exclusions
# ---------------------------------------------------------------------------


class TestProofArtifactExclusions:
    def _upload_step(self) -> dict:
        workflow = _load_workflow("ephemeral-test.yml")
        return _find_step(workflow, name="Upload frontend proof evidence")

    def test_traces_and_har_are_excluded_recursively(self) -> None:
        """trace.zip / *.har never ship; everything else under test-results/ does."""
        upload = self._upload_step()
        path_input = upload["with"]["path"]
        lines = [line.strip() for line in path_input.splitlines() if line.strip()]
        assert lines[0] == "test-results/", f"the whole evidence tree must still be included, got: {lines!r}"
        assert "!test-results/**/trace.zip" in lines, f"Playwright traces must be excluded recursively, got: {lines!r}"
        assert "!test-results/**/*.har" in lines, f"HAR captures must be excluded recursively, got: {lines!r}"
        # The exclusion set must not reach the evidence the proof docs need.
        for forbidden in ("summary", "junit", "pytest.log", ".png", "evidence.jsonl"):
            assert not any(forbidden in line for line in lines if line.startswith("!")), (
                f"exclusion pattern must not drop proof evidence ({forbidden}): {lines!r}"
            )
        assert upload["with"].get("retention-days") == 14
        assert upload["with"].get("if-no-files-found") == "warn"
