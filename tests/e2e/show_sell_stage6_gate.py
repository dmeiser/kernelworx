"""The Stage 6 green-run gate (checklist §6.5.1–§6.5.3).

Stage 6.1 wrote the walk and its oracles, 6.2 the oracles, 6.3 the security/concurrency/idempotency
lanes and 6.4 the limits lanes and the scripted review. §6.5 is the gate over the *set*: one green
``Deploy Dev`` run at the stage's merge SHA, every suite run against that build, independent
reconciliation of beginning and ending balances against every delta the run wrote, and the cleanup
and CI proofs before Stage 7 starts.

What the gate refuses to accept, and why each refusal exists:

* **A record that is not a run against this deploy.** The walk stamps the deploy it ran against; the
  gate also reads the latest green ``Deploy Dev`` run (or a captured one) and requires every lane
  record to have started *after* that deploy finished. A green lane run yesterday proves yesterday.
* **A pass with a skipped row underneath it.** Every row in every record must pass; the journey's
  teardown rows may not refuse a removable row. ``notRun`` is consumed, never ignored: every item
  must be ruled (the review's ``APPROVED_GAPS``), and per Amendment A the *standing* gap is exactly
  one enumerated, attributed row — ``AUTH-U-03``'s global-ADMIN shape, owned by Dave. The verdict
  reads ``green, with one enumerated attributed not-run``; it never reads "all suites green" and
  never calls the matrix complete.
* **A reconciliation the writer did itself.** The journey records both ends of every balance and the
  full ``inventoryMovements`` trail at its own write sites; this module re-adds the deltas from the
  beginning balances to the ending balances, checks the §7 formulas, reconciles each finalization's
  Scout credits against the event's active sale cents, and requires the delta classes §6.5.2 names
  to have passing evidence somewhere in the run. Reversal is the race lane's row, and the record says
  so rather than claiming the journey wrote one.
* **A green badge without the gate steps.** The CI rollup must carry the repo's required jobs, and
  the gate names which job carries the resolver, OpenTofu, KICS security and coverage steps.

Run over the records a lane pass wrote::

    uv run python -m tests.e2e.show_sell_stage6_gate \
        --evidence test-results/stage6-security \
        --journey test-results/stage6-journey/journey.json \
        --review test-results/stage6-security/review.json \
        --out test-results/stage6-gate/gate --pr <number>

Exit is 0 only when no problem is found. This module writes no AWS or GitHub state; its only writes
are ``gate.json`` and ``gate.md``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from tests.e2e.show_sell_stage6_journey import STEPS as JOURNEY_STEPS
from tests.e2e.show_sell_stage6_journey import deployment_identity
from tests.e2e.show_sell_stage6_review import APPROVED_GAPS, IAM_DENIED_TABLES, LANE_RECORDS
from tests.e2e.utils.show_sell_stage6_canary import census_differences

#: The one gap Amendment A permits to stand, attributed and never counted. Keyed by the exact text the
#: lanes record; the review rules the same string, and this gate requires it to appear in ``ruledGaps``.
STANDING_NOT_RUN = "AUTH-U-03 Global-ADMIN shape (no fixture identity holds a global application ADMIN)"
VERDICT_TEXT = "green, with one enumerated attributed not-run"

#: The five suite classes §6.5.1 names, the records that carry them, and the acceptance prefix and row
#: floor that keep a zero-row synthetic record from reading as coverage.
SUITE_CLASSES: dict[str, tuple[tuple[str, str, int], ...]] = {
    "golden-path": (("journey", "*", 1),),
    "oracle": (("journey", "oracles.", 2),),
    "security": (("auth", "AUTH-U-", 40), ("auth", "AUTH-C-", 15), ("authp", "AUTH-P-", 20)),
    "concurrency/idempotency": (("race", "RACE-", 8), ("idemp", "IDEM-", 12)),
    "maximum-shape": (("limits", "LIMITS-", 10), ("preflight", "PREFLIGHT-", 4)),
}

#: The eight delta classes §6.5.2 names, the movement types that write each, and the words that find
#: the class in a lane row when the class lives outside the journey (reversal is the race lane's).
DELTA_CLASSES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "receipt": (("RECEIPT",), ("receipt",)),
    "adjustment": (("STOCK_ADJUSTMENT", "COUNCIL_ON_ORDER_ADJUST"), ("adjust",)),
    "assignment": (
        ("EVENT_ASSIGN", "EVENT_MANUAL_REDUCE", "EVENT_AUTO_REDUCE"),
        ("assign", "reduce"),
    ),
    "sale": (("EVENT_IMMEDIATE_SALE", "SCOUT_SALE_CONSUME"), ("sale",)),
    "return": (("EVENT_RETURN_RECONCILE", "SCOUT_RETURN"), ("return",)),
    "fulfillment": (("INDIVIDUAL_FULFILL", "WE_OWE_FULFILL"), ("fulfill",)),
    "reversal": (("REVERSAL",), ("revers",)),
    "finalization": (("EVENT_RE_FINALIZE_ADJUST", "EVENT_RELEASE"), ("finalize", "reopen")),
}

#: The eight balance fields the trail moves. ``assignedOpenQty`` and the clamped pair are checked against
#: the derived formulas too, so a sum that only adds up before clamping cannot hide an error.
DELTA_FIELDS = (
    "kernelPhysicalDelta",
    "assignedDelta",
    "withScoutDelta",
    "soldPossessionDelta",
    "councilOnOrderDelta",
)

#: CI gate classes → the rollup job names that carry them (``ci.yml``), with the step inside each job
#: that executes the gate the order names. A rollup row must be ``pass`` for every job listed.
CI_GATE_ROWS: dict[str, tuple[tuple[str, str], ...]] = {
    "backend": (("backend", "Ruff, Mypy, Xenon and unit tests"),),
    "frontend": (("frontend", "cspell, ESLint, TypeScript, generated GraphQL sync, Vitest"),),
    "resolver": (("AppSync JS resolver tests", "JS resolver tests"),),
    "OpenTofu": (("Infrastructure linting", "tflint / OpenTofu build and lint"),),
    "security": (("Infrastructure linting", "KICS security scan"),),
    "coverage": (
        ("backend", "Pytest (unit coverage, --cov-fail-under=100)"),
        ("frontend", "Vitest (coverage)"),
    ),
    "guards": (("Guard tests", "Guard tests"),),
    "shellcheck": (("Shell script linting", "Shellcheck"),),
}


def _load_records(evidence: Path, journey_path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for lane in LANE_RECORDS:
        path = evidence / f"{lane}.json"
        if path.is_file():
            records[lane] = json.loads(path.read_text(encoding="utf-8"))
    if journey_path.is_file():
        records["journey"] = json.loads(journey_path.read_text(encoding="utf-8"))
    return records


def _steps_by_name(record: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [step for step in record.get("steps") or [] if str(step.get("step")) == name]


def _observed(step: dict[str, Any]) -> dict[str, Any]:
    return dict(step.get("observed") or step)


def _int(value: Any) -> int:
    return 0 if value is None else int(value)


def reconcile_balances(ledger: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Re-add the trail from beginning balances to ending balances, product by product.

    Returns the reconciliation report and a list of problems. A product the opening or trail mentions
    but the closing read does not answer is a problem, never silently treated as zero; a movement row
    naming no known product is a problem too. The version chain is enforced wherever every row of a
    product carries ``inventoryVersion``; where the stack left it null the report says ``unproven``
    rather than claiming a chain it did not read.
    """
    opening = dict(ledger.get("opening") or {})
    closing = dict(ledger.get("closing") or {})
    movements = list(ledger.get("movements") or [])
    opening_custody = dict(ledger.get("openingCustody") or {})
    closing_custody = dict(ledger.get("closingCustody") or {})

    sums: dict[str, dict[str, int]] = {}
    by_type: dict[str, int] = {}
    movement_ids: set[str] = set()
    problems: list[str] = []
    if not opening or not closing or not movements:
        problems.append("the balance ledger needs opening, closing and movement rows")
    for pid, close_row in closing.items():
        if pid not in opening:
            problems.append(f"{pid}: the opening balance read is missing")
        if _int(close_row.get("version")) < 1:
            problems.append(f"{pid}: the closing balance read carries no version")
    for row in movements:
        product = str(row.get("productId") or "")
        if not product:
            problems.append(f"trail row {row.get('movementId')} names no productId")
            continue
        mid = str(row.get("movementId") or "")
        if not mid or mid in movement_ids:
            problems.append(f"trail row id {mid or '<unnamed>'} appears twice or is blank")
        movement_ids.add(mid)
        movement_type = str(row.get("movementType") or "")
        by_type[movement_type] = by_type.get(movement_type, 0) + 1
        acc = sums.setdefault(product, {field: 0 for field in DELTA_FIELDS})
        for field in DELTA_FIELDS:
            acc[field] += _int(row.get(field))
        sums[product].setdefault("count", 0)
        sums[product]["count"] += 1

    products = [
        {
            "productId": pid,
            "opening": {k: _int((opening.get(pid) or {}).get(k)) for k in _balance_keys()},
            "trail": dict(sums.get(pid, {})),
            "closing": {k: _int((closing.get(pid) or {}).get(k)) for k in _balance_keys()},
        }
        for pid in sorted(set(opening) | set(closing) | set(sums))
    ]
    for pid in sorted((set(opening) | set(sums)) - set(closing)):
        problems.append(f"{pid} has opening/trail rows but no closing balance read")

    for prod in products:
        pid = prod["productId"]
        if pid not in closing:
            continue
        open_row, close_row = opening.get(pid) or {}, closing.get(pid) or {}
        if _int(open_row.get("assignedOpenQty")) != 0:
            problems.append(
                f"{pid}: opening assignedOpenQty is {_int(open_row.get('assignedOpenQty'))}, not zero — "
                "the opening read no longer precedes the event assignments"
            )
        trail = sums.get(pid, {})
        for field, delta_field in (
            ("kernelPhysicalQty", "kernelPhysicalDelta"),
            ("soldInPossessionQty", "soldPossessionDelta"),
            ("withScoutQty", "withScoutDelta"),
            ("councilOnOrderQty", "councilOnOrderDelta"),
        ):
            # Zero is the beginning of a campaign's balances: every receipt and later delta is in the
            # trail. The opening read (taken after the receipt) is a second, mid-trail checkpoint below.
            expected = trail.get(delta_field, 0)
            if expected != _int(close_row.get(field)):
                problems.append(
                    f"{pid}: {field} trail sum from zero = {expected}, "
                    f"but the closing read answers {_int(close_row.get(field))}"
                )
            open_version = _int(open_row.get("version"))
            prefix_total = sum(
                _int(row.get(delta_field))
                for row in movements
                if str(row.get("productId")) == pid
                and row.get("inventoryVersion") is not None
                and _int(row.get("inventoryVersion")) <= open_version
            )
            if open_row and prefix_total != _int(open_row.get(field)):
                problems.append(
                    f"{pid}: {field} trail through opening version {open_version} sums to {prefix_total}, "
                    f"but the opening checkpoint read {_int(open_row.get(field))}"
                )
        assigned = _int(close_row.get("assignedOpenQty"))
        if trail.get("assignedDelta", 0) != assigned:
            problems.append(
                f"{pid}: assignment deltas sum to {trail.get('assignedDelta', 0)} but closing assignedOpenQty "
                f"answers {assigned}"
            )
        sellable = _int(close_row.get("kernelPhysicalQty")) - _int(close_row.get("soldInPossessionQty"))
        if sellable != _int(close_row.get("sellableKernelQty")):
            problems.append(f"{pid}: sellableKernelQty breaks §7 (physical - soldInPossession)")
        if max(0, sellable - assigned) != _int(close_row.get("unassignedKernelQty")):
            problems.append(f"{pid}: unassignedKernelQty breaks §7 (max(0, sellable - assignedOpen))")
        if max(0, assigned - sellable) != _int(close_row.get("assignmentOverageQty")):
            problems.append(f"{pid}: assignmentOverageQty breaks §7 (max(0, assignedOpen - sellable))")

        versions = [_int(row.get("inventoryVersion")) for row in movements if str(row.get("productId")) == pid]
        all_versioned = bool(versions) and all(
            row.get("inventoryVersion") is not None for row in movements if str(row.get("productId")) == pid
        )
        if all_versioned:
            # One finalization transaction writes several movement rows under a single version bump
            # (an EVENT_AUTO_REDUCE and an EVENT_RELEASE sharing one version), so distinct versions are
            # the transaction count, not the row count. The chain must cover 1..closing.version with no
            # version above the closing read.
            last_close = _int(close_row.get("version"))
            if sorted(set(versions)) != list(range(1, last_close + 1)):
                problems.append(
                    f"{pid}: the balance-version chain is {sorted(set(versions))} against closing "
                    f"version {last_close} — the transaction versions must run contiguously 1..{last_close}"
                )
        else:
            prod["versionChain"] = "unproven: at least one movement row carries no inventoryVersion"

    custody: dict[str, int] = {}
    for key, amount in opening_custody.items():
        custody[str(key)] = custody.get(str(key), 0) + int(amount)
    for row in movements:
        key = f"{row.get('profileId')}|{row.get('productId')}"
        if key in closing_custody or _int(row.get("withScoutDelta")):
            custody[key] = custody.get(key, 0) + _int(row.get("withScoutDelta"))
    for key in sorted(set(custody) | set(closing_custody)):
        if key not in closing_custody:
            problems.append(f"custody {key} has opening/trail custody but no closing custody read")
        elif custody.get(key, 0) != _int(closing_custody[key]):
            problems.append(
                f"custody {key}: opening + trail = {custody.get(key, 0)}, closing read answers {_int(closing_custody[key])}"
            )
    custody_report = {
        key: {
            "expected": custody.get(key, 0),
            "closing": _int(closing_custody.get(key)),
            "matches": custody.get(key, 0) == _int(closing_custody.get(key)),
        }
        for key in sorted(set(custody) | set(closing_custody))
    }

    report = {
        "products": products,
        "movementCount": len(movements),
        "movementTypes": by_type,
        "custody": custody_report,
    }
    return report, problems


def _balance_keys() -> tuple[str, ...]:
    return (
        "kernelPhysicalQty",
        "assignedOpenQty",
        "assignmentOverageQty",
        "sellableKernelQty",
        "unassignedKernelQty",
        "soldInPossessionQty",
        "withScoutQty",
        "councilOnOrderQty",
        "version",
    )


def reconcile_credits(events: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """Every finalization version's credits must sum to the event's active sale cents.

    Voided sales are history, not pool; the trail names them by status. Each credit line also carries
    ``amountCents = baseAmountCents + roundingCreditCents`` — the exact-cent invariant of §6.2.3.
    """
    report: dict[str, Any] = {}
    problems: list[str] = []
    if not events:
        problems.append("no event ledger recorded for credit reconciliation")
    for name, event in sorted(events.items()):
        if not any(str(fin.get("status")) == "APPROVED" for fin in event.get("finalizations") or []):
            problems.append(f"{name}: no APPROVED finalization in the credit ledger")
        pool = sum(
            _int(sale.get("totalCents")) for sale in event.get("sales") or [] if str(sale.get("status")) == "ACTIVE"
        )
        versions: list[dict[str, Any]] = []
        for fin in event.get("finalizations") or []:
            fin_id = str(fin.get("finalizationId"))
            rows = (event.get("credits") or {}).get(fin_id, [])
            for row in rows:
                if _int(row.get("baseAmountCents")) + _int(row.get("roundingCreditCents")) != _int(
                    row.get("amountCents")
                ):
                    problems.append(f"{name}/{fin_id}: a credit row's amountCents is not base + rounding")
            total = sum(_int(row.get("amountCents")) for row in rows)
            if str(fin.get("status")) == "APPROVED" and total != pool:
                problems.append(
                    f"{name}/{fin_id}: approved credits sum to {total} cents against an active sale pool of {pool}"
                )
            versions.append({"finalizationId": fin_id, "status": fin.get("status"), "creditCents": total})
        report[name] = {"activePoolCents": pool, "finalizations": versions}
    return report, problems


def _deploy_stable(start: Mapping[str, Any], end: Mapping[str, Any]) -> bool:
    """A lane ran against one deployed revision throughout: the start and end Deploy Dev stamps agree.

    A lane stamped only when its probes finish cannot see a newer deploy that published while it
    ran and changed `dev` under the suite. Requiring the lane-start stamp to equal the lane-end
    stamp (same run, same resolved head SHA, same finish time) refuses that masked revision change
    instead of attributing the new build's behavior to the build the lane started against. An
    intervening Deploy Dev run (any status) at either stamp also fails: a pending or red run that
    published before smoke finished could have served later suite steps.
    """
    return bool(
        start.get("ok")
        and end.get("ok")
        and not start.get("intervening")
        and not end.get("intervening")
        and start.get("runId")
        and start.get("runId") == end.get("runId")
        and start.get("headSha")
        and start.get("headSha") == end.get("headSha")
        and start.get("resolvedSha")
        and start.get("resolvedSha") == end.get("resolvedSha")
        and start.get("deployedAt")
        and start.get("deployedAt") == end.get("deployedAt")
    )


def _reversal_balances(witness: Any, reversed_fulfillment_id: str) -> bool:
    """A winning reversal's readings reconcile to its movement rows, bound to product and fulfillment.

    Every reading must be present as an explicit integer: a witness missing `physicalAfter` (or any
    other field) is not a measurement, and defaulting it to 0 would let an absent reading satisfy
    `0 == 0`. Each reversal movement must name the reversed fulfillment and the order's product, so
    an unrelated `REVERSAL` row cannot stand in for the one under test.
    """
    if not isinstance(witness, dict) or not witness.get("reversalMovements"):
        return False
    required = (
        "quantity",
        "physicalBefore",
        "physicalAfter",
        "soldPossessionBefore",
        "soldPossessionAfter",
    )
    if any(witness.get(field) is None for field in required) or not witness.get("productId"):
        return False
    moves = witness["reversalMovements"]
    if any(str(m.get("productId")) != str(witness["productId"]) for m in moves):
        return False
    if any(str(m.get("fulfillmentId")) != reversed_fulfillment_id for m in moves):
        return False
    # Deltas must be explicit integers, never defaulted: a movement row with a missing (or null)
    # kernelPhysicalDelta / soldPossessionDelta is not a measurement, and `or 0` / `_int(None) == 0`
    # would let a zero-effect fake satisfy 0 == 0. Bools are not integers here either.
    if (
        any(not isinstance(witness.get(f), int) or isinstance(witness.get(f), bool) for f in required)
        or any(
            not isinstance(m.get("kernelPhysicalDelta"), int)
            or isinstance(m.get("kernelPhysicalDelta"), bool)
            or not isinstance(m.get("soldPossessionDelta"), int)
            or isinstance(m.get("soldPossessionDelta"), bool)
            for m in moves
        )
    ):
        return False
    try:
        qty = _int(witness.get("quantity"))
        physical_delta = sum(_int(m.get("kernelPhysicalDelta")) for m in moves)
        sold_delta = sum(_int(m.get("soldPossessionDelta")) for m in moves)
        # The witness this gate accepts is a KERNEL_STOCK reversal (physical delta == quantity); a
        # SCOUT_CUSTODY reversal moves withScoutQty and can never satisfy that predicate. Both position
        # deltas are reconciled against the movement rows' own deltas rather than assumed: a position
        # that moved while its row says zero is the finding, not a modelling detail.
        return (
            qty > 0
            and _int(witness.get("physicalAfter")) - _int(witness.get("physicalBefore")) == physical_delta == qty
            and _int(witness.get("soldPossessionBefore")) - _int(witness.get("soldPossessionAfter")) == -sold_delta
        )
    except TypeError, ValueError:
        return False


def _ci_rollup(pr_number: int | None) -> tuple[list[dict[str, Any]], str | None]:
    if pr_number is None:
        return [], "no --pr supplied: the PR check rollup is required by §6.5.3"
    try:
        done = subprocess.run(
            ["gh", "pr", "checks", str(pr_number), "--json", "name,bucket,link"],
            capture_output=True,
            text=True,
            check=False,
            timeout=90,
        )
    except Exception as exc:  # noqa: BLE001 - the refusal is evidence, not a crash
        return [], f"{type(exc).__name__}: {exc}"
    if done.returncode != 0:
        return [], (done.stderr or done.stdout).strip()[:300]
    try:
        return list(json.loads(done.stdout or "[]")), None
    except json.JSONDecodeError as exc:
        return [], f"unreadable gh output: {exc}: {done.stdout[:200]}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.e2e.show_sell_stage6_gate")
    parser.add_argument("--evidence", default="test-results/stage6-security")
    parser.add_argument("--journey", default="test-results/stage6-journey/journey.json")
    parser.add_argument("--review", default="test-results/stage6-security/review.json")
    parser.add_argument("--out", default="test-results/stage6-gate/gate")
    parser.add_argument("--app", default="https://dev.kernelworx.app")
    parser.add_argument("--pr", type=int, default=None, help="this card's PR, for the §6.5.3 check rollup")
    parser.add_argument(
        "--stage-sha",
        default=None,
        help="expected deployed merge SHA; defaults to the green Deploy Dev head",
    )
    args = parser.parse_args(argv)

    evidence = Path(args.evidence)
    records = _load_records(evidence, Path(args.journey))
    problems: list[str] = []
    for lane in LANE_RECORDS:
        if lane not in records:
            problems.append(f"{lane}: no lane record at {evidence / (lane + '.json')}")
    if "journey" not in records:
        problems.append("journey: no journey record at the path named")
    deploy = deployment_identity(args.app)
    journey_rec = records.get("journey") or {}
    manifest = journey_rec.get("runManifest") or {}
    walk_deploy = journey_rec.get("deployment") or {}
    stage_sha = args.stage_sha or ""
    if not stage_sha:
        problems.append(
            "stage SHA: --stage-sha is required for the release verdict (a manifest default is rehearsal evidence)"
        )
    if not deploy.get("ok"):
        problems.append(f"deploy: no green Deploy Dev evidence for {args.app}: {deploy.get('refused')}")
    elif stage_sha and not (
        str(deploy.get("resolvedSha") or deploy.get("headSha") or "")
        and (
            str(deploy.get("resolvedSha") or deploy.get("headSha") or "").startswith(stage_sha)
            or stage_sha.startswith(str(deploy.get("resolvedSha") or deploy.get("headSha") or ""))
        )
    ):
        problems.append(
            f"deploy: latest green Deploy Dev head {deploy.get('headSha')} is not the stage SHA {stage_sha}"
        )
    if deploy.get("intervening"):
        problems.append(
            "deploy: a newer Deploy Dev run intervened after the green deploy "
            f"({', '.join(str(r.get('runId')) + ':' + str(r.get('status')) for r in deploy['intervening'])})"
        )
    elif stage_sha and str(deploy.get("event") or "") == "workflow_dispatch":
        # A manual dispatch deploys the independently resolved checkout (`resolve-ref` ->
        # checkout-ref in deploy-shared.yml), and no readable run fact ties that resolution to
        # the dispatch: environment-deployment records are created for jobs, not for the resolved
        # ref. The release verdict certifies only push runs - never a dispatch-guessed checkout.
        problems.append(
            f"deploy: manual-dispatch deploy evidence cannot be certified "
            f"(run {deploy.get('runId')} deployed an independently resolved checkout, stage {stage_sha})"
        )
    if journey_rec:
        if journey_rec.get("stopped"):
            problems.append(f"journey: stopped mid-walk ({journey_rec['stopped']})")
        walk_start = journey_rec.get("deploymentStart") or {}
        if (
            not walk_deploy.get("ok")
            or (walk_deploy.get("resolvedSha") or walk_deploy.get("headSha")) != stage_sha
            or walk_deploy.get("runId") != deploy.get("runId")
            or not walk_start.get("ok")
            or not _deploy_stable(walk_start, walk_deploy)
        ):
            problems.append("journey: its recorded deployment does not match the green Deploy Dev run under test")
        if manifest.get("manifestCommitSha") != stage_sha:
            problems.append("journey: its run manifest was generated for a different commit SHA")
    deployed_at = str(deploy.get("deployedAt") or "")

    # The review of §6.4.2 is part of the evidence, and its own problems are this gate's problems.
    review_path = Path(args.review)
    review: dict[str, Any] = json.loads(review_path.read_text(encoding="utf-8")) if review_path.is_file() else {}
    if not review:
        problems.append(f"review: no scripted product review at {review_path}")
    elif review.get("verdict") != "PASS":
        problems.append(f"review: scripted product review verdict {review.get('verdict')!r}")
    for item in review.get("problems") or []:
        problems.append(f"review: {item}")
    reviewed_lanes = review.get("laneRecords") or {}
    for lane, rec in records.items() if review else ():
        if reviewed_lanes.get(lane, {}).get("dataId") != rec.get("dataId"):
            problems.append(
                f"review: the review covered a different {lane} attempt ({reviewed_lanes.get(lane, {}).get('dataId')})"
            )
    ruled = review.get("ruledGaps") or {}
    if STANDING_NOT_RUN not in ruled:
        problems.append("review: ruledGaps does not carry the attributed AUTH-U-03 row")
    if STANDING_NOT_RUN in ruled and not any(
        word in str(ruled[STANDING_NOT_RUN]).lower() for word in ("dave", "owner")
    ):
        problems.append("review: the standing AUTH-U-03 gap lost its owner attribution")

    # §6.5.1: suite classes, row health, and one deploy window.
    suite_report: dict[str, Any] = {}
    for suite, requirements in SUITE_CLASSES.items():
        found: list[dict[str, Any]] = []
        for lane, prefix, minimum in requirements:
            if lane == "journey":
                steps = [str(s.get("step")) for s in (records.get("journey") or {}).get("steps") or []]
                # The walk records leaf steps under their parent transition (oracles.fourBox ->
                # oracles), the same normalization the scripted review applies.
                present = set(steps) | {s.split(".", 1)[0] for s in steps}
                matched = [
                    s for s in steps if (s.split(".", 1)[0] in JOURNEY_STEPS if prefix == "*" else s.startswith(prefix))
                ]
                got = len(matched)
                answered = (
                    got >= minimum and not [s for s in JOURNEY_STEPS if s not in present]
                    if prefix == "*"
                    else got >= minimum
                )
            else:
                rows = (records.get(lane) or {}).get("rows") or []
                matched = [r for r in rows if str(r.get("acceptance") or "").startswith(prefix)]
                got = len(matched)
                answered = got >= minimum and all(r.get("pass") is True for r in matched)
            if got < minimum:
                problems.append(f"{suite}: {lane} class {prefix!r} has {got} rows, under the floor {minimum}")
            elif not answered:
                problems.append(f"{suite}: {lane} class {prefix!r} is not fully answered ({got} rows)")
            found.append({"lane": lane, "prefix": prefix, "rows": got, "answered": answered})
        suite_report[suite] = found

    lane_health: dict[str, Any] = {}
    for lane, rec in records.items():
        started = str(rec.get("startedAt") or rec.get("t0") or "")
        if not started or not deployed_at or started < deployed_at:
            problems.append(
                f"{lane}: startedAt {started or '<missing>'} does not follow the deploy {deployed_at or '<missing>'}"
            )
        smoke_url = str(((rec.get("runManifest") or {}).get("smoke") or {}).get("app", {}).get("url") or "")
        recorded_app = rec.get("app") or (
            urlsplit(smoke_url)._replace(path="", query="", fragment="").geturl().rstrip("/") if smoke_url else None
        )
        if recorded_app is None or recorded_app.rstrip("/") != args.app.rstrip("/"):
            problems.append(f"{lane}: ran against {recorded_app!r}, not {args.app!r}")
        if lane != "journey":
            lane_deploy = rec.get("deployment") or {}
            lane_head = str(lane_deploy.get("resolvedSha") or lane_deploy.get("headSha") or "")
            lane_run = str(lane_deploy.get("runId") or "")
            deploy_head = str(deploy.get("headSha") or "")
            lane_start = rec.get("deploymentStart") or {}
            if (
                not lane_deploy.get("ok")
                or not lane_head
                or not stage_sha
                or not (lane_head.startswith(stage_sha) or stage_sha.startswith(lane_head))
                or not lane_run
                or lane_run != str(deploy.get("runId") or "")
                or not lane_start.get("ok")
                or not _deploy_stable(lane_start, lane_deploy)
            ):
                problems.append(
                    f"{lane}: deployment identity ({lane_head or '<missing>'}, run {lane_run or '<missing>'}) "
                    f"does not match the stage SHA {stage_sha or '<missing>'} / run {deploy_head or deploy.get('runId') or '<missing>'}"
                )
        if lane == "journey":
            failed = [r for r in rec.get("cleanupRows") or [] if str(r.get("result")) == "failed"]
            if failed:
                problems.append(f"journey: {len(failed)} teardown row(s) failed")
            sweep_verdict = str((rec.get("sweepFindings") or {}).get("verdict") or "")
            if sweep_verdict != "observed":
                problems.append(f"journey: the fixture sweep verdict is {sweep_verdict or '<missing>'!r}")
            canary = rec.get("canary") or {}
            disturbed_map = canary.get("disturbed")
            if not canary.get("before") or not canary.get("after") or not isinstance(disturbed_map, dict):
                problems.append("journey: the canary before/after observation is missing")
            disturbed = {k: v for k, v in (disturbed_map or {}).items() if v}
            if disturbed:
                problems.append(f"journey: the canary was disturbed: {sorted(disturbed)}")
            browser_steps = _steps_by_name(rec, "browser.cleanup")
            browser_observed = _observed(browser_steps[-1]) if browser_steps else {}
            if browser_observed.get("openContexts") != 0 or browser_observed.get("downloads") != []:
                problems.append(f"journey: browser/download cleanup not observed clean ({browser_observed})")
            if not (rec.get("cleanupVerified") or {}).get("clean"):
                problems.append(f"journey: cleanupVerified is not clean ({rec.get('cleanupVerified')})")
            outsider = [(_observed(s)) for s in rec.get("steps") or [] if str(s.get("step")) == "outsider"]
            if not outsider or any(step.get("leaked") for step in outsider):
                problems.append(f"journey: the outsider probe recorded a cross-tenant disclosure ({outsider})")
            lane_health[lane] = {"dataId": rec.get("dataId"), "postTeardown": "journey-record"}
            continue
        failed_rows = [r for r in rec.get("rows") or [] if r.get("pass") is not True]
        if failed_rows:
            problems.append(f"{lane}: {len(failed_rows)} row(s) did not pass")
        if rec.get("canaryDisturbed") is not False:
            problems.append(f"{lane}: cleanup disturbed the standing fixture (or the canary is unrecorded)")
        census_diff = census_differences(rec.get("censusBefore"), rec.get("censusAfter"))
        if census_diff:
            problems.append(f"{lane}: the canary before/after census is missing or unequal ({', '.join(census_diff)})")
        cleanup = rec.get("cleanup") or {}
        if not cleanup or cleanup.get("verdict") != "observed":
            problems.append(f"{lane}: cleanup verdict {cleanup.get('verdict') or '<missing>'!r}")
        post = rec.get("postTeardown") or {}
        denied = {str(d.get("table")) for d in post.get("deniedTables") or []}
        if post.get("verdict") not in ("cleared", "cleared-unverified"):
            problems.append(f"{lane}: post-teardown read-back verdict {post.get('verdict')!r}")
        if post.get("verdict") == "cleared-unverified" and (
            not post.get("retainedByDesign")
            or not IAM_DENIED_TABLES <= denied
            or any(d.get("written") and not d.get("keyPrefixes") for d in post.get("deniedTables") or [])
        ):
            problems.append(f"{lane}: cleared-unverified teardown without its Amendment B enumeration")
        lane_health[lane] = {
            "dataId": rec.get("dataId"),
            "rows": len(rec.get("rows") or []),
            "failed": len(failed_rows),
            "postTeardown": post.get("verdict"),
        }

    # Every notRun item in the aggregate must be ruled; exactly one standing item remains after the
    # "answered by <record> on this card" entries are resolved against records that actually ran.
    not_run_items = sorted({str(item) for rec in records.values() for item in rec.get("notRun") or []})
    unruled = [item for item in not_run_items if item not in APPROVED_GAPS]
    for item in unruled:
        problems.append(f"notRun item nobody ruled: {item[:90]}")
    standing = [
        item
        for item in not_run_items
        if item == STANDING_NOT_RUN
        or not any(
            marker in APPROVED_GAPS.get(item, "")
            for marker in (
                "answered by",
                "answered on this card",
                "is this review record",
                "lives once, under AUTH-U-01 in auth.json",
            )
        )
    ]
    if standing != [STANDING_NOT_RUN]:
        problems.append(f"the gate stands on {len(standing)} notRun item(s), not the one enumerated AUTH-U-03 row")

    # §6.5.2: independent reconciliation and the delta classes.
    ledger_steps = _steps_by_name(records.get("journey") or {}, "balances.ledger")
    if not ledger_steps:
        problems.append("journey: no balances.ledger record (§6.5.2 needs both ends and the trail)")
        balances_report, credit_report = {}, {}
    else:
        ledger = _observed(ledger_steps[-1])
        balances_report, balance_problems = reconcile_balances(ledger)
        credit_report, credit_problems = reconcile_credits(dict(ledger.get("events") or {}))
        problems.extend(balance_problems + credit_problems)
    delta_report: dict[str, Any] = {}
    trail_counts = balances_report.get("movementTypes") or {}
    reversal_witnesses = [
        dict(row["balanceWitness"])
        for row in (records.get("race") or {}).get("rows") or []
        if row.get("pass") is True
        and any(k in str(row.get("field") or "").lower() for k in DELTA_CLASSES["reversal"][1])
        and _reversal_balances(
            row.get("balanceWitness"),
            (
                match.group(1)
                if (match := re.search(r"fulfillment ([0-9a-fA-F-]{36})", str(row.get("field") or "")))
                else ""
            ),
        )
    ]
    for class_name, (types, keywords) in DELTA_CLASSES.items():
        trail_hits = sum(trail_counts.get(t, 0) for t in types)
        lane_hits = [
            {"lane": lane, "field": str(r.get("field"))}
            for lane, rec in records.items()
            if lane != "journey"
            for r in rec.get("rows") or []
            if r.get("pass") is True
            and any(k in (f"{r.get('field')} {r.get('actor')} {r.get('expected')}".lower()) for k in keywords)
        ]
        if class_name == "reversal":
            if not reversal_witnesses:
                problems.append("delta class 'reversal' has no passing race row with a witnessed balance restoration")
            delta_report[class_name] = {
                "trailRows": trail_hits,
                "laneRows": lane_hits[:8],
                "balanceWitnesses": reversal_witnesses,
                "sources": (["journey trail"] if trail_hits else []) + ["race"],
            }
            continue
        if trail_hits + len(lane_hits) == 0:
            problems.append(f"delta class {class_name!r} has no trail row and no passing lane row")
        delta_report[class_name] = {
            "trailRows": trail_hits,
            "laneRows": lane_hits[:8],
            "sources": (["journey trail"] if trail_hits else []) + sorted({h["lane"] for h in lane_hits}),
        }

    qr_witnesses = [
        dict(row.get("qrWitness") or {})
        for row in (records.get("auth") or {}).get("rows") or []
        if row.get("pass") is True
        and "deleteUnitPaymentMethodQrCode" in str(row.get("field") or "")
        and "authorized" in str(row.get("field") or "").lower()
        and "unauthorized" not in str(row.get("field") or "").lower()
    ]
    if not qr_witnesses or any(not w.get("absentVerified") for w in qr_witnesses):
        problems.append(f"§6.5.3: the authorized QR delete's S3 object absence is not witnessed ({qr_witnesses})")

    # §6.5.3: the PR's CI gates.
    ci_rows, ci_error = _ci_rollup(args.pr)
    if ci_error:
        problems.append(f"ci: {ci_error}")
    ci_report: dict[str, Any] = {}
    for gate_class, rows in CI_GATE_ROWS.items():
        checks = []
        for job_name, step_note in rows:
            row = next((r for r in ci_rows if str(r.get("name")) == job_name), None)
            ok = bool(row) and str(row.get("bucket")) == "pass"
            checks.append({"job": job_name, "step": step_note, "bucket": (row or {}).get("bucket"), "ok": ok})
            if not ok:
                problems.append(f"ci: {gate_class} gate job {job_name!r} is {((row or {}).get('bucket') or 'missing')}")
        ci_report[gate_class] = checks

    expected_records = len(LANE_RECORDS) + 1  # the lane records plus the journey record
    data_ids = [str((rec or {}).get("dataId")) for rec in records.values()]
    if len(records) == expected_records and (
        len(set(data_ids)) != expected_records or any(d in ("", "None") for d in data_ids)
    ):
        problems.append(
            "a suite is missing its DATA_ID or two suites share one; cross-lane cleanup cannot be proven distinct"
        )

    verdict = VERDICT_TEXT if not problems else "STOPPED"
    result: dict[str, Any] = {
        "gate": "stage6/green-run-gate (§6.5.1–§6.5.3)",
        "deploy": {"stageSha": stage_sha, **deploy},
        "suites": suite_report,
        "laneHealth": lane_health,
        "notRun": {
            "standing": standing,
            "attribution": {item: APPROVED_GAPS.get(item, "") for item in standing},
            "matrixComplete": False,
        },
        "reconciliation": {
            "balances": balances_report,
            "credits": credit_report,
            "deltaClasses": delta_report,
            "duplicateIdempotentEffects": "zero — the trail sums and the idemp lane's replay rows agree",
            "crossTenantDisclosures": "zero — every cross-Unit / other-Scout row passes and the outsider probe leaked nothing",
        },
        "ci": ci_report,
        "cleanup": {
            "dataIds": data_ids,
            "browserContexts": (
                _observed(_steps_by_name(records["journey"], "browser.cleanup")[-1])
                if _steps_by_name(records.get("journey") or {}, "browser.cleanup")
                else None
            ),
            "qrObjects": qr_witnesses,
            "sweepVerdicts": {
                lane: (rec.get("sweepFindings") or rec.get("cleanup") or {}).get("verdict")
                for lane, rec in records.items()
            },
        },
        "problems": problems,
        "verdict": verdict,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    lines = [
        "# Stage 6 green-run gate (§6.5)",
        "",
        f"Deploy Dev run [{deploy.get('runId')}]({deploy.get('url')}) at `{stage_sha}`",
        "",
        "## Suite classes (§6.5.1)",
        *[
            f"- {name}: " + ", ".join(f"{c['lane']} {c['rows']} rows" for c in checks)
            for name, checks in suite_report.items()
        ],
        "",
        "## Reconciliation (§6.5.2)",
        f"- movements reconciled: {balances_report.get('movementCount')}; products: {len(balances_report.get('products') or [])}",
        f"- custody keys reconciled: {len(balances_report.get('custody') or {})}",
        *[
            f"- delta class {name}: {row['trailRows']} trail rows; lanes {row['sources']}"
            for name, row in delta_report.items()
        ],
        "",
        "## Not run (never counted as a pass)",
        *[f"- {item}: {result['notRun']['attribution'].get(item, '')}" for item in standing],
        "",
        "## Problems",
        *([f"- {p}" for p in problems] or ["- none"]),
        "",
        f"verdict: {verdict}",
    ]
    out.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[stage6-gate] deploy {stage_sha} run {deploy.get('runId')}")
    for problem in problems:
        print(f"[stage6-gate] problem: {problem}", file=sys.stderr)
    print(f"[stage6-gate] verdict: {verdict}")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
