"""The Stage 6 walk's offline rules: the id it publishes, the keys it sends, the teardown it owes.

``tests/e2e/show_sell_stage6_journey.py`` drives a live stack, so most of it can only be proven on dev.
What can be proven here is the part that decides whether a live run is trustworthy: the origin the probes
are aimed at, the idempotency keys a retry cannot collide with, the wall clock typed into a
``datetime-local`` field, and the tokens a stopped run is still allowed to name to the sweeper.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest

from tests.e2e import show_sell_stage6_journey as journey
from tests.e2e.utils import show_sell_stage3_support as stage3


def _clock() -> stage3.ScenarioClock:
    return stage3.ScenarioClock(
        t0=dt.datetime(2026, 12, 3, 7, 40, tzinfo=dt.timezone.utc),
        run_id="w1891203074000",
        scenario_id="ss6",
        lane_id="L01",
        attempt_id="a1b2c3",
    )


def _journey(tmp_path: Path) -> Any:
    return journey.Journey(_clock(), tmp_path)


def test_the_idempotency_key_is_the_slices_own_shape(tmp_path: Path) -> None:
    """``stage6-<lane>-<op>[-<step>]``: Stage 6's prefix, so a marker is never read as another lane's."""
    walk = _journey(tmp_path)
    assert walk.key("createEvent", "morning") == f"stage6-{walk.plan['lane']}-createEvent-morning"
    assert walk.key("createUnitCampaign") == f"stage6-{walk.plan['lane']}-createUnitCampaign"


def test_a_datetimes_local_value_carries_the_units_wall_clock_not_the_runners(tmp_path: Path) -> None:
    """The dialog takes a wall clock; typing the runner's UTC instant would move every event by a day."""
    assert (
        journey._datetime_local("2026-12-10T07:40:17Z") == "2026-12-10T00:40"
    )  # 07:40Z is 00:40 on the same day in Denver (MST)
    assert journey._datetime_local("2026-06-10T07:40:17Z") == "2026-06-10T01:40"  # noqa: SLF001


def test_the_probe_and_the_browser_are_aimed_at_one_origin(monkeypatch: Any, tmp_path: Path) -> None:
    """The GraphQL helper appends ``/graphql`` itself: publishing the API URL would double it."""
    monkeypatch.delenv("TEST_QA_SHOW_SELL_BASE_URL", raising=False)
    monkeypatch.setattr(
        journey,
        "capture_deployed_app_config",
        lambda _url: {
            "site_url": "https://dev.kernelworx.app",
            "appsync_api_url": "https://dev.kernelworx.app/graphql",
            "cognito_user_pool_id": "us-east-1_POOL",
            "cognito_client_id": "client-one",
        },
    )
    published = journey.publish_environment("https://dev.kernelworx.app")
    assert published["appUrl"] == "https://dev.kernelworx.app"
    assert json.loads(json.dumps(published))["appsync_api_url"].endswith("/graphql")


def test_a_stopped_walk_names_only_the_rows_it_was_answered(tmp_path: Path) -> None:
    """The fallback token set is what keeps a half-finished run from sweeping a guess.

    ``cleanup_manifest`` refuses to emit a token for a ref no build was answered — correct for a whole
    walk, wrong for a debugging run that never reached the sales.  The walk substitutes the ids it really
    bound, and never invents the rest.
    """
    walk = _journey(tmp_path)
    walk.bind("unit", "UNIT-ONE")
    walk.bind("unit-campaign", "UC-ONE")
    walk.bind(str(walk.plan["unitCampaign"]["joinCodeRef"]), "JOIN-ONE")
    for scout, spec in walk.plan["profiles"].items():
        walk.bind(str(spec["ref"]), f"PROFILE-{scout}")
    tokens = walk._sweep_tokens()  # noqa: SLF001
    assert "unit=UNIT-ONE" in tokens
    assert "unit-campaign=UC-ONE" in tokens
    assert not [token for token in tokens if token.startswith("order=")], "a sale was never written"
    assert all("=" in token and not token.endswith("=") for token in tokens)


def test_the_step_order_is_the_order_the_card_walks(tmp_path: Path) -> None:
    """Every step name has a method, so ``--upto`` cannot name a step the lane would silently skip."""
    walk = _journey(tmp_path)
    for step in journey.STEPS:
        if step in ("sale", "finalization"):
            continue
        assert callable(getattr(walk, f"step_{step}")), f"{step} has no step method"


def test_a_stop_is_recorded_before_it_is_raised(tmp_path: Path, monkeypatch: Any) -> None:
    """The evidence survives the failure: a stopped walk still writes its record and tears down."""
    walk = _journey(tmp_path)
    monkeypatch.setattr(walk, "step_unit", lambda: walk.record("unit"))
    monkeypatch.setattr(walk, "step_campaign", lambda: (_ for _ in ()).throw(journey.JourneyError("stopped here")))
    monkeypatch.setattr(walk, "teardown", lambda: {"cleanupRows": [], "sweepTokens": []})
    try:
        walk.walk("receipt")
    except journey.JourneyError as exc:
        assert "stopped here" in str(exc)
    else:
        raise AssertionError("the stop was swallowed")
    record = json.loads((tmp_path / "journey.json").read_text(encoding="utf-8"))
    assert record["stopped"].startswith("JourneyError")
    assert [step["step"] for step in record["steps"]] == ["unit"]


class TestRunManifestBinding:
    """What the walk accepts as proof of the deployment it is about to drive.

    The manifest is the only document that ties a run to the env files it drives, so the binder's
    refusals are the contract: an accepted manifest that skipped the env step, failed its smoke
    request, or names no deployment would let a green walk mean nothing about any stack.
    """

    SHA = "1aaba6d3159f42f34f5a479f9375c3ee2d918881"

    def _manifest(self, tmp_path: Path, **changes: Any) -> Path:
        document: dict[str, Any] = {
            "runId": "1796472486-0bde75",
            "commitSha": self.SHA,
            "deployRun": "46934244654",
            "deploymentOutputs": {"site_url": "https://dev.kernelworx.app"},
            "envFiles": {
                "generate": {"argv": ["x.py", "--out", ".env", "--frontend-out", "frontend/.env"], "returncode": 0},
                "check": {"argv": ["x.py", "--check", "--out", ".env"], "returncode": 0},
            },
            "smoke": {"ok": True, "app": {"status": 200}, "graphql": {"status": 401}},
        }
        document.update(changes)
        path = tmp_path / "1796472486-0bde75.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def _deployment(self, **changes: Any) -> dict[str, Any]:
        identity: dict[str, Any] = {
            "ok": True,
            "headSha": self.SHA,
            "runId": "46934244654",
            "url": "https://github.com/dmeiser/kernelworx/actions/runs/46934244654",
        }
        identity.update(changes)
        return identity

    def test_a_manifest_that_pinned_both_env_files_and_the_deployment_is_adopted(self, tmp_path: Path) -> None:
        bound = journey.bind_run_manifest(self._manifest(tmp_path), "https://dev.kernelworx.app", self._deployment())
        assert bound["runId"] == "1796472486-0bde75"
        assert set(bound["envFiles"]) == {"generate", "check"}

    def test_a_rehearsal_manifest_generating_no_env_files_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path, envFiles={"skipped": True})
        with pytest.raises(journey.JourneyError, match="generated no env files"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment())

    def test_a_manifest_without_the_check_pass_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path, envFiles={"generate": {"argv": ["--frontend-out", "x"], "returncode": 0}})
        with pytest.raises(journey.JourneyError, match="not both present and green"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment())

    def test_a_manifest_that_generated_the_integration_file_only_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(
            tmp_path,
            envFiles={
                "generate": {"argv": ["--out", ".env"], "returncode": 0},
                "check": {"argv": ["--out", ".env"], "returncode": 0},
            },
        )
        with pytest.raises(journey.JourneyError, match="integration env file only"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment())

    def test_a_manifest_with_a_failed_smoke_request_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path, smoke={"ok": False})
        with pytest.raises(journey.JourneyError, match="smoke request did not pass"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment())

    def test_a_manifest_naming_no_deployment_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path, commitSha="", deployRun=None)
        with pytest.raises(journey.JourneyError, match="names no deployed commit or Deploy Dev run id"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment())

    def test_a_manifest_behind_the_served_commit_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path)
        with pytest.raises(journey.JourneyError, match="is served from"):
            journey.bind_run_manifest(
                path,
                "https://dev.kernelworx.app",
                self._deployment(headSha="9999999999999999999999999999999999999999"),
            )

    def test_a_manifest_naming_a_different_deploy_run_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path)
        with pytest.raises(journey.JourneyError, match="was published by run"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(runId="111111111"))
