from __future__ import annotations

from typing import Any, Mapping, Sequence

from tests.e2e.utils import show_sell_signup_support as stage3

__all__ = [
    "BUYERS",
    "CATALOG_PRODUCTS",
    "PAYMENT_METHODS",
    "PERSONAS",
    "SCOUTS",
    "IdVersionManifest",
    "SliceError",
    "assert_slices_are_independent",
    "cleanup_manifest",
    "council_needs",
    "COUNCIL_ON_ORDER_QTY",
    "sweep_token",
    "idempotency_keys",
    "slice_plan",
]

PERSONAS: tuple[str, ...] = ("alex", "casey", "morgan", "riley")

SCOUTS: tuple[tuple[str, bool], ...] = (
    ("Avery", True),
    ("Blake", True),
    ("Charlie", True),
    ("Devon", True),
    ("Emery", False),
)

CATALOG_PRODUCTS: tuple[tuple[str, int], ...] = (
    ("Caramel Popcorn", 3000),
    ("Butter Popcorn", 2000),
    ("Chocolate Popcorn", 3000),
    ("Toffee Apples", 1000),
)

PAYMENT_METHODS: tuple[tuple[str, str, str], ...] = (
    ("cash", "Cash on hand", ""),
    ("council", "Council account", "Other payment details"),
    ("split", "Cash and Venmo", "Half cash, half Venmo"),
)

BUYERS: tuple[tuple[str, str], ...] = (
    ("nora", "Nora Cash"),
    ("quinn", "Quinn WeOwe"),
    ("sam", "Sam Split"),
)


class SliceError(RuntimeError): ...


def _suffixed(name: str, data_id: str) -> str:
    return f"{name} {data_id}"


def slice_plan(clock: stage3.ScenarioClock) -> dict[str, Any]:
    data_id = "-".join((clock.scenario_id, clock.run_id, clock.lane_id, clock.attempt_id)).lower()
    profiles = {
        scout.lower(): {
            "ref": f"profile.{scout.lower()}",
            "name": _suffixed(f"{scout} Scout", data_id),
            "owner": "morgan",
            "joined": joined,
            "campaignRef": f"campaign.{scout.lower()}" if joined else None,
        }
        for scout, joined in SCOUTS
    }
    campaigns = {
        scout.lower(): {
            "ref": f"campaign.{scout.lower()}",
            "name": _suffixed(f"{scout} Scout Campaign", data_id),
            "owner": "morgan",
        }
        for scout, joined in SCOUTS
        if joined
    }
    products = {
        name.split()[0].lower(): {
            "ref": f"product.{name.split()[0].lower()}",
            "name": _suffixed(name, data_id),
            "priceCents": price,
        }
        for name, price in CATALOG_PRODUCTS
    }
    return {
        "dataId": data_id,
        "lane": clock.token,
        "timezone": clock.timezone_name,
        "personas": {
            "alex": {"ref": "unit", "role": "unit-admin", "creates": "unit"},
            "casey": {"ref": "grant.casey", "role": "unit-admin", "arrivesBy": "invite-redemption"},
            "morgan": {"ref": "profiles", "role": "scout-parent", "unitGrant": False},
            "riley": {"ref": "unit.outsider", "role": "outsider-admin", "creates": "outsider-unit"},
        },
        "unit": {
            "ref": "unit",
            "creator": "alex",
            "type": "Pack",
            "number": "3149",
            "city": f"Denver-{data_id}",
            "state": "CO",
            "displayName": _suffixed("Smoke Pack 3149", data_id),
        },
        "outsiderUnit": {
            "ref": "unit.outsider",
            "creator": "riley",
            "type": "Troop",
            "number": "7150",
            "city": f"Denver-{data_id}",
            "state": "CO",
            "displayName": _suffixed("Smoke Troop 7150", data_id),
        },
        "canaryUnit": {
            "ref": "unit.canary",
            "creator": "riley",
            "type": "Troop",
            "number": "7151",
            "city": f"Denver-{data_id}",
            "state": "CO",
            "displayName": _suffixed("Canary Troop 7151", data_id),
        },
        "grants": {
            "casey": {"ref": "grant.casey", "inviter": "alex", "redeemer": "casey", "role": "ADMIN"},
        },
        "unitCampaign": {
            "ref": "unit-campaign",
            "name": _suffixed("Fall Popcorn 2026", data_id),
            "joinCodeRef": "join-code.unit-campaign",
        },
        "catalog": {
            "ref": "catalog",
            "name": _suffixed("Smoke Popcorn Catalog", data_id),
            "creator": "alex",
            "products": products,
        },
        "paymentMethods": {
            key: {"ref": f"payment.{key}", "name": _suffixed(name, data_id), "details": details, "actor": "alex"}
            for key, name, details in PAYMENT_METHODS
        },
        "profiles": profiles,
        "campaigns": campaigns,
        "receipts": {
            "location": _suffixed("Kroger on Monroe", data_id),
            "lines": [
                {"product": "caramel", "quantity": 4, "actor": "alex"},
                {"product": "butter", "quantity": 24, "actor": "alex"},
                {"product": "toffee", "quantity": 7, "actor": "alex"},
                {"product": "chocolate", "quantity": 8, "actor": "alex"},
            ],
        },
        "reductions": [
            {
                "event": "afternoon",
                "sharesWith": "morning",
                "product": "caramel",
                "sequence": 1,
                "before": 3,
                "after": 2,
                "delta": -1,
            },
        ],
        "custody": [
            {"product": "butter", "profile": "avery", "quantity": 4, "actor": "alex"},
            {"product": "butter", "profile": "blake", "quantity": 3, "actor": "alex"},
            {"product": "toffee", "profile": "avery", "quantity": 1, "actor": "alex"},
        ],
        "events": {
            "morning": {
                "ref": "event.morning",
                "location": _suffixed("Kroger on Monroe", data_id),
                "start": clock.iso(minutes=9),
                "end": clock.iso(minutes=15),
                "splitMethod": "TIME_WORKED",
                "status": "ENDED",
            },
            "afternoon": {
                "ref": "event.afternoon",
                "location": _suffixed("Kroger on Elm", data_id),
                "start": clock.iso(minutes=25),
                "end": clock.iso(minutes=33),
                "weOweEnabled": True,
                "status": "ENDED",
            },
            "cents": {
                "ref": "event.cents",
                "location": _suffixed("Library on Main", data_id),
                "start": clock.iso(minutes=16),
                "end": clock.iso(minutes=24),
                "status": "ENDED",
            },
        },
        "slots": [
            {"event": "morning", "label": "Morning shift", "capacity": 2},
            {"event": "cents", "label": "Counter shift", "capacity": 3},
            {"event": "afternoon", "label": "Afternoon shift", "capacity": 1},
        ],
        "allocations": [
            {"product": "caramel", "event": "morning", "quantity": 3},
            {"product": "caramel", "event": "afternoon", "quantity": 3},
            {"product": "butter", "event": "cents", "quantity": 5},
            {"product": "chocolate", "event": "afternoon", "quantity": 8},
            {"product": "butter", "event": "afternoon", "quantity": 8},
            {"product": "toffee", "event": "afternoon", "quantity": 4},
        ],
        "signups": [
            {"event": "morning", "profile": "avery", "capacity": 1, "minutes": 5},
            {"event": "morning", "profile": "blake", "capacity": 1, "minutes": 3},
            {"event": "cents", "profile": "avery", "capacity": 1, "minutes": 6},
            {"event": "cents", "profile": "blake", "capacity": 1, "minutes": 6},
            {"event": "cents", "profile": "charlie", "capacity": 1, "minutes": 6},
            {"event": "afternoon", "profile": "charlie", "capacity": 1, "minutes": 8},
        ],
        "sales": [
            {"buyer": "nora", "event": "afternoon", "product": "toffee", "quantity": 0, "weOwe": 10, "payment": "cash"},
            {"buyer": "nora", "event": "morning", "product": "caramel", "quantity": 2, "payment": "cash"},
            {"buyer": "quinn", "event": "cents", "product": "butter", "quantity": 2, "payment": "council"},
            {"buyer": "sam", "event": "cents", "product": "butter", "quantity": 3, "payment": "split"},
            {"buyer": "quinn", "event": "afternoon", "product": "chocolate", "quantity": 8, "payment": "council"},
            {"buyer": "sam", "event": "afternoon", "product": "butter", "quantity": 3, "payment": "split"},
        ],
        "rounding": [
            {"event": "cents", "version": 1, "profile": "avery", "cents": 1},
            {"event": "cents", "version": 2, "profile": "blake", "cents": 1},
        ],
        "weOweFulfillments": [
            {"source": "KERNEL_STOCK", "quantity": 1, "reservedQty": 1},
            {"source": "EXTERNAL_COUNCIL", "quantity": 1},
        ],
        "councilNeeds": [
            {"after": "sales", "demand": 10, "sellable": 6, "unassigned": 2, "physical": 4, "afterAssignments": 8},
            {
                "after": "kernelFulfillment",
                "demand": 9,
                "sellable": 5,
                "unassigned": 1,
                "physical": 4,
                "afterAssignments": 8,
            },
            {
                "after": "councilFulfillment",
                "demand": 8,
                "sellable": 5,
                "unassigned": 1,
                "physical": 3,
                "afterAssignments": 7,
            },
        ],
        "expectedShares": [
            {"event": "morning", "version": 1, "shares": {"avery": 3750, "blake": 2250}},
            {"event": "cents", "version": 1, "shares": {"avery": 3334, "blake": 3333, "charlie": 3333}},
            {"event": "cents", "version": 2, "shares": {"avery": 3333, "blake": 3334, "charlie": 3333}},
            {"event": "afternoon", "version": 1, "shares": {"charlie": 40000}},
        ],
        "corrections": [
            {
                "event": "cents",
                "buyer": "quinn",
                "name": "Nora Cash (re-counted at the table)",
                "reason": "The buyer's name was written from memory at the table; the receipt was read back.",
            },
        ],
        "finalizationStates": [
            {"event": "morning", "sequence": ["FINALIZED"]},
            {"event": "cents", "sequence": ["FINALIZED", "REOPENED", "FINALIZED"]},
            {"event": "afternoon", "sequence": ["FINALIZED"]},
        ],
    }


def idempotency_keys(plan: Mapping[str, Any], clock: stage3.ScenarioClock) -> tuple[str, ...]:
    lane = clock.token
    keys: list[str] = [
        _key(lane, "createUnit", str(plan["unit"]["number"])),
        _key(lane, "createUnit", str(plan["outsiderUnit"]["number"])),
        _key(lane, "createUnit", str(plan["canaryUnit"]["number"])),
        _key(lane, "createInvite", "casey"),
        _key(lane, "createUnitCampaign"),
        _key(lane, "createCatalog"),
    ]
    keys += [_key(lane, "createProfile", ref) for ref in sorted(plan["profiles"])]
    keys += [_key(lane, "createCampaign", ref) for ref in sorted(plan["campaigns"])]
    keys += [_key(lane, "joinCampaign", ref) for ref in sorted(plan["campaigns"])]
    keys += [_key(lane, "receipt", line["product"]) for line in plan["receipts"]["lines"]]
    keys += [_key(lane, "custody", f"{entry['profile']}-{entry['product']}") for entry in plan["custody"]]
    keys += [_key(lane, "custody-over", f"{entry['profile']}-{entry['product']}") for entry in plan["custody"]]
    keys += [_key(lane, "createPaymentMethod", ref) for ref in sorted(plan["paymentMethods"])]
    keys += [_key(lane, "createEvent", name) for name in sorted(plan["events"])]
    keys += [_key(lane, "assignInventory", entry["event"]) for entry in plan["allocations"]]
    keys += [
        _key(lane, "setWeOweReservation", str(entry["source"]))
        for entry in plan["weOweFulfillments"]
        if int(entry.get("reservedQty", 0)) > 0
    ]
    keys += [_key(lane, "fulfillWeOwe", str(entry["source"])) for entry in plan["weOweFulfillments"]]
    keys += [
        _key(lane, "adjustCouncilOnOrder", str(sale["product"]))
        for sale in plan["sales"]
        if int(sale.get("weOwe", 0)) > 0
    ]
    keys += [_key(lane, "signup", entry["profile"]) for entry in plan["signups"]]
    keys += [_key(lane, "sale", sale["buyer"]) for sale in plan["sales"]]
    keys += [
        _key(lane, "finalization", f"{state['event']}-{state['sequence'][-1]}") for state in plan["finalizationStates"]
    ]
    return tuple(dict.fromkeys(keys))


COUNCIL_ON_ORDER_QTY = 2


def council_needs(
    *,
    demand_qty: int,
    sellable_kernel_qty: int,
    unassigned_kernel_qty: int,
    with_scout_qty: int = 0,
    council_on_order_qty: int = 0,
) -> dict[str, int]:
    return {
        "physical": max(0, demand_qty - sellable_kernel_qty),
        "afterAssignments": max(0, demand_qty - unassigned_kernel_qty),
    }


def _sale_ref(sale: Mapping[str, Any]) -> str:
    return f"sale.{sale['event']}.{sale['buyer']}"


def canary_marker_key(plan: Mapping[str, Any], clock: stage3.ScenarioClock) -> str:
    return _key(clock.token, "createUnit", str(plan["canaryUnit"]["number"]))


def _key(lane: str, op: str, step: str = "") -> str:
    return f"stage6-{lane}-{op}" + (f"-{step}" if step else "")


class IdVersionManifest:
    def __init__(self) -> None:
        self._entries: dict[str, dict[str, Any]] = {}

    def record(self, ref: str, *, entity_id: str, version: int | None = None, **extra: Any) -> None:
        if not ref or not entity_id:
            raise SliceError(f"the manifest needs both a ref and an id, got ref={ref!r} id={entity_id!r}")
        existing = self._entries.get(ref)
        if existing is not None and existing["id"] != entity_id:
            raise SliceError(f"ref {ref!r} was answered {existing['id']!r} and later {entity_id!r}; one ref, one row")
        entry = {**existing, "id": entity_id} if existing else {"id": entity_id}
        if version is not None:
            entry["version"] = version
        entry.update(extra)
        self._entries[ref] = entry

    def bound(self, ref: str) -> str:
        entry = self._entries.get(ref)
        if entry is None:
            raise SliceError(f"ref {ref!r} has no bound id; the build never reported one")
        return str(entry["id"])

    def as_dict(self) -> dict[str, dict[str, Any]]:
        return {ref: dict(self._entries[ref]) for ref in sorted(self._entries)}

    def unbound_refs(self, plan: Mapping[str, Any]) -> tuple[str, ...]:
        declared = {str(entry["ref"]) for entry in _plan_refs(plan)}
        return tuple(sorted(declared - set(self._entries)))


def _plan_refs(plan: Mapping[str, Any]) -> list[Mapping[str, str]]:
    refs: list[Mapping[str, str]] = []
    for section in ("unit", "outsiderUnit", "canaryUnit", "unitCampaign", "catalog"):
        refs.append(plan[section])
    refs += list(plan["grants"].values())
    refs += list(plan["paymentMethods"].values())
    refs += list(plan["profiles"].values())
    refs += list(plan["campaigns"].values())
    refs += [entry for entry in plan["events"].values() if "ref" in entry]
    refs.append({"ref": plan["unitCampaign"]["joinCodeRef"]})
    return refs


def cleanup_manifest(
    plan: Mapping[str, Any],
    manifest: IdVersionManifest,
    keys: Mapping[str, Any],
    reserved_keys: Sequence[str] = (),
) -> dict[str, Any]:
    steps = [
        {"acceptance": "SIGN-M-02", "action": "cancelSignup", "ref": f"signup.{entry['profile']}", "actor": "scout"}
        for entry in plan["signups"]
    ]
    steps += [
        {"acceptance": "SLOT-M-02", "action": "deleteSlot", "ref": f"event.{name}", "actor": "alex"}
        for name in sorted(plan["events"])
    ]
    steps += [
        {"acceptance": "SS-EVT-11", "action": "cancelShowAndSell", "ref": f"event.{name}", "actor": "alex"}
        for name in sorted(plan["events"])
    ]
    steps += [
        {"acceptance": "SS-ROSTER-02", "action": "removeUnitCampaignMembership", "ref": ref, "actor": "alex"}
        for ref in sorted(plan["campaigns"])
    ]
    steps += [
        {"acceptance": "UA-02", "action": "revokeUnitGrant", "ref": ref, "actor": "alex"} for ref in plan["grants"]
    ]
    steps.append({"acceptance": "FIX-CLEANUP-01", "action": "fixtureSweep", "ref": "lane", "actor": "sweeper"})
    tokens = _sweep_tokens(plan, manifest, keys, reserved_keys)
    return {"productSteps": steps, "sweepTokens": list(tokens)}


_UUID_KINDS = ("unit", "unit-campaign", "campaign", "profile", "show-and-sell")


def sweep_token(kind: str, value: str) -> str:
    return _token(kind, value)


def _token(kind: str, value: str) -> str:
    bare = value.split("#")[-1] if kind in _UUID_KINDS and "#" in value else value
    return f"{kind}={bare}"


def _sweep_tokens(
    plan: Mapping[str, Any],
    manifest: IdVersionManifest,
    keys: Sequence[str],
    reserved_keys: Sequence[str] = (),
) -> tuple[str, ...]:
    tokens: list[str] = [
        f"data-id={plan['dataId']}",
        _token("unit", manifest.bound("unit")),
        _token("unit", manifest.bound("unit.outsider")),
        _token("unit-campaign", manifest.bound("unit-campaign")),
        f"join-code={manifest.bound(plan['unitCampaign']['joinCodeRef'])}",
    ]
    tokens += [_token("profile", manifest.bound(ref["ref"])) for ref in plan["profiles"].values()]
    tokens += [_token("campaign", manifest.bound(ref["ref"])) for ref in plan["campaigns"].values()]
    tokens += [
        _token("show-and-sell", manifest.bound(str(spec["ref"])))
        for name, spec in plan["events"].items()
        if any(str(sale["event"]) == name for sale in plan["sales"])
    ]
    tokens += [f"idem={key}" for key in keys if key not in set(reserved_keys)]
    return tuple(dict.fromkeys(tokens))


def assert_slices_are_independent(left: Mapping[str, Any], right: Mapping[str, Any]) -> None:
    if left["lane"] == right["lane"]:
        raise SliceError("two slices share one lane token: their idempotency markers would collide")
    left_names, right_names = _names(left), _names(right)
    shared = sorted(left_names & right_names)
    if shared:
        raise SliceError(f"two slices share a mutable name: {', '.join(shared[:5])}")


def _names(plan: Mapping[str, Any]) -> set[str]:
    names: set[str] = {
        str(plan["unit"]["displayName"]),
        str(plan["outsiderUnit"]["displayName"]),
        str(plan["canaryUnit"]["displayName"]),
        str(plan["unitCampaign"]["name"]),
        str(plan["catalog"]["name"]),
    }
    names |= {str(entry["name"]) for entry in plan["paymentMethods"].values()}
    names |= {str(entry["name"]) for entry in plan["profiles"].values()}
    names |= {str(entry["name"]) for entry in plan["campaigns"].values()}
    names |= {str(entry["name"]) for entry in plan["catalog"]["products"].values()}
    names |= {str(entry["location"]) for entry in plan["events"].values()}
    return names
