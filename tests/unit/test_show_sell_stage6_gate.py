"""Pins the §6.5 gate: every check is proven by breaking one known input.

The failure mode this guards against is a gate whose checks read a container as truthy and pass an
empty or missing section. Each test below drops or alters exactly one fact and asserts the gate
stops on it.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from tests.e2e import show_sell_stage6_gate as gate
from tests.e2e.show_sell_stage6_review import APPROVED_GAPS

WAVE_45_GAP = next(key for key, ruling in APPROVED_GAPS.items() if "lives once, under AUTH-U-01 in auth.json" in ruling)


def _clean_ledger() -> dict[str, Any]:
    return {
        "opening": {
            "P1": {
                "kernelPhysicalQty": 10,
                "assignedOpenQty": 0,
                "assignmentOverageQty": 0,
                "sellableKernelQty": 10,
                "unassignedKernelQty": 10,
                "soldInPossessionQty": 0,
                "withScoutQty": 0,
                "councilOnOrderQty": 0,
                "version": 1,
            }
        },
        "openingCustody": {},
        "closing": {
            "P1": {
                "kernelPhysicalQty": 9,
                "assignedOpenQty": 0,
                "assignmentOverageQty": 0,
                "sellableKernelQty": 8,
                "unassignedKernelQty": 8,
                "soldInPossessionQty": 1,
                "withScoutQty": 2,
                "councilOnOrderQty": 0,
                "version": 3,
            }
        },
        "closingCustody": {"SCOUT#s1|P1": 2},
        "movements": [
            {
                "movementId": "m0",
                "productId": "P1",
                "movementType": "RECEIPT",
                "inventoryVersion": 1,
                "kernelPhysicalDelta": 10,
            },
            {
                "movementId": "m1",
                "productId": "P1",
                "movementType": "SCOUT_ISSUE",
                "inventoryVersion": 2,
                "withScoutDelta": 2,
                "profileId": "SCOUT#s1",
            },
            {
                "movementId": "m2",
                "productId": "P1",
                "movementType": "EVENT_IMMEDIATE_SALE",
                "inventoryVersion": 3,
                "kernelPhysicalDelta": -1,
                "soldPossessionDelta": 1,
            },
        ],
        "events": {
            "morning": {
                "eventId": "E1",
                "sales": [{"saleId": "s1", "status": "ACTIVE", "totalCents": 5000}],
                "finalizations": [{"finalizationId": "f1", "status": "APPROVED", "versionNumber": 1}],
                "credits": {
                    "f1": [{"profileId": "s1", "baseAmountCents": 4999, "roundingCreditCents": 1, "amountCents": 5000}]
                },
            }
        },
    }


def test_reconcile_balances_accepts_a_clean_ledger() -> None:
    report, problems = gate.reconcile_balances(_clean_ledger())
    assert problems == []
    assert report["movementCount"] == 3
    assert report["custody"]["SCOUT#s1|P1"]["matches"] is True


@pytest.mark.parametrize(
    "field,wrong",
    [
        ("kernelPhysicalQty", 10),
        ("withScoutQty", 1),
        ("soldInPossessionQty", 0),
    ],
)
def test_reconcile_balances_catches_a_one_unit_disagreement(field: str, wrong: int) -> None:
    ledger = _clean_ledger()
    ledger["closing"]["P1"][field] = wrong
    _, problems = gate.reconcile_balances(ledger)
    assert any("closing read" in p for p in problems)


def test_reconcile_balances_catches_a_product_missing_from_the_closing_read() -> None:
    ledger = _clean_ledger()
    del ledger["closing"]["P1"]
    _, problems = gate.reconcile_balances(ledger)
    assert any("no closing balance read" in p for p in problems)


def test_reconcile_balances_catches_a_duplicate_movement_row() -> None:
    ledger = _clean_ledger()
    ledger["movements"][2]["movementId"] = "m1"
    _, problems = gate.reconcile_balances(ledger)
    assert any("appears twice" in p for p in problems)


def test_reconcile_balances_enforces_the_version_chain_and_names_unproven() -> None:
    # Two movement rows in one transaction share a version: legitimate. A version above closing is not.
    ledger = _clean_ledger()
    ledger["movements"].append(
        {"movementId": "m3", "productId": "P1", "movementType": "EVENT_RELEASE", "inventoryVersion": 3}
    )
    _, problems = gate.reconcile_balances(ledger)
    assert problems == []

    ledger = _clean_ledger()
    ledger["movements"][1]["inventoryVersion"] = 4
    _, problems = gate.reconcile_balances(ledger)
    assert any("balance-version chain" in p for p in problems)

    ledger = _clean_ledger()
    ledger["movements"][1]["inventoryVersion"] = None
    report, problems = gate.reconcile_balances(ledger)
    assert problems == []
    assert "unproven" in report["products"][0]["versionChain"]


def test_reconcile_balances_checks_the_clamped_seven_formulas() -> None:
    ledger = _clean_ledger()
    ledger["closing"]["P1"]["unassignedKernelQty"] = 9
    _, problems = gate.reconcile_balances(ledger)
    assert any("unassignedKernelQty breaks §7" in p for p in problems)


def test_reconcile_balances_reconciles_custody_against_its_own_trail() -> None:
    ledger = _clean_ledger()
    ledger["closingCustody"]["SCOUT#s1|P1"] = 1
    _, problems = gate.reconcile_balances(ledger)
    assert any("custody SCOUT#s1|P1" in p for p in problems)


def test_reconcile_credits_checks_the_exact_cent_pool() -> None:
    events = _clean_ledger()["events"]
    _, problems = gate.reconcile_credits(events)
    assert problems == []

    broken = copy.deepcopy(events)
    broken["morning"]["credits"]["f1"][0]["amountCents"] = 4999
    _, problems = gate.reconcile_credits(broken)
    assert any("active sale pool" in p for p in problems)
    assert any("not base + rounding" in p for p in problems)


def _synthetic_records() -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    deploy = {
        "ok": True,
        "runId": "1",
        "headSha": "sha1",
        "resolvedSha": "sha1",
        "deployedAt": "2026-01-01T00:00:00Z",
        "url": "u",
        "intervening": [],
    }
    records: dict[str, dict[str, Any]] = {}
    for lane, prefix, count in (
        ("auth", "AUTH-U-", 40),
        ("authp", "AUTH-P-", 20),
        ("race", "RACE-", 8),
        ("idemp", "IDEM-", 12),
        ("limits", "LIMITS-", 10),
        ("preflight", "PREFLIGHT-", 4),
    ):
        rows = [
            {
                "acceptance": f"{prefix}01",
                "field": (
                    "reverseIndividualOrderFulfillment x2 (fulfillment 11111111-2222-3333-4444-555555555555)"
                    if lane == "race"
                    else "probe"
                ),
                "actor": "reversal" if lane == "race" else "x",
                "pass": True,
            }
        ]
        if lane == "race":
            rows[0]["balanceWitness"] = {
                "productId": "P1",
                "quantity": 1,
                "physicalBefore": 9,
                "physicalAfter": 10,
                "soldPossessionBefore": 2,
                "soldPossessionAfter": 1,
                "reversalMovements": [
                    {
                        "movementId": "r1",
                        "movementType": "REVERSAL",
                        "productId": "P1",
                        "fulfillmentId": "11111111-2222-3333-4444-555555555555",
                        "kernelPhysicalDelta": 1,
                        "soldPossessionDelta": -1,
                    }
                ],
            }
        if lane == "auth":
            rows.append(
                {
                    "acceptance": "AUTH-U-01",
                    "field": "deleteUnitPaymentMethodQrCode (authorized)",
                    "actor": "alex",
                    "expected": "answer",
                    "pass": True,
                    "qrWitness": {
                        "s3Key": "payment-qr-codes/u/p.png",
                        "statusAfterDelete": 404,
                        "absentVerified": True,
                    },
                }
            )
        rows.append(
            {
                "acceptance": prefix,
                "field": "return reconciliation finalize assignment reduction stock adjustment",
                "actor": "x",
                "expected": "answer",
                "pass": True,
            }
        )
        while len(rows) < count + (15 if lane == "auth" else 0):
            acc = "AUTH-C-01" if lane == "auth" and len(rows) >= 40 else prefix
            rows.append({"acceptance": acc, "field": "receipt", "actor": "x", "expected": "answer", "pass": True})
        records[lane] = {
            "lane": lane,
            "app": "https://dev.kernelworx.app",
            "deployment": {
                "ok": True,
                "runId": "1",
                "headSha": "sha1",
                "resolvedSha": "sha1",
                "deployedAt": "2026-01-01T00:00:00Z",
                "intervening": [],
            },
            "deploymentStart": {
                "ok": True,
                "runId": "1",
                "headSha": "sha1",
                "resolvedSha": "sha1",
                "deployedAt": "2026-01-01T00:00:00Z",
                "intervening": [],
            },
            "dataId": f"data-{lane}",
            "startedAt": "2026-01-01T01:00:00Z",
            "rows": rows,
            "notRun": [gate.STANDING_NOT_RUN, WAVE_45_GAP] if lane == "auth" else [],
            "cleanup": {"verdict": "observed"},
            "canaryDisturbed": False,
            "censusBefore": {"units": 1},
            "censusAfter": {"units": 1},
            "postTeardown": {"verdict": "cleared"},
        }
    journey_steps = [{"step": s, "observed": {}} for s in gate.JOURNEY_STEPS] + [
        {"step": "oracles.fourBox", "observed": {}},
        {"step": "oracles.custody", "observed": {}},
        {"step": "outsider", "observed": {"leaked": {}, "refused": {}}},
        {"step": "balances.ledger", "observed": _clean_ledger()},
        {"step": "browser.cleanup", "observed": {"openContexts": 0, "downloads": []}},
    ]
    records["journey"] = {
        "app": "https://dev.kernelworx.app",
        "dataId": "data-journey",
        "t0": "2026-01-01T01:00:00Z",
        "deployment": {
            "ok": True,
            "runId": "1",
            "headSha": "sha1",
            "resolvedSha": "sha1",
            "deployedAt": "2026-01-01T00:00:00Z",
            "intervening": [],
        },
        "deploymentStart": {
            "ok": True,
            "runId": "1",
            "headSha": "sha1",
            "resolvedSha": "sha1",
            "deployedAt": "2026-01-01T00:00:00Z",
            "intervening": [],
        },
        "runManifest": {"manifestCommitSha": "sha1"},
        "steps": journey_steps,
        "cleanupRows": [],
        "cleanupVerified": {"clean": True},
        "sweepFindings": {"verdict": "observed"},
        "canary": {"before": {"units": 1}, "after": {"units": 1}, "disturbed": {}},
    }
    ci = [{"name": name, "bucket": "pass", "link": "l"} for rows in gate.CI_GATE_ROWS.values() for name, _ in rows]
    ci = list({r["name"]: r for r in ci}.values())
    return records, ci, deploy


def _run_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutate: Any = None) -> int:
    records, ci, deploy = _synthetic_records()
    if mutate:
        mutate(records, ci, deploy)
    evidence = tmp_path / "evidence"
    evidence.mkdir(exist_ok=True)
    for lane, rec in records.items():
        if lane != "journey":
            (evidence / f"{lane}.json").write_text(json.dumps(rec), encoding="utf-8")
    journey_path = tmp_path / "journey.json"
    journey_path.write_text(json.dumps(records["journey"]), encoding="utf-8")
    review_path = tmp_path / "review.json"
    review_path.write_text(
        json.dumps(
            {
                "verdict": "PASS",
                "problems": [],
                "ruledGaps": {
                    gate.STANDING_NOT_RUN: "owner Dave supplies the account",
                    WAVE_45_GAP: APPROVED_GAPS[WAVE_45_GAP],
                },
                "laneRecords": {lane: {"dataId": rec["dataId"]} for lane, rec in records.items()},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "deployment_identity", lambda app: deploy)
    monkeypatch.setattr(gate, "_ci_rollup", lambda pr: (ci, None))
    return gate.main(
        [
            "--evidence",
            str(evidence),
            "--journey",
            str(journey_path),
            "--review",
            str(review_path),
            "--out",
            str(tmp_path / "out" / "gate"),
            "--pr",
            "1",
            "--stage-sha",
            "sha1",
        ]
    )


def test_gate_green_records_the_amended_verdict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_gate(tmp_path, monkeypatch) == 0
    doc = json.loads((tmp_path / "out" / "gate.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == gate.VERDICT_TEXT
    assert doc["notRun"]["standing"] == [gate.STANDING_NOT_RUN]
    assert doc["notRun"]["matrixComplete"] is False


@pytest.mark.parametrize(
    "name,mutate,expect",
    [
        (
            "unruled notRun",
            lambda rec, ci, dep: rec["auth"].update({"notRun": ["a gap nobody ruled"]}),
            "nobody ruled",
        ),
        (
            "failing row",
            lambda rec, ci, dep: rec["auth"]["rows"].__setitem__(0, {"acceptance": "AUTH-U-01", "pass": False}),
            "did not pass",
        ),
        (
            "missing CI job",
            lambda rec, ci, dep: ci.__setitem__(0, {"name": "backend", "bucket": "pending", "link": "l"}),
            "backend",
        ),
        (
            "outsider disclosure",
            lambda rec, ci, dep: next(s for s in rec["journey"]["steps"] if s["step"] == "outsider")["observed"].update(
                {"leaked": {"sale": 1}}
            ),
            "disclosure",
        ),
        (
            "stale lane record",
            lambda rec, ci, dep: rec["race"].update({"startedAt": "2025-12-31T00:00:00Z"}),
            "does not follow",
        ),
        (
            "missing ledger",
            lambda rec, ci, dep: rec["journey"]["steps"].remove(
                next(s for s in rec["journey"]["steps"] if s["step"] == "balances.ledger")
            ),
            "balances.ledger",
        ),
        (
            "missing golden-path transition above the floor",
            lambda rec, ci, dep: rec["journey"]["steps"].remove(
                next(s for s in rec["journey"]["steps"] if s["step"] == "receipt")
            ),
            "not fully answered",
        ),
        (
            "lane sweep failed despite a cleared read-back",
            lambda rec, ci, dep: rec["race"].update({"cleanup": {"verdict": "failed"}}),
            "cleanup verdict",
        ),
        (
            "journey fixture sweep left residue",
            lambda rec, ci, dep: rec["journey"].update({"sweepFindings": {"verdict": "left"}}),
            "fixture sweep verdict",
        ),
        (
            "blank DATA_ID",
            lambda rec, ci, dep: rec["idemp"].update({"dataId": ""}),
            "DATA_ID",
        ),
        (
            "reversal class absent",
            lambda rec, ci, dep: rec["race"]["rows"][0].update(
                {"field": "other", "actor": "other", "expected": "other"}
            ),
            "reversal",
        ),
        (
            "stopped journey",
            lambda rec, ci, dep: rec["journey"].update({"stopped": "boom"}),
            "stopped mid-walk",
        ),
        (
            "lane on another app",
            lambda rec, ci, dep: rec["auth"].update({"app": "https://other.example"}),
            "ran against",
        ),
        (
            "unwitnessed QR object",
            lambda rec, ci, dep: rec["auth"]["rows"].remove(
                next(r for r in rec["auth"]["rows"] if "deleteUnitPaymentMethodQrCode" in r["field"])
            ),
            "S3 object absence",
        ),
        (
            "unrestored reversal",
            lambda rec, ci, dep: rec["race"]["rows"][0]["balanceWitness"].update({"physicalAfter": 9}),
            "witnessed balance restoration",
        ),
        (
            "open browser context",
            lambda rec, ci, dep: next(s for s in rec["journey"]["steps"] if s["step"] == "browser.cleanup")[
                "observed"
            ].update({"openContexts": 1}),
            "browser/download cleanup",
        ),
        (
            "unrecorded canary census",
            lambda rec, ci, dep: rec["limits"].pop("censusAfter"),
            "census",
        ),
        (
            "missing opening checkpoint",
            lambda rec, ci, dep: rec["journey"]["steps"][-2]["observed"].update({"opening": {}}),
            "opening balance read is missing",
        ),
        (
            "lane without deployment identity",
            lambda rec, ci, dep: rec["limits"].pop("deployment"),
            "deployment identity",
        ),
        (
            "lane deployment mismatch",
            lambda rec, ci, dep: rec["race"].update({"deployment": {"ok": True, "runId": "9", "headSha": "deadbeef"}}),
            "does not match the stage SHA",
        ),
        (
            "witness missing a reading",
            lambda rec, ci, dep: rec["race"]["rows"][0]["balanceWitness"].pop("soldPossessionAfter"),
            "witnessed balance restoration",
        ),
        (
            "unrelated reversal movement",
            lambda rec, ci, dep: rec["race"]["rows"][0]["balanceWitness"]["reversalMovements"][0].update(
                {"productId": "OTHER", "fulfillmentId": "99999999-8888-7777-6666-555555555555"}
            ),
            "witnessed balance restoration",
        ),
        (
            "reversal movement with coerced zero delta",
            lambda rec, ci, dep: rec["race"]["rows"][0]["balanceWitness"]["reversalMovements"][0].pop(
                "soldPossessionDelta"
            ),
            "witnessed balance restoration",
        ),
        (
            "extra reversal movement",
            lambda rec, ci, dep: rec["race"]["rows"][0]["balanceWitness"]["reversalMovements"].append(
                {
                    "movementType": "REVERSAL",
                    "productId": "P1",
                    "fulfillmentId": "11111111-2222-3333-4444-555555555555",
                    "kernelPhysicalDelta": 1,
                    "soldPossessionDelta": -1,
                }
            ),
            "witnessed balance restoration",
        ),
        (
            "deployed build changed mid-lane",
            lambda rec, ci, dep: rec["limits"].update(
                {
                    "deploymentStart": {
                        "ok": True,
                        "runId": "2",
                        "headSha": "sha2",
                        "resolvedSha": "sha2",
                        "deployedAt": "2026-01-02T00:00:00Z",
                        "intervening": [],
                    }
                }
            ),
            "deployment identity",
        ),
        (
            "pending deploy intervened mid-lane",
            lambda rec, ci, dep: rec["limits"]["deployment"].update(
                {"intervening": [{"runId": "3", "headSha": "sha3", "event": "push", "status": "in_progress", "conclusion": "", "createdAt": "2026-01-01T00:30:00Z"}]}
            ),
            "deployment identity",
        ),
        (
            "empty credit ledger",
            lambda rec, ci, dep: rec["journey"]["steps"][-2]["observed"].update({"events": {}}),
            "no event ledger",
        ),
    ],
)
def test_gate_stops_on_broken_evidence(
    name: str, mutate: Any, expect: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _run_gate(tmp_path, monkeypatch, mutate) == 1
    doc = json.loads((tmp_path / "out" / "gate.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "STOPPED"
    assert any(expect in p for p in doc["problems"]), (name, doc["problems"])


def _lane_census(unit_name: str, unit_id: str, campaign_id: str, quantity: int = 1) -> dict[str, Any]:
    return {
        "alexUnits": ["Pack 1410 - QaCity, QA", unit_name],
        "alexUnitIds": {
            "standing-unit": "Pack 1410 - QaCity, QA",
            unit_id: unit_name,
        },
        "morganProfiles": ["PROFILE#s1"],
        "alexCampaigns": ["standing-unit/standing-camp:2026:True", f"{unit_id}/{campaign_id}:2026:True"],
        "alexPositions": [
            "standing-camp/PRODUCT#p1:k1:s0:c0:a0:u1",
            f"{campaign_id}/PRODUCT#p1:k{quantity}:s0:c0:a0:u{quantity}",
        ],
    }


def test_gate_allows_another_lanes_temporary_unit_churn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def mutate(rec: dict[str, Any], ci: Any, dep: Any) -> None:
        rec["authp"]["censusBefore"] = _lane_census("Stage 6 security w190sec-1-aaa", "unit-a", "camp-a")
        rec["authp"]["censusAfter"] = _lane_census("Stage 6 security w190sec-2-bbb", "unit-b", "camp-b")

    assert _run_gate(tmp_path, monkeypatch, mutate) == 0
    doc = json.loads((tmp_path / "out" / "gate.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == gate.VERDICT_TEXT


def test_gate_stops_when_a_standing_campaign_is_lost_beneath_temporary_churn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def mutate(rec: dict[str, Any], ci: Any, dep: Any) -> None:
        rec["authp"]["censusBefore"] = {
            "alexUnits": ["Pack 1410 - QaCity, QA", "Stage 6 security w190sec-1-aaa"],
            "alexUnitIds": {"standing-unit": "Pack 1410 - QaCity, QA", "unit-a": "Stage 6 security w190sec-1-aaa"},
            "morganProfiles": ["PROFILE#s1"],
            "alexCampaigns": ["standing-unit/standing-camp:2026:True", "unit-a/camp-a:2026:True"],
            "alexPositions": ["standing-camp/PRODUCT#p1:k1:s0:c0:a0:u1", "camp-a/PRODUCT#p1:k1:s0:c0:a0:u1"],
        }
        rec["authp"]["censusAfter"] = {
            "alexUnits": ["Pack 1410 - QaCity, QA", "Stage 6 security w190sec-2-bbb"],
            "alexUnitIds": {"standing-unit": "Pack 1410 - QaCity, QA", "unit-b": "Stage 6 security w190sec-2-bbb"},
            "morganProfiles": ["PROFILE#s1"],
            "alexCampaigns": ["unit-b/camp-b:2026:True"],
            "alexPositions": ["camp-b/PRODUCT#p1:k1:s0:c0:a0:u1"],
        }

    assert _run_gate(tmp_path, monkeypatch, mutate) == 1
    doc = json.loads((tmp_path / "out" / "gate.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "STOPPED"
    assert any("campaign rows moved" in p for p in doc["problems"])


def test_gate_stops_on_standing_unit_position_disturbance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def mutate(rec: dict[str, Any], ci: Any, dep: Any) -> None:
        rec["authp"]["censusBefore"] = _lane_census("Stage 6 security w190sec-1-aaa", "unit-a", "camp-a")
        after = _lane_census("Stage 6 security w190sec-2-bbb", "unit-b", "camp-b")
        after["alexPositions"][0] = "standing-camp/PRODUCT#p1:k99:s0:c0:a0:u99"
        rec["authp"]["censusAfter"] = after

    assert _run_gate(tmp_path, monkeypatch, mutate) == 1
    doc = json.loads((tmp_path / "out" / "gate.json").read_text(encoding="utf-8"))
    assert any("inventory positions moved" in p for p in doc["problems"])


def test_gate_stops_on_legacy_census_without_unit_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A snapshot without alexUnitIds gets no churn exemption (the reproduced legacy case)."""

    def mutate(rec: dict[str, Any], ci: Any, dep: Any) -> None:
        rec["authp"]["censusBefore"] = {
            "alexUnits": ["Pack 1410 - QaCity, QA", "Stage 6 security w190sec-1-aaa"],
            "morganProfiles": ["PROFILE#s1"],
            "alexCampaigns": ["standing-unit/standing-camp:2026:True", "unit-a/camp-a:2026:True"],
            "alexPositions": ["standing-camp/PRODUCT#p1:k1:s0:c0:a0:u1", "camp-a/PRODUCT#p1:k1:s0:c0:a0:u1"],
        }
        rec["authp"]["censusAfter"] = {
            "alexUnits": ["Pack 1410 - QaCity, QA", "Stage 6 security w190sec-2-bbb"],
            "morganProfiles": ["PROFILE#s1"],
            "alexCampaigns": ["unit-b/camp-b:2026:True"],
            "alexPositions": ["camp-b/PRODUCT#p1:k1:s0:c0:a0:u1"],
        }

    assert _run_gate(tmp_path, monkeypatch, mutate) == 1
    doc = json.loads((tmp_path / "out" / "gate.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "STOPPED"
    assert any("without unitId keying" in p for p in doc["problems"])


def test_ci_rollup_reports_unreadable_gh_output(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Done:
        returncode = 0
        stdout = "not json"
        stderr = ""

    monkeypatch.setattr(gate.subprocess, "run", lambda *a, **k: _Done())
    rows, error = gate._ci_rollup(993)
    assert rows == []
    assert error and "unreadable gh output" in error
