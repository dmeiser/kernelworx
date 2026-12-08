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

LANE_RECORDS = ("auth", "authp", "race", "idemp", "limits", "preflight")

#: The gaps the lane records enumerate as NOT_RUN, each with the ruling that attributes it. A notRun
#: item outside this list is a gap nobody decided on, which stops the review; a listed one must be
#: reported with its attribution, never averaged away.
APPROVED_GAPS: dict[str, str] = {
    "AUTH-U-03 Global-ADMIN shape (no fixture identity holds a global application ADMIN)": (
        "ruled on the card 2026-12-08: no lane may mint a grant inside the dev pool; owner Dave supplies "
        "an approved account, and one comment restores the row; the matrix is NOT complete while it stands"
    ),
    "race matrix and idempotency retries (leaves 6.3.3/6.3.4)": (
        "answered by race.json/idemp.json on this card when those lanes run; the auth records name it as "
        "their per-lane scope"
    ),
    "wave-4/5 sale/finalization mutations under AUTH-U (their slice state is built by 6.3.3)": (
        "the race lane's R7 finalize-versus-sale rows (race.json) cover the authorized answers; the "
        "dedicated AUTH-U wave slice remains enumerated"
    ),
    "payment-method QR upload trio probes (needs an S3 fixture; same next order as the sale surface)": (
        "deferred: the QR trio needs an S3 fixture the QA persona set does not carry; named next order"
    ),
    "confirmShowAndSellWork AUTH-U-01 authorized answer (needs an ENDED event; built by the 6.3.3 lane)": (
        "answered by the race lane's confirmShowAndSellWork authorized row (race.json)"
    ),
    "the AUTH-P lane runs separately (--lane authp)": "answered by authp.json on this card",
}

#: Minimum scenario rows per lane, by acceptance prefix: an area-less synthetic record at zero rows
#: is exactly what the review must refuse, so the expected scenario classes are gated per lane.
EXPECTED_ROWS: dict[str, dict[str, int]] = {
    "auth": {"AUTH-U": 40, "AUTH-C": 15},
    "authp": {"AUTHP": 20},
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
            ("limits", "finalization answers every product's returns, exact cent credit for the worked Scout"),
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
        "journey": "ladder",
        "local": [],
        "coverageNote": True,
        "external": "the journey drives only accessible handles (visible labels, role=combobox, test ids) — "
        "see tests/e2e/pages/show_sell_page.py; the product's accessible stale/missing/oversize guidance "
        "is asserted at the Stage 4/5 frontend gates (Stage 2-5 checklist UI orders). No Stage 6 API lane "
        "records browser console warnings; recorded as a coverage note, not a pass",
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
            ("limits", "finalization answers every product's returns, exact cent credit for the worked Scout"),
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
            (
                "limits",
                "four boxes, two non-overlapping events holding three each: the earlier approval sells 2, counts the honest return of 1 (no variance), releases the unclaimed box, and the shortfall cuts the LATER event's claim by start-time order - the later allocation row (identified by its event and product) goes allocatedQty 3 -> 2 and remainingQty 3 -> 2, the later event's version moves by one, the campaign balance moves with the release and the reduction, and the approval answers exactly one AUTOMATIC_ALLOCATION_REDUCTION warning naming the product with overageQty 1",
            ),
            (
                "limits",
                "the width board finalizes with BOTH accepted shapes ACTIVE - an event pool of exactly 1,000,000 cents, the pool ceiling taken at the boundary accepts - and exact cent credit to the worked Scout",
            ),
            (
                "limits",
                "past the two accepted shape sales the plan grows one product at a time until the shipped 90-action finalization budget refuses the next addition naming the ceiling; the write count changes only for plans the budget can carry",
            ),
            ("preflight", "an over-90-action plan answers CONFLICT with zero allocation rows written"),
            ("preflight", "the same key re-answers the same refusal; no marker of a committed write exists"),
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
        "observed": "createShowAndSellSale refuses a line subtotal or a sale total above 1,000,000 cents "
        "('subtotalCents must be at most 1000000', 'totalCents must be at most 1000000') before any write.",
        "classification": "explicit requirements decision",
        "why": "the cent ceilings are pinned input validation (the SDL's money contract); the largest-computed "
        "fixture was sized to sit under all of them (617,000 + 382,900 = 999,900 cents) rather than the oracle "
        "being dropped. Limits-lane rows record both the accepted boundary and the refusal, and the widest "
        "16-product sale shapes that compute to exactly 500,000 cents each and stand ACTIVE into an approval "
        "whose pool is exactly the 1,000,000-cent bound.",
    },
    {
        "observed": "finalizeShowAndSell refuses a board whose ACTIVE sale pool exceeds 1,000,000 cents "
        "('wholePoolCents must be at most 1000000') even when every individual sale is legal; the bound is the "
        "quantity-normalizer ceiling (inventory_models.MAX_QUANTITY), not a money-specific one - the SDL's own "
        "MoneyCents contract caps cent fields at 100,000,000.",
        "classification": "implementation defect",
        "why": "recorded as a defect against the current contract, per the Maintainer's ruling on the previous "
        "round: no owner or specification decision supports a 1,000,000-cent pool bound (the specification's "
        "§limits list does not enumerate it and the SDL's money type allows 100x that), and it is reached "
        "through the quantity normalizer rather than a deliberate money bound. The lane's oracle was not "
        "widened: the maximal fixture approves inside it (999,900-cent ACTIVE pool), the width board takes the "
        "bound exactly (1,000,000, both shape sales ACTIVE) and is accepted, and the refusal past it is asserted "
        "pre-write with the event status and version read back unmoved; recovery is the product's own "
        "voidShowAndSellSale. Reported to the card that owns the finalization money contract.",
    },
    {
        "observed": "a createShowAndSellSale refused by the money ceiling still CONSUMES its idempotency "
        "key: the same key afterwards with valid, changed content answers INVALID_INPUT (changed content) "
        "instead of writing, while the over-90 assignment refusal the preflight lane proves leaves the key "
        "free (a corrected retry under the same key writes).",
        "classification": "implementation defect",
        "why": "the §3.1 key contract ('reusing a key with different normalized content returns INVALID_INPUT') "
        "presupposes a completed attempt; a plan refused pre-write by input validation has written nothing, so "
        "burning the key on it makes the honest retry path unusable for the exact caller the idempotency "
        "contract exists to protect. The claim now carries its CONTROL, per the Maintainer's finding: the same "
        "valid content writes under a FRESH key (so the refusal is the content's, not the key's), the reused "
        "key answers INVALID_INPUT with its exact message recorded on the row, and the assignment resolver's "
        "marker-free refusal - replayed at the preflight lane with version and rows unmoved - shows the shipped "
        "intent. Observed shape, not a moved oracle; reported to the card that owns the sale idempotency rule; "
        "no product code changed here.",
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
        "note": "no Stage 6 lane records browser console/accessibility warnings: the journey drives the UI "
        "only through accessible handles (visible labels, role=combobox, test ids), and the checklist's "
        "accessible stale/missing/oversize guidance is asserted at the Stage 4/5 frontend gates. That "
        "boundary is a coverage note, not a Stage 6 pass.",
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
    return [str(step.get("step") or "") for step in (record or {}).get("steps") or []]


def _passing_scenario_rows(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(row["field"]): row for row in record["rows"] if row.get("pass")}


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
    if "journey" not in records:
        problems.append("journey: no WORK-189 journey record (the golden-path/needs/finalization artifact is required)")
    else:
        walk_record = records["journey"]
        walk_steps = _journey_steps(walk_record)
        missing_steps = [step for step in JOURNEY_STEPS if step not in walk_steps]
        if missing_steps:
            problems.append(f"journey: the walk record is missing steps {missing_steps}")
        if (walk_record.get("canary") or {}).get("disturbed"):
            problems.append("journey: the walk disturbed the standing fixture")
        walk_failures = [row for row in walk_record.get("cleanupRows") or [] if str(row.get("result")) == "failed"]
        if walk_failures:
            problems.append(f"journey: {len(walk_failures)} teardown row(s) refused a removable row")
    for lane, rec in records.items():
        if lane == "journey":
            continue
        # notRun items are consumed, not ignored: every one must be a gap somebody ruled, with its
        # attribution reported. An unlisted gap - or a gap reported as a pass - stops the review.
        for item in rec.get("notRun") or []:
            if str(item) not in APPROVED_GAPS:
                problems.append(f"{lane}: notRun item nobody has ruled: {str(item)[:90]}")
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
        failed_rows = [row for row in rec["rows"] if not row.get("pass")]
        if failed_rows:
            problems.append(f"{lane}: {len(failed_rows)} row(s) in its record did not pass")
        if not rec.get("cleanup"):
            problems.append(f"{lane}: the record carries no cleanup step at all")
        if rec.get("canaryDisturbed"):
            problems.append(f"{lane}: cleanup disturbed the standing fixture")
        cleanup = rec.get("cleanup") or {}
        if cleanup.get("verdict") not in (None, "observed"):
            problems.append(f"{lane}: cleanup verdict {cleanup.get('verdict')!r}")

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
                # an area counts as answered when a local passing row answers it or the named external
                # record of a sibling card stands for it; coverage-note areas carry a boundary, not a gate.
                "answered": answered_local or bool(spec["external"]),
                "gated": bool(spec["local"]) and not coverage_note,
            }
        )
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
                "rows": len(rec.get("steps") or rec["rows"]),
                "failed": (
                    len([row for row in walk_record.get("cleanupRows") or [] if str(row.get("result")) == "failed"])
                    if lane == "journey"
                    else sum(1 for r in rec["rows"] if not r.get("pass"))
                ),
                "canaryDisturbed": (
                    bool((rec.get("canary") or {}).get("disturbed"))
                    if lane == "journey"
                    else rec.get("canaryDisturbed")
                ),
                "cleanupVerdict": (rec.get("cleanup") or {}).get("verdict"),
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
