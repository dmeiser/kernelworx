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
from src.utils import show_and_sell_models, unit_auth, unit_campaign_models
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
