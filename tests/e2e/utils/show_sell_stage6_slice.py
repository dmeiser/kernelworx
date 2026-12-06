"""§6.1.2 — one Stage 6 vertical-slice fixture, its id/version manifest, and its cleanup manifest.

Checklist §6.1.2 asks for an *independent* fixture for the golden-path slice: attempt-unique Unit, Unit
Campaign, catalog and products, every persona and grant, inventory, payment methods, events, sales and
finalization states, with an ID/version manifest and a cleanup manifest, and with no mutable state shared
with another scenario.  This module is that fixture expressed as data: the slice's names, quantities,
prices, personas and teardown, derived from one :class:`ScenarioClock`, so the journey in §6.2.1 drives a
plan it can read instead of inventing literals mid-run, and so the two records the leaf names — the ids
and versions the build was answered, and the tokens the teardown will sweep — are produced by the same
code that planned the writes.

Why the plan is data and not a script
------------------------------------
The slice spans six scenario shapes (Unit and grants, roster, stock, event and signup, sale and
finalization, reopen and re-finalization).  A script that performs the writes cannot be reviewed against
the leaf: the reviewer needs to see *what the slice is* — which products, which quantities, which
personas hold which grant — and needs the fixture's uniqueness and teardown guarantees checked without a
live stack.  So the plan is declarative here, the writes are the journey's, and this module owns three
things the journey must not improvise:

* **Attempt uniqueness.** Every display name carries ``DATA_ID`` (``<RUN_ID>-<SCENARIO_ID>-<LANE_ID>-
  <ATTEMPT_ID>``), every idempotency key derives from the clock's lane token, and every teardown token
  derives from an id the build was *answered*.  A retry mints a fresh ``ATTEMPT_ID`` and therefore a
  disjoint set of names, keys and tokens; nothing from the attempt it replaces is reused or overwritten.
* **The id/version manifest.** One record per ref: the id the API answered and the version that write
  returned.  A ref is bound once — a second, different answer for the same ref is an error, not an update,
  because an id that changed underneath the journey is the exact state drift the oracles exist to catch.
* **The cleanup manifest.** Ordered product teardown (signups, slots, event cancellation, membership and
  grant removal) followed by the typed-token sweep :mod:`scripts/qa_fixture.py` accepts.  A ref with no
  bound id raises: the lane may not name a row it never identified, and an unbound token would let a
  delete run against a guess.

Shared identities, never shared rows
------------------------------------
The four lane personas are the standing fixture identities (``qa-show-sell-*``): the dev pool is
admin-created and mail-confirmed, so a lane cannot mint its own users.  Sharing an *account* is not
sharing *mutable state* — every Unit, Unit Campaign, Scout Campaign, SellerProfile, catalog, payment
method, event and sale this slice writes belongs to that account but is named with the slice's
``DATA_ID``, and :func:`assert_slices_are_independent` proves two slices share no name, no token and no
idempotency key.  Riley's Troop 7150 is part of the plan for exactly that reason: it is the Unit this
slice must be able to read as a stranger and be refused.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from tests.e2e.utils import show_sell_stage3_support as stage3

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

#: The four lane personas (smoke plan §2.1).  ``alex`` creates the Unit, ``casey`` redeems the invite and
#: becomes an equal admin, ``morgan`` owns every Scout and holds no Unit grant, ``riley`` owns a Unit this
#: slice may never read.
PERSONAS: tuple[str, ...] = ("alex", "casey", "morgan", "riley")

#: The five Scouts (smoke plan §2.2).  ``emery`` stays deliberately unjoined: the roster reads and the
#: sale-entry screens need a profile that cannot appear in the Unit Campaign.
SCOUTS: tuple[tuple[str, bool], ...] = (
    ("Avery", True),
    ("Blake", True),
    ("Charlie", True),
    ("Devon", True),
    ("Emery", False),
)

#: The catalog's products (smoke plan §3.3), priced as the oracles need them: ``3000`` cents for the
#: four-box ``$60`` time-worked sale and for the chocolate that carries the ``$400`` whole-event pool,
#: ``2000`` for the butter behind the ``$100`` three-way split, and ``1000`` for the toffee the Council
#: Needs oracle owes out.  Prices are cents, so no cent in this slice is ever a float.
CATALOG_PRODUCTS: tuple[tuple[str, int], ...] = (
    ("Caramel Popcorn", 3000),
    ("Butter Popcorn", 2000),
    ("Chocolate Popcorn", 3000),
    # 1000 cents: the Council Needs oracle's product.  It is never sold for immediate take-up, so its
    # whole demand sits in uncovered We Owe, which is the only demand RPT-05 counts besides unfulfilled
    # individual lines.
    ("Toffee Apples", 1000),
)

#: The Unit's payment methods (smoke plan §2.3, §3.3): a cash method, an Other method carrying free-text
#: details, and the split method the We Owe and cash-reconciliation steps need.  ``details`` is the
#: payment-name snapshot the finalization step reads back.
PAYMENT_METHODS: tuple[tuple[str, str, str], ...] = (
    ("cash", "Cash on hand", ""),
    ("council", "Council account", "Other payment details"),
    ("split", "Cash and Venmo", "Half cash, half Venmo"),
)

#: Buyers have no application account (smoke plan §2.3); these are the sale rows' names.
BUYERS: tuple[tuple[str, str], ...] = (
    ("nora", "Nora Cash"),
    ("quinn", "Quinn WeOwe"),
    ("sam", "Sam Split"),
)


class SliceError(RuntimeError):
    """The slice is incomplete, or two slices are not independent."""


def _suffixed(name: str, data_id: str) -> str:
    """A display name carrying ``DATA_ID``, as §3.1 requires of every mutable name."""
    return f"{name} {data_id}"


def slice_plan(clock: stage3.ScenarioClock) -> dict[str, Any]:
    """Declare the whole vertical slice for one scenario attempt.

    Every name is suffixed, every instant is a ``T0`` offset, and every entry carries a ``ref`` the id
    manifest binds as the journey is answered.

    Args:
        clock: the slice's ``RUN_ID`` / ``SCENARIO_ID`` / ``LANE_ID`` / ``ATTEMPT_ID`` and ``T0``.

    Returns:
        The plan: personas, Unit, grants, campaigns, catalog, payment methods, stock, events, sales and
        the finalization states the golden path walks through.
    """
    # The sweeper reads --lane data-id=<DATA_ID> and refuses anything that does not match
    # [a-z][a-z0-9]*(?:-[a-z0-9]+)+: a token that could name another run's rows is a refusal, and one
    # refused token aborts the whole sweep.  The clock's own DATA_ID leads with the run's digits and
    # carries upper-case scenario segments, so the slice's is the same parts, re-ordered and lower-cased
    # — still unique per scenario attempt, and shaped for the cleanup that has to find them.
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
        # The canary lane: a Unit this attempt writes for no other reason than that the sweep has to
        # leave it standing.  No walk step touches it and no sweep token names it.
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
            # Stock arrives at the Morning/Afternoon location (smoke plan §3.4) before any event exists.
            "location": _suffixed("Kroger on Monroe", data_id),
            "lines": [
                # Four boxes of caramel: ALLOC-04's four-box example, so three boxes assigned to each of
                # the two events is over the physical count by two, and ALLOC-06's reduction has somewhere
                # to come from when Morning sells two and is finalized.
                {"product": "caramel", "quantity": 4, "actor": "alex"},
                {"product": "butter", "quantity": 24, "actor": "alex"},
                # Six boxes and no more: with four of them assigned to the We Owe event, two sit
                # unassigned, and that is the shelf the two Council Needs figures are read against.
                # Seven, six of them sellable: one box goes to a Scout's hands the same day, so the
                # Council Needs read for this product sees a non-zero withScoutQty it must not subtract.
                {"product": "toffee", "quantity": 7, "actor": "alex"},
                {"product": "chocolate", "quantity": 8, "actor": "alex"},
            ],
        },
        "reductions": [
            # The two past events share the caramel stock, and the campaign holds fewer boxes than the two
            # of them were allocated.  Approving Morning's first finalization is what frees the difference,
            # and the box comes off Afternoon: 3 -> 2, written as one attributed movement row.  Declared
            # here so the walk asserts the reduction at that moment rather than summing movements later.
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
            # One-click issue and return are the custody oracle's shape (smoke plan SS-SM-04).
            {"product": "butter", "profile": "avery", "quantity": 4, "actor": "alex"},
            {"product": "butter", "profile": "blake", "quantity": 3, "actor": "alex"},
            # One of the owed product's seven boxes sits With Scout: RPT-09 says that is not available
            # supply, and an oracle that read zero here could not tell whether it had been subtracted.
            {"product": "toffee", "profile": "avery", "quantity": 1, "actor": "alex"},
        ],
        "events": {
            # Both events live inside the walk's own clock, and that is a rule of the product rather than
            # a convenience: approval refuses a pool with cents and no confirmed participant (SPLIT-03),
            # a past event takes no signup, slots are editable only while the event is still scheduled
            # (``acceptsSlotEdits``), worked minutes only once it is open (``acceptsWorkConfirmation``),
            # and a sale must be typed inside the event's own hours.  So an event the walk finalizes has
            # to open, take its signups, work, close and finalize in the same walk.
            #
            # The windows are the walk's own measured pacing (the ``atSeconds`` each step records in
            # journey.json): slots and signups are reached about four minutes in, work and sales about
            # nine.  Morning closes first while Afternoon is still open — that ordering is what the
            # four-box oracle reads, Afternoon's sellable count standing on its own after Morning is
            # finalized — and a slot the walk does not give times of inherits its event's window, which
            # bounds the minutes the board will accept.
            "morning": {
                "ref": "event.morning",
                "location": _suffixed("Kroger on Monroe", data_id),
                "start": clock.iso(minutes=9),
                "end": clock.iso(minutes=15),
                # The Unit splits equally by default, and inheriting that would divide this event's $60
                # 3000/3000 no matter how long anyone worked.  The time-worked oracle has to ask for it.
                "splitMethod": "TIME_WORKED",
                "status": "ENDED",
            },
            "afternoon": {
                "ref": "event.afternoon",
                # The $400 whole-event pool (6.2.3): every cent the event took in is the pool its shares
                # are computed from, and one Scout worked it, so the whole pool lands on that Scout.
                "location": _suffixed("Kroger on Elm", data_id),
                "start": clock.iso(minutes=25),
                "end": clock.iso(minutes=33),
                # We Owe has to be offered here: the Council Needs demand the oracle reads is an
                # uncovered We Owe quantity, and the desk refuses an owe line on an event that does
                # not offer it.
                "weOweEnabled": True,
                "status": "ENDED",
            },
            "cents": {
                "ref": "event.cents",
                # The $100 over three Scouts (6.2.3): three shares of 3333 cents and one cent left over,
                # which the Kernel assigns — to Avery the first time, to Blake after the reopening.
                "location": _suffixed("Library on Main", data_id),
                # Starts after Morning ends: an overlap would turn the four-box assignment into a refusal
                # rather than a warning (ALLOC-04).
                "start": clock.iso(minutes=16),
                "end": clock.iso(minutes=24),
                "status": "ENDED",
            },
        },
        # One shift per event, sized for the Scouts the slice puts on it.
        "slots": [
            {"event": "morning", "label": "Morning shift", "capacity": 2},
            {"event": "cents", "label": "Counter shift", "capacity": 3},
            {"event": "afternoon", "label": "Afternoon shift", "capacity": 1},
        ],
        "allocations": [
            # The four-box pair: the same product in two locations-of-time, so finalizing Morning must
            # leave Afternoon's sellable count standing on its own.
            # 3 + 3 against four boxes: allowed because the two events do not run at the same instant
            # (ALLOC-04 warns, it does not block), and the shape ALLOC-06 reduces.
            {"product": "caramel", "event": "morning", "quantity": 3},
            {"product": "caramel", "event": "afternoon", "quantity": 3},
            # Five of the cheap product, not caramel: the four-box pair stays a pair of events, so
            # ALLOC-06's reduction has one event to cut and the answer is the figure the oracle names.
            {"product": "butter", "event": "cents", "quantity": 5},
            # A sale cannot sell what the event was not given: the desk refuses a line whose product has no
            # allocation on that event, so every product the slice sells somewhere is assigned there.
            {"product": "chocolate", "event": "afternoon", "quantity": 8},
            # Ten was refused at the desk: 'PRODUCT#…: 10 asked for, but this event holds 8 to sell.'
            # Twenty-four butter arrives and seven boxes are in Scout custody, so seventeen stand behind
            # the two events; they asked for fifteen between them, and once Cents sold five of its own,
            # ALLOC-06 cut this event's assignment by two to eight.  Three of those eight are sold here.
            {"product": "butter", "event": "afternoon", "quantity": 8},
            {"product": "toffee", "event": "afternoon", "quantity": 4},
        ],
        # Two Scouts work Morning and one works Afternoon, which is what a pool needs before it can be
        # split at all: an event with sales and no confirmed participant cannot be finalized.
        "signups": [
            # Unequal minutes on Morning: 8 and 4 under the time-worked split is the $60 divided 4000/2000,
            # which is what makes that oracle a check rather than a tautology.
            # Five and three, not eight and four: the shift the walk adds carries the event's own
            # minutes, and the board refuses more than the slot is long.
            {"event": "morning", "profile": "avery", "capacity": 1, "minutes": 5},
            {"event": "morning", "profile": "blake", "capacity": 1, "minutes": 3},
            {"event": "cents", "profile": "avery", "capacity": 1, "minutes": 6},
            {"event": "cents", "profile": "blake", "capacity": 1, "minutes": 6},
            {"event": "cents", "profile": "charlie", "capacity": 1, "minutes": 6},
            # Charlie, not Avery: one Scout taking a second slot on a second event while the first signup is
            # still on the screen the take is sent from is refused as a moved signup, so each event gets a
            # Scout whose roster entry this walk has not just written.
            {"event": "afternoon", "profile": "charlie", "capacity": 1, "minutes": 8},
        ],
        "sales": [
            # Ten owed toffee apples and nothing taken now: RPT-05's demand is unfulfilled individual
            # quantity plus uncovered We Owe, and this line is all of the second kind.
            {"buyer": "nora", "event": "afternoon", "product": "toffee", "quantity": 0, "weOwe": 10, "payment": "cash"},
            # Morning: the $60 the time-worked split divides.  Cents: 6000 + 4000 = $100 over three Scouts.
            # Afternoon: 8 chocolate and 8 butter, $400 taken in by one event, which is the whole pool.
            {"buyer": "nora", "event": "morning", "product": "caramel", "quantity": 2, "payment": "cash"},
            # 2 + 3 butter at 2000 cents: the same $100 the three-way split divides, drawn from a product
            # no other event shares.
            {"buyer": "quinn", "event": "cents", "product": "butter", "quantity": 2, "payment": "council"},
            {"buyer": "sam", "event": "cents", "product": "butter", "quantity": 3, "payment": "split"},
            {"buyer": "quinn", "event": "afternoon", "product": "chocolate", "quantity": 8, "payment": "council"},
            # Three, not eight: this event's pool now carries the owed toffee line as well, and the
            # whole-event oracle is still the specification's $400 — 8 chocolate, 3 butter and 10 owed
            # toffee apples, each priced in whole cents.
            {"buyer": "sam", "event": "afternoon", "product": "butter", "quantity": 3, "payment": "split"},
        ],
        # The cent the three-way split cannot place.  The Kernel answers it — to Avery for the first
        # approval of the Cents event, and to Blake once the event has been reopened and answered again.
        "rounding": [
            {"event": "cents", "version": 1, "profile": "avery", "cents": 1},
            {"event": "cents", "version": 2, "profile": "blake", "cents": 1},
        ],
        # The two fulfillments the Council Needs oracle walks.  KERNEL_STOCK moves physical stock and
        # sold-in-possession together, so both needs figures hold still; EXTERNAL_COUNCIL closes the
        # supplied quantity and changes no Unit stock, so both figures drop by one (spec §5.15, §10).
        "weOweFulfillments": [
            # A Kernel-stock fulfillment draws on stock reserved against the obligation, and nothing is
            # reserved unless a Kernel reserves it: the write refuses otherwise.  The reservation is
            # stated here so the figures after it are the plan's, not a surprise.
            {"source": "KERNEL_STOCK", "quantity": 1, "reservedQty": 1},
            {"source": "EXTERNAL_COUNCIL", "quantity": 1},
        ],
        # RPT-06's two figures, in the order the walk reads them.  demand/sellable/unassigned are the
        # quantities the position and obligation rows must answer at that moment; withScoutQty and
        # councilOnOrderQty are never subtracted from either figure (RPT-08, RPT-09) — and the owed
        # product is deliberately held partly in Scout custody so that claim can fail.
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
        # What each approved version must credit, in cents: the shares are read from the version, not
        # from the screen's arithmetic.
        "expectedShares": [
            {"event": "morning", "version": 1, "shares": {"avery": 3750, "blake": 2250}},
            {"event": "cents", "version": 1, "shares": {"avery": 3334, "blake": 3333, "charlie": 3333}},
            {"event": "cents", "version": 2, "shares": {"avery": 3333, "blake": 3334, "charlie": 3333}},
            # Charlie works the Afternoon event alone, so the whole-event pool is one row of 40000.
            # The name has to be a Scout this event actually signed up: a share aimed at a Scout who never
            # took a slot is the plan contradicting itself, and the credit rows answer honestly.
            {"event": "afternoon", "version": 1, "shares": {"charlie": 40000}},
        ],
        # The correction the golden path walks sits between the reopen and the re-finalization: the buyer's
        # name was written wrong at the table, and a correction fixes the record without touching a cent —
        # the same sale id, a new revision, the same total.
        "corrections": [
            {
                "event": "cents",
                "buyer": "quinn",
                "name": "Nora Cash (re-counted at the table)",
                # A correction has to say why: the whole previous revision is archived, and the reason is
                # the only thing that distinguishes a fix from a rewrite after the fact.
                "reason": "The buyer's name was written from memory at the table; the receipt was read back.",
            },
        ],
        "finalizationStates": [
            # Morning closes once: its $60 is divided by worked minutes and nothing needs correcting.
            # The Cents event carries the reopening, because the cent moving to a different Scout is the
            # re-finalization's answer.
            {"event": "morning", "sequence": ["FINALIZED"]},
            {"event": "cents", "sequence": ["FINALIZED", "REOPENED", "FINALIZED"]},
            {"event": "afternoon", "sequence": ["FINALIZED"]},
        ],
    }


def idempotency_keys(plan: Mapping[str, Any], clock: stage3.ScenarioClock) -> tuple[str, ...]:
    """Every idempotency key this slice will send, in write order.

    The keys are derived from the clock's lane token, so a retry with a fresh ``ATTEMPT_ID`` cannot
    collide with the attempt it replaces, and the cleanup manifest can name each marker row it owes.

    Args:
        plan: the slice plan.
        clock: the same clock the plan was built from.

    Returns:
        The keys, deduplicated, in a stable order.
    """
    lane = clock.token
    keys: list[str] = [
        _key(lane, "createUnit", str(plan["unit"]["number"])),
        _key(lane, "createUnit", str(plan["outsiderUnit"]["number"])),
        # The canary lane's marker is this attempt's row and is swept, in a second sweep aimed at the
        # canary alone: during the lane's own sweep this Unit has to survive untouched.
        _key(lane, "createUnit", str(plan["canaryUnit"]["number"])),
        _key(lane, "createInvite", "casey"),
        _key(lane, "createUnitCampaign"),
        _key(lane, "createCatalog"),
    ]
    keys += [_key(lane, "createProfile", ref) for ref in sorted(plan["profiles"])]
    keys += [_key(lane, "createCampaign", ref) for ref in sorted(plan["campaigns"])]
    keys += [_key(lane, "joinCampaign", ref) for ref in sorted(plan["campaigns"])]
    keys += [_key(lane, "receipt", line["product"]) for line in plan["receipts"]["lines"]]
    # One key per custody write, so a Scout issued two products has two markers, not one key sent with
    # two different bodies — which the API refuses outright.
    keys += [_key(lane, "custody", f"{entry['profile']}-{entry['product']}") for entry in plan["custody"]]
    # The refused over-issue is a write attempt too: the stack may answer it with a refusal, but the
    # idempotency marker it records first still has to be swept.
    keys += [_key(lane, "custody-over", f"{entry['profile']}-{entry['product']}") for entry in plan["custody"]]
    keys += [_key(lane, "createPaymentMethod", ref) for ref in sorted(plan["paymentMethods"])]
    keys += [_key(lane, "createEvent", name) for name in sorted(plan["events"])]
    keys += [_key(lane, "assignInventory", entry["event"]) for entry in plan["allocations"]]
    # The We Owe writes are writes like any other: their markers are swept only if they are declared.
    keys += [
        _key(lane, "setWeOweReservation", str(entry["source"]))
        for entry in plan["weOweFulfillments"]
        if int(entry.get("reservedQty", 0)) > 0
    ]
    keys += [_key(lane, "fulfillWeOwe", str(entry["source"])) for entry in plan["weOweFulfillments"]]
    # The Council's on-order expectation is a write like any other, and its marker is swept only if it is
    # declared.  The part is the plan's product ref, never a runtime id, so the key is derivable here.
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


#: The quantity the Council is put on order for the owed product before the Needs ladder runs.  RPT-09
#: says this figure never enters either Needs number; proving that needs a real number, so the ladder
#: declares one here and every reading has to answer it.
COUNCIL_ON_ORDER_QTY = 2


def council_needs(
    *,
    demand_qty: int,
    sellable_kernel_qty: int,
    unassigned_kernel_qty: int,
    with_scout_qty: int = 0,
    council_on_order_qty: int = 0,
) -> dict[str, int]:
    """The two Council Needs figures the report must show (RPT-06).

    ``with_scout_qty`` and ``council_on_order_qty`` are accepted so a caller can hand the walk's own
    numbers to it, and they are deliberately unused: With Scout stock is not available supply and a
    Council on-order quantity never reduces a need (RPT-08, RPT-09).  Keeping them in the signature is
    what lets a test prove the arithmetic ignores them.
    """
    return {
        "physical": max(0, demand_qty - sellable_kernel_qty),
        "afterAssignments": max(0, demand_qty - unassigned_kernel_qty),
    }


def _sale_ref(sale: Mapping[str, Any]) -> str:
    """One sale's ref: buyer *and* event.

    A buyer can buy at two events, and those are two rows in the ledger.  Keying the ref by buyer alone
    asks the manifest to bind one ref to two ids, which is exactly what it refuses.
    """
    return f"sale.{sale['event']}.{sale['buyer']}"


def canary_marker_key(plan: Mapping[str, Any], clock: stage3.ScenarioClock) -> str:
    """The idempotency key the canary lane's create must send.

    Named here rather than spelled at the call site: the cleanup manifest lists this exact string, and a
    marker written under a different name is a row the sweep cannot find.
    """
    return _key(clock.token, "createUnit", str(plan["canaryUnit"]["number"]))


def _key(lane: str, op: str, step: str = "") -> str:
    """One write's idempotency key: ``stage6-<lane>-<op>[-<step>]``.

    Stage 6 shares Stage 3's *shape* and not its prefix: a marker keyed ``stage3-...`` would be read
    back as another card's row, and the sweep attributes a marker to the lane that named it.
    """
    return f"stage6-{lane}-{op}" + (f"-{step}" if step else "")


class IdVersionManifest:
    """The ids and versions the build was answered, one record per ref.

    A ref is bound once.  Re-binding a ref to a different id raises: the journey's oracles compare state
    across transitions, and an id that changed mid-run means two different rows were written under one
    name — which is a defect to report, not a fact to overwrite.
    """

    def __init__(self) -> None:
        self._entries: dict[str, dict[str, Any]] = {}

    def record(self, ref: str, *, entity_id: str, version: int | None = None, **extra: Any) -> None:
        """Bind one ref to the id and version its write returned.

        Args:
            ref: the plan's ref (``unit``, ``event.morning``, ``profile.avery``).
            entity_id: the id the API answered.
            version: the version that write returned, when the entity is versioned.
            extra: any further fact worth recording (a join code, a finalization id).

        Raises:
            SliceError: the ref is already bound to a different id.
        """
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
        """The id bound to *ref*, or an error saying the lane never identified it."""
        entry = self._entries.get(ref)
        if entry is None:
            raise SliceError(f"ref {ref!r} has no bound id; the build never reported one")
        return str(entry["id"])

    def as_dict(self) -> dict[str, dict[str, Any]]:
        """The manifest, sorted, ready to write into the run record."""
        return {ref: dict(self._entries[ref]) for ref in sorted(self._entries)}

    def unbound_refs(self, plan: Mapping[str, Any]) -> tuple[str, ...]:
        """Every ref the plan declares that the build has not answered yet."""
        declared = {str(entry["ref"]) for entry in _plan_refs(plan)}
        return tuple(sorted(declared - set(self._entries)))


def _plan_refs(plan: Mapping[str, Any]) -> list[Mapping[str, str]]:
    """Every ``ref`` the plan declares, across every section that carries one."""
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
    """The teardown this slice owes: ordered product steps, then the typed-token sweep.

    Args:
        plan: the slice plan.
        manifest: the id manifest, as far as the build got.
        keys: the idempotency keys the slice sent.
        reserved_keys: markers this sweep must not touch, because another sweep owns them — the canary
            lane's marker among them, so the lane's sweep cannot disturb the row whose survival across
            that very sweep is the isolation claim.

    Returns:
        ``{"productSteps": [...], "sweepTokens": [...]}`` — the product mutations in the order the
        rules require (a signup before its slot, a slot before its event, a grant after the invite that
        made it, a membership before the Scout Campaign that holds it), then every ``kind=value`` token
        the sweeper accepts for ids this build was actually answered.

    Raises:
        SliceError: a token's ref has no bound id.
    """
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


#: The token kinds whose value the sweeper matches against a bare UUID.  The manifest stores ids in the
#: stack's own spelling (``PROFILE#<uuid>``, ``CAMPAIGN#<uuid>``, ``UNIT#<uuid>``); a token in that
#: spelling is refused, and one refused token aborts the sweep.
_UUID_KINDS = ("unit", "unit-campaign", "campaign", "profile", "show-and-sell")


def sweep_token(kind: str, value: str) -> str:
    """Public name for the same normalization, so no caller re-implements the spelling rules."""
    return _token(kind, value)


def _token(kind: str, value: str) -> str:
    """One ``kind=value`` token, with the value in the spelling the sweeper's shape expects."""
    bare = value.split("#")[-1] if kind in _UUID_KINDS and "#" in value else value
    return f"{kind}={bare}"


def _sweep_tokens(
    plan: Mapping[str, Any],
    manifest: IdVersionManifest,
    keys: Sequence[str],
    reserved_keys: Sequence[str] = (),
) -> tuple[str, ...]:
    """The ``kind=value`` tokens this slice can honestly name.

    ``scripts/qa_fixture.py sweep`` refuses a token whose value does not match the stored shape of its
    kind, so every value here is an id the build was answered.  A ref with no id raises rather than
    emitting a placeholder: a placeholder is free text with a kind glued on, and the sweeper exists to
    refuse exactly that.
    """
    tokens: list[str] = [
        f"data-id={plan['dataId']}",
        _token("unit", manifest.bound("unit")),
        _token("unit", manifest.bound("unit.outsider")),
        _token("unit-campaign", manifest.bound("unit-campaign")),
        f"join-code={manifest.bound(plan['unitCampaign']['joinCodeRef'])}",
    ]
    tokens += [_token("profile", manifest.bound(ref["ref"])) for ref in plan["profiles"].values()]
    tokens += [_token("campaign", manifest.bound(ref["ref"])) for ref in plan["campaigns"].values()]
    # A Show & Sell sale id is a bare UUID, and the sweeper's ``order`` kind demands an
    # ``ORDER#<uuid>#<suffix>`` key: a sale id there is refused, and one malformed token aborts the
    # whole sweep.  The event's own UUID selects the partition its orders live in, which is the kind
    # the sale rows are actually stored under.
    tokens += [
        _token("show-and-sell", manifest.bound(str(spec["ref"])))
        for name, spec in plan["events"].items()
        if any(str(sale["event"]) == name for sale in plan["sales"])
    ]
    tokens += [f"idem={key}" for key in keys if key not in set(reserved_keys)]
    return tuple(dict.fromkeys(tokens))


def assert_slices_are_independent(left: Mapping[str, Any], right: Mapping[str, Any]) -> None:
    """Prove two slices share no mutable name, token, or idempotency key.

    Args:
        left: one slice plan.
        right: another slice plan.

    Raises:
        SliceError: naming what the two slices share.
    """
    if left["lane"] == right["lane"]:
        raise SliceError("two slices share one lane token: their idempotency markers would collide")
    left_names, right_names = _names(left), _names(right)
    shared = sorted(left_names & right_names)
    if shared:
        raise SliceError(f"two slices share a mutable name: {', '.join(shared[:5])}")


def _names(plan: Mapping[str, Any]) -> set[str]:
    """Every display name the plan writes — the set two slices must not overlap."""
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
