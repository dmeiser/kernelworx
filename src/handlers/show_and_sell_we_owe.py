from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence

from . import unit_common as _uc
from .show_and_sell_common import sale_sections, section_balance

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.show_and_sell_sale_models import WeOweFulfillmentTarget, WeOweTarget

AppError = _uc.AppError
show_and_sell_sale_models = _uc.show_and_sell_sale_models
ErrorCode = _uc.ErrorCode
IdempotentMutationRunner = _uc.IdempotentMutationRunner
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
WritePlan = _uc.WritePlan
campaign_admin_guard = _uc.campaign_admin_guard
idempotency_key = _uc.idempotency_key
number = _uc.number
once = _uc.once
optional_argument = _uc.optional_argument
query_argument = _uc.query_argument
replay = _uc.replay
require_input = _uc.require_input
require_unit_admin_or_not_found = _uc.require_unit_admin_or_not_found
resource_id = _uc.resource_id
get_logger = _uc.get_logger
inventory_models = _uc.inventory_models
cursor_scope = _uc.cursor_scope
paginate_keyset_page = _uc.paginate_keyset_page
position_payload = _uc.position_payload
show_and_sell_marker = _uc.show_and_sell_marker
tables = _uc.tables
unit_campaign_models = _uc.unit_campaign_models
utc_now_iso = _uc.utc_now_iso
wire_key = _uc.wire_key
wire_value = _uc.wire_value

WE_OWE_OBLIGATION_FIELD = "weOweObligation"


WE_OWE_OBLIGATIONS_FIELD = "weOweObligations"


SET_WE_OWE_RESERVATION_FIELD = "setWeOweReservation"


FULFILL_WE_OWE_FIELD = "fulfillWeOwe"


WE_OWE_ID_ARGUMENT = "weOweId"


_WE_OWE_FILTER_ORDER: tuple[str, ...] = ("status", "showAndSellId", "productId", "buyerName", "buyerNamePrefix")


def _we_owe_row_for_admin(we_owe_id: str, caller_id: str) -> Dict[str, Any]:
    row: Dict[str, Any] = show_and_sell_sale_models.load_we_owe_by_id_or_not_found(we_owe_id)
    try:
        campaign = unit_campaign_models.load_unit_campaign_or_not_found(
            str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
        )
    except AppError as refused:
        if refused.error_code == ErrorCode.NOT_FOUND:
            raise AppError(ErrorCode.NOT_FOUND, "We Owe obligation not found") from None
        raise
    require_unit_admin_or_not_found(caller_id, str(campaign["unitId"]), "We Owe obligation not found")
    return row


def _obligation_detail(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "obligation": show_and_sell_sale_models.we_owe_payload(row),
        "fulfillments": [
            show_and_sell_sale_models.we_owe_fulfillment_payload(record)
            for record in show_and_sell_sale_models.we_owe_fulfillment_history(
                str(row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
                str(row[show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE]),
            )
        ],
    }


def we_owe_obligation(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    we_owe_id = show_and_sell_sale_models.normalize_we_owe_id(query_argument(event, WE_OWE_ID_ARGUMENT))
    return _obligation_detail(_we_owe_row_for_admin(we_owe_id, caller_id))


def _we_owe_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    raw_status = optional_argument(event, "status")
    values["status"] = None if raw_status is None else show_and_sell_sale_models.normalize_we_owe_status(raw_status)
    for name in (SHOW_AND_SELL_ID_ARGUMENT, "productId"):
        raw = optional_argument(event, name)
        values[name] = None if raw is None else inventory_models.normalize_inventory_id(raw, name)
    for name in ("buyerName", "buyerNamePrefix"):
        raw = optional_argument(event, name)
        values[name] = None if raw is None else show_and_sell_sale_models.normalize_buyer_name_filter(raw, name)
    return values


def _we_owe_link_match(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    return all(
        filters[name] is None or str(row.get(name) or "") == str(filters[name])
        for name in (SHOW_AND_SELL_ID_ARGUMENT, "productId")
    )


def _we_owe_buyer_match(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    name = str(row.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE) or "")
    exact = filters["buyerName"]
    if exact is not None and name != str(exact):
        return False
    prefix = filters["buyerNamePrefix"]
    return prefix is None or name.casefold().startswith(str(prefix).casefold())


def _we_owe_filter_match(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    return _we_owe_link_match(row, filters) and _we_owe_buyer_match(row, filters)


def _we_owe_key(row: Mapping[str, Any]) -> List[Any]:
    is_open = (
        str(row.get(show_and_sell_sale_models.STATUS_ATTRIBUTE) or "") == show_and_sell_sale_models.WE_OWE_STATUS_OPEN
    )
    return [
        0 if is_open else 1,
        str(row.get(show_and_sell_sale_models.CREATED_AT_ATTRIBUTE) or ""),
        str(row.get(show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE) or ""),
    ]


def _we_owe_after_boundary(candidate: Sequence[Any], boundary: Sequence[Any]) -> bool:
    if (
        len(boundary) != 3
        or type(boundary[0]) is not int
        or not isinstance(boundary[1], str)
        or not isinstance(boundary[2], str)
    ):
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    if candidate[0] != boundary[0]:
        return bool(candidate[0] > boundary[0])
    return bool((candidate[1], candidate[2]) < (boundary[1], boundary[2]))


def we_owe_obligations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    # Uses keyset pagination over campaign_we_owe_rows: the contract requires
    # OPEN-first then newest-first (createdAt desc, weOweId desc) with no
    # createdAt GSI, and both status partitions must be verified against the
    # base table with ConsistentRead=True to prevent lagging-index omissions.
    campaign = campaign_admin_guard(event, caller_id, "unitCampaignId")
    campaign_id = str(campaign["unitCampaignId"])
    filters = _we_owe_filters(event)
    rows = [
        row
        for row in show_and_sell_sale_models.campaign_we_owe_rows(campaign_id, status=filters["status"])
        if _we_owe_filter_match(row, filters)
    ]
    token = json.dumps([filters[name] for name in _WE_OWE_FILTER_ORDER], separators=(",", ":"))
    scope = cursor_scope(f"{WE_OWE_OBLIGATIONS_FIELD}#{campaign_id}#{token}")
    page = dict(
        paginate_keyset_page(
            rows,
            key_of=_we_owe_key,
            scope=scope,
            page=_uc.page_argument(event),
            after=_we_owe_after_boundary,
        )
    )
    page["items"] = [show_and_sell_sale_models.we_owe_payload(row) for row in page["items"]]
    return page


def _we_owe_position(campaign_id: str, product_id: str) -> Dict[str, Any]:
    return position_payload(campaign_id, product_id)


def _reservation_answer(stored: str) -> Dict[str, Any]:
    event_id, _, we_owe_id = stored.partition(":")
    return _write_answer(show_and_sell_sale_models.load_we_owe_or_internal(event_id, we_owe_id), position=True)


def _write_answer(
    row: Mapping[str, Any], *, position: bool, fulfillment: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    answer: Dict[str, Any] = {"obligation": show_and_sell_sale_models.we_owe_payload(row)}
    if fulfillment is not None:
        answer["fulfillment"] = fulfillment
    if position:
        answer["inventoryPosition"] = _we_owe_position(
            str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
            str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]),
        )
    return answer


def _stage_reservation_writes(
    plan: Any,
    row: Mapping[str, Any],
    target: WeOweTarget,
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> None:
    product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
    campaign_id = str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    we_owe_id = str(row[show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE])
    delta = target.reserved_qty - int(row[show_and_sell_sale_models.RESERVED_QTY_ATTRIBUTE])
    if not delta:
        return
    balance = section_balance(sections[product_id])
    expected = number(balance[inventory_models.VERSION_ATTRIBUTE]) if balance is not None else 0
    plan.add(
        *inventory_models.inventory_balance_delta_action(
            unit_campaign_id=campaign_id,
            product_id=product_id,
            existing=balance,
            expected_version=expected,
            sold_possession_delta=delta,
            now_iso=now_iso,
        )
    )
    common = {
        "unit_campaign_id": campaign_id,
        "product_id": product_id,
        "we_owe_id": we_owe_id,
        "inventory_version": expected + 1,
        "actor_account_id": caller_id,
        "occurred_at": now_iso,
        "idempotency_key": idempotency_key,
    }
    if delta > 0:
        plan.add(*show_and_sell_sale_models.we_owe_reserve_movement_action(reserve_qty=delta, **common))
    else:
        plan.add(*show_and_sell_sale_models.we_owe_release_movement_action(release_qty=-delta, **common))


def set_we_owe_reservation(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    we_owe_id = show_and_sell_sale_models.normalize_we_owe_id(resource_id(payload, WE_OWE_ID_ARGUMENT))
    expected_version = _uc.expected_version(payload)

    row = _we_owe_row_for_admin(we_owe_id, caller_id)
    event_id = str(row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(
        caller_id=caller_id, operation=SET_WE_OWE_RESERVATION_FIELD, scope=we_owe_id, idempotency_key=key
    )
    replayed = replay(runner, keys, fingerprint, SET_WE_OWE_RESERVATION_FIELD, _reservation_answer)
    if replayed is not None:
        return replayed

    show_and_sell_sale_models.require_we_owe_version(row, expected_version)
    sections = sale_sections(campaign_id, [product_id])
    target = show_and_sell_sale_models.we_owe_reservation_targets(
        row,
        payload.get(show_and_sell_sale_models.TARGET_RESERVED_QTY_ARGUMENT),
        unassigned_qty=inventory_models.unassigned_kernel_qty(
            section_balance(sections[product_id]), sections[product_id]["allocations"]
        ),
    )

    now_iso = utc_now_iso()
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=f"{event_id}:{we_owe_id}")
    if target.changed:
        plan.add(*show_and_sell_sale_models.we_owe_update_action(row=row, target=target, updated_at=now_iso))
    else:
        plan.add(
            "ConditionCheck",
            {
                "TableName": tables.show_and_sells.table_name,
                "Key": wire_key(show_and_sell_sale_models.we_owe_key(event_id, we_owe_id)),
                "ConditionExpression": "#version = :expectedVersion",
                "ExpressionAttributeNames": {"#version": show_and_sell_sale_models.VERSION_ATTRIBUTE},
                "ExpressionAttributeValues": {":expectedVersion": wire_value(expected_version)},
                "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
            },
        )
    _stage_reservation_writes(plan, row, target, sections, caller_id, key, now_iso)

    build_result = once(lambda: _reservation_answer(f"{event_id}:{we_owe_id}"))
    outcome = runner.execute(
        keys,
        plan,
        operation=SET_WE_OWE_RESERVATION_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{we_owe_id}",
        load_result=_reservation_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "We Owe reservation set",
        we_owe_id=we_owe_id,
        caller_id=caller_id,
        reserved_qty=target.reserved_qty,
        released_qty=target.release_qty,
    )
    return answer


def _stage_fulfillment_writes(
    plan: Any,
    row: Mapping[str, Any],
    plan_target: WeOweFulfillmentTarget,
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> None:
    product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
    campaign_id = str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    we_owe_id = str(row[show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE])
    movement_id = plan_target.inventory_movement_id
    plan.add(
        *show_and_sell_sale_models.put_we_owe_fulfillment_action(
            show_and_sell_sale_models.build_we_owe_fulfillment_item(
                show_and_sell_id=str(row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
                we_owe_id=we_owe_id,
                fulfillment_id=plan_target.fulfillment_id,
                quantity=plan_target.quantity,
                source=plan_target.source,
                actor_account_id=caller_id,
                now_iso=now_iso,
                inventory_movement_id=movement_id,
            )
        )
    )
    if movement_id is None:
        return
    balance = section_balance(sections[product_id])
    expected = number(balance[inventory_models.VERSION_ATTRIBUTE]) if balance is not None else 0
    plan.add(
        *inventory_models.inventory_balance_delta_action(
            unit_campaign_id=campaign_id,
            product_id=product_id,
            existing=balance,
            expected_version=expected,
            kernel_physical_delta=plan_target.kernel_physical_delta,
            sold_possession_delta=plan_target.sold_possession_delta,
            now_iso=now_iso,
        )
    )
    plan.add(
        *show_and_sell_sale_models.we_owe_fulfill_movement_action(
            unit_campaign_id=campaign_id,
            product_id=product_id,
            we_owe_id=we_owe_id,
            fulfillment_id=plan_target.fulfillment_id,
            movement_id=movement_id,
            quantity=plan_target.quantity,
            inventory_version=expected + 1,
            actor_account_id=caller_id,
            occurred_at=now_iso,
            idempotency_key=idempotency_key,
        )
    )


def _fulfill_answer(stored: str) -> Dict[str, Any]:
    event_id, we_owe_id, fulfillment_id = stored.split(":")
    row = show_and_sell_sale_models.load_we_owe_or_internal(event_id, we_owe_id)
    record = show_and_sell_sale_models.load_we_owe_fulfillment_or_internal(event_id, we_owe_id, fulfillment_id)
    return _write_answer(
        row,
        position=record[show_and_sell_sale_models.FULFILLMENT_SOURCE_ATTRIBUTE]
        == show_and_sell_sale_models.WE_OWE_SOURCE_KERNEL,
        fulfillment=show_and_sell_sale_models.we_owe_fulfillment_payload(record),
    )


def fulfill_we_owe(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    we_owe_id = show_and_sell_sale_models.normalize_we_owe_id(resource_id(payload, WE_OWE_ID_ARGUMENT))
    expected_version = _uc.expected_version(payload)

    row = _we_owe_row_for_admin(we_owe_id, caller_id)
    event_id = str(row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(
        caller_id=caller_id, operation=FULFILL_WE_OWE_FIELD, scope=we_owe_id, idempotency_key=key
    )
    replayed = replay(runner, keys, fingerprint, FULFILL_WE_OWE_FIELD, _fulfill_answer)
    if replayed is not None:
        return replayed

    show_and_sell_sale_models.require_we_owe_version(row, expected_version)
    plan_target = show_and_sell_sale_models.we_owe_fulfillment_targets(
        row,
        payload.get(show_and_sell_sale_models.FULFILLMENT_QTY_ATTRIBUTE),
        payload.get(show_and_sell_sale_models.FULFILLMENT_SOURCE_ATTRIBUTE),
    )
    sections = sale_sections(campaign_id, [product_id]) if plan_target.inventory_movement_id is not None else {}

    now_iso = utc_now_iso()
    result_id = f"{event_id}:{we_owe_id}:{plan_target.fulfillment_id}"
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=result_id)
    plan.add(
        *show_and_sell_sale_models.we_owe_update_action(
            row=row,
            target=plan_target.target,
            updated_at=now_iso,
            fulfilled_qty=plan_target.target.fulfilled_qty,
        )
    )
    _stage_fulfillment_writes(plan, row, plan_target, sections, caller_id, key, now_iso)

    build_result = once(lambda: _fulfill_answer(result_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=FULFILL_WE_OWE_FIELD,
        fingerprint=fingerprint,
        result_id=result_id,
        load_result=_fulfill_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "We Owe obligation fulfilled",
        we_owe_id=we_owe_id,
        caller_id=caller_id,
        quantity=plan_target.quantity,
        source=plan_target.source,
        status=plan_target.target.status,
    )
    return answer
