from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List

import pytest

from src.utils import order_fulfillment_models as ofm
from src.utils.errors import AppError, ErrorCode

CAMPAIGN = "CAMPAIGN#devon-fall-2026"
ORDER = "ORDER#devon-fall-2026#ord-42"
BARE_ORDER = "devon-fall-2026#ord-42"
PROFILE = "PROFILE#devon-uuid"
UNIT = "unit-fixture"
UNIT_CAMPAIGN = "uc-pack-fall-2026"
LINE_FIRST = "line-1"
LINE_SECOND = "line-2"
LINE_MISSING = "line-9"
PRODUCT = "CATALOG#fixture-default#prod-1"
FULFILLMENT = "ful-1"
ORIGINAL = "ful-0"
MOVEMENT = "mov-1"
NOW = "2026-11-01T00:00:00+00:00"
NOW_Z = "2026-11-01T00:00:00Z"
LATER = "2026-11-01T12:00:00+00:00"

ORDER_ROW: Dict[str, Any] = {
    "lineItems": [
        {"lineItemId": LINE_FIRST, "quantity": 5, "fulfilledQuantity": 3},
        {"lineItemId": LINE_SECOND, "quantity": 2},
    ]
}


def _fulfillment(**overrides: Any) -> Dict[str, Any]:
    arguments: Dict[str, Any] = {
        "fulfillment_id": FULFILLMENT,
        "order_id": ORDER,
        "campaign_id": CAMPAIGN,
        "profile_id": PROFILE,
        "unit_id": UNIT,
        "unit_campaign_id": UNIT_CAMPAIGN,
        "line_item_id": LINE_FIRST,
        "product_id": PRODUCT,
        "record_type": ofm.RECORD_TYPE_FULFILL,
        "quantity": 2,
        "source": ofm.SOURCE_KERNEL_STOCK,
        "actor_account_id": "acct-avery",
        "created_at": NOW,
        "inventory_movement_id": MOVEMENT,
    }
    arguments.update(overrides)
    return ofm.build_fulfillment_item(**arguments)


def test_the_closed_sets_fix_every_spelling_a_handler_might_invent() -> None:
    assert ofm.FULFILLMENT_ENTITY_TYPE == "OrderFulfillment"
    assert ofm.PK_PREFIX == "ORDER"
    assert ofm.FULFILLMENT_SK_PREFIX == "FULFILLMENT"
    assert ofm.REVERSAL_SK_PREFIX == "REVERSAL"
    assert ofm.FULFILLMENT_RECORD_TYPES == frozenset({ofm.RECORD_TYPE_FULFILL, ofm.RECORD_TYPE_REVERSAL})
    assert ofm.FULFILLMENT_SOURCES == frozenset(
        {ofm.SOURCE_KERNEL_STOCK, ofm.SOURCE_SCOUT_CUSTODY, ofm.SOURCE_EXTERNAL_COUNCIL}
    )
    assert ofm.SOURCE_MOVES_STOCK == frozenset({ofm.SOURCE_KERNEL_STOCK, ofm.SOURCE_SCOUT_CUSTODY})
    assert ofm.ADMIN_ONLY_FULFILLMENT_FIELDS == frozenset({"actorAccountId", "inventoryMovementId"})


def test_partition_key_is_idempotent_because_order_ids_already_carry_the_prefix() -> None:
    assert ofm.fulfillment_partition_key(ORDER) == ORDER
    assert ofm.fulfillment_partition_key(BARE_ORDER) == ORDER
    assert not ofm.fulfillment_partition_key(ORDER).startswith("ORDER#ORDER#")
    for hostile in ("#lead", "trail#", "mid##dle", "", "   "):
        with pytest.raises(AppError) as caught:
            ofm.fulfillment_partition_key(hostile)
        assert caught.value.error_code is ErrorCode.INVALID_INPUT


def test_fulfillment_sort_key_orders_by_instant_then_identity_with_one_fixed_spelling() -> None:
    assert ofm.fulfillment_sort_key(NOW, FULFILLMENT) == f"FULFILLMENT#{NOW}#{FULFILLMENT}"
    assert ofm.fulfillment_sort_key(NOW_Z, FULFILLMENT) == ofm.fulfillment_sort_key(NOW, FULFILLMENT)
    same_instant_b = ofm.fulfillment_sort_key(NOW, "ful-2")
    later = ofm.fulfillment_sort_key(LATER, FULFILLMENT)
    assert ofm.fulfillment_sort_key(NOW, FULFILLMENT) < same_instant_b < later


def test_the_reversal_key_is_deterministic_so_a_second_reversal_collides_on_it() -> None:
    key = ofm.reversal_sort_key(ORIGINAL)
    assert key == f"REVERSAL#{ORIGINAL}"
    assert ofm.reversal_sort_key(ORIGINAL) == key
    assert ofm.reversal_sort_key(FULFILLMENT) != key


def test_the_builder_refuses_bad_quantities_record_types_and_sources() -> None:
    for quantity in (0, -1, "2", None, True, 1.5):
        with pytest.raises(AppError) as caught:
            _fulfillment(quantity=quantity)
        assert caught.value.error_code is ErrorCode.INVALID_INPUT
        assert "quantity" in str(caught.value.message)
    with pytest.raises(AppError) as caught:
        _fulfillment(record_type="DONATION")
    assert "recordType" in str(caught.value.message)
    with pytest.raises(AppError) as caught:
        _fulfillment(source="COURIER")
    assert "source" in str(caught.value.message)


def test_a_reversal_needs_the_link_and_a_fulfill_must_not_carry_one() -> None:
    with pytest.raises(AppError) as caught:
        _fulfillment(
            record_type=ofm.RECORD_TYPE_REVERSAL, source=ofm.SOURCE_EXTERNAL_COUNCIL, inventory_movement_id=None
        )
    assert caught.value.error_code is ErrorCode.INVALID_INPUT
    assert "reversalOfFulfillmentId" in str(caught.value.message)
    with pytest.raises(AppError) as caught:
        _fulfillment(reversal_of_fulfillment_id=ORIGINAL)
    assert caught.value.error_code is ErrorCode.INVALID_INPUT
    assert "reversalOfFulfillmentId" in str(caught.value.message)
    reversal = _fulfillment(
        record_type=ofm.RECORD_TYPE_REVERSAL,
        source=ofm.SOURCE_KERNEL_STOCK,
        quantity=2,
        inventory_movement_id=MOVEMENT,
        reversal_of_fulfillment_id=ORIGINAL,
    )
    assert reversal["reversalOfFulfillmentId"] == ORIGINAL
    assert reversal["sk"] == f"REVERSAL#{ORIGINAL}"


def test_stock_sources_need_the_movement_and_external_council_must_not_carry_one() -> None:
    for source in (ofm.SOURCE_KERNEL_STOCK, ofm.SOURCE_SCOUT_CUSTODY):
        with pytest.raises(AppError) as caught:
            _fulfillment(source=source, inventory_movement_id=None)
        assert caught.value.error_code is ErrorCode.INVALID_INPUT
        assert "inventoryMovementId" in str(caught.value.message)
    with pytest.raises(AppError) as caught:
        _fulfillment(source=ofm.SOURCE_EXTERNAL_COUNCIL, inventory_movement_id=MOVEMENT)
    assert "inventoryMovementId" in str(caught.value.message)
    council = _fulfillment(
        source=ofm.SOURCE_EXTERNAL_COUNCIL, inventory_movement_id=None, unit_id=None, unit_campaign_id=None
    )
    assert "inventoryMovementId" not in council
    custody = _fulfillment(source=ofm.SOURCE_SCOUT_CUSTODY)
    assert custody["inventoryMovementId"] == MOVEMENT


def test_a_full_fulfillment_row_round_trips_through_the_admin_projection() -> None:
    item = _fulfillment(quantity=Decimal("3"))
    assert item["pk"] == ORDER
    assert item["sk"] == f"FULFILLMENT#{NOW}#{FULFILLMENT}"
    assert item["entityType"] == "OrderFulfillment"
    payload = ofm.fulfillment_payload(item)
    assert payload["quantity"] == 3
    assert isinstance(payload["quantity"], int)
    assert payload["orderId"] == ORDER and payload["source"] == ofm.SOURCE_KERNEL_STOCK
    assert payload["recordType"] == ofm.RECORD_TYPE_FULFILL and payload["createdAt"] == NOW
    expected_fields = {
        "fulfillmentId",
        "orderId",
        "campaignId",
        "profileId",
        "unitId",
        "unitCampaignId",
        "lineItemId",
        "productId",
        "recordType",
        "quantity",
        "source",
        "inventoryMovementId",
        "reversalOfFulfillmentId",
        "actorAccountId",
        "createdAt",
    }
    assert set(payload) == expected_fields
    for storage in ("pk", "sk", "entityType"):
        assert storage not in payload


def test_absent_optional_scopes_are_null_not_defaulted() -> None:
    council = _fulfillment(
        source=ofm.SOURCE_EXTERNAL_COUNCIL,
        inventory_movement_id=None,
        unit_id=None,
        unit_campaign_id=None,
    )
    assert "unitId" not in council and "unitCampaignId" not in council
    payload = ofm.fulfillment_payload(council)
    assert payload["unitId"] is None and payload["unitCampaignId"] is None
    assert payload["inventoryMovementId"] is None
    junk = ofm.fulfillment_payload(dict(council, quantity=True))
    assert junk["quantity"] == 0


def test_the_participant_projection_carries_neither_audit_field_and_the_admin_carries_both() -> None:
    item = _fulfillment()
    admin = ofm.fulfillment_payload(item)
    participant = ofm.participant_fulfillment_payload(item)
    assert admin["actorAccountId"] == "acct-avery"
    assert admin["inventoryMovementId"] == MOVEMENT
    assert "actorAccountId" not in participant and "inventoryMovementId" not in participant
    assert participant == {
        name: value for name, value in admin.items() if name not in ofm.ADMIN_ONLY_FULFILLMENT_FIELDS
    }
    reversal = _fulfillment(
        record_type=ofm.RECORD_TYPE_REVERSAL,
        source=ofm.SOURCE_KERNEL_STOCK,
        reversal_of_fulfillment_id=ORIGINAL,
    )
    admin_reversal = ofm.fulfillment_payload(reversal)
    participant_reversal = ofm.participant_fulfillment_payload(reversal)
    assert participant_reversal["reversalOfFulfillmentId"] == ORIGINAL
    assert admin_reversal["reversalOfFulfillmentId"] == ORIGINAL


def test_line_quantity_violations_explains_instead_of_raising() -> None:
    assert ofm.line_quantity_violations(ORDER_ROW, LINE_MISSING, 1) == f"this order has no line item {LINE_MISSING}"
    assert (
        ofm.line_quantity_violations({"noLineItems": True}, LINE_FIRST, 1)
        == f"this order has no line item {LINE_FIRST}"
    )
    for requested in (0, -1):
        reason = ofm.line_quantity_violations(ORDER_ROW, LINE_FIRST, requested)
        assert reason is not None and "must be at least 1" in reason
    over = ofm.line_quantity_violations(ORDER_ROW, LINE_FIRST, 3)
    assert over is not None and "left unfulfilled" in over
    assert ofm.line_quantity_violations(ORDER_ROW, LINE_FIRST, 2) is None
    assert ofm.line_quantity_violations(ORDER_ROW, LINE_SECOND, 2) is None
    assert ofm.line_quantity_violations(ORDER_ROW, LINE_SECOND, 3) is not None
    junk_line = {"lineItemId": LINE_FIRST, "quantity": 4, "fulfilledQuantity": "junk"}
    assert ofm.line_quantity_violations({"lineItems": [junk_line]}, LINE_FIRST, 4) is None


def test_apply_line_fulfillment_increments_and_keeps_both_bounds() -> None:
    original_lines = [dict(line) for line in ORDER_ROW["lineItems"]]
    moved = ofm.apply_line_fulfillment(ORDER_ROW, LINE_FIRST, 2)
    assert moved == [
        {"lineItemId": LINE_FIRST, "quantity": 5, "fulfilledQuantity": 5},
        {"lineItemId": LINE_SECOND, "quantity": 2},
    ]
    assert ORDER_ROW["lineItems"] == original_lines
    reversed_back = ofm.apply_line_fulfillment(ORDER_ROW, LINE_FIRST, -3)
    assert reversed_back[0]["fulfilledQuantity"] == 0
    for delta in (-4, 3):
        with pytest.raises(AppError) as caught:
            ofm.apply_line_fulfillment(ORDER_ROW, LINE_FIRST, delta)
        assert caught.value.error_code is ErrorCode.CONFLICT
        assert "line item" in str(caught.value.message)
    with pytest.raises(AppError) as caught:
        ofm.apply_line_fulfillment(ORDER_ROW, LINE_MISSING, 1)
    assert caught.value.error_code is ErrorCode.CONFLICT
    for delta in (0, "two", 1.5):
        with pytest.raises(AppError) as caught:
            ofm.apply_line_fulfillment(ORDER_ROW, LINE_FIRST, delta)
        assert caught.value.error_code is ErrorCode.INVALID_INPUT


def test_apply_line_fulfillment_copies_lines_so_nothing_shared_is_writable() -> None:
    row: Dict[str, Any] = {"lineItems": ["junk", dict(ORDER_ROW["lineItems"][1])]}
    moved: List[Dict[str, Any]] = ofm.apply_line_fulfillment(row, LINE_SECOND, 1)
    assert moved == [{"lineItemId": LINE_SECOND, "quantity": 2, "fulfilledQuantity": 1}]
    moved[0]["fulfilledQuantity"] = 99
    assert row["lineItems"][1] == {"lineItemId": LINE_SECOND, "quantity": 2}


def test_the_version_condition_carries_the_pre_wave_3_disjunction_and_the_order_key() -> None:
    zero = ofm.fulfillment_version_condition(0)
    assert zero == {
        "ConditionExpression": (
            "(attribute_not_exists(#fulfillmentVersion) OR #fulfillmentVersion = :expectedFulfillmentVersion)"
            " AND attribute_exists(#orderId)"
        ),
        "ExpressionAttributeNames": {"#fulfillmentVersion": "fulfillmentVersion", "#orderId": "orderId"},
        "ExpressionAttributeValues": {":expectedFulfillmentVersion": {"N": "0"}},
    }
    seventh = ofm.fulfillment_version_condition(7)
    assert seventh == {
        "ConditionExpression": "#fulfillmentVersion = :expectedFulfillmentVersion AND attribute_exists(#orderId)",
        "ExpressionAttributeNames": {"#fulfillmentVersion": "fulfillmentVersion", "#orderId": "orderId"},
        "ExpressionAttributeValues": {":expectedFulfillmentVersion": {"N": "7"}},
    }


def test_the_order_update_action_refuses_a_version_its_snapshot_does_not_carry() -> None:
    legacy_row = {
        "campaignId": CAMPAIGN,
        "orderId": ORDER,
        "unitCampaignId": UNIT_CAMPAIGN,
        "orderDate": "2026-10-01T12:00:00+00:00",
        "lineItems": [{"lineItemId": LINE_FIRST, "quantity": 5}],
    }
    moved = ofm.apply_line_fulfillment(legacy_row, LINE_FIRST, 2)

    with pytest.raises(AppError) as caught:
        ofm.order_fulfillment_update_action(order=legacy_row, line_items=moved, expected_version=1, occurred_at=NOW)
    assert caught.value.error_code == ErrorCode.CONFLICT
    assert caught.value.details == {"subcode": "VERSION_MISMATCH"}

    _, update = ofm.order_fulfillment_update_action(
        order=legacy_row, line_items=moved, expected_version=0, occurred_at=NOW
    )
    assert update["ExpressionAttributeValues"][":nextFulfillmentVersion"] == {"N": "1"}


def test_the_line_wire_encoder_keeps_every_type_the_js_write_path_stored() -> None:
    assert ofm.wire_line_item_value(Decimal("3.50")) == {"N": "3.50"}
    assert ofm.wire_line_item_value(4) == {"N": "4"}
    assert ofm.wire_line_item_value(19.99) == {"N": "19.99"}
    assert ofm.wire_line_item_value(0.0001) == {"N": "0.0001"}
    assert ofm.wire_line_item_value(True) == {"BOOL": True}
    assert ofm.wire_line_item_value(None) == {"NULL": True}
    assert ofm.wire_line_item_value(LINE_FIRST) == {"S": LINE_FIRST}


def test_the_line_list_is_a_list_of_maps_under_one_attribute() -> None:
    encoded = ofm.wire_line_items(
        [{"lineItemId": LINE_FIRST, "quantity": 5, "pricePerUnit": Decimal("3.50"), "fulfilledQuantity": 1}]
    )
    assert list(encoded) == ["L"]
    (only,) = encoded["L"]
    attributes = only["M"]
    assert attributes["lineItemId"] == {"S": LINE_FIRST}
    assert attributes["pricePerUnit"] == {"N": "3.50"}
    assert attributes["quantity"] == {"N": "5"}
    assert attributes["fulfilledQuantity"] == {"N": "1"}


def test_js_minted_long_campaign_and_order_ids_pass_the_fulfillment_validator() -> None:
    # AppSync JS create_campaign_fn/create_order_fn mint campaignId/orderId from a
    # profile UUID plus a 1-128-char safe idempotency key (179/213 chars); the Python
    # fulfillment validator must accept them so fulfill/reverse do not reject every
    # campaign created via "Create & join campaign".
    profile_uuid = "u" * 36  # stand-in for crypto.randomUUID() output
    safe_key = "k" * 128
    bare = f"IDEM-{profile_uuid}-{safe_key}"  # 170 chars, carries no "#" segment
    campaign_id = f"CAMPAIGN#{bare}"  # 179 chars
    order_id = f"ORDER#{bare}#{profile_uuid}"  # 213 chars
    item = _fulfillment(order_id=order_id, campaign_id=campaign_id)
    assert item["pk"] == order_id
    assert item["orderId"] == order_id
    assert item["campaignId"] == campaign_id


def test_long_id_bounds_across_validators_and_boundary_rejections() -> None:
    from src.utils import inventory_models as inv
    from src.utils import show_and_sell_finalization_models as fm
    from src.utils import show_and_sell_models as ssm
    from src.utils import unit_campaign_models as ucm

    profile_uuid = "u" * 36
    safe_key = "k" * 128
    bare = f"IDEM-{profile_uuid}-{safe_key}"
    long_campaign_id = f"CAMPAIGN#{bare}"  # 179 chars
    long_order_id = f"ORDER#{bare}#{profile_uuid}"  # 213 chars
    too_long_campaign_id = f"CAMPAIGN#{'c' * 172}"  # 181 chars (> 180)
    too_long_order_id = f"ORDER#{'o' * 215}"  # 221 chars (> 220)
    too_long_other_id = "x" * 101  # > MAX_ID_LENGTH (100)

    # Order fulfillment partition key and inventory movement links accept 213-char orderId.
    assert ofm.fulfillment_partition_key(long_order_id) == long_order_id
    movement = inv.build_inventory_movement_item(
        movement_id=MOVEMENT,
        unit_campaign_id=UNIT_CAMPAIGN,
        product_id=PRODUCT,
        movement_type=inv.INDIVIDUAL_FULFILL,
        actor_account_id="acct-1",
        occurred_at=NOW,
        idempotency_key="idem-mov",
        order_id=long_order_id,
        fulfillment_id=FULFILLMENT,
        kernel_physical_delta=-1,
    )
    assert movement["orderId"] == long_order_id

    # Scout custody balance accepts 179-char campaignId and rejects 181-char campaignId.
    custody = inv.build_scout_custody_balance_item(
        unit_campaign_id=UNIT_CAMPAIGN,
        product_id=PRODUCT,
        profile_id=PROFILE,
        campaign_id=long_campaign_id,
        with_scout_qty=2,
        now_iso=NOW,
    )
    assert custody["campaignId"] == long_campaign_id

    # Unit campaign membership & guard items accept 179-char campaignId.
    membership = ucm.build_membership_item(
        unit_campaign_id=UNIT_CAMPAIGN,
        unit_id=UNIT,
        campaign_id=long_campaign_id,
        profile_id=PROFILE,
        joined_by_account_id="acct-1",
        now_iso=NOW,
    )
    assert membership["campaignId"] == long_campaign_id
    guard = ucm.build_membership_guard_item(
        campaign_id=long_campaign_id,
        profile_id=PROFILE,
        active_unit_campaign_id=UNIT_CAMPAIGN,
        unit_id=UNIT,
        membership_version=1,
        now_iso=NOW,
    )
    assert guard["campaignId"] == long_campaign_id
    assert guard["pk"].endswith(long_campaign_id)

    # Show & Sell signup item accepts 179-char campaignId.
    signup = ssm.build_show_and_sell_signup_item(
        event={"showAndSellId": "ev-1", "unitCampaignId": UNIT_CAMPAIGN},
        slot_id="slot-1",
        profile_id=PROFILE,
        campaign_id=long_campaign_id,
        signed_up_by_account_id="acct-1",
        now_iso=NOW,
    )
    assert signup["campaignId"] == long_campaign_id

    # Finalization key, snapshot, credit, and total rows accept 179-char campaignId.
    assert long_campaign_id in fm.total_key(UNIT_CAMPAIGN, long_campaign_id)["pk"]
    snapshot = fm.build_work_snapshot_row(
        finalization_id="fin-1",
        show_and_sell_id="ev-1",
        slot_id="slot-1",
        profile_id=PROFILE,
        campaign_id=long_campaign_id,
        actual_minutes=30,
        source_signup_version=1,
    )
    assert snapshot["campaignId"] == long_campaign_id
    credit = fm.build_credit_row(
        finalization={"finalizationId": "fin-1", "showAndSellId": "ev-1", "unitCampaignId": UNIT_CAMPAIGN},
        campaign_id=long_campaign_id,
        profile_id=PROFILE,
        actual_minutes=30,
        base_amount_cents=100,
        rounding_credit_cents=0,
        created_at=NOW,
        updated_at=NOW,
    )
    assert credit["campaignId"] == long_campaign_id
    total = fm.build_total_row(
        campaign_id=long_campaign_id,
        profile_id=PROFILE,
        unit_campaign_id=UNIT_CAMPAIGN,
        approved_amount_cents=100,
        version=1,
        updated_at=NOW,
    )
    assert total["campaignId"] == long_campaign_id

    # Over-length orderId (221) and campaignId (181) still fail with INVALID_INPUT.
    for fn in (
        lambda: ofm.fulfillment_partition_key(too_long_order_id),
        lambda: _fulfillment(order_id=too_long_order_id),
        lambda: inv.build_inventory_movement_item(
            movement_id=MOVEMENT,
            unit_campaign_id=UNIT_CAMPAIGN,
            product_id=PRODUCT,
            movement_type=inv.INDIVIDUAL_FULFILL,
            actor_account_id="acct-1",
            occurred_at=NOW,
            idempotency_key="idem-mov",
            order_id=too_long_order_id,
            fulfillment_id=FULFILLMENT,
            kernel_physical_delta=-1,
        ),
        lambda: _fulfillment(campaign_id=too_long_campaign_id),
        lambda: inv.build_scout_custody_balance_item(
            unit_campaign_id=UNIT_CAMPAIGN,
            product_id=PRODUCT,
            profile_id=PROFILE,
            campaign_id=too_long_campaign_id,
            with_scout_qty=1,
            now_iso=NOW,
        ),
        lambda: ucm.build_membership_item(
            unit_campaign_id=UNIT_CAMPAIGN,
            unit_id=UNIT,
            campaign_id=too_long_campaign_id,
            profile_id=PROFILE,
            joined_by_account_id="acct-1",
            now_iso=NOW,
        ),
        lambda: ucm.build_membership_guard_item(
            campaign_id=too_long_campaign_id,
            profile_id=PROFILE,
            active_unit_campaign_id=UNIT_CAMPAIGN,
            unit_id=UNIT,
            membership_version=1,
            now_iso=NOW,
        ),
        lambda: ssm.build_show_and_sell_signup_item(
            event={"showAndSellId": "ev-1", "unitCampaignId": UNIT_CAMPAIGN},
            slot_id="slot-1",
            profile_id=PROFILE,
            campaign_id=too_long_campaign_id,
            signed_up_by_account_id="acct-1",
            now_iso=NOW,
        ),
        lambda: fm.total_key(UNIT_CAMPAIGN, too_long_campaign_id),
        lambda: fm.build_work_snapshot_row(
            finalization_id="fin-1",
            show_and_sell_id="ev-1",
            slot_id="slot-1",
            profile_id=PROFILE,
            campaign_id=too_long_campaign_id,
            actual_minutes=30,
            source_signup_version=1,
        ),
        lambda: fm.build_credit_row(
            finalization={"finalizationId": "fin-1", "showAndSellId": "ev-1", "unitCampaignId": UNIT_CAMPAIGN},
            campaign_id=too_long_campaign_id,
            profile_id=PROFILE,
            actual_minutes=30,
            base_amount_cents=100,
            rounding_credit_cents=0,
            created_at=NOW,
            updated_at=NOW,
        ),
        lambda: fm.build_total_row(
            campaign_id=too_long_campaign_id,
            profile_id=PROFILE,
            unit_campaign_id=UNIT_CAMPAIGN,
            approved_amount_cents=100,
            version=1,
            updated_at=NOW,
        ),
        # Non-order/non-campaign IDs stay capped at MAX_ID_LENGTH (100).
        lambda: _fulfillment(profile_id=too_long_other_id),
        lambda: _fulfillment(product_id=too_long_other_id),
        lambda: _fulfillment(line_item_id=too_long_other_id),
        lambda: _fulfillment(fulfillment_id=too_long_other_id),
        lambda: _fulfillment(unit_campaign_id=too_long_other_id),
        lambda: inv.build_scout_custody_balance_item(
            unit_campaign_id=UNIT_CAMPAIGN,
            product_id=PRODUCT,
            profile_id=too_long_other_id,
            campaign_id=CAMPAIGN,
            with_scout_qty=1,
            now_iso=NOW,
        ),
        lambda: inv.build_inventory_movement_item(
            movement_id=MOVEMENT,
            unit_campaign_id=UNIT_CAMPAIGN,
            product_id=PRODUCT,
            movement_type=inv.INDIVIDUAL_FULFILL,
            actor_account_id="acct-1",
            occurred_at=NOW,
            idempotency_key="idem-mov",
            order_id=ORDER,
            fulfillment_id=too_long_other_id,
            kernel_physical_delta=-1,
        ),
        lambda: ucm.build_membership_item(
            unit_campaign_id=too_long_other_id,
            unit_id=UNIT,
            campaign_id=CAMPAIGN,
            profile_id=PROFILE,
            joined_by_account_id="acct-1",
            now_iso=NOW,
        ),
        lambda: ssm.build_show_and_sell_signup_item(
            event={"showAndSellId": "ev-1", "unitCampaignId": UNIT_CAMPAIGN},
            slot_id="slot-1",
            profile_id=too_long_other_id,
            campaign_id=CAMPAIGN,
            signed_up_by_account_id="acct-1",
            now_iso=NOW,
        ),
        lambda: fm.total_key(too_long_other_id, CAMPAIGN),
    ):
        with pytest.raises(AppError) as exc:
            fn()
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
