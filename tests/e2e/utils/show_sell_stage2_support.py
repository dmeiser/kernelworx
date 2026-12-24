from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

__all__ = [
    "MISSING_ENDPOINT_NOTE",
    "STAGE_TWO_DOCUMENTS",
    "STAGE_TWO_READS",
    "STAGE_TWO_SUPPORT_DOCUMENTS",
    "STAGE_TWO_WRITES",
    "adjust_input",
    "assert_cleanup_clean",
    "council_need_positions",
    "council_on_order_input",
    "custody_by_product",
    "fixture_sweep",
    "run_cleanup_step",
    "CLEANUP_BLOCKED",
    "CLEANUP_FAILED",
    "CLEANUP_OBSERVED",
    "STRICT_CLEANUP",
    "cleanup_blocked",
    "cleanup_failures",
    "cleanup_problems",
    "CleanupBlocked",
    "cleanup_row",
    "custody_sale_input",
    "fulfill_input",
    "issue_input",
    "missing_stage_two_endpoints",
    "movement_trail_violations",
    "position_arithmetic_violations",
    "StageTwoCleanupError",
    "receipt_input",
    "remove_membership_input",
    "return_input",
    "reverse_input",
    "stage_two_contract_violations",
    "sweep_verdict",
    "stage_two_fields_in_schema",
    "stage_two_selection_violations",
]

STAGE_TWO_WRITES: tuple[str, ...] = (
    "recordInventoryReceipt",
    "adjustInventory",
    "adjustCouncilOnOrder",
    "issueStockToScout",
    "returnStockFromScout",
    "fulfillIndividualOrderLine",
    "reverseIndividualOrderFulfillment",
)

STAGE_TWO_READS: tuple[str, ...] = (
    "inventoryPositions",
    "inventoryMovements",
    "scoutCustodyBalances",
    "myScoutCustody",
    "orderFulfillments",
    "unitScoutCampaignOrders",
    "createOrder",
)

MISSING_ENDPOINT_NOTE = (
    "the deployed build answers no Stage 2 endpoint, so §2.8.5 cannot run against this stack: it "
    "waits on the Stage 2 merge SHA's `Deploy Dev` run"
)


def _idempotency(key: str) -> dict[str, str]:
    return {"idempotencyKey": key}


def receipt_input(unit_campaign_id: str, product_id: str, quantity: int, *, idempotency_key: str) -> dict[str, Any]:
    return {
        "unitCampaignId": unit_campaign_id,
        "productId": product_id,
        "quantity": quantity,
        "idempotency": _idempotency(idempotency_key),
    }


def adjust_input(
    unit_campaign_id: str,
    product_id: str,
    quantity_delta: int,
    reason: str,
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    return {
        "unitCampaignId": unit_campaign_id,
        "productId": product_id,
        "quantityDelta": quantity_delta,
        "reason": reason,
        "idempotency": _idempotency(idempotency_key),
    }


def council_on_order_input(
    unit_campaign_id: str,
    product_id: str,
    quantity_delta: int,
    *,
    reason: str = "Kernel says the Council has it on order",
    idempotency_key: str = "council-on-order",
) -> dict[str, Any]:
    return {
        "unitCampaignId": unit_campaign_id,
        "productId": product_id,
        "quantityDelta": quantity_delta,
        "reason": reason,
        "idempotency": _idempotency(idempotency_key),
    }


def issue_input(
    unit_campaign_id: str,
    campaign_id: str,
    profile_id: str,
    product_id: str,
    quantity: int,
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    return {
        "unitCampaignId": unit_campaign_id,
        "campaignId": campaign_id,
        "profileId": profile_id,
        "productId": product_id,
        "quantity": quantity,
        "idempotency": _idempotency(idempotency_key),
    }


def return_input(
    unit_campaign_id: str,
    campaign_id: str,
    profile_id: str,
    items: Sequence[Mapping[str, Any]],
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    return {
        "unitCampaignId": unit_campaign_id,
        "campaignId": campaign_id,
        "profileId": profile_id,
        "items": [dict(item) for item in items],
        "idempotency": _idempotency(idempotency_key),
    }


def fulfill_input(
    order_id: str,
    line_item_id: str,
    quantity: int,
    version: int,
    *,
    idempotency_key: str,
    source: str = "KERNEL_STOCK",
) -> dict[str, Any]:
    return {
        "orderId": order_id,
        "lineItemId": line_item_id,
        "quantity": quantity,
        "source": source,
        "fulfillmentVersion": {"expectedVersion": version},
        "idempotency": _idempotency(idempotency_key),
    }


def reverse_input(order_id: str, fulfillment_id: str, version: int, *, idempotency_key: str) -> dict[str, Any]:
    return {
        "orderId": order_id,
        "fulfillmentId": fulfillment_id,
        "fulfillmentVersion": {"expectedVersion": version},
        "idempotency": _idempotency(idempotency_key),
    }


def remove_membership_input(
    unit_campaign_id: str,
    campaign_id: str,
    membership_version: int,
    guard_version: int,
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    return {
        "unitCampaignId": unit_campaign_id,
        "campaignId": campaign_id,
        "membershipVersion": {"expectedVersion": membership_version},
        "guardVersion": {"expectedVersion": guard_version},
        "idempotency": _idempotency(idempotency_key),
    }


def custody_sale_input(
    profile_id: str,
    campaign_id: str,
    product_id: str,
    quantity: int,
    customer_name: str,
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    return {
        "profileId": profile_id,
        "campaignId": campaign_id,
        "customerName": customer_name,
        "orderDate": "2026-11-07T08:00:00Z",
        "paymentMethod": "Cash",
        "lineItems": [{"productId": product_id, "quantity": quantity}],
        "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
        "idempotencyKey": idempotency_key,
    }


def share_read_input(profile_id: str, target_account_email: str) -> dict[str, Any]:
    return {
        "profileId": profile_id,
        "targetAccountEmail": target_account_email,
        "permissions": ["READ"],
    }


def revoke_share_input(profile_id: str, target_account_id: str) -> dict[str, Any]:
    return {"profileId": profile_id, "targetAccountId": target_account_id}


def deactivate_unit_campaign_input(unit_campaign_id: str, version: int, *, idempotency_key: str) -> dict[str, Any]:
    return {
        "unitCampaignId": unit_campaign_id,
        "isActive": False,
        "version": {"expectedVersion": version},
        "idempotency": _idempotency(idempotency_key),
    }


STRICT_CLEANUP = os.environ.get("SS_STRICT_CLEANUP", "").strip() not in ("", "0", "false", "no")

CLEANUP_OBSERVED = "observed"
CLEANUP_BLOCKED = "blocked"
CLEANUP_FAILED = "failed"

QA_FIXTURE_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "qa_fixture.py"


class StageTwoCleanupError(AssertionError): ...


def cleanup_row(acceptance: str, summary: str, result: str = CLEANUP_OBSERVED) -> dict[str, str]:
    assert result in (CLEANUP_OBSERVED, CLEANUP_BLOCKED, CLEANUP_FAILED), f"unknown cleanup result {result!r}"
    return {"acceptance": acceptance, "result": result, "summary": summary}


def cleanup_failures(rows: Iterable[Mapping[str, str]]) -> list[str]:
    return [
        f"{row.get('acceptance', '?')}: {row.get('summary', '')}" for row in rows if row.get("result") == CLEANUP_FAILED
    ]


def cleanup_problems(rows: Iterable[Mapping[str, str]]) -> list[str]:
    return [
        f"{row.get('acceptance', '?')}: {row.get('summary', '')}"
        for row in rows
        if row.get("result") != CLEANUP_OBSERVED
    ]


def cleanup_blocked(rows: Iterable[Mapping[str, str]]) -> list[str]:
    return [
        f"{row.get('acceptance', '?')}: {row.get('summary', '')}"
        for row in rows
        if row.get("result") == CLEANUP_BLOCKED
    ]


class CleanupBlocked(RuntimeError): ...


def run_cleanup_step(acceptance: str, action: Callable[[], str]) -> dict[str, str]:
    try:
        return cleanup_row(acceptance, action())
    except CleanupBlocked as exc:
        return cleanup_row(acceptance, f"{type(exc).__name__}: {exc}", result=CLEANUP_BLOCKED)
    except Exception as exc:  # noqa: BLE001 - a failed cleanup step is a verdict, never a crash mid-teardown
        return cleanup_row(acceptance, f"{type(exc).__name__}: {exc}", result=CLEANUP_FAILED)


def assert_cleanup_clean(rows: Iterable[Mapping[str, str]], *, strict: bool | None = None) -> None:
    if strict is None:
        strict = STRICT_CLEANUP
    failures = cleanup_failures(rows)
    blocked = cleanup_blocked(rows) if strict else []
    problems = failures + blocked
    if problems:
        raise StageTwoCleanupError(f"{len(problems)} §2.8.7 cleanup step(s) not met: " + "; ".join(problems))


LANE_TOKEN_KINDS: tuple[str, ...] = ("data-id", "unit", "unit-campaign", "campaign", "profile", "order", "join-code")


def fixture_sweep(tokens: Sequence[str]) -> tuple[int, list[str], list[str]]:
    argv = [sys.executable, str(QA_FIXTURE_SCRIPT), "sweep", "--yes"]
    for token in tokens:
        argv += ["--lane", token]
    done = subprocess.run(argv, capture_output=True, text=True, check=False)
    lines = [line.strip() for line in (done.stdout + done.stderr).splitlines() if line.strip()]
    blocked = [line for line in lines if line.startswith("BLOCKED")]
    return done.returncode, blocked, lines


def sweep_verdict(
    *,
    left: Sequence[str],
    failed: Sequence[str],
    unknown: Sequence[str],
    history: Sequence[str],
    blocked: Sequence[str],
    unproven: Sequence[str] = (),
    exit_code: int = 0,
    strict: bool | None = None,
) -> str:
    if strict is None:
        strict = STRICT_CLEANUP
    if left or failed or unknown:
        return CLEANUP_FAILED
    if unproven or (strict and (history or blocked)):
        return CLEANUP_BLOCKED
    if exit_code != 0 and not (left or failed or unknown or history or blocked):
        return CLEANUP_FAILED
    return CLEANUP_OBSERVED


_POSITIONS = """
query StageTwoPositions($unitCampaignId: ID!) {
  inventoryPositions(unitCampaignId: $unitCampaignId) {
    items {
      unitCampaignId
      productId
      kernelPhysicalQty
      soldInPossessionQty
      councilOnOrderQty
      sellableKernelQty
      assignedOpenQty
      unassignedKernelQty
      assignmentOverageQty
      withScoutQty
      totalUnitOwnedUndeliveredQty
      version
    }
    pageInfo {
      endCursor
      hasNextPage
    }
  }
}
""".strip()

_MOVEMENTS = """
query StageTwoMovements($unitCampaignId: ID!) {
  inventoryMovements(unitCampaignId: $unitCampaignId, page: {limit: 100}) {
    items {
      movementId
      productId
      movementType
      kernelPhysicalDelta
      soldPossessionDelta
      withScoutDelta
      assignedDelta
      councilOnOrderDelta
      profileId
      orderId
      fulfillmentId
      reason
      actorAccountId
      occurredAt
    }
    pageInfo {
      endCursor
      hasNextPage
    }
  }
}
""".strip()

_CUSTODY = """
query StageTwoCustody($unitCampaignId: ID!) {
  scoutCustodyBalances(unitCampaignId: $unitCampaignId, page: {limit: 100}) {
    items {
      unitCampaignId
      productId
      profileId
      campaignId
      withScoutQty
      version
    }
    pageInfo {
      endCursor
      hasNextPage
    }
  }
}
""".strip()

_MY_CUSTODY = """
query StageTwoMyCustody($unitCampaignId: ID!, $profileId: ID!) {
  myScoutCustody(unitCampaignId: $unitCampaignId, profileId: $profileId) {
    productId
    profileId
    campaignId
    withScoutQty
    version
  }
}
""".strip()

_FULFILLMENTS = """
query StageTwoFulfillments($orderId: ID!) {
  orderFulfillments(orderId: $orderId, page: {limit: 50}) {
    items {
      fulfillmentId
      orderId
      unitId
      unitCampaignId
      campaignId
      profileId
      lineItemId
      productId
      recordType
      quantity
      source
      inventoryMovementId
      reversalOfFulfillmentId
      actorAccountId
      createdAt
    }
    pageInfo {
      endCursor
      hasNextPage
    }
  }
}
""".strip()

_SCOUT_ORDERS = """
query StageTwoScoutOrders($unitCampaignId: ID!, $campaignId: ID!) {
  unitScoutCampaignOrders(unitCampaignId: $unitCampaignId, campaignId: $campaignId, page: {limit: 50}) {
    items {
      orderId
      profileId
      campaignId
      unitId
      unitCampaignId
      customerName
      fulfillmentVersion
      lineItems {
        lineItemId
        productId
        quantity
        fulfilledQuantity
      }
    }
    pageInfo {
      endCursor
      hasNextPage
    }
  }
}
""".strip()

_POSITION_BODY = (
    "unitCampaignId productId kernelPhysicalQty soldInPossessionQty councilOnOrderQty version "
    "sellableKernelQty assignedOpenQty unassignedKernelQty assignmentOverageQty withScoutQty "
    "totalUnitOwnedUndeliveredQty"
)

_WRITE_SELECTIONS: dict[str, str] = {
    "recordInventoryReceipt": _POSITION_BODY,
    "adjustInventory": _POSITION_BODY,
    "adjustCouncilOnOrder": _POSITION_BODY,
    "issueStockToScout": (
        "inventoryPosition { " + _POSITION_BODY + " } "
        "custodyBalance { unitCampaignId productId profileId campaignId withScoutQty version }"
    ),
    "returnStockFromScout": (
        "inventoryPositions { " + _POSITION_BODY + " } "
        "custodyBalances { unitCampaignId productId profileId campaignId withScoutQty version }"
    ),
    "fulfillIndividualOrderLine": (
        "order { orderId campaignId unitCampaignId fulfillmentVersion "
        "lineItems { lineItemId productId quantity fulfilledQuantity } } "
        "fulfillment { fulfillmentId orderId unitCampaignId campaignId lineItemId productId recordType quantity "
        "source inventoryMovementId actorAccountId } "
        "inventoryPosition { " + _POSITION_BODY + " }"
    ),
    "reverseIndividualOrderFulfillment": (
        "order { orderId campaignId unitCampaignId fulfillmentVersion "
        "lineItems { lineItemId productId quantity fulfilledQuantity } } "
        "reversal { fulfillmentId orderId unitCampaignId recordType quantity source inventoryMovementId "
        "reversalOfFulfillmentId actorAccountId } "
        "inventoryPosition { " + _POSITION_BODY + " }"
    ),
    "createOrder": (
        "orderId profileId campaignId unitId unitCampaignId fulfillmentVersion totalAmount "
        "lineItems { lineItemId productId quantity fulfilledQuantity }"
    ),
}

_WRITE_INPUT_TYPES: dict[str, str] = {
    "recordInventoryReceipt": "RecordInventoryReceiptInput",
    "adjustInventory": "AdjustInventoryInput",
    "adjustCouncilOnOrder": "AdjustCouncilOnOrderInput",
    "issueStockToScout": "IssueStockToScoutInput",
    "returnStockFromScout": "ReturnStockFromScoutInput",
    "fulfillIndividualOrderLine": "FulfillIndividualOrderLineInput",
    "reverseIndividualOrderFulfillment": "ReverseIndividualOrderFulfillmentInput",
    "createOrder": "CreateOrderInput",
}

_MUTATIONS: dict[str, str] = {
    field: f"mutation StageTwo{field[0].upper()}{field[1:]}($input: {input_type}!) "
    f"{{ {field}(input: $input) {{ {_WRITE_SELECTIONS[field]} }} }}"
    for field, input_type in _WRITE_INPUT_TYPES.items()
}

_CATALOG_IDENTITY = """
query StageTwoCampaignCatalog($unitCampaignId: ID!) {
  unitCampaign(unitCampaignId: $unitCampaignId) {
    unitCampaignId
    unitId
    campaignName
    catalogId
    isActive
  }
}
""".strip()

_SCOUT_CAMPAIGN_CATALOG = """
query StageTwoScoutCampaignCatalog($campaignId: ID!) {
  getCampaign(campaignId: $campaignId) {
    campaignId
    campaignName
    catalogId
    unitCampaignId
  }
}
""".strip()

_CATALOG_PRODUCTS = """
query StageTwoCatalogProducts($unitCampaignId: ID!) {
  unitCampaignCatalog(unitCampaignId: $unitCampaignId) {
    catalogId
    catalogName
    products {
      productId
      productName
      price
    }
  }
}
""".strip()

_SCOUT_CAMPAIGNS = """
query StageTwoScoutCampaigns($profileId: ID!) {
  listCampaignsByProfile(profileId: $profileId, limit: 100) {
    campaigns {
      campaignId
      campaignName
      catalogId
      unitCampaignId
      isActive
    }
  }
}
""".strip()

_MANAGED_CATALOGS = """
query StageTwoManagedCatalogs {
  listManagedCatalogs {
    catalogId
    catalogName
    catalogType
    isPublic
    products {
      productId
      productName
      price
      sortOrder
    }
  }
}
""".strip()

_ROSTER = """
query StageTwoRoster($unitCampaignId: ID!) {
  unitCampaignRoster(unitCampaignId: $unitCampaignId, page: {limit: 50}) {
    items {
      unitCampaignId
      unitId
      campaignId
      profileId
      scoutName
      campaignName
      scoutCampaignCatalogId
      status
      version
      guardVersion
    }
  }
}
""".strip()

_REMOVE_MEMBERSHIP = """
mutation StageTwoRemoveMembership($input: RemoveUnitCampaignMembershipInput!) {
  removeUnitCampaignMembership(input: $input) {
    profileId
    campaignId
    unitCampaignId
    status
    version
    guardVersion
  }
}
""".strip()


_UNIT_CAMPAIGNS = """
query StageTwoUnitCampaigns($unitId: ID!) {
  unitCampaigns(unitId: $unitId, page: {limit: 50}) {
    items {
      unitCampaignId
      unitId
      campaignName
      campaignYear
      catalogId
      joinCode
      isActive
      version
    }
  }
}
""".strip()

_MY_UNITS = """
query StageTwoMyUnits($page: PageInput) {
  myUnits(page: $page) {
    items {
      unitId
      unitType
      unitNumber
      displayName
      version
    }
  }
}
""".strip()

_SHARE_READ = """
mutation StageTwoShareRead($input: ShareProfileDirectInput!) {
  shareProfileDirect(input: $input) {
    shareId
    profileId
    targetAccountId
    permissions
  }
}
""".strip()

_SHARES = """
query StageTwoShares($profileId: ID!) {
  listSharesByProfile(profileId: $profileId) {
    shareId
    profileId
    targetAccountId
    permissions
  }
}
""".strip()

_REVOKE_SHARE = """
mutation StageTwoRevokeShare($input: RevokeShareInput!) {
  revokeShare(input: $input)
}
""".strip()

_DELETE_CAMPAIGN = """
mutation StageTwoDeleteCampaign($campaignId: ID!) {
  deleteCampaign(campaignId: $campaignId)
}
""".strip()

_DELETE_PROFILE = """
mutation StageTwoDeleteProfile($profileId: ID!) {
  deleteSellerProfile(profileId: $profileId)
}
""".strip()

_DELETE_ORDER = """
mutation StageTwoDeleteOrder($orderId: ID!) {
  deleteOrder(orderId: $orderId)
}
""".strip()

_PROFILES = """
query StageTwoProfiles($limit: Int) {
  listMyProfiles(limit: $limit) {
    profiles {
      profileId
      sellerName
      isOwner
    }
  }
}
""".strip()

_SCOUT_CAMPAIGN = """
query StageTwoScoutCampaign($campaignId: ID!) {
  getCampaign(campaignId: $campaignId) {
    campaignId
    campaignName
    isActive
  }
}
""".strip()

_DEACTIVATE_UNIT_CAMPAIGN = """
mutation StageTwoDeactivateUnitCampaign($input: UpdateUnitCampaignInput!) {
  updateUnitCampaign(input: $input) {
    unitCampaignId
    unitId
    campaignName
    isActive
    version
  }
}
""".strip()


STAGE_TWO_DOCUMENTS: dict[str, str] = {
    "inventoryPositions": _POSITIONS,
    "inventoryMovements": _MOVEMENTS,
    "scoutCustodyBalances": _CUSTODY,
    "myScoutCustody": _MY_CUSTODY,
    "orderFulfillments": _FULFILLMENTS,
    "unitScoutCampaignOrders": _SCOUT_ORDERS,
    **_MUTATIONS,
}

STAGE_TWO_SUPPORT_DOCUMENTS: dict[str, str] = {
    "campaignCatalogIdentity": _CATALOG_IDENTITY,
    "managedCatalogs": _MANAGED_CATALOGS,
    "scoutCampaignCatalog": _SCOUT_CAMPAIGN_CATALOG,
    "catalogProducts": _CATALOG_PRODUCTS,
    "scoutCampaigns": _SCOUT_CAMPAIGNS,
    "unitCampaigns": _UNIT_CAMPAIGNS,
    "myUnits": _MY_UNITS,
    "roster": _ROSTER,
    "removeMembership": _REMOVE_MEMBERSHIP,
    "shareRead": _SHARE_READ,
    "shares": _SHARES,
    "revokeShare": _REVOKE_SHARE,
    "deleteCampaign": _DELETE_CAMPAIGN,
    "deleteProfile": _DELETE_PROFILE,
    "deleteOrder": _DELETE_ORDER,
    "profiles": _PROFILES,
    "scoutCampaign": _SCOUT_CAMPAIGN,
    "deactivateUnitCampaign": _DEACTIVATE_UNIT_CAMPAIGN,
}

_BUILDERS: dict[str, tuple[Callable[..., dict[str, Any]], str]] = {
    "recordInventoryReceipt": (receipt_input, "RecordInventoryReceiptInput"),
    "adjustInventory": (adjust_input, "AdjustInventoryInput"),
    "adjustCouncilOnOrder": (council_on_order_input, "AdjustCouncilOnOrderInput"),
    "issueStockToScout": (issue_input, "IssueStockToScoutInput"),
    "returnStockFromScout": (return_input, "ReturnStockFromScoutInput"),
    "fulfillIndividualOrderLine": (fulfill_input, "FulfillIndividualOrderLineInput"),
    "reverseIndividualOrderFulfillment": (reverse_input, "ReverseIndividualOrderFulfillmentInput"),
    "createOrder": (custody_sale_input, "CreateOrderInput"),
    "removeUnitCampaignMembership": (remove_membership_input, "RemoveUnitCampaignMembershipInput"),
    "shareProfileDirect": (share_read_input, "ShareProfileDirectInput"),
    "revokeShare": (revoke_share_input, "RevokeShareInput"),
    "updateUnitCampaign": (deactivate_unit_campaign_input, "UpdateUnitCampaignInput"),
}

_SAMPLES: dict[str, dict[str, Any]] = {
    "RecordInventoryReceiptInput": receipt_input("UC#x", "PROD#x", 4, idempotency_key="k"),
    "AdjustInventoryInput": adjust_input("UC#x", "PROD#x", -1, "Gift to an outgoing volunteer", idempotency_key="k"),
    "AdjustCouncilOnOrderInput": council_on_order_input("UC#x", "PROD#x", 3, idempotency_key="k"),
    "IssueStockToScoutInput": issue_input("UC#x", "CAMP#x", "PROFILE#x", "PROD#x", 4, idempotency_key="k"),
    "ReturnStockFromScoutInput": return_input(
        "UC#x", "CAMP#x", "PROFILE#x", [{"productId": "PROD#x", "quantity": 2}], idempotency_key="k"
    ),
    "FulfillIndividualOrderLineInput": fulfill_input("ORDER#x", "line-1", 1, 0, idempotency_key="k"),
    "ReverseIndividualOrderFulfillmentInput": reverse_input("ORDER#x", "Fulfillment#x", 1, idempotency_key="k"),
    "CreateOrderInput": custody_sale_input("PROFILE#x", "CAMP#x", "PROD#x", 3, "Taylor Door", idempotency_key="k"),
    "RemoveUnitCampaignMembershipInput": remove_membership_input("UC#x", "CAMP#x", 1, 2, idempotency_key="k"),
    "ShareProfileDirectInput": share_read_input("PROFILE#x", "scout@example.test"),
    "RevokeShareInput": revoke_share_input("PROFILE#x", "ACCOUNT#x"),
    "UpdateUnitCampaignInput": deactivate_unit_campaign_input("UC#x", 1, idempotency_key="k"),
}


def _block_body(sdl: str, keyword: str, name: str) -> str:
    match = re.search(rf"\n{keyword} {name} \{{(.*?)\n\}}\n", sdl, re.DOTALL)
    return match.group(1) if match else ""


def _field_exists(sdl: str, type_name: str, field: str) -> bool:
    return re.search(rf"\n  {field}\(", _block_body(sdl, "type", type_name)) is not None


def _field_arguments(sdl: str, type_name: str, field: str) -> set[str]:
    return _call_fragment_arguments(_strip_doc_comments(_block_body(sdl, "type", type_name)), field)


def _strip_doc_comments(text: str) -> str:
    parts = text.split('"""')
    return "".join(parts[index] for index in range(0, len(parts), 2))


def _top_level_names(fragment: str) -> set[str]:
    names: set[str] = set()
    depth = 0
    for match in re.finditer(r"(\{|\}|\(|\)|(\w+)\s*:)", fragment):
        symbol = match.group(1)
        if symbol in "{(":
            depth += 1
        elif symbol in "})":
            depth -= 1
        elif depth == 0:
            names.add(match.group(2))
    return names


def _input_member_names(sdl: str, type_name: str) -> set[str]:
    body = _strip_doc_comments(_block_body(sdl, "input", type_name))
    return set(re.findall(r"^\s{2}(\w+):", body, re.MULTILINE))


def _document_arguments(document: str, field: str) -> set[str]:
    return _call_fragment_arguments(document, field)


def _call_fragment_arguments(text: str, field: str) -> set[str]:
    match = re.search(rf"\b{field}\(", text)
    if not match:
        return set()
    open_at = text.index("(", match.start())
    depth = 0
    for position in range(open_at, len(text)):
        if text[position] == "(":
            depth += 1
        elif text[position] == ")":
            depth -= 1
            if depth == 0:
                return _top_level_names(text[open_at + 1 : position])
    return set()


_TYPE_BLOCK = re.compile(
    r"\n(?:type|input) (\w+)(?: implements [^{]+?)?(?: @[^\s{]+(?:\([^)]*\))?)* \{(.*?)\n\}\n",
    re.DOTALL,
)
_FIELD_LINE = re.compile(r"\n  (\w+)\s*(?:\([^)]*\))?\s*:\s*([^\n]+)")


def _unwrap_type(declaration: str) -> str:
    return declaration.split("@", 1)[0].replace("[", "").replace("]", "").replace("!", "").strip()


def _type_member_map(sdl: str) -> dict[str, dict[str, str]]:
    types: dict[str, dict[str, str]] = {}
    for match in _TYPE_BLOCK.finditer(sdl):
        body = _strip_doc_comments(match.group(2))
        types[match.group(1)] = {field.group(1): _unwrap_type(field.group(2)) for field in _FIELD_LINE.finditer(body)}
    return types


def _document_tokens(document: str) -> list[str]:
    tokens: list[str] = []
    position = 0
    while position < len(document):
        character = document[position]
        if character.isspace():
            position += 1
        elif character == "(":
            depth = 0
            while position < len(document):
                if document[position] == "(":
                    depth += 1
                elif document[position] == ")":
                    depth -= 1
                    if depth == 0:
                        position += 1
                        break
                position += 1
        elif character in "{}":
            tokens.append(character)
            position += 1
        elif document.startswith("...", position):
            tokens.append("...")
            position += 3
        else:
            match = re.match(r"[\w$]+", document[position:])
            if match is None:
                position += 1
                continue
            tokens.append(match.group(0))
            position += len(match.group(0))
    return tokens


def _selection_tree(document: str) -> list[tuple[str, list[tuple[str, Any]]]]:
    tokens = _document_tokens(document)
    root_index = 0
    while root_index < len(tokens) and tokens[root_index] != "{":
        root_index += 1

    def parse(index: int) -> tuple[list[tuple[str, Any]], int]:
        selections: list[tuple[str, Any]] = []
        while index < len(tokens):
            token = tokens[index]
            if token == "}":
                return selections, index + 1
            if token in "{":
                nested, index = parse(index + 1)
                if selections:
                    name, _existing = selections[-1]
                    selections[-1] = (name, nested)
                continue
            if token in ("...", "}"):
                index += 1
                continue
            name = token
            index += 1
            if index < len(tokens) and tokens[index] == ":":
                name, index = tokens[index + 1], index + 2
            selections.append((name, []))
        return selections, index

    selections, _ = parse(root_index + 1)
    return [(name, nested) for name, nested in selections]


def _check_selections(
    selections: list[tuple[str, Any]],
    type_name: str,
    types: Mapping[str, Mapping[str, str]],
    path: str,
    violations: list[str],
) -> None:
    members = types.get(type_name)
    if members is None:
        violations.append(f"{path}: {type_name} is not an object type in the SDL")
        return
    for field, nested in selections:
        reported = f"{path}.{field}".lstrip(".")
        if field not in members:
            violations.append(f"{reported}: {type_name} declares no {field}")
            continue
        if not nested:
            continue
        _check_selections(nested, members[field], types, reported, violations)


def stage_two_selection_violations(sdl: str) -> list[str]:
    types = _type_member_map(sdl)
    violations: list[str] = []
    for document in {**STAGE_TWO_DOCUMENTS, **STAGE_TWO_SUPPORT_DOCUMENTS}.values():
        root = "Mutation" if document.startswith("mutation") else "Query"
        _check_selections(_selection_tree(document), root, types, "", violations)
    return violations


def stage_two_contract_violations(sdl: str) -> list[str]:
    violations: list[str] = []
    for field, document in STAGE_TWO_DOCUMENTS.items():
        if not (_field_exists(sdl, "Query", field) or _field_exists(sdl, "Mutation", field)):
            violations.append(f"{field}: the SDL declares no such field")
            continue
        declared = _field_arguments(sdl, "Query", field) | _field_arguments(sdl, "Mutation", field)
        extra = sorted(_document_arguments(document, field) - declared)
        if extra:
            violations.append(f"{field}: the document sends {extra}, the SDL declares {sorted(declared)}")
    for field, (_builder, type_name) in _BUILDERS.items():
        members = _input_member_names(sdl, type_name)
        if not members:
            violations.append(f"{field}: the SDL declares no input type {type_name}")
            continue
        sample = _SAMPLES[type_name]
        unknown = sorted(key for key in sample if key not in members)
        if unknown:
            violations.append(f"{field}: the payload sends {unknown}, {type_name} declares {sorted(members)}")
    return violations


def missing_stage_two_endpoints(sdl: str) -> list[str]:
    return [
        field
        for field in (*STAGE_TWO_WRITES, *STAGE_TWO_READS)
        if not (_field_exists(sdl, "Mutation", field) or _field_exists(sdl, "Query", field))
    ]


def stage_two_fields_in_schema(schema: Mapping[str, Any]) -> list[str]:
    root = schema.get("__schema") or {}
    declared: set[str] = set()
    for root_type in ("queryType", "mutationType"):
        for field in (root.get(root_type) or {}).get("fields") or []:
            declared.add(str(field.get("name", "")))
    return [field for field in (*STAGE_TWO_WRITES, *STAGE_TWO_READS) if field in declared]


_STORED_QUANTITIES: tuple[str, ...] = (
    "kernelPhysicalQty",
    "soldInPossessionQty",
    "councilOnOrderQty",
)
_DERIVED_QUANTITIES: tuple[str, ...] = (
    "sellableKernelQty",
    "assignedOpenQty",
    "unassignedKernelQty",
    "assignmentOverageQty",
    "withScoutQty",
    "totalUnitOwnedUndeliveredQty",
)
_FORMULA_TEXT: dict[str, str] = {
    "sellableKernelQty": "sellable = physical - sold-in-possession",
    "unassignedKernelQty": "unassigned = max(0, sellable - assigned)",
    "assignmentOverageQty": "overage = max(0, assigned - sellable)",
    "totalUnitOwnedUndeliveredQty": "unit-owned total = physical + with-scout",
}


def position_arithmetic_violations(positions: Iterable[Mapping[str, Any]]) -> list[str]:
    violations: list[str] = []
    wanted = (*_STORED_QUANTITIES, *_DERIVED_QUANTITIES)
    for position in positions:
        product_id = str(position.get("productId", "<unknown product>"))
        missing = [key for key in wanted if position.get(key) is None]
        if missing:
            violations.append(f"{product_id}: the answer carries no {missing}")
            continue
        physical = int(position["kernelPhysicalQty"])
        sold_here = int(position["soldInPossessionQty"])
        assigned = int(position["assignedOpenQty"])
        with_scout = int(position["withScoutQty"])
        sellable = physical - sold_here
        expected = {
            "sellableKernelQty": sellable,
            "unassignedKernelQty": max(0, sellable - assigned),
            "assignmentOverageQty": max(0, assigned - sellable),
            "totalUnitOwnedUndeliveredQty": physical + with_scout,
        }
        for key, want in expected.items():
            if int(position[key]) != want:
                numbers = {key: position[key] for key in wanted}
                violations.append(
                    f"{product_id}: {key}={position[key]}, {_FORMULA_TEXT[key]} says {want} for {numbers}"
                )
    return violations


def custody_by_product(rows: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for row in rows:
        product_id = str(row.get("productId", ""))
        if not product_id:
            continue
        totals[product_id] = totals.get(product_id, 0) + int(row.get("withScoutQty") or 0)
    return totals


def _movement_matches(row: Mapping[str, Any], want: Mapping[str, Any]) -> bool:
    return all(key in row and row[key] == value for key, value in want.items())


def movement_trail_violations(
    movements: Sequence[Mapping[str, Any]],
    expected: Sequence[Mapping[str, Any]],
) -> list[str]:
    remaining = list(movements)
    violations: list[str] = []
    for want in expected:
        matches = [row for row in remaining if _movement_matches(row, want)]
        if not matches:
            violations.append(f"nothing in the trail matches {want}")
            continue
        if len(matches) > 1:
            violations.append(f"{len(matches)} movements match {want}: the write ran twice")
        remaining.remove(matches[0])
    for row in remaining:
        if not row.get("actorAccountId"):
            violations.append(f"movement {row.get('movementId', '<unknown>')} names no actor")
        if str(row.get("movementType")) == "STOCK_ADJUSTMENT" and not row.get("reason"):
            violations.append(f"stock adjustment {row.get('movementId', '<unknown>')} carries no reason")
    return violations


def council_need_positions(demand: int, sellable: int, unassigned: int) -> dict[str, int]:
    return {
        "physicalStockNeed": max(0, demand - sellable),
        "afterAssignmentsNeed": max(0, demand - unassigned),
    }
