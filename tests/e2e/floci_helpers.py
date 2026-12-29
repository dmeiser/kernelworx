# cspell:ignore chdir kw tfstate worktrees
from __future__ import annotations

import functools
import json
import os
import subprocess
import urllib.parse
from collections.abc import Generator, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from playwright.sync_api import Page

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
AXE_TAGS: list[str] = ["wcag2a", "wcag2aa", "wcag2aaa", "wcag21a", "wcag21aa", "wcag21aaa"]


def seg(value: str) -> str:
    """URL-encode a single path segment."""
    return urllib.parse.quote(value, safe="")


def is_loopback_endpoint(url: str) -> bool:
    """Return True when *url* points to a loopback host."""
    if not url:
        return False
    candidate = url if "://" in url else f"http://{url}"
    return (urllib.parse.urlparse(candidate).hostname or "").lower() in LOOPBACK_HOSTS


def extract_tofu_output_values(payload: Any) -> dict[str, Any]:
    """Extract plain ``{name: value}`` entries from a ``tofu output -json`` mapping."""
    if not isinstance(payload, dict):
        return {}
    return {key: entry.get("value") for key, entry in payload.items() if isinstance(entry, dict) and "value" in entry}


@functools.lru_cache(maxsize=1)
def floci_stack_outputs() -> dict[str, Any]:
    """Resolve OpenTofu outputs for the local Floci stack, falling back to tfstate files."""
    floci_dir = REPO_ROOT / "tofu" / "application" / "environments" / "floci"
    try:
        proc = subprocess.run(
            ["tofu", f"-chdir={floci_dir}", "output", "-json"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            outputs = extract_tofu_output_values(json.loads(proc.stdout))
            if outputs:
                return outputs
    except OSError, subprocess.TimeoutExpired, ValueError:
        pass

    candidates = [floci_dir / "terraform.tfstate"]
    candidates.extend(REPO_ROOT.parent.glob("*/tofu/application/environments/floci/terraform.tfstate"))
    existing = sorted((p for p in candidates if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    for state_path in existing:
        try:
            raw = json.loads(state_path.read_text(encoding="utf-8"))
            outputs = extract_tofu_output_values(raw.get("outputs"))
            if outputs:
                return outputs
        except OSError, ValueError:
            continue
    return {}


def resolve_table_name(logical_name: str, *, region: str, endpoint: str) -> str:
    """Resolve a physical DynamoDB table name from env overrides, Floci outputs, or naming conventions."""
    explicit = os.getenv(f"{logical_name.upper()}_TABLE_NAME", "").strip()
    if explicit:
        return explicit
    dashed = logical_name.replace("_", "-")
    for env_key, token in (("CATALOGS_TABLE_NAME", "-catalogs-"), ("UNITS_TABLE_NAME", "-units-")):
        sibling = os.getenv(env_key, "").strip()
        if token in sibling:
            return sibling.replace(token, f"-{dashed}-", 1)
    region_abbrev = "".join(part[0] for part in region.split("-") if part)
    if is_loopback_endpoint(endpoint):
        outputs = floci_stack_outputs()
        table_names = outputs.get("table_names")
        if isinstance(table_names, dict) and table_names.get(logical_name):
            return str(table_names[logical_name])
        output_key = f"{logical_name}_table_name"
        if outputs.get(output_key):
            return str(outputs[output_key])
        return f"kernelworx-{dashed}-{region_abbrev}-floci"
    base_url = os.getenv("E2E_BASE_URL", "https://dev.kernelworx.app")
    host = (urllib.parse.urlparse(base_url).hostname or "").lower()
    if host in ("kernelworx.app", "www.kernelworx.app"):
        environment = "prod"
    elif not host or host == "localhost" or host.endswith(".localhost"):
        environment = "dev"
    else:
        environment = host.split(".")[0]
    return f"kernelworx-{dashed}-{region_abbrev}-{environment}"


def ddb_table(logical_name: str) -> Any:
    """Return a boto3 DynamoDB Table resource for *logical_name*."""
    region = os.getenv("AWS_REGION") or os.getenv("TEST_REGION") or "us-east-1"
    endpoint = os.getenv("AWS_ENDPOINT_URL", "").strip()
    table_name = resolve_table_name(logical_name, region=region, endpoint=endpoint)
    kwargs: dict[str, str] = {"region_name": region}
    if is_loopback_endpoint(endpoint):
        kwargs.update(endpoint_url=endpoint, aws_access_key_id="test", aws_secret_access_key="test")
    return boto3.resource("dynamodb", **kwargs).Table(table_name)


def browser_id_token(page: Page) -> str:
    """Read the active Cognito ID token from browser localStorage."""
    token = page.evaluate(
        """() => {
            const keys = Object.keys(window.localStorage);
            const lastAuthKey = keys.find(k => k.endsWith('.LastAuthUser'));
            if (!lastAuthKey) return '';
            const prefix = lastAuthKey.slice(0, -'.LastAuthUser'.length);
            const username = window.localStorage.getItem(lastAuthKey);
            return window.localStorage.getItem(`${prefix}.${username}.idToken`) || '';
        }"""
    )
    assert isinstance(token, str) and token, "Missing Cognito idToken in browser localStorage"
    return token


def browser_api_fetch(
    page: Page,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    """Execute an authenticated ``fetch`` inside the browser context."""
    token = browser_id_token(page)
    result = page.evaluate(
        """async ({ method, path, body, token }) => {
            const headers = {
                Authorization: `Bearer ${token}`,
                'X-Requested-With': 'fetch',
            };
            const init = { method, headers };
            if (body !== null) {
                headers['Content-Type'] = 'application/json';
                init.body = JSON.stringify(body);
            }
            const res = await fetch(path, init);
            const text = await res.text();
            let parsed = text;
            try {
                parsed = JSON.parse(text);
            } catch {
                // Return raw text for non-JSON responses.
            }
            return { status: res.status, body: parsed };
        }""",
        {"method": method, "path": path, "body": body, "token": token},
    )
    return int(result["status"]), result["body"]


def assert_uc_tab_path_and_no_history_cache(page: Page, expected_path: str) -> None:
    """Assert the browser pathname matches *expected_path* and HTMX history cache is empty."""
    actual_path = page.evaluate("() => window.location.pathname")
    assert actual_path == expected_path, f"Expected pathname {expected_path!r}, got {actual_path!r}"
    history_cache = page.evaluate("() => window.sessionStorage.getItem('htmx-history-cache')")
    assert history_cache in (None, ""), f"Unexpected htmx-history-cache content: {history_cache!r}"


def load_axe_source() -> str:
    """Load axe-core source text from the repo or sibling worktrees."""
    candidates = [REPO_ROOT / "frontend" / "node_modules" / "axe-core" / "axe.min.js"]
    candidates.extend(sorted(REPO_ROOT.parent.glob("*/frontend/node_modules/axe-core/axe.min.js")))
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    raise AssertionError("axe-core/axe.min.js not found in repo or sibling worktrees")


def run_axe_aaa(page: Page, selector: str | None = None) -> list[dict[str, Any]]:
    """Run axe-core WCAG 2.1 AAA checks directly via eval (compatible with script-src 'self')."""
    axe_source = load_axe_source()
    page.evaluate(axe_source)
    result = page.evaluate(
        """async ({ tags, selector }) => {
            const root = selector ? document.querySelector(selector) : document;
            if (!root) {
                throw new Error(`Axe target selector not found: ${selector}`);
            }
            const report = await window.axe.run(root, {
                runOnly: { type: 'tag', values: tags },
            });
            return report.violations.map((v) => ({
                id: v.id,
                impact: v.impact,
                help: v.help,
                nodes: v.nodes.slice(0, 5).map((n) => ({
                    target: n.target,
                    failureSummary: n.failureSummary,
                })),
            }));
        }""",
        {"tags": AXE_TAGS, "selector": selector},
    )
    return list(result)


# ---------------------------------------------------------------------------
# Zero-scan partition teardown helpers
# ---------------------------------------------------------------------------


def query_partition(table: Any, **query_kwargs: Any) -> Generator[dict[str, Any], None, None]:
    """Yield every item from a DynamoDB Query call across all pages (never scans)."""
    last_key: dict[str, Any] | None = None
    while True:
        if last_key is not None:
            query_kwargs["ExclusiveStartKey"] = last_key
        response = table.query(**query_kwargs)
        yield from response.get("Items", [])
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return


def idem_pk(actor_id: str, op: str, scope: str) -> str:
    """Build the canonical idempotency partition key matching ``src/storage/uow.py``."""
    return f"IDEM#{actor_id}#{op}#{scope}"


def delete_event_lookups(event_ids: Iterable[str], *, ledger: Any | None = None) -> None:
    """Delete ``EVENT_LOOKUP#<id>`` pointer items by exact primary key."""
    table = ledger if ledger is not None else ddb_table("unit_campaign_ledger")
    for event_id in dict.fromkeys(event_ids):
        if not event_id:
            continue
        pk = event_id if event_id.startswith("EVENT_LOOKUP#") else f"EVENT_LOOKUP#{event_id}"
        table.delete_item(Key={"pk": pk, "sk": "POINTER"})


def delete_we_owe_lookups(we_owe_ids: Iterable[str], *, ledger: Any | None = None) -> None:
    """Delete ``WE_OWE_LOOKUP#<id>`` pointer items by exact primary key."""
    table = ledger if ledger is not None else ddb_table("unit_campaign_ledger")
    for we_owe_id in dict.fromkeys(we_owe_ids):
        if not we_owe_id:
            continue
        pk = we_owe_id if we_owe_id.startswith("WE_OWE_LOOKUP#") else f"WE_OWE_LOOKUP#{we_owe_id}"
        table.delete_item(Key={"pk": pk, "sk": "POINTER"})


def delete_scout_commits(profile_ids: Iterable[str], *, ledger: Any | None = None) -> None:
    """Delete every item in ``SCOUT_COMMIT#<profile_id>`` partitions without scanning."""
    table = ledger if ledger is not None else ddb_table("unit_campaign_ledger")
    for profile_id in dict.fromkeys(profile_ids):
        if not profile_id:
            continue
        pk = profile_id if profile_id.startswith("SCOUT_COMMIT#") else f"SCOUT_COMMIT#{profile_id}"
        for row in query_partition(table, KeyConditionExpression=Key("pk").eq(pk)):
            table.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})


def delete_idem_keys(idem_pks: Iterable[str], *, ledger: Any | None = None) -> None:
    """Delete ``IDEM#...`` records by exact partition key and ``sk='IDEM'``."""
    table = ledger if ledger is not None else ddb_table("unit_campaign_ledger")
    for pk in dict.fromkeys(idem_pks):
        if not pk:
            continue
        normalized = pk if pk.startswith("IDEM#") else f"IDEM#{pk}"
        table.delete_item(Key={"pk": normalized, "sk": "IDEM"})


def delete_unit_campaign_tree(
    uc_id: str,
    *,
    fallback_join_code: str = "",
    units: Any | None = None,
    ledger: Any | None = None,
) -> None:
    """Delete a ``UC#<id>`` partition across ``units`` and ``unit_campaign_ledger``, plus lookup pointers."""
    units_tbl = units if units is not None else ddb_table("units")
    ledger_tbl = ledger if ledger is not None else ddb_table("unit_campaign_ledger")
    join_codes: set[str] = {fallback_join_code} if fallback_join_code else set()
    uc_meta = units_tbl.get_item(Key={"pk": uc_id, "sk": "METADATA"}).get("Item")
    if uc_meta and uc_meta.get("joinCode"):
        join_codes.add(str(uc_meta["joinCode"]))
    for join_code in join_codes:
        units_tbl.delete_item(Key={"pk": f"JOIN#{join_code}", "sk": "POINTER"})

    for item in query_partition(units_tbl, KeyConditionExpression=Key("pk").eq(uc_id)):
        sk = str(item["sk"])
        if sk.startswith("MEMBER#") and item.get("campaignId"):
            units_tbl.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{item['campaignId']}", "sk": "GUARD"})
        units_tbl.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})

    for row in query_partition(ledger_tbl, KeyConditionExpression=Key("pk").eq(uc_id)):
        sk = str(row["sk"])
        if sk.startswith("EVENT#"):
            ledger_tbl.delete_item(Key={"pk": f"EVENT_LOOKUP#{sk}", "sk": "POINTER"})
        elif sk.startswith("WE_OWE#"):
            ledger_tbl.delete_item(Key={"pk": f"WE_OWE_LOOKUP#{sk}", "sk": "POINTER"})
        ledger_tbl.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})


def delete_unit_tree(
    unit_id: str,
    *,
    units: Any | None = None,
    ledger: Any | None = None,
) -> None:
    """Delete a ``UNIT#<id>`` partition, its invite pointers, and all child Unit Campaigns."""
    units_tbl = units if units is not None else ddb_table("units")
    ledger_tbl = ledger if ledger is not None else ddb_table("unit_campaign_ledger")
    for item in query_partition(units_tbl, KeyConditionExpression=Key("pk").eq(unit_id)):
        sk = str(item["sk"])
        if sk.startswith("INVITE#") and item.get("inviteCode"):
            units_tbl.delete_item(Key={"pk": f"INVITE#{item['inviteCode']}", "sk": "POINTER"})
        elif sk.startswith("CAMPAIGN#") and item.get("unitCampaignId"):
            delete_unit_campaign_tree(
                str(item["unitCampaignId"]),
                fallback_join_code=str(item.get("joinCode") or ""),
                units=units_tbl,
                ledger=ledger_tbl,
            )
        units_tbl.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})


def delete_profile_tree(
    profile_id: str,
    *,
    owner_account_id: str | None = None,
    profiles: Any | None = None,
    campaigns: Any | None = None,
    orders: Any | None = None,
    shares: Any | None = None,
    invites: Any | None = None,
    units: Any | None = None,
    ledger: Any | None = None,
) -> None:
    """Delete a profile and all partition-keyed dependents (campaigns, orders, shares, invites, commits)."""
    units_tbl = units if units is not None else ddb_table("units")
    ledger_tbl = ledger if ledger is not None else ddb_table("unit_campaign_ledger")
    campaigns_tbl = campaigns if campaigns is not None else ddb_table("campaigns")
    orders_tbl = orders if orders is not None else ddb_table("orders")
    shares_tbl = shares if shares is not None else ddb_table("shares")
    invites_tbl = invites if invites is not None else ddb_table("invites")

    delete_scout_commits([profile_id], ledger=ledger_tbl)

    for share in query_partition(shares_tbl, KeyConditionExpression=Key("profileId").eq(profile_id)):
        shares_tbl.delete_item(Key={"profileId": share["profileId"], "targetAccountId": share["targetAccountId"]})

    for invite in query_partition(
        invites_tbl,
        IndexName="profileId-index",
        KeyConditionExpression=Key("profileId").eq(profile_id),
    ):
        invites_tbl.delete_item(Key={"inviteCode": invite["inviteCode"]})

    for campaign in query_partition(campaigns_tbl, KeyConditionExpression=Key("profileId").eq(profile_id)):
        campaign_id = campaign["campaignId"]
        units_tbl.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{campaign_id}", "sk": "GUARD"})
        for order in query_partition(orders_tbl, KeyConditionExpression=Key("campaignId").eq(campaign_id)):
            orders_tbl.delete_item(Key={"campaignId": order["campaignId"], "orderId": order["orderId"]})
        campaigns_tbl.delete_item(Key={"profileId": campaign["profileId"], "campaignId": campaign_id})

    for member in query_partition(
        units_tbl,
        IndexName="profileId-unitCampaignId-index",
        KeyConditionExpression=Key("profileId").eq(profile_id),
    ):
        if member.get("campaignId"):
            units_tbl.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{member['campaignId']}", "sk": "GUARD"})
        units_tbl.delete_item(Key={"pk": member["pk"], "sk": member["sk"]})

    for row in query_partition(
        ledger_tbl,
        IndexName="profileId-sk-index",
        KeyConditionExpression=Key("profileId").eq(profile_id),
    ):
        ledger_tbl.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})

    profiles_tbl = profiles if profiles is not None else ddb_table("profiles")
    if owner_account_id:
        profiles_tbl.delete_item(Key={"ownerAccountId": owner_account_id, "profileId": profile_id})
    else:
        for row in query_partition(
            profiles_tbl,
            IndexName="profileId-index",
            KeyConditionExpression=Key("profileId").eq(profile_id),
        ):
            profiles_tbl.delete_item(Key={"ownerAccountId": row["ownerAccountId"], "profileId": row["profileId"]})


def delete_catalog(catalog_id: str, *, catalogs: Any | None = None) -> None:
    """Delete a catalog row by exact ``catalogId``."""
    catalogs_tbl = catalogs if catalogs is not None else ddb_table("catalogs")
    catalogs_tbl.delete_item(Key={"catalogId": catalog_id})


@dataclass
class CleanupTracker:
    """Tracks resources created during a single E2E test for deterministic zero-scan teardown."""

    unit_ids: list[str] = field(default_factory=list)
    unit_campaign_ids: list[str] = field(default_factory=list)
    profiles: list[tuple[str, str | None]] = field(default_factory=list)
    catalog_ids: list[str] = field(default_factory=list)
    event_ids: list[str] = field(default_factory=list)
    we_owe_ids: list[str] = field(default_factory=list)
    idem_pks: list[str] = field(default_factory=list)

    def track_unit(self, unit_id: str) -> str:
        self.unit_ids.append(unit_id)
        return unit_id

    def track_unit_campaign(self, uc_id: str) -> str:
        self.unit_campaign_ids.append(uc_id)
        return uc_id

    def track_profile(self, profile_id: str, owner_account_id: str | None = None) -> str:
        self.profiles.append((profile_id, owner_account_id))
        return profile_id

    def track_catalog(self, catalog_id: str) -> str:
        self.catalog_ids.append(catalog_id)
        return catalog_id

    def track_event(self, event_id: str) -> str:
        self.event_ids.append(event_id)
        return event_id

    def track_we_owe(self, we_owe_id: str) -> str:
        self.we_owe_ids.append(we_owe_id)
        return we_owe_id

    def track_idem(self, pk: str) -> str:
        self.idem_pks.append(pk)
        return pk

    def teardown(self) -> None:
        """Delete all tracked partitions and lookup pointers without scanning any table."""
        units = ddb_table("units")
        ledger = ddb_table("unit_campaign_ledger")
        campaigns = ddb_table("campaigns")
        orders = ddb_table("orders")
        shares = ddb_table("shares")
        invites = ddb_table("invites")
        profiles_tbl = ddb_table("profiles")
        catalogs = ddb_table("catalogs")

        if self.event_ids:
            delete_event_lookups(self.event_ids, ledger=ledger)
        if self.we_owe_ids:
            delete_we_owe_lookups(self.we_owe_ids, ledger=ledger)
        if self.idem_pks:
            delete_idem_keys(self.idem_pks, ledger=ledger)
        for unit_id in reversed(self.unit_ids):
            delete_unit_tree(unit_id, units=units, ledger=ledger)
        for uc_id in reversed(self.unit_campaign_ids):
            delete_unit_campaign_tree(uc_id, units=units, ledger=ledger)
        for profile_id, owner_account_id in reversed(self.profiles):
            delete_profile_tree(
                profile_id,
                owner_account_id=owner_account_id,
                profiles=profiles_tbl,
                campaigns=campaigns,
                orders=orders,
                shares=shares,
                invites=invites,
                units=units,
                ledger=ledger,
            )
        for catalog_id in reversed(self.catalog_ids):
            delete_catalog(catalog_id, catalogs=catalogs)
