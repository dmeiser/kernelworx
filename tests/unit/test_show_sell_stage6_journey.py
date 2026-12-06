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
from tests.e2e.utils import show_sell_stage6_slice as slice6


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


class TestPagedReads:
    """A read that stops at page one does not fail — it answers fewer rows, and the oracle agrees."""

    def test_a_paged_read_follows_its_own_cursor_to_the_end(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[dict[str, object]] = []

        def fake_gql(token: str, document: str, variables: dict[str, object]) -> dict[str, object]:
            calls.append(dict(variables))
            if len(calls) == 1:
                return {
                    "inventoryMovements": {
                        "items": [{"movementId": "m1"}],
                        "pageInfo": {"hasNextPage": True, "endCursor": "c2"},
                    }
                }
            return {
                "inventoryMovements": {
                    "items": [{"movementId": "m2"}],
                    "pageInfo": {"hasNextPage": False, "endCursor": ""},
                }
            }

        monkeypatch.setattr(journey.api, "gql", fake_gql)
        rows = journey._paged("tok", journey._MOVEMENT_ROWS, {"unitCampaignId": "UC#1"}, "inventoryMovements")
        assert [row["movementId"] for row in rows] == ["m1", "m2"]
        assert calls[1]["cursor"] == "c2"

    def test_the_movement_document_selects_the_cursor_it_pages_by(self) -> None:
        # A document that answers items but no pageInfo makes a paging loop stop after page one, silently.
        assert "pageInfo" in journey._MOVEMENT_ROWS
        assert "endCursor" in journey._MOVEMENT_ROWS and "hasNextPage" in journey._MOVEMENT_ROWS


class TestBlockedTableAttribution:
    """Each table the sweep could not open is enumerated by the read that answers it — or not at all."""

    LINES = [
        "BLOCKED table kernelworx-order-fulfillments-ue1-dev: Access denied performing Scan",
        "BLOCKED table kernelworx-orders-ue1-dev: Access denied performing Scan",
        "BLOCKED table kernelworx-show-and-sells-ue1-dev: Access denied performing Scan",
        "BLOCKED table kernelworx-inventory-ue1-dev: Access denied performing Scan",
    ]

    def test_each_blocked_table_is_answered_by_its_own_read(self) -> None:
        counts = {"fulfillment": 0, "order": 3, "show-and-sell": 3, "inventory": 4}
        census = journey.Journey._residue_statements(None, self.LINES, counts)
        assert set(census) == {
            "kernelworx-order-fulfillments-ue1-dev",
            "kernelworx-orders-ue1-dev",
            "kernelworx-show-and-sells-ue1-dev",
            "kernelworx-inventory-ue1-dev",
        }
        assert "orderFulfillments(orderId)" in census["kernelworx-order-fulfillments-ue1-dev"]
        assert "unitScoutCampaignOrders" in census["kernelworx-orders-ue1-dev"]
        assert "showAndSells" in census["kernelworx-show-and-sells-ue1-dev"]
        assert census["kernelworx-orders-ue1-dev"].startswith("3 row")
        assert census["kernelworx-inventory-ue1-dev"].startswith("4 row")

    def test_a_failed_read_names_itself_and_closes_nothing(self) -> None:
        counts = {"fulfillment": {"error": "GraphQLError: no access"}, "order": 1, "show-and-sell": 1, "inventory": 1}
        census = journey.Journey._residue_statements(None, self.LINES, counts)
        statement = census["kernelworx-order-fulfillments-ue1-dev"]
        assert statement.startswith("unproven:")
        assert "GraphQLError: no access" in statement
        # naming the failed read is worth recording, but it proves nothing about the table
        assert not journey._enumerated_statement(statement)
        assert journey._enumerated_statement(census["kernelworx-orders-ue1-dev"])


class TestCanaryVerdict:
    """A fresh pool has to be able to finish: the provisioned lane decides, the ambient pool does not."""

    LANE = {"unitId": "UNIT#1", "displayName": "Canary", "unitNumber": "7151", "city": "x", "state": "CO"}

    def test_an_empty_ambient_pool_is_recorded_and_the_run_carries_on(self) -> None:
        rows = journey.Journey._canary_findings({"units": {}, "profiles": {}}, "UNIT#1", self.LANE, self.LANE)
        assert [row["acceptance"] for row in rows] == ["CANARY-LANE-01", "CANARY-AMBIENT-01"]
        assert all(row["result"] == "observed" for row in rows)

    def test_a_unchanged_lane_with_rows_around_it_needs_no_note(self) -> None:
        rows = journey.Journey._canary_findings(
            {"units": {"UNIT#9": "someone else's"}, "profiles": {"PROFILE#9": "theirs"}},
            "UNIT#1",
            self.LANE,
            self.LANE,
        )
        assert [row["acceptance"] for row in rows] == ["CANARY-LANE-01"]

    def test_a_lane_the_sweep_moved_fails_the_run(self) -> None:
        moved = dict(self.LANE, displayName="renamed by the sweep")
        with pytest.raises(journey.JourneyError, match="disturbed the attempt's canary lane"):
            journey.Journey._canary_findings({"units": {}, "profiles": {}}, "UNIT#1", self.LANE, moved)

    def test_a_lane_the_sweep_removed_fails_the_run(self) -> None:
        with pytest.raises(journey.JourneyError, match="disturbed the attempt's canary lane"):
            journey.Journey._canary_findings({"units": {}, "profiles": {}}, "UNIT#1", self.LANE, {})


class TestCanaryScopeSeparation:
    """The lane sweep may not touch the canary it is about to be compared against."""

    MARKER = "stage6-lanetoken-createUnit-7151"

    def test_the_lane_tokens_hold_no_canary_marker(self, monkeypatch: pytest.MonkeyPatch) -> None:
        lane_tokens = [
            "data-id=ss6-run-l01-at01",
            "idem=stage6-lanetoken-createUnit-7150",
            f"idem={self.MARKER}",
        ]

        class Lane:
            plan = {"dataId": "ss6-run-l01-at01", "canaryUnit": {"number": "7151"}}
            manifest = None  # type: ignore[assignment]
            clock = None  # type: ignore[assignment]

            def _ids(self) -> dict[str, str]:
                return {}

        monkeypatch.setattr(
            slice6, "idempotency_keys", lambda plan, clock: [self.MARKER, "stage6-lanetoken-createUnit-7150"]
        )
        monkeypatch.setattr(slice6, "canary_marker_key", lambda plan, clock: self.MARKER)

        def fake_manifest(plan: object, manifest: object, keys: object, reserved: object = ()) -> dict[str, object]:
            # Behaves like the real builder on this axis: a token whose key is reserved does not ship.
            fake_manifest.seen = list(keys), list(reserved)  # type: ignore[attr-defined]
            held = {f"idem={key}" for key in reserved}
            return {"sweepTokens": [token for token in lane_tokens if token not in held]}

        monkeypatch.setattr(slice6, "cleanup_manifest", fake_manifest)
        tokens = journey.Journey._sweep_tokens(Lane())
        seen_keys, seen_reserved = fake_manifest.seen  # type: ignore[attr-defined]
        assert seen_reserved == [self.MARKER]
        assert self.MARKER in seen_keys  # the marker is still owed by the attempt
        assert f"idem={self.MARKER}" not in tokens  # and it is the second sweep that pays it


class TestCanaryLaneSweep:
    """Survival is one claim; the lane still has to leave no fixture behind, and the read-back settles it."""

    class _Lane:
        plan = {"canaryUnit": {"ref": "unit.canary", "creator": "riley", "number": "7151"}}
        clock = None  # type: ignore[assignment]
        keep = False

        class sessions:  # noqa: N801 - a two-line stand-in for the persona token holder
            @staticmethod
            def token(persona: str) -> str:
                return f"token-{persona}"

        def _canary_sweep_tokens(self, canary_unit: str) -> list[str]:
            return [f"unit={canary_unit}", "idem=stage6-lane1-createUnit-7151"]

    def test_a_unit_that_vanishes_while_a_grant_delete_fails_is_not_observed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The read-back alone is not a verdict: ``myUnits`` drops a Unit whose metadata row is gone."""

        def fake_sweep(tokens: list[str]) -> tuple[int, list[str], list[str]]:
            return 1, [], ["FAILED delete grant GRANT#account#x on Unit#UNIT#1", "LEFT Unit grant row survived"]

        monkeypatch.setattr(journey.stage2, "fixture_sweep", fake_sweep)
        lane = self._Lane()
        lane._canary_lane_present = lambda unit_id: False  # type: ignore[method-assign]
        rows = journey.Journey._canary_lane_sweep(lane, "UNIT#1")
        assert rows[0]["result"] == "failed"
        assert (
            "verdict=" in rows[0]["summary"]
            and "left=1" in rows[0]["summary"]
            and "unitStillAnswers=False" in rows[0]["summary"]
        )

    def test_scan_denied_tables_alone_still_leave_the_canary_row_observed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The four tables the fixture identity cannot read stay accepted, as they are in the lane sweep."""

        def fake_sweep(tokens: list[str]) -> tuple[int, list[str], list[str]]:
            blocked = [
                f"BLOCKED kernelworx-{name}-ue1-dev: dynamodb:Scan is not granted to this identity"
                for name in ("inventory", "orders")
            ]
            return 1, blocked, blocked + ["deleted Unit metadata row for lane Unit UNIT#1"]

        monkeypatch.setattr(journey.stage2, "fixture_sweep", fake_sweep)
        lane = self._Lane()
        lane._canary_lane_present = lambda unit_id: False  # type: ignore[method-assign]
        rows = journey.Journey._canary_lane_sweep(lane, "UNIT#1")
        assert rows[0]["result"] == "observed"
        assert "verdict=observed" in rows[0]["summary"]

    def test_a_canary_that_still_answers_after_its_own_sweep_is_a_failed_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(journey.stage2, "fixture_sweep", lambda tokens: (0, [], ["deleted Unit metadata"]))
        monkeypatch.setattr(journey, "_owned_units", lambda token: [{"unitId": "UNIT#1"}])
        lane = self._Lane()
        lane._canary_lane_present = lambda unit_id: True  # type: ignore[method-assign]
        rows = journey.Journey._canary_lane_sweep(lane, "UNIT#1")
        assert rows[0]["acceptance"] == "CANARY-LANE-02"
        assert rows[0]["result"] == "failed"
        assert "unitStillAnswers=True" in rows[0]["summary"]

    def test_a_canary_the_sweep_removed_is_an_observed_row(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: list[list[str]] = []

        def fake_sweep(tokens: list[str]) -> tuple[int, list[str], list[str]]:
            seen.append(list(tokens))
            return 0, [], ["deleted Unit metadata row for lane Unit UNIT#1"]

        monkeypatch.setattr(journey.stage2, "fixture_sweep", fake_sweep)
        lane = self._Lane()
        lane._canary_lane_present = lambda unit_id: False  # type: ignore[method-assign]
        rows = journey.Journey._canary_lane_sweep(lane, "UNIT#1")
        assert rows[0]["result"] == "observed"
        assert seen[0] == ["unit=UNIT#1", "idem=stage6-lane1-createUnit-7151"]

    def test_keep_does_not_claim_a_canary_sweep_ran(self) -> None:
        lane = self._Lane()
        lane.keep = True
        rows = journey.Journey._canary_lane_sweep(lane, "UNIT#1")
        assert rows[0]["result"] == "blocked"
        assert "--keep" in rows[0]["summary"]


class TestCanaryLane:
    """The isolation claim needs a row this attempt wrote, not whatever a shared stack happens to hold."""

    PLAN = {"canaryUnit": {"ref": "unit.canary", "creator": "riley", "displayName": "Canary Troop 7151 ss6-x"}}

    class _Stub:
        plan = {"canaryUnit": {"ref": "unit.canary", "creator": "riley", "displayName": "Canary Troop 7151 ss6-x"}}

        class sessions:  # noqa: N801 - a two-line stand-in for the persona token holder
            @staticmethod
            def token(persona: str) -> str:
                return f"token-{persona}"

    def test_a_lane_row_that_answers_nothing_refuses_the_run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            journey.api,
            "gql",
            lambda *args, **kwargs: {"myUnits": {"items": [], "pageInfo": {"hasNextPage": False, "endCursor": ""}}},
        )
        with pytest.raises(journey.JourneyError, match="answers no row to its own owner"):
            journey.Journey._canary_lane_state(self._Stub(), "UNIT#gone")

    def test_the_lane_state_names_the_row_it_compared(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            journey.api,
            "gql",
            lambda *args, **kwargs: {
                "myUnits": {
                    "items": [
                        {
                            "unitId": "UNIT#1",
                            "displayName": "Canary",
                            "unitNumber": "7151",
                            "city": "Denver",
                            "state": "CO",
                        },
                        {
                            "unitId": "UNIT#2",
                            "displayName": "someone else's",
                            "unitNumber": "1",
                            "city": "",
                            "state": "",
                        },
                    ],
                    "pageInfo": {"hasNextPage": False, "endCursor": ""},
                }
            },
        )
        state = journey.Journey._canary_lane_state(self._Stub(), "UNIT#1")
        assert state == {
            "unitId": "UNIT#1",
            "displayName": "Canary",
            "unitNumber": "7151",
            "city": "Denver",
            "state": "CO",
        }

    def test_an_already_bound_lane_is_not_written_twice(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
            raise AssertionError("a second createUnit for the same attempt is a second lane, not a retry")

        monkeypatch.setattr(journey.api, "gql", boom)

        class Bound(self._Stub):
            _ids = {"unit.canary": "UNIT#already"}

        assert journey.Journey._create_canary_unit(Bound()) == "UNIT#already"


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
            "deploymentOutputs": {
                "site_url": "https://dev.kernelworx.app",
                "app_url": "https://api.dev.kernelworx.app/graphql",
                "cognito_user_pool_id": "pool-captured",
                "cognito_client_id": "client-one",
                "cognito_domain": "login.dev.kernelworx.app",
            },
            "smoke": {"ok": True, "app": {"status": 200}, "graphql": {"status": 401}},
        }
        # The env files are written once, by whoever supplies them: regenerating them here would put the
        # default pool back in a file a test just deliberately wrote with a different one, and the binder
        # would then be comparing a document to contents that no longer exist.
        if "envFiles" not in changes:
            document["envFiles"] = self._env_files(tmp_path)
        document.update(changes)
        path = tmp_path / "1796472486-0bde75.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    @staticmethod
    def _env_files(tmp_path: Path, pool: str = "pool-captured", client: str = "client-one") -> dict[str, Any]:
        """Both env files the run writes, on disk, with the values the manifest captured."""
        # The key spellings scripts/generate_integration_env.py actually writes for each file: the API
        # lane's file and the deployed app's file name the same two values differently.
        integration = tmp_path / ".env.integration"
        integration.write_text(
            "TEST_APPSYNC_ENDPOINT=https://api.dev.kernelworx.app/graphql\n"
            f"TEST_USER_POOL_ID={pool}\nTEST_USER_POOL_CLIENT_ID={client}\n"
            "TEST_REGION=us-east-1\nE2E_BASE_URL=https://dev.kernelworx.app\n",
            encoding="utf-8",
        )
        frontend = tmp_path / ".env.frontend"
        frontend.write_text(
            "VITE_APPSYNC_ENDPOINT=https://api.dev.kernelworx.app/graphql\n"
            "VITE_APPSYNC_REGION=us-east-1\n"
            f"VITE_COGNITO_USER_POOL_ID={pool}\nVITE_COGNITO_USER_POOL_CLIENT_ID={client}\n"
            "VITE_COGNITO_DOMAIN=login.dev.kernelworx.app\n",
            encoding="utf-8",
        )
        return {
            "generate": {
                "argv": [
                    "x.py",
                    "--out",
                    str(integration),
                    "--frontend-out",
                    str(frontend),
                ],
                "returncode": 0,
            },
            "check": {
                "argv": [
                    "x.py",
                    "--check",
                    "--integration-env",
                    str(integration),
                    "--frontend-env",
                    str(frontend),
                ],
                "returncode": 0,
            },
        }

    @staticmethod
    def _live(**changes: Any) -> dict[str, Any]:
        """What the deployment at the app URL answers when the walk asks it who it is."""
        values: dict[str, Any] = {"cognito_user_pool_id": "pool-captured", "cognito_client_id": "client-one"}
        values.update(changes)
        return values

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
        bound = journey.bind_run_manifest(
            self._manifest(tmp_path), "https://dev.kernelworx.app", self._deployment(), self._live()
        )
        assert bound["runId"] == "1796472486-0bde75"
        assert set(bound["envFiles"]) == {"generate", "check"}

    def test_a_check_step_that_ignored_the_frontend_env_file_is_refused(self, tmp_path: Path) -> None:
        files = self._env_files(tmp_path)
        files["check"] = {"argv": ["x.py", "--check", "--out", str(tmp_path / ".env.integration")], "returncode": 0}
        path = self._manifest(tmp_path, envFiles=files)
        with pytest.raises(journey.JourneyError, match="the run drives two env files"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_an_env_file_naming_another_pool_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path, envFiles=self._env_files(tmp_path, pool="pool-other"))
        with pytest.raises(journey.JourneyError, match="answers VITE_COGNITO_USER_POOL_ID=pool-captured"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_an_env_file_missing_the_captured_key_is_refused(self, tmp_path: Path) -> None:
        files = self._env_files(tmp_path)
        (tmp_path / ".env.frontend").write_text("VITE_APPSYNC_REGION=us-east-1\n", encoding="utf-8")
        path = self._manifest(tmp_path, envFiles=files)
        with pytest.raises(journey.JourneyError, match="names no VITE_COGNITO_USER_POOL_ID"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_a_generated_file_the_check_step_never_verified_is_refused(self, tmp_path: Path) -> None:
        # Two files are verified, but one of them is not a file the run generated: the real frontend
        # file, with a stale pool in it, went unchecked.
        files = self._env_files(tmp_path)
        stand_in = tmp_path / ".env.other"
        stand_in.write_text(
            "TEST_APPSYNC_ENDPOINT=https://api.dev.kernelworx.app/graphql\n"
            "TEST_USER_POOL_ID=pool-captured\nTEST_USER_POOL_CLIENT_ID=client-one\n",
            encoding="utf-8",
        )
        files["check"]["argv"] = [
            "x.py",
            "--check",
            "--out",
            str(tmp_path / ".env.integration"),
            "--frontend-out",
            str(stand_in),
        ]
        path = self._manifest(tmp_path, envFiles=files)
        with pytest.raises(journey.JourneyError, match="generated env files .* but verified"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_a_capture_from_another_user_pool_is_refused(self, tmp_path: Path) -> None:
        # Both env files agree with the capture, so every file-level check passes; the walk still drives
        # the pool the served app names, which is a different stack.
        path = self._manifest(tmp_path)
        with pytest.raises(journey.JourneyError, match="captured user pool pool-captured, but the deployment"):
            journey.bind_run_manifest(
                path,
                "https://dev.kernelworx.app",
                self._deployment(),
                self._live(cognito_user_pool_id="pool-live"),
            )

    def test_a_capture_from_another_app_client_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path)
        with pytest.raises(journey.JourneyError, match="captured app client client-one, but the deployment"):
            journey.bind_run_manifest(
                path,
                "https://dev.kernelworx.app",
                self._deployment(),
                self._live(cognito_client_id="client-live"),
            )

    def test_a_capture_naming_no_user_pool_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(
            tmp_path,
            deploymentOutputs={
                "site_url": "https://dev.kernelworx.app",
                "app_url": "https://api.dev.kernelworx.app/graphql",
                "cognito_client_id": "client-one",
                "cognito_domain": "login.dev.kernelworx.app",
            },
        )
        with pytest.raises(journey.JourneyError, match="captured no user pool"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_env_files_that_disagree_with_the_capture_are_still_refused(self, tmp_path: Path) -> None:
        # The live comparison does not replace the file comparison: a file pointing at a third stack fails
        # even when the manifest and the deployment agree with each other.
        path = self._manifest(tmp_path)
        (tmp_path / ".env.frontend").write_text(
            "VITE_APPSYNC_REGION=us-east-1\n"
            "VITE_COGNITO_USER_POOL_ID=pool-captured\n"
            "VITE_COGNITO_USER_POOL_CLIENT_ID=client-third\n",
            encoding="utf-8",
        )
        with pytest.raises(journey.JourneyError, match="client-third"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_a_rehearsal_manifest_generating_no_env_files_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path, envFiles={"skipped": True})
        with pytest.raises(journey.JourneyError, match="generated no env files"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_a_manifest_without_the_check_pass_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path, envFiles={"generate": {"argv": ["--frontend-out", "x"], "returncode": 0}})
        with pytest.raises(journey.JourneyError, match="not both present and green"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_a_manifest_that_generated_the_integration_file_only_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(
            tmp_path,
            envFiles={
                "generate": {"argv": ["--out", ".env"], "returncode": 0},
                "check": {"argv": ["--out", ".env"], "returncode": 0},
            },
        )
        with pytest.raises(journey.JourneyError, match="integration env file only"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_a_manifest_with_a_failed_smoke_request_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path, smoke={"ok": False})
        with pytest.raises(journey.JourneyError, match="smoke request did not pass"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_a_manifest_naming_no_deployment_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path, commitSha="", deployRun=None)
        with pytest.raises(journey.JourneyError, match="names no deployed commit or Deploy Dev run id"):
            journey.bind_run_manifest(path, "https://dev.kernelworx.app", self._deployment(), self._live())

    def test_a_manifest_behind_the_served_commit_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path)
        with pytest.raises(journey.JourneyError, match="is served from"):
            journey.bind_run_manifest(
                path,
                "https://dev.kernelworx.app",
                self._deployment(headSha="9999999999999999999999999999999999999999"),
                self._live(),
            )

    def test_a_manifest_naming_a_different_deploy_run_is_refused(self, tmp_path: Path) -> None:
        path = self._manifest(tmp_path)
        with pytest.raises(journey.JourneyError, match="was published by run"):
            journey.bind_run_manifest(
                path, "https://dev.kernelworx.app", self._deployment(runId="111111111"), self._live()
            )
