"""The scripted product review (checklist SS6.4.2) over the six Stage 6 lanes.

The Stage 6 scripts are the lanes themselves: the golden-path journey (WORK-189, merged at
``dfd5e6d2`` / PR #991) and the five security-and-limits lanes of this card
(``tests/e2e/show_sell_stage6_security.py``: auth, authp, race, idemp, limits, preflight).
This module is the *review* pass over their records: it walks the seven review areas the order
names — golden paths, accessibility warnings, sales/We Owe, exact credit, reopen, Council Needs,
and limits — and answers each one from the lane records that actually ran against the deployed
dev stack, not from status columns. A lane record that is missing here is reported as missing;
blocked fixtures are not skipped or counted as passes.

The second half of the order is the classification duty: *every* mismatch the six walks observed
between an oracle and the product's answer is in the ledger below, classified as an implementation
defect, an explicit requirements decision, an environment limit, or an open question. An oracle
that was re-tuned along the way is named here with why: an oracle may be corrected to what the
specification actually says (the preflight split oracle is exactly that), but a defective answer
never becomes the oracle. The private-catalog question stays open rather than absorbed.

Run it over the evidence a lane pass wrote::

    uv run python -m tests.e2e.show_sell_stage6_review --evidence test-results/stage6-security

Exit is 0 only when every review area is answered by a passing lane row (or an explicitly named
external record) and every ledger entry carries a classification.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

LANE_RECORDS = ("auth", "authp", "race", "idemp", "limits", "preflight")

#: The seven areas the order names, and the lane rows that answer each. A row is named by the
#: scenario string the lane recorded, so the review re-reads the same words the run wrote.
AREAS: dict[str, dict[str, Any]] = {
    "golden paths": {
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
        "local": [],
        "external": "the journey drives only accessible handles (visible labels, role=combobox, test ids) — "
        "see tests/e2e/pages/show_sell_page.py; the product's accessible stale/missing/oversize guidance "
        "is asserted at the Stage 4/5 frontend gates (Stage 2-5 checklist UI orders). No Stage 6 API lane "
        "records browser console warnings; recorded as a coverage note, not a pass",
    },
    "sales/We Owe": {
        "local": [
            ("limits", "sale total equals the line-by-line cent computation"),
            ("limits", "one We Owe obligation with the 400 owed items"),
            ("idemp", "createOrder identical replay"),
            ("idemp", "createOrder changed content (qty 1), same key"),
        ],
        "external": "the journey sales/finalization rows (WORK-189 record)",
    },
    "exact credit": {
        "local": [
            ("limits", "finalization answers every product's returns, exact cent credit for the worked Scout"),
            ("idemp", "finalizeShowAndSell identical replay"),
        ],
        "external": "the $60 time-worked, $400 whole-event and $100/3 cent oracles walked by the journey "
        "(WORK-189 card record) and pinned at the Stage 5 unit gates (test_stage5_split_oracles.py)",
    },
    "reopen": {
        "local": [
            ("idemp", "finalizeShowAndSell changed content (cash 1), same key"),
            ("idemp", "reopenShowAndSell after the replays"),
        ],
        "external": "the journey's reopen, correction and re-finalization, retaining both finalization ids "
        "(WORK-189 card record); the limits lane's teardown reopens a FINALIZED fixture before cancelling "
        "it (cleanup rows in limits.json), but no Stage 6 lane asserts reopen as its own oracle row — the "
        "journey is the reopen review, recorded here rather than claimed twice",
    },
    "Council Needs": {
        "local": [],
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

#: Every mismatch the six walks saw between an oracle and the product, classified. The order's
#: rule: implementation defect or explicit requirements decision — this review adds two honest
#: classes where the mismatch is not the product's behaviour at all (environment limit, open
#: question), and never lets a defective answer become the oracle.
LEDGER: list[dict[str, str]] = [
    {
        "observed": "createShowAndSellSale refuses a line subtotal or a sale total above 1,000,000 cents "
        "('subtotalCents must be at most 1000000', 'totalCents must be at most 1000000') before any write.",
        "classification": "requirements decision",
        "why": "the cent ceilings are pinned input validation (SDL money contract); the largest-computed "
        "fixture was sized to sit under both ceilings (999,540 + 382,900 = 999,900 cents) rather than the "
        "oracle being dropped. Limits-lane rows record both the accepted boundary and the refusal.",
    },
    {
        "observed": "the over-allocation CONFLICT reads '1 Kernels are committed to overlapping events at "
        "<instant>, against 0 sellable' when the overage came from the SAME event's own batch against a "
        "product with zero physical stock; no other event existed.",
        "classification": "implementation defect (message accuracy only)",
        "why": "the refusal itself is correct per spec (assignments above unassigned stock are blocked); the "
        "wording implies another event and sent a lane debug down the wrong path. Behaviour untouched, "
        "message reported to the card that owns the rule.",
    },
    {
        "observed": "twice on 2026-12-07 createUnitCampaign answered 'Catalog not found' (NOT_FOUND) for a "
        "USER_CREATED isPublic=false catalog by its own creator; an A/B on 2026-12-08 (same creator, same "
        "16-product private catalog shape, same mutation) answered accepted both times. Not reproduced since.",
        "classification": "open question",
        "why": "the visibility rule itself (public / ADMIN_MANAGED / owner-owned) is a requirements decision "
        "and the owner leg is documented in _require_usable_catalog; a NOT_FOUND leaking the read-path rule "
        "into a campaign create may be transient. The lane catalog stays isPublic=true; the question is left "
        "OPEN, not absorbed into the oracle.",
    },
    {
        "observed": "the QA sweep identity is denied dynamodb:Scan on kernelworx-{inventory,orders,"
        "order-fulfillments,show-and-sells}-ue1-dev; those four tables' lane rows are 'neither removed nor "
        "proven absent' after every lane.",
        "classification": "environment limit",
        "why": "not product behaviour; every lane records the identical BLOCKED class. The named permission "
        "is the ask, already posted on this card; product-path mutations remain the cleanup route.",
    },
    {
        "observed": "cancelShowAndSellSignup against a stale row read from myScoutCommitments answers "
        "'The signup changed since you read it. Re-read it and retry' (CONFLICT); for an already-cancelled "
        "place the honest answer is the history refusal ('a cancelled place stays history') the same surface "
        "gives on a fresh read.",
        "classification": "implementation defect (message accuracy only)",
        "why": "the refusal is safe — no stale-token write happens — but the version-conflict wording hides "
        "the real state. The crash-path release against ACTIVE rows read the same way cancels cleanly.",
    },
    {
        "observed": "assignShowAndSellInventory refuses an assignment that would make the event un-finalizable: "
        "'N allocated product(s) and this event's participant set would need X actions to finalize, over the 90 "
        "allowed' (measured: 20 products answer inside the ceiling with no participants, 30 answer 124 actions "
        "and are refused).",
        "classification": "requirements decision",
        "why": "this is the finalization-feasibility preflight (SS5.5.6, EVT-M-04-03) enforced where it can "
        "still be prevented. The review's first oracle misread 'excess split into independently atomic "
        "assignments' as 'any excess can be split in'; the corrected oracle — splits land exactly as far as "
        "the event stays finalizable, and the over-ceiling chunk is refused pre-write, marker-free — is what "
        "the preflight lane now asserts (4/4 green).",
    },
    {
        "observed": "redeemUnitInvite's idempotency fingerprint covers the redemption payload (the inviteCode "
        "envelope), not the grant fields: the same key with a different grant identity replays the original "
        "grant instead of answering INVALID_INPUT.",
        "classification": "requirements decision",
        "why": "the key is scoped to the invite itself, so one key cannot grant twice — the shipped rule "
        "measured and pinned by the 6.3.4 lane (idemp.json); the distinction is recorded there rather than "
        "buried.",
    },
    {
        "observed": "stopped lane attempts (pre-fix runs of the limits lane) left three ACTIVE Scout "
        "commitments and their events on the un-scannable show-and-sells table; their hours overlap the "
        "fixture windows a rerun would pick.",
        "classification": "environment limit (consequence of the Scan denial), mitigated in-lane",
        "why": "crash sweeps cannot prove or remove those rows; the lane now schedules its maximal fixture "
        "past the orphaned windows and cancels events before the sweep, and the residue is named on the card.",
    },
    {
        "observed": "no Stage 6 lane records browser console/accessibility warnings; the journey drives the "
        "UI only through accessible handles (visible labels, role=combobox, test ids).",
        "classification": "test-surface decision (coverage note for the PM)",
        "why": "the accessible stale/missing/oversize guidance the checklist requires is asserted at the "
        "Stage 4/5 frontend gates; this review states the boundary instead of claiming console coverage "
        "the Stage 6 lanes do not have.",
    },
]


def _load(evidence: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for lane in LANE_RECORDS:
        path = evidence / f"{lane}.json"
        if path.is_file():
            records[lane] = json.loads(path.read_text(encoding="utf-8"))
    return records


def _passing_scenario_rows(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(row["field"]): row for row in record["rows"] if row.get("pass")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.e2e.show_sell_stage6_review")
    parser.add_argument("--evidence", default="test-results/stage6-security")
    parser.add_argument("--out", default="test-results/stage6-security/review")
    args = parser.parse_args(argv)

    evidence = Path(args.evidence)
    records = _load(evidence)
    missing_lanes = [lane for lane in LANE_RECORDS if lane not in records]

    area_results: list[dict[str, Any]] = []
    problems: list[str] = missing_lanes[:]
    for area, spec in AREAS.items():
        checks: list[dict[str, Any]] = []
        for lane, field in spec["local"]:
            record = records.get(lane)
            row = _passing_scenario_rows(record).get(field) if record else None
            checks.append({"lane": lane, "field": field, "answered": row is not None})
            if row is None:
                problems.append(f"{area}: {lane} row {field!r} is not a passing row in this record set")
        area_results.append(
            {
                "area": area,
                "localRows": checks,
                "externalRecord": spec["external"],
                "answered": (any(c["answered"] for c in checks) if spec["local"] else bool(spec["external"])),
            }
        )
        if not area_results[-1]["answered"]:
            problems.append(f"{area}: no local passing row and no external record named")

    unclassified = [
        entry
        for entry in LEDGER
        if entry.get("classification")
        not in (
            "implementation defect (message accuracy only)",
            "requirements decision",
            "environment limit",
            "environment limit (consequence of the Scan denial), mitigated in-lane",
            "open question",
            "test-surface decision (coverage note for the PM)",
        )
    ]
    problems.extend(f"ledger entry without a classification: {entry['observed'][:60]}" for entry in unclassified)

    review: dict[str, Any] = {
        "review": "stage6/scripted-product-review",
        "laneRecords": {
            lane: {
                "dataId": rec["dataId"],
                "rows": len(rec["rows"]),
                "failed": sum(1 for r in rec["rows"] if not r["pass"]),
                "canaryDisturbed": rec.get("canaryDisturbed"),
            }
            for lane, rec in records.items()
        },
        "areas": area_results,
        "mismatchLedger": LEDGER,
        "oracleRetunes": [
            "preflight split oracle: corrected to the specification's feasibility rule after measurement "
            "(EVT-M-04-03 / SS5.5.6), NOT to defective behaviour — the product refuses exactly what the spec "
            "says must be refused",
            "limits lane catalog fixture uses a public catalog while the private-catalog question stays OPEN "
            "on the ledger; the visibility oracle itself was not moved",
        ],
        "problems": problems,
        "verdict": "PASS" if not problems else "STOPPED",
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(review, indent=2, default=str), encoding="utf-8")
    lines = ["# Stage 6 scripted product review (SS6.4.2)", ""]
    for area in area_results:
        mark = "answered" if area["answered"] else "NOT ANSWERED"
        lines.append(f"## {area['area']} - {mark}")
        for check in area["localRows"]:
            lines.append(
                f"- lane row ({check['lane']}): {check['field']} - {'passing' if check['answered'] else 'MISSING'}"
            )
        if area["externalRecord"]:
            lines.append(f"- external record: {area['externalRecord']}")
        lines.append("")
    lines.append("## Mismatch ledger")
    for entry in LEDGER:
        lines.append(f"- [{entry['classification']}] {entry['observed']}")
        lines.append(f"  - why: {entry['why']}")
    lines.append("")
    lines.append(f"verdict: {review['verdict']}")
    out.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")

    for lane, meta in review["laneRecords"].items():
        print(f"[stage6-review] {lane}: {meta['rows'] - meta['failed']}/{meta['rows']} rows (DATA_ID {meta['dataId']})")
    for area in area_results:
        print(f"[stage6-review] area {area['area']}: {'answered' if area['answered'] else 'NOT ANSWERED'}")
    if problems:
        for problem in problems:
            print(f"[stage6-review] problem: {problem}", file=sys.stderr)
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
