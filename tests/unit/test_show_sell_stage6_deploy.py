"""Pins deploy provenance selection: only push runs certify; every later run intervenes.

The failure mode this guards: a ``workflow_dispatch`` deploy deploys an independently resolved
checkout (``resolve-ref`` -> ``checkout-ref``), so the workflow ``headSha`` can name a tree that
was never deployed, and an environment-deployment record (created per job) can name the right
tree for the wrong reason. Distinct workflow and checkout SHAs prove the selection never guesses.
"""

from __future__ import annotations

from typing import Any

from tests.e2e.utils.show_sell_stage6_deploy import select_deployment


def _run(run_id: int, head: str, event: str, status: str, conclusion: str, created: str, updated: str | None = None) -> dict[str, Any]:
    return {
        "databaseId": run_id,
        "headSha": head,
        "event": event,
        "status": status,
        "conclusion": conclusion,
        "createdAt": created,
        "updatedAt": updated or created,
        "url": f"https://github.com/x/y/actions/runs/{run_id}",
    }


WORKFLOW_SHA = "1111111111111111111111111111111111111111"
CHECKOUT_SHA = "2222222222222222222222222222222222222222"
PUSH_SHA = "3333333333333333333333333333333333333333"


def test_newest_green_dispatch_is_refused_even_with_a_matching_environment_record() -> None:
    runs = [
        _run(10, WORKFLOW_SHA, "workflow_dispatch", "completed", "success", "2026-12-02T17:41:56Z"),
        _run(9, PUSH_SHA, "push", "completed", "success", "2026-12-02T10:53:52Z"),
    ]
    selected = select_deployment(runs)
    assert selected["ok"] is True
    assert selected["deployed"]["databaseId"] == 9
    assert [row["runId"] for row in selected["intervening"]] == ["10"]


def test_only_dispatch_green_is_not_eligible() -> None:
    runs = [_run(10, WORKFLOW_SHA, "workflow_dispatch", "completed", "success", "2026-12-02T17:41:56Z")]
    selected = select_deployment(runs)
    assert selected["ok"] is False
    assert "manual dispatch" in selected["refused"]


def test_dispatch_on_another_ref_that_finished_after_the_push_intervenes() -> None:
    runs = [
        _run(12, "4444444444444444444444444444444444444444", "workflow_dispatch", "completed", "success", "2026-12-13T01:00:00Z", "2026-12-13T03:00:00Z"),
        _run(11, PUSH_SHA, "push", "completed", "success", "2026-12-13T02:00:00Z", "2026-12-13T02:30:00Z"),
    ]
    selected = select_deployment(runs)
    assert selected["ok"] is True
    assert selected["deployed"]["databaseId"] == 11
    assert [row["runId"] for row in selected["intervening"]] == ["12"]


def test_pending_and_failed_runs_after_the_deploy_intervene() -> None:
    runs = [
        _run(14, "9999999999999999999999999999999999999999", "push", "in_progress", "", "2026-12-13T05:00:00Z"),
        _run(13, "8888888888888888888888888888888888888888", "push", "completed", "failure", "2026-12-13T04:00:00Z"),
        _run(11, PUSH_SHA, "push", "completed", "success", "2026-12-13T02:00:00Z"),
    ]
    selected = select_deployment(runs)
    assert selected["ok"] is True
    assert {row["runId"] for row in selected["intervening"]} == {"14", "13"}
