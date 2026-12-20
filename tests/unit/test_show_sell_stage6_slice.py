from __future__ import annotations

import importlib.util
import pathlib
import re
import uuid as uuid_mod
from datetime import datetime, timezone

import pytest

from tests.e2e.utils import show_sell_stage3_support as stage3
from tests.e2e.utils import show_sell_stage6_slice as slice_mod

RUN_ID = "1796273400-bcc591"


def clock(attempt: str = "at1a2b", scenario: str = "SS-SM-08", lane: str = "L01") -> stage3.ScenarioClock:
    return stage3.ScenarioClock.from_run_id(RUN_ID, scenario, lane, attempt)


@pytest.fixture
def plan() -> dict[str, object]:
    return slice_mod.slice_plan(clock())


class TestPlanShape:
    def test_the_plan_declares_every_entity_the_leaf_names(self, plan: dict[str, object]) -> None:
        for section in (
            "unit",
            "outsiderUnit",
            "grants",
            "unitCampaign",
            "catalog",
            "paymentMethods",
            "profiles",
            "campaigns",
            "receipts",
            "custody",
            "events",
            "allocations",
            "signups",
            "sales",
            "finalizationStates",
        ):
            assert section in plan, f"the plan declares no {section}"

    def test_the_unit_and_the_outsider_unit_are_two_different_units(self, plan: dict[str, object]) -> None:
        unit, outsider = plan["unit"], plan["outsiderUnit"]
        assert (unit["type"], unit["number"]) == ("Pack", "3149")
        assert (outsider["type"], outsider["number"]) == ("Troop", "7150")
        assert unit["ref"] != outsider["ref"]
        assert unit["creator"] == "alex" and outsider["creator"] == "riley"

    def test_morgan_holds_no_unit_grant_and_casey_arrives_through_an_invite(self, plan: dict[str, object]) -> None:
        personas = plan["personas"]
        assert personas["morgan"]["unitGrant"] is False
        assert personas["casey"]["arrivesBy"] == "invite-redemption"
        assert personas["casey"]["role"] == personas["alex"]["role"] == "unit-admin"

    def test_four_scouts_join_the_unit_campaign_and_emery_never_does(self, plan: dict[str, object]) -> None:
        profiles, campaigns = plan["profiles"], plan["campaigns"]
        assert len(profiles) == 5 and len(campaigns) == 4
        joined = [ref for ref, entry in profiles.items() if entry["joined"]]
        assert sorted(joined) == sorted(campaigns)
        assert profiles["emery"]["campaignRef"] is None
        assert all(entry["owner"] == "morgan" for entry in profiles.values())

    def test_the_product_prices_are_the_plan_cents_not_floats(self, plan: dict[str, object]) -> None:
        prices = {name: entry["priceCents"] for name, entry in plan["catalog"]["products"].items()}
        assert prices == {"caramel": 3000, "butter": 2000, "chocolate": 3000, "toffee": 1000}
        assert all(isinstance(price, int) for price in prices.values())
        assert prices["caramel"] * 2 == 6000

    def test_the_events_are_clock_offsets_and_the_four_box_pair_shares_a_product(self, plan: dict[str, object]) -> None:
        c, events = clock(), plan["events"]
        assert events["morning"]["start"] == c.iso(minutes=9)
        assert events["morning"]["end"] == c.iso(minutes=15)
        assert events["afternoon"]["start"] == c.iso(minutes=25)
        assert events["afternoon"]["end"] == c.iso(minutes=33)
        assert events["morning"]["end"] < events["afternoon"]["end"]
        assert plan["receipts"]["lines"][0]["quantity"] == 4
        assert sum(row["quantity"] for row in plan["allocations"] if row["product"] == "caramel") == 6
        assert events["morning"]["end"] <= events["afternoon"]["start"]
        allocated = {(row["product"], row["event"]) for row in plan["allocations"]}
        assert ("caramel", "morning") in allocated and ("caramel", "afternoon") in allocated
        sold = {(str(row["product"]), str(row["event"])) for row in plan["sales"]}
        assert sold <= allocated, f"sales with no allocation on their event: {sold - allocated}"
        worked = {str(row["event"]) for row in plan["signups"]}
        finalized = {str(row["event"]) for row in plan["finalizationStates"]}
        assert finalized <= worked, f"events finalized with nobody to split to: {finalized - worked}"
        slotted = {str(row["event"]) for row in plan["slots"]}
        assert worked <= slotted, f"signups on events with no slot: {worked - slotted}"

    def test_every_expected_share_goes_to_a_scout_who_worked_that_event(self, plan: dict[str, object]) -> None:
        worked = {(str(row["event"]), str(row["profile"])) for row in plan["signups"]}
        for row in plan["expectedShares"]:
            for profile in dict(row["shares"]):
                assert (str(row["event"]), str(profile)) in worked, (
                    f"{row['event']} v{row['version']} credits {profile}, who never took a slot there"
                )

    def test_the_council_needs_figures_are_four_eight_then_four_eight_then_three_seven(
        self, plan: dict[str, object]
    ) -> None:
        rows = list(plan["councilNeeds"])
        assert [(int(r["physical"]), int(r["afterAssignments"])) for r in rows] == [(4, 8), (4, 8), (3, 7)]
        for row in rows:
            figures = slice_mod.council_needs(
                demand_qty=int(row["demand"]),
                sellable_kernel_qty=int(row["sellable"]),
                unassigned_kernel_qty=int(row["unassigned"]),
            )
            assert figures == {"physical": int(row["physical"]), "afterAssignments": int(row["afterAssignments"])}
        assert plan["events"]["afternoon"].get("weOweEnabled") is True
        owed = [sale for sale in plan["sales"] if int(sale.get("weOwe", 0)) > 0]
        assert [int(sale["weOwe"]) for sale in owed] == [10]
        assert [str(f["source"]) for f in plan["weOweFulfillments"]] == ["KERNEL_STOCK", "EXTERNAL_COUNCIL"]

    def test_the_owed_product_is_held_partly_in_scout_custody(self, plan: dict[str, object]) -> None:
        owed = {str(sale["product"]) for sale in plan["sales"] if int(sale.get("weOwe", 0)) > 0}
        assert owed, "the slice declares no owed sale"
        held = {str(entry["product"]) for entry in plan["custody"]}
        assert owed & held, f"no custody of the owed product {owed}: the RPT-09 claim cannot fail"
        for product in owed & held:
            received = next(int(row["quantity"]) for row in plan["receipts"]["lines"] if str(row["product"]) == product)
            with_scout = sum(int(e["quantity"]) for e in plan["custody"] if str(e["product"]) == product)
            assigned = sum(int(e["quantity"]) for e in plan["allocations"] if str(e["product"]) == product)
            first = plan["councilNeeds"][0]
            assert received - with_scout == int(first["sellable"]), (
                "the sellable figure must be the shelf minus custody"
            )
            assert received - with_scout - assigned == int(first["unassigned"]), "unassigned is what no event holds"

    def test_on_order_and_custody_never_reduce_a_council_need(self) -> None:
        base = slice_mod.council_needs(demand_qty=10, sellable_kernel_qty=6, unassigned_kernel_qty=2)
        assert base == {"physical": 4, "afterAssignments": 8}
        for with_scout in (0, 7, 100):
            for on_order in (0, 5, 999):
                assert (
                    slice_mod.council_needs(
                        demand_qty=10,
                        sellable_kernel_qty=6,
                        unassigned_kernel_qty=2,
                        with_scout_qty=with_scout,
                        council_on_order_qty=on_order,
                    )
                    == base
                )
        assert slice_mod.council_needs(demand_qty=3, sellable_kernel_qty=6, unassigned_kernel_qty=9) == {
            "physical": 0,
            "afterAssignments": 0,
        }

    def test_the_three_pools_are_the_money_the_cent_oracles_read(self, plan: dict[str, object]) -> None:
        prices = {name: entry["priceCents"] for name, entry in plan["catalog"]["products"].items()}
        pools: dict[str, int] = {}
        for sale in plan["sales"]:
            taken = int(sale["quantity"]) + int(sale.get("weOwe", 0))
            pools[str(sale["event"])] = pools.get(str(sale["event"]), 0) + prices[str(sale["product"])] * taken
        assert pools == {"morning": 6000, "cents": 10000, "afternoon": 40000}
        morning_minutes = {str(s["profile"]): int(s["minutes"]) for s in plan["signups"] if s["event"] == "morning"}
        assert morning_minutes == {"avery": 5, "blake": 3}

    def test_the_odd_cent_is_answered_twice_and_moves_between_the_approvals(self, plan: dict[str, object]) -> None:
        shares = {
            (str(row["event"]), int(row["version"])): {k: int(v) for k, v in row["shares"].items()}
            for row in plan["expectedShares"]
        }
        prices = {name: entry["priceCents"] for name, entry in plan["catalog"]["products"].items()}
        pools: dict[str, int] = {}
        for sale in plan["sales"]:
            taken = int(sale["quantity"]) + int(sale.get("weOwe", 0))
            pools[str(sale["event"])] = pools.get(str(sale["event"]), 0) + prices[str(sale["product"])] * taken
        for (event, _version), row in shares.items():
            assert sum(row.values()) == pools[event], f"{event} v{_version}: shares must add to the pool"
        first, second = shares[("cents", 1)], shares[("cents", 2)]
        assert sorted(first) == sorted(second) == ["avery", "blake", "charlie"]
        assert sorted(first.values()) == sorted(second.values()) == [3333, 3333, 3334]
        assert [p for p, v in first.items() if v == 3334] == [str(plan["rounding"][0]["profile"])]
        assert [p for p, v in second.items() if v == 3334] == [str(plan["rounding"][1]["profile"])]
        assert str(plan["rounding"][0]["profile"]) != str(plan["rounding"][1]["profile"])

    def test_three_events_run_one_after_another_and_every_sold_product_is_assigned(
        self, plan: dict[str, object]
    ) -> None:
        events = plan["events"]
        assert set(events) == {"morning", "cents", "afternoon"}
        ordered = sorted(events.values(), key=lambda e: str(e["start"]))
        for earlier, later in zip(ordered, ordered[1:], strict=False):
            assert str(earlier["end"]) <= str(later["start"]), "overlapping windows turn ALLOC-04 into a refusal"
        allocated = {(str(row["product"]), str(row["event"])): int(row["quantity"]) for row in plan["allocations"]}
        sold: dict[tuple[str, str], int] = {}
        for sale in plan["sales"]:
            key = (str(sale["product"]), str(sale["event"]))
            sold[key] = sold.get(key, 0) + int(sale["quantity"])
        for key, quantity in sold.items():
            assert key in allocated and allocated[key] >= quantity, f"{key}: the desk refuses a line with no allocation"
        receipts = {str(row["product"]): int(row["quantity"]) for row in plan["receipts"]["lines"]}
        assigned: dict[str, int] = {}
        for (product, _event), quantity in allocated.items():
            assigned[product] = assigned.get(product, 0) + quantity
        assert receipts["caramel"] == 4 and assigned["caramel"] == 6, "the four-box pair is the point of the caramel"

    def test_finalization_states_include_the_reopen_the_golden_path_walks(self, plan: dict[str, object]) -> None:
        states = {row["event"]: row["sequence"] for row in plan["finalizationStates"]}
        assert states["cents"] == ["FINALIZED", "REOPENED", "FINALIZED"]
        assert states["morning"] == ["FINALIZED"] and states["afternoon"] == ["FINALIZED"]
        assert {str(row["event"]) for row in plan["corrections"]} == {"cents"}


def _qa_fixture():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("qa_fixture", pathlib.Path("scripts") / "qa_fixture.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_canary_marker_key_is_the_key_the_cleanup_manifest_lists() -> None:
    made = clock()
    built = slice_mod.slice_plan(made)
    marker = slice_mod.canary_marker_key(built, made)
    assert marker in slice_mod.idempotency_keys(built, made)
    assert marker == f"stage6-{made.token}-createUnit-{built['canaryUnit']['number']}"


def test_a_reserved_marker_leaves_the_lane_tokens_but_stays_in_the_keys_it_owes() -> None:
    made = clock()
    built = slice_mod.slice_plan(made)
    keys = list(slice_mod.idempotency_keys(built, made))
    marker = slice_mod.canary_marker_key(built, made)
    answered = _answered_ids()
    lane = slice_mod.cleanup_manifest(built, answered, keys)
    reserved = slice_mod.cleanup_manifest(built, answered, keys, [marker])
    assert f"idem={marker}" in lane["sweepTokens"]
    assert f"idem={marker}" not in reserved["sweepTokens"]
    assert marker in keys
    assert lane["sweepTokens"] != reserved["sweepTokens"]


def _answered_ids() -> slice_mod.IdVersionManifest:
    made = clock()
    built = slice_mod.slice_plan(made)
    answered = slice_mod.IdVersionManifest()
    for ref in slice_mod._plan_refs(built):
        answered.record(str(ref["ref"]), entity_id=str(uuid_mod.uuid4()), version=1)
    return answered


def test_the_canary_sweep_tokens_pass_the_sweeper_own_shape_check() -> None:
    made = clock()
    built = slice_mod.slice_plan(made)
    unit = str(uuid_mod.uuid4())
    tokens = [f"unit={unit}", f"idem={slice_mod.canary_marker_key(built, made)}"]
    parsed, problems = _qa_fixture().parse_lane_tokens(tokens)
    assert problems == []
    assert parsed["unit"] == {unit}
    assert parsed["idem"] == {slice_mod.canary_marker_key(built, made)}


class TestAttemptUniqueness:
    def _names(self, plan: dict[str, object]) -> set[str]:
        return slice_mod._names(plan)

    def test_every_display_name_carries_the_data_id(self, plan: dict[str, object]) -> None:
        data_id = str(plan["dataId"])
        assert all(data_id in name for name in self._names(plan))
        assert data_id in plan["unit"]["city"]

    def test_no_name_is_a_bare_literal_the_plan_could_have_hardcoded(self, plan: dict[str, object]) -> None:
        assert len(self._names(plan)) == len(set(self._names(plan)))
        for name in self._names(plan):
            assert name.endswith(plan["dataId"]), f"{name!r} does not end at its DATA_ID"

    def test_a_retry_gets_its_own_names_token_and_markers(self) -> None:
        first, second = slice_mod.slice_plan(clock("at1111")), slice_mod.slice_plan(clock("at2222"))
        assert first["dataId"] != second["dataId"]
        assert first["lane"] != second["lane"]
        assert not self._names(first) & self._names(second)
        keys_one = slice_mod.idempotency_keys(first, clock("at1111"))
        keys_two = slice_mod.idempotency_keys(second, clock("at2222"))
        assert not set(keys_one) & set(keys_two)
        slice_mod.assert_slices_are_independent(first, second)

    def test_two_scenarios_of_one_run_and_lane_are_still_independent(self) -> None:
        first = slice_mod.slice_plan(clock(scenario="SS-SM-05"))
        second = slice_mod.slice_plan(clock(scenario="SS-SM-10"))
        slice_mod.assert_slices_are_independent(first, second)

    def test_the_same_slice_twice_is_not_independent(self) -> None:
        with pytest.raises(slice_mod.SliceError, match="lane token"):
            slice_mod.assert_slices_are_independent(slice_mod.slice_plan(clock()), slice_mod.slice_plan(clock()))

    def test_a_shared_name_is_reported_by_name(self) -> None:
        first, second = slice_mod.slice_plan(clock("at1111")), slice_mod.slice_plan(clock("at2222"))
        second["unit"]["displayName"] = first["unit"]["displayName"]
        with pytest.raises(slice_mod.SliceError, match="share a mutable name"):
            slice_mod.assert_slices_are_independent(first, second)


class TestIdempotencyKeys:
    def test_every_write_the_slice_sends_has_one_key_and_they_are_unique(self, plan: dict[str, object]) -> None:
        keys = slice_mod.idempotency_keys(plan, clock())
        assert len(keys) == len(set(keys))
        assert all(key.startswith(f"stage6-{clock().token}-") for key in keys)
        for op in (
            "createUnit",
            "createInvite",
            "createUnitCampaign",
            "createCatalog",
            "createProfile",
            "joinCampaign",
            "receipt",
            "custody",
            "createPaymentMethod",
            "createEvent",
            "assignInventory",
            "signup",
            "sale",
            "finalization",
            "setWeOweReservation",
            "fulfillWeOwe",
        ):
            assert any(f"-{op}" in key for key in keys), f"no key for {op}"

    def test_the_stage6_prefix_is_not_the_stage3_one(self, plan: dict[str, object]) -> None:
        keys = slice_mod.idempotency_keys(plan, clock())
        assert all(not key.startswith("stage3-") for key in keys)

    def test_the_two_finalizations_of_a_reopened_event_are_two_different_markers(self, plan: dict[str, object]) -> None:
        keys = slice_mod.idempotency_keys(plan, clock())
        finals = [key for key in keys if "finalization" in key]
        assert len(finals) == len(plan["finalizationStates"])


class TestIdVersionManifest:
    def test_a_ref_answers_one_row_and_its_version_is_recorded(self) -> None:
        manifest = slice_mod.IdVersionManifest()
        manifest.record("unit", entity_id="UNIT#1", version=1)
        manifest.record("unit", entity_id="UNIT#1", version=2, inviteCode="JOINCODE12345678")
        assert manifest.as_dict()["unit"] == {"id": "UNIT#1", "version": 2, "inviteCode": "JOINCODE12345678"}
        assert manifest.bound("unit") == "UNIT#1"

    def test_a_second_different_id_for_one_ref_is_drift_not_an_update(self) -> None:
        manifest = slice_mod.IdVersionManifest()
        manifest.record("event.morning", entity_id="SES#1")
        with pytest.raises(slice_mod.SliceError, match="one ref, one row"):
            manifest.record("event.morning", entity_id="SES#2")

    def test_an_unbound_ref_says_so_instead_of_answering_empty(self) -> None:
        manifest = slice_mod.IdVersionManifest()
        with pytest.raises(slice_mod.SliceError, match="no bound id"):
            manifest.bound("catalog")

    def test_a_write_with_no_id_or_no_ref_is_refused(self) -> None:
        manifest = slice_mod.IdVersionManifest()
        with pytest.raises(slice_mod.SliceError, match="needs both"):
            manifest.record("catalog", entity_id="")

    def test_the_manifest_names_what_the_build_has_not_answered_yet(self, plan: dict[str, object]) -> None:
        manifest = slice_mod.IdVersionManifest()
        manifest.record("unit", entity_id="UNIT#1")
        unbound = manifest.unbound_refs(plan)
        assert "unit" not in unbound
        assert "catalog" in unbound and "grant.casey" in unbound
        assert all(
            ref.startswith(("catalog", "event", "grant", "join", "payment", "profile", "campaign", "unit"))
            for ref in unbound
        )


class TestCleanupManifest:
    def bind(self, plan: dict[str, object]) -> slice_mod.IdVersionManifest:
        manifest = slice_mod.IdVersionManifest()
        manifest.record("unit", entity_id="UNIT#1")
        manifest.record("unit.outsider", entity_id="UNIT#2")
        manifest.record("unit-campaign", entity_id="UC#1")
        manifest.record(plan["unitCampaign"]["joinCodeRef"], entity_id="JOINCODE12345678")
        for ref, entry in plan["profiles"].items():
            manifest.record(entry["ref"], entity_id=f"PROFILE#{ref}")
        for ref, entry in plan["campaigns"].items():
            manifest.record(entry["ref"], entity_id=f"CAMPAIGN#{ref}")
        for name, spec in plan["events"].items():
            manifest.record(str(spec["ref"]), entity_id=f"EVENT#{name}")
        for sale in plan["sales"]:
            manifest.record(f"sale.{sale['event']}.{sale['buyer']}", entity_id=f"ORDER#{sale['event']}-{sale['buyer']}")
        return manifest

    def test_the_product_teardown_runs_in_the_order_the_rules_require(self, plan: dict[str, object]) -> None:
        steps = [step["action"] for step in slice_mod.cleanup_manifest(plan, self.bind(plan), [])["productSteps"]]
        order = ["cancelSignup", "deleteSlot", "cancelShowAndSell", "removeUnitCampaignMembership", "revokeUnitGrant"]
        product_steps = [step for step in steps if step != "fixtureSweep"]
        assert product_steps == sorted(product_steps, key=order.index)
        assert steps[-1] == "fixtureSweep"
        assert steps.count("cancelSignup") == len(plan["signups"])
        assert steps.count("cancelShowAndSell") == len(plan["events"])

    def test_the_sweep_tokens_are_the_typed_kinds_the_sweeper_reads(self, plan: dict[str, object]) -> None:
        tokens = slice_mod.cleanup_manifest(plan, self.bind(plan), ["stage6-x-sale-nora"])["sweepTokens"]
        kinds = sorted({token.split("=", 1)[0] for token in tokens})
        assert kinds == [
            "campaign",
            "data-id",
            "idem",
            "join-code",
            "profile",
            "show-and-sell",
            "unit",
            "unit-campaign",
        ]
        assert f"data-id={plan['dataId']}" in tokens
        assert "unit=1" in tokens and "unit=2" in tokens
        assert "profile=emery" in tokens, "the unjoined Scout still owes its profile to the sweep"

    def test_the_data_id_is_a_token_the_sweeper_accepts(self, plan: dict[str, object]) -> None:
        assert re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+", str(plan["dataId"])), plan["dataId"]

    def test_the_sweep_tokens_are_the_ones_the_sweeper_accepts(self, plan: dict[str, object]) -> None:
        script = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "qa_fixture.py"
        spec = importlib.util.spec_from_file_location("qa_fixture_tokens", script)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        manifest = self._bind_uuids(plan)
        tokens = list(slice_mod.cleanup_manifest(plan, manifest, [])["sweepTokens"])
        grouped, problems = module.parse_lane_tokens(tokens)
        assert not problems, f"the sweeper would refuse this run's cleanup: {problems}"
        assert sum(len(values) for values in grouped.values()) == len(set(tokens))
        assert any(token.startswith("show-and-sell=") for token in tokens)
        assert not any(token.startswith("order=") for token in tokens)

    def _bind_uuids(self, plan: dict[str, object]) -> slice_mod.IdVersionManifest:
        manifest = slice_mod.IdVersionManifest()

        def fresh() -> str:
            return str(uuid_mod.uuid4())

        manifest.record("unit", entity_id=f"UNIT#{fresh()}")
        manifest.record("unit.outsider", entity_id=f"UNIT#{fresh()}")
        manifest.record("unit-campaign", entity_id=f"CAMPAIGN#{fresh()}")
        manifest.record(str(plan["unitCampaign"]["joinCodeRef"]), entity_id="ABCD1234EFGH5678")
        for entry in plan["profiles"].values():
            manifest.record(str(entry["ref"]), entity_id=f"PROFILE#{fresh()}")
        for entry in plan["campaigns"].values():
            manifest.record(str(entry["ref"]), entity_id=f"CAMPAIGN#{fresh()}")
        for spec in plan["events"].values():
            manifest.record(str(spec["ref"]), entity_id=f"EVENT#{fresh()}")
        return manifest

    def test_a_token_for_a_row_the_build_never_identified_raises(self, plan: dict[str, object]) -> None:
        manifest = self._without_join_code(plan)
        with pytest.raises(slice_mod.SliceError, match="join-code.unit-campaign"):
            slice_mod.cleanup_manifest(plan, manifest, [])

    def _without_join_code(self, plan: dict[str, object]) -> slice_mod.IdVersionManifest:
        manifest = self.bind(plan)
        del manifest._entries[plan["unitCampaign"]["joinCodeRef"]]
        return manifest

    def test_the_idempotency_markers_the_lane_sent_are_all_in_the_manifest(self, plan: dict[str, object]) -> None:
        keys = slice_mod.idempotency_keys(plan, clock())
        tokens = slice_mod.cleanup_manifest(plan, self.bind(plan), keys)["sweepTokens"]
        assert [token for token in tokens if token.startswith("idem=")] == [f"idem={key}" for key in keys]

    def test_every_named_row_is_the_data_id_of_this_attempt(self, plan: dict[str, object]) -> None:
        other = slice_mod.slice_plan(clock("at2222"))
        tokens = slice_mod.cleanup_manifest(other, self.bind(other), [])["sweepTokens"]
        assert any(other["dataId"] in token for token in tokens)
        assert not any(plan["dataId"] in token for token in tokens)


class TestNoClockLiterals:
    def test_the_plan_carries_no_naive_time_and_no_hardcoded_date(self, plan: dict[str, object]) -> None:
        for entry in plan["events"].values():
            assert entry["start"].endswith("Z") and entry["end"].endswith("Z")
            datetime.strptime(entry["start"], "%Y-%m-%dT%H:%M:%SZ")
        assert plan["timezone"] == "America/Denver"

    def test_the_clock_itself_refuses_a_naive_t0(self) -> None:
        with pytest.raises(ValueError, match="timezone"):
            stage3.ScenarioClock(
                t0=datetime(2026, 12, 2, tzinfo=None),
                run_id=RUN_ID,
                scenario_id="SS-SM-08",
                lane_id="L01",
                attempt_id="at",
            )
        assert clock().t0.tzinfo == timezone.utc


class TestDeclaredReductions:
    def test_the_plan_declares_the_reduction_its_allocations_imply(self, plan: dict[str, object]) -> None:
        reductions = plan["reductions"]
        assert len(reductions) == 1
        item = reductions[0]
        assigned = {
            (str(entry["event"]), str(entry["product"])): int(entry["quantity"]) for entry in plan["allocations"]
        }
        assert assigned[(str(item["event"]), str(item["product"]))] == int(item["before"]), (
            "the reduction is declared against the assignment the plan actually wrote"
        )
        assert int(item["before"]) + int(item["delta"]) == int(item["after"])
        assert item["event"] != item["sharesWith"], "a reduction that names its own event attributes nothing"

    def test_the_sweeper_reads_every_key_the_custody_probe_sends(self, plan: dict[str, object]) -> None:
        keys = slice_mod.idempotency_keys(plan, clock())
        for entry in plan["custody"]:
            probe = f"custody-over-{entry['profile']}-{entry['product']}"
            assert any(probe in key for key in keys), f"{probe} is sent but never declared"


def _has_key(prefix: str, keys: tuple[str, ...]) -> bool:
    return any(prefix in key for key in keys)
