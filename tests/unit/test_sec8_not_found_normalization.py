"""Regression tests for SEC-8 (WORK-605): normalize unauthorized NOT_FOUND responses.

Unauthorized Campaign, event, and Order reads must return the exact same
errorCode and message as nonexistent IDs so callers cannot probe resource
existence.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from src.handlers import (
    inventory_operations,
    participant_data,
    show_and_sell_operations,
    unit_common,
)
from src.utils import show_and_sell_models, show_and_sell_sale_models, unit_auth, unit_campaign_models
from src.utils.errors import AppError, ErrorCode


def _event(arguments: Dict[str, Any]) -> Dict[str, Any]:
    return {"arguments": arguments}


def test_require_unit_admin_or_not_found_normalizes_not_found_only(monkeypatch: pytest.MonkeyPatch) -> None:
    def raise_not_found(_caller_id: str, _unit_id: str) -> Dict[str, Any]:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")

    monkeypatch.setattr(unit_auth, "require_unit_admin", raise_not_found)
    with pytest.raises(AppError) as not_found_exc:
        unit_common._require_unit_admin_or_not_found("caller-1", "unit-1", "Resource not found")
    assert not_found_exc.value.error_code == ErrorCode.NOT_FOUND
    assert not_found_exc.value.message == "Resource not found"

    def raise_unauthorized(_caller_id: str, _unit_id: str) -> Dict[str, Any]:
        raise AppError(ErrorCode.UNAUTHORIZED, "A signed-in account is required")

    monkeypatch.setattr(unit_auth, "require_unit_admin", raise_unauthorized)
    with pytest.raises(AppError) as unauth_exc:
        unit_common._require_unit_admin_or_not_found("", "unit-1", "Resource not found")
    assert unauth_exc.value.error_code == ErrorCode.UNAUTHORIZED
    assert unauth_exc.value.message == "A signed-in account is required"


def test_campaign_admin_guard_matches_for_missing_and_unauthorized_campaign(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_campaign(_campaign_id: str) -> Dict[str, Any]:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")

    monkeypatch.setattr(unit_campaign_models, "load_unit_campaign_or_not_found", missing_campaign)
    with pytest.raises(AppError) as missing_exc:
        unit_common._campaign_admin_guard(_event({"unitCampaignId": "SUC#missing"}), "caller-1", "unitCampaignId")

    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    monkeypatch.setattr(
        unit_auth,
        "require_unit_admin",
        lambda _caller, _unit: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Unit not found")),
    )
    with pytest.raises(AppError) as unauth_exc:
        unit_common._campaign_admin_guard(_event({"unitCampaignId": "SUC#other"}), "caller-1", "unitCampaignId")

    assert unauth_exc.value.to_dict() == missing_exc.value.to_dict()
    assert unauth_exc.value.error_code == ErrorCode.NOT_FOUND
    assert unauth_exc.value.message == "Unit Campaign not found"


def test_campaign_for_inventory_write_matches_for_missing_and_unauthorized_campaign(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing_campaign(_campaign_id: str) -> Dict[str, Any]:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")

    monkeypatch.setattr(unit_campaign_models, "load_unit_campaign_or_not_found", missing_campaign)
    with pytest.raises(AppError) as missing_exc:
        inventory_operations._campaign_for_inventory_write({"unitCampaignId": "SUC#missing"}, "caller-1")

    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    monkeypatch.setattr(
        unit_auth,
        "require_unit_admin",
        lambda _caller, _unit: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Unit not found")),
    )
    with pytest.raises(AppError) as unauth_exc:
        inventory_operations._campaign_for_inventory_write({"unitCampaignId": "SUC#other"}, "caller-1")

    assert unauth_exc.value.to_dict() == missing_exc.value.to_dict()
    assert unauth_exc.value.error_code == ErrorCode.NOT_FOUND
    assert unauth_exc.value.message == "Unit Campaign not found"


def test_event_admin_guard_matches_for_missing_and_unauthorized_event(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_event(_event_id: str) -> Dict[str, Any]:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")

    monkeypatch.setattr(show_and_sell_models, "load_show_and_sell_or_not_found", missing_event)
    with pytest.raises(AppError) as missing_exc:
        show_and_sell_operations._event_admin_guard(_event({"showAndSellId": "SSE#missing"}), "caller-1")

    monkeypatch.setattr(
        show_and_sell_models,
        "load_show_and_sell_or_not_found",
        lambda _eid: {
            show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE: "SSE#other",
            show_and_sell_models.UNIT_ID_ATTRIBUTE: "unit-other",
        },
    )
    monkeypatch.setattr(
        unit_auth,
        "require_unit_admin",
        lambda _caller, _unit: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Unit not found")),
    )
    with pytest.raises(AppError) as unauth_exc:
        show_and_sell_operations._event_admin_guard(_event({"showAndSellId": "SSE#other"}), "caller-1")

    assert unauth_exc.value.to_dict() == missing_exc.value.to_dict()
    assert unauth_exc.value.error_code == ErrorCode.NOT_FOUND
    assert unauth_exc.value.message == "Show & Sell not found"


def test_order_for_fulfillment_matches_for_missing_and_unauthorized_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inventory_operations, "_reload_order", lambda _key: None)
    with pytest.raises(AppError) as missing_exc:
        inventory_operations._order_for_fulfillment("ORDER#camp-1#missing", "caller-1")

    monkeypatch.setattr(
        inventory_operations,
        "_reload_order",
        lambda _key: {"orderId": "ORDER#camp-1#other", "campaignId": "camp-1", "unitId": "unit-other"},
    )
    monkeypatch.setattr(
        unit_auth,
        "require_unit_admin",
        lambda _caller, _unit: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Unit not found")),
    )
    with pytest.raises(AppError) as unauth_exc:
        inventory_operations._order_for_fulfillment("ORDER#camp-1#other", "caller-1")

    assert unauth_exc.value.to_dict() == missing_exc.value.to_dict()
    assert unauth_exc.value.error_code == ErrorCode.NOT_FOUND
    assert unauth_exc.value.message == "Order not found"


def test_unit_campaign_opportunities_matches_for_missing_and_unauthorized_campaign(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing_campaign(_campaign_id: str) -> Dict[str, Any]:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")

    monkeypatch.setattr(unit_campaign_models, "load_unit_campaign_or_not_found", missing_campaign)
    with pytest.raises(AppError) as missing_exc:
        participant_data._unit_campaign_opportunities(_event({"unitCampaignId": "SUC#missing"}), "caller-1")

    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    monkeypatch.setattr(participant_data, "_eligible_scout_ids", lambda _caller, _cid: [])
    with pytest.raises(AppError) as unauth_exc:
        participant_data._unit_campaign_opportunities(_event({"unitCampaignId": "SUC#other"}), "caller-1")

    assert unauth_exc.value.to_dict() == missing_exc.value.to_dict()
    assert unauth_exc.value.error_code == ErrorCode.NOT_FOUND
    assert unauth_exc.value.message == "Unit Campaign not found"


def test_order_fulfillments_read_hides_no_unit_order_existence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inventory_operations, "_reload_order", lambda _key: None)
    with pytest.raises(AppError) as missing_exc:
        inventory_operations._order_fulfillments(_event({"orderId": "ORDER#camp-1#missing"}), "caller-1")

    monkeypatch.setattr(
        inventory_operations,
        "_reload_order",
        lambda _key: {"orderId": "ORDER#camp-1#free", "campaignId": "camp-1"},
    )
    with pytest.raises(AppError) as no_unit_read_exc:
        inventory_operations._order_fulfillments(_event({"orderId": "ORDER#camp-1#free"}), "caller-1")

    assert no_unit_read_exc.value.to_dict() == missing_exc.value.to_dict()
    assert no_unit_read_exc.value.error_code == ErrorCode.NOT_FOUND
    assert no_unit_read_exc.value.message == "Order not found"

    # Mutations still preserve the documented FORBIDDEN contract for independent Orders.
    with pytest.raises(AppError) as no_unit_write_exc:
        inventory_operations._order_for_fulfillment("ORDER#camp-1#free", "caller-1")
    assert no_unit_write_exc.value.error_code == ErrorCode.FORBIDDEN
    assert "no originating Unit" in no_unit_write_exc.value.message


def test_my_scout_custody_normalizes_profile_forbidden_to_campaign_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing_campaign(_campaign_id: str) -> Dict[str, Any]:
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")

    monkeypatch.setattr(unit_campaign_models, "load_unit_campaign_or_not_found", missing_campaign)
    with pytest.raises(AppError) as missing_exc:
        participant_data._my_scout_custody(
            _event({"unitCampaignId": "SUC#missing", "profileId": "profile-1"}), "caller-1"
        )

    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    monkeypatch.setattr(
        unit_auth,
        "require_unit_admin",
        lambda _caller, _unit: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Unit not found")),
    )
    monkeypatch.setattr(
        participant_data,
        "require_profile_access",
        lambda _caller, _profile, _perm: (_ for _ in ()).throw(
            AppError(ErrorCode.FORBIDDEN, "You do not have READ access to this profile")
        ),
    )
    with pytest.raises(AppError) as unauth_exc:
        participant_data._my_scout_custody(
            _event({"unitCampaignId": "SUC#other", "profileId": "profile-1"}), "caller-1"
        )

    assert unauth_exc.value.to_dict() == missing_exc.value.to_dict()
    assert unauth_exc.value.error_code == ErrorCode.NOT_FOUND
    assert unauth_exc.value.message == "Unit Campaign not found"

    monkeypatch.setattr(
        participant_data,
        "require_profile_access",
        lambda _caller, _profile, _perm: (_ for _ in ()).throw(
            AppError(ErrorCode.UNAUTHORIZED, "A signed-in account is required")
        ),
    )
    with pytest.raises(AppError) as anon_exc:
        participant_data._my_scout_custody(
            _event({"unitCampaignId": "SUC#other", "profileId": "profile-1"}), ""
        )
    assert anon_exc.value.error_code == ErrorCode.UNAUTHORIZED


def test_signup_calendar_data_normalizes_profile_forbidden_to_event_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing_event(_event_id: str) -> Dict[str, Any]:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell not found")

    monkeypatch.setattr(show_and_sell_models, "load_show_and_sell_or_not_found", missing_event)
    with pytest.raises(AppError) as missing_exc:
        participant_data._show_and_sell_signup_calendar_data(
            _event({"showAndSellId": "SSE#missing", "slotId": "SLOT#1", "profileId": "profile-1"}), "caller-1"
        )

    monkeypatch.setattr(
        show_and_sell_models,
        "load_show_and_sell_or_not_found",
        lambda _eid: {
            show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE: "SSE#other",
            show_and_sell_models.UNIT_ID_ATTRIBUTE: "unit-other",
        },
    )
    monkeypatch.setattr(unit_auth, "is_unit_admin", lambda _caller, _unit: False)
    monkeypatch.setattr(
        participant_data,
        "require_profile_access",
        lambda _caller, _profile, _perm: (_ for _ in ()).throw(
            AppError(ErrorCode.FORBIDDEN, "You do not have WRITE access to this profile")
        ),
    )
    with pytest.raises(AppError) as unauth_exc:
        participant_data._show_and_sell_signup_calendar_data(
            _event({"showAndSellId": "SSE#other", "slotId": "SLOT#1", "profileId": "profile-1"}), "caller-1"
        )

    assert unauth_exc.value.to_dict() == missing_exc.value.to_dict()
    assert unauth_exc.value.error_code == ErrorCode.NOT_FOUND
    assert unauth_exc.value.message == "Show & Sell not found"

    monkeypatch.setattr(
        participant_data,
        "require_profile_access",
        lambda _caller, _profile, _perm: (_ for _ in ()).throw(
            AppError(ErrorCode.UNAUTHORIZED, "A signed-in account is required")
        ),
    )
    with pytest.raises(AppError) as anon_exc:
        participant_data._show_and_sell_signup_calendar_data(
            _event({"showAndSellId": "SSE#other", "slotId": "SLOT#1", "profileId": "profile-1"}), ""
        )
    assert anon_exc.value.error_code == ErrorCode.UNAUTHORIZED


def test_we_owe_row_for_admin_matches_for_missing_and_unauthorized_obligation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing_obligation(_we_owe_id: str) -> Dict[str, Any]:
        raise AppError(ErrorCode.NOT_FOUND, "We Owe obligation not found")

    monkeypatch.setattr(show_and_sell_sale_models, "load_we_owe_by_id_or_not_found", missing_obligation)
    with pytest.raises(AppError) as missing_exc:
        show_and_sell_operations._we_owe_row_for_admin("weowe-missing", "caller-1")

    monkeypatch.setattr(
        show_and_sell_sale_models,
        "load_we_owe_by_id_or_not_found",
        lambda _wid: {show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE: "SUC#other"},
    )
    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    monkeypatch.setattr(
        unit_auth,
        "require_unit_admin",
        lambda _caller, _unit: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Unit not found")),
    )
    with pytest.raises(AppError) as unauth_exc:
        show_and_sell_operations._we_owe_row_for_admin("weowe-other", "caller-1")

    assert unauth_exc.value.to_dict() == missing_exc.value.to_dict()
    assert unauth_exc.value.error_code == ErrorCode.NOT_FOUND
    assert unauth_exc.value.message == "We Owe obligation not found"

    # Orphan obligation: its Unit Campaign row is gone — same response.
    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")),
    )
    with pytest.raises(AppError) as orphan_exc:
        show_and_sell_operations._we_owe_row_for_admin("weowe-orphan", "caller-1")
    assert orphan_exc.value.to_dict() == missing_exc.value.to_dict()


def test_participant_reads_normalize_profile_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    # _my_scout_custody: bogus profileId must not leak "Profile ... not found".
    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    monkeypatch.setattr(
        unit_auth,
        "require_unit_admin",
        lambda _c, _u: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Unit not found")),
    )
    monkeypatch.setattr(
        participant_data,
        "require_profile_access",
        lambda _c, _p, _perm: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Profile bogus not found")),
    )
    with pytest.raises(AppError) as custody_exc:
        participant_data._my_scout_custody(
            _event({"unitCampaignId": "SUC#other", "profileId": "bogus"}), "caller-1"
        )
    assert custody_exc.value.error_code == ErrorCode.NOT_FOUND
    assert custody_exc.value.message == "Unit Campaign not found"

    # Calendar: bogus profileId, malformed slotId (before load), and missing signup.
    bad_slot = _event({"showAndSellId": "SSE#other", "slotId": "x" * 101, "profileId": "profile-1"})
    with pytest.raises(AppError) as bad_slot_exc:
        participant_data._show_and_sell_signup_calendar_data(bad_slot, "caller-1")
    assert bad_slot_exc.value.error_code == ErrorCode.INVALID_INPUT

    monkeypatch.setattr(
        show_and_sell_models,
        "load_show_and_sell_or_not_found",
        lambda _eid: {
            show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE: "SSE#other",
            show_and_sell_models.UNIT_ID_ATTRIBUTE: "unit-other",
        },
    )
    monkeypatch.setattr(unit_auth, "is_unit_admin", lambda _c, _u: False)
    with pytest.raises(AppError) as calendar_exc:
        participant_data._show_and_sell_signup_calendar_data(
            _event({"showAndSellId": "SSE#other", "slotId": "SLOT#1", "profileId": "bogus"}), "caller-1"
        )
    assert calendar_exc.value.error_code == ErrorCode.NOT_FOUND
    assert calendar_exc.value.message == "Show & Sell not found"

    monkeypatch.setattr(unit_auth, "is_unit_admin", lambda _c, _u: True)
    monkeypatch.setattr(show_and_sell_models, "read_signup", lambda _e, _s, _p: None)
    with pytest.raises(AppError) as signup_exc:
        participant_data._show_and_sell_signup_calendar_data(
            _event({"showAndSellId": "SSE#other", "slotId": "SLOT#1", "profileId": "profile-1"}), "caller-1"
        )
    assert signup_exc.value.error_code == ErrorCode.NOT_FOUND
    assert signup_exc.value.message == "Show & Sell not found"


def test_opportunities_normalizes_eligible_scope_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    def denied(_caller: str, _cid: str) -> list:
        raise AppError(ErrorCode.FORBIDDEN, "You do not have READ access to profiles x")

    monkeypatch.setattr(participant_data, "_eligible_scout_ids", denied)
    with pytest.raises(AppError) as exc:
        participant_data._unit_campaign_opportunities(_event({"unitCampaignId": "SUC#other"}), "caller-1")
    assert exc.value.error_code == ErrorCode.NOT_FOUND
    assert exc.value.message == "Unit Campaign not found"


def test_my_scout_custody_reraises_unauthorized_for_empty_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    with pytest.raises(AppError) as exc:
        participant_data._my_scout_custody(_event({"unitCampaignId": "SUC#other", "profileId": "profile-1"}), "")
    assert exc.value.error_code == ErrorCode.UNAUTHORIZED


def test_calendar_downstream_loads_and_empty_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        show_and_sell_models,
        "load_show_and_sell_or_not_found",
        lambda _eid: {
            show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE: "SSE#other",
            show_and_sell_models.UNIT_ID_ATTRIBUTE: "unit-other",
            show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE: "SUC#other",
        },
    )
    monkeypatch.setattr(unit_auth, "is_unit_admin", lambda _c, _u: True)
    monkeypatch.setattr(show_and_sell_models, "read_signup", lambda _e, _s, _p: {"slotId": "SLOT#1"})
    monkeypatch.setattr(
        show_and_sell_models,
        "load_slot_or_not_found",
        lambda _e, _s: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Slot not found for this Show & Sell")),
    )
    with pytest.raises(AppError) as exc:
        participant_data._show_and_sell_signup_calendar_data(
            _event({"showAndSellId": "SSE#other", "slotId": "SLOT#1", "profileId": "profile-1"}), "caller-1"
        )
    assert exc.value.error_code == ErrorCode.NOT_FOUND
    assert exc.value.message == "Show & Sell not found"

    with pytest.raises(AppError) as anon_exc:
        participant_data._show_and_sell_signup_calendar_data(
            _event({"showAndSellId": "SSE#other", "slotId": "SLOT#1", "profileId": "profile-1"}), ""
        )
    assert anon_exc.value.error_code == ErrorCode.UNAUTHORIZED


def test_opportunities_reraises_other_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    monkeypatch.setattr(
        participant_data,
        "_eligible_scout_ids",
        lambda _c, _cid: (_ for _ in ()).throw(AppError(ErrorCode.UNAUTHORIZED, "A signed-in account is required")),
    )
    with pytest.raises(AppError) as exc:
        participant_data._unit_campaign_opportunities(_event({"unitCampaignId": "SUC#other"}), "caller-1")
    assert exc.value.error_code == ErrorCode.UNAUTHORIZED


def test_calendar_reraises_other_profile_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        show_and_sell_models,
        "load_show_and_sell_or_not_found",
        lambda _eid: {
            show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE: "SSE#other",
            show_and_sell_models.UNIT_ID_ATTRIBUTE: "unit-other",
        },
    )
    monkeypatch.setattr(unit_auth, "is_unit_admin", lambda _c, _u: False)
    monkeypatch.setattr(
        participant_data,
        "require_profile_access",
        lambda _c, _p, _perm: (_ for _ in ()).throw(AppError(ErrorCode.INTERNAL_ERROR, "boom")),
    )
    with pytest.raises(AppError) as exc:
        participant_data._show_and_sell_signup_calendar_data(
            _event({"showAndSellId": "SSE#other", "slotId": "SLOT#1", "profileId": "profile-1"}), "caller-1"
        )
    assert exc.value.error_code == ErrorCode.INTERNAL_ERROR


def test_create_show_and_sell_orphan_unit_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(show_and_sell_operations, "_require_input", lambda _e: {"unitCampaignId": "SUC#other"})
    monkeypatch.setattr(show_and_sell_operations, "_idempotency_key", lambda _p: "key-1")
    monkeypatch.setattr(show_and_sell_operations, "_fingerprint", lambda _p: "fp-1")
    monkeypatch.setattr(show_and_sell_operations, "_resource_id", lambda _p, _n: "SUC#other")
    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-gone"},
    )
    monkeypatch.setattr(
        show_and_sell_operations.unit_models,
        "load_unit_or_not_found",
        lambda _uid: (_ for _ in ()).throw(AppError(ErrorCode.NOT_FOUND, "Unit not found")),
    )
    with pytest.raises(AppError) as exc:
        show_and_sell_operations._create_show_and_sell({"arguments": {}}, "caller-1")
    assert exc.value.error_code == ErrorCode.NOT_FOUND
    assert exc.value.message == "Unit Campaign not found"


@pytest.mark.parametrize(
    "error_code,message",
    [
        (ErrorCode.RESOURCE_BUSY, "table throttled"),
        (ErrorCode.INTERNAL_ERROR, "storage failure"),
    ],
)
def test_calendar_downstream_loads_reraise_non_not_found_app_errors(
    monkeypatch: pytest.MonkeyPatch, error_code: ErrorCode, message: str
) -> None:
    monkeypatch.setattr(
        show_and_sell_models,
        "load_show_and_sell_or_not_found",
        lambda _eid: {
            show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE: "SSE#other",
            show_and_sell_models.UNIT_ID_ATTRIBUTE: "unit-other",
            show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE: "SUC#other",
        },
    )
    monkeypatch.setattr(unit_auth, "is_unit_admin", lambda _c, _u: True)
    monkeypatch.setattr(show_and_sell_models, "read_signup", lambda _e, _s, _p: {"slotId": "SLOT#1"})
    monkeypatch.setattr(
        show_and_sell_models,
        "load_slot_or_not_found",
        lambda _e, _s: (_ for _ in ()).throw(AppError(error_code, message)),
    )
    with pytest.raises(AppError) as exc:
        participant_data._show_and_sell_signup_calendar_data(
            _event({"showAndSellId": "SSE#other", "slotId": "SLOT#1", "profileId": "profile-1"}), "caller-1"
        )
    assert exc.value.error_code == error_code
    assert exc.value.message == message


@pytest.mark.parametrize(
    "error_code,message",
    [
        (ErrorCode.RESOURCE_BUSY, "table throttled"),
        (ErrorCode.INTERNAL_ERROR, "storage failure"),
    ],
)
def test_create_show_and_sell_unit_load_reraises_non_not_found_app_errors(
    monkeypatch: pytest.MonkeyPatch, error_code: ErrorCode, message: str
) -> None:
    monkeypatch.setattr(show_and_sell_operations, "_require_input", lambda _e: {"unitCampaignId": "SUC#other"})
    monkeypatch.setattr(show_and_sell_operations, "_idempotency_key", lambda _p: "key-1")
    monkeypatch.setattr(show_and_sell_operations, "_fingerprint", lambda _p: "fp-1")
    monkeypatch.setattr(show_and_sell_operations, "_resource_id", lambda _p, _n: "SUC#other")
    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: {"unitCampaignId": "SUC#other", "unitId": "unit-other"},
    )
    monkeypatch.setattr(
        show_and_sell_operations.unit_models,
        "load_unit_or_not_found",
        lambda _uid: (_ for _ in ()).throw(AppError(error_code, message)),
    )
    with pytest.raises(AppError) as exc:
        show_and_sell_operations._create_show_and_sell({"arguments": {}}, "caller-1")
    assert exc.value.error_code == error_code
    assert exc.value.message == message


@pytest.mark.parametrize(
    "error_code,message",
    [
        (ErrorCode.RESOURCE_BUSY, "table throttled"),
        (ErrorCode.INTERNAL_ERROR, "storage failure"),
    ],
)
def test_we_owe_row_for_admin_campaign_load_reraises_non_not_found_app_errors(
    monkeypatch: pytest.MonkeyPatch, error_code: ErrorCode, message: str
) -> None:
    monkeypatch.setattr(
        show_and_sell_sale_models,
        "load_we_owe_by_id_or_not_found",
        lambda _wid: {show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE: "SUC#other"},
    )
    monkeypatch.setattr(
        unit_campaign_models,
        "load_unit_campaign_or_not_found",
        lambda _cid: (_ for _ in ()).throw(AppError(error_code, message)),
    )
    with pytest.raises(AppError) as exc:
        show_and_sell_operations._we_owe_row_for_admin("weowe-other", "caller-1")
    assert exc.value.error_code == error_code
    assert exc.value.message == message
