"""Stage 6 deploy provenance: bind a run to the build that actually served it.

A lane record proves something about a tree. Without the deployed SHA, the ``Deploy Dev`` run that
published it, and a check that no newer deploy attempted to change ``dev`` during the run, the record
says only that some app answered. Three failure modes this module closes:

* **Success-only visibility.** A reader that lists only successful runs cannot see a newer deploy
  that published (pending or red) before smoke completed. ``select_deployment`` sees every run and
  reports each one created after the deployed run as *intervening*, whatever its status.
* **Back-to-back journey stamps.** The journey stamps at lane start and re-stamps in ``_finish``
  after the walk, so a mid-walk publish changes the end stamp instead of hiding behind the start.
* **Dispatch head vs resolved checkout.** For ``workflow_dispatch`` the workflow deploys an
  independently resolved ref (``scripts/dev_deploy_gate.py resolve-ref`` feeds ``checkout-ref`` in
  ``deploy-shared.yml``), so the run's ``headSha`` does not name what was deployed. Nothing in the
  API ties an environment-deployment object to that exact dispatch, and the resolver's output is
  not readable as a run fact, so a dispatch-selected build is REFUSED: the release verdict is
  certifiable only by a push run, whose deployed SHA is the push head.
* **Ref-blind scanning.** ``gh run list --branch`` filters by the workflow ref, so a dispatch
  against another ref that still deploys the ``dev`` environment would be invisible. Runs are
  listed across refs, and any run that finished after the deployed one - dispatch included -
  counts as intervening.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any
from urllib.parse import urlsplit

_RUN_FIELDS = "databaseId,headSha,updatedAt,createdAt,url,event,status,conclusion"


def select_deployment(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick the deployed (newest green *push*) run and every run that could have changed ``dev`` after it.

    ``runs`` must be newest-first ``gh run list`` rows across refs. Eligibility is a completed
    ``success`` run with ``event == "push"``: only a push run's ``headSha`` is the checkout that was
    deployed, because a ``workflow_dispatch`` deploys the independently resolved ref instead, and
    nothing ties that resolution to the run. A green dispatch is therefore reported as *blocking*
    rather than selected or guessed at.

    Every other run is intervening when it was created after the deployed run or finished after it:
    a pending, failed, or dispatch run that could have published (or did publish) after the deployed
    build invalidates a stamp claiming that build served the whole suite.
    """
    deployed: dict[str, Any] | None = None
    for run in runs:
        if (
            str(run.get("status") or "") == "completed"
            and str(run.get("conclusion") or "") == "success"
            and str(run.get("event") or "") == "push"
        ):
            deployed = run
            break
    if deployed is None:
        dispatch_green = [
            run
            for run in runs
            if str(run.get("status") or "") == "completed"
            and str(run.get("conclusion") or "") == "success"
            and str(run.get("event") or "") == "workflow_dispatch"
        ]
        if dispatch_green:
            return {
                "ok": False,
                "refused": (
                    "the newest green Deploy Dev run is a manual dispatch "
                    f"(run {dispatch_green[0].get('databaseId')}, headSha {dispatch_green[0].get('headSha')}): "
                    "a dispatch deploys an independently resolved checkout, and no readable run fact "
                    "ties that resolution to the dispatch, so the release verdict cannot be certified "
                    "from it"
                ),
                "intervening": [],
            }
        return {"ok": False, "refused": "no completed successful Deploy Dev run is visible", "intervening": []}
    deployed_created = str(deployed.get("createdAt") or "")
    deployed_finished = str(deployed.get("updatedAt") or "")
    intervening = [
        {
            "runId": str(run.get("databaseId") or ""),
            "headSha": str(run.get("headSha") or ""),
            "event": str(run.get("event") or ""),
            "status": str(run.get("status") or ""),
            "conclusion": str(run.get("conclusion") or ""),
            "createdAt": str(run.get("createdAt") or ""),
            "updatedAt": str(run.get("updatedAt") or ""),
        }
        for run in runs
        if run is not deployed
        and (str(run.get("createdAt") or "") > deployed_created or str(run.get("updatedAt") or "") > deployed_finished)
    ]
    return {"ok": True, "deployed": deployed, "intervening": intervening}


def _gh(*argv: str) -> str:
    done = subprocess.run(["gh", *argv], capture_output=True, text=True, check=False, timeout=90)
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip()[:400] or f"gh {' '.join(argv[:2])} failed")
    return done.stdout


def deploy_runs(limit: int = 50) -> list[dict[str, Any]]:
    """Every recent ``Deploy Dev`` run, on any ref and any status.

    No ``--branch`` filter: that filters by the workflow ref, and a ``workflow_dispatch`` against a
    different ref still deploys the ``dev`` environment, so a branch-scoped scan can miss a run that
    changed the build under a suite.
    """
    out = _gh("run", "list", "--workflow", "Deploy Dev", "--limit", str(limit), "--json", _RUN_FIELDS)
    rows = json.loads(out or "[]")
    return rows if isinstance(rows, list) else []


def deployment_identity(app_url: str) -> dict[str, Any]:
    """Which commit the deployment now serving ``app_url`` was published from, and what else tried.

    The eligible deployment is the newest green ``push`` run: its ``headSha`` IS the checkout the
    workflow deployed. A green ``workflow_dispatch`` is refused (``ok: False``), and every run
    created or finished after the deployed run is reported as ``intervening`` whatever its status or
    ref, so the gate can refuse a stamp that a newer publish could have invalidated.
    """
    try:
        runs = deploy_runs()
    except Exception as exc:  # noqa: BLE001 - the identity is recorded, and its absence is recorded too
        return {"ok": False, "refused": f"{type(exc).__name__}: {exc}", "intervening": []}
    if not runs:
        return {"ok": False, "refused": "no Deploy Dev runs are visible", "intervening": []}
    selected = select_deployment(runs)
    if not selected.get("ok"):
        return {"ok": False, "refused": selected.get("refused") or "no green deploy", "intervening": []}
    latest = selected["deployed"]
    origin = (urlsplit(app_url).netloc or app_url).lower()
    if origin not in str(latest.get("url", "")).lower() and "dev" not in origin:
        return {
            "ok": False,
            "refused": f"the Deploy Dev run does not name {app_url}: {latest}",
            "intervening": selected["intervening"],
        }
    head_sha = str(latest.get("headSha") or "")
    return {
        "ok": True,
        "runId": str(latest.get("databaseId") or ""),
        "headSha": head_sha,
        # A push run's resolved checkout IS its headSha (deploy-dev.yml feeds PUSH_SHA to
        # checkout-ref); only push runs are eligible, so this is never a guessed dispatch ref.
        "resolvedSha": head_sha,
        "deployedAt": str(latest.get("updatedAt") or ""),
        "createdAt": str(latest.get("createdAt") or ""),
        "url": str(latest.get("url") or ""),
        "event": str(latest.get("event") or ""),
        "intervening": selected["intervening"],
    }
