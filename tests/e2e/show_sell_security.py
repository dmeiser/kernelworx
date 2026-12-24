"""Thin facade for the Show & Sell security walk (WORK-794 Order 2a).

The shared core lives in show_sell_security_core.py and the six lanes in show_sell_security_<lane>.py. This module keeps `main` and the lane runner table, and re-exports the surface the unit importers reach through `tests.e2e.show_sell_security` (e.g. `sec._wait_board_state`, `sec._TOKENS`, `sec.time`, `sec.api`).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from tests.e2e.show_sell_security_auth import run_auth_lane
from tests.e2e.show_sell_security_authp import run_authp_lane
from tests.e2e.show_sell_security_core import (
    _TOKENS,
    IAM_DENIED_TABLES,
    _delete_catalog_after_sweep,
    _wait_board_state,
    amendment_b_inventories,
    extra_sweep_tokens,
)
from tests.e2e.show_sell_security_idemp import run_idemp_lane
from tests.e2e.show_sell_security_limits import limits_teardown, run_limits_lane
from tests.e2e.show_sell_security_preflight import preflight_teardown, run_preflight_lane
from tests.e2e.show_sell_security_race import run_race_lane
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_inventory_support as stage2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.e2e.show_sell_security")
    parser.add_argument("--app", default=os.environ.get("SS_APP_URL", "https://dev.kernelworx.app"))
    parser.add_argument("--evidence", default="test-results/stage6-security")
    parser.add_argument(
        "--lane",
        choices=("auth", "authp", "race", "idemp", "limits", "preflight", "all"),
        default="all",
        help="which leaf lane to run: 6.3.1 auth, 6.3.2 authp, 6.3.3 race, 6.3.4 idemp, 6.4.1 limits, or all",
    )
    parser.add_argument("--keep", action="store_true", help="leave the rows for diagnosis")
    args = parser.parse_args(argv)
    runners = {
        "auth": run_auth_lane,
        "authp": run_authp_lane,
        "race": run_race_lane,
        "idemp": run_idemp_lane,
        "limits": run_limits_lane,
        "preflight": run_preflight_lane,
    }
    exit_code = 0
    for name in ("auth", "authp", "race", "idemp", "limits", "preflight"):
        if args.lane not in (name, "all"):
            continue
        try:
            record = runners[name](args.app, Path(args.evidence), args.keep)
        except Exception as exc:  # a lane reports its stop in words
            traceback.print_exc()
            print(f"[stage6-security:{name}] STOPPED: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        exit_code = max(exit_code, _report_lane(record, name))
    return exit_code


def _report_lane(record: dict[str, Any], name: str) -> int:
    rows = record["rows"]
    failures = [row for row in rows if row["pass"] is not True]
    print(
        f"[stage6-security:{name}] {len(rows) - len(failures)}/{len(rows)} probe rows pass (DATA_ID {record['dataId']})"
    )
    for row in failures[:20]:
        print(f"  FAIL {row['acceptance']} {row['field']} as {row['actor']}: {row['observed']} {row['detail'][:120]}")
    if record.get("canaryDisturbed"):
        print(f"[stage6-security:{name}] CLEANUP DISTURBED THE STANDING FIXTURE", file=sys.stderr)
        return 1
    cleanup = record.get("cleanup") or {}
    if cleanup and cleanup.get("verdict") not in (stage2.CLEANUP_OBSERVED, None):
        print(f"[stage6-security:{name}] CLEANUP VERDICT {cleanup.get('verdict')}", file=sys.stderr)
        return 1
    post = record.get("postTeardown") or {}
    if post and post.get("verdict") not in {"cleared", "cleared-unverified"}:
        print(f"[stage6-security:{name}] POST-TEARDOWN READ-BACK {post.get('verdict')}", file=sys.stderr)
        return 1
    if (
        post
        and post.get("verdict") == "cleared-unverified"
        and (
            not post.get("retainedByDesign")
            or not IAM_DENIED_TABLES <= {str(entry.get("table")) for entry in post.get("deniedTables") or []}
            or any(entry.get("written") and not entry.get("keyPrefixes") for entry in post.get("deniedTables") or [])
        )
    ):
        print(f"[stage6-security:{name}] POST-TEARDOWN enumeration incomplete (Amendment B)", file=sys.stderr)
        return 1
    if failures:
        return 1
    print(
        f"[stage6-security:{name}] NOT_RUN items remain on this card; see {name}.md — the leaf is not closed by this run"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = [
    "main",
    "time",
    "api",
    "IAM_DENIED_TABLES",
    "_TOKENS",
    "_delete_catalog_after_sweep",
    "_wait_board_state",
    "amendment_b_inventories",
    "extra_sweep_tokens",
    "limits_teardown",
    "preflight_teardown",
    "run_auth_lane",
    "run_authp_lane",
    "run_race_lane",
    "run_idemp_lane",
    "run_limits_lane",
    "run_preflight_lane",
]
