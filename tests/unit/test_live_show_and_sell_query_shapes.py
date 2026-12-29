"""Response-shape guard for the show-and-sell live queries.

The live suite reads slot state from the EVENT list
(``unitCampaignShowAndSells``), not the schedule view:
``showAndSellSchedule`` selects event/signups/allocations only, so a
``_slot_of``-style accessor pointed at a schedule response raises KeyError
(live run 52480258552 proved it the hard way). This pure source-text guard
pins the two facts the live tests depend on — same AST-over-source pattern
as ``test_security_fidelity_proof.py``, no live-module import — so a query
edit that breaks the routing fails in the unit suite before a live run:

* ``_UNIT_CAMPAIGN_SHOW_AND_SELLS`` keeps the ``slots`` selection with the
  ``slotId``/``activeCount`` fields the activeCount assertions read;
* ``_SHOW_AND_SELL_SCHEDULE`` keeps ``event.unitCampaignId`` (the routing
  key) and ``signups``, and selects NO ``slots`` — if the schedule response
  ever grows a slots selection, update ``_event_slots``' routing and this
  guard deliberately instead of silently re-pointing accessors.
"""

from __future__ import annotations

import ast
from pathlib import Path

LIVE_FILE = Path(__file__).resolve().parents[2] / "tests" / "live_api" / "test_live_show_and_sell.py"

EVENT_QUERY = "_UNIT_CAMPAIGN_SHOW_AND_SELLS"
SCHEDULE_QUERY = "_SHOW_AND_SELL_SCHEDULE"


def _query_constants() -> dict[str, str]:
    """The module-level string constants of the live test file, by name."""
    tree = ast.parse(LIVE_FILE.read_text(encoding="utf-8"))
    found: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Constant):
            continue
        if not isinstance(node.value.value, str):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                found[target.id] = node.value.value
    return found


def test_slot_reads_route_through_the_event_list_query() -> None:
    queries = _query_constants()
    assert EVENT_QUERY in queries, f"{LIVE_FILE.name} lost the {EVENT_QUERY} constant"
    assert SCHEDULE_QUERY in queries, f"{LIVE_FILE.name} lost the {SCHEDULE_QUERY} constant"
    event_query = queries[EVENT_QUERY]
    schedule_query = queries[SCHEDULE_QUERY]

    # The event list must keep the slots selection with the fields the
    # activeCount assertions read.
    assert "slots {" in event_query, "the event query lost its slots selection"
    for field in ("slotId", "label", "startAt", "endAt", "capacity", "activeCount"):
        assert field in event_query, f"the event query's slots selection lost {field}"

    # The schedule view is the routing source (unitCampaignId) and the
    # signup-persistence source — and must NOT grow a slots selection that
    # would invite _slot_of callers to point it at the wrong response.
    assert "unitCampaignId" in schedule_query, "the schedule view lost the routing key"
    assert "signups {" in schedule_query, "the schedule view lost its signups selection"
    assert "slots" not in schedule_query, (
        "the schedule view grew a slots selection — slot reads still route "
        "through _event_slots; update the routing and this guard deliberately"
    )
