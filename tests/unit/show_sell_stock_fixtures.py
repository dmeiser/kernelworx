from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from botocore.exceptions import ClientError

from src.handlers.inventory_operations import (
    ADJUST_COUNCIL_FIELD,
    ADJUST_INVENTORY_FIELD,
    FULFILL_LINE_FIELD,
    INVENTORY_MOVEMENTS_FIELD,
    INVENTORY_POSITIONS_FIELD,
    ISSUE_STOCK_FIELD,
    RECORD_RECEIPT_FIELD,
    RETURN_STOCK_FIELD,
    REVERSE_FULFILLMENT_FIELD,
    SCOUT_CUSTODY_FIELD,
)
from src.utils import inventory_models as inv
from src.utils import order_fulfillment_models as ful
from src.utils.dynamodb import get_dynamodb_client, tables
from src.utils.mutations import MarkerKeys, WritePlan, marker_keys
from tests.unit.show_sell_fixtures import (
    PROFILES,
    account_id,
    catalog_item,
    dispatch_unit_event,
    grant_item,
    join_code_pointer_item,
    order_line_item,
    sold_order_item,
    unit_campaign_item,
    unit_campaign_membership_item,
    unit_item,
    unit_operation_event,
)


def _new_run_id() -> str:
    return f"{int(datetime.now(timezone.utc).timestamp())}-{uuid.uuid4().hex[:6]}"


def _new_attempt_id() -> str:
    return uuid.uuid4().hex[:6]


@dataclass(frozen=True)
class SmokeLane:
    data_id: str
    t0: datetime
    run_id: str = ""
    lane_id: str = "L01"
    scenario_id: str = ""
    attempt_id: str = ""

    @classmethod
    def new(
        cls,
        scenario_id: str,
        *,
        run_id: Optional[str] = None,
        lane_id: str = "L01",
        attempt_id: Optional[str] = None,
        t0: Optional[datetime] = None,
    ) -> "SmokeLane":
        run = run_id or _new_run_id()
        attempt = attempt_id or _new_attempt_id()
        return cls(
            data_id=f"{run}-{scenario_id}-{lane_id}-{attempt}",
            t0=t0 or datetime.now(timezone.utc).replace(microsecond=0),
            run_id=run,
            lane_id=lane_id,
            scenario_id=scenario_id,
            attempt_id=attempt,
        )

    @property
    def pack(self) -> str:
        return f"unit-{self.data_id}-pack-3149"

    @property
    def catalog_id(self) -> str:
        return f"CATALOG#smoke-popcorn-{self.data_id}"

    @property
    def caramel(self) -> str:
        return f"{self.catalog_id}#caramel-popcorn"

    @property
    def butter(self) -> str:
        return f"{self.catalog_id}#butter-popcorn"

    @property
    def chocolate(self) -> str:
        return f"{self.catalog_id}#chocolate-popcorn"

    @property
    def products(self) -> Dict[str, Tuple[str, Decimal]]:
        return {
            self.caramel: (f"Caramel Popcorn {self.data_id}", Decimal("30.00")),
            self.butter: (f"Butter Popcorn {self.data_id}", Decimal("20.00")),
            self.chocolate: (f"Chocolate Popcorn {self.data_id}", Decimal("25.00")),
        }

    @property
    def four_box(self) -> str:
        return f"uc-{self.data_id}-fall-popcorn"

    @property
    def stock_admin(self) -> str:
        return f"uc-{self.data_id}-stock-admin"

    @property
    def door_to_door(self) -> str:
        return f"uc-{self.data_id}-door-to-door"

    @property
    def council_planning(self) -> str:
        return f"uc-{self.data_id}-council-planning"

    @property
    def canary_campaign(self) -> str:
        return f"uc-{self.data_id}-split-math"

    @property
    def unit_campaigns(self) -> Dict[str, str]:
        suffixes = {
            self.four_box: "Fall Popcorn 2026",
            self.stock_admin: "Stock Admin",
            self.door_to_door: "Door to Door",
            self.council_planning: "Council Planning",
            self.canary_campaign: "Split Math",
        }
        return {campaign_id: f"{name} {self.data_id}" for campaign_id, name in suffixes.items()}

    @property
    def stock_campaign_ids(self) -> List[str]:
        return [self.four_box, self.stock_admin, self.door_to_door, self.council_planning]

    @property
    def council_booth(self) -> str:
        return f"SSE#{self.data_id}-council-future-booth"

    @property
    def council_line_id(self) -> str:
        return f"line-{self.attempt_key}-council-10"

    def moment(self, step: int) -> str:
        return (self.t0 + timedelta(minutes=step)).isoformat()

    def key(self, label: str) -> str:
        return f"{self.data_id}-{label}"[:_IDEMPOTENCY_KEY_LIMIT]

    def order_suffix(self, tag: str) -> str:
        return f"{self.attempt_key}-{tag}"

    def line_id(self, tag: str) -> str:
        return f"line-{self.attempt_key}-{tag}"

    @property
    def attempt_key(self) -> str:
        return self.attempt_id or self.data_id


DEFAULT_LANE = SmokeLane(data_id="smoke3149", t0=datetime(2026, 11, 7, 8, 0, tzinfo=timezone.utc))

DATA_ID = DEFAULT_LANE.data_id

SMOKE_PACK = DEFAULT_LANE.pack

SMOKE_CATALOG_ID = DEFAULT_LANE.catalog_id
CARAMEL = DEFAULT_LANE.caramel
BUTTER = DEFAULT_LANE.butter
CHOCOLATE = DEFAULT_LANE.chocolate

SMOKE_PRODUCTS: Dict[str, Tuple[str, Decimal]] = DEFAULT_LANE.products

FOUR_BOX = DEFAULT_LANE.four_box
STOCK_ADMIN = DEFAULT_LANE.stock_admin
DOOR_TO_DOOR = DEFAULT_LANE.door_to_door
COUNCIL_PLANNING = DEFAULT_LANE.council_planning
CANARY_CAMPAIGN = DEFAULT_LANE.canary_campaign

COUNCIL_BOOTH = DEFAULT_LANE.council_booth

COUNCIL_LINE_ID = DEFAULT_LANE.council_line_id

SMOKE_UNIT_CAMPAIGNS: Dict[str, str] = DEFAULT_LANE.unit_campaigns

ADMIN = "Avery"
SECOND_ADMIN = "Devon"
RECORDER = "Taylor"

SMOKE_SCOUTS: Tuple[str, ...] = (ADMIN, SECOND_ADMIN)

BUTTER_START_QTY = 10
CARAMEL_FOUR_BOX_QTY = 4

LANE_T0 = DEFAULT_LANE.t0


def moment(step: int) -> str:
    return DEFAULT_LANE.moment(step)


def _join_code(tag: str, scope: str) -> str:
    tail = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:6].upper()
    return f"JN{tag.upper()[:7]}{tail}".ljust(16, "0")[:16]


_IDEMPOTENCY_KEY_LIMIT = 128


def smoke_catalog_item(lane: SmokeLane = DEFAULT_LANE) -> Dict[str, Any]:
    products = [
        {
            "productId": product_id,
            "productName": name,
            "description": f"Smoke catalog product {index} (one unit is one sale unit)",
            "price": price,
            "sortOrder": index,
        }
        for index, (product_id, (name, price)) in enumerate(lane.products.items(), start=1)
    ]
    return catalog_item(lane.catalog_id, f"Smoke Popcorn Catalog {lane.data_id}", owner=ADMIN, products=products)


def smoke_join_codes(lane: SmokeLane = DEFAULT_LANE) -> Dict[str, str]:
    return {
        campaign_id: _join_code(campaign_id.split("-")[-1], f"{lane.data_id}|{campaign_id}")
        for campaign_id in lane.unit_campaigns
    }


def smoke_unit_metadata_item(lane: SmokeLane = DEFAULT_LANE) -> Dict[str, Any]:
    return unit_item(
        lane.pack,
        "Pack",
        3149,
        "Aurora",
        "CO",
        split_default="TIME_WORKED",
        council_need_basis="PHYSICAL_STOCK",
        display_name=f"Pack 3149 {lane.data_id}",
        created_by=account_id(ADMIN),
        admin_count=2,
    )


def seed_smoke_lane(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    *,
    lane: SmokeLane = DEFAULT_LANE,
) -> Dict[str, Any]:
    written_units = _seed_smoke_unit(units_table, lane)
    written_campaigns = _seed_smoke_campaigns(unit_campaigns_table, lane)
    catalog = smoke_catalog_item(lane)
    catalogs_table.put_item(Item=catalog)
    return {"units": written_units, "unit_campaigns": written_campaigns, "catalogs": [catalog]}


def _seed_smoke_unit(units_table: Any, lane: SmokeLane = DEFAULT_LANE) -> List[Dict[str, Any]]:
    written: List[Dict[str, Any]] = []
    metadata = smoke_unit_metadata_item(lane)
    units_table.put_item(Item=metadata)
    written.append(metadata)
    for admin in (ADMIN, SECOND_ADMIN):
        grant = grant_item(lane.pack, admin, created_by=ADMIN)
        units_table.put_item(Item=grant)
        written.append(grant)
    return written


def _seed_smoke_campaigns(unit_campaigns_table: Any, lane: SmokeLane = DEFAULT_LANE) -> List[Dict[str, Any]]:
    written: List[Dict[str, Any]] = []
    codes = smoke_join_codes(lane)
    for campaign_id, campaign_name in lane.unit_campaigns.items():
        item = unit_campaign_item(
            campaign_id,
            unit_id=lane.pack,
            campaign_name=campaign_name,
            campaign_year=2026,
            catalog_id=lane.catalog_id,
            join_code=codes[campaign_id],
            created_by=ADMIN,
        )
        unit_campaigns_table.put_item(Item=item)
        written.append(item)
        pointer = join_code_pointer_item(codes[campaign_id], campaign_id)
        unit_campaigns_table.put_item(Item=pointer)
        written.append(pointer)
        written.extend(_seed_smoke_roster(unit_campaigns_table, campaign_id, lane))
    return written


def _seed_smoke_roster(
    unit_campaigns_table: Any, campaign_id: str, lane: SmokeLane = DEFAULT_LANE
) -> List[Dict[str, Any]]:
    written: List[Dict[str, Any]] = []
    for scout in SMOKE_SCOUTS:
        membership = unit_campaign_membership_item(
            campaign_id,
            lane.pack,
            str(PROFILES[scout]["campaignId"]),
            str(PROFILES[scout]["profileId"]),
            joined_by=scout,
        )
        unit_campaigns_table.put_item(Item=membership)
        written.append(membership)
    return written


def _call(
    field: str,
    caller: Optional[str],
    *,
    mutation: Optional[Dict[str, Any]] = None,
    arguments: Optional[Dict[str, Any]] = None,
) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, input=mutation, arguments=arguments), None)


def _idem(key: str) -> Dict[str, Any]:
    return {"idempotency": {"idempotencyKey": key}}


def record_receipt(
    campaign: str,
    product_id: str,
    quantity: int,
    *,
    caller: str = ADMIN,
    key: str,
    occurred_at: Optional[str] = None,
) -> Any:
    mutation: Dict[str, Any] = {
        "unitCampaignId": campaign,
        "productId": product_id,
        "quantity": quantity,
        **_idem(key),
    }
    if occurred_at is not None:
        mutation["occurredAt"] = occurred_at
    return _call(RECORD_RECEIPT_FIELD, caller, mutation=mutation)


def stock_adjust(
    campaign: str,
    product_id: str,
    delta: int,
    reason: str,
    *,
    caller: str = ADMIN,
    key: str,
    occurred_at: Optional[str] = None,
) -> Any:
    mutation: Dict[str, Any] = {
        "unitCampaignId": campaign,
        "productId": product_id,
        "quantityDelta": delta,
        "reason": reason,
        **_idem(key),
    }
    if occurred_at is not None:
        mutation["occurredAt"] = occurred_at
    return _call(ADJUST_INVENTORY_FIELD, caller, mutation=mutation)


def council_on_order(
    campaign: str,
    product_id: str,
    delta: int,
    reason: str,
    *,
    caller: str = ADMIN,
    key: str,
    occurred_at: Optional[str] = None,
) -> Any:
    mutation: Dict[str, Any] = {
        "unitCampaignId": campaign,
        "productId": product_id,
        "quantityDelta": delta,
        "reason": reason,
        **_idem(key),
    }
    if occurred_at is not None:
        mutation["occurredAt"] = occurred_at
    return _call(ADJUST_COUNCIL_FIELD, caller, mutation=mutation)


def issue_to_scout(
    campaign: str,
    scout: str,
    product_id: str,
    quantity: int,
    *,
    caller: str = ADMIN,
    key: str,
    occurred_at: Optional[str] = None,
) -> Any:
    mutation: Dict[str, Any] = {
        "unitCampaignId": campaign,
        "campaignId": str(PROFILES[scout]["campaignId"]),
        "profileId": str(PROFILES[scout]["profileId"]),
        "productId": product_id,
        "quantity": quantity,
        **_idem(key),
    }
    if occurred_at is not None:
        mutation["occurredAt"] = occurred_at
    return _call(ISSUE_STOCK_FIELD, caller, mutation=mutation)


def return_from_scout(
    campaign: str,
    scout: str,
    items: Sequence[Tuple[str, int]],
    *,
    caller: str = ADMIN,
    key: str,
    occurred_at: Optional[str] = None,
) -> Any:
    mutation: Dict[str, Any] = {
        "unitCampaignId": campaign,
        "campaignId": str(PROFILES[scout]["campaignId"]),
        "profileId": str(PROFILES[scout]["profileId"]),
        "items": [{"productId": product_id, "quantity": quantity} for product_id, quantity in items],
        **_idem(key),
    }
    if occurred_at is not None:
        mutation["occurredAt"] = occurred_at
    return _call(RETURN_STOCK_FIELD, caller, mutation=mutation)


def fulfill_line(
    order_id: str,
    line_item_id: str,
    quantity: int,
    source: str,
    *,
    version: int,
    caller: str = ADMIN,
    key: str,
) -> Any:
    return _call(
        FULFILL_LINE_FIELD,
        caller,
        mutation={
            "orderId": order_id,
            "lineItemId": line_item_id,
            "quantity": quantity,
            "source": source,
            "fulfillmentVersion": {"expectedVersion": version},
            **_idem(key),
        },
    )


def reverse_fulfillment(order_id: str, fulfillment_id: str, *, version: int, caller: str = ADMIN, key: str) -> Any:
    return _call(
        REVERSE_FULFILLMENT_FIELD,
        caller,
        mutation={
            "orderId": order_id,
            "fulfillmentId": fulfillment_id,
            "fulfillmentVersion": {"expectedVersion": version},
            **_idem(key),
        },
    )


def positions(campaign: str, product_ids: Optional[Sequence[str]] = None, *, caller: str = ADMIN) -> Any:
    arguments: Dict[str, Any] = {"unitCampaignId": campaign}
    if product_ids is not None:
        arguments["productIds"] = list(product_ids)
    return _call(INVENTORY_POSITIONS_FIELD, caller, arguments=arguments)


def movement_history(campaign: str, *, caller: str = ADMIN, **filters: Any) -> Any:
    arguments: Dict[str, Any] = {"unitCampaignId": campaign}
    arguments.update({name: value for name, value in filters.items() if value is not None})
    return _call(INVENTORY_MOVEMENTS_FIELD, caller, arguments=arguments)


def custody_balances(campaign: str, *, caller: str = ADMIN, **filters: Any) -> Any:
    arguments: Dict[str, Any] = {"unitCampaignId": campaign}
    arguments.update({name: value for name, value in filters.items() if value is not None})
    return _call(SCOUT_CUSTODY_FIELD, caller, arguments=arguments)


def lane_inventory_rows(inventory_table: Any, unit_campaign_id: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    token: Optional[Dict[str, Any]] = None
    while True:
        kwargs: Dict[str, Any] = {
            "KeyConditionExpression": "pk = :pk",
            "ExpressionAttributeValues": {":pk": inv.inventory_pk(unit_campaign_id)},
        }
        if token is not None:
            kwargs["ExclusiveStartKey"] = token
        page = inventory_table.query(**kwargs)
        items.extend(page.get("Items", []))
        token = page.get("LastEvaluatedKey")
        if not token:
            break
    return items


def product_rows(inventory_table: Any, unit_campaign_id: str, product_id: str) -> List[Dict[str, Any]]:
    prefix = inv.product_scope_prefix(product_id)
    return [
        row
        for row in lane_inventory_rows(inventory_table, unit_campaign_id)
        if str(row["sk"]).startswith(prefix)
        or (
            row.get(inv.ENTITY_TYPE_ATTRIBUTE) == inv.MOVEMENT_ENTITY_TYPE
            and row.get(inv.PRODUCT_ID_ATTRIBUTE) == product_id
        )
    ]


def _of_type(rows: Iterable[Dict[str, Any]], entity_type: str) -> List[Dict[str, Any]]:
    return [row for row in rows if row.get(inv.ENTITY_TYPE_ATTRIBUTE) == entity_type]


def _qty(item: Optional[Mapping[str, Any]], name: str) -> int:
    if item is None:
        return 0
    return int(item.get(name, 0) or 0)


def stock_picture(inventory_table: Any, unit_campaign_id: str, product_id: str) -> Dict[str, Any]:
    rows = product_rows(inventory_table, unit_campaign_id, product_id)
    balance = next(iter(_of_type(rows, inv.BALANCE_ENTITY_TYPE)), None)
    allocations = _of_type(rows, inv.ALLOCATION_ENTITY_TYPE)
    custody = _of_type(rows, inv.CUSTODY_ENTITY_TYPE)
    picture: Dict[str, Any] = {
        "kernelPhysicalQty": _qty(balance, inv.KERNEL_PHYSICAL_QTY),
        "soldInPossessionQty": _qty(balance, inv.SOLD_IN_POSSESSION_QTY),
        "councilOnOrderQty": _qty(balance, inv.COUNCIL_ON_ORDER_QTY),
        "balanceVersion": _qty(balance, inv.VERSION_ATTRIBUTE),
        "custodyRows": [
            {"profileId": str(row[inv.PROFILE_ID_ATTRIBUTE]), "withScoutQty": _qty(row, inv.WITH_SCOUT_QTY)}
            for row in custody
        ],
        "allocations": [
            {"showAndSellId": str(row[inv.SHOW_AND_SELL_ID_ATTRIBUTE]), "remainingQty": _qty(row, inv.REMAINING_QTY)}
            for row in allocations
        ],
    }
    picture.update(inv.derived_inventory_quantities(balance, allocations, custody))
    return picture


def movement_trail_violations(inventory_table: Any, unit_campaign_id: str, product_id: str) -> List[str]:
    rows = product_rows(inventory_table, unit_campaign_id, product_id)
    movements = _of_type(rows, inv.MOVEMENT_ENTITY_TYPE)
    violations: List[str] = []
    for movement in movements:
        for text in inv.movement_row_violations(movement):
            violations.append(f"movement {movement.get(inv.MOVEMENT_ID_ATTRIBUTE)}: {text}")

    totals = {name: sum(_qty(row, name) for row in movements) for name in inv.MOVEMENT_DELTA_ATTRIBUTES}
    balance = next(iter(_of_type(rows, inv.BALANCE_ENTITY_TYPE)), None)
    pairs = [
        (inv.KERNEL_PHYSICAL_DELTA, inv.KERNEL_PHYSICAL_QTY),
        (inv.SOLD_POSSESSION_DELTA, inv.SOLD_IN_POSSESSION_QTY),
        (inv.COUNCIL_ON_ORDER_DELTA, inv.COUNCIL_ON_ORDER_QTY),
    ]
    for delta_name, qty_name in pairs:
        if totals[delta_name] != _qty(balance, qty_name):
            violations.append(
                f"sum({delta_name}) = {totals[delta_name]} but the balance carries {qty_name} = "
                f"{_qty(balance, qty_name)}"
            )
    held = sum(_qty(row, inv.WITH_SCOUT_QTY) for row in _of_type(rows, inv.CUSTODY_ENTITY_TYPE))
    if totals[inv.WITH_SCOUT_DELTA] != held:
        violations.append(f"sum({inv.WITH_SCOUT_DELTA}) = {totals[inv.WITH_SCOUT_DELTA]} but custody holds {held}")
    return violations


def _paged(table: Any, **kwargs: Any) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    while True:
        page = table.query(**kwargs) if "KeyConditionExpression" in kwargs else table.scan(**kwargs)
        items.extend(page.get("Items", []))
        token = page.get("LastEvaluatedKey")
        if token is None:
            return items
        kwargs["ExclusiveStartKey"] = token


def order_rows(orders_table: Any, campaign_id: str) -> List[Dict[str, Any]]:
    return _paged(
        orders_table,
        KeyConditionExpression="campaignId = :c",
        ExpressionAttributeValues={":c": campaign_id},
    )


def lane_orders(orders_table: Any, unit_campaign_ids: Sequence[str]) -> List[Dict[str, Any]]:
    wanted = set(unit_campaign_ids)
    return [row for row in _paged(orders_table) if str(row.get("unitCampaignId")) in wanted]


def demand_counts(orders_table: Any, unit_campaign_ids: Sequence[str], product_id: str) -> Dict[str, int]:
    ordered = fulfilled = 0
    for order in lane_orders(orders_table, unit_campaign_ids):
        for line in order.get(ful.LINE_ITEMS_ATTRIBUTE, []):
            if str(line.get(ful.PRODUCT_ID_ATTRIBUTE)) != product_id:
                continue
            ordered += _qty(line, "quantity")
            fulfilled += _qty(line, ful.FULFILLED_QUANTITY_ATTRIBUTE)
    return {"orderedQty": ordered, "fulfilledQty": fulfilled, "unfulfilledQty": ordered - fulfilled}


def sale_totals(orders_table: Any, unit_campaign_ids: Sequence[str]) -> Dict[str, Any]:
    money = Decimal("0")
    orders = 0
    units = fulfilled = 0
    for order in lane_orders(orders_table, unit_campaign_ids):
        orders += 1
        money += Decimal(str(order.get("totalAmount", 0)))
        for line in order.get(ful.LINE_ITEMS_ATTRIBUTE, []):
            units += _qty(line, "quantity")
            fulfilled += _qty(line, ful.FULFILLED_QUANTITY_ATTRIBUTE)
    return {"orderCount": orders, "money": money, "units": units, "fulfilledQty": fulfilled}


def council_needs(demand_qty: int, picture: Mapping[str, Any]) -> Dict[str, int]:
    return {
        "PHYSICAL_STOCK": max(0, demand_qty - int(picture["sellableKernelQty"])),
        "AFTER_ASSIGNMENTS": max(0, demand_qty - int(picture["unassignedKernelQty"])),
    }


def smoke_line(
    product_id: str,
    quantity: int,
    line_item_id: str,
    *,
    fulfilled_quantity: int = 0,
    lane: SmokeLane = DEFAULT_LANE,
) -> Dict[str, Any]:
    name, price = lane.products[product_id]
    line = order_line_item(
        product_id=product_id,
        quantity=quantity,
        price=price,
        line_item_id=line_item_id,
        fulfilled_quantity=fulfilled_quantity,
    )
    line["productName"] = name
    return line


def smoke_order(
    scout: str,
    suffix: str,
    lines: Sequence[Dict[str, Any]],
    *,
    unit_campaign_id: str,
    customer_name: str,
    order_date: str,
    lane: SmokeLane = DEFAULT_LANE,
) -> Dict[str, Any]:
    order = sold_order_item(
        scout,
        suffix=suffix,
        unit_id=lane.pack,
        unit_campaign_id=unit_campaign_id,
        lines=list(lines),
    )
    order["customerName"] = customer_name
    order["orderDate"] = order_date
    return order


def arrange_custody_sale(
    orders_table: Any,
    inventory_table: Any,
    fulfillments_table: Any,
    *,
    scout: str,
    unit_campaign_id: str,
    suffix: str,
    product_id: str,
    quantity: int,
    line_item_id: str,
    occurred_at: str,
    idempotency_key: str,
    customer_name: str = "Taylor Door",
    actor: str = RECORDER,
    lane: SmokeLane = DEFAULT_LANE,
) -> Dict[str, Any]:
    taken = _consume_custody(inventory_table, unit_campaign_id, scout, product_id, quantity, occurred_at)
    order = smoke_order(
        scout,
        suffix,
        [smoke_line(product_id, quantity, line_item_id, fulfilled_quantity=taken, lane=lane)],
        unit_campaign_id=unit_campaign_id,
        customer_name=f"{customer_name} {lane.data_id}",
        order_date=occurred_at,
        lane=lane,
    )
    _write_sale_history(
        inventory_table, fulfillments_table, order, line_item_id, product_id, taken, occurred_at, actor, idempotency_key
    )
    orders_table.put_item(Item=order)
    marker = _write_sale_marker(fulfillments_table, order, actor, idempotency_key)
    return {"order": order, "consumedQty": taken, "unfulfilledQty": quantity - taken, "marker": marker}


CREATE_ORDER_OPERATION = "createOrder"


def _write_sale_marker(
    fulfillments_table: Any, order: Mapping[str, Any], actor: str, idempotency_key: str
) -> MarkerKeys:
    keys = marker_keys(
        table_key="order_fulfillments",
        table_name=tables.order_fulfillments.table_name,
        actor_id=account_id(actor),
        operation=CREATE_ORDER_OPERATION,
        scope=str(order["campaignId"]),
        idempotency_key=idempotency_key,
    )
    body = json.dumps({key: str(order[key]) for key in ("orderId", "campaignId", "totalAmount") if key in order})
    fulfillments_table.put_item(
        Item={
            "pk": keys.pk,
            "sk": keys.sk,
            "fingerprint": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "status": "COMPLETED",
            "expiresAtEpoch": int(datetime.now(timezone.utc).timestamp()) + 86_400,
            "resultId": str(order["orderId"]),
            "resultPayload": body,
        }
    )
    return keys


def _consume_custody(
    inventory_table: Any,
    unit_campaign_id: str,
    scout: str,
    product_id: str,
    quantity: int,
    occurred_at: str,
) -> int:
    key = inv.custody_key(unit_campaign_id, product_id, str(PROFILES[scout]["profileId"]))
    row = inventory_table.get_item(Key=key).get("Item")
    taken = min(quantity, _qty(row, inv.WITH_SCOUT_QTY))
    if row is None or taken == 0:
        return 0
    inventory_table.update_item(
        Key={"pk": row["pk"], "sk": row["sk"]},
        UpdateExpression="SET #held = #held - :take, #version = #version + :one, #updatedAt = :updatedAt",
        ExpressionAttributeNames={
            "#held": inv.WITH_SCOUT_QTY,
            "#version": inv.VERSION_ATTRIBUTE,
            "#updatedAt": inv.UPDATED_AT_ATTRIBUTE,
        },
        ExpressionAttributeValues={
            ":take": taken,
            ":one": 1,
            ":version": _qty(row, inv.VERSION_ATTRIBUTE),
            ":updatedAt": occurred_at,
        },
        ConditionExpression="#version = :version AND #held >= :take",
    )
    return taken


def _write_sale_history(
    inventory_table: Any,
    fulfillments_table: Any,
    order: Mapping[str, Any],
    line_item_id: str,
    product_id: str,
    consumed: int,
    occurred_at: str,
    actor: str,
    idempotency_key: str,
) -> None:
    if consumed == 0:
        return
    movement_id = str(inv.new_inventory_movement_id())
    fulfillment_id = ful.new_fulfillment_id()
    fulfillments_table.put_item(
        Item=ful.build_fulfillment_item(
            fulfillment_id=fulfillment_id,
            order_id=str(order["orderId"]),
            campaign_id=str(order["campaignId"]),
            profile_id=str(order["profileId"]),
            unit_id=str(order["unitId"]),
            unit_campaign_id=str(order["unitCampaignId"]),
            line_item_id=line_item_id,
            product_id=product_id,
            record_type=ful.RECORD_TYPE_FULFILL,
            quantity=consumed,
            source=ful.SOURCE_SCOUT_CUSTODY,
            actor_account_id=account_id(actor),
            created_at=occurred_at,
            inventory_movement_id=movement_id,
        )
    )
    inventory_table.put_item(
        Item=inv.build_inventory_movement_item(
            movement_id=movement_id,
            unit_campaign_id=str(order["unitCampaignId"]),
            product_id=product_id,
            movement_type=inv.INDIVIDUAL_FULFILL,
            actor_account_id=account_id(actor),
            occurred_at=occurred_at,
            idempotency_key=idempotency_key,
            kernel_physical_delta=0,
            sold_possession_delta=0,
            with_scout_delta=-consumed,
            assigned_delta=0,
            council_on_order_delta=0,
            profile_id=str(order["profileId"]),
            order_id=str(order["orderId"]),
            fulfillment_id=fulfillment_id,
        )
    )


def arrange_event_assignment(
    inventory_table: Any,
    *,
    campaign: str,
    product_id: str,
    quantity: int,
    start_at: str,
    end_at: str,
    show_and_sell_id: Optional[str] = None,
    lane: SmokeLane = DEFAULT_LANE,
) -> Dict[str, Any]:
    item = inv.build_event_inventory_allocation_item(
        unit_campaign_id=campaign,
        show_and_sell_id=show_and_sell_id or lane.council_booth,
        product_id=product_id,
        start_at=start_at,
        end_at=end_at,
        allocated_qty=quantity,
        now_iso=start_at,
    )
    inventory_table.put_item(Item=item)
    return item


def setup_ss_sm_03(inventory_table: Any, *, lane: SmokeLane = DEFAULT_LANE) -> List[Dict[str, Any]]:
    steps = [
        ("receipt", ADMIN, 2, None, "receipt", 1),
        ("adjustment", ADMIN, 2, "Trade with Troop 7150; money settled outside app", "trade", 2),
        ("adjustment", ADMIN, -1, "Gift to outgoing volunteer", "gift", 3),
        ("receipt", SECOND_ADMIN, 1, None, "casey", 4),
    ]
    evidence: List[Dict[str, Any]] = []
    for action, actor, quantity, reason, key, stamp in steps:
        if action == "receipt":
            record_receipt(
                lane.stock_admin,
                lane.butter,
                quantity,
                caller=actor,
                key=lane.key(key),
                occurred_at=lane.moment(stamp),
            )
        else:
            stock_adjust(
                lane.stock_admin,
                lane.butter,
                quantity,
                str(reason),
                caller=actor,
                key=lane.key(key),
                occurred_at=lane.moment(stamp),
            )
        evidence.append(
            {
                "step": stamp,
                "action": action,
                "actor": actor,
                "quantity": quantity,
                "reason": reason,
                "after": stock_picture(inventory_table, lane.stock_admin, lane.butter),
            }
        )
    return evidence


def setup_ss_sm_04(
    inventory_table: Any, orders_table: Any, fulfillments_table: Any, *, lane: SmokeLane = DEFAULT_LANE
) -> List[Dict[str, Any]]:
    steps = [
        ("receipt", BUTTER_START_QTY),
        ("issue", 4),
        ("sale", 3),
        ("sale", 2),
        ("issue", 2),
        ("return", 1),
    ]
    evidence: List[Dict[str, Any]] = []
    for stamp, (action, quantity) in enumerate(steps, start=1):
        _run_ss_sm_04_step(action, quantity, stamp, inventory_table, orders_table, fulfillments_table, lane)
        evidence.append(_ss_sm_04_evidence(stamp, action, quantity, inventory_table, orders_table, lane))
    return evidence


def _run_ss_sm_04_step(
    action: str,
    quantity: int,
    stamp: int,
    inventory_table: Any,
    orders_table: Any,
    fulfillments_table: Any,
    lane: SmokeLane = DEFAULT_LANE,
) -> None:
    when = lane.moment(stamp)
    if action == "receipt":
        record_receipt(lane.door_to_door, lane.butter, quantity, key=lane.key("receipt"), occurred_at=when)
    elif action == "issue":
        issue_to_scout(
            lane.door_to_door, ADMIN, lane.butter, quantity, key=lane.key(f"issue-{stamp}"), occurred_at=when
        )
    elif action == "sale":
        arrange_custody_sale(
            orders_table,
            inventory_table,
            fulfillments_table,
            scout=ADMIN,
            unit_campaign_id=lane.door_to_door,
            suffix=lane.order_suffix(f"door-{stamp}"),
            product_id=lane.butter,
            quantity=quantity,
            line_item_id=lane.line_id(f"door-{stamp}"),
            occurred_at=when,
            idempotency_key=lane.key(f"sale-{stamp}"),
            lane=lane,
        )
    else:
        return_from_scout(lane.door_to_door, ADMIN, [(lane.butter, quantity)], key=lane.key("return"), occurred_at=when)


def _ss_sm_04_evidence(
    stamp: int,
    action: str,
    quantity: int,
    inventory_table: Any,
    orders_table: Any,
    lane: SmokeLane = DEFAULT_LANE,
) -> Dict[str, Any]:
    return {
        "step": stamp,
        "action": action,
        "quantity": quantity,
        "after": stock_picture(inventory_table, lane.door_to_door, lane.butter),
        "demand": demand_counts(orders_table, [lane.door_to_door], lane.butter),
        "sales": sale_totals(orders_table, [lane.door_to_door]),
    }


def setup_ss_sm_10(inventory_table: Any, orders_table: Any, *, lane: SmokeLane = DEFAULT_LANE) -> Dict[str, Any]:
    order = _council_demand_order(orders_table, lane)
    record_receipt(lane.council_planning, lane.butter, 8, key=lane.key("receipt"), occurred_at=lane.moment(10))
    issue_to_scout(lane.council_planning, ADMIN, lane.butter, 2, key=lane.key("issue"), occurred_at=lane.moment(11))
    arrange_event_assignment(
        inventory_table,
        campaign=lane.council_planning,
        product_id=lane.butter,
        quantity=4,
        start_at=lane.moment(12),
        end_at=lane.moment(240),
        lane=lane,
    )
    council_on_order(
        lane.council_planning,
        lane.butter,
        3,
        "Council promised a case",
        key=lane.key("council"),
        occurred_at=lane.moment(13),
    )
    return {"orderId": str(order["orderId"]), "lineItemId": lane.council_line_id, "order": order}


def _council_demand_order(orders_table: Any, lane: SmokeLane = DEFAULT_LANE) -> Dict[str, Any]:
    order = smoke_order(
        SECOND_ADMIN,
        lane.order_suffix("council-10"),
        [smoke_line(lane.butter, 10, lane.council_line_id, lane=lane)],
        unit_campaign_id=lane.council_planning,
        customer_name=f"Council Customer {lane.data_id}",
        order_date=lane.moment(9),
        lane=lane,
    )
    orders_table.put_item(Item=order)
    return order


def _custody_for(rows: Sequence[Mapping[str, Any]], profile_id: str) -> Optional[Dict[str, Any]]:
    for row in rows:
        if str(row.get(inv.PROFILE_ID_ATTRIBUTE)) == profile_id:
            return dict(row)
    return None


def _issue_plan(
    unit_campaign_id: str,
    product_id: str,
    scout: str,
    quantity: int,
    snapshot: Mapping[str, List[Dict[str, Any]]],
    occurred_at: str,
    key: str,
) -> WritePlan:
    plan = WritePlan()
    balance = snapshot["balance"][0] if snapshot["balance"] else None
    if balance is None:
        raise AssertionError("a race for the last Kernel needs a balance to run out of")
    custody = _custody_for(snapshot["custody"], str(PROFILES[scout]["profileId"]))
    version = _qty(balance, inv.VERSION_ATTRIBUTE)
    plan.add(
        *inv.inventory_balance_delta_action(
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            existing=balance,
            expected_version=version,
            kernel_physical_delta=-quantity,
            now_iso=occurred_at,
        )
    )
    plan.add(*_custody_change(unit_campaign_id, product_id, scout, custody, quantity, occurred_at))
    plan.add(
        *_custody_movement(unit_campaign_id, product_id, scout, -quantity, quantity, version + 1, occurred_at, key)
    )
    return plan


def _custody_change(
    unit_campaign_id: str,
    product_id: str,
    scout: str,
    custody: Optional[Mapping[str, Any]],
    quantity: int,
    occurred_at: str,
) -> Tuple[str, Dict[str, Any]]:
    profile_id = str(PROFILES[scout]["profileId"])
    if custody is None:
        return inv.put_scout_custody_action(
            inv.build_scout_custody_balance_item(
                unit_campaign_id=unit_campaign_id,
                product_id=product_id,
                profile_id=profile_id,
                campaign_id=str(PROFILES[scout]["campaignId"]),
                with_scout_qty=quantity,
                now_iso=occurred_at,
            )
        )
    return inv.scout_custody_delta_action(
        unit_campaign_id=unit_campaign_id,
        product_id=product_id,
        profile_id=profile_id,
        existing=custody,
        expected_version=_qty(custody, inv.VERSION_ATTRIBUTE),
        with_scout_delta=quantity,
        now_iso=occurred_at,
    )


def _custody_movement(
    unit_campaign_id: str,
    product_id: str,
    scout: str,
    kernel_delta: int,
    scout_delta: int,
    inventory_version: int,
    occurred_at: str,
    key: str,
    movement_type: str = inv.SCOUT_ISSUE,
) -> Tuple[str, Dict[str, Any]]:
    return inv.put_inventory_movement_action(
        inv.build_inventory_movement_item(
            movement_id=str(inv.new_inventory_movement_id()),
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            movement_type=movement_type,
            actor_account_id=account_id(ADMIN),
            occurred_at=occurred_at,
            idempotency_key=key,
            kernel_physical_delta=kernel_delta,
            with_scout_delta=scout_delta,
            profile_id=str(PROFILES[scout]["profileId"]),
            inventory_version=inventory_version,
        )
    )


def _return_plan(
    unit_campaign_id: str,
    product_id: str,
    scout: str,
    quantity: int,
    snapshot: Mapping[str, List[Dict[str, Any]]],
    occurred_at: str,
    key: str,
) -> WritePlan:
    plan = WritePlan()
    balance = snapshot["balance"][0] if snapshot["balance"] else None
    custody = _custody_for(snapshot["custody"], str(PROFILES[scout]["profileId"]))
    if custody is None:
        raise AssertionError("a race for the last custody unit needs custody to be there")
    version = _qty(balance, inv.VERSION_ATTRIBUTE)
    plan.add(
        *inv.inventory_balance_delta_action(
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            existing=balance,
            expected_version=version,
            kernel_physical_delta=quantity,
            now_iso=occurred_at,
        )
    )
    plan.add(
        *inv.scout_custody_delta_action(
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            profile_id=str(PROFILES[scout]["profileId"]),
            existing=custody,
            expected_version=_qty(custody, inv.VERSION_ATTRIBUTE),
            with_scout_delta=-quantity,
            now_iso=occurred_at,
        )
    )
    plan.add(
        *_custody_movement(
            unit_campaign_id,
            product_id,
            scout,
            quantity,
            -quantity,
            version + 1,
            occurred_at,
            key,
            movement_type=inv.SCOUT_RETURN,
        )
    )
    return plan


def race_two_plans(plans: Sequence[WritePlan]) -> Dict[str, Any]:
    client = get_dynamodb_client()
    verdicts: List[Dict[str, Any]] = []
    for attempt, plan in enumerate(plans):
        try:
            client.transact_write_items(TransactItems=plan.transact_items())
            verdicts.append({"attempt": attempt, "committed": True, "code": None, "reasons": None})
        except ClientError as exc:
            verdicts.append(
                {
                    "attempt": attempt,
                    "committed": False,
                    "code": exc.response.get("Error", {}).get("Code"),
                    "reasons": exc.response.get("CancellationReasons"),
                }
            )
    return {"verdicts": verdicts, "committed": sum(1 for verdict in verdicts if verdict["committed"])}


def race_issue_last_kernel(
    inventory_table: Any,
    *,
    lane: SmokeLane = DEFAULT_LANE,
    campaign: Optional[str] = None,
    product_id: Optional[str] = None,
    scout: str = ADMIN,
    quantity: int = 1,
    occurred_at: Optional[str] = None,
) -> Dict[str, Any]:
    campaign, product_id, when = _race_arguments(lane, campaign, product_id, occurred_at, 40)
    snapshot = inv.inventory_position_rows(campaign, product_id)
    plans = [
        _issue_plan(campaign, product_id, scout, quantity, snapshot, when, lane.key(f"race-issue-{attempt}"))
        for attempt in range(2)
    ]
    return race_two_plans(plans)


def _race_arguments(
    lane: SmokeLane, campaign: Optional[str], product_id: Optional[str], occurred_at: Optional[str], step: int
) -> Tuple[str, str, str]:
    return campaign or lane.door_to_door, product_id or lane.butter, occurred_at or lane.moment(step)


def race_return_last_kernel(
    inventory_table: Any,
    *,
    lane: SmokeLane = DEFAULT_LANE,
    campaign: Optional[str] = None,
    product_id: Optional[str] = None,
    scout: str = ADMIN,
    quantity: int = 1,
    occurred_at: Optional[str] = None,
) -> Dict[str, Any]:
    campaign, product_id, when = _race_arguments(lane, campaign, product_id, occurred_at, 41)
    snapshot = inv.inventory_position_rows(campaign, product_id)
    plans = [
        _return_plan(campaign, product_id, scout, quantity, snapshot, when, lane.key(f"race-return-{attempt}"))
        for attempt in range(2)
    ]
    return race_two_plans(plans)


def _marker_needle(order_id: str) -> str:
    return order_id.replace("#", "%23")


def _delete_markers(table: Any, needle: str) -> int:
    items = _paged(
        table,
        FilterExpression="begins_with(pk, :prefix) AND contains(pk, :needle)",
        ExpressionAttributeValues={":prefix": "IDEM#", ":needle": needle},
    )
    for item in items:
        table.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
    return len(items)


RESULT_ID_ATTRIBUTE = "resultId"


def _delete_order_markers(fulfillments_table: Any, order_id: str) -> int:
    items = _paged(
        fulfillments_table,
        FilterExpression="contains(pk, :needle) OR #resultId = :order",
        ExpressionAttributeNames={"#resultId": RESULT_ID_ATTRIBUTE},
        ExpressionAttributeValues={":needle": _marker_needle(order_id), ":order": order_id},
    )
    for item in items:
        fulfillments_table.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
    return len(items)


def clean_stage2_lane(
    inventory_table: Any, orders_table: Any, fulfillments_table: Any, lane: SmokeLane
) -> Dict[str, int]:
    removed = {"inventory": 0, "markers": 0, "orders": 0, "fulfillments": 0}
    campaign_ids = lane.stock_campaign_ids
    for campaign_id in campaign_ids:
        for row in lane_inventory_rows(inventory_table, campaign_id):
            inventory_table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
            removed["inventory"] += 1
        removed["markers"] += _delete_markers(inventory_table, campaign_id)

    for order in lane_orders(orders_table, campaign_ids):
        order_id = str(order["orderId"])
        for row in ful.fulfillment_rows(order_id):
            fulfillments_table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
            removed["fulfillments"] += 1
        removed["markers"] += _delete_order_markers(fulfillments_table, order_id)
        orders_table.delete_item(Key={"campaignId": order["campaignId"], "orderId": order["orderId"]})
        removed["orders"] += 1
    return removed
