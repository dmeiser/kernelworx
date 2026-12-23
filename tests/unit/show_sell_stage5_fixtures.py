from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from src.handlers.inventory_operations import (
    RECORD_RECEIPT_FIELD,
)
from src.handlers.show_and_sell_operations import (
    ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
    CONFIRM_WORK_FIELD,
    CREATE_SALE_FIELD,
    CREATE_SHOW_AND_SELL_FIELD,
    FINALIZE_SHOW_AND_SELL_FIELD,
    FULFILL_WE_OWE_FIELD,
    REOPEN_SHOW_AND_SELL_FIELD,
    UPDATE_ROUNDING_DRAFT_FIELD,
    VOID_SALE_FIELD,
)
from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from src.utils.dynamodb import tables
from tests.unit.show_sell_fixtures import (
    PROFILES,
    account_id,
    catalog_item,
    dispatch_unit_event,
    grant_item,
    join_code_pointer_item,
    unit_campaign_item,
    unit_campaign_membership_item,
    unit_item,
    unit_operation_event,
)

_KEY_LIMIT = 128

ADMIN = "Avery"
SCOUT_A = "Devon"
SCOUT_B = "Blake"
SCOUT_C = "Emery"


def _new_run_id() -> str:
    return uuid.uuid4().hex[:8]


@dataclass(frozen=True)
class FinalizationLane:
    data_id: str
    t0: datetime
    run_id: str = ""
    prices: Tuple[Decimal, Decimal] = (Decimal("25.00"), Decimal("25.00"))

    @classmethod
    def new(cls, scenario: str, *, run_id: Optional[str] = None) -> "FinalizationLane":
        run = run_id or _new_run_id()
        return cls(
            data_id=f"{run}-{scenario}"[:60],
            t0=datetime.now(timezone.utc).replace(microsecond=0),
            run_id=run,
        )

    @property
    def pack(self) -> str:
        return f"unit-{self.data_id}-pack-4410"

    @property
    def catalog_id(self) -> str:
        return f"CATALOG#finalization-{self.data_id}"

    @property
    def product_a(self) -> str:
        return f"{self.catalog_id}#popcorn-a"

    @property
    def product_b(self) -> str:
        return f"{self.catalog_id}#popcorn-b"

    @property
    def products(self) -> Dict[str, Tuple[str, Decimal]]:
        price_a, price_b = self.prices
        return {
            self.product_a: (f"Popcorn A {self.data_id}", price_a),
            self.product_b: (f"Popcorn B {self.data_id}", price_b),
        }

    @property
    def lane_campaign(self) -> str:
        return f"uc-{self.data_id}-finalizing"

    @property
    def canary_campaign(self) -> str:
        return f"uc-{self.data_id}-canary"

    @property
    def unit_campaigns(self) -> Dict[str, str]:
        return {
            self.lane_campaign: f"Finalizing {self.data_id}",
            self.canary_campaign: f"Canary {self.data_id}",
        }

    def event_id(self, label: str) -> str:
        return f"SSE#{self.data_id}-{label}"

    def location(self, label: str) -> str:
        return f"{label} {self.data_id}"

    def slot_id(self, label: str) -> str:
        return f"slot-{self.data_id}-{label}"

    def moment(self, step: int) -> str:
        return (self.t0 + timedelta(minutes=step)).isoformat()

    def key(self, label: str) -> str:
        return f"{self.data_id}-{label}"[:_KEY_LIMIT]


DEFAULT_LANE = FinalizationLane(data_id="fin6lane", t0=datetime(2026, 11, 7, 8, 0, tzinfo=timezone.utc))


def _join_code(campaign_id: str, lane: FinalizationLane) -> str:
    return hashlib.sha256(f"join-code|{campaign_id}".encode()).hexdigest()[:16]


def seed_finalization_lane(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    *,
    lane: FinalizationLane = DEFAULT_LANE,
) -> Dict[str, List[Dict[str, Any]]]:
    written: Dict[str, List[Dict[str, Any]]] = {"units": [], "unit_campaigns": [], "catalogs": []}
    metadata = unit_item(
        lane.pack,
        "Pack",
        4410,
        "Aurora",
        "CO",
        split_default=ssm.SPLIT_METHOD_EQUAL,
        display_name=f"Pack 4410 {lane.data_id}",
        created_by=account_id(ADMIN),
        admin_count=1,
    )
    units_table.put_item(Item=metadata)
    written["units"].append(metadata)
    grant = grant_item(lane.pack, ADMIN, created_by=ADMIN)
    units_table.put_item(Item=grant)
    written["units"].append(grant)

    for campaign_id, campaign_name in lane.unit_campaigns.items():
        code = _join_code(campaign_id, lane)
        item = unit_campaign_item(
            campaign_id,
            unit_id=lane.pack,
            campaign_name=campaign_name,
            campaign_year=2026,
            catalog_id=lane.catalog_id,
            join_code=code,
            created_by=ADMIN,
        )
        unit_campaigns_table.put_item(Item=item)
        written["unit_campaigns"].append(item)
        pointer = join_code_pointer_item(code, campaign_id)
        unit_campaigns_table.put_item(Item=pointer)
        written["unit_campaigns"].append(pointer)

    for scout in (SCOUT_A, SCOUT_B, SCOUT_C):
        membership = unit_campaign_membership_item(
            lane.lane_campaign,
            lane.pack,
            str(PROFILES[scout]["campaignId"]),
            str(PROFILES[scout]["profileId"]),
            joined_by=scout,
        )
        unit_campaigns_table.put_item(Item=membership)
        written["unit_campaigns"].append(membership)

    catalog = catalog_item(
        lane.catalog_id,
        f"Finalization Catalog {lane.data_id}",
        owner=ADMIN,
        products=[
            {
                "productId": product_id,
                "productName": name,
                "description": f"Finalization catalog product {index}",
                "price": price,
                "sortOrder": index,
            }
            for index, (product_id, (name, price)) in enumerate(lane.products.items(), start=1)
        ],
    )
    catalogs_table.put_item(Item=catalog)
    written["catalogs"].append(catalog)
    return written


def _call(
    field: str,
    caller: Optional[str],
    *,
    mutation: Optional[Dict[str, Any]] = None,
    arguments: Optional[Dict[str, Any]] = None,
) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, input=mutation, arguments=arguments), None)


def _ok(payload: Any) -> Dict[str, Any]:
    failed = isinstance(payload, dict) and payload.get("__isError")
    assert not failed, f"expected a success payload, got {payload!r}"
    return payload


def _idem(lane: FinalizationLane, label: str) -> Dict[str, Any]:
    return {"idempotency": {"idempotencyKey": lane.key(label)}}


def _version(expected: int) -> Dict[str, Any]:
    return {"version": {"expectedVersion": expected}}


def event_version(event_id: str) -> int:
    return int(ssm.load_show_and_sell_or_not_found(event_id)[ssm.VERSION_ATTRIBUTE])


def create_past_event(
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    label: str = "morning",
    caller: str = ADMIN,
    split: str = ssm.SPLIT_METHOD_EQUAL,
    we_owe: bool = False,
    start_step: int = -120,
    end_step: int = -60,
) -> str:
    mutation = {
        "unitCampaignId": lane.lane_campaign,
        "locationName": lane.location(label),
        "startAt": lane.moment(start_step),
        "endAt": lane.moment(end_step),
        "splitMethod": split,
        "weOweEnabled": we_owe,
        **_idem(lane, f"create-{label}"),
    }
    answer = _ok(_call(CREATE_SHOW_AND_SELL_FIELD, caller, mutation=mutation))
    return str(answer[ssm.SHOW_AND_SELL_ID_ATTRIBUTE])


def receive_stock(
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    product_a: int = 4,
    product_b: int = 0,
    caller: str = ADMIN,
) -> None:
    for label, product_id, quantity in (("a", lane.product_a, product_a), ("b", lane.product_b, product_b)):
        if quantity <= 0:
            continue
        _ok(
            _call(
                RECORD_RECEIPT_FIELD,
                caller,
                mutation={
                    "unitCampaignId": lane.lane_campaign,
                    "productId": product_id,
                    "quantity": quantity,
                    **_idem(lane, f"receipt-{label}-{quantity}"),
                },
            )
        )


def assign(
    event_id: str,
    targets: Dict[str, int],
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    caller: str = ADMIN,
    label: str = "assign",
) -> Dict[str, Any]:
    mutation = {
        "showAndSellId": event_id,
        "items": [{"productId": product_id, "quantity": quantity} for product_id, quantity in targets.items()],
        **_version(event_version(event_id)),
        **_idem(lane, label),
    }
    return _ok(_call(ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD, caller, mutation=mutation))


def arrange_confirmed_work(
    event_id: str,
    minutes: Dict[str, int],
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    label: str = "morning",
    show_and_sells_table: Any = None,
    caller: str = ADMIN,
    start_step: int = -120,
    end_step: int = -60,
) -> Dict[str, Any]:
    table = show_and_sells_table or tables.show_and_sells
    event_row = ssm.load_show_and_sell_or_not_found(event_id)
    slot_id = lane.slot_id(label)
    table.put_item(
        Item=ssm.build_show_and_sell_slot_item(
            event=event_row,
            slot_id=slot_id,
            start_at=lane.moment(start_step),
            end_at=lane.moment(end_step),
            capacity=max(1, len(minutes)),
            now_iso=lane.moment(-180),
            label=f"{label} slot {lane.data_id}",
        )
    )
    for scout in minutes:
        profile_id = str(PROFILES[scout]["profileId"])
        table.put_item(
            Item=ssm.build_show_and_sell_signup_item(
                event=event_row,
                slot_id=slot_id,
                profile_id=profile_id,
                campaign_id=str(PROFILES[scout]["campaignId"]),
                signed_up_by_account_id=account_id(ADMIN),
                now_iso=lane.moment(-170),
            )
        )
        tables.unit_campaigns.put_item(
            Item=ssm.build_scout_commitment_item(
                profile_id=profile_id,
                unit_campaign_id=str(event_row[ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
                show_and_sell_id=event_id,
                slot_id=slot_id,
                start_at=lane.moment(start_step),
                end_at=lane.moment(end_step),
                now_iso=lane.moment(-170),
                version=1,
            )
        )
    mutation = {
        "showAndSellId": event_id,
        "work": [
            {"slotId": slot_id, "profileId": str(PROFILES[scout]["profileId"]), "actualMinutes": minutes}
            for scout, minutes in minutes.items()
        ],
        **_version(event_version(event_id)),
        **_idem(lane, f"work-{label}"),
    }
    return _ok(_call(CONFIRM_WORK_FIELD, caller, mutation=mutation))


def sell(
    event_id: str,
    lines: Sequence[Tuple[str, int, int]],
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    caller: str = ADMIN,
    label: str = "sale",
    method: str = "CASH",
    buyer: Optional[str] = None,
    sale_at_step: int = -70,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "showAndSellId": event_id,
        "saleAt": lane.moment(sale_at_step),
        "lineItems": [
            {"productId": product_id, "immediateQty": immediate, "weOweQty": we_owe}
            for product_id, immediate, we_owe in lines
        ],
        "paymentMethodCode": method,
        **_version(event_version(event_id)),
        **_idem(lane, label),
    }
    if buyer is not None:
        payload["buyerName"] = buyer
    return _ok(_call(CREATE_SALE_FIELD, caller, mutation=payload))


def void_sale(
    event_id: str,
    sale_id: str,
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    caller: str = ADMIN,
    label: str = "void",
    reason: str = "the buyer took the boxes back",
    expected_revision: Optional[int] = None,
) -> Dict[str, Any]:
    revision = expected_revision
    if revision is None:
        row = sm.load_sale_or_not_found(event_id, sale_id)
        revision = int(row[sm.REVISION_ATTRIBUTE])
    mutation = {
        "showAndSellId": event_id,
        "saleId": sale_id,
        "reason": reason,
        "version": {"expectedVersion": event_version(event_id)},
        "saleVersion": {"expectedVersion": revision},
        **_idem(lane, label),
    }
    return _ok(_call(VOID_SALE_FIELD, caller, mutation=mutation))


def expected_cash(event_id: str) -> int:
    preview = _ok(_call("showAndSellFinalizationPreview", ADMIN, arguments={"showAndSellId": event_id}))
    return int(preview["cashPreview"]["calculatedExpectedCents"])


def _finalize_mutation(
    event_id: str,
    lane: FinalizationLane,
    *,
    returns: Sequence[Tuple[str, int]],
    actual_cash_cents: int,
    rounding: Sequence[Tuple[str, int]] = (),
    discrepancy_explanation: Optional[str] = None,
    manual_adjustment: Optional[Tuple[int, Optional[str]]] = None,
    return_reasons: Optional[Dict[str, str]] = None,
    label: str = "approve",
) -> Dict[str, Any]:
    cash: Dict[str, Any] = {"actualCashCents": actual_cash_cents}
    if discrepancy_explanation is not None:
        cash["discrepancyExplanation"] = discrepancy_explanation
    if manual_adjustment is not None:
        cents, reason = manual_adjustment
        cash["manualAdjustmentCents"] = cents
        if reason is not None:
            cash["manualAdjustmentReason"] = reason
    return {
        "showAndSellId": event_id,
        "returns": [
            {
                "productId": product_id,
                "actualQty": quantity,
                **({"reason": (return_reasons or {})[product_id]} if (return_reasons or {}).get(product_id) else {}),
            }
            for product_id, quantity in returns
        ],
        "cash": cash,
        "roundingAssignments": [
            {"profileId": str(PROFILES[scout]["profileId"]), "cents": cents} for scout, cents in rounding
        ],
        **_version(event_version(event_id)),
        **_idem(lane, label),
    }


def approve(
    event_id: str,
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    returns: Sequence[Tuple[str, int]],
    actual_cash_cents: int,
    rounding: Sequence[Tuple[str, int]] = (),
    discrepancy_explanation: Optional[str] = None,
    manual_adjustment: Optional[Tuple[int, Optional[str]]] = None,
    return_reasons: Optional[Dict[str, str]] = None,
    label: str = "approve",
    caller: str = ADMIN,
) -> Dict[str, Any]:
    return _ok(
        _call(
            FINALIZE_SHOW_AND_SELL_FIELD,
            caller,
            mutation=_finalize_mutation(
                event_id,
                lane,
                returns=returns,
                actual_cash_cents=actual_cash_cents,
                rounding=rounding,
                discrepancy_explanation=discrepancy_explanation,
                manual_adjustment=manual_adjustment,
                return_reasons=return_reasons,
                label=label,
            ),
        )
    )


def approve_attempt(
    event_id: str,
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    returns: Sequence[Tuple[str, int]],
    actual_cash_cents: int,
    rounding: Sequence[Tuple[str, int]] = (),
    discrepancy_explanation: Optional[str] = None,
    manual_adjustment: Optional[Tuple[int, Optional[str]]] = None,
    return_reasons: Optional[Dict[str, str]] = None,
    label: str = "approve",
    caller: str = ADMIN,
) -> Any:
    return _call(
        FINALIZE_SHOW_AND_SELL_FIELD,
        caller,
        mutation=_finalize_mutation(
            event_id,
            lane,
            returns=returns,
            actual_cash_cents=actual_cash_cents,
            rounding=rounding,
            discrepancy_explanation=discrepancy_explanation,
            manual_adjustment=manual_adjustment,
            return_reasons=return_reasons,
            label=label,
        ),
    )


def reopen(
    event_id: str,
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    label: str = "reopen",
    reason: str = "a box came back after the approval",
    caller: str = ADMIN,
) -> Dict[str, Any]:
    mutation = {
        "showAndSellId": event_id,
        "reason": reason,
        **_version(event_version(event_id)),
        **_idem(lane, label),
    }
    return _ok(_call(REOPEN_SHOW_AND_SELL_FIELD, caller, mutation=mutation))


def draft_rounding(
    event_id: str,
    cents: Dict[str, int],
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    label: str = "rounding-draft",
    caller: str = ADMIN,
) -> Dict[str, Any]:
    mutation = {
        "showAndSellId": event_id,
        "assignments": [
            {"profileId": str(PROFILES[scout]["profileId"]), "cents": value} for scout, value in cents.items()
        ],
        **_version(event_version(event_id)),
        **_idem(lane, label),
    }
    return _ok(_call(UPDATE_ROUNDING_DRAFT_FIELD, caller, mutation=mutation))


def rounding_garage(lane: FinalizationLane = DEFAULT_LANE) -> Dict[str, Any]:
    event_id = create_past_event(lane, label="garage")
    receive_stock(lane, product_a=4)
    assign(event_id, {lane.product_a: 4}, lane=lane, label="garage-assign")
    arrange_confirmed_work(
        event_id,
        {SCOUT_A: 60, SCOUT_B: 60, SCOUT_C: 60},
        lane=lane,
        label="garage",
    )
    sell(event_id, [(lane.product_a, 4, 0)], lane=lane, label="garage-sale")
    blocked = _call(
        FINALIZE_SHOW_AND_SELL_FIELD,
        caller=ADMIN,
        mutation={
            "showAndSellId": event_id,
            "returns": [{"productId": lane.product_a, "actualQty": 0}],
            "cash": {"actualCashCents": 10000},
            "roundingAssignments": [],
            **_version(event_version(event_id)),
            **_idem(lane, "garage-approve-blocked"),
        },
    )
    draft_rounding(event_id, {SCOUT_A: 1}, lane=lane, label="garage-draft")
    approved = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10000,
        rounding=[(SCOUT_A, 1)],
        label="garage-approve",
    )
    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    return {
        "event": event_id,
        "blocked": blocked,
        "finalization": approved["finalization"],
        "credits": list(approved["scoutAllocations"]),
        "snapshot": version_snapshot(event_id, finalization_id),
        "chain": previous_id_chain(event_id),
        "movements": movement_counts(tables.inventory, lane.lane_campaign),
        "balances": campaign_balances(lane.lane_campaign),
    }


def unchanged_re_finalization(lane: FinalizationLane = DEFAULT_LANE) -> Dict[str, Any]:
    event_id = create_past_event(lane, label="unchanged")
    receive_stock(lane, product_a=4)
    assign(event_id, {lane.product_a: 4}, lane=lane, label="unchanged-assign")
    arrange_confirmed_work(event_id, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label="unchanged")
    sell(event_id, [(lane.product_a, 2, 0)], lane=lane, label="unchanged-sale")
    first = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="unchanged-approve-1",
    )
    reopen(event_id, lane=lane, label="unchanged-reopen")
    second = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="unchanged-approve-2",
    )
    return {
        "event": event_id,
        "first": first["finalization"],
        "second": second["finalization"],
        "chain": previous_id_chain(event_id),
        "snapshotFirst": snapshot_of(event_id, first["finalization"]),
        "snapshotSecond": snapshot_of(event_id, second["finalization"]),
        "creditStates": credit_states(event_id),
        "movements": movement_counts(tables.inventory, lane.lane_campaign),
        "balances": campaign_balances(lane.lane_campaign),
    }


def added_and_voided_sales(lane: FinalizationLane = DEFAULT_LANE) -> Dict[str, Any]:
    event_id = create_past_event(lane, label="delta")
    receive_stock(lane, product_a=6)
    assign(event_id, {lane.product_a: 6}, lane=lane, label="delta-assign")
    arrange_confirmed_work(event_id, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label="delta")
    kept = sell(event_id, [(lane.product_a, 2, 0)], lane=lane, label="delta-sale-kept")

    doomed = sell(event_id, [(lane.product_a, 2, 0)], lane=lane, label="delta-sale-doomed")
    first = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="delta-approve-1",
    )
    reopen(event_id, lane=lane, label="delta-reopen")
    void_sale(event_id, str(doomed["sale"]["saleId"]), lane=lane, label="delta-void")
    added = sell(event_id, [(lane.product_a, 1, 0)], lane=lane, label="delta-sale-added")
    second = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 3)],
        actual_cash_cents=expected_cash(event_id),
        label="delta-approve-2",
    )
    return {
        "event": event_id,
        "first": first["finalization"],
        "second": second["finalization"],
        "keptSale": kept["sale"]["saleId"],
        "voidedSale": doomed["sale"]["saleId"],
        "addedSale": added["sale"]["saleId"],
        "chain": previous_id_chain(event_id),
        "snapshotFirst": snapshot_of(event_id, first["finalization"]),
        "snapshotSecond": snapshot_of(event_id, second["finalization"]),
        "creditStates": credit_states(event_id),
        "movements": movement_counts(tables.inventory, lane.lane_campaign),
        "balances": campaign_balances(lane.lane_campaign),
    }


def new_product_zero_baseline(lane: FinalizationLane = DEFAULT_LANE) -> Dict[str, Any]:
    event_id = create_past_event(lane, label="new-product")
    receive_stock(lane, product_a=4, product_b=3)
    assign(event_id, {lane.product_a: 4}, lane=lane, label="new-product-assign-a")
    arrange_confirmed_work(event_id, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label="new-product")
    sell(event_id, [(lane.product_a, 2, 0)], lane=lane, label="new-product-sale-a")
    first = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="new-product-approve-1",
    )
    reopen(event_id, lane=lane, label="new-product-reopen")
    assign(event_id, {lane.product_a: 4, lane.product_b: 3}, lane=lane, label="new-product-assign-b")
    sell(event_id, [(lane.product_b, 1, 0)], lane=lane, label="new-product-sale-b")
    second = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2), (lane.product_b, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="new-product-approve-2",
    )
    return {
        "event": event_id,
        "first": first["finalization"],
        "second": second["finalization"],
        "chain": previous_id_chain(event_id),
        "snapshotFirst": snapshot_of(event_id, first["finalization"]),
        "snapshotSecond": snapshot_of(event_id, second["finalization"]),
        "creditStates": credit_states(event_id),
        "balances": campaign_balances(lane.lane_campaign),
        "allocationsSecond": allocation_of(event_id, lane.product_b),
    }


def fulfill_we_owe(
    we_owe_id: str,
    quantity: int,
    lane: FinalizationLane = DEFAULT_LANE,
    *,
    label: str = "fulfill",
    source: str = "EXTERNAL_COUNCIL",
    caller: str = ADMIN,
) -> Dict[str, Any]:
    row = sm.load_we_owe_by_id_or_not_found(we_owe_id)
    mutation = {
        "weOweId": we_owe_id,
        "quantity": quantity,
        "source": source,
        **_version(int(row[sm.VERSION_ATTRIBUTE])),
        **_idem(lane, label),
    }
    return _ok(_call(FULFILL_WE_OWE_FIELD, caller, mutation=mutation))


def reopened_mixed_we_owe(lane: FinalizationLane = DEFAULT_LANE) -> Dict[str, Any]:
    event_id = create_past_event(lane, label="weowe", we_owe=True)
    receive_stock(lane, product_a=4)
    assign(event_id, {lane.product_a: 4}, lane=lane, label="weowe-assign")
    arrange_confirmed_work(event_id, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label="weowe")
    sale = sell(
        event_id,
        [(lane.product_a, 1, 3)],
        lane=lane,
        label="weowe-sale",
        buyer="Quinn Fixture",
    )
    first = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 3)],
        actual_cash_cents=expected_cash(event_id),
        label="weowe-approve-1",
    )
    open_after_approval = obligation_rows(event_id)
    reopen(event_id, lane=lane, label="weowe-reopen")
    open_after_reopen = obligation_rows(event_id)
    fulfill_we_owe(str(open_after_reopen[-1][sm.WE_OWE_ID_ATTRIBUTE]), 1, lane=lane, label="weowe-fulfill")
    corrected = sell(
        event_id,
        [(lane.product_a, 1, 1)],
        lane=lane,
        label="weowe-sale-two",
        buyer="Quinn Fixture",
    )
    second = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="weowe-approve-2",
    )
    return {
        "event": event_id,
        "first": first["finalization"],
        "second": second["finalization"],
        "firstSale": sale["sale"]["saleId"],
        "secondSale": corrected["sale"]["saleId"],
        "chain": previous_id_chain(event_id),
        "obligationsAfterFirstApproval": open_after_approval,
        "obligationsAfterReopen": open_after_reopen,
        "obligationsFinal": obligation_rows(event_id),
        "creditStates": credit_states(event_id),
    }


def return_variance(lane: FinalizationLane = DEFAULT_LANE) -> Dict[str, Any]:
    event_id = create_past_event(lane, label="variance")
    receive_stock(lane, product_a=4)
    assign(event_id, {lane.product_a: 4}, lane=lane, label="variance-assign")
    arrange_confirmed_work(event_id, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label="variance")
    sell(event_id, [(lane.product_a, 1, 0)], lane=lane, label="variance-sale")
    approved = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id) - 500,
        discrepancy_explanation="the buyer paid one five-dollar bill short and promised the rest at church",
        return_reasons={lane.product_a: "one box was crushed and pulled from stock at the table"},
        label="variance-approve",
    )
    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    return {
        "event": event_id,
        "finalization": approved["finalization"],
        "snapshot": version_snapshot(event_id, finalization_id),
        "returnReasons": {
            str(row[inv.PRODUCT_ID_ATTRIBUTE]): str(row.get("reason") or "")
            for row in fm.finalization_return_line_rows(event_id, finalization_id)
        },
        "cash": dict(approved["finalization"]["cash"]),
        "balances": campaign_balances(lane.lane_campaign),
    }


def morning_afternoon_reductions(lane: FinalizationLane = DEFAULT_LANE) -> Dict[str, Any]:
    morning = create_past_event(lane, label="morning", start_step=-300, end_step=-240)
    afternoon = create_past_event(lane, label="afternoon", start_step=-120, end_step=-60)
    receive_stock(lane, product_a=4)
    assign(morning, {lane.product_a: 3}, lane=lane, label="morning-assign")
    assign(afternoon, {lane.product_a: 3}, lane=lane, label="afternoon-assign")
    arrange_confirmed_work(
        morning, {SCOUT_A: 60, SCOUT_B: 30}, lane=lane, label="morning", start_step=-300, end_step=-240
    )
    sell(morning, [(lane.product_a, 2, 0)], lane=lane, label="morning-sale", sale_at_step=-250)
    approved = approve(
        morning,
        lane=lane,
        returns=[(lane.product_a, 1)],
        actual_cash_cents=expected_cash(morning),
        label="morning-approve",
    )
    return {
        "morning": morning,
        "afternoon": afternoon,
        "finalization": approved["finalization"],
        "warnings": list(approved["warnings"]),
        "afternoonAllocation": allocation_of(afternoon, lane.product_a),
        "snapshot": version_snapshot(morning, str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])),
        "chain": previous_id_chain(morning),
    }


def snapshot_of(event_id: str, finalization: Dict[str, Any]) -> Dict[str, Any]:
    return version_snapshot(event_id, str(finalization[fm.FINALIZATION_ID_ATTRIBUTE]))


def obligation_rows(event_id: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for row in _paged(
        tables.show_and_sells,
        KeyConditionExpression="pk = :pk",
        ExpressionAttributeValues={":pk": ssm.show_and_sell_pk(event_id)},
    ):
        if row.get("entityType") == sm.WE_OWE_ENTITY_TYPE:
            rows.append(dict(row))
    rows.sort(key=lambda row: str(row.get(sm.WE_OWE_ID_ATTRIBUTE)))
    return rows


def version_snapshot(event_id: str, finalization_id: str) -> Dict[str, Any]:
    sales = fm.finalization_sale_snapshot_rows(event_id, finalization_id)
    work = fm.finalization_work_snapshot_rows(event_id, finalization_id)
    returns = fm.finalization_return_line_rows(event_id, finalization_id)
    credits = fm.finalization_credit_rows(event_id, finalization_id)
    return {
        "sales": len(sales),
        "work": len(work),
        "returns": len(returns),
        "credits": len(credits),
        "creditCents": sum(int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in credits),
        "minutes": sum(int(row[fm.ACTUAL_MINUTES_ATTRIBUTE]) for row in work),
        "lineCount": sum(len(row.get(fm.LINE_ITEMS_ATTRIBUTE) or []) for row in sales),
        "returnedProducts": sorted(str(row[inv.PRODUCT_ID_ATTRIBUTE]) for row in returns),
        "poolCents": sum(int(row[fm.TOTAL_CENTS_ATTRIBUTE]) for row in sales),
    }


def allocation_of(event_id: str, product_id: str) -> Dict[str, int]:
    row = inv.load_event_allocation(event_id, product_id) if hasattr(inv, "load_event_allocation") else None
    if row is None:
        for candidate in _paged(
            tables.inventory,
            KeyConditionExpression="pk = :pk",
            ExpressionAttributeValues={
                ":pk": inv.inventory_pk(
                    str(ssm.load_show_and_sell_or_not_found(event_id)[ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE])
                )
            },
        ):
            if (
                candidate.get("entityType") == inv.ALLOCATION_ENTITY_TYPE
                and str(candidate.get(ssm.SHOW_AND_SELL_ID_ATTRIBUTE) or "") == event_id
                and str(candidate.get(inv.PRODUCT_ID_ATTRIBUTE) or "") == product_id
            ):
                row = candidate
                break
    assert row is not None, f"no allocation row for {event_id} / {product_id}"
    return {
        "allocatedQty": int(row[inv.ALLOCATED_QTY]),
        "soldQty": int(row[inv.SOLD_QTY]),
        "releasedQty": int(row.get(inv.RELEASED_QTY, 0)),
    }


def campaign_balances(unit_campaign_id: str) -> Dict[str, Dict[str, int]]:
    balances: Dict[str, int] = {}
    for row in _paged(
        tables.inventory,
        KeyConditionExpression="pk = :pk",
        ExpressionAttributeValues={":pk": inv.inventory_pk(unit_campaign_id)},
    ):
        if row.get("entityType") == inv.BALANCE_ENTITY_TYPE:
            balances[str(row[inv.PRODUCT_ID_ATTRIBUTE])] = {
                "kernelPhysicalQty": int(row[inv.KERNEL_PHYSICAL_QTY]),
                "soldInPossessionQty": int(row[inv.SOLD_IN_POSSESSION_QTY]),
                "councilOnOrderQty": int(row[inv.COUNCIL_ON_ORDER_QTY]),
            }
    return balances


def movement_counts(inventory_table: Any, unit_campaign_id: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for row in inventory_table.scan()["Items"]:
        if row.get("entityType") != inv.MOVEMENT_ENTITY_TYPE:
            continue
        if str(row.get(inv.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") != unit_campaign_id:
            continue
        kind = str(row.get("movementType") or "UNKNOWN")
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def product_suffix(product_id: Any) -> str:
    return str(product_id).rsplit("#", 1)[-1]


def movement_rows(inventory_table: Any, unit_campaign_id: str) -> List[Dict[str, Any]]:
    return sorted(inv.list_inventory_movements(unit_campaign_id, consistent=True), key=lambda row: str(row["sk"]))


def ledger(inventory_table: Any, unit_campaign_id: str) -> List[Tuple[str, str, int, int, int]]:
    return [
        (
            str(row[inv.MOVEMENT_TYPE_ATTRIBUTE]),
            product_suffix(row[inv.PRODUCT_ID_ATTRIBUTE]),
            int(row.get(inv.KERNEL_PHYSICAL_DELTA) or 0),
            int(row.get(inv.ASSIGNED_DELTA) or 0),
            int(row.get(inv.SOLD_POSSESSION_DELTA) or 0),
        )
        for row in movement_rows(inventory_table, unit_campaign_id)
    ]


def adjustments(inventory_table: Any, unit_campaign_id: str) -> List[Tuple[str, int, int, int]]:
    return [
        entry[1:] for entry in ledger(inventory_table, unit_campaign_id) if entry[0] == inv.EVENT_RE_FINALIZE_ADJUST
    ]


def balance_row(inventory_table: Any, unit_campaign_id: str, product_id: str) -> Dict[str, int]:
    for row in inventory_table.scan()["Items"]:
        if row.get("entityType") != inv.BALANCE_ENTITY_TYPE:
            continue
        if str(row.get(inv.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") != unit_campaign_id:
            continue
        if str(row[inv.PRODUCT_ID_ATTRIBUTE]) != product_id:
            continue
        return {
            "physical": int(row[inv.KERNEL_PHYSICAL_QTY]),
            "possession": int(row[inv.SOLD_IN_POSSESSION_QTY]),
            "council": int(row[inv.COUNCIL_ON_ORDER_QTY]),
            "version": int(row[inv.VERSION_ATTRIBUTE]),
        }
    raise AssertionError(f"no balance row for {product_suffix(product_id)} on this lane")


def reconcile_ledger(inventory_table: Any, unit_campaign_id: str) -> None:
    sums: Dict[str, Dict[str, int]] = {}
    for _kind, product, physical, assigned, possession in ledger(inventory_table, unit_campaign_id):
        totals = sums.setdefault(product, {"physical": 0, "assigned": 0, "possession": 0})
        totals["physical"] += physical
        totals["assigned"] += assigned
        totals["possession"] += possession
    balances = campaign_balances(unit_campaign_id)
    assert sorted(sums) == sorted(product_suffix(product_id) for product_id in balances), (
        f"a product holds a balance no ledger reaches: {sorted(sums)} vs {sorted(balances)}"
    )
    allocations_by_product: Dict[str, List[Dict[str, Any]]] = {}
    for row in _paged(
        tables.inventory,
        KeyConditionExpression="pk = :pk",
        ExpressionAttributeValues={":pk": inv.inventory_pk(unit_campaign_id)},
    ):
        if row.get("entityType") == inv.ALLOCATION_ENTITY_TYPE:
            allocations_by_product.setdefault(product_suffix(row[inv.PRODUCT_ID_ATTRIBUTE]), []).append(row)
    for product, totals in sums.items():
        stored = next(balance for product_id, balance in balances.items() if product_suffix(product_id) == product)
        assert totals["physical"] == stored[inv.KERNEL_PHYSICAL_QTY], (
            f"{product}: movements sum to {totals['physical']} physical, "
            f"the row holds {stored[inv.KERNEL_PHYSICAL_QTY]}"
        )
        assert totals["possession"] == stored[inv.SOLD_IN_POSSESSION_QTY], (
            f"{product}: movements sum to {totals['possession']} in possession, "
            f"the row holds {stored[inv.SOLD_IN_POSSESSION_QTY]}"
        )
        assigned_open = inv.assigned_open_qty(allocations_by_product.get(product, ()))
        assert totals["assigned"] == assigned_open, (
            f"{product}: movements sum to {totals['assigned']} assigned, "
            f"open allocations hold {assigned_open}"
        )


def return_line_numbers(event_id: str, finalization: Mapping[str, Any]) -> Dict[str, Tuple[int, int, int, int, int]]:
    finalization_id = str(finalization[fm.FINALIZATION_ID_ATTRIBUTE])
    return {
        product_suffix(row[inv.PRODUCT_ID_ATTRIBUTE]): (
            int(row[fm.ALLOCATED_QTY_ATTRIBUTE]),
            int(row[fm.EXPECTED_QTY_ATTRIBUTE]),
            int(row[fm.ACTUAL_QTY_ATTRIBUTE]),
            int(row[fm.VARIANCE_QTY_ATTRIBUTE]),
            int(row[fm.NET_STOCK_EFFECT_QTY_ATTRIBUTE]),
        )
        for row in fm.finalization_return_line_rows(event_id, finalization_id)
    }


def previous_id_chain(event_id: str) -> List[Dict[str, Any]]:
    rows = fm.finalization_rows(event_id)
    rows.sort(key=lambda row: int(row[fm.VERSION_NUMBER_ATTRIBUTE]))
    return [
        {
            "finalizationId": str(row[fm.FINALIZATION_ID_ATTRIBUTE]),
            "versionNumber": int(row[fm.VERSION_NUMBER_ATTRIBUTE]),
            "status": str(row[fm.STATUS_ATTRIBUTE]),
            "previousFinalizationId": str(row.get(fm.PREVIOUS_FINALIZATION_ID_ATTRIBUTE) or ""),
        }
        for row in rows
    ]


def credit_states(event_id: str) -> Dict[str, str]:
    states: Dict[str, str] = {}
    for version in fm.finalization_rows(event_id):
        finalization_id = str(version[fm.FINALIZATION_ID_ATTRIBUTE])
        for row in fm.finalization_credit_rows(event_id, finalization_id):
            states[f"{finalization_id}/{row[fm.PROFILE_ID_ATTRIBUTE]}"] = str(row[fm.STATUS_ATTRIBUTE])
    return states


def campaign_total(unit_campaign_id: str, campaign_id: str) -> Optional[Dict[str, Any]]:
    return fm.load_campaign_total(unit_campaign_id, campaign_id)


def _paged(table: Any, **kwargs: Any) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    token: Optional[str] = None
    while True:
        if token is not None:
            kwargs["ExclusiveStartKey"] = token
        page = table.scan(**kwargs) if "KeyConditionExpression" not in kwargs else table.query(**kwargs)
        rows.extend(page.get("Items", []))
        token = page.get("LastEvaluatedKey")
        if not token:
            return rows


def _delete_markers(table: Any, needles: Sequence[str]) -> int:
    deleted = 0
    for needle in needles:
        for row in _paged(
            table,
            FilterExpression="begins_with(pk, :prefix) AND contains(pk, :needle)",
            ExpressionAttributeValues={":prefix": "IDEM#", ":needle": needle.replace("#", "%23")},
        ):
            table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
            deleted += 1
    return deleted


def clean_finalization_lane(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    show_and_sells_table: Any,
    inventory_table: Any,
    *,
    lane: FinalizationLane = DEFAULT_LANE,
) -> Dict[str, int]:
    removed = {
        "eventRows": 0,
        "markers": 0,
        "inventory": 0,
        "unitCampaigns": 0,
        "scopedTotals": 0,
        "units": 0,
        "catalogs": 0,
    }
    event_ids = [str(row[ssm.SHOW_AND_SELL_ID_ATTRIBUTE]) for row in ssm.list_campaign_events(lane.lane_campaign)]
    for event_id in event_ids:
        for row in _paged(
            show_and_sells_table,
            KeyConditionExpression="pk = :pk",
            ExpressionAttributeValues={":pk": ssm.show_and_sell_pk(event_id)},
        ):
            show_and_sells_table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
            removed["eventRows"] += 1
    removed["markers"] += _delete_markers(show_and_sells_table, [lane.lane_campaign, *event_ids])

    for campaign_id in (lane.lane_campaign, lane.canary_campaign):
        for row in _paged(
            unit_campaigns_table,
            KeyConditionExpression="pk = :pk",
            ExpressionAttributeValues={":pk": f"UNIT_CAMPAIGN#{campaign_id}"},
        ):
            unit_campaigns_table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
            removed["unitCampaigns"] += 1
        for row in _paged(
            unit_campaigns_table,
            FilterExpression="begins_with(pk, :nested)",
            ExpressionAttributeValues={":nested": f"UNIT_CAMPAIGN#{campaign_id}#"},
        ):
            unit_campaigns_table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
            removed["scopedTotals"] += 1
        for row in _paged(
            unit_campaigns_table,
            FilterExpression="begins_with(sk, :prefix) AND unitCampaignId = :campaignId",
            ExpressionAttributeValues={":prefix": f"{ssm.COMMITMENT_SK_PREFIX}#", ":campaignId": campaign_id},
        ):
            unit_campaigns_table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
            removed["unitCampaigns"] += 1
        unit_campaigns_table.delete_item(Key={"pk": f"JOIN_CODE#{_join_code(campaign_id, lane)}", "sk": "POINTER"})
        removed["unitCampaigns"] += 1
        for row in _paged(
            inventory_table,
            KeyConditionExpression="pk = :pk",
            ExpressionAttributeValues={":pk": inv.inventory_pk(campaign_id)},
        ):
            inventory_table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
            removed["inventory"] += 1
        removed["markers"] += _delete_markers(inventory_table, [campaign_id])
    for row in _paged(
        units_table, KeyConditionExpression="pk = :pk", ExpressionAttributeValues={":pk": f"UNIT#{lane.pack}"}
    ):
        units_table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
        removed["units"] += 1
    removed["markers"] += _delete_markers(units_table, [lane.pack])
    catalogs_table.delete_item(Key={"catalogId": lane.catalog_id})
    removed["catalogs"] += 1
    return removed
