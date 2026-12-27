"""Exhaustive unit tests for the pure money-split rules (``src.domain.money``).

No boto3 and no moto here on purpose: the module under test is pure Python,
so every rule is exercised directly -- happy paths, refusals, boundary
values, and the exact error codes and messages the handlers surface. The
scenario contracts (SS-SM-05 $60 time-worked, SS-SM-08/09 $100 three-way
$33.33 with one cent of rounding) are asserted explicitly. Branch coverage
is pinned to 100% by construction: every refuse/accept arc has a test here.
"""

from typing import Any, Callable

import pytest

from src.domain import money
from src.utils.errors import AppError, ErrorCode

P1 = "PROFILE#p1"
P2 = "PROFILE#p2"
P3 = "PROFILE#p3"
CAMPAIGN = "CAMP#campaign-1"
OTHER_CAMPAIGN = "CAMP#campaign-2"
ELIGIBLE = frozenset({P1, P2, P3})


def _expect_app_error(error_code: str, call: Callable[[], Any]) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``error_code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == error_code
    return raised.value


def _signup(
    profile_id: str,
    *,
    status: str = "ACTIVE",
    minutes: int = 30,
    campaign_id: str = CAMPAIGN,
    seller_name: str = "Scout A",
) -> dict[str, Any]:
    """One signup row as the aggregator receives it."""
    return {
        "profileId": profile_id,
        "campaignId": campaign_id,
        "status": status,
        "actualMinutes": minutes,
        "sellerName": seller_name,
    }


def _scout(
    profile_id: str, minutes: int, *, seller_name: str = "Scout A", campaign_id: str = CAMPAIGN
) -> dict[str, Any]:
    """One eligible-scout row as compute_base_shares receives it."""
    return {
        "profileId": profile_id,
        "campaignId": campaign_id,
        "sellerName": seller_name,
        "actualMinutes": minutes,
    }


def test_contract_constants():
    """The split-method vocabulary is part of the domain contract."""
    assert money.SPLIT_EQUAL == "EQUAL"
    assert money.SPLIT_TIME_WORKED == "TIME_WORKED"


class TestAggregateEligibleScouts:
    def test_empty_and_all_inactive_yield_no_scouts(self):
        assert money.aggregate_eligible_scouts([]) == []
        assert money.aggregate_eligible_scouts([_signup(P1, status="CANCELLED")]) == []

    def test_sums_minutes_across_slots_of_the_same_campaign(self):
        signups = [
            _signup(P1, minutes=40),
            _signup(P1, minutes=20),
            _signup(P2, minutes=10),
        ]
        rows = money.aggregate_eligible_scouts(signups)
        assert [row["profileId"] for row in rows] == [P1, P2]
        assert rows[0]["actualMinutes"] == 60
        assert rows[0]["campaignId"] == CAMPAIGN
        assert rows[0]["sellerName"] == "Scout A"

    def test_preserves_the_seller_name_from_the_first_slot(self):
        signups = [
            _signup(P1, minutes=10, seller_name="Scout One"),
            _signup(P1, minutes=10, seller_name="Scout Two"),
        ]
        assert money.aggregate_eligible_scouts(signups)[0]["sellerName"] == "Scout One"

    def test_drops_scouts_with_zero_or_negative_totals(self):
        signups = [
            _signup(P1, minutes=0),
            _signup(P2, minutes=-5),
            _signup(P3, minutes=10),
        ]
        rows = money.aggregate_eligible_scouts(signups)
        assert [row["profileId"] for row in rows] == [P3]

    def test_sorts_rows_deterministically_by_profile_id(self):
        signups = [
            _signup(P3, minutes=10),
            _signup(P1, minutes=10),
            _signup(P2, minutes=10),
        ]
        assert [row["profileId"] for row in money.aggregate_eligible_scouts(signups)] == [P1, P2, P3]

    def test_the_same_profile_in_two_campaigns_stays_two_rows(self):
        signups = [
            _signup(P1, minutes=10),
            _signup(P1, minutes=20, campaign_id=OTHER_CAMPAIGN),
        ]
        rows = money.aggregate_eligible_scouts(signups)
        assert len(rows) == 2
        assert {(row["profileId"], row["campaignId"]) for row in rows} == {(P1, CAMPAIGN), (P1, OTHER_CAMPAIGN)}
        assert rows[0]["actualMinutes"] == 10


class TestComputeBaseShares:
    def test_rejects_a_bad_pool(self):
        scouts = [_scout(P1, 10)]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: money.compute_base_shares(True, money.SPLIT_EQUAL, scouts))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: money.compute_base_shares(1.5, money.SPLIT_EQUAL, scouts))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: money.compute_base_shares("100", money.SPLIT_EQUAL, scouts))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: money.compute_base_shares(-1, money.SPLIT_EQUAL, scouts))

    def test_rejects_an_unknown_split_method(self):
        scouts = [_scout(P1, 10)]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: money.compute_base_shares(100, "PROPORTIONAL", scouts))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: money.compute_base_shares(100, 5, scouts))

    def test_no_scouts_keeps_the_whole_pool_unassigned(self):
        assert money.compute_base_shares(6000, money.SPLIT_EQUAL, []) == ([], 6000)
        assert money.compute_base_shares(0, money.SPLIT_EQUAL, []) == ([], 0)

    def test_ss_sm_08_three_way_hundred_dollars_leaves_one_cent(self):
        scouts = [_scout(P1, 30), _scout(P2, 30), _scout(P3, 30)]
        rows, unassigned = money.compute_base_shares(10000, money.SPLIT_EQUAL, scouts)
        assert [row["baseShareCents"] for row in rows] == [3333, 3333, 3333]
        assert unassigned == 1

    def test_ss_sm_05_sixty_dollars_time_worked(self):
        scouts = [_scout(P1, 10), _scout(P2, 20), _scout(P3, 30)]
        rows, unassigned = money.compute_base_shares(6000, money.SPLIT_TIME_WORKED, scouts)
        assert [row["baseShareCents"] for row in rows] == [1000, 2000, 3000]
        assert unassigned == 0

    def test_time_worked_rounds_down_and_reports_the_remainder(self):
        scouts = [_scout(P1, 1), _scout(P2, 2)]
        rows, unassigned = money.compute_base_shares(1000, money.SPLIT_TIME_WORKED, scouts)
        assert [row["baseShareCents"] for row in rows] == [333, 666]
        assert unassigned == 1

    def test_base_rows_carry_the_scout_identity(self):
        rows, unassigned = money.compute_base_shares(300, money.SPLIT_EQUAL, [_scout(P1, 10)])
        assert rows == [{**_scout(P1, 10), "baseShareCents": 300}]
        assert unassigned == 0


class TestValidateRoundingAssignments:
    def test_rejects_a_non_list_draft(self):
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(None, ELIGIBLE, 1, require_complete=True),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(
                {"profileId": P1, "cents": 1}, ELIGIBLE, 1, require_complete=False
            ),
        )

    def test_rejects_malformed_items(self):
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(["nope"], ELIGIBLE, 1, require_complete=False),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments([{}], ELIGIBLE, 1, require_complete=False),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(
                [{"profileId": "  ", "cents": 1}], ELIGIBLE, 1, require_complete=False
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(
                [{"profileId": 5, "cents": 1}], ELIGIBLE, 1, require_complete=False
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments([{"profileId": P1}], ELIGIBLE, 1, require_complete=False),
        )

    def test_rejects_bad_cents(self):
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(
                [{"profileId": P1, "cents": True}], ELIGIBLE, 1, require_complete=False
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(
                [{"profileId": P1, "cents": 1.5}], ELIGIBLE, 1, require_complete=False
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(
                [{"profileId": P1, "cents": -1}], ELIGIBLE, 1, require_complete=False
            ),
        )

    def test_rejects_profiles_that_are_not_eligible(self):
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(
                [{"profileId": "PROFILE#ghost", "cents": 1}], ELIGIBLE, 1, require_complete=False
            ),
        )
        assert "PROFILE#ghost" in raised.message

    def test_rejects_duplicate_profiles(self):
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(
                [{"profileId": P1, "cents": 1}, {"profileId": P1, "cents": 0}], ELIGIBLE, 1, require_complete=False
            ),
        )
        assert P1 in raised.message

    def test_rejects_drafts_that_exceed_the_unassigned_cents(self):
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: money.validate_rounding_assignments(
                [{"profileId": P1, "cents": 2}], ELIGIBLE, 1, require_complete=True
            ),
        )
        assert raised.message == "Rounding assignments exceed unassigned cents"

    def test_ss_sm_09_complete_draft_covers_the_single_cent(self):
        draft = [{"profileId": P1, "cents": 1}]
        assert money.validate_rounding_assignments(draft, ELIGIBLE, 1, require_complete=True) == {P1: 1}

    def test_incomplete_draft_is_a_conflict_only_when_required(self):
        draft = [{"profileId": P1, "cents": 0}]
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: money.validate_rounding_assignments(draft, ELIGIBLE, 1, require_complete=True),
        )
        assert raised.message == "1 unassigned cent(s) remain; assign all rounding cents before finalizing"
        assert money.validate_rounding_assignments(draft, ELIGIBLE, 1, require_complete=False) == {}

    def test_empty_draft_against_zero_unassigned_is_complete(self):
        assert money.validate_rounding_assignments([], ELIGIBLE, 0, require_complete=True) == {}

    def test_empty_draft_against_unassigned_cents_is_a_conflict(self):
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: money.validate_rounding_assignments([], ELIGIBLE, 2, require_complete=True),
        )
        assert raised.message == "2 unassigned cent(s) remain; assign all rounding cents before finalizing"

    def test_zero_cent_entries_drop_from_the_map(self):
        draft = [{"profileId": P1, "cents": 0}, {"profileId": P2, "cents": 1}]
        assert money.validate_rounding_assignments(draft, ELIGIBLE, 2, require_complete=False) == {P2: 1}


class TestBuildScoutCredits:
    def test_credits_without_a_rounding_map(self):
        scouts = [_scout(P1, 30), _scout(P2, 30), _scout(P3, 30)]
        credits, unassigned = money.build_scout_credits(10000, money.SPLIT_EQUAL, scouts)
        assert [row["baseShareCents"] for row in credits] == [3333, 3333, 3333]
        assert [row["roundingCents"] for row in credits] == [0, 0, 0]
        assert [row["totalCreditCents"] for row in credits] == [3333, 3333, 3333]
        assert unassigned == 1

    def test_ss_sm_09_rounding_map_lands_the_extra_cent(self):
        scouts = [_scout(P1, 30), _scout(P2, 30), _scout(P3, 30)]
        credits, unassigned = money.build_scout_credits(10000, money.SPLIT_EQUAL, scouts, {P2: 1})
        assert [row["totalCreditCents"] for row in credits] == [3333, 3334, 3333]
        assert credits[1]["baseShareCents"] == 3333
        assert credits[1]["roundingCents"] == 1
        assert credits[1]["sellerName"] == "Scout A"
        assert credits[1]["campaignId"] == CAMPAIGN
        assert unassigned == 1

    def test_credits_for_no_scouts_keep_the_pool_unassigned(self):
        credits, unassigned = money.build_scout_credits(5000, money.SPLIT_TIME_WORKED, [])
        assert credits == []
        assert unassigned == 5000

    def test_ss_sm_05_sixty_dollars_time_worked_end_to_end(self):
        signups = [
            _signup(P1, minutes=10),
            _signup(P2, minutes=20),
            _signup(P3, minutes=30),
            _signup("PROFILE#ghost", status="CANCELLED", minutes=99),
        ]
        scouts = money.aggregate_eligible_scouts(signups)
        credits, unassigned = money.build_scout_credits(6000, money.SPLIT_TIME_WORKED, scouts)
        assert [row["totalCreditCents"] for row in credits] == [1000, 2000, 3000]
        assert unassigned == 0
