from __future__ import annotations

import argparse
import datetime as dt
import functools
import http.client
import importlib.util
import json
import re
import secrets
import sys
import traceback
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils import show_sell_signup_support as stage3

UNIT_TYPE = "Pack"
UNIT_CITY = "Denver"
UNIT_STATE = "CO"
CAMPAIGN_YEAR = 2026

CENSUS_DOCUMENTS = stage3.STAGE_THREE_CENSUS_DOCUMENTS


def census_transport(admin: str) -> Callable[[str, Mapping[str, Any]], Mapping[str, Any]]:

    def transport(document: str, variables: Mapping[str, Any]) -> Mapping[str, Any]:
        return api.gql_raw(admin, CENSUS_DOCUMENTS[document], dict(variables))

    return transport


PREFERRED_PRODUCTS = ("Caramel Corn", "Cheese Popcorn")

LEAD_DAYS = 3

STOCK_PER_PRODUCT = 6

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

LANE_EVENT_PREFIX = "Stage 3 lane w168"

SETUP_DOCUMENTS: dict[str, str] = {
    "createUnit": """
mutation Stage3LaneCreateUnit($input: CreateUnitInput!) {
  createUnit(input: $input) {
    unit { unitId unitType unitNumber city state displayName timezone version updatedAt }
  }
}
""".strip(),
    "unitMetadata": """
query Stage3LaneUnit($unitId: ID!) {
  unit(unitId: $unitId) {
    unitId unitType unitNumber city state displayName timezone splitDefault
    councilNeedBasis version createdAt updatedAt
  }
}
""".strip(),
    "createUnitCampaign": """
mutation Stage3LaneCreateUnitCampaign($input: CreateUnitCampaignInput!) {
  createUnitCampaign(input: $input) {
    unitCampaignId unitId campaignName campaignYear catalogId isActive version
  }
}
""".strip(),
    "createScoutCampaign": """
mutation Stage3LaneCreateCampaign($input: CreateCampaignInput!) {
  createCampaign(input: $input) {
    campaignId profileId campaignName campaignYear catalogId isActive
  }
}
""".strip(),
    "joinUnitCampaign": """
mutation Stage3LaneJoinUnitCampaign($input: JoinUnitCampaignInput!) {
  joinUnitCampaign(input: $input) {
    unitCampaignId unitId campaignId profileId scoutName campaignName status version
  }
}
""".strip(),
}

Row = dict[str, str]


def lane_names(data_id: str, *, unit_number: int) -> dict[str, str]:
    return {
        "dataId": data_id,
        "unitDisplayName": f"Stage 3 Lane {data_id}",
        "unitNumber": str(unit_number),
        "campaignName": f"Stage 3 Show & Sell {data_id}",
        "scoutCampaignName": f"Stage 3 Scout {data_id}",
    }


def event_location(data_id: str) -> str:
    return f"{LANE_EVENT_PREFIX}{data_id.removeprefix('w168')}"


def authorized_lane_ids(current: str, prior: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys([value for value in (current, *prior) if value]))


def cancellable_locations(current: str, prior: Sequence[str], protected: Sequence[str] = ()) -> dict[str, str]:
    locations = {event_location(lane_id): lane_id for lane_id in authorized_lane_ids(current, prior)}
    for lane_id in protected:
        locations.pop(event_location(lane_id), None)
    return locations


def new_data_id(prefix: str = "w168lane") -> str:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%m%d%H%M%S")  # a label, not a claim about the clock
    return f"{prefix}-{stamp}-{secrets.token_hex(2)}"


def sign_in(persona: str) -> str:
    identities = api.qa_identities()
    return api.sign_in(identities[persona]["email"], identities[persona]["password"], api.client_id(), api.region())


def _one(body: Mapping[str, Any]) -> Any:
    return next(iter(body.values()), None)


def _items(body: Mapping[str, Any]) -> list[dict[str, Any]]:
    payload = _one(body)
    return [dict(row) for row in (payload or {}).get("items") or []]


def _key(idempotency_key: str) -> dict[str, str]:
    return {"idempotencyKey": idempotency_key}


def _bare(value: Any) -> str:
    head, sep, rest = str(value or "").partition("#")
    return rest if sep else head


def build_lane(
    admin: str,
    scout: str,
    names: Mapping[str, str],
    catalog_id: str,
    progress: dict[str, Any],
    profile: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    data_id = str(names["dataId"])
    progress["dataId"] = data_id
    unit = _one(
        api.gql(
            admin,
            SETUP_DOCUMENTS["createUnit"],
            {
                "input": {
                    "unitType": UNIT_TYPE,
                    "unitNumber": int(names["unitNumber"]),
                    "city": UNIT_CITY,
                    "state": UNIT_STATE,
                    "displayName": names["unitDisplayName"],
                    "timezone": stage3.UNIT_TIMEZONE,
                    "idempotency": _key(stage3.idempotency_key_for("createUnit", data_id, "unit")),
                }
            },
        )
    )["unit"]
    progress["unitId"] = str(unit["unitId"])
    campaign = _one(
        api.gql(
            admin,
            SETUP_DOCUMENTS["createUnitCampaign"],
            {
                "input": {
                    "unitId": unit["unitId"],
                    "campaignName": names["campaignName"],
                    "campaignYear": CAMPAIGN_YEAR,
                    "catalogId": catalog_id,
                    "idempotency": _key(stage3.idempotency_key_for("createUnitCampaign", data_id, "campaign")),
                }
            },
        )
    )
    progress["unitCampaignId"] = str(campaign["unitCampaignId"])
    join_code = next(
        (
            str(row.get("joinCode") or "")
            for row in _items(
                api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": unit["unitId"]})
            )
            if row.get("unitCampaignId") == campaign["unitCampaignId"]
        ),
        "",
    )
    if not join_code:
        raise AssertionError(f"Unit Campaign {campaign['unitCampaignId']} answers no join code to its own Unit Admin")
    profile = profile or api.my_profiles(scout)[0]
    progress["profileId"] = str(profile["profileId"])
    scout_campaign = _one(
        api.gql(
            scout,
            SETUP_DOCUMENTS["createScoutCampaign"],
            {
                "input": {
                    "profileId": profile["profileId"],
                    "campaignName": names["scoutCampaignName"],
                    "campaignYear": CAMPAIGN_YEAR,
                    "catalogId": catalog_id,
                }
            },
        )
    )
    progress["scoutCampaignId"] = str(scout_campaign["campaignId"])
    _one(
        api.gql(
            scout,
            SETUP_DOCUMENTS["joinUnitCampaign"],
            {
                "input": {
                    "joinCode": join_code,
                    "campaignId": scout_campaign["campaignId"],
                    "idempotency": _key(stage3.idempotency_key_for("joinUnitCampaign", data_id, "join")),
                }
            },
        )
    )
    membership = next(
        (
            row
            for row in _items(
                api.gql(
                    admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": campaign["unitCampaignId"]}
                )
            )
            if row.get("campaignId") == scout_campaign["campaignId"]
        ),
        None,
    )
    if membership is None:
        raise AssertionError(f"the roster of {campaign['unitCampaignId']} does not answer the lane's own join")
    return {
        "dataId": data_id,
        "unitId": str(unit["unitId"]),
        "unitCampaignId": str(campaign["unitCampaignId"]),
        "profileId": str(profile["profileId"]),
        "scoutCampaignId": str(scout_campaign["campaignId"]),
        "membershipStatus": str(membership.get("status") or ""),
    }


def stage3_steps(written: Mapping[str, Any]) -> list[tuple[str, str]]:
    slots = [str(slot["slotId"]) for slot in written.get("slots") or []]
    pairs: list[tuple[str, str]] = []
    if written.get("showAndSellId"):
        pairs.append(("createShowAndSell", "event"))
    pairs += [
        ("recordInventoryReceipt", f"receipt-{index}") for index in range(1, len(written.get("receipts") or []) + 1)
    ]
    if written.get("assignedProducts"):
        pairs.append(("assignShowAndSellInventory", "assign"))
    pairs += [("upsertShowAndSellSlot", f"slot-{index}") for index in range(1, len(slots) + 1)]
    if written.get("signup"):
        pairs.append(("signupScoutForShowAndSellSlot", "signup-1"))
        pairs.append(("cancelShowAndSellSignup", "cancel-signup"))
    pairs += [("deleteShowAndSellSlot", f"delete-slot-{index}") for index in range(1, len(slots) + 1)]
    if written.get("showAndSellId"):
        pairs.append(("cancelShowAndSell", "cancel"))
    return pairs


def write_stage_three_rows(
    admin: str, scout: str, lane: Mapping[str, Any], products: Sequence[str], progress: dict[str, Any]
) -> dict[str, Any]:
    data_id = str(lane["dataId"])
    progress.setdefault("slots", [])
    progress.setdefault("assignedProducts", [])
    progress.setdefault("warnings", [])

    def key(operation: str, step: str) -> str:
        return stage3.idempotency_key_for(operation, data_id, step)

    clock = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=LEAD_DAYS)
    created = _one(
        api.gql(
            admin,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    str(lane["unitCampaignId"]),
                    event_location(data_id),
                    clock.isoformat(),
                    (clock + dt.timedelta(hours=4)).isoformat(),
                    idempotency_key=key("createShowAndSell", "event"),
                )
            },
        )
    )
    event_id = str(created["showAndSellId"])
    progress["showAndSellId"] = event_id
    progress["createdStatus"] = str(created.get("status") or "")
    progress["startAt"] = clock.isoformat()
    progress["receipts"] = [
        _one(
            api.gql(
                admin,
                stage2.STAGE_TWO_DOCUMENTS["recordInventoryReceipt"],
                {
                    "input": stage2.receipt_input(
                        str(lane["unitCampaignId"]),
                        product,
                        STOCK_PER_PRODUCT,
                        idempotency_key=key("recordInventoryReceipt", f"receipt-{index}"),
                    )
                },
            )
        )
        for index, product in enumerate(products, start=1)
    ]
    assigned = _one(
        api.gql(
            admin,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_id,
                    [(product, 2) for product in products],
                    _event_version(admin, event_id),
                    idempotency_key=key("assignShowAndSellInventory", "assign"),
                )
            },
        )
    )
    progress["assignedProducts"] = list(products)
    progress["warnings"] = [
        str(row.get("message") or row.get("code") or "") for row in (assigned or {}).get("warnings") or []
    ]
    for index in (1, 2):
        slot = _one(
            api.gql(
                admin,
                stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
                {
                    "input": stage3.upsert_slot_input(
                        event_id,
                        _event_version(admin, event_id),
                        (clock + dt.timedelta(hours=index - 1)).isoformat(),
                        (clock + dt.timedelta(hours=index)).isoformat(),
                        2,
                        label=f"Shift {index}",
                        idempotency_key=key("upsertShowAndSellSlot", f"slot-{index}"),
                    )
                },
            )
        )
        progress["slots"].append({"slotId": str(slot["slotId"]), "label": f"Shift {index}"})
    signup = _one(
        api.gql(
            scout,
            stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
            {
                "input": stage3.signup_input(
                    event_id,
                    str(progress["slots"][0]["slotId"]),
                    str(lane["scoutCampaignId"]),
                    str(lane["profileId"]),
                    idempotency_key=key("signupScoutForShowAndSellSlot", "signup-1"),
                )
            },
        )
    )
    progress["signup"] = {
        "slotId": str(progress["slots"][0]["slotId"]),
        "status": str((signup or {}).get("status") or ""),
    }
    return progress


def _event_version(admin: str, event_id: str) -> int:
    detail = _one(api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id}))
    return int(detail["version"])


def lane_reads(admin: str, unit_campaign_id: str) -> dict[str, Any]:
    positions = _items(
        api.gql(admin, stage2.STAGE_TWO_DOCUMENTS["inventoryPositions"], {"unitCampaignId": unit_campaign_id})
    )
    movements = _items(
        api.gql(admin, stage2.STAGE_TWO_DOCUMENTS["inventoryMovements"], {"unitCampaignId": unit_campaign_id})
    )
    allocations = _items(
        api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"], {"unitCampaignId": unit_campaign_id})
    )
    events = _items(
        api.gql(
            admin,
            stage3.STAGE_THREE_DOCUMENTS["showAndSells"],
            {"unitCampaignId": unit_campaign_id, "page": {"limit": 50}},
        )
    )
    signups = [
        row
        for event in events
        for row in _items(
            api.gql(
                admin,
                stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
                {"showAndSellId": str(event["showAndSellId"])},
            )
        )
    ]
    return {
        "positionRows": [
            {
                "productId": str(row.get("productId")),
                "kernelPhysicalQty": row.get("kernelPhysicalQty"),
                "assignedOpenQty": row.get("assignedOpenQty"),
                "version": row.get("version"),
            }
            for row in positions
        ],
        "movementRows": len(movements),
        "movementTypes": sorted({str(row.get("movementType")) for row in movements}),
        "allocationRows": [
            {
                "productId": str(row.get("productId")),
                "status": str(row.get("status")),
                "allocatedQty": row.get("allocatedQty"),
                "releasedQty": row.get("releasedQty"),
            }
            for row in allocations
        ],
        "events": [
            {
                "showAndSellId": str(row.get("showAndSellId")),
                "status": str(row.get("status")),
                "startAt": str(row.get("startAt")),
                "version": row.get("version"),
            }
            for row in events
        ],
        "signups": [
            {
                "slotId": str(row.get("slotId")),
                "status": str(row.get("status")),
                "signupVersion": row.get("signupVersion"),
            }
            for row in signups
        ],
    }


def canary_snapshot(admin: str, canary: Mapping[str, Any]) -> dict[str, Any]:
    snapshot = {
        "unit": _one(api.gql(admin, SETUP_DOCUMENTS["unitMetadata"], {"unitId": canary["unitId"]})),
        "unitCampaigns": _items(
            api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": canary["unitId"]})
        ),
        "roster": _items(
            api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": canary["unitCampaignId"]})
        ),
    }
    for row in snapshot["unitCampaigns"]:
        if row.get("joinCode"):
            row["joinCode"] = "*" * len(str(row["joinCode"]))
    missing = [name for name, value in snapshot.items() if not value]
    if missing:
        raise AssertionError(
            f"the canary snapshot for lane {canary.get('dataId')} answered no "
            f"{'/'.join(missing)} row, so a before/after compare on it would be vacuous"
        )
    return snapshot


def teardown(admin: str, scout: str, lane: Mapping[str, Any], written: Mapping[str, Any]) -> list[Row]:
    rows: list[Row] = []
    event_id = str(written.get("showAndSellId") or "")
    data_id = str(lane["dataId"])
    signup = written.get("signup") or {}
    if event_id:
        if signup.get("slotId"):
            rows.append(
                stage3.run_cleanup_step(
                    "§3.7.7 cancel the lane's signup",
                    lambda: _cancel_signup(
                        scout, admin, data_id, event_id, str(signup["slotId"]), str(lane["profileId"])
                    ),
                )
            )
        for index, slot in enumerate(written.get("slots") or [], start=1):
            slot_id = str(slot["slotId"])
            rows.append(
                stage3.run_cleanup_step(
                    "§3.7.7 delete the lane's slot",
                    lambda slot_id=slot_id, index=index, data_id=data_id: _delete_slot(
                        admin, data_id, event_id, slot_id, index
                    ),
                )
            )
        rows.append(
            stage3.run_cleanup_step(
                "§3.7.7 cancel the lane's event",
                lambda: _cancel_event(admin, data_id, event_id, f"Stage 3 lane cleanup {data_id}"),
            )
        )
    if lane.get("scoutCampaignId"):
        rows.append(
            stage3.run_cleanup_step(
                "§3.7.7 remove the lane's roster join",
                lambda: _remove_join(admin, data_id, lane),
            )
        )
        rows.append(
            stage3.run_cleanup_step(
                "§3.7.7 delete the lane's Scout Campaign",
                lambda: _remove_scout_campaign(scout, lane),
            )
        )
    return rows


def _delete_scout_campaign(scout: str, campaign_id: str) -> bool:
    try:
        api.gql(scout, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"], {"campaignId": campaign_id})
    except api.GraphQLError as exc:
        if "NOT_FOUND" in (getattr(exc, "codes", None) or []):
            return False
        raise
    answer = api.gql_raw(scout, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["scoutCampaign"], {"campaignId": campaign_id})
    if (answer.get("data") or {}).get("getCampaign"):
        raise AssertionError(f"{campaign_id} is still answered by getCampaign after deleteCampaign")
    return True


def _remove_scout_campaign(scout: str, lane: Mapping[str, Any]) -> str:
    campaign_id = str(lane["scoutCampaignId"])
    if not _delete_scout_campaign(scout, campaign_id):
        return f"{campaign_id} answers NOT_FOUND — this lane's Scout Campaign row is already gone"
    return (
        "the Scout Campaign row is no longer answered by getCampaign; its guard row stays and the sweep "
        "names it by Campaign id"
    )


def _remove_join(admin: str, data_id: str, lane: Mapping[str, Any]) -> str:
    roster = _items(
        api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": lane["unitCampaignId"]})
    )
    row = next((item for item in roster if str(item.get("campaignId")) == str(lane["scoutCampaignId"])), None)
    if row is None:
        return "nothing to remove — the roster answers no join for the lane's own Scout Campaign"
    _one(
        api.gql(
            admin,
            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["removeMembership"],
            {
                "input": stage2.remove_membership_input(
                    str(lane["unitCampaignId"]),
                    str(lane["scoutCampaignId"]),
                    int(row.get("version") or 1),
                    int(row.get("guardVersion") or 1),
                    idempotency_key=stage3.idempotency_key_for("removeUnitCampaignMembership", data_id, "remove-join"),
                )
            },
        )
    )
    again = _items(
        api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": lane["unitCampaignId"]})
    )
    status = next(
        (str(item.get("status")) for item in again if str(item.get("campaignId")) == str(lane["scoutCampaignId"])),
        "absent",
    )
    if status not in {"REMOVED", "absent"}:
        raise AssertionError(f"the roster still answers this join as {status} after removeUnitCampaignMembership")
    return f"roster join answered {status} on re-read; the guard row itself stays and the sweep names it by Campaign id"


def _standing_commitments(scout: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for profile in api.my_profiles(scout):
        body = api.gql(
            scout,
            stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
            {"profileId": str(profile["profileId"]), "includeCancelled": True, "page": {"limit": 50}},
        )
        rows += [{**dict(row), "profileId": str(profile["profileId"])} for row in _items(body)]
    return rows


def _active_commitments(scout: str) -> list[dict[str, Any]]:
    return [row for row in _standing_commitments(scout) if str(row.get("status") or "") == "ACTIVE"]


def _event_detail(admin: str, event_id: str) -> Mapping[str, Any]:
    return _one(api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id})) or {}


def _cancel_signup(
    scout: str,
    admin: str,
    data_id: str,
    event_id: str,
    slot_id: str,
    profile_id: str,
    step: str = "cancel-signup",
    version: int | None = None,
) -> str:
    board_error = ""
    try:
        board = _items(api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"], {"showAndSellId": event_id}))
    except api.GraphQLError as exc:
        board, board_error = [], f"{exc.args[0] if exc.args else exc}"
    row = next((item for item in board if str(item.get("slotId")) == slot_id), None)
    if row is not None:
        version, source = int(row.get("version") or row.get("signupVersion") or 1), "the Kernel's signup board"
    elif version is not None:
        source = f"the Scout's own ScoutCommitment projection, the board read having answered {board_error!r}"
    else:
        return "nothing to remove — the event answers no signup row for that slot"
    try:
        _one(
            api.gql(
                scout,
                stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                {
                    "input": stage3.cancel_signup_input(
                        event_id,
                        slot_id,
                        profile_id,
                        version,
                        idempotency_key=stage3.idempotency_key_for("cancelShowAndSellSignup", data_id, step),
                    )
                },
            )
        )
    except api.GraphQLError as exc:
        if "CONFLICT" not in (exc.codes or []) or "already cancelled" not in str(exc).lower():
            raise
        return "already cancelled: the place was released during the lane and stays history"
    if row is not None:
        again = _items(api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"], {"showAndSellId": event_id}))
        status = next((str(item.get("status")) for item in again if str(item.get("slotId")) == slot_id), "absent")
    else:
        commitment = next(
            (
                item
                for item in _standing_commitments(scout)
                if str(item.get("showAndSellId")) == event_id and str(item.get("slotId")) == slot_id
            ),
            None,
        )
        status = str(commitment.get("status")) if commitment else "absent"
    if status == "ACTIVE":
        raise AssertionError(f"the signup still answers as {status} after cancelShowAndSellSignup")
    return (
        f"signup of {profile_id} in slot {slot_id} answered {status} on re-read of {source}; "
        f"the version sent was {version} and the signup row itself stays as history"
    )


def _delete_slot(admin: str, data_id: str, event_id: str, slot_id: str, index: int) -> str:
    _one(
        api.gql(
            admin,
            stage3.STAGE_THREE_DOCUMENTS["deleteShowAndSellSlot"],
            {
                "input": stage3.delete_slot_input(
                    event_id,
                    slot_id,
                    _event_version(admin, event_id),
                    idempotency_key=stage3.idempotency_key_for(
                        "deleteShowAndSellSlot", data_id, f"delete-slot-{index}"
                    ),
                )
            },
        )
    )
    remaining = [
        str(slot.get("slotId"))
        for slot in (
            _one(api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id})) or {}
        ).get("slots")
        or []
    ]
    if slot_id in remaining:
        raise AssertionError(f"slot {slot_id} is still answered after the delete")
    return f"slot {slot_id} is no longer answered by the event ({len(remaining)} slot(s) left)"


def _cancel_event(admin: str, data_id: str, event_id: str, reason: str) -> str:
    _one(
        api.gql(
            admin,
            stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSell"],
            {
                "input": stage3.cancel_event_input(
                    event_id,
                    _event_version(admin, event_id),
                    reason,
                    idempotency_key=stage3.idempotency_key_for("cancelShowAndSell", data_id, "cancel"),
                )
            },
        )
    )
    detail = _one(api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id}))
    return f"event answered {detail.get('status')} with reason {detail.get('cancellationReason')!r}"


def sweep_tokens(
    lane: Mapping[str, Any], written: Mapping[str, Any] | None, extra_steps: Sequence[str] = ()
) -> list[str]:
    data_id = str(lane["dataId"])
    tokens = [
        f"{kind}={_bare(lane[field])}"
        for kind, field in (("unit", "unitId"), ("unit-campaign", "unitCampaignId"), ("campaign", "scoutCampaignId"))
        if lane.get(field)
    ]
    for operation, step, field in (
        ("createUnit", "unit", "unitId"),
        ("createUnitCampaign", "campaign", "unitCampaignId"),
        ("joinUnitCampaign", "join", "scoutCampaignId"),
    ):
        if lane.get(field):
            tokens.append(f"idem={stage3.idempotency_key_for(operation, data_id, step)}")
    steps = stage3_steps(written) if written else []
    tokens += [f"idem={stage3.idempotency_key_for(operation, data_id, step)}" for operation, step in steps]
    tokens += [f"idem={stage3.idempotency_key_for('cancelShowAndSellSignup', data_id, step)}" for step in extra_steps]
    if lane.get("scoutCampaignId"):
        tokens.append(f"idem={stage3.idempotency_key_for('removeUnitCampaignMembership', data_id, 'remove-join')}")
    return list(dict.fromkeys(tokens))


def classify_sweep(lines: Sequence[str]) -> dict[str, list[str]]:
    classes: dict[str, list[str]] = {"left": [], "failed": [], "unknown": [], "history": [], "kept": [], "blocked": []}
    for line in lines:
        text = line.strip()
        for word, bucket in (
            ("LEFT", "left"),
            ("FAILED", "failed"),
            ("UNKNOWN", "unknown"),
            ("HISTORY", "history"),
            ("kept", "kept"),
            ("BLOCKED", "blocked"),
        ):
            if text.startswith(word):
                classes[bucket].append(text)
                break
    return classes


@functools.lru_cache(maxsize=1)
def _fixture_tool() -> Any:
    path = Path(__file__).resolve().parents[2] / "scripts" / "qa_fixture.py"
    spec = importlib.util.spec_from_file_location("qa_fixture_lane_tool", path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"cannot load the sanctioned fixture tool at {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _key_shape(pk: str, sk: str) -> str:
    if pk.startswith("JOIN_CODE#"):
        pk = "JOIN_CODE/****************"
    return f"{_UUID.sub('<id>', pk)}/{_UUID.sub('<id>', sk)}"


def residue_census(lane_ids: Sequence[str], own_ids: Sequence[str]) -> tuple[list[Row], dict[str, Any]]:
    tool = _fixture_tool()
    client = tool.ddb()
    wanted = [value for value in lane_ids if value]
    mine = [value for value in own_ids if value]
    detail: dict[str, Any] = {}
    rows: list[Row] = []
    survivors: list[str] = []
    for _label, (table, _keys, _owner) in tool.SWEEP_TABLES.items():
        try:
            shapes, hits, scanned = _scan_for_ids(client, table, wanted, tool)
        except (BotoCoreError, ClientError, RuntimeError) as exc:
            detail[table] = {"blocked": f"{type(exc).__name__}: {str(exc)[:200]}"}
            rows.append(
                stage3.cleanup_row(
                    "§3.7.7 enumerate the residue a sweep report never names",
                    f"{table}: blocked — this identity cannot open the table, so its residue is answered by the "
                    "product read census above rather than by a scan",
                )
            )
            continue
        detail[table] = {"rows": scanned, "shapes": shapes, "examples": [masked for masked, _ in hits][:6]}
        for shape, count in shapes.items():
            rows.append(
                stage3.cleanup_row(
                    "§3.7.7 enumerate the residue a sweep report never names",
                    f"{table}: {count} row(s) of shape {shape} still answer this card's lane ids "
                    f"({', '.join(sorted(wanted)[:3])}…); no sweep rule describes that key shape, so the "
                    "sweeper neither takes it nor reports it, and no shipped mutation deletes it",
                )
            )
        for masked, raw_key in hits:
            if any(value in raw_key for value in mine):
                survivors.append(f"{table} {masked}")
    rows.append(
        stage3.cleanup_row(
            "§3.7.7 re-read this run's own ids in every readable swept table",
            f"{'this run left 0 row(s): ' + ', '.join(mine) + ' answer nothing in any readable swept table'}"
            if not survivors
            else f"this run still answers {len(survivors)} row(s): {'; '.join(survivors[:6])}",
            stage2.CLEANUP_OBSERVED if not survivors else stage2.CLEANUP_FAILED,
        )
    )
    return rows, detail


def _scan_for_ids(
    client: Any, table: str, wanted: Sequence[str], tool: Any
) -> tuple[dict[str, int], list[tuple[str, str]], int]:
    shapes: dict[str, int] = {}
    hits: list[tuple[str, str]] = []
    scanned = 0
    scan_kw: dict[str, Any] = {"TableName": table, "ConsistentRead": False}
    while True:
        page = client.scan(**scan_kw)
        for item in page.get("Items", []):
            flat = tool._strings(item)
            pk, sk = flat.get("pk", ""), flat.get("sk", "")
            if not any(any(who in value for who in wanted) for value in (pk, sk)):
                continue
            shape = _key_shape(pk, sk)
            shapes[shape] = shapes.get(shape, 0) + 1
            hits.append((shape, f"{pk}/{sk}"))
            scanned += 1
        if "LastEvaluatedKey" not in page:
            return shapes, hits, scanned
        scan_kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def sweep_row(tokens: Sequence[str], census: Mapping[str, str]) -> tuple[Row, dict[str, Any]]:
    exit_code, _blocked, lines = stage2.fixture_sweep(tokens)
    classes = classify_sweep(lines)
    unproven = [line for line in classes["blocked"] if not stage3.is_census_statement(census.get(_table_of(line), ""))]
    verdict = stage2.sweep_verdict(
        left=classes["left"],
        failed=classes["failed"],
        unknown=classes["unknown"],
        history=classes["history"],
        blocked=classes["blocked"],
        unproven=unproven,
        exit_code=exit_code,
    )
    summary = (
        f"sweep over {len(tokens)} typed lane token(s): exit {exit_code}; "
        f"{len(classes['kept'])} row(s) kept as another tenant's or a soft-removed roster row, "
        f"{len(classes['unknown'])} unresolved, {len(classes['left'])} left, {len(classes['failed'])} failed, "
        f"{len(classes['history'])} history row(s) retained, {len(classes['blocked'])} table(s) unreadable, "
        f"{len(unproven)} of them unproven"
    ) + "".join(f"; residue census: {census.get(_table_of(line), '')}" for line in classes["blocked"])
    detail = {"exitCode": exit_code, "tokens": list(tokens), "unproven": unproven, "report": lines, **classes}
    return {"acceptance": "§3.7.7 lane sweep", "summary": summary, "result": verdict}, detail


def _table_of(blocked_line: str) -> str:
    _word, _space, rest = blocked_line.partition(" ")
    table, _colon, _reason = rest.partition(":")
    return table.strip()


def _shared_catalog(admin: str) -> tuple[str, list[str]]:
    body = api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["managedCatalogs"], {})
    rows = [dict(row) for row in (_one(body) or [])]
    chosen = next((row for row in rows if str(row.get("catalogType")) == "ADMIN_MANAGED"), {})
    return str(chosen.get("catalogId") or ""), [str(row.get("productId")) for row in chosen.get("products") or []]


LANE_MARKER_KEYS: tuple[tuple[str, str], ...] = (
    ("createUnit", "unit"),
    ("createUnitCampaign", "campaign"),
    ("joinUnitCampaign", "join"),
    ("removeUnitCampaignMembership", "remove-join"),
    ("createShowAndSell", "event"),
    ("recordInventoryReceipt", "receipt-1"),
    ("recordInventoryReceipt", "receipt-2"),
    ("assignShowAndSellInventory", "assign"),
    ("upsertShowAndSellSlot", "slot-1"),
    ("upsertShowAndSellSlot", "slot-2"),
    ("signupScoutForShowAndSellSlot", "signup-1"),
    ("cancelShowAndSellSignup", "cancel-signup"),
    ("deleteShowAndSellSlot", "delete-slot-1"),
    ("deleteShowAndSellSlot", "delete-slot-2"),
    ("cancelShowAndSell", "cancel"),
)


def _lane_units(admin: str) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        body = _one(
            api.gql(
                admin,
                """
query Stage3LaneUnits($limit: Int, $cursor: String) {
  myUnits(page: {limit: $limit, cursor: $cursor}) {
    items { unitId unitType unitNumber city state displayName }
    pageInfo { endCursor hasNextPage }
  }
}
""".strip(),
                {"limit": 50, "cursor": cursor},
            )
        )
        units += [dict(row) for row in (body or {}).get("items") or []]
        page_info = (body or {}).get("pageInfo") or {}
        if not page_info.get("hasNextPage") or not page_info.get("endCursor"):
            return units
        cursor = str(page_info["endCursor"])


def prior_lane(admin: str, scout: str, data_id: str) -> dict[str, Any]:
    scout_campaigns = _lane_scout_campaigns(scout, data_id)
    unit = next(
        (row for row in _lane_units(admin) if str(row.get("displayName") or "") == f"Stage 3 Lane {data_id}"),
        None,
    )
    if unit is None:
        return {
            "dataId": data_id,
            "found": "no Unit answered this lane's display name",
            "scoutCampaignIds": scout_campaigns,
        }
    unit_id = str(unit["unitId"])
    campaigns = _items(api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": unit_id}))
    named = [
        _bare(row["unitCampaignId"])
        for row in campaigns
        if str(row.get("campaignName") or "") == f"Stage 3 Show & Sell {data_id}"
    ]
    joins = [
        _bare(row.get("campaignId"))
        for campaign in named
        for row in _items(api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": campaign}))
        if row.get("campaignId")
    ]
    return {
        "dataId": data_id,
        "unitId": _bare(unit_id),
        "unitCampaignIds": named,
        "scoutCampaignIds": sorted({join for join in joins + scout_campaigns if join}),
    }


def _lane_scout_campaigns(scout: str, data_id: str) -> list[str]:
    return [
        _bare(row.get("campaignId"))
        for profile in api.my_profiles(scout)
        for row in (
            (
                _one(
                    api.gql(
                        scout,
                        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["scoutCampaigns"],
                        {"profileId": str(profile["profileId"])},
                    )
                )
                or {}
            ).get("campaigns")
            or []
        )
        if str(row.get("campaignName") or "") == f"Stage 3 Scout {data_id}"
    ]


def _recover_standing_events(
    admin: str, scout: str, data_id: str, unit_campaign_ids: Sequence[str]
) -> tuple[list[Row], list[str]]:
    rows: list[Row] = []
    steps: list[str] = []
    fixture = {_bare(profile["profileId"]) for profile in api.my_profiles(scout)}
    for campaign in unit_campaign_ids:
        events = _items(
            api.gql(
                admin,
                stage3.STAGE_THREE_DOCUMENTS["showAndSells"],
                {"unitCampaignId": campaign, "page": {"limit": 50}},
            )
        )
        for event in events:
            event_id = str(event["showAndSellId"])
            status = str(event.get("status") or "")
            location = str(event.get("locationName") or "")
            if location != event_location(data_id):
                rows.append(
                    stage3.cleanup_row(
                        "§3.7.7 cancel an event an earlier attempt left",
                        f"{event_id} on Unit Campaign {campaign} answers location {location!r}, which is not lane "
                        f"{data_id}'s own event ({event_location(data_id)!r}): left standing, because a signup "
                        "cancelled on a near match cannot be re-created in its slot",
                        stage2.CLEANUP_BLOCKED,
                    )
                )
                continue
            if status not in {"DRAFT", "SCHEDULED"}:
                rows.append(
                    stage3.cleanup_row(
                        "§3.7.7 cancel an event an earlier attempt left",
                        f"{event_id} answers {status}: cancellation is legal only before the event starts, so this "
                        "row is enumerated as retained rather than removed",
                        stage2.CLEANUP_BLOCKED,
                    )
                )
                continue
            detail = _event_detail(admin, event_id)
            board = _items(
                api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"], {"showAndSellId": event_id})
            )
            for index, slot in enumerate(detail.get("slots") or [], start=1):
                slot_id = str(slot["slotId"])
                signup = next(
                    (
                        row
                        for row in board
                        if str(row.get("slotId")) == slot_id
                        and str(row.get("status")) == "ACTIVE"
                        and _bare(row.get("profileId", "")) in fixture
                    ),
                    None,
                )
                if signup is not None:
                    step = f"cancel-signup-{slot_id}"
                    steps.append(step)
                    rows.append(
                        stage3.run_cleanup_step(
                            "§3.7.7 cancel a signup an earlier attempt left",
                            lambda slot_id=slot_id, step=step, event_id=event_id, profile=str(signup["profileId"]): (
                                _cancel_signup(scout, admin, data_id, event_id, slot_id, profile, step)
                            ),
                        )
                    )
                rows.append(
                    stage3.run_cleanup_step(
                        "§3.7.7 delete a slot an earlier attempt left",
                        lambda slot_id=slot_id, index=index, event_id=event_id: _delete_slot(
                            admin, data_id, event_id, slot_id, index
                        ),
                    )
                )
            rows.append(
                stage3.run_cleanup_step(
                    "§3.7.7 cancel an event an earlier attempt left",
                    lambda event_id=event_id: _cancel_event(
                        admin, data_id, event_id, f"Stage 3 lane cleanup {data_id}"
                    ),
                )
            )
    return rows, steps


def recover_standing_commitments(
    admin: str,
    scout: str,
    data_id: str,
    prior: Sequence[str] = (),
    protected: Sequence[str] = (),
) -> tuple[list[Row], list[str], list[dict[str, Any]]]:
    rows: list[Row] = []
    steps: list[str] = []
    locations = cancellable_locations(data_id, prior, protected)
    allowed = ", ".join(sorted(locations.values())) or "none"
    for position, commitment in enumerate(_standing_commitments(scout), start=1):
        event_id = str(commitment.get("showAndSellId") or "")
        slot_id = str(commitment.get("slotId") or "")
        if str(commitment.get("status") or "") != "ACTIVE":
            continue
        where = f"event {event_id} slot {slot_id} profile {commitment.get('profileId')}"
        try:
            detail = _event_detail(admin, event_id)
        except api.GraphQLError as exc:
            rows.append(
                stage3.cleanup_row(
                    "§3.7.7 read back the Scout's ACTIVE commitments",
                    f"{where}: the event read answered {exc.args[:1]!r}, so this row cannot be attributed to a "
                    f"lane this run may write against ({allowed}) and nothing is written against it",
                    stage2.CLEANUP_BLOCKED,
                )
            )
            continue
        location = str(detail.get("locationName") or "")
        owner = locations.get(location)
        if owner is None:
            rows.append(
                stage3.cleanup_row(
                    "§3.7.7 read back the Scout's ACTIVE commitments",
                    f"{where} answers ACTIVE on an event named {location!r}, the event of no lane this run is "
                    f"authorized to write against ({allowed}): left standing, because a cancelled signup cannot "
                    "be re-created in the same slot",
                )
            )
            continue
        step = f"recover-commitment-{position}"
        steps.append(step)
        row = stage3.run_cleanup_step(
            "§3.7.7 give back a commitment an earlier attempt of a named lane left",
            lambda event_id=event_id, slot_id=slot_id, step=step, commitment=commitment: _cancel_signup(
                scout,
                admin,
                data_id,
                event_id,
                slot_id,
                str(commitment["profileId"]),
                step,
            ),
        )
        row["summary"] = (
            f"lane {owner}'s event {event_id} ({location!r}) slot {slot_id}: commitment answered ACTIVE at "
            f"{commitment.get('startAt')}..{commitment.get('endAt')} — {row['summary']}"
        )
        rows.append(row)
    still_active = _active_commitments(scout)
    ours: list[str] = []
    for row in still_active:
        try:
            location = str(_event_detail(admin, str(row.get("showAndSellId") or "")).get("locationName") or "")
        except api.GraphQLError as exc:
            rows.append(
                stage3.cleanup_row(
                    "§3.7.7 read back the Scout's commitment set",
                    f"event {row.get('showAndSellId')} slot {row.get('slotId')} answers ACTIVE and its event read "
                    f"answered {exc.args[:1]!r}, so it cannot be attributed and nothing is written against it",
                    stage2.CLEANUP_BLOCKED,
                )
            )
            continue
        if location in locations:
            ours.append(f"lane {locations[location]}: {row.get('showAndSellId')}/{row.get('slotId')}")
    rows.append(
        stage3.cleanup_row(
            "§3.7.7 read back the Scout's commitment set",
            f"myScoutCommitments answers {len(still_active)} ACTIVE commitment(s) after this pass "
            f"({len(steps)} cancellation(s) sent): "
            + "; ".join(
                f"{row.get('showAndSellId')}/{row.get('slotId')} on {row.get('startAt')} (profile {row.get('profileId')})"
                for row in still_active
            )
            + f"; {len(ours)} of them belong to a lane this run is authorized to clear"
            + (
                f" ({'; '.join(ours)}) — its signup is still standing, so this run did not finish the job"
                if ours
                else ""
            ),
            stage2.CLEANUP_OBSERVED if not ours else stage2.CLEANUP_BLOCKED,
        )
    )
    return rows, steps, still_active


def _lane_profile(scout: str, busy: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
    taken = {str(row.get("profileId")) for row in busy}
    profiles = api.my_profiles(scout)
    return next((row for row in profiles if str(row["profileId"]) not in taken), profiles[0])


def sweep_prior(
    admin: str,
    scout: str,
    data_ids: Sequence[str],
    transport: Callable[[str, Mapping[str, Any]], Mapping[str, Any]],
) -> list[Row]:
    rows: list[Row] = []
    for data_id in data_ids:
        found = prior_lane(admin, scout, data_id)
        standing = found.get("unitId") or found.get("unitCampaignIds") or found.get("scoutCampaignIds")
        if not standing:
            rows.append(
                stage3.cleanup_row(
                    "§3.7.7 sweep an earlier attempt",
                    f"{data_id}: nothing to remove — {found.get('found', 'no row answered this naming template')}",
                )
            )
            continue
        recovery, steps = _recover_standing_events(admin, scout, data_id, found.get("unitCampaignIds") or [])
        rows += recovery
        removed = [
            campaign for campaign in found.get("scoutCampaignIds") or [] if _delete_scout_campaign(scout, campaign)
        ]
        tokens = [
            *([f"unit={found['unitId']}"] if found.get("unitId") else []),
            *(f"unit-campaign={campaign}" for campaign in found.get("unitCampaignIds") or []),
            *(f"campaign={campaign}" for campaign in found.get("scoutCampaignIds") or []),
            *(f"idem={stage3.idempotency_key_for(operation, data_id, step)}" for operation, step in LANE_MARKER_KEYS),
            *(f"idem={stage3.idempotency_key_for('cancelShowAndSellSignup', data_id, step)}" for step in steps),
        ]
        census = stage3.stage_three_residue_census(
            transport, found.get("unitCampaignIds") or [], found.get("scoutCampaignIds") or []
        )
        row, _detail = sweep_row(tokens, census)
        row["summary"] = (
            f"{data_id} ({len(tokens)} token(s); {len(removed)} Scout Campaign row(s) taken by deleteCampaign first): "
            f"{row['summary']}"
        )
        rows.append(row)
    return rows


def show_and_sell_residue(admin: str, lane: Mapping[str, Any], written: Mapping[str, Any]) -> dict[str, Any]:
    table = stage3.show_and_sells_table()
    event_id = str(written.get("showAndSellId") or "")
    if not event_id:
        return {
            "table": table,
            "eventRows": [],
            "signupRows": [],
            "note": f"{table}: this lane wrote no event, so it leaves no aggregate or signup row of these shapes",
        }
    detail = _event_detail(admin, event_id)
    signups = _items(api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"], {"showAndSellId": event_id}))
    return {
        "table": table,
        "partitionKey": f"SHOW_AND_SELL#{event_id}",
        "eventRows": [
            {
                "sk": "METADATA",
                "status": str(detail.get("status") or ""),
                "startAt": str(detail.get("startAt") or ""),
                "version": detail.get("version"),
            }
        ],
        "signupRows": [
            {"sk": f"SIGNUP#{row.get('slotId')}#{row.get('profileId')}", "status": str(row.get("status") or "")}
            for row in signups
        ],
        "slotRows": [str(slot.get("slotId")) for slot in detail.get("slots") or []],
        "note": (
            f"{table}: {len(signups) + 1} row(s) under {event_id} answer this lane — one METADATA row and "
            f"{len(signups)} SIGNUP row(s); no shipped path deletes either, and the sweeper's table list "
            "never opens this table, so they are enumerated here rather than reported clean"
        ),
    }


def retained_commitment_rows(scout: str, event_ids: Sequence[str]) -> tuple[list[Row], int]:
    named = {str(value) for value in event_ids if value}
    rows: list[Row] = []
    if not named:
        return rows, 0
    for commitment in _standing_commitments(scout):
        event_id = str(commitment.get("showAndSellId") or "")
        if event_id in named:
            rows.append(
                stage3.cleanup_row(
                    "§3.7.7 read the retained Show & Sell rows back after every sweep",
                    f"myScoutCommitments still answers {stage3.show_and_sells_table()} "
                    f"SIGNUP#{commitment.get('slotId')}#{commitment.get('profileId')} of event {event_id} as "
                    f"{commitment.get('status')}, after the teardown and both sweeps ran",
                )
            )
    return rows, len(rows)


GUARD_SORT_KEY = "MEMBERSHIP_GUARD"
METADATA_SORT_KEY = "METADATA"

GUARD_ABSENT = "verified-absent"
GUARD_LIVE_JOIN = "live-join"
GUARD_LIVE_SCOUT_CAMPAIGN = "live-scout-campaign"
GUARD_OTHER_TENANT = "other-tenant"
GUARD_NOT_THIS_CARD = "not-this-card"
GUARD_CARD_RESIDUE = "card-residue"
GUARD_UNPROVEN = "unproven-dead"
GUARD_OWNER_UNPROVEN = "unproven-owner"
GUARD_UNREADABLE = "unreadable"

GUARD_NAMED_FAILURES = (GUARD_CARD_RESIDUE, GUARD_UNPROVEN, GUARD_OWNER_UNPROVEN, GUARD_UNREADABLE)

CARD_CLAIM_LABELS: tuple[str, ...] = ("w168qa", "w168qb", "w168lane", "w168can", "w168probe")


def _table_named(tool: Any, label: str) -> str:
    unit_table = tool.SWEEP_TABLES["units"][0]
    name = unit_table.replace("-units-", f"-{label}-")
    if name == unit_table:
        raise AssertionError(f"the sweeper's table map cannot name {label!r}: it answers {unit_table}")
    return name


def _refusal(table: str, exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    called = re.search(r"when calling the (\w+) operation", text)
    perform = re.search(r"not authorized to perform: ([\w:]+)", text)
    if called and perform:
        return f"{table}: {called.group(1)} is not granted to this identity ({perform.group(1)} denied)"
    return f"{table}: {type(exc).__name__}: {text}"


def _read_item(client: Any, tool: Any, table: str, key: Mapping[str, str]) -> tuple[dict[str, str], str]:
    try:
        page = client.get_item(
            TableName=table,
            Key={name: {"S": value} for name, value in key.items()},
            ConsistentRead=True,
        )
    except (BotoCoreError, ClientError, RuntimeError) as exc:
        return {}, _refusal(table, exc)
    item = page.get("Item")
    return (tool._strings(item), "") if item else ({}, "")


def _guard_population(client: Any, tool: Any, table: str) -> list[str]:
    found: list[str] = []
    scan_kw: dict[str, Any] = {
        "TableName": table,
        "FilterExpression": "sk = :sk",
        "ExpressionAttributeValues": {":sk": {"S": GUARD_SORT_KEY}},
    }
    while True:
        page = client.scan(**scan_kw)
        for item in page.get("Items", []):
            flat = tool._strings(item)
            campaign = flat.get("campaignId") or flat.get("pk", "")
            found.append(_bare(campaign).removeprefix("CAMPAIGN#"))
        token = page.get("LastEvaluatedKey")
        if not token:
            return sorted(set(found))
        scan_kw["ExclusiveStartKey"] = token


def _unproven_profile(why: str) -> dict[str, Any]:
    return {
        "profileRow": {},
        "profileLocated": 0,
        "profileConfirmed": False,
        "profileUnprovenWhy": why,
        "profileError": "",
    }


def _profile_row(client: Any, tool: Any, table: str, profile_key: str) -> dict[str, Any]:
    evidence = _unproven_profile("")
    try:
        page = client.query(
            TableName=table,
            IndexName="profileId-index",
            KeyConditionExpression="profileId = :profile_id",
            ExpressionAttributeValues={":profile_id": {"S": profile_key}},
        )
    except (BotoCoreError, ClientError, RuntimeError) as exc:
        evidence["profileError"] = _refusal(table, exc)
        return evidence
    located = [tool._strings(item) for item in page.get("Items", [])]
    evidence["profileLocated"] = len(located)
    if not located:
        evidence["profileUnprovenWhy"] = "the profileId-index projection answers no row for it"
        return evidence
    owners = list(dict.fromkeys(str(item.get("ownerAccountId", "")) for item in located if item.get("ownerAccountId")))
    if not owners:
        evidence["profileUnprovenWhy"] = (
            f"the {len(located)} projection(s) carry no ownerAccountId, so the base-table key that would "
            "confirm the row cannot be built from them"
        )
        return evidence
    confirmed: list[dict[str, str]] = []
    for owner in owners:
        item, error = _read_item(client, tool, table, {"ownerAccountId": owner, "profileId": profile_key})
        if error:
            evidence["profileError"] = error
            return evidence
        if item:
            confirmed.append(item)
    if not confirmed:
        evidence["profileUnprovenWhy"] = (
            f"the index still projects {len(located)} row(s) for it and none of the base-table keys they name "
            "answers an item, which is the stale projection a transfer or delete leaves behind"
        )
        return evidence
    if len(confirmed) > 1:
        evidence["profileUnprovenWhy"] = (
            f"{len(confirmed)} base-table rows answer the same profileId, so which account owns it is genuinely "
            "ambiguous — the same ambiguity public_orders_offer refuses to guess at"
        )
        return evidence
    evidence["profileRow"] = confirmed[0]
    evidence["profileConfirmed"] = True
    return evidence


def _fixture_allowlist(tool: Any) -> dict[str, str]:
    have = tool.pool_users(tool.cip())
    identities: dict[str, str] = {}
    for address in tool.emails().values():
        user = have.get(address)
        sub = tool._attrs(user).get("sub") if user else ""
        if sub:
            identities[sub] = address
    return identities


def guard_facts(
    client: Any,
    tool: Any,
    table: str,
    campaigns_table: str,
    profiles_table: str,
    campaign_id: str,
    identities: Mapping[str, str],
    labels: Sequence[str],
) -> dict[str, Any]:
    key = {"pk": f"SCOUT_CAMPAIGN#CAMPAIGN#{campaign_id}", "sk": GUARD_SORT_KEY}
    guard, guard_error = _read_item(client, tool, table, key)
    profile_key = guard.get("profileId", "")
    evidence = (
        _profile_row(client, tool, profiles_table, profile_key)
        if profile_key
        else _unproven_profile("the guard row carries no profileId, so no Profile row can be named for it")
    )
    profile = evidence["profileRow"]
    owner = _bare(profile.get("ownerAccountId", ""))
    active = _bare(guard.get("activeUnitCampaignId", ""))
    standing, standing_error = (
        _read_item(client, tool, table, {"pk": f"UNIT_CAMPAIGN#{active}", "sk": METADATA_SORT_KEY})
        if active
        else ({}, "")
    )
    scout, scout_error = ({}, "")
    if guard:
        if profile_key:
            scout, scout_error = _read_item(
                client,
                tool,
                campaigns_table,
                {"profileId": profile_key, "campaignId": guard.get("campaignId") or f"CAMPAIGN#{campaign_id}"},
            )
        else:
            scout_error = f"{campaigns_table}: the guard row carries no profileId, so the base-row key cannot be built"
    return {
        "campaignId": campaign_id,
        "guardKey": f"{key['pk']}/{key['sk']}",
        "guardPresent": bool(guard),
        "guardError": guard_error,
        "profileId": _bare(profile_key),
        "sellerName": str(profile.get("sellerName", "")),
        "ownerAddress": identities.get(owner, ""),
        "ownerInFixtureAllowlist": bool(owner) and owner in identities,
        "profileLocated": int(evidence["profileLocated"]),
        "profileConfirmed": bool(evidence["profileConfirmed"]),
        "profileUnprovenWhy": str(evidence["profileUnprovenWhy"]),
        "profileError": str(evidence["profileError"]),
        "activeUnitCampaignId": active,
        "activeUnitCampaignName": str(standing.get("campaignName", "")),
        "activeJoinStands": bool(standing),
        "activeJoinError": standing_error,
        "scoutCampaignStands": bool(scout),
        "scoutCampaignError": scout_error,
        "claimLabel": next((name for name in labels if name and name in str(profile.get("sellerName", ""))), ""),
        "updatedAt": str(guard.get("updatedAt", "")),
    }


def guard_disposition(fact: Mapping[str, Any]) -> tuple[str, str]:
    if fact["guardError"]:
        return GUARD_UNREADABLE, f"the read of {fact['guardKey']} was refused — {fact['guardError']}"
    if not fact["guardPresent"]:
        return GUARD_ABSENT, f"a strongly consistent GetItem of {fact['guardKey']} answers no item"
    named_profile = fact["profileId"] or "none on the guard"
    if fact["profileError"]:
        return GUARD_OWNER_UNPROVEN, (
            f"the Profile {named_profile} could not be read — {fact['profileError']}; an owner this identity was "
            "refused is not an owner, and a row with no owner is not another tenant's"
        )
    if not fact["profileConfirmed"]:
        return GUARD_OWNER_UNPROVEN, (
            f"no base-table row answers the Profile {named_profile} — {fact['profileUnprovenWhy']} — so this "
            "guard has no proven owner in either direction, and the pass has no evidence with which to call it "
            "another tenant's or this card's"
        )
    if not fact["ownerInFixtureAllowlist"]:
        return GUARD_OTHER_TENANT, (
            f"the Profile row {fact['profileId']} names {fact['sellerName'] or 'no sellerName'} and the base table "
            f"confirms it as {fact['ownerAddress'] or 'an account that is not on the fixture allowlist'}, which "
            "scripts/qa_fixture.py does not treat as fixture data"
        )
    if fact["activeJoinStands"]:
        return GUARD_LIVE_JOIN, (
            f"the guard declares an ACTIVE join on Unit Campaign {fact['activeUnitCampaignId']} "
            f"({fact['activeUnitCampaignName'] or 'unnamed'}), which still answers its {METADATA_SORT_KEY} row"
        )
    if fact["activeJoinError"]:
        return GUARD_UNPROVEN, (
            f"the ACTIVE join on {fact['activeUnitCampaignId']} could not be read — {fact['activeJoinError']}"
        )
    if not fact["claimLabel"]:
        return GUARD_NOT_THIS_CARD, (
            f"the Profile row for {fact['ownerAddress']} names {fact['sellerName'] or 'no sellerName at all'}, "
            f"which is not one of this card's lane labels ({', '.join(CARD_CLAIM_LABELS)})"
        )
    if fact["scoutCampaignStands"]:
        return GUARD_LIVE_SCOUT_CAMPAIGN, (
            f"the Scout Campaign {fact['campaignId']} still answers the base-row read the product makes on its "
            "Campaigns table, so this guard is a live Campaign's lock"
        )
    if fact["scoutCampaignError"]:
        return GUARD_UNPROVEN, (
            f"the Scout Campaign read the product makes could not run — {fact['scoutCampaignError']}, so no "
            "credential this pass holds can prove this Campaign is gone"
        )
    return GUARD_CARD_RESIDUE, (
        f"owned by the fixture identity {fact['ownerAddress']} on label {fact['claimLabel']!r}, with no ACTIVE "
        f"join standing ({fact['activeUnitCampaignId'] or 'none named'}) and no Scout Campaign row at "
        f"{fact['campaignId']}: this card's residue, to be taken by scripts/qa_fixture.py sweep with "
        f"campaign={fact['campaignId']} named, not by this pass"
    )


def verify_guard_residue(
    campaign_ids: Sequence[str] = (), labels: Sequence[str] = CARD_CLAIM_LABELS
) -> tuple[list[Row], dict[str, Any]]:
    tool = _fixture_tool()
    client = tool.ddb()
    table = _table_named(tool, "unit-campaigns")
    campaigns_table = _table_named(tool, "campaigns")
    profiles_table = _table_named(tool, "profiles")
    identities = _fixture_allowlist(tool)
    named = sorted({_bare(value) for value in campaign_ids if _bare(value)})
    keys = sorted({*_guard_population(client, tool, table), *named})
    facts = [guard_facts(client, tool, table, campaigns_table, profiles_table, key, identities, labels) for key in keys]
    dispositions = {str(fact["campaignId"]): guard_disposition(fact) for fact in facts}
    states = {key: state for key, (state, _reason) in dispositions.items()}
    answered = sum(1 for fact in facts if fact["guardPresent"])
    detail: dict[str, Any] = {
        "table": table,
        "campaignsTable": campaigns_table,
        "profilesTable": profiles_table,
        "guards": len(facts),
        "guardRows": answered,
        "claimLabels": list(labels),
        "fixtureAllowlist": sorted(identities.values()),
        "namedKeys": named,
        "verifiedAbsent": sorted(key for key, state in states.items() if state == GUARD_ABSENT),
        "namedAbsent": [key for key in named if states.get(key) == GUARD_ABSENT],
        "byState": {
            state: sorted(key for key, found in states.items() if found == state)
            for state in sorted(set(states.values()))
        },
        "keys": [
            {
                "campaignId": fact["campaignId"],
                "guardKey": fact["guardKey"],
                "state": states[fact["campaignId"]],
                "reason": dispositions[fact["campaignId"]][1],
                "named": fact["campaignId"] in named,
                **{
                    name: fact[name]
                    for name in (
                        "guardPresent",
                        "guardError",
                        "profileId",
                        "sellerName",
                        "ownerAddress",
                        "ownerInFixtureAllowlist",
                        "profileLocated",
                        "profileConfirmed",
                        "profileUnprovenWhy",
                        "profileError",
                        "claimLabel",
                        "activeUnitCampaignId",
                        "activeJoinStands",
                        "activeJoinError",
                        "scoutCampaignStands",
                        "scoutCampaignError",
                        "updatedAt",
                    )
                },
            }
            for fact in facts
        ],
    }

    rows: list[Row] = []
    acceptance = "§3.7.7 verify by key that every membership guard this card named is gone"
    for key in named:
        state, reason = dispositions.get(key, ("missing-key", "no read answered this key at all"))
        result = (
            stage2.CLEANUP_FAILED
            if state in GUARD_NAMED_FAILURES or state == "missing-key"
            else stage2.CLEANUP_OBSERVED
        )
        rows.append(stage3.cleanup_row(acceptance, f"{GUARD_SORT_KEY} {key}: {state} — {reason}", result))

    def count_of(state: str) -> int:
        return sum(1 for found in states.values() if found == state)

    rows.append(
        stage3.cleanup_row(
            "§3.7.7 enumerate the guard rows that are still standing, with the reason for each",
            f"{table} answers {answered} {GUARD_SORT_KEY} row(s) across {len(facts)} key(s) examined; of the "
            f"{len(named)} key(s) this card named, {len(detail['namedAbsent'])} answer no row at all and "
            f"{len(named) - len(detail['namedAbsent'])} are answered — the standing rows are "
            f"{count_of(GUARD_LIVE_JOIN)} guarding a live ACTIVE join, "
            f"{count_of(GUARD_OTHER_TENANT)} with a confirmed owner outside the fixture "
            f"allowlist, {count_of(GUARD_NOT_THIS_CARD)} written by "
            f"another run, {count_of(GUARD_LIVE_SCOUT_CAMPAIGN)} on a "
            f"Scout Campaign that still stands, {count_of(GUARD_OWNER_UNPROVEN)} whose owner no base-table read "
            f"confirms, {count_of(GUARD_UNPROVEN)} "
            f"nobody here can prove dead, and "
            f"{count_of(GUARD_CARD_RESIDUE)} this card's own residue",
            stage2.CLEANUP_OBSERVED,
        )
    )
    unproven = [str(fact["scoutCampaignError"]) for fact in facts if fact["scoutCampaignError"]]
    if unproven:
        rows.append(
            stage3.cleanup_row(
                "§3.7.7 read the Scout Campaign the way the product reads it",
                f"the base-row read this disposition needs on {campaigns_table} is refused: {unproven[0]}; it was "
                f"attempted on {len(unproven)} key(s) and decides "
                f"{sum(1 for state in states.values() if state == GUARD_UNPROVEN)} key(s) as unproven rather "
                "than dead, and it is the second reason this pass removes nothing — a row nobody can prove dead "
                "is a row nobody should delete",
                stage2.CLEANUP_BLOCKED,
            )
        )
    return rows, detail


def verify_guards(
    out_dir: Path, campaign_ids: Sequence[str] = (), labels: Sequence[str] = CARD_CLAIM_LABELS
) -> dict[str, Any]:
    lane_id = new_data_id("w168guards")
    record: dict[str, Any] = {
        "dataId": lane_id,
        "mode": "guard-verify",
        "startedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    cleanup: list[Row] = []
    try:
        rows, detail = verify_guard_residue(campaign_ids, labels)
        record["guardResidue"] = detail
        cleanup.extend(rows)
    except Exception as exc:  # the record has to survive a failing pass to report one
        record["error"] = f"{type(exc).__name__}: {exc}"
        cleanup.append(
            stage3.cleanup_row(
                "§3.7.7 verify by key that every membership guard this card named is gone",
                record["error"],
                stage2.CLEANUP_FAILED,
            )
        )
    finally:
        write_record(out_dir, lane_id, record, cleanup)
    return record


def write_record(out_dir: Path, lane_id: str, record: dict[str, Any], cleanup: list[Row]) -> Path:
    record["cleanup"] = cleanup
    record["finishedAt"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{lane_id}.json"
    path.write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")
    return path


def run(out_dir: Path, data_id: str = "", prior: Sequence[str] = ()) -> dict[str, Any]:
    api.publish_base_url()
    admin, scout = sign_in("admin"), sign_in("scout")
    schema = api.gql(
        admin,
        "query { __schema { queryType { fields { name } } mutationType { fields { name } } } }",
    )
    answered = stage3.stage_three_fields_in_schema(schema)
    missing = [field for field in (*stage3.STAGE_THREE_WRITES, *stage3.STAGE_THREE_READS) if field not in answered]
    if answered and missing:
        raise AssertionError(f"{stage3.MISSING_ENDPOINT_NOTE}: this API answers {answered} and is missing {missing}")
    lane_id = data_id or new_data_id()
    digits = int(lane_id.split("-")[1])
    canary_id = f"w168can-{digits}"
    catalog_id, products = _shared_catalog(admin)
    chosen = [
        next(pid for pid, row in zip(products, _shared_products(admin), strict=False) if row.get("productName") == name)
        for name in PREFERRED_PRODUCTS
        if any(row.get("productName") == name for row in _shared_products(admin))
    ]
    if not catalog_id or not chosen:
        raise AssertionError(
            f"the shared catalog answers no product to assign: catalog={catalog_id!r}, products={products}"
        )

    record: dict[str, Any] = {
        "stack": api.base_url(),
        "dataId": lane_id,
        "canaryDataId": canary_id,
        "startedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "catalogId": catalog_id,
        "products": chosen,
        "canary": {"lane": {}, "before": {}, "after": {}, "identical": False},
    }
    cleanup: list[Row] = []
    canary: dict[str, Any] = {}
    lane: dict[str, Any] = {}
    written: dict[str, Any] = {}
    canary_before: dict[str, Any] = {}
    recovery_steps: list[str] = []

    transport = census_transport(admin)

    try:
        profile = _lane_profile(scout, _active_commitments(scout))
        if prior:
            record["priorSweep"] = sweep_prior(admin, scout, prior, transport)
            cleanup += record["priorSweep"]
        try:
            build_lane(admin, scout, lane_names(canary_id, unit_number=digits + 1), catalog_id, canary, profile)
            canary_before = canary_snapshot(admin, canary)
            recovery, recovery_steps, busy_commitments = recover_standing_commitments(
                admin, scout, lane_id, prior, [canary_id]
            )
            record["commitmentRecovery"] = recovery
            cleanup += recovery
            profile = _lane_profile(scout, busy_commitments)
            record["scoutProfileId"] = str(profile["profileId"])
            build_lane(admin, scout, lane_names(lane_id, unit_number=digits), catalog_id, lane, profile)
            write_stage_three_rows(admin, scout, lane, chosen[:2], written)
            record["readWithLaneStanding"] = lane_reads(admin, lane["unitCampaignId"])
            record["showAndSellResidue"] = show_and_sell_residue(admin, lane, written)
            record["residueCensus"] = stage3.stage_three_residue_census(
                transport, [lane["unitCampaignId"]], [lane["scoutCampaignId"]]
            )
            record["canaryResidueCensus"] = stage3.stage_three_residue_census(
                transport, [canary["unitCampaignId"]], [canary["scoutCampaignId"]]
            )
        except Exception as exc:  # a half-finished lane still owes its cleanup and its record
            record["error"] = f"{type(exc).__name__}: {exc}"
            record["errorTrace"] = traceback.format_exc().splitlines()[-8:]
        except BaseException as exc:  # an interrupted run still owes its record what it knew
            record["error"] = (
                f"{type(exc).__name__}: {exc} — this run was interrupted; its teardown, sweeps and record still ran"
            )
            record["errorTrace"] = traceback.format_exc().splitlines()[-8:]
            raise
        finally:
            record["canary"]["lane"] = canary
            record["lane"] = lane
            record["writes"] = written
            run_cleanup_steps(admin, scout, lane, written, canary, canary_before, recovery_steps, record, cleanup)
    finally:
        try:
            retained_rows, record["retainedResidue"] = residue_census(
                [lane_id, canary_id, *prior],
                [
                    str(lane.get("unitId") or ""),
                    str(lane.get("unitCampaignId") or ""),
                    _bare(lane.get("scoutCampaignId") or ""),
                    str(canary.get("unitId") or ""),
                    str(canary.get("unitCampaignId") or ""),
                    _bare(canary.get("scoutCampaignId") or ""),
                ],
            )
            cleanup += retained_rows
        except Exception as exc:  # a census that cannot run is reported, never passed off as absent
            record["censusError"] = f"{type(exc).__name__}: {exc}"
        write_record(out_dir, lane_id, record, cleanup)
    return record


def _canary_compare(admin: str, canary: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    parts = {name: bool(canary.get(name)) for name in ("unitId", "unitCampaignId", "scoutCampaignId")}
    if not all(parts.values()):
        return {}, (
            f"the canary lane {canary.get('dataId') or '(unnamed)'} stopped before it held a whole lane "
            f"(unitId={parts['unitId']}, unitCampaignId={parts['unitCampaignId']}, "
            f"scoutCampaignId={parts['scoutCampaignId']}), so there is no complete snapshot to compare"
        )
    try:
        return canary_snapshot(admin, canary), ""
    except Exception as exc:  # a failed proof belongs in the record, not in a traceback
        return {}, f"{type(exc).__name__}: {exc}"


def _cleanup_pass(label: str, step: Callable[[], Sequence[Row]], cleanup: list[Row]) -> bool:
    try:
        result = step()
    except Exception as exc:  # a refused pass is reported as one, and the rest still runs
        cleanup.append(
            stage3.cleanup_row(
                label,
                f"{type(exc).__name__}: {exc} — this pass did not complete; the passes after it still ran",
                stage2.CLEANUP_FAILED,
            )
        )
        return False
    cleanup += list(result)
    return True


def run_cleanup_steps(
    admin: str,
    scout: str,
    lane: Mapping[str, Any],
    written: Mapping[str, Any],
    canary: Mapping[str, Any],
    canary_before: Mapping[str, Any],
    recovery_steps: Sequence[str],
    record: dict[str, Any],
    cleanup: list[Row],
) -> None:
    lane_tokens = sweep_tokens(lane, written, recovery_steps) if lane.get("dataId") else []
    canary_tokens = sweep_tokens(canary, None) if canary.get("dataId") else []
    try:
        if canary.get("dataId") and not canary_before:
            record["canary"]["snapshotTakenLate"] = True
            snapshot, refused = _canary_compare(admin, canary)
            if refused:
                record["canary"]["snapshotError"] = refused
                cleanup.append(
                    stage3.cleanup_row(
                        "§3.7.7 snapshot the canary before any teardown", refused, stage2.CLEANUP_BLOCKED
                    )
                )
            else:
                canary_before = snapshot
        if lane.get("dataId"):
            _cleanup_pass(
                "§3.7.7 product teardown of the lane under test",
                lambda: teardown(admin, scout, lane, written),
                cleanup,
            )
        if not written:
            cleanup.append(
                stage3.cleanup_row(
                    "§3.7.7 product teardown",
                    "the lane wrote no Stage 3 row, so there was no event, slot or signup to take back; its "
                    "setup rows are the sweep's to take",
                )
            )
        if canary_tokens:
            record["canarySweepTokens"] = canary_tokens
        if lane_tokens:

            def _sweep_lane() -> list[Row]:
                row, detail = sweep_row(lane_tokens, record.get("residueCensus", {}))
                record["sweep"] = detail
                return [row]

            _cleanup_pass("§3.7.7 lane sweep", _sweep_lane, cleanup)
        if canary_tokens:
            snapshot_after, refused = _canary_compare(admin, canary)
            if refused:
                record["canary"]["snapshotError"] = f"the after-sweep read refused: {refused}"
                cleanup.append(
                    stage3.cleanup_row(
                        "§3.7.7 re-read the canary after this lane's sweep", refused, stage2.CLEANUP_FAILED
                    )
                )
            record["canary"]["before"] = canary_before
            record["canary"]["after"] = snapshot_after
            record["canary"]["identical"] = (
                bool(canary_before)
                and bool(snapshot_after)
                and json.dumps(canary_before, sort_keys=True) == json.dumps(snapshot_after, sort_keys=True)
            )
            _cleanup_pass(
                "§3.7.7 product teardown of the canary lane", lambda: teardown(admin, scout, canary, {}), cleanup
            )
            try:
                answered_before = _unit_answers(admin, str(canary["unitId"]))
                control_error = ""
            except Exception as exc:  # a failed control read is reported, and the sweep follows
                answered_before, control_error = False, f"{type(exc).__name__}: {exc}"
                record["canary"]["controlReadError"] = control_error
            record["canary"]["unitAnsweredBeforeSweep"] = answered_before

            def _sweep_canary() -> list[Row]:
                row, detail = sweep_row(canary_tokens, record.get("canaryResidueCensus", {}))
                record["canarySweep"] = detail
                return [row]

            _cleanup_pass("§3.7.7 canary sweep", _sweep_canary, cleanup)
            gone = _gone(admin, canary, answered_before=answered_before, control_error=control_error)
            record["canary"]["removed"] = gone["removed"]
            record["canary"]["goneReads"] = gone["reads"]
            if gone["readError"]:
                record["canary"]["goneReadError"] = gone["readError"]
            cleanup.append(
                stage3.cleanup_row(
                    "§3.7.7 read the canary back as gone",
                    "the canary's own Unit answers no Unit Campaign and myUnits no longer answers that Unit, "
                    "the read that named it while it stood: "
                    + "; ".join(f"{name} {answer}" for name, answer in gone["reads"].items())
                    if gone["removed"]
                    else "the canary was not affirmatively read back as gone: "
                    f"{gone['readError'] or 'its Unit Campaign rows are still answered'} — "
                    + "; ".join(f"{name} {answer}" for name, answer in gone["reads"].items()),
                    stage2.CLEANUP_OBSERVED if gone["removed"] else stage2.CLEANUP_FAILED,
                )
            )
        if lane.get("unitCampaignId"):
            record["readAfterTeardown"] = _safe_reads(admin, lane["unitCampaignId"])
        event_id = str(written.get("showAndSellId") or "")
        try:
            rows, standing = retained_commitment_rows(scout, [event_id])
        except (
            api.GraphQLError,
            http.client.HTTPException,
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            rows, standing = [], 0
            cleanup.append(
                stage3.cleanup_row(
                    "§3.7.7 read the retained Show & Sell rows back after every sweep",
                    f"{type(exc).__name__}: {exc} — myScoutCommitments never answered, so the standing of this "
                    f"lane's rows in {stage3.show_and_sells_table()} after the sweeps is not proven by a read",
                    stage2.CLEANUP_FAILED,
                )
            )
        record["retainedCommitmentRows"] = standing
        cleanup += rows
        if event_id and not standing:
            cleanup.append(
                stage3.cleanup_row(
                    "§3.7.7 read the retained Show & Sell rows back after every sweep",
                    f"myScoutCommitments answers no projection of event {event_id}, so the standing of this "
                    f"lane's {stage3.show_and_sells_table()} rows is not proven by a read",
                    stage2.CLEANUP_BLOCKED,
                )
            )
    except Exception as exc:  # the record has to survive a failing step to report one
        record["sweepError"] = (
            f"{type(exc).__name__}: {exc} — a step outside the guarded teardown and sweep passes failed, so the "
            "passes it did not reach are named by the rows above rather than by this record"
        )


def _shared_products(admin: str) -> list[dict[str, Any]]:
    body = api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["managedCatalogs"], {})
    chosen = next((dict(row) for row in (_one(body) or []) if str(row.get("catalogType")) == "ADMIN_MANAGED"), {})
    return [dict(row) for row in chosen.get("products") or []]


def _safe_reads(admin: str, unit_campaign_id: str) -> dict[str, Any]:
    try:
        return lane_reads(admin, unit_campaign_id)
    except api.GraphQLError as exc:
        return {"error": str(exc)}


def _unit_answers(admin: str, unit_id: str) -> bool:
    return any(str(row.get("unitId")) == str(unit_id) for row in _lane_units(admin))


def _gone(
    admin: str,
    canary: Mapping[str, Any],
    *,
    answered_before: bool = False,
    control_error: str = "",
) -> dict[str, Any]:
    reads: dict[str, str] = {}
    campaign_error = ""
    try:
        items = _items(
            api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": canary["unitId"]})
        )
        reads["unitCampaigns"] = f"answers {len(items)} Unit Campaign row(s) for Unit {canary['unitId']}"
        if items:
            return {"removed": False, "readError": "its Unit still answers its Unit Campaign rows", "reads": reads}
    except (
        api.GraphQLError,
        http.client.HTTPException,
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
    ) as exc:
        campaign_error = f"{type(exc).__name__}: {exc.args[0] if exc.args else exc}"
        reads["unitCampaigns"] = f"answered {campaign_error!r} for Unit {canary['unitId']}"
    try:
        listed = _unit_answers(admin, str(canary["unitId"]))
    except (
        api.GraphQLError,
        http.client.HTTPException,
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
    ) as exc:
        error = f"{type(exc).__name__}: {exc.args[0] if exc.args else exc}"
        reads["myUnits"] = f"answered {error!r}"
        return {
            "removed": False,
            "readError": f"the Unit read that would confirm the row is gone answered {error!r}",
            "reads": reads,
        }
    reads["myUnits"] = f"{'still answers' if listed else 'no longer answers'} Unit {canary['unitId']}"
    if listed:
        return {
            "removed": False,
            "readError": f"the Unit row is still answered by myUnits ({campaign_error or reads['unitCampaigns']})",
            "reads": reads,
        }
    if not answered_before:
        return {
            "removed": False,
            "readError": (
                f"the control read that would have named this Unit failed ({control_error}), so the Unit "
                "list's silence proves nothing"
                if control_error
                else "the Unit read never answered this Unit while the canary stood, so its silence proves nothing"
            ),
            "reads": reads,
        }
    return {"removed": True, "readError": "", "reads": reads}


def lane_failures(record: Mapping[str, Any]) -> list[str]:
    failures: list[str] = []
    try:
        stage3.assert_stage_three_cleanup_clean(list(record.get("cleanup") or []))
    except stage3.StageThreeCleanupError as exc:
        failures.append(str(exc))
    canary = record.get("canary") or {}
    if canary.get("lane"):
        if not canary.get("before"):
            failures.append(
                "the canary was never snapshotted, so nothing proves this lane's sweep left it alone"
                + (f": {canary['snapshotError']}" if canary.get("snapshotError") else "")
            )
        elif not canary.get("after"):
            failures.append(
                "the canary was never re-read after this lane's sweep, so the compare that proves the sweep "
                "left it alone never ran" + (f": {canary['snapshotError']}" if canary.get("snapshotError") else "")
            )
        elif not canary.get("identical"):
            failures.append("the canary lane changed across this lane's sweep")
        if not canary.get("removed"):
            failures.append(
                "the canary's removal was not affirmatively read back: "
                + str(
                    canary.get("goneReadError")
                    or "the read after its own sweep still answered Unit Campaign rows for that Unit"
                )
            )
    residue = record.get("guardResidue") or {}
    if residue:
        entries = residue.get("keys") or []
        if residue.get("guards") is not None and len(entries) != residue["guards"]:
            failures.append(
                f"the guard census examined {residue['guards']} key(s) but only {len(entries)} carry a "
                "disposition, so a guard key is unaccounted for"
            )
        unexplained = sorted(set(residue.get("namedKeys") or []) - {str(entry.get("campaignId")) for entry in entries})
        if unexplained:
            failures.append(
                f"the guard key(s) {', '.join(unexplained)} were named on the command line and no read of them "
                "is in this record, so it cannot say what became of them"
            )
    for key in ("error", "sweepError", "censusError"):
        if record.get(key):
            failures.append(f"{key}: {record[key]}")
    return failures


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tests.e2e.show_sell_signup_lane", description="Run one Stage 3 lane and write its cleanup record."
    )
    parser.add_argument("--out", default="../lane-records", type=Path, help="where to write the lane record")
    parser.add_argument("--data-id", default="", help="pin the lane id, to re-run one the earlier pass left behind")
    parser.add_argument(
        "--sweep-prior",
        default="",
        help="comma-separated DATA_IDs of earlier attempts of this lane whose rows are still standing",
    )
    parser.add_argument(
        "--verify-guards",
        action="store_true",
        help="run only the read-only membership-guard pass: enumerate the guard rows, read every key named "
        "by its exact key, and report each key's disposition — this pass never deletes anything",
    )
    parser.add_argument(
        "--guard-campaign",
        action="append",
        default=[],
        help="Scout Campaign id of one guard key this card owes a disposition for, on top of the ones the table "
        "answers; repeatable, for a key an earlier sweep report named and the table no longer explains",
    )
    parser.add_argument(
        "--claim-label",
        action="append",
        default=[],
        help=f"a lane label this card's own runs write into a Profile name; repeatable, extends "
        f"{', '.join(CARD_CLAIM_LABELS)}",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    prior = [item.strip() for item in args.sweep_prior.split(",") if item.strip()]
    labels = (*CARD_CLAIM_LABELS, *(label.strip() for label in args.claim_label if label.strip()))

    if args.verify_guards or args.guard_campaign:
        record = verify_guards(args.out, args.guard_campaign, labels)
        residue = record.get("guardResidue") or {}
        print(
            json.dumps(
                {
                    "guards": residue.get("guards"),
                    "guardRows": residue.get("guardRows"),
                    "table": residue.get("table"),
                    "campaignsTable": residue.get("campaignsTable"),
                    "fixtureAllowlist": residue.get("fixtureAllowlist"),
                    "namedKeys": residue.get("namedKeys"),
                    "namedAbsent": residue.get("namedAbsent"),
                    "byState": residue.get("byState"),
                    "cleanup": record["cleanup"],
                },
                indent=2,
            )
        )
        failures = lane_failures(record)
        print(f"strict cleanup (SS_STRICT_CLEANUP): {stage3.STRICT_CLEANUP}")
        print(f"cleanup failures: {failures or 'none'}")
        print(f"record: {record['dataId']}")
        return 1 if failures else 0

    record = run(args.out, args.data_id, prior)
    keys = (
        "dataId",
        "error",
        "sweepError",
        "censusError",
        "commitmentRecovery",
        "priorSweep",
        "residueCensus",
        "showAndSellResidue",
        "retainedCommitmentRows",
        "sweep",
        "canarySweep",
        "canary",
        "retainedResidue",
        "cleanup",
    )
    print(json.dumps({key: record.get(key) for key in keys}, indent=2))
    failures = lane_failures(record)
    blocked = stage3.cleanup_blocked(record.get("cleanup") or [])
    print(f"strict cleanup (SS_STRICT_CLEANUP): {stage3.STRICT_CLEANUP}")
    print(f"cleanup failures: {failures or 'none'}; blocked: {blocked or 'none'}")
    print(f"record: {record['dataId']}")
    return 1 if failures else 0


def cli(argv: Sequence[str] | None = None) -> int:
    try:
        return main(argv)
    except KeyboardInterrupt:
        print(
            "interrupted: the teardown, both sweeps and the lane record ran, and no verdict was reached — exit 130",
            file=sys.stderr,
        )
        return 130


if __name__ == "__main__":
    sys.exit(cli())
