"""The scripted product review (checklist §6.4.2) over the six Stage 6 lanes.

The Stage 6 scripts are the lanes themselves: the golden-path journey (WORK-189, merged at
``dfd5e6d2`` / PR #991) and the five security-and-limits lanes of this card
(``tests/e2e/show_sell_stage6_security.py``: auth, authp, race, idemp, limits, preflight).
This module is the *review* pass over their records: it walks the seven review areas the order
names — golden paths, accessibility warnings, sales/We Owe, exact credit, reopen, Council Needs,
and limits — and answers each one from the lane records that actually ran against the deployed
dev stack, not from status columns. A lane record that is missing here is reported as missing;
blocked fixtures are not skipped or counted as passes. Lane health gates the verdict: a record
with a failing row, a disturbed standing-fixture census, or a cleanup verdict other than
``observed`` stops the review even when it contributes no named row to an area.

The second half of the order is the classification duty: *every* mismatch the six walks observed
between an oracle and the product's answer sits in ``mismatchLedger``, and the order names exactly
two classes, so those are the only classes the ledger accepts — implementation defect or explicit
requirements decision — and the review refuses to close on any other. A defect candidate observed
twice but not reproduced since is still classified as a defect (with its reproduction state stated
in the entry), never parked. What is *not* a mismatch between an oracle and the product — the QA
identity's denied table scans, the residue that denial implies, the boundary of where the
checklist's accessibility assertions actually live — is recorded in ``operationalNotes`` instead
of being smuggled into the ledger under an invented class. An oracle that was re-tuned along the
way is named with why: an oracle may be corrected to what the specification actually says (the
preflight split oracle is exactly that), but a defective answer never becomes the oracle.

Run it over the evidence a lane pass wrote::

    uv run python -m tests.e2e.show_sell_stage6_review --evidence test-results/stage6-security

Exit is 0 only when every lane record is healthy, every gated review area is answered by a
passing lane row (or stands on the explicitly named external record of a sibling card), and every
ledger entry carries one of the order's two classes.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from tests.e2e.show_sell_stage6_journey import STEPS as JOURNEY_STEPS

#: Amendment B: the nine tables the QA sweep identity cannot Scan (docs/QA_FIXTURE_RUNBOOK.md).
#: The lane record's deniedTables must cover every name here; a unit test pins this set against
#: the lane module's copy so the two cannot drift.
IAM_DENIED_TABLES = frozenset(
    {
        "user-campaigns",
        "scout-credit",
        "we-owe",
        "show-and-sells",
        "campaign-inventory",
        "inventory",
        "order-fulfillments",
        "user-profiles",
        "tokens",
    }
)

LANE_RECORDS = ("auth", "authp", "race", "idemp", "limits", "preflight")

#: The gaps the lane records enumerate as NOT_RUN, each with the ruling that attributes it. A notRun
#: item outside this list is a gap nobody decided on, which stops the review; a listed one must be
#: reported with its attribution, never averaged away.
APPROVED_GAPS: dict[str, str] = {
    "AUTH-U-03 Global-ADMIN shape (no fixture identity holds a global application ADMIN)": (
        "ruled on the card 2026-12-08 (Amendment A): no lane may mint a grant inside the dev pool; "
        "owner Dave supplies an approved account, and one comment restores the row; the matrix is "
        "NOT complete while it stands"
    ),
    "the AUTH-P lane runs separately (--lane authp)": "answered by authp.json on this card",
    "the AUTH-P wave-4/5 authorized answers (sale, approval, QR trio granted to a Unit Admin) - "
    "exercised under AUTH-U-01 in the auth lane record; the AUTH-P lane proves the denial half": (
        "ruled by the code-review send-back round: the AUTH-P surface names no Profile grant that "
        "could authorize these Unit-Admin mutations, so the granted-caller evidence lives once, "
        "under AUTH-U-01 in auth.json; authp.json carries the denial half for every persona"
    ),
    "idempotency retry matrix (leaf 6.3.4, next order on this card)": (
        "answered by idemp.json on this card: the retry matrix runs as its own lane (each key "
        "replayed against the mutation the ladder actually consumed); the race lane carries the "
        "concurrency half and owes no idempotency rows"
    ),
    "the operating-limit boundaries (leaf 6.4.1) and the scripted product review (leaf 6.4.2), "
    "later orders on this card": (
        "answered on this card: 6.4.1 by limits.json (38 boundary rows) and preflight.json (the "
        "preflight budget rows), and 6.4.2 is this review record itself"
    ),
    "the scripted product review (leaf 6.4.2, the next order on this card)": (
        "6.4.2 is this review record itself - the lanes name it as the only remaining order, and this verdict closes it"
    ),
}

#: Fields whose rows must be PRESENT in a lane record for the review to pass. The wave-4/5
#: authorization surface was a named deferral only until the fixtures existed; they exist, so a
#: record that silently skipped the surface now stops the review (the code-review send-back's
#: first finding: the gap list accepted deferral entries while the cases were still absent).
WAVE_45_FIELDS = (
    "createShowAndSellSale",
    "correctShowAndSellSale",
    "voidShowAndSellSale",
    "updateShowAndSellRoundingDraft",
    "finalizeShowAndSell",
    "reopenShowAndSell",
    "setWeOweReservation",
    "fulfillWeOwe",
    "requestUnitPaymentMethodQrUpload",
    "confirmUnitPaymentMethodQrUpload",
    "deleteUnitPaymentMethodQrCode",
    "unitPaymentMethodQrDownloadUrl",
    "confirmShowAndSellWork",
)

REQUIRED_EVIDENCE: dict[str, tuple[tuple[str, str], ...]] = {
    # (field, actor) pairs, not bare field names: the wave-4/5 surface only counts when the
    # authorized answer AND the actor-specific denial are both on the record. A field name
    # appearing under any actor is not evidence that the refusal was the actor's.
    "auth": tuple(
        [(field, "alex") for field in WAVE_45_FIELDS]
        + [(field, "riley") for field in WAVE_45_FIELDS]
        + [(field, "casey") for field in WAVE_45_FIELDS]
        # the cross-Unit half of the wave-4/5 surface: these three fields run their denial
        # against another tenant's live ids too, and a grant check that only works inside the
        # own Unit is exactly what the cross pair would miss
        + [
            (field, "cross")
            for field in (
                "createShowAndSellSale",
                "finalizeShowAndSell",
                "reopenShowAndSell",
                "unitPaymentMethodQrDownloadUrl",
                "requestUnitPaymentMethodQrUpload",
            )
        ]
    ),
    "authp": (
        ("createShowAndSellSale", "morgan"),
        ("createShowAndSellSale", "riley"),
        ("createShowAndSellSale", "taylor"),
        ("correctShowAndSellSale", "riley"),
        ("correctShowAndSellSale", "taylor"),
        ("voidShowAndSellSale", "riley"),
        ("voidShowAndSellSale", "taylor"),
        ("finalizeShowAndSell", "morgan"),
        ("reopenShowAndSell", "riley"),
        ("requestUnitPaymentMethodQrUpload", "riley"),
        ("requestUnitPaymentMethodQrUpload", "taylor"),
        ("confirmUnitPaymentMethodQrUpload", "riley"),
        ("confirmUnitPaymentMethodQrUpload", "taylor"),
        ("deleteUnitPaymentMethodQrCode", "riley"),
        ("deleteUnitPaymentMethodQrCode", "taylor"),
        ("showAndSellSales", "riley"),
        ("showAndSellFinalizationPreview", "riley"),
    ),
}


#: Minimum scenario rows per lane, by acceptance prefix: an area-less synthetic record at zero rows
#: is exactly what the review must refuse, so the expected scenario classes are gated per lane.
EXPECTED_ROWS: dict[str, dict[str, int]] = {
    "auth": {"AUTH-U": 40, "AUTH-C": 15},
    "authp": {
        "AUTH-P": 20
    },  # the producer stamps acceptance AUTH-P-01; the round-nine review caught the old key matching nothing
    "race": {"R": 8},
    "idemp": {"": 12},
    "limits": {"": 10},
    "preflight": {"": 4},
}

#: The seven areas the order names, and the lane rows that answer each. A row is named by the
#: scenario string the lane recorded, so the review re-reads the same words the run wrote. A
#: ``coverageNote`` area carries a named boundary instead of a gate: it never claims a pass the
#: Stage 6 lanes did not run, and it never fails the review on a sibling card's absent artifact.
AREAS: dict[str, dict[str, Any]] = {
    "golden paths": {
        "journey": "ladder",
        "local": [
            ("idemp", "finalizeShowAndSell first answer"),
            ("limits", "id:w190-maximal-credit"),
            (
                "preflight",
                "the event with the maximal landable allocation set finalizes: FINALIZED, every allocation row still answered, physical stock unmoved",
            ),
        ],
        "external": "the WORK-189 journey walk (PR #991, merged dfd5e6d2): Unit/invite/campaign/joins/receipt/"
        "allocation/signup/work/sale/finalization/reopen/correction/re-finalization, green through the "
        "full walk at the Stage 6.1 Deploy Dev run (WORK-189 card record, in_review)",
    },
    "accessibility warnings": {
        # gated, not a coverage note: the journey's finalization.guidance records are the browser
        # witness that the shipped guidance warnings (issues/notes/cash guidance) render and are
        # announced through accessible live regions - the walk raises when a rendered warning is
        # unannounced or the issues panel drops its aria-live promise.
        "journey": "finalization.guidance",
        "local": [],
        "journeyGated": True,
        "external": "the journey drives only accessible handles (visible labels, role=combobox, test ids) — "
        "see tests/e2e/pages/show_sell_page.py; the product's accessible stale/missing/oversize guidance "
        "is additionally asserted at the Stage 4/5 frontend gates (Stage 2-5 checklist UI orders, green "
        "in this PR's frontend job)",
    },
    "sales/We Owe": {
        "journey": "sale",
        "local": [
            ("limits", "sale total equals the line-by-line cent computation"),
            ("limits", "one We Owe obligation with the 400 owed items"),
            ("idemp", "createOrder identical replay"),
            ("idemp", "createOrder changed content (qty 1), same key"),
        ],
        "external": "the journey sales/finalization rows (WORK-189 record)",
    },
    "exact credit": {
        "journey": "oracles",
        "local": [
            ("limits", "id:w190-maximal-credit"),
            ("idemp", "finalizeShowAndSell identical replay"),
        ],
        "external": "the $60 time-worked, $400 whole-event and $100/3 cent oracles walked by the journey "
        "(WORK-189 card record) and pinned at the Stage 5 unit gates (test_stage5_split_oracles.py)",
    },
    "reopen": {
        "journey": "finalization",
        "local": [
            ("idemp", "finalizeShowAndSell changed content (cash 1), same key"),
            ("idemp", "reopenShowAndSell after the replays"),
        ],
        "external": "the journey's reopen, correction and re-finalization, retaining both finalization ids "
        "(WORK-189 card record); the limits and race lanes also reopen FINALIZED fixtures through the "
        "authorized reopenShowAndSell (race.json carries its REOPENED row), recorded rather than claimed twice",
    },
    "Council Needs": {
        "journey": "needs",
        "local": [],
        "coverageNote": True,
        "external": "the journey's two RPT-06 figures at 4/8, 4/8 after one Kernel fulfillment and 3/7 "
        "after one external-Council fulfillment, with on-order and custody never subtracted (journey "
        "Council Needs oracle rows, WORK-189 card record)",
    },
    "limits": {
        "local": [
            ("limits", "20th slot accepted"),
            ("limits", "the 21st slot refused; the twenty already on the board unchanged"),
            ("limits", "capacity 101 refused; the slot keeps capacity 100"),
            ("limits", "the 16-product assignment answers all sixteen or none; never a partial batch"),
            (
                "limits",
                "one product over its unassigned stock refuses the whole batch; no partial write of the valid 15",
            ),
            (
                "limits",
                "overlapping assignment above sellable stock returns CONFLICT; physical unchanged; no allocation row",
            ),
            ("limits", "id:w190-reduction-priority-cut"),
            ("limits", "id:w190-width-finalize"),
            ("limits", "id:w190-grow-budget"),
            ("preflight", "an over-90-action plan answers CONFLICT with zero allocation rows written"),
            (
                "preflight",
                "the same key re-answers the same refusal; no marker of a committed write exists — the event version and the allocation rows are unmoved on both sides of the refusal and its replay",
            ),
            (
                "preflight",
                "13-product assignments answer accepted while the event stays finalizable, then the first over-ceiling chunk is refused with rows unchanged; the retry is refused the same way",
            ),
        ],
        "external": None,
    },
}

#: Every mismatch the six walks saw between an oracle and the product, in the order's two classes
#: and no others: a defect stays a defect (with its reproduction state named), and a decision is
#: named as the decision the specification actually makes.
LEDGER: list[dict[str, str]] = [
    {
        "observed": "createShowAndSellSale refuses a line subtotal or a sale total above 100,000,000 cents "
        "('subtotalCents must be at most 100000000', 'totalCents must be at most 100000000') before any write.",
        "classification": "explicit requirements decision",
        "why": "the cent ceilings are pinned input validation (MAX_MONEY_CENTS, the SDL's money contract); "
        "the largest-computed fixture sits under them (617,000 + 382,900 = 999,900 cents). Limits-lane rows "
        "take both the single-line immediate-only shape and the TWO-line mixed immediate+We Owe shape "
        "(60,000,000 + 40,000,000 cents) AT the exact 100,000,000-cent bound, and refuse one item past "
        "on subtotalCents (single line) and on totalCents (two lines each inside the per-line cap) pre-write "
        "with stock, sales, obligations and the event version read back unmoved; the widest 16-product sale "
        "shapes compute to 500,000 cents each and stand ACTIVE into a $10,000 (1,000,000-cent) pool approval.",
    },
    {
        "observed": "finalizeShowAndSell refuses a board whose ACTIVE sale pool exceeds 100,000,000 cents "
        "('wholePoolCents must be at most 100000000') even when every individual sale is legal, while a "
        "$25,000 (2,500,000-cent) mixed-payment event and a $10,000 (1,000,000-cent) width-board pool preview "
        "and finalize normally.",
        "classification": "explicit requirements decision",
        "why": "WORK-555 fixed the earlier implementation defect in which normalize_money_cents delegated "
        "to inventory_models.normalize_quantity and capped aggregate money at MAX_QUANTITY (1,000,000 cents). "
        "Money normalization now enforces MAX_MONEY_CENTS (100,000,000 cents) directly. The limits lane "
        "asserts the server-computed pool refusal at 400,997,900 cents pre-write with the event status and "
        "version unmoved, voids the four probe sales, adds one 99,000,100-cent CHECK sale so approval and "
        "credit are proven at exactly 100,000,000 cents, and leaves the width board approving at $10,000.",
    },
    {
        "observed": "the over-allocation CONFLICT reads '1 Kernels are committed to overlapping events at "
        "<instant>, against 0 sellable' when the overage came from the SAME event's own batch against a "
        "product with zero physical stock; no other event existed.",
        "classification": "implementation defect",
        "why": "message accuracy only: the refusal itself is correct per spec (assignments above unassigned "
        "stock are blocked), but the wording implies another event and sent a lane debug down the wrong path. "
        "Behaviour untouched; reported to the card that owns the rule.",
    },
    {
        "observed": "twice on 2026-12-07 createUnitCampaign answered 'Catalog not found' (NOT_FOUND) for a "
        "USER_CREATED isPublic=false catalog by its own creator; an A/B on 2026-12-08 (same creator, same "
        "16-product private catalog shape, same mutation) answered accepted both times.",
        "classification": "implementation defect",
        "why": "the owner leg of the catalog visibility rule is documented in _require_usable_catalog, so the "
        "observed NOT_FOUND is a defect against the documented rule; it is classified as a defect with its "
        "reproduction state stated (twice observed, not reproduced under A/B, not further resolvable while "
        "the denied table scans stand) rather than parked. The lane fixture catalog uses isPublic=true; the "
        "visibility oracle itself was not moved.",
    },
    {
        "observed": "cancelShowAndSellSignup against a stale row read from myScoutCommitments answers "
        "'The signup changed since you read it. Re-read it and retry' (CONFLICT); for an already-cancelled "
        "place the honest answer is the history refusal ('a cancelled place stays history') the same surface "
        "gives on a fresh read.",
        "classification": "implementation defect",
        "why": "message accuracy only: the refusal is safe — no stale-token write happens — but the "
        "version-conflict wording hides the real state. The crash-path release against ACTIVE rows read the "
        "same way cancels cleanly.",
    },
    {
        "observed": "assignShowAndSellInventory refuses an assignment that would make the event un-finalizable: "
        "'N allocated product(s) and this event's participant set would need X actions to finalize, over the "
        "90 allowed' (measured: 20 products answer inside the ceiling with no participants, 30 answer 124 "
        "actions and are refused).",
        "classification": "explicit requirements decision",
        "why": "the finalization-feasibility preflight (checklist §5.5.6, EVT-M-04-03) enforced where it can "
        "still be prevented. The review's first oracle misread 'excess split into independently atomic "
        "assignments' as 'any excess can be split in'; the corrected oracle — splits land exactly as far as "
        "the event stays finalizable, and the over-ceiling chunk is refused pre-write, marker-free — is what "
        "the preflight lane now asserts (4/4 green).",
    },
    {
        "observed": "redeemUnitInvite's idempotency fingerprint covers the redemption payload (the inviteCode "
        "envelope), not the grant fields: the same key with a different grant identity replays the original "
        "grant instead of answering INVALID_INPUT.",
        "classification": "explicit requirements decision",
        "why": "the key is scoped to the invite itself, so one key cannot grant twice — the shipped rule "
        "measured and pinned by the 6.3.4 lane (idemp.json); the distinction is recorded there rather than "
        "buried.",
    },
]

#: Not mismatches between an oracle and the product, so not ledger entries: constraints of the test
#: environment and boundaries of where the checklist asserts a given behaviour. Recorded, not classified.
OPERATIONAL_NOTES: list[dict[str, str]] = [
    {
        "note": "RETRACTION (round nine): an earlier ledger entry claimed a money-refused sale "
        "CONSUMES its idempotency key. The limits lane's trio (same content under the refused "
        "key answers a refusal again; changed valid content under that key writes; a byte-identical "
        "fresh-key control writes identically) shows the refusal does not block a different request. "
        "No mechanism is claimed: recorded replay versus re-validation of the pre-write guard is "
        "not separable from these probes (the sale resolver scopes its marker by event and checks "
        "the fingerprint separately, unit_operations.py:11532), and the owner's content-as-scope "
        "ruling belongs to invite redemption. The claim sat on two probes that conflated replay "
        "with key consumption; nothing here is left classified as a defect.",
    },
    {
        "note": "the QA sweep identity is denied dynamodb:Scan on kernelworx-{inventory,orders,"
        "order-fulfillments,show-and-sells}-ue1-dev; sweep alone leaves those tables' lane rows 'neither "
        "removed nor proven absent'. Since the review-gate rework every teardown answers them with the "
        "stage-three residue census (one product read per table, taken before teardown), so the sweep's "
        "BLOCKED lines are accepted against a named read, not assumed clean; the named permission remains "
        "the ask on the card.",
    },
    {
        "note": "lane attempts before the outsider-event token fix left orphaned Show & Sell events "
        "(riley's outsider board per non-auth lane run) and three ACTIVE Scout commitments on the "
        "un-scannable show-and-sells table; those partitions are not enumerable without the denied Scan. "
        "The fix (a show-and-sell= sweep token for the outsider event in extra_sweep_tokens, and fixture "
        "windows scheduled past the orphans' hours) stops new residue; the earlier rows are named here as "
        "known residue.",
    },
    {
        "note": "fixture attempts that STOPPED on shipped-contract refusals during the limits-lane "
        "rework left two named boards on the un-scannable show-and-sells table: an ACTIVE w3-shaped "
        "board from the stopped finalize-side attempt (event id starting 6dd95a6c, dataId "
        "w190sec-1209034743-1dd3 era) and the preflight board of w190sec-1209155316-9e48 (its "
        "teardown drew the under-way-cannot-cancel refusal before the close-step fix). Neither id is "
        "enumerable without the denied Scan, so they stay named residue; every later attempt runs "
        "inside the lane's own window and closes through the state-aware close step.",
    },
    {
        "note": "accessibility warnings are gated on the journey's finalization.guidance records: each "
        "approval in the walk counts the rendered role=alert/status warnings, requires an announced live "
        "region whenever any rendered, and pins the guidance panel's aria-live=polite promise; the "
        "Stage 4/5 frontend gates keep asserting the stale/missing/oversize guidance at the component "
        "level (this PR's frontend job). No API lane records browser console warnings.",
    },
]


def _load(evidence: Path, journey_path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for lane in LANE_RECORDS:
        path = evidence / f"{lane}.json"
        if path.is_file():
            records[lane] = json.loads(path.read_text(encoding="utf-8"))
    if journey_path.is_file():
        records["journey"] = json.loads(journey_path.read_text(encoding="utf-8"))
    return records


def _journey_steps(record: dict[str, Any] | None) -> list[str]:
    # Steps are recorded under their leaf names ('oracles.fourBox', 'needs.ladder'); the STEPS
    # contract names the parents, so a step answers its parent as well as its own name.
    names: list[str] = []
    for step in (record or {}).get("steps") or []:
        name = str(step.get("step") or "")
        if name and name not in names:
            names.append(name)
        parent = name.split(".", 1)[0]
        if parent and parent not in names:
            names.append(parent)
    return names


def _passing_scenario_rows(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    # Rows carry a stable rowId when the producer assigned one (the AREAS keys name "id:..." for
    # the rows whose prose has churned under review pressure); the field text stays a fallback
    # key for rows that have never been renamed.
    out: dict[str, dict[str, Any]] = {}
    for row in record["rows"]:
        if row.get("pass") is not True:  # a non-boolean pass is a producer bug, never a pass
            continue
        out[str(row["field"])] = row
        if row.get("rowId"):
            out[f"id:{row['rowId']}"] = row
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.e2e.show_sell_stage6_review")
    parser.add_argument("--evidence", default="test-results/stage6-security")
    parser.add_argument("--journey", default="test-results/stage6-journey/journey.json")
    parser.add_argument("--out", default="test-results/stage6-security/review")
    args = parser.parse_args(argv)

    evidence = Path(args.evidence)
    records = _load(evidence, Path(args.journey))
    missing_lanes = [lane for lane in LANE_RECORDS if lane not in records]

    problems: list[str] = missing_lanes[:]
    journey_accessibility_witness = False  # the accessibility gate answers only to a certified walk witness
    if "journey" not in records:
        problems.append("journey: no WORK-189 journey record (the golden-path/needs/finalization artifact is required)")
    else:
        walk_record = records["journey"]
        walk_steps = _journey_steps(walk_record)
        missing_steps = [step for step in JOURNEY_STEPS if step not in walk_steps]
        if missing_steps:
            problems.append(f"journey: the walk record is missing steps {missing_steps}")
        # disturbed is a dict of diff lists (round-nine law: a truthy container is not a verdict) -
        # the walk disturbed the fixture only when one of the lists actually names a row.
        disturbed = (walk_record.get("canary") or {}).get("disturbed") or {}
        disturbed_rows = {k: v for k, v in disturbed.items() if v} if isinstance(disturbed, dict) else disturbed
        if disturbed_rows:
            problems.append("journey: the walk disturbed the standing fixture")
        walk_failures = [row for row in walk_record.get("cleanupRows") or [] if str(row.get("result")) == "failed"]
        if walk_failures:
            problems.append(f"journey: {len(walk_failures)} teardown row(s) refused a removable row")
        # accessibility is gated on a RENDERED, ANNOUNCED warning, not on the guidance step's
        # presence: the walk must have forced a known finalization warning onto the panel and
        # recorded that every rendered warning sat inside an aria-live region.
        guidance = [st for st in walk_record.get("steps") or [] if str(st.get("step")) == "finalization.guidance"]
        # the walk record nests what the browser answered under "observed" - the phase marker
        # and the warning counts all live there, exactly as the manifest reads them
        forced = [st for st in guidance if str((st.get("observed") or st).get("phase") or "") == "forced-warning"]
        if not forced:
            problems.append(
                "journey: no forced-warning finalization.guidance record - the accessibility area "
                "needs a fixture that renders a known warning and verifies its announcement"
            )
        else:
            probe = forced[0].get("observed") or forced[0]
            rendered = int(probe.get("warningsRendered") or 0)
            announced = int(probe.get("warningsAnnounced") or 0)
            if (
                rendered < 1
                or announced != rendered
                or str(probe.get("issuesAriaLive") or "") != "polite"
                or not probe.get("knownWarningNamed")
            ):
                problems.append(
                    "journey: the forced-warning guidance record does not certify an announced, "
                    f"polite-rendered warning: {probe.get('warningsRendered')}/{probe.get('warningsAnnounced')} "
                    f"announced, aria-live={probe.get('issuesAriaLive')!r}"
                )
            else:
                journey_accessibility_witness = True
    for lane, rec in records.items():
        if lane == "journey":
            continue
        # notRun items are consumed, not ignored: every one must be a gap somebody ruled, with its
        # attribution reported. An unlisted gap - or a gap reported as a pass - stops the review.
        for item in rec.get("notRun") or []:
            if str(item) not in APPROVED_GAPS:
                problems.append(f"{lane}: notRun item nobody has ruled: {str(item)[:90]}")
        for required_field, required_actor in REQUIRED_EVIDENCE.get(lane, ()):
            if not any(
                required_field in str(row.get("field") or "") and str(row.get("actor") or "") == required_actor
                for row in rec["rows"]
            ):
                problems.append(
                    f"{lane}: required wave-4/5 evidence row absent for {required_field!r} as actor {required_actor!r}"
                )
        counts: dict[str, int] = {}
        for row in rec["rows"]:
            acceptance = str(row.get("acceptance") or "")
            for prefix in EXPECTED_ROWS.get(lane, {}):
                if prefix and not acceptance.startswith(prefix):
                    continue
                counts[prefix or "(rows)"] = counts.get(prefix or "(rows)", 0) + 1
        for prefix, minimum in EXPECTED_ROWS.get(lane, {}).items():
            got = counts.get(prefix or "(rows)", 0)
            if got < minimum:
                problems.append(
                    f"{lane}: expected scenario class {prefix!r} at {got} rows, under the minimum {minimum}"
                )
    # Lane health gates the verdict itself: an area-less lane at 0/N, a disturbed canary, or a
    # non-observed cleanup stops the review even when no named area row comes from that lane.
    for lane, rec in records.items():
        if lane == "journey":
            continue  # the walk record is gated on its own shape above, not on lane rows
        failed_rows = [row for row in rec["rows"] if row.get("pass") is not True]
        if failed_rows:
            problems.append(f"{lane}: {len(failed_rows)} row(s) in its record did not pass")
        if not rec.get("cleanup"):
            problems.append(f"{lane}: the record carries no cleanup step at all")
        if rec.get("canaryDisturbed"):
            problems.append(f"{lane}: cleanup disturbed the standing fixture")
        cleanup = rec.get("cleanup") or {}
        if cleanup.get("verdict") not in (None, "observed"):
            problems.append(f"{lane}: cleanup verdict {cleanup.get('verdict')!r}")
        # lane-scoped, post-teardown read-back: the census answers what must close BEFORE the
        # teardown; this answers that nothing of this run still answers AFTER it. A record
        # without it, or with a record still responding, stops the aggregate.
        if cleanup:
            read_back = rec.get("postTeardown") or {}
            # cleared-unverified: every read answered gone, but the guard dies with the Unit and
            # the direct Sweep is blocked, so the record says unverified instead of claiming more
            # Amendment B: an unverified verdict passes only with its enumeration present -
            # the denied-table list and the retained-by-design list. Omission is a failure.
            denied_entries = read_back.get("deniedTables") or []
            if read_back.get("verdict") == "cleared-unverified" and (
                not read_back.get("retainedByDesign")
                or not IAM_DENIED_TABLES <= {str(entry.get("table")) for entry in denied_entries}
                # a table the attempt demonstrably wrote must carry its keys: an inventory
                # naming a written table with no prefixes is not an inventory
                or any(entry.get("written") and not entry.get("keyPrefixes") for entry in denied_entries)
            ):
                problems.append(
                    f"{lane}: cleared-unverified teardown without the Amendment B enumeration "
                    "(deniedTables / retainedByDesign) - a PASS must not hide an unverified teardown"
                )
            if read_back.get("verdict") not in ("cleared", "cleared-unverified"):
                problems.append(
                    f"{lane}: no lane-scoped post-teardown read-back"
                    if not read_back
                    else f"{lane}: post-teardown read-back verdict {read_back.get('verdict')!r}"
                )

    area_results: list[dict[str, Any]] = []
    for area, spec in AREAS.items():
        checks: list[dict[str, Any]] = []
        journey_need = spec.get("journey")
        journey_ok = False
        if journey_need:
            walk_steps = _journey_steps(records.get("journey"))
            if journey_need == "ladder":
                journey_ok = bool(walk_steps) and all(step in walk_steps for step in JOURNEY_STEPS)
            else:
                journey_ok = journey_need in walk_steps
            checks.append({"lane": "journey", "field": journey_need, "answered": journey_ok})
            if not journey_ok:
                problems.append(
                    f"{area}: the journey artifact does not answer it (step {journey_need!r} missing or the record absent)"
                )
        for lane, field in spec["local"]:
            record = records.get(lane)
            row = _passing_scenario_rows(record).get(field) if record else None
            checks.append({"lane": lane, "field": field, "answered": row is not None})
            if row is None:
                problems.append(f"{area}: {lane} row {field!r} is not a passing row in this record set")
        answered_local = any(c["answered"] for c in checks)
        coverage_note = bool(spec.get("coverageNote"))
        area_results.append(
            {
                "area": area,
                "localRows": checks,
                "externalRecord": spec["external"],
                "coverageNote": coverage_note,
                # answered/gated are set per area below. A journey-gated area is answered ONLY
                # by the walk's browser witness - the external note describes the surface but
                # never stands in for that gate, and no lane row answers a browser behaviour.
                # Otherwise: a local passing row answers an area, or the named external record
                # of a sibling card stands for it. Coverage-note areas carry a boundary, not a
                # gate.
                "answered": False,
                "gated": False,
            }
        )
        if spec.get("journeyGated"):
            area_results[-1]["answered"] = journey_accessibility_witness
            area_results[-1]["gated"] = not coverage_note
            if not journey_accessibility_witness:
                problems.append(f"{area}: the journey record carries no certified forced-warning witness")
        else:
            area_results[-1]["answered"] = answered_local or bool(spec["external"])
            area_results[-1]["gated"] = bool(spec["local"]) and not coverage_note
            if area_results[-1]["gated"] and not answered_local and not spec["external"]:
                problems.append(f"{area}: no local passing row and no external record named")

    ruled_gaps = sorted({str(item) for lane, rec in records.items() for item in rec.get("notRun") or []})
    unclassified = [
        entry
        for entry in LEDGER
        if entry.get("classification") not in ("implementation defect", "explicit requirements decision")
    ]
    problems.extend(f"ledger entry outside the order's two classes: {entry['observed'][:60]}" for entry in unclassified)

    review: dict[str, Any] = {
        "review": "stage6/scripted-product-review",
        "laneRecords": {
            lane: {
                "dataId": rec["dataId"],
                "rows": len(rec.get("steps") or rec.get("rows") or []),
                "failed": (
                    len([row for row in walk_record.get("cleanupRows") or [] if str(row.get("result")) == "failed"])
                    if lane == "journey"
                    else sum(1 for r in rec["rows"] if r.get("pass") is not True)
                ),
                # the journey canary's disturbed field is a dict of diff lists - always present,
                # only meaningful when one of the lists names a row (round-nine truthiness law).
                "canaryDisturbed": (
                    any(bool(v) for v in ((rec.get("canary") or {}).get("disturbed") or {}).values())
                    if lane == "journey"
                    else rec.get("canaryDisturbed")
                ),
                "cleanupVerdict": (rec.get("cleanup") or {}).get("verdict"),
                # the post-teardown state travels WITH its limits: a reader of this summary sees
                # the verdict and the enumeration, never a bare PASS over an unverified teardown
                "postTeardown": {
                    "verdict": (rec.get("postTeardown") or {}).get("verdict"),
                    "unverified": (rec.get("postTeardown") or {}).get("unverified") or [],
                    "deniedTables": (rec.get("postTeardown") or {}).get("deniedTables") or [],
                    "retainedByDesign": (rec.get("postTeardown") or {}).get("retainedByDesign") or [],
                },
            }
            for lane, rec in records.items()
        },
        "areas": area_results,
        "ruledGaps": {item: APPROVED_GAPS[item] for item in ruled_gaps if item in APPROVED_GAPS},
        "mismatchLedger": LEDGER,
        "operationalNotes": OPERATIONAL_NOTES,
        "oracleRetunes": [
            "preflight split oracle: corrected to the specification's feasibility rule after measurement "
            "(EVT-M-04-03 / §5.5.6), NOT to defective behaviour — the product refuses exactly what the spec "
            "says must be refused",
            "limits lane catalog fixture uses a public catalog while the private-catalog defect candidate "
            "stays on the ledger classified as an implementation defect; the visibility oracle itself was "
            "not moved",
        ],
        "problems": problems,
        "verdict": "PASS" if not problems else "STOPPED",
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(review, indent=2, default=str), encoding="utf-8")
    lines = ["# Stage 6 scripted product review (§6.4.2)", ""]
    for area in area_results:
        mark = "answered" if area["answered"] else "NOT ANSWERED"
        if area["coverageNote"]:
            mark += " (coverage note, not gated)"
        lines.append(f"## {area['area']} - {mark}")
        for check in area["localRows"]:
            lines.append(
                f"- lane row ({check['lane']}): {check['field']} - {'passing' if check['answered'] else 'MISSING'}"
            )
        if area["externalRecord"]:
            lines.append(f"- external record: {area['externalRecord']}")
        lines.append("")
    lines.append("## Ruled gaps consumed from the records (each with its attribution)")
    for item in ruled_gaps:
        lines.append(f"- {item}")
        lines.append(f"  - {APPROVED_GAPS.get(item, 'NOT RULED')}")
    lines.append("")
    lines.append("## Mismatch ledger (the order's two classes only)")
    for entry in LEDGER:
        lines.append(f"- [{entry['classification']}] {entry['observed']}")
        lines.append(f"  - why: {entry['why']}")
    lines.append("")
    lines.append("## Operational notes (recorded, not classified)")
    for note in OPERATIONAL_NOTES:
        lines.append(f"- {note['note']}")
    lines.append("")
    # Amendment B: the linked artifact itself must show what an unverified teardown left
    # unverified and which rows stand by design - never a bare PASS over either.
    lines.append("## post-teardown state per lane (Amendment B)")
    for lane, meta in review["laneRecords"].items():
        pt = meta.get("postTeardown") or {}
        if not pt.get("verdict"):
            continue
        lines.append(f"- {lane}: {pt['verdict']}")
        for entry in pt.get("unverified") or []:
            lines.append(f"  - unverified: {entry}")
        for table in pt.get("deniedTables") or []:
            prefixes = ", ".join(table.get("keyPrefixes") or []) or table.get("note", "no demonstrated pk shape")
            lines.append(f"  - denied {table.get('table', '<unnamed table>')}: {prefixes}")
        for kept in pt.get("retainedByDesign") or []:
            lines.append(f"  - retained by design: {kept}")
    lines.append("")
    lines.append(f"verdict: {review['verdict']}")
    out.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")

    for lane, meta in review["laneRecords"].items():
        print(
            f"[stage6-review] {lane}: {meta['rows'] - meta['failed']}/{meta['rows']} "
            f"{'steps' if lane == 'journey' else 'rows'} "
            f"(DATA_ID {meta['dataId']}, cleanup {meta['cleanupVerdict']!r}, canary {meta['canaryDisturbed']})"
        )
    for area in area_results:
        state = "answered" if area["answered"] else "NOT ANSWERED"
        if area["coverageNote"]:
            state += " (coverage note)"
        print(f"[stage6-review] area {area['area']}: {state}")
    if problems:
        for problem in problems:
            print(f"[stage6-review] problem: {problem}", file=sys.stderr)
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
