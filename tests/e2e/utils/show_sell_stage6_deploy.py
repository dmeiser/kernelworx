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
  independently resolved ref (``scripts/dev_deploy_gate.py resolve-ref``), so the run's ``headSha``
  does not name what was deployed. The resolved SHA is read from the GitHub ``dev`` deployment's
  recorded ``sha``; dispatch evidence without it is refused rather than trusted.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any
from urllib.parse import urlsplit

_RUN_FIELDS = "databaseId,headSha,updatedAt,createdAt,url,event,status,conclusion"


def select_deployment(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick the deployed (newest green) run and every run created after it, whatever its status.

    ``runs`` must be newest-first ``gh run list`` rows. The deployed run is the newest ``completed``
    + ``success`` run; every run created after it - pending, failed, or a later success - is
    intervening: it could have changed ``dev`` while the suite ran, so its presence invalidates a
    stamp that claims the deployed build served the whole run.
    """
    deployed: dict[str, Any] | None = None
    deployed_index = -1
    for index, run in enumerate(runs):
        if str(run.get("status") or "") == "completed" and str(run.get("conclusion") or "") == "success":
            deployed, deployed_index = run, index
            break
    if deployed is None:
        return {"ok": False, "refused": "no completed successful Deploy Dev run is visible", "intervening": []}
    intervening = [
        {
            "runId": str(run.get("databaseId") or ""),
            "headSha": str(run.get("headSha") or ""),
            "event": str(run.get("event") or ""),
            "status": str(run.get("status") or ""),
            "conclusion": str(run.get("conclusion") or ""),
            "createdAt": str(run.get("createdAt") or ""),
        }
        for run in runs[:deployed_index]
    ]
    return {
        "ok": True,
        "deployed": deployed,
        "intervening": intervening,
    }


def _gh(*argv: str) -> str:
    done = subprocess.run(["gh", *argv], capture_output=True, text=True, check=False, timeout=90)
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip()[:400] or f"gh {' '.join(argv[:2])} failed")
    return done.stdout


def deploy_runs(limit: int = 25) -> list[dict[str, Any]]:
    """Every recent ``Deploy Dev`` run on ``dev``, any status (never success-only)."""
    out = _gh(
        "run",
        "list",
        "--workflow",
        "Deploy Dev",
        "--branch",
        "dev",
        "--limit",
        str(limit),
        "--json",
        _RUN_FIELDS,
    )
    rows = json.loads(out or "[]")
    return rows if isinstance(rows, list) else []


def _dev_deployment_sha(created_not_before: str) -> str:
    """The resolved checkout SHA the ``dev`` environment most recently deployed (GitHub deployment)."""
    out = _gh("api", "repos/dmeiser/kernelworx/deployments?environment=dev&per_page=25")
    rows = json.loads(out or "[]")
    for row in rows if isinstance(rows, list) else []:
        if str(row.get("created_at") or "") >= created_not_before and row.get("sha"):
            return str(row["sha"])
    return ""


def deployment_identity(app_url: str) -> dict[str, Any]:
    """Which commit the deployment now serving ``app_url`` was published from, and what else tried.

    Returns the newest green ``Deploy Dev`` run's identity plus ``intervening`` (runs created after
    it, any status) and, for ``workflow_dispatch`` runs, ``resolvedSha`` - the checkout the workflow
    actually deployed, read from the GitHub ``dev`` deployment. Dispatch evidence without a
    resolved SHA is refused (``ok: False``), never trusted by workflow ``headSha``.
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
    event = str(latest.get("event") or "")
    identity: dict[str, Any] = {
        "ok": True,
        "runId": str(latest.get("databaseId") or ""),
        "headSha": str(latest.get("headSha") or ""),
        "deployedAt": str(latest.get("updatedAt") or ""),
        "createdAt": str(latest.get("createdAt") or ""),
        "url": str(latest.get("url") or ""),
        "event": event,
        "intervening": selected["intervening"],
    }
    if event == "workflow_dispatch":
        try:
            resolved = _dev_deployment_sha(str(latest.get("createdAt") or ""))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "refused": f"manual-dispatch resolved checkout unreadable: {exc}", **identity, "intervening": selected["intervening"]}
        if not resolved:
            return {
                "ok": False,
                "refused": "manual-dispatch deploy evidence without a resolved checkout SHA",
                **identity,
                "intervening": selected["intervening"],
            }
        identity["resolvedSha"] = resolved
    else:
        identity["resolvedSha"] = identity["headSha"]
    return identity
