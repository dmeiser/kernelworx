from __future__ import annotations

import json
import subprocess
from typing import Any
from urllib.parse import urlsplit

_RUN_FIELDS = "databaseId,headSha,updatedAt,createdAt,url,event,status,conclusion"


def select_deployment(runs: list[dict[str, Any]]) -> dict[str, Any]:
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
    out = _gh("run", "list", "--workflow", "Deploy Dev", "--limit", str(limit), "--json", _RUN_FIELDS)
    rows = json.loads(out or "[]")
    return rows if isinstance(rows, list) else []


def deployment_identity(app_url: str) -> dict[str, Any]:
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
        "resolvedSha": head_sha,
        "deployedAt": str(latest.get("updatedAt") or ""),
        "createdAt": str(latest.get("createdAt") or ""),
        "url": str(latest.get("url") or ""),
        "event": str(latest.get("event") or ""),
        "intervening": selected["intervening"],
    }
