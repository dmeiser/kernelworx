from __future__ import annotations

import re
import secrets
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from tests.e2e.utils.show_sell_stage3_support import UNIT_TIMEZONE, ScenarioClock

__all__ = [
    "DEFAULT_WORKERS",
    "MAX_LANES",
    "RUN_ID_PATTERN",
    "LANE_ID_PATTERN",
    "ATTEMPT_ID_PATTERN",
    "SCENARIO_ID_PATTERN",
    "SCOUT_NAMES",
    "ParsedDataId",
    "ScenarioRunContext",
    "LaneIdError",
    "belongs_to_data_id",
    "build_data_id",
    "format_lane_id",
    "generate_attempt_id",
    "generate_run_id",
    "make_scenario_context",
    "parse_data_id",
    "select_leftover_names",
    "validate_unique_data_ids",
]

DEFAULT_WORKERS = 4
MAX_LANES = 16

RUN_ID_PATTERN = re.compile(r"^\d{10}-[0-9a-f]{6}$")
LANE_ID_PATTERN = re.compile(r"^L\d{2,}$")
ATTEMPT_ID_PATTERN = re.compile(r"^[0-9a-f]{8}$")
SCENARIO_ID_PATTERN = re.compile(r"^[A-Z0-9]+(?:-[A-Z0-9]+)*$")

_DATA_ID_PATTERN = re.compile(
    r"^(?P<run_id>\d{10}-[0-9a-f]{6})"
    r"-(?P<scenario_id>[A-Z0-9]+(?:-[A-Z0-9]+)*)"
    r"-(?P<lane_id>L\d{2,})"
    r"-(?P<attempt_id>[0-9a-f]{8})$"
)

SCOUT_NAMES: tuple[tuple[str, bool], ...] = (
    ("Avery", True),
    ("Blake", True),
    ("Charlie", True),
    ("Devon", True),
    ("Emery", False),
)


class LaneIdError(ValueError): ...


@dataclass(frozen=True)
class ParsedDataId:
    run_id: str
    scenario_id: str
    lane_id: str
    attempt_id: str

    @property
    def data_id(self) -> str:
        return build_data_id(self.run_id, self.scenario_id, self.lane_id, self.attempt_id)


def generate_run_id(now: float | None = None) -> str:
    seconds = int(time.time() if now is None else now)
    if seconds < 1_000_000_000 or seconds > 9_999_999_999:
        raise LaneIdError(f"RUN_ID epoch seconds must be a 10-digit UTC timestamp, got {seconds}")
    return f"{seconds}-{secrets.token_hex(3)}"


def format_lane_id(lane_index: int, *, max_lanes: int = MAX_LANES) -> str:
    if isinstance(lane_index, bool) or not isinstance(lane_index, int):
        raise LaneIdError(f"lane_index must be an int, got {lane_index!r}")
    if isinstance(max_lanes, bool) or not isinstance(max_lanes, int) or max_lanes < 1:
        raise LaneIdError(f"max_lanes must be a positive int, got {max_lanes!r}")
    if not 1 <= lane_index <= max_lanes:
        raise LaneIdError(f"lane_index must be between 1 and {max_lanes}, got {lane_index}")
    width = max(2, len(str(max_lanes)))
    return f"L{lane_index:0{width}d}"


def generate_attempt_id() -> str:
    return secrets.token_hex(4)


def build_data_id(run_id: str, scenario_id: str, lane_id: str, attempt_id: str) -> str:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise LaneIdError(f"RUN_ID {run_id!r} must match <10-digit-epoch>-<6-hex>")
    if not SCENARIO_ID_PATTERN.fullmatch(scenario_id):
        raise LaneIdError(f"SCENARIO_ID {scenario_id!r} must contain uppercase alphanumerics and single hyphens")
    if not LANE_ID_PATTERN.fullmatch(lane_id):
        raise LaneIdError(f"LANE_ID {lane_id!r} must match L<zero-padded-index>")
    if not ATTEMPT_ID_PATTERN.fullmatch(attempt_id):
        raise LaneIdError(f"ATTEMPT_ID {attempt_id!r} must be 8 lowercase hex chars")
    return "-".join((run_id, scenario_id, lane_id, attempt_id))


def parse_data_id(data_id: str) -> ParsedDataId:
    match = _DATA_ID_PATTERN.fullmatch(data_id)
    if match is None:
        raise LaneIdError(f"DATA_ID {data_id!r} does not match <RUN_ID>-<SCENARIO_ID>-<LANE_ID>-<ATTEMPT_ID>")
    return ParsedDataId(
        run_id=match.group("run_id"),
        scenario_id=match.group("scenario_id"),
        lane_id=match.group("lane_id"),
        attempt_id=match.group("attempt_id"),
    )


def belongs_to_data_id(name: str, data_id: str) -> bool:
    if not name or not data_id:
        return False
    # Allow "<City>-<DATA_ID>" (e.g., Denver-<DATA_ID>) while blocking glued prefixes or "-extra" suffixes.
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(data_id)}(?![A-Za-z0-9-])")
    return pattern.search(name) is not None


def select_leftover_names(candidates: Iterable[str], *, target_data_id: str) -> tuple[str, ...]:
    parse_data_id(target_data_id)
    return tuple(name for name in candidates if belongs_to_data_id(name, target_data_id))


@dataclass(frozen=True)
class ScenarioRunContext:
    clock: ScenarioClock
    lane_index: int
    max_lanes: int = MAX_LANES

    @property
    def run_id(self) -> str:
        return self.clock.run_id

    @property
    def scenario_id(self) -> str:
        return self.clock.scenario_id

    @property
    def lane_id(self) -> str:
        return self.clock.lane_id

    @property
    def attempt_id(self) -> str:
        return self.clock.attempt_id

    @property
    def data_id(self) -> str:
        return self.clock.data_id

    @property
    def t0(self) -> datetime:
        return self.clock.t0

    @property
    def timezone_name(self) -> str:
        return self.clock.timezone_name

    def suffixed(self, label: str) -> str:
        return f"{label} {self.data_id}"

    def entity_names(self) -> dict[str, Any]:
        did = self.data_id
        return {
            "dataId": did,
            "pack3149": {
                "displayName": f"Smoke Pack 3149 {did}",
                "city": f"Denver-{did}",
                "state": "CO",
            },
            "duplicatePack3149": {
                "displayName": f"Duplicate Pack 3149 {did}",
                "city": f"Denver-{did}",
                "state": "CO",
            },
            "denverPack149": {
                "displayName": f"Denver Pack 149 {did}",
                "city": f"Denver-{did}",
                "state": "CO",
            },
            "boulderPack149": {
                "displayName": f"Boulder Pack 149 {did}",
                "city": f"Boulder-{did}",
                "state": "CO",
            },
            "troop7150": {
                "displayName": f"Smoke Troop 7150 {did}",
                "city": f"Aurora-{did}",
                "state": "CO",
            },
            "unitCampaign": f"Fall Popcorn 2026 {did}",
            "catalog": f"Smoke Popcorn Catalog {did}",
            "products": {
                "caramel": f"Caramel Popcorn {did}",
                "butter": f"Butter Popcorn {did}",
                "chocolate": f"Chocolate Popcorn {did}",
            },
            "scouts": {
                name.lower(): {
                    "name": f"{name} Scout {did}",
                    "joined": joined,
                }
                for name, joined in SCOUT_NAMES
            },
            "locations": {
                "kroger": f"Kroger on Monroe {did}",
                "library": f"Library on Main {did}",
                "church": f"Church on Elm {did}",
                "school": f"School on Pine {did}",
                "park": f"Park Pavilion {did}",
                "councilBooth": f"Council Future Booth {did}",
            },
            "paymentMethods": {
                "venmo": f"Venmo {did}",
                "zelle": f"Zelle {did}",
            },
        }

    def all_generated_names(self) -> tuple[str, ...]:
        entities = self.entity_names()
        collected: list[str] = [
            entities["pack3149"]["displayName"],
            entities["pack3149"]["city"],
            entities["duplicatePack3149"]["displayName"],
            entities["denverPack149"]["displayName"],
            entities["boulderPack149"]["displayName"],
            entities["boulderPack149"]["city"],
            entities["troop7150"]["displayName"],
            entities["troop7150"]["city"],
            entities["unitCampaign"],
            entities["catalog"],
            *entities["products"].values(),
            *(entry["name"] for entry in entities["scouts"].values()),
            *entities["locations"].values(),
            *entities["paymentMethods"].values(),
        ]
        return tuple(collected)

    def next_retry(
        self,
        *,
        new_lane_index: int | None = None,
        t0: datetime | None = None,
    ) -> ScenarioRunContext:
        target_lane = self.lane_index if new_lane_index is None else new_lane_index
        fresh_attempt = generate_attempt_id()
        while fresh_attempt == self.attempt_id:
            fresh_attempt = generate_attempt_id()
        return make_scenario_context(
            run_id=self.run_id,
            scenario_id=self.scenario_id,
            lane_index=target_lane,
            attempt_id=fresh_attempt,
            t0=t0 or datetime.now(timezone.utc),
            max_lanes=self.max_lanes,
        )


def make_scenario_context(
    *,
    run_id: str | None = None,
    scenario_id: str,
    lane_index: int,
    attempt_id: str | None = None,
    t0: datetime | None = None,
    max_lanes: int = MAX_LANES,
) -> ScenarioRunContext:
    resolved_run_id = generate_run_id() if run_id is None else run_id
    resolved_lane_id = format_lane_id(lane_index, max_lanes=max_lanes)
    resolved_attempt_id = generate_attempt_id() if attempt_id is None else attempt_id
    build_data_id(resolved_run_id, scenario_id, resolved_lane_id, resolved_attempt_id)
    resolved_t0 = datetime.now(timezone.utc) if t0 is None else t0
    if resolved_t0.tzinfo is None:
        raise LaneIdError("T0 must carry a timezone")
    clock = ScenarioClock(
        t0=resolved_t0.astimezone(timezone.utc),
        run_id=resolved_run_id,
        scenario_id=scenario_id,
        lane_id=resolved_lane_id,
        attempt_id=resolved_attempt_id,
    )
    if clock.timezone_name != UNIT_TIMEZONE:
        raise LaneIdError(f"expected unit timezone {UNIT_TIMEZONE}, got {clock.timezone_name}")
    return ScenarioRunContext(clock=clock, lane_index=lane_index, max_lanes=max_lanes)


def validate_unique_data_ids(contexts: Sequence[ScenarioRunContext]) -> None:
    seen_data_ids: set[str] = set()
    seen_names: dict[str, str] = {}
    for ctx in contexts:
        if ctx.data_id in seen_data_ids:
            raise LaneIdError(f"duplicate DATA_ID detected: {ctx.data_id}")
        seen_data_ids.add(ctx.data_id)
        for name in ctx.all_generated_names():
            owner = seen_names.get(name)
            if owner is not None and owner != ctx.data_id:
                raise LaneIdError(f"cross-lane entity name collision on {name!r}: {owner} vs {ctx.data_id}")
            seen_names[name] = ctx.data_id


def flatten_entity_names(mapping: Mapping[str, Any]) -> tuple[str, ...]:
    names: list[str] = []
    for value in mapping.values():
        if isinstance(value, str):
            names.append(value)
        elif isinstance(value, Mapping):
            names.extend(flatten_entity_names(value))
    return tuple(names)
