from __future__ import annotations

from datetime import datetime, timezone

import pytest

from tests.e2e.show_sell_stage6_run_manifest import RUN_ID_PATTERN as MANIFEST_RUN_ID_PATTERN
from tests.e2e.utils.show_sell_lane_ids import (
    ATTEMPT_ID_PATTERN,
    LANE_ID_PATTERN,
    RUN_ID_PATTERN,
    LaneIdError,
    belongs_to_data_id,
    build_data_id,
    format_lane_id,
    generate_attempt_id,
    generate_run_id,
    make_scenario_context,
    parse_data_id,
    select_leftover_names,
    validate_unique_data_ids,
)


class TestUniquenessAndFormat:
    def test_run_id_lane_id_attempt_id_and_data_id_match_contract(self) -> None:
        run_id = generate_run_id(1_735_420_800)
        assert RUN_ID_PATTERN.fullmatch(run_id)
        assert MANIFEST_RUN_ID_PATTERN.fullmatch(run_id)

        assert format_lane_id(1, max_lanes=16) == "L01"
        assert format_lane_id(4, max_lanes=16) == "L04"
        assert format_lane_id(16, max_lanes=16) == "L16"
        assert format_lane_id(7, max_lanes=120) == "L007"
        assert LANE_ID_PATTERN.fullmatch("L01")
        assert LANE_ID_PATTERN.fullmatch("L007")

        for bad_idx in (0, -1, 17):
            with pytest.raises(LaneIdError, match="lane_index must be between"):
                format_lane_id(bad_idx, max_lanes=16)

        attempts = {generate_attempt_id() for _ in range(1000)}
        assert len(attempts) == 1000
        assert all(ATTEMPT_ID_PATTERN.fullmatch(value) for value in attempts)

        sample_attempt = "a1b2c3d4"
        data_id = build_data_id(run_id, "SS-SM-05", "L02", sample_attempt)
        assert data_id == f"{run_id}-SS-SM-05-L02-{sample_attempt}"
        parsed = parse_data_id(data_id)
        assert parsed.run_id == run_id
        assert parsed.scenario_id == "SS-SM-05"
        assert parsed.lane_id == "L02"
        assert parsed.attempt_id == sample_attempt
        assert parsed.data_id == data_id

    def test_t0_is_timezone_aware_utc_and_rejects_naive(self) -> None:
        naive = datetime(2026, 12, 24, 12, 0, 0)
        with pytest.raises(LaneIdError, match="T0 must carry a timezone"):
            make_scenario_context(scenario_id="SS-SM-01", lane_index=1, t0=naive)

        aware = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
        ctx = make_scenario_context(scenario_id="SS-SM-01", lane_index=1, t0=aware)
        assert ctx.t0.tzinfo is not None
        assert ctx.t0 == aware
        assert ctx.timezone_name == "America/Denver"


class TestRetryAndConcurrentRuns:
    def test_retry_generates_fresh_attempt_id_and_unique_data_id(self) -> None:
        original = make_scenario_context(run_id="1735420800-a1b2c3", scenario_id="SS-SM-09", lane_index=1)
        retry_same_lane = original.next_retry()
        retry_new_lane = retry_same_lane.next_retry(new_lane_index=3)

        assert retry_same_lane.run_id == original.run_id
        assert retry_same_lane.scenario_id == original.scenario_id
        assert retry_same_lane.lane_id == "L01"
        assert retry_same_lane.attempt_id != original.attempt_id
        assert retry_same_lane.data_id != original.data_id

        assert retry_new_lane.lane_id == "L03"
        assert retry_new_lane.attempt_id not in {original.attempt_id, retry_same_lane.attempt_id}
        validate_unique_data_ids([original, retry_same_lane, retry_new_lane])

    def test_concurrent_runs_and_four_lanes_produce_disjoint_data_ids(self) -> None:
        run_a = generate_run_id(1_735_420_800)
        run_b = generate_run_id(1_735_420_801)
        contexts = [
            make_scenario_context(run_id=run_id, scenario_id=f"SS-SM-{lane:02d}", lane_index=lane)
            for run_id in (run_a, run_b)
            for lane in range(1, 5)
        ]
        assert len({ctx.data_id for ctx in contexts}) == 8
        validate_unique_data_ids(contexts)

        with pytest.raises(LaneIdError, match="duplicate DATA_ID"):
            validate_unique_data_ids([contexts[0], contexts[0]])


class TestLeftoverCleanupAndCrossLaneNames:
    def test_select_leftover_names_matches_exact_data_id_only(self) -> None:
        target = "1735420800-a1b2c3-SS-SM-05-L01-11111111"
        sibling_attempt = "1735420800-a1b2c3-SS-SM-05-L01-22222222"
        sibling_lane = "1735420800-a1b2c3-SS-SM-05-L02-11111111"
        prefixed_extra = f"{target}-extra"

        candidates = [
            f"Avery Scout {target}",
            f"Smoke Pack 3149 {target}",
            f"Denver-{target}",
            f"Avery Scout {sibling_attempt}",
            f"Smoke Pack 3149 {sibling_lane}",
            f"Smoke Pack 3149 {prefixed_extra}",
        ]
        selected = select_leftover_names(candidates, target_data_id=target)
        assert selected == (
            f"Avery Scout {target}",
            f"Smoke Pack 3149 {target}",
            f"Denver-{target}",
        )
        assert belongs_to_data_id(f"Venmo {target}", target) is True
        assert belongs_to_data_id(f"Venmo {sibling_attempt}", target) is False
        assert belongs_to_data_id(f"Venmo {prefixed_extra}", target) is False
        assert belongs_to_data_id(f"x{target}", target) is False

    def test_belongs_to_data_id_rejects_underscore_glued_prefixes_and_suffixes(self) -> None:
        target = "1735420800-a1b2c3-SS-SM-05-L01-11111111"
        assert belongs_to_data_id(f"other_{target}", target) is False
        assert belongs_to_data_id(f"{target}_copy", target) is False
        assert belongs_to_data_id(f"Denver-{target}", target) is True

    def test_cross_lane_entity_names_never_collide(self) -> None:
        run_id = "1735420800-a1b2c3"
        lane_contexts = [
            make_scenario_context(run_id=run_id, scenario_id="SS-SM-01", lane_index=idx) for idx in range(1, 5)
        ]
        all_names: list[str] = []
        for ctx in lane_contexts:
            names = ctx.all_generated_names()
            assert all(ctx.data_id in name for name in names)
            all_names.extend(names)

        assert len(all_names) == len(set(all_names))
        validate_unique_data_ids(lane_contexts)
