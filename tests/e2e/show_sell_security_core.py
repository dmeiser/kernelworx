"""Shared constants, helpers and teardown/sweep machinery for the Show & Sell security walk (WORK-794 Order 2a). Extracted from show_sell_security.py; the six lane leaves and the facade import from here."""

from __future__ import annotations

import contextlib
import datetime as dt
import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from tests.e2e.show_sell_signup_lane import (
    SETUP_DOCUMENTS,
    _event_version,
    _shared_catalog,
    build_lane,
    new_data_id,
    sweep_tokens,
)
from tests.e2e.show_sell_signup_lane import sign_in as lane_sign_in
from tests.e2e.utils import show_sell_deploy as deploy_support
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils import show_sell_signup_support as stage3

LANE_PREFIX = "w190sec"

PERSONA_IDS = {"alex": "admin", "casey": "admin2", "morgan": "scout", "riley": "outside"}

UNIT_TYPE = "Pack"

UNIT_CITY = "Denver"

UNIT_STATE = "CO"

CAMPAIGN_YEAR = "2026"

DENIED_UNGRANTED = {"FORBIDDEN", "NOT_FOUND"}

DENIED_ANONYMOUS = {"UNAUTHENTICATED", "UNAUTHORIZED", "Unauthorized", "UnauthorizedException"}

DOCUMENTS: dict[str, str] = {
    "unitAdmins": """
query Stage6AuthAdmins($unitId: ID!) {
  unitAdmins(unitId: $unitId, page: {limit: 20}) { items { accountId role createdByAccountId } }
}
""".strip(),
    "unitInvites": """
query Stage6AuthInvites($unitId: ID!) {
  unitInvites(unitId: $unitId, page: {limit: 25}) { items { inviteCode expiresAt } }
}
""".strip(),
    "createUnitInvite": """
mutation Stage6AuthCreateInvite($input: CreateUnitInviteInput!) {
  createUnitInvite(input: $input) { inviteCode expiresAt }
}
""".strip(),
    "redeemUnitInvite": """
mutation Stage6AuthRedeemInvite($input: RedeemUnitInviteInput!) {
  redeemUnitInvite(input: $input) { unitId accountId role }
}
""".strip(),
    "revokeUnitInvite": """
mutation Stage6AuthRevokeInvite($input: RevokeUnitInviteInput!) {
  revokeUnitInvite(input: $input)
}
""".strip(),
    "revokeUnitAccessGrant": """
mutation Stage6AuthRevokeGrant($input: RevokeUnitAccessGrantInput!) {
  revokeUnitAccessGrant(input: $input) { unitId adminCount version }
}
""".strip(),
    "unitPaymentMethods": """
query Stage6AuthPaymentMethods($unitId: ID!) {
  unitPaymentMethods(unitId: $unitId, includeInactive: true) {
    paymentMethodId displayName isActive version
  }
}
""".strip(),
    "unitPaymentMethodQrDownloadUrl": """
query Stage6AuthQrUrl($unitId: ID!, $paymentMethodId: ID!) {
  unitPaymentMethodQrDownloadUrl(unitId: $unitId, paymentMethodId: $paymentMethodId) {
    downloadUrl expiresAt
  }
}
""".strip(),
    "requestUnitPaymentMethodQrUpload": """
mutation Stage6AuthQrUploadRequest($input: RequestUnitPaymentMethodQrUploadInput!) {
  requestUnitPaymentMethodQrUpload(input: $input) { uploadUrl s3Key fields }
}
""".strip(),
    "confirmUnitPaymentMethodQrUpload": """
mutation Stage6AuthQrUploadConfirm($input: ConfirmUnitPaymentMethodQrUploadInput!) {
  confirmUnitPaymentMethodQrUpload(input: $input) { paymentMethodId displayName qrCodeS3Key isActive version }
}
""".strip(),
    "deleteUnitPaymentMethodQrCode": """
mutation Stage6AuthQrDelete($input: DeleteUnitPaymentMethodQrCodeInput!) {
  deleteUnitPaymentMethodQrCode(input: $input) { paymentMethodId displayName qrCodeS3Key isActive version }
}
""".strip(),
    "correctShowAndSellSale": """
mutation Stage6AuthCorrectSale($input: CorrectShowAndSellSaleInput!) {
  correctShowAndSellSale(input: $input) {
    sale { saleId status revision totalCents }
    eventVersion
  }
}
""".strip(),
    "voidShowAndSellSale": """
mutation Stage6AuthVoidSale($input: VoidShowAndSellSaleInput!) {
  voidShowAndSellSale(input: $input) {
    sale { saleId status revision totalCents }
    eventVersion
  }
}
""".strip(),
    "updateShowAndSellRoundingDraft": """
mutation Stage6AuthRoundingDraft($input: UpdateShowAndSellRoundingDraftInput!) {
  updateShowAndSellRoundingDraft(input: $input) { eventVersion unassignedCents }
}
""".strip(),
    "setWeOweReservation": """
mutation Stage6AuthWeOweReserve($input: SetWeOweReservationInput!) {
  setWeOweReservation(input: $input) {
    obligation { weOweId originalQty fulfilledQty cancelledQty reservedQty remainingQty uncoveredQty version }
  }
}
""".strip(),
    "fulfillWeOwe": """
mutation Stage6AuthWeOweFulfill($input: FulfillWeOweInput!) {
  fulfillWeOwe(input: $input) {
    obligation { weOweId originalQty fulfilledQty cancelledQty reservedQty remainingQty uncoveredQty version }
  }
}
""".strip(),
    "createUnitPaymentMethod": """
mutation Stage6AuthCreatePaymentMethod($input: CreateUnitPaymentMethodInput!) {
  createUnitPaymentMethod(input: $input) { paymentMethodId displayName isActive version }
}
""".strip(),
    "updateUnitPaymentMethod": """
mutation Stage6AuthUpdatePaymentMethod($input: UpdateUnitPaymentMethodInput!) {
  updateUnitPaymentMethod(input: $input) { paymentMethodId displayName version }
}
""".strip(),
    "deactivateUnitPaymentMethod": """
mutation Stage6AuthDeactivatePaymentMethod($input: DeactivateUnitPaymentMethodInput!) {
  deactivateUnitPaymentMethod(input: $input) { paymentMethodId isActive version }
}
""".strip(),
    "unitCampaign": """
query Stage6AuthUnitCampaign($unitCampaignId: ID!) {
  unitCampaign(unitCampaignId: $unitCampaignId) {
    unitCampaignId unitId campaignName campaignYear joinCode isActive version
  }
}
""".strip(),
    "unitCampaignCatalog": """
query Stage6AuthCampaignCatalog($unitCampaignId: ID!) {
  unitCampaignCatalog(unitCampaignId: $unitCampaignId) {
    catalogId catalogName products { productId productName price }
  }
}
""".strip(),
    "updateUnit": """
mutation Stage6AuthUpdateUnit($input: UpdateUnitInput!) {
  updateUnit(input: $input) { unitId displayName version }
}
""".strip(),
    "updateUnitCampaign": """
mutation Stage6AuthUpdateUnitCampaign($input: UpdateUnitCampaignInput!) {
  updateUnitCampaign(input: $input) { unitCampaignId campaignName version }
}
""".strip(),
    "removeUnitCampaignMembership": """
mutation Stage6AuthRemoveMembership($input: RemoveUnitCampaignMembershipInput!) {
  removeUnitCampaignMembership(input: $input) { unitCampaignId campaignId status version }
}
""".strip(),
    "showAndSellSales": """
query Stage6AuthSales($showAndSellId: ID!) {
  showAndSellSales(showAndSellId: $showAndSellId, page: {limit: 20}) { items { saleId status revision totalCents expectedCashCents } }
}
""".strip(),
    "showAndSellFinalizationPreview": """
query Stage6AuthFinalizationPreview($showAndSellId: ID!) {
  showAndSellFinalizationPreview(showAndSellId: $showAndSellId) {
    wholePoolCents unassignedCents issues { code message } eventVersion
  }
}
""".strip(),
    "showAndSellFinalizations": """
query Stage6AuthFinalizations($showAndSellId: ID!) {
  showAndSellFinalizations(showAndSellId: $showAndSellId, page: {limit: 5}) {
    items { finalizationId versionNumber status }
  }
}
""".strip(),
    "showAndSellFinalization": """
query Stage6AuthFinalization($showAndSellId: ID!, $finalizationId: ID!) {
  showAndSellFinalization(showAndSellId: $showAndSellId, finalizationId: $finalizationId) {
    finalizationId status
  }
}
""".strip(),
    "campaignsByProfile": """
query Stage6AuthCampaignsByProfile($profileId: ID!, $limit: Int, $nextToken: String) {
  listCampaignsByProfile(profileId: $profileId, limit: $limit, nextToken: $nextToken) {
    campaigns { campaignId campaignName }
    nextToken
  }
}
""".strip(),
    "getCampaign": """
query Stage6AuthCampaignGone($campaignId: ID!) {
  getCampaign(campaignId: $campaignId) { campaignId name }
}
""".strip(),
    "weOweObligations": """
query Stage6AuthWeOwe($unitCampaignId: ID!, $showAndSellId: ID) {
  weOweObligations(unitCampaignId: $unitCampaignId, showAndSellId: $showAndSellId, page: {limit: 5}) {
    items { weOweId originalQty fulfilledQty reservedQty remainingQty uncoveredQty version status }
  }
}
""".strip(),
    "unitCampaignCreditAllocations": """
query Stage6AuthUnitCredits($unitCampaignId: ID!) {
  unitCampaignCreditAllocations(unitCampaignId: $unitCampaignId, page: {limit: 5}) {
    items { allocationId campaignId profileId amountCents status }
  }
}
""".strip(),
    "scoutCampaignCreditAllocations": """
query Stage6AuthScoutCredits($campaignId: ID!) {
  scoutCampaignCreditAllocations(campaignId: $campaignId, page: {limit: 5}) {
    items { showAndSellId profileId amountCents creditState }
  }
}
""".strip(),
    "scoutCampaignPendingAllocations": """
query Stage6AuthScoutPending($campaignId: ID!) {
  scoutCampaignPendingAllocations(campaignId: $campaignId, page: {limit: 5}) {
    items { showAndSellId pendingAmountCents eventVersion }
  }
}
""".strip(),
    "createScoutCampaign": """
mutation Stage6AuthCreateCampaign($input: CreateCampaignInput!) {
  createCampaign(input: $input) { campaignId profileId campaignName campaignYear catalogId isActive }
}
""".strip(),
    "deleteOrder": """
mutation Stage6AuthDeleteOrder($orderId: ID!) {
  deleteOrder(orderId: $orderId)
}
""".strip(),
}


def _key(idempotency_key: str) -> dict[str, str]:
    return {"idempotency": {"idempotencyKey": idempotency_key}}


def _codes(payload: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    for error in payload.get("errors") or []:
        extensions = error.get("extensions") or {}
        code = str(
            extensions.get("code")
            or extensions.get("errorCode")
            or error.get("errorType")
            or (extensions.get("errorInfo") or {}).get("errorCode")
            or ""
        )
        found.append(code)
    return [code for code in found if code]


def api_key_from_bundle(app_url: str, timeout: float = 30.0) -> str:
    origin = app_url.rstrip("/")
    with urllib.request.urlopen(origin + "/", timeout=timeout) as response:
        html = response.read().decode("utf-8", errors="replace")
    import re

    sources = re.findall(r'src="(/assets/[^"]+\.js)"', html)
    for path in sources[:40]:
        with urllib.request.urlopen(origin + path, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
        match = re.search(r"da2-[a-z0-9]+", body)
        if match is not None:
            return match.group(0)
    raise AssertionError(f"the bundle served by {origin} carries no AppSync api key")


def gql_api_key(api_key: str, document: str, variables: Mapping[str, Any]) -> dict[str, Any]:
    body = json.dumps({"query": document, "variables": dict(variables)}).encode("utf-8")
    request = urllib.request.Request(  # same-origin GraphQL over the deployed app
        f"{api.base_url()}/graphql",
        data=body,
        headers={"Content-Type": "application/json", "x-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read() or b"{}")


def build_slice(tokens: Mapping[str, str], ctx: dict[str, Any]) -> list[dict[str, Any]]:
    alex, casey, morgan, riley = (tokens[p] for p in ("alex", "casey", "morgan", "riley"))
    data_id = new_data_id(LANE_PREFIX)
    unit_number = int(data_id.split("-")[1])
    names = {
        "dataId": data_id,
        "unitDisplayName": f"Stage 6 security {data_id}",
        "unitNumber": str(unit_number),
        "campaignName": f"Stage 6 Show & Sell {data_id}",
        "scoutCampaignName": f"Stage 6 Scout {data_id}",
    }

    def key(operation: str, step: str) -> str:
        return stage3.idempotency_key_for(operation, data_id, step)

    rows: list[dict[str, Any]] = []

    def ok(acceptance: str, field: str, actor: str, detail: str) -> None:
        rows.append(
            {
                "acceptance": acceptance,
                "field": field,
                "actor": actor,
                "expected": "answer",
                "observed": "answer",
                "pass": True,
                "detail": detail,
            }
        )

    catalog_id, product_ids = _shared_catalog(alex)
    products = list(product_ids[:2])
    progress: dict[str, Any] = {}
    ctx["dataId"] = data_id
    ctx["progress"] = progress
    lane = build_lane(alex, morgan, names, catalog_id, progress)
    ok("AUTH-U-01", "createUnit/createUnitCampaign/joinUnitCampaign", "alex+morgan", lane["unitCampaignId"])
    profiles = api.my_profiles(morgan)
    ctx.update(
        {
            "lane": lane,
            "dataId": data_id,
            "products": products,
            "catalogId": catalog_id,
            "unitId": lane["unitId"],
            "unitCampaignId": lane["unitCampaignId"],
            "profileId": lane["profileId"],
            "scoutCampaignId": lane["scoutCampaignId"],
        }
    )

    if len(profiles) >= 2:
        second = profiles[1]
        second_campaign = api.gql(
            morgan,
            DOCUMENTS["createScoutCampaign"],
            {
                "input": {
                    "profileId": second["profileId"],
                    "campaignName": f"Stage 6 Scout second {data_id}",
                    "campaignYear": CAMPAIGN_YEAR,
                    "catalogId": catalog_id,
                }
            },
        )["createCampaign"]
        join_code = next(
            str(row.get("joinCode") or "")
            for row in api.gql(alex, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": lane["unitId"]})[
                "unitCampaigns"
            ]["items"]
        )
        api.gql(
            morgan,
            SETUP_DOCUMENTS["joinUnitCampaign"],
            {
                "input": {
                    "joinCode": join_code,
                    "campaignId": second_campaign["campaignId"],
                    **_key(key("joinUnitCampaign", "join-second")),
                }
            },
        )
        roster = api.gql(
            alex, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": lane["unitCampaignId"]}
        )["unitCampaignRoster"]["items"]
        membership = next(r for r in roster if r.get("campaignId") == second_campaign["campaignId"])
        ctx["membership2"] = {
            "campaignId": second_campaign["campaignId"],
            "version": int(membership.get("version") or 1),
            "scoutCampaignId": second_campaign["campaignId"],
            "profileId": str(second["profileId"]),
        }
        ok("AUTH-U-01", "joinUnitCampaign (second)", "morgan", second_campaign["campaignId"])

    casey_profiles = api.my_profiles(casey) if ctx.get("build_wave") else []
    if casey_profiles:
        wave_join_code = next(
            str(row.get("joinCode") or "")
            for row in api.gql(alex, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": lane["unitId"]})[
                "unitCampaigns"
            ]["items"]
        )
        wave_scout_campaign = api.gql(
            casey,
            DOCUMENTS["createScoutCampaign"],
            {
                "input": {
                    "profileId": str(casey_profiles[0]["profileId"]),
                    "campaignName": f"Stage 6 wave Scout {data_id}",
                    "campaignYear": CAMPAIGN_YEAR,
                    "catalogId": catalog_id,
                }
            },
        )["createCampaign"]
        ctx["membershipWave"] = {
            "scoutCampaignId": str(wave_scout_campaign["campaignId"]),
            "campaignId": str(wave_scout_campaign["campaignId"]),
            "profileId": str(casey_profiles[0]["profileId"]),
            "joined": False,
        }
        api.gql(
            casey,
            SETUP_DOCUMENTS["joinUnitCampaign"],
            {
                "input": {
                    "joinCode": wave_join_code,
                    "campaignId": str(wave_scout_campaign["campaignId"]),
                    **_key(key("joinUnitCampaign", "join-wave")),
                }
            },
        )
        ctx["membershipWave"]["joined"] = True
        ok("AUTH-U-01", "joinUnitCampaign (wave Scout, clean account)", "casey", wave_scout_campaign["campaignId"])

    invite_one = api.gql(
        alex,
        DOCUMENTS["createUnitInvite"],
        {"input": {"unitId": lane["unitId"], **_key(key("createUnitInvite", "invite-1"))}},
    )["createUnitInvite"]
    invite_two = api.gql(
        alex,
        DOCUMENTS["createUnitInvite"],
        {"input": {"unitId": lane["unitId"], **_key(key("createUnitInvite", "invite-2"))}},
    )["createUnitInvite"]
    invite_three = api.gql(
        alex,
        DOCUMENTS["createUnitInvite"],
        {"input": {"unitId": lane["unitId"], **_key(key("createUnitInvite", "invite-3"))}},
    )["createUnitInvite"]
    ok("AUTH-U-01", "createUnitInvite", "alex", "three invites minted")
    api.gql(
        alex,
        DOCUMENTS["revokeUnitInvite"],
        {
            "input": {
                "unitId": lane["unitId"],
                "inviteCode": invite_two["inviteCode"],
                **_key(key("revokeUnitInvite", "invite-2")),
            }
        },
    )
    ok("AUTH-U-01", "revokeUnitInvite", "alex", "unused invite revoked")
    grant = api.gql(
        casey,
        DOCUMENTS["redeemUnitInvite"],
        {"input": {"inviteCode": invite_one["inviteCode"], **_key(key("redeemUnitInvite", "casey"))}},
    )["redeemUnitInvite"]
    ctx["caseyAccountId"] = grant["accountId"]
    ok("AUTH-U-01", "redeemUnitInvite", "casey", "second equal Unit Admin")

    payment = api.gql(
        alex,
        DOCUMENTS["createUnitPaymentMethod"],
        {
            "input": {
                "unitId": lane["unitId"],
                "displayName": f"QA sec {data_id}",
                **_key(key("createUnitPaymentMethod", "pm-1")),
            }
        },
    )["createUnitPaymentMethod"]
    api.gql(
        alex,
        DOCUMENTS["updateUnitPaymentMethod"],
        {
            "input": {
                "unitId": lane["unitId"],
                "paymentMethodId": payment["paymentMethodId"],
                "displayName": f"QA sec {data_id} renamed",
                "version": {"expectedVersion": int(payment["version"] or 1)},
                **_key(key("updateUnitPaymentMethod", "pm-1")),
            }
        },
    )
    ok("AUTH-U-01", "createUnitPaymentMethod/updateUnitPaymentMethod", "alex", payment["paymentMethodId"])
    ctx["paymentMethodId"] = payment["paymentMethodId"]

    write_slice_rows(alex, morgan, casey, ctx, lane, products, progress, key)
    ok("AUTH-U-01", "createShowAndSell/receipts/assign/slots/signup", "alex+morgan", str(progress["showAndSellId"]))
    event_id = str(progress["showAndSellId"])
    ctx["showAndSellId"] = event_id
    event_version = int(
        api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id})["showAndSell"][
            "version"
        ]
    )
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["updateShowAndSell"],
        {
            "input": stage3.update_event_input(
                event_id, event_version, we_owe_enabled=True, idempotency_key=key("updateShowAndSell", "update")
            )
        },
    )
    ok("AUTH-U-01", "updateShowAndSell", "alex", "weOweEnabled")
    slot_one = str(progress["slots"][0]["slotId"])
    api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["issueStockToScout"],
        {
            "input": stage2.issue_input(
                lane["unitCampaignId"],
                lane["scoutCampaignId"],
                lane["profileId"],
                products[0],
                2,
                idempotency_key=key("issueStockToScout", "issue"),
            )
        },
    )
    ok("AUTH-U-01", "issueStockToScout", "alex", "2 kernels to the joined Scout")
    api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["returnStockFromScout"],
        {
            "input": stage2.return_input(
                lane["unitCampaignId"],
                lane["scoutCampaignId"],
                lane["profileId"],
                [{"productId": products[0], "quantity": 1}],
                idempotency_key=key("returnStockFromScout", "return"),
            )
        },
    )
    ok("AUTH-U-01", "returnStockFromScout", "alex", "1 kernel returned")
    order = api.gql(
        morgan,
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                lane["profileId"],
                lane["scoutCampaignId"],
                products[0],
                2,
                "Security Probe Buyer",
                idempotency_key=key("createOrder", "sale"),
            )
        },
    )["createOrder"]
    line_id = str(order["lineItems"][0]["lineItemId"])
    ok("AUTH-U-01", "createOrder (custody sale)", "morgan", order["orderId"])
    current_version = int(
        next(
            row["fulfillmentVersion"]
            for row in api.gql(
                alex,
                stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
                {"unitCampaignId": lane["unitCampaignId"], "campaignId": lane["scoutCampaignId"]},
            )["unitScoutCampaignOrders"]["items"]
            if row.get("orderId") == order["orderId"]
        )
    )
    fulfilled = api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["fulfillIndividualOrderLine"],
        {
            "input": stage2.fulfill_input(
                order["orderId"],
                line_id,
                1,
                current_version,
                idempotency_key=key("fulfillIndividualOrderLine", "fulfil"),
            )
        },
    )["fulfillIndividualOrderLine"]
    fulfillment = {"fulfillmentId": fulfilled["fulfillment"]["fulfillmentId"], "version": 1}
    api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["reverseIndividualOrderFulfillment"],
        {
            "input": stage2.reverse_input(
                order["orderId"],
                fulfillment["fulfillmentId"],
                int(fulfillment["version"] or 1),
                idempotency_key=key("reverseIndividualOrderFulfillment", "reverse"),
            )
        },
    )
    ok("AUTH-U-01", "orderFulfillments/fulfill/reverse", "alex", fulfillment["fulfillmentId"])
    ctx["order"] = {
        "orderId": order["orderId"],
        "lineItemId": line_id,
        "fulfillmentId": fulfillment["fulfillmentId"],
        "productId": str(products[0]),
    }
    ctx["orderCreated"] = True

    slot_extra = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
        {
            "input": stage3.upsert_slot_input(
                event_id,
                _event_version(alex, event_id),
                progress["startAt"],
                _plus_hours(progress["startAt"], 3),
                2,
                label="Extra shift",
                idempotency_key=key("upsertShowAndSellSlot", "slot-3"),
            )
        },
    )["upsertShowAndSellSlot"]
    progress["slots"].append({"slotId": str(slot_extra["slotId"]), "label": "Extra shift"})
    ok("AUTH-U-01", "upsertShowAndSellSlot (extra)", "alex", str(slot_extra["slotId"]))

    outsider_names = {
        **names,
        "unitDisplayName": f"Stage 6 outsider {data_id}",
        "unitNumber": str(unit_number + 1),
        "campaignName": f"Stage 6 outsider Show & Sell {data_id}",
    }
    outsider_unit = api.gql(
        riley,
        SETUP_DOCUMENTS["createUnit"],
        {
            "input": {
                "unitType": UNIT_TYPE,
                "unitNumber": int(outsider_names["unitNumber"]),
                "city": UNIT_CITY,
                "state": UNIT_STATE,
                "displayName": outsider_names["unitDisplayName"],
                "timezone": stage3.UNIT_TIMEZONE,
                **_key(key("createUnit", "outsider-unit")),
            }
        },
    )["createUnit"]["unit"]
    outsider_campaign = api.gql(
        riley,
        SETUP_DOCUMENTS["createUnitCampaign"],
        {
            "input": {
                "unitId": outsider_unit["unitId"],
                "campaignName": outsider_names["campaignName"],
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": catalog_id,
                **_key(key("createUnitCampaign", "outsider-campaign")),
            }
        },
    )["createUnitCampaign"]
    outsider_event = api.gql(
        riley,
        stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
        {
            "input": stage3.create_event_input(
                outsider_campaign["unitCampaignId"],
                f"Outsider {data_id}",
                progress["startAt"],
                _plus_hours(progress["startAt"], 4),
                idempotency_key=key("createShowAndSell", "outsider-event"),
            )
        },
    )["createShowAndSell"]
    ctx["outsider"] = {
        "unitId": outsider_unit["unitId"],
        "unitCampaignId": outsider_campaign["unitCampaignId"],
        "showAndSellId": str(outsider_event["showAndSellId"]),
    }
    ok("AUTH-BUILD", "outsider unit/campaign/event", "riley", str(outsider_event["showAndSellId"]))
    api.gql(
        alex,
        DOCUMENTS["updateUnit"],
        {
            "input": {
                "unitId": lane["unitId"],
                "displayName": names["unitDisplayName"],
                "version": {"expectedVersion": int(unit_version_of(alex, lane["unitId"]))},
                **_key(key("updateUnit", "rename")),
            }
        },
    )
    ok("AUTH-U-01", "updateUnit", "alex", "same-name rewrite advances the version")
    api.gql(
        alex,
        DOCUMENTS["updateUnitCampaign"],
        {
            "input": {
                "unitCampaignId": lane["unitCampaignId"],
                "campaignName": names["campaignName"],
                "version": {"expectedVersion": _campaign_version(alex, lane["unitId"], lane["unitCampaignId"])},
                **_key(key("updateUnitCampaign", "rename")),
            }
        },
    )
    ok("AUTH-U-01", "updateUnitCampaign", "alex", "same-name rewrite advances the version")

    ctx["showAndSellId"] = event_id
    ctx["slotOne"] = slot_one
    ctx["invites"] = {
        "redeemed": invite_one["inviteCode"],
        "revoked": invite_two["inviteCode"],
        "active": invite_three["inviteCode"],
    }
    return rows


def write_slice_rows(
    alex: str,
    morgan: str,
    casey: str,
    ctx: Mapping[str, Any],
    lane: Mapping[str, Any],
    products: Sequence[str],
    progress: dict[str, Any],
    key: Callable[[str, str], str],
) -> None:
    data_id = str(lane["dataId"])
    progress.setdefault("slots", [])
    progress.setdefault("assignedProducts", [])
    clock = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=9)
    clock = clock.replace(hour=2, minute=0, second=0, microsecond=0)

    def build_board(clock_at: dt.datetime) -> str:
        created_at = api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    str(lane["unitCampaignId"]),
                    f"Security lane {data_id}",
                    clock_at.isoformat(),
                    (clock_at + dt.timedelta(hours=4)).isoformat(),
                    idempotency_key=key("createShowAndSell", f"event-{clock_at.hour:02d}{clock_at.minute:02d}"),
                )
            },
        )["createShowAndSell"]
        board_id = str(created_at["showAndSellId"])
        progress["assignStep"] = f"assign-{clock_at.hour:02d}{clock_at.minute:02d}"
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    board_id,
                    [(product, 2) for product in products],
                    _event_version(alex, board_id),
                    idempotency_key=key(
                        "assignShowAndSellInventory", f"assign-{clock_at.hour:02d}{clock_at.minute:02d}"
                    ),
                )
            },
        )
        progress["slots"] = []
        for index in (1, 2):
            slot = api.gql(
                alex,
                stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
                {
                    "input": stage3.upsert_slot_input(
                        board_id,
                        _event_version(alex, board_id),
                        (clock_at + dt.timedelta(hours=index - 1)).isoformat(),
                        (clock_at + dt.timedelta(hours=index)).isoformat(),
                        2,
                        label=f"Shift {index}",
                        idempotency_key=key(
                            "upsertShowAndSellSlot", f"slot-{index}-{clock_at.hour:02d}{clock_at.minute:02d}"
                        ),
                    )
                },
            )["upsertShowAndSellSlot"]
            progress["slots"].append({"slotId": str(slot["slotId"]), "label": f"Shift {index}"})
        progress["showAndSellId"] = board_id
        progress["startAt"] = clock_at.isoformat()
        return board_id

    progress["receipts"] = [
        api.gql(
            alex,
            stage2.STAGE_TWO_DOCUMENTS["recordInventoryReceipt"],
            {
                "input": stage2.receipt_input(
                    str(lane["unitCampaignId"]),
                    product,
                    10,
                    idempotency_key=key("recordInventoryReceipt", f"receipt-{index}"),
                )
            },
        )["recordInventoryReceipt"]
        for index, product in enumerate(products, start=1)
    ]
    progress["assignedProducts"] = list(products)

    event_id = ""
    last_conflict: api.GraphQLError | None = None
    for attempt in range(32):
        clock = clock + dt.timedelta(minutes=45 if attempt else 0)
        event_id = build_board(clock)
        try:
            signup = api.gql(
                morgan,
                stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
                {
                    "input": stage3.signup_input(
                        event_id,
                        str(progress["slots"][0]["slotId"]),
                        str(lane["scoutCampaignId"]),
                        str(lane["profileId"]),
                        idempotency_key=key("signupScoutForShowAndSellSlot", f"signup-1-{attempt}"),
                    )
                },
            )["signupScoutForShowAndSellSlot"]
            last_conflict = None
            break
        except api.GraphQLError as exc:
            last_conflict = exc
            print(
                f"[stage6-security:auth] ladder signup refused at slot "
                f"{clock.isoformat()} -> {(clock + dt.timedelta(hours=1)).isoformat()}; re-laddering +45 minutes",
                file=sys.stderr,
            )
            api.gql(
                alex,
                stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSell"],
                {
                    "input": stage3.cancel_event_input(
                        event_id,
                        _event_version(alex, event_id),
                        "WORK-190 ladder re-lands clear of a poisoned Scout hour",
                        idempotency_key=key("cancelShowAndSell", f"ladder-slide-{attempt}"),
                    )
                },
            )
    if last_conflict is not None:
        for probe_profile in sorted({str(p.get("profileId")) for p in api.my_profiles(morgan)}):
            listed = api.gql(
                morgan,
                stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
                {"profileId": probe_profile, "page": {"limit": 50}},
            )["myScoutCommitments"]["items"]
            for row in listed:
                print(
                    "[stage6-security:auth]   place:"
                    f" profile={probe_profile[:24]} event={str(row.get('showAndSellId'))}"
                    f" {row.get('startAt')} -> {row.get('endAt')} status={row.get('status')}",
                    file=sys.stderr,
                )
        raise last_conflict
    progress["signup"] = {"slotId": str(progress["slots"][0]["slotId"]), "status": str(signup.get("status") or "")}

    if not ctx.get("build_wave"):
        return
    wave_start = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=2)
    wave_end = wave_start + dt.timedelta(minutes=18)

    def _minute_of_day(moment: dt.datetime) -> int:
        return moment.hour * 60 + moment.minute

    def _hours_touch(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
        if a_start <= a_end:
            spans_a = [(a_start, a_end)]
        else:
            spans_a = [(a_start, 1440), (0, a_end)]
        if b_start <= b_end:
            spans_b = [(b_start, b_end)]
        else:
            spans_b = [(b_start, 1440), (0, b_end)]
        return any(x0 < y1 and y0 < x1 for x0, x1 in spans_a for y0, y1 in spans_b)

    placed = False
    busy_hours: list[tuple[int, int]] = []
    scout_ids = {str(lane["profileId"]), str((ctx.get("membership2") or {}).get("profileId") or "")}
    wave_actor = casey if ctx.get("membershipWave") else morgan
    for _slide in range(96):
        busy_hours = []
        for profile_candidate in sorted({str(p.get("profileId")) for p in api.my_profiles(wave_actor)}):
            commitments = api.gql(
                wave_actor,
                stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
                {"profileId": profile_candidate, "page": {"limit": 50}},
            )["myScoutCommitments"]["items"]
            for row in commitments:
                if str(row.get("status")) != "ACTIVE":
                    continue
                busy_hours.append(
                    (
                        _minute_of_day(dt.datetime.fromisoformat(str(row["startAt"]).replace("Z", "+00:00"))),
                        _minute_of_day(dt.datetime.fromisoformat(str(row["endAt"]).replace("Z", "+00:00"))),
                    )
                )
        wave_lo = _minute_of_day(wave_start)
        wave_hi = _minute_of_day(wave_start + dt.timedelta(minutes=30))
        if not any(_hours_touch(wave_lo, wave_hi, lo, hi) for lo, hi in busy_hours):
            placed = True
            break
        wave_start = wave_start + dt.timedelta(minutes=15)
        wave_end = wave_end + dt.timedelta(minutes=15)
    if not placed:
        raise AssertionError("no clean 30-minute hour for the wave board on the 24-hour clock of standing Scout places")
    print(
        f"[stage6-security:auth] wave window {wave_start.isoformat()} -> {wave_end.isoformat()}; "
        f"Scout places considered: {len(busy_hours)}",
        file=sys.stderr,
    )
    wave_created = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
        {
            "input": stage3.create_event_input(
                str(lane["unitCampaignId"]),
                f"Security wave 4/5 {data_id}",
                wave_start.isoformat(),
                wave_end.isoformat(),
                we_owe_enabled=True,
                idempotency_key=key("createShowAndSell", "wave45"),
            )
        },
    )["createShowAndSell"]
    wave_event = str(wave_created["showAndSellId"])
    progress["wave"] = {
        "showAndSellId": wave_event,
        "slotId": "",
        "startAt": wave_start.isoformat(),
        "endAt": wave_end.isoformat(),
    }
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                wave_event,
                [(product, 2) for product in products],
                _event_version(alex, wave_event),
                idempotency_key=key("assignShowAndSellInventory", "wave45"),
            )
        },
    )
    wave_slot = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
        {
            "input": stage3.upsert_slot_input(
                wave_event,
                _event_version(alex, wave_event),
                wave_start.isoformat(),
                wave_end.isoformat(),
                2,
                label="Wave shift",
                idempotency_key=key("upsertShowAndSellSlot", "wave45"),
            )
        },
    )["upsertShowAndSellSlot"]
    wave_membership = ctx.get("membershipWave") or ctx.get("membership2")
    if not wave_membership:
        raise AssertionError("no Scout membership is present: the wave-4/5 board needs a Scout with no standing place")
    try:
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
            {
                "input": stage3.signup_input(
                    wave_event,
                    str(wave_slot["slotId"]),
                    str(wave_membership["scoutCampaignId"]),
                    str(wave_membership["profileId"]),
                    idempotency_key=key("signupScoutForShowAndSellSlot", "wave45"),
                )
            },
        )
    except api.GraphQLError:
        print(
            "[stage6-security:auth] wave signup CONFLICT; wave slot "
            f"{wave_start.isoformat()} -> {(wave_start + dt.timedelta(hours=1)).isoformat()}",
            file=sys.stderr,
        )
        for dump_actor, dump_profiles in (
            (morgan, sorted(scout_ids - {""})),
            (casey, sorted({str(p.get("profileId")) for p in api.my_profiles(casey)})),
        ):
            for probe_profile in [x for x in dump_profiles if x]:
                listed = api.gql(
                    dump_actor,
                    stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
                    {"profileId": probe_profile, "page": {"limit": 50}},
                )["myScoutCommitments"]["items"]
                for row in listed:
                    print(
                        "[stage6-security:auth]   place:"
                        f" profile={probe_profile[:24]} event={str(row.get('showAndSellId'))[:12]}"
                        f" {row.get('startAt')} -> {row.get('endAt')} status={row.get('status')}",
                        file=sys.stderr,
                    )
        raise
    progress["wave"] = {
        "showAndSellId": wave_event,
        "slotId": str(wave_slot["slotId"]),
        "startAt": wave_start.isoformat(),
        "endAt": wave_end.isoformat(),
    }


def unit_version_of(token: str, unit_id: str) -> int:
    return int(api.gql(token, SETUP_DOCUMENTS["unitMetadata"], {"unitId": unit_id})["unit"]["version"])


def _campaign_version(token: str, unit_id: str, unit_campaign_id: str) -> int:
    rows = api.gql(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": unit_id})["unitCampaigns"][
        "items"
    ]
    return int(next(r["version"] for r in rows if r.get("unitCampaignId") == unit_campaign_id))


def _plus_hours(iso_utc: str, hours: int) -> str:
    parsed = dt.datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    return (parsed + dt.timedelta(hours=hours)).isoformat()


def snapshot(admin: str, ctx: Mapping[str, Any]) -> dict[str, Any]:
    event = api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": ctx["showAndSellId"]})[
        "showAndSell"
    ]
    roster = api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": ctx["unitCampaignId"]})[
        "unitCampaignRoster"
    ]["items"]
    positions = api.gql(
        admin, stage2.STAGE_TWO_DOCUMENTS["inventoryPositions"], {"unitCampaignId": ctx["unitCampaignId"]}
    )["inventoryPositions"]["items"]
    custody = api.gql(
        admin, stage2.STAGE_TWO_DOCUMENTS["scoutCustodyBalances"], {"unitCampaignId": ctx["unitCampaignId"]}
    )["scoutCustodyBalances"]["items"]
    orders = api.gql(
        admin,
        stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
        {"unitCampaignId": ctx["unitCampaignId"], "campaignId": ctx["scoutCampaignId"]},
    )["unitScoutCampaignOrders"]["items"]
    admins = api.gql(admin, DOCUMENTS["unitAdmins"], {"unitId": ctx["unitId"]})["unitAdmins"]["items"]
    invites = api.gql(admin, DOCUMENTS["unitInvites"], {"unitId": ctx["unitId"]})["unitInvites"]["items"]
    methods = api.gql(admin, DOCUMENTS["unitPaymentMethods"], {"unitId": ctx["unitId"]})["unitPaymentMethods"]
    fulfillments = api.gql(
        admin, stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": ctx["order"]["orderId"]}
    )["orderFulfillments"]["items"]
    campaigns = api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": ctx["unitId"]})[
        "unitCampaigns"
    ]["items"]
    events_list = api.gql(
        admin,
        stage3.STAGE_THREE_DOCUMENTS["showAndSells"],
        {"unitCampaignId": ctx["unitCampaignId"], "page": {"limit": 50}},
    )["showAndSells"]["items"]
    return {
        "unitCampaigns": sorted(
            (str(c.get("unitCampaignId")), str(c.get("campaignName")), int(c.get("version") or 0)) for c in campaigns
        ),
        "events": sorted(
            (str(e.get("showAndSellId")), str(e.get("status")), int(e.get("version") or 0)) for e in events_list
        ),
        "unitVersion": unit_version_of(admin, ctx["unitId"]),
        "campaignVersion": _campaign_version(admin, ctx["unitId"], ctx["unitCampaignId"]),
        "event": {k: event.get(k) for k in ("status", "version")},
        "roster": sorted((str(r.get("campaignId")), str(r.get("status")), int(r.get("version") or 0)) for r in roster),
        "positions": sorted(
            (
                str(p.get("productId")),
                int(p.get("sellableKernelQty") or 0),
                int(p.get("withScoutQty") or 0),
                int(p.get("assignedOpenQty") or 0),
                int(p.get("councilOnOrderQty") or 0),
                int(p.get("unassignedKernelQty") or 0),
                int(p.get("soldInPossessionQty") or 0),
            )
            for p in positions
        ),
        "custody": sorted(
            (str(c.get("profileId")), str(c.get("productId")), int(c.get("withScoutQty") or c.get("quantity") or 0))
            for c in custody
        ),
        "orders": sorted(
            (
                str(o.get("orderId")),
                int(o.get("fulfillmentVersion") or 0),
                tuple(
                    sorted(
                        (
                            str(line.get("lineItemId")),
                            int(line.get("quantity") or 0),
                            int(line.get("fulfilledQuantity") or 0),
                        )
                        for line in o.get("lineItems") or []
                    )
                ),
            )
            for o in orders
        ),
        "admins": sorted(str(a.get("accountId")) for a in admins),
        "invites": sorted((str(i.get("inviteCode")), str(i.get("expiresAt"))) for i in invites),
        "methods": sorted((str(m.get("paymentMethodId")), bool(m.get("isActive"))) for m in methods),
        "fulfillments": sorted(
            (str(f.get("fulfillmentId")), str(f.get("recordType")), int(f.get("quantity") or 0)) for f in fulfillments
        ),
    }


def build_probe_specs(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    data_id = str(ctx["dataId"])
    unit = str(ctx["unitId"])
    unit_campaign = str(ctx["unitCampaignId"])
    event = str(ctx["showAndSellId"])
    profile = str(ctx["profileId"])
    scout_campaign = str(ctx["scoutCampaignId"])
    outsider = ctx["outsider"]
    wave = (ctx.get("progress") or {}).get("wave") or {}
    wave_membership = ctx.get("membershipWave") or ctx.get("membership2") or {}

    def key(operation: str, actor: str) -> dict[str, Any]:
        return _key(stage3.idempotency_key_for(operation, data_id, f"deny-{actor}"))

    ev_version = int(
        api.gql(alex_token(ctx), stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event})["showAndSell"][
            "version"
        ]
    )
    unit_version = unit_version_of(alex_token(ctx), unit)
    campaign_version = _campaign_version(alex_token(ctx), unit, unit_campaign)
    membership2 = ctx.get("membership2") or {}
    order = ctx["order"]
    slot_one = str(ctx["slotOne"])
    extra_slot = next(str(s["slotId"]) for s in ctx["progress"]["slots"] if s["label"] == "Extra shift")
    products = list(ctx["products"])
    start_at = str(ctx["progress"]["startAt"])
    fake_finalization = "FINAL#stage6-does-not-exist"

    specs: list[dict[str, Any]] = []

    def q(
        field: str,
        doc: str,
        args: Mapping[str, Any],
        cross: Mapping[str, Any] | None = None,
        caller_scoped: bool = False,
    ) -> None:
        specs.append(
            {
                "field": field,
                "doc": doc,
                "kind": "query",
                "args": (lambda _actor, a=args: dict(a)),
                "cross": (lambda _actor, a=cross: dict(a)) if cross else None,
                "caller_scoped": caller_scoped,
            }
        )

    def m(
        field: str,
        doc: str,
        args_fn: Callable[[str], Mapping[str, Any]],
        cross_fn: Callable[[str], Mapping[str, Any]] | None = None,
        only: Sequence[str] | None = None,
    ) -> None:
        specs.append(
            {
                "field": field,
                "doc": doc,
                "kind": "mutation",
                "args": args_fn,
                "cross": cross_fn,
                "only": list(only) if only else None,
            }
        )

    q("unit", SETUP_DOCUMENTS["unitMetadata"], {"unitId": unit}, {"unitId": outsider["unitId"]})
    q("unitAdmins", DOCUMENTS["unitAdmins"], {"unitId": unit}, {"unitId": outsider["unitId"]})
    q("unitInvites", DOCUMENTS["unitInvites"], {"unitId": unit}, {"unitId": outsider["unitId"]})
    q("unitPaymentMethods", DOCUMENTS["unitPaymentMethods"], {"unitId": unit}, {"unitId": outsider["unitId"]})
    q(
        "unitPaymentMethodQrDownloadUrl",
        DOCUMENTS["unitPaymentMethodQrDownloadUrl"],
        {"unitId": unit, "paymentMethodId": str(ctx["paymentMethodId"])},
        {"unitId": outsider["unitId"], "paymentMethodId": str(ctx["paymentMethodId"])},
    )
    q(
        "unitCampaign",
        DOCUMENTS["unitCampaign"],
        {"unitCampaignId": unit_campaign},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q(
        "unitCampaignCatalog",
        DOCUMENTS["unitCampaignCatalog"],
        {"unitCampaignId": unit_campaign},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q(
        "unitCampaigns",
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"],
        {"unitId": unit},
        {"unitId": outsider["unitId"]},
    )
    q(
        "unitCampaignRoster",
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"],
        {"unitCampaignId": unit_campaign},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q(
        "inventoryPositions",
        stage2.STAGE_TWO_DOCUMENTS["inventoryPositions"],
        {"unitCampaignId": unit_campaign},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q(
        "inventoryMovements",
        stage2.STAGE_TWO_DOCUMENTS["inventoryMovements"],
        {"unitCampaignId": unit_campaign},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q(
        "scoutCustodyBalances",
        stage2.STAGE_TWO_DOCUMENTS["scoutCustodyBalances"],
        {"unitCampaignId": unit_campaign},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q(
        "myScoutCustody",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"profileId": profile, "unitCampaignId": unit_campaign},
    )
    q("orderFulfillments", stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": order["orderId"]})
    q(
        "unitScoutCampaignOrders",
        stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
        {"unitCampaignId": unit_campaign, "campaignId": scout_campaign},
    )
    q(
        "showAndSell",
        stage3.STAGE_THREE_DOCUMENTS["showAndSell"],
        {"showAndSellId": event},
        {"showAndSellId": outsider["showAndSellId"]},
    )
    q(
        "showAndSells",
        stage3.STAGE_THREE_DOCUMENTS["showAndSells"],
        {"unitCampaignId": unit_campaign},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q(
        "showAndSellSignups",
        stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
        {"showAndSellId": event},
        {"showAndSellId": outsider["showAndSellId"]},
    )
    q(
        "unitCampaignOpportunities",
        stage3.STAGE_THREE_DOCUMENTS["unitCampaignOpportunities"],
        {"unitCampaignId": unit_campaign},
        caller_scoped=True,
    )
    q(
        "showAndSellOpportunity",
        stage3.STAGE_THREE_DOCUMENTS["showAndSellOpportunity"],
        {"showAndSellId": event, "profileId": profile},
    )
    q("myScoutCommitments", stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"], {"profileId": profile})
    q(
        "eventInventoryAllocations",
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": event},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q("showAndSellSales", DOCUMENTS["showAndSellSales"], {"showAndSellId": event})
    q("showAndSellFinalizationPreview", DOCUMENTS["showAndSellFinalizationPreview"], {"showAndSellId": event})
    q("showAndSellFinalizations", DOCUMENTS["showAndSellFinalizations"], {"showAndSellId": event})
    q(
        "showAndSellFinalization",
        DOCUMENTS["showAndSellFinalization"],
        {"showAndSellId": event, "finalizationId": fake_finalization},
    )
    q(
        "weOweObligations",
        DOCUMENTS["weOweObligations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": event},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q(
        "unitCampaignCreditAllocations",
        DOCUMENTS["unitCampaignCreditAllocations"],
        {"unitCampaignId": unit_campaign},
        {"unitCampaignId": outsider["unitCampaignId"]},
    )
    q("scoutCampaignCreditAllocations", DOCUMENTS["scoutCampaignCreditAllocations"], {"campaignId": scout_campaign})
    q("scoutCampaignPendingAllocations", DOCUMENTS["scoutCampaignPendingAllocations"], {"campaignId": scout_campaign})
    m(
        "updateUnit",
        DOCUMENTS["updateUnit"],
        lambda a: {
            "input": {
                "unitId": unit,
                "displayName": "denied",
                "version": {"expectedVersion": unit_version},
                **key("updateUnit", a),
            }
        },
        lambda a: {
            "input": {
                "unitId": outsider["unitId"],
                "displayName": "denied",
                "version": {"expectedVersion": 1},
                **key("updateUnit", f"{a}-x"),
            }
        },
    )
    m(
        "createUnitInvite",
        DOCUMENTS["createUnitInvite"],
        lambda a: {"input": {"unitId": unit, **key("createUnitInvite", a)}},
        lambda a: {"input": {"unitId": outsider["unitId"], **key("createUnitInvite", f"{a}-x")}},
    )
    pm_version = int(
        next(
            str(m_.get("version") or 1)
            for m_ in api.gql(alex_token(ctx), DOCUMENTS["unitPaymentMethods"], {"unitId": unit})["unitPaymentMethods"]
            if str(m_.get("paymentMethodId")) == str(ctx["paymentMethodId"])
        )
    )
    m(
        "createUnitPaymentMethod",
        DOCUMENTS["createUnitPaymentMethod"],
        lambda a: {"input": {"unitId": unit, "displayName": f"denied pm {a}", **key("createUnitPaymentMethod", a)}},
        lambda a: {
            "input": {
                "unitId": str(outsider["unitId"]),
                "displayName": f"denied pm {a}-x",
                **key("createUnitPaymentMethod", f"{a}-x"),
            }
        },
    )
    m(
        "updateUnitPaymentMethod",
        DOCUMENTS["updateUnitPaymentMethod"],
        lambda a: {
            "input": {
                "unitId": unit,
                "paymentMethodId": str(ctx["paymentMethodId"]),
                "displayName": "denied renamed",
                "version": {"expectedVersion": pm_version},
                **key("updateUnitPaymentMethod", a),
            }
        },
        lambda a: {
            "input": {
                "unitId": str(outsider["unitId"]),
                "paymentMethodId": str(ctx["paymentMethodId"]),
                "displayName": "denied renamed",
                "version": {"expectedVersion": 1},
                **key("updateUnitPaymentMethod", f"{a}-x"),
            }
        },
    )
    m(
        "deactivateUnitPaymentMethod",
        DOCUMENTS["deactivateUnitPaymentMethod"],
        lambda a: {
            "input": {
                "unitId": unit,
                "paymentMethodId": str(ctx["paymentMethodId"]),
                "version": {"expectedVersion": pm_version},
                **key("deactivateUnitPaymentMethod", a),
            }
        },
        lambda a: {
            "input": {
                "unitId": str(outsider["unitId"]),
                "paymentMethodId": str(ctx["paymentMethodId"]),
                "version": {"expectedVersion": 1},
                **key("deactivateUnitPaymentMethod", f"{a}-x"),
            }
        },
    )
    m(
        "revokeUnitInvite",
        DOCUMENTS["revokeUnitInvite"],
        lambda a: {"input": {"unitId": unit, "inviteCode": ctx["invites"]["active"], **key("revokeUnitInvite", a)}},
    )
    m(
        "revokeUnitAccessGrant",
        DOCUMENTS["revokeUnitAccessGrant"],
        lambda a: {
            "input": {
                "unitId": unit,
                "accountId": str(ctx["caseyAccountId"]),
                "version": {"expectedVersion": unit_version_of(alex_token(ctx), unit)},
                **key("revokeUnitAccessGrant", a),
            }
        },
    )
    m(
        "createUnitCampaign",
        SETUP_DOCUMENTS["createUnitCampaign"],
        lambda a: {
            "input": {
                "unitId": unit,
                "campaignName": f"denied {a}",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": str(ctx["catalogId"]),
                **key("createUnitCampaign", a),
            }
        },
        lambda a: {
            "input": {
                "unitId": outsider["unitId"],
                "campaignName": f"denied {a}x",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": str(ctx["catalogId"]),
                **key("createUnitCampaign", f"{a}-x"),
            }
        },
    )
    m(
        "updateUnitCampaign",
        DOCUMENTS["updateUnitCampaign"],
        lambda a: {
            "input": {
                "unitCampaignId": unit_campaign,
                "campaignName": "denied",
                "version": {"expectedVersion": campaign_version},
                **key("updateUnitCampaign", a),
            }
        },
    )
    if membership2:
        m(
            "removeUnitCampaignMembership",
            DOCUMENTS["removeUnitCampaignMembership"],
            lambda a: {
                "input": stage2.remove_membership_input(
                    unit_campaign,
                    str(membership2["campaignId"]),
                    int(membership2["version"]),
                    1,
                    idempotency_key=stage3.idempotency_key_for("removeUnitCampaignMembership", data_id, f"deny-{a}"),
                )
            },
        )
    m(
        "recordInventoryReceipt",
        stage2.STAGE_TWO_DOCUMENTS["recordInventoryReceipt"],
        lambda a: {
            "input": stage2.receipt_input(
                unit_campaign,
                products[0],
                1,
                idempotency_key=stage3.idempotency_key_for("recordInventoryReceipt", data_id, f"deny-{a}"),
            )
        },
        lambda a: {
            "input": stage2.receipt_input(
                str(outsider["unitCampaignId"]),
                products[0],
                1,
                idempotency_key=stage3.idempotency_key_for("recordInventoryReceipt", data_id, f"deny-{a}-x"),
            )
        },
    )
    m(
        "adjustInventory",
        stage2.STAGE_TWO_DOCUMENTS["adjustInventory"],
        lambda a: {
            "input": stage2.adjust_input(
                unit_campaign,
                products[0],
                1,
                f"denied {a}",
                idempotency_key=stage3.idempotency_key_for("adjustInventory", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "adjustCouncilOnOrder",
        stage2.STAGE_TWO_DOCUMENTS["adjustCouncilOnOrder"],
        lambda a: {
            "input": stage2.council_on_order_input(
                unit_campaign,
                products[0],
                1,
                idempotency_key=stage3.idempotency_key_for("adjustCouncilOnOrder", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "issueStockToScout",
        stage2.STAGE_TWO_DOCUMENTS["issueStockToScout"],
        lambda a: {
            "input": stage2.issue_input(
                unit_campaign,
                scout_campaign,
                profile,
                products[0],
                1,
                idempotency_key=stage3.idempotency_key_for("issueStockToScout", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "returnStockFromScout",
        stage2.STAGE_TWO_DOCUMENTS["returnStockFromScout"],
        lambda a: {
            "input": stage2.return_input(
                unit_campaign,
                scout_campaign,
                profile,
                [{"productId": products[0], "quantity": 1}],
                idempotency_key=stage3.idempotency_key_for("returnStockFromScout", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "fulfillIndividualOrderLine",
        stage2.STAGE_TWO_DOCUMENTS["fulfillIndividualOrderLine"],
        lambda a: {
            "input": stage2.fulfill_input(
                order["orderId"],
                order["lineItemId"],
                1,
                99,
                idempotency_key=stage3.idempotency_key_for("fulfillIndividualOrderLine", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "reverseIndividualOrderFulfillment",
        stage2.STAGE_TWO_DOCUMENTS["reverseIndividualOrderFulfillment"],
        lambda a: {
            "input": stage2.reverse_input(
                order["orderId"],
                order["fulfillmentId"],
                99,
                idempotency_key=stage3.idempotency_key_for("reverseIndividualOrderFulfillment", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "createShowAndSell",
        stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
        lambda a: {
            "input": stage3.create_event_input(
                unit_campaign,
                f"denied {a}",
                start_at,
                _plus_hours(start_at, 4),
                idempotency_key=stage3.idempotency_key_for("createShowAndSell", data_id, f"deny-{a}"),
            )
        },
        lambda a: {
            "input": stage3.create_event_input(
                str(outsider["unitCampaignId"]),
                f"denied {a}x",
                start_at,
                _plus_hours(start_at, 4),
                idempotency_key=stage3.idempotency_key_for("createShowAndSell", data_id, f"deny-{a}-x"),
            )
        },
    )
    m(
        "updateShowAndSell",
        stage3.STAGE_THREE_DOCUMENTS["updateShowAndSell"],
        lambda a: {
            "input": stage3.update_event_input(
                event,
                ev_version,
                address="denied",
                idempotency_key=stage3.idempotency_key_for("updateShowAndSell", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "upsertShowAndSellSlot",
        stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
        lambda a: {
            "input": stage3.upsert_slot_input(
                event,
                ev_version,
                start_at,
                _plus_hours(start_at, 1),
                2,
                label="denied",
                idempotency_key=stage3.idempotency_key_for("upsertShowAndSellSlot", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "deleteShowAndSellSlot",
        stage3.STAGE_THREE_DOCUMENTS["deleteShowAndSellSlot"],
        lambda a: {
            "input": stage3.delete_slot_input(
                event,
                extra_slot,
                ev_version,
                idempotency_key=stage3.idempotency_key_for("deleteShowAndSellSlot", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "assignShowAndSellInventory",
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        lambda a: {
            "input": stage3.assign_inventory_input(
                event,
                [(p, 2) for p in products],
                ev_version,
                idempotency_key=stage3.idempotency_key_for("assignShowAndSellInventory", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "confirmShowAndSellWork",
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        lambda a: {
            "input": stage3.confirm_work_input(
                wave_ev,
                _wave_event_version(),
                [(str(wave["slotId"]), str(wave_membership["profileId"]), 10)],
                idempotency_key=stage3.idempotency_key_for("confirmShowAndSellWork", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "signupScoutForShowAndSellSlot",
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        lambda a: {
            "input": stage3.signup_input(
                event,
                slot_one,
                scout_campaign,
                profile,
                idempotency_key=stage3.idempotency_key_for("signupScoutForShowAndSellSlot", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "cancelShowAndSellSignup",
        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
        lambda a: {
            "input": stage3.cancel_signup_input(
                event,
                slot_one,
                profile,
                1,
                idempotency_key=stage3.idempotency_key_for("cancelShowAndSellSignup", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "cancelShowAndSell",
        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSell"],
        lambda a: {
            "input": stage3.cancel_event_input(
                event,
                ev_version,
                f"denied {a}",
                idempotency_key=stage3.idempotency_key_for("cancelShowAndSell", data_id, f"deny-{a}"),
            )
        },
    )
    m(
        "createOrder",
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        lambda a: {
            "input": stage2.custody_sale_input(
                profile,
                scout_campaign,
                products[0],
                1,
                f"denied {a}",
                idempotency_key=stage3.idempotency_key_for("createOrder", data_id, f"deny-{a}"),
            )
        },
    )
    fake_sale = "SALE#stage6-does-not-exist"
    fake_weowe = "WEOWE#stage6-does-not-exist"
    wave_ev = str(((ctx.get("progress") or {}).get("wave") or {}).get("showAndSellId") or "") or event

    def _live_sale_version(sale_id: str) -> int:
        rows = api.gql(
            alex_token(ctx),
            DOCUMENTS["showAndSellSales"],
            {"showAndSellId": wave_ev, "page": {"limit": 20}},
        )["showAndSellSales"]["items"]
        row = next((r for r in rows if str(r.get("saleId")) == sale_id), None)
        return int((row or {}).get("revision") or 1)

    def _wave_event_version() -> int:
        return int(
            api.gql(alex_token(ctx), stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": wave_ev})[
                "showAndSell"
            ]["version"]
        )

    def real_sale() -> str:
        return str((ctx.get("waveReal") or {}).get("saleId") or fake_sale)

    def real_weowe() -> str:
        return str((ctx.get("waveReal") or {}).get("weOweId") or fake_weowe)

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    m(
        "createShowAndSellSale",
        RACE_DOCUMENTS["createShowAndSellSale"],
        lambda a: {
            "input": _sale_input(
                wave_ev,
                (
                    dt.datetime.fromisoformat(str(wave["startAt"])).replace(tzinfo=dt.timezone.utc)
                    + dt.timedelta(minutes=2)
                ).isoformat(),
                products[0],
                1,
                f"denied {a}",
                _wave_event_version(),
                stage3.idempotency_key_for("createShowAndSellSale", data_id, f"deny-{a}"),
            )
        },
        lambda a: {
            "input": _sale_input(
                str(outsider["showAndSellId"]),
                now_iso,
                products[0],
                1,
                f"cross denied {a}",
                ev_version,
                stage3.idempotency_key_for("createShowAndSellSale", data_id, f"cross-deny-{a}"),
            )
        },
    )
    m(
        "correctShowAndSellSale",
        DOCUMENTS["correctShowAndSellSale"],
        lambda a: {
            "input": {
                "showAndSellId": wave_ev,
                "saleId": real_sale(),
                "saleVersion": {"expectedVersion": _live_sale_version(real_sale())},
                "version": {"expectedVersion": _wave_event_version()},
                "buyerName": f"denied {a}",
                "lineItems": [{"productId": products[0], "immediateQty": 1, "weOweQty": 0}],
                "paymentMethodCode": "CASH",
                "reason": "AUTH denial probe",
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for("correctShowAndSellSale", data_id, f"deny-{a}")
                },
            }
        },
    )
    m(
        "voidShowAndSellSale",
        DOCUMENTS["voidShowAndSellSale"],
        lambda a: {
            "input": {
                "showAndSellId": wave_ev,
                "saleId": real_sale(),
                "saleVersion": {"expectedVersion": _live_sale_version(real_sale())},
                "version": {"expectedVersion": _wave_event_version()},
                "reason": "AUTH denial probe",
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for("voidShowAndSellSale", data_id, f"deny-{a}")
                },
            }
        },
    )
    m(
        "updateShowAndSellRoundingDraft",
        DOCUMENTS["updateShowAndSellRoundingDraft"],
        lambda a: {
            "input": {
                "showAndSellId": wave_ev,
                "assignments": [],
                "version": {"expectedVersion": _wave_event_version()},
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for("updateShowAndSellRoundingDraft", data_id, f"deny-{a}")
                },
            }
        },
    )
    m(
        "finalizeShowAndSell",
        RACE_DOCUMENTS["finalizeShowAndSell"],
        lambda a: {
            "input": _finalize_input(
                wave_ev,
                [],
                0,
                _wave_event_version(),
                stage3.idempotency_key_for("finalizeShowAndSell", data_id, f"deny-{a}"),
            )
        },
        lambda a: {
            "input": _finalize_input(
                str(outsider["showAndSellId"]),
                [],
                0,
                ev_version,
                stage3.idempotency_key_for("finalizeShowAndSell", data_id, f"cross-deny-{a}"),
            )
        },
    )
    m(
        "reopenShowAndSell",
        RACE_DOCUMENTS["reopenShowAndSell"],
        lambda a: {
            "input": {
                "showAndSellId": wave_ev,
                "reason": f"denied {a}",
                "version": {"expectedVersion": _wave_event_version()},
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for("reopenShowAndSell", data_id, f"deny-{a}")
                },
            }
        },
        lambda a: {
            "input": {
                "showAndSellId": str(outsider["showAndSellId"]),
                "reason": f"cross denied {a}",
                "version": {"expectedVersion": ev_version},
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for("reopenShowAndSell", data_id, f"cross-deny-{a}")
                },
            }
        },
    )
    m(
        "setWeOweReservation",
        DOCUMENTS["setWeOweReservation"],
        lambda a: {
            "input": {
                "weOweId": real_weowe(),
                "targetReservedQty": 1,
                "version": {"expectedVersion": 1},
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for("setWeOweReservation", data_id, f"deny-{a}")
                },
            }
        },
    )
    m(
        "fulfillWeOwe",
        DOCUMENTS["fulfillWeOwe"],
        lambda a: {
            "input": {
                "weOweId": real_weowe(),
                "quantity": 1,
                "source": "KERNEL_STOCK",
                "version": {"expectedVersion": 1},
                "idempotency": {"idempotencyKey": stage3.idempotency_key_for("fulfillWeOwe", data_id, f"deny-{a}")},
            }
        },
    )
    m(
        "requestUnitPaymentMethodQrUpload",
        DOCUMENTS["requestUnitPaymentMethodQrUpload"],
        lambda a: {
            "input": {
                "unitId": unit,
                "paymentMethodId": str(ctx["paymentMethodId"]),
                "contentType": "image/png",
                "sha256": "0" * 64,
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for(
                        "requestUnitPaymentMethodQrUpload", data_id, f"deny-{a}"
                    )
                },
            }
        },
        lambda a: {
            "input": {
                "unitId": str(outsider["unitId"]),
                "paymentMethodId": str(ctx["paymentMethodId"]),
                "contentType": "image/png",
                "sha256": "0" * 64,
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for(
                        "requestUnitPaymentMethodQrUpload", data_id, f"cross-deny-{a}"
                    )
                },
            }
        },
    )
    m(
        "confirmUnitPaymentMethodQrUpload",
        DOCUMENTS["confirmUnitPaymentMethodQrUpload"],
        lambda a: {
            "input": {
                "unitId": unit,
                "paymentMethodId": str(ctx["paymentMethodId"]),
                "s3Key": f"unit-payment-qr/{unit}/stage6-does-not-exist",
                "version": {"expectedVersion": 1},
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for(
                        "confirmUnitPaymentMethodQrUpload", data_id, f"deny-{a}"
                    )
                },
            }
        },
    )
    m(
        "deleteUnitPaymentMethodQrCode",
        DOCUMENTS["deleteUnitPaymentMethodQrCode"],
        lambda a: {
            "input": {
                "unitId": unit,
                "paymentMethodId": str(ctx["paymentMethodId"]),
                "version": {"expectedVersion": 1},
                "idempotency": {
                    "idempotencyKey": stage3.idempotency_key_for("deleteUnitPaymentMethodQrCode", data_id, f"deny-{a}")
                },
            }
        },
    )
    m(
        "createUnit",
        SETUP_DOCUMENTS["createUnit"],
        lambda a: {
            "input": {
                "unitType": UNIT_TYPE,
                "unitNumber": 1,
                "city": UNIT_CITY,
                "state": UNIT_STATE,
                "displayName": f"denied {a}",
                "timezone": stage3.UNIT_TIMEZONE,
                **key("createUnit", a),
            }
        },
        only=("anon", "api_key"),
    )
    m(
        "redeemUnitInvite",
        DOCUMENTS["redeemUnitInvite"],
        lambda a: {"input": {"inviteCode": ctx["invites"]["active"], **key("redeemUnitInvite", a)}},
        only=("anon", "api_key"),
    )
    m(
        "joinUnitCampaign",
        SETUP_DOCUMENTS["joinUnitCampaign"],
        lambda a: {
            "input": {
                "joinCode": str(ctx["lane"].get("joinCode") or join_code_of(alex_token(ctx), unit, unit_campaign)),
                "campaignId": scout_campaign,
                **key("joinUnitCampaign", a),
            }
        },
        only=("riley", "anon", "api_key"),
    )
    return specs


IAM_DENIED_TABLES: frozenset[str] = frozenset(
    {
        "user-campaigns",
        "scout-credit",
        "we-owe",
        "show-and-sells",
        "campaign-inventory",
        "inventory",
        "order-fulfillments",
        "user-profiles",
        "tokens",
    }
)


def amendment_b_inventories(ctx: Mapping[str, Any], events: Sequence[str]) -> tuple[list[dict[str, Any]], list[str]]:

    def collect_values(key_suffix: str, value: Any) -> list[str]:
        found: list[str] = []
        if isinstance(value, Mapping):
            for key, inner in value.items():
                if isinstance(inner, str) and str(key) == key_suffix:
                    found.append(inner)
                elif isinstance(inner, (Mapping, list)):
                    found.extend(collect_values(key_suffix, inner))
        elif isinstance(value, list):
            for inner in value:
                found.extend(collect_values(key_suffix, inner))
        return found

    def prefixed(value: str, prefix: str) -> str:
        return value if value.startswith(f"{prefix}#") else f"{prefix}#{value}"

    profiles = sorted({str(v) for v in collect_values("profileId", ctx)})
    scouts = sorted({str(v) for v in [ctx.get("scoutCampaignId")] if v})
    for extra in ("membership2", "membershipWave", "limitsScoutCampaign", "limitsScoutCampaign2"):
        inner = ctx.get(extra) or {}
        for key in ("scoutCampaignId", "campaignId"):
            if isinstance(inner, Mapping) and inner.get(key):
                scouts.append(str(inner[key]))
    scouts = sorted(set(scouts))
    unit_campaigns = sorted(
        {
            str(v)
            for v in (
                ctx.get("unitCampaignId"),
                ctx.get("limitsUnitCampaignId"),
                ctx.get("preflightUnitCampaignId"),
            )
            if v
        }
    )
    order = ctx.get("order") if isinstance(ctx.get("order"), Mapping) else {}
    order_ids = sorted({str(order["orderId"])}) if order.get("orderId") else []
    order_fulfillments_written = bool(order.get("fulfillmentId"))
    denial = "dynamodb:Scan denied to kernelworx-qa-ue1-dev (docs/QA_FIXTURE_RUNBOOK.md)"
    demonstrated: dict[str, list[str]] = {
        "show-and-sells": [f"SHOW_AND_SELL#{event}" for event in events],
        "user-profiles": [prefixed(pr, "PROFILE") for pr in profiles],
        "user-campaigns": [prefixed(c, "CAMPAIGN") for c in scouts],
        "campaign-inventory": [f"UNIT_CAMPAIGN#{uc}" for uc in unit_campaigns],
        "inventory": [f"UNIT_CAMPAIGN#{uc}" for uc in unit_campaigns],
        "order-fulfillments": [prefixed(order_id, "ORDER") for order_id in order_ids],
    }
    denied_tables: list[dict[str, Any]] = []
    for table in sorted(IAM_DENIED_TABLES):
        prefixes = sorted(set(demonstrated.get(table, [])))
        written = table in {
            "show-and-sells",
            "user-profiles",
            "user-campaigns",
            "campaign-inventory",
            "inventory",
        } or (table == "order-fulfillments" and order_fulfillments_written)
        entry: dict[str, Any] = {
            "table": table,
            "attribution": denial,
            "keyPrefixes": prefixes,
            "written": written,
        }
        if written and not prefixes:
            entry["note"] = (
                "this attempt wrote into this table but no stored key shape was demonstrated "
                "for it - the enumeration is incomplete and the gate fails on it"
            )
        if not written and not prefixes:
            if table == "we-owe":
                entry["note"] = (
                    "audited: the We Owe obligations and fulfillments this lane mints are "
                    "WE_OWE#<weOweId> sort keys inside the SHOW_AND_SELL partition of "
                    "show-and-sells (show_and_sell_sale_models.py:463, unit_operations.py:12180), "
                    "not rows of this table; the show-and-sells entry above already names that "
                    "partition, and the denial bars this table's wide check regardless"
                )
            elif table == "scout-credit":
                entry["note"] = (
                    "audited: the credits this lane's finalization mints are the CREDIT# rows "
                    "inside the SHOW_AND_SELL partition of show-and-sells (pinned by "
                    "tests/unit/test_qa_fixture.py), not rows of this table; no write here is "
                    "demonstrated, and the denial bars the table-wide check regardless"
                )
            else:
                entry["note"] = (
                    "the lane wrote no row into this table that its own product reads and sweep "
                    "tokens demonstrate; the denial bars the table-wide check regardless"
                )
        denied_tables.append(entry)

    retained: list[str] = []
    memberships: list[tuple[str, str]] = []
    main_uc = str(ctx.get("unitCampaignId") or "")
    if main_uc and ctx.get("profileId"):
        memberships.append((main_uc, str(ctx["profileId"])))
    for key in ("membership2", "membershipWave"):
        membership = ctx.get(key) if isinstance(ctx.get(key), Mapping) else {}
        if main_uc and membership.get("profileId"):
            memberships.append((main_uc, str(membership["profileId"])))
    limits_uc = str(ctx.get("limitsUnitCampaignId") or "")
    for key in ("limitsScoutCampaign", "limitsScoutCampaign2"):
        membership = ctx.get(key) if isinstance(ctx.get(key), Mapping) else {}
        if limits_uc and membership.get("profileId"):
            memberships.append((limits_uc, str(membership["profileId"])))
    for uc, profile_id in dict.fromkeys(memberships):
        profile = prefixed(profile_id, "PROFILE")
        retained.append(
            f"roster audit: UNIT_CAMPAIGN#{uc}/MEMBERSHIP#{profile} in the unit-campaigns "
            "table - the membership was soft-removed (removeUnitCampaignMembership; "
            "guard_release_action only clears the active-join guard attributes) and the row "
            "stays as removal audit. The sweep names this Unit Campaign but sends no profile= "
            "token by design, so _rule_unit_campaigns keeps every MEMBERSHIP# row here."
        )
    return denied_tables, retained


_TOKENS: dict[str, str] = {}


def alex_token(_ctx: Mapping[str, Any] | None = None) -> str:
    return _TOKENS["alex"]


def join_code_of(admin: str, unit_id: str, unit_campaign_id: str) -> str:
    rows = api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": unit_id})["unitCampaigns"][
        "items"
    ]
    return str(next(r.get("joinCode") or "" for r in rows if r.get("unitCampaignId") == unit_campaign_id))


EXPECTED_BY_ACTOR: dict[str, set[str]] = {
    "riley": DENIED_UNGRANTED,
    "casey": DENIED_UNGRANTED,
    "cross": {"NOT_FOUND"},
    "anon": DENIED_ANONYMOUS,
    "api_key": DENIED_ANONYMOUS,
}


def _invariant_row(phase: str, before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    changed = {k: {"before": before.get(k), "after": after.get(k)} for k in before if before.get(k) != after.get(k)}
    return {
        "acceptance": "AUTH-INVARIANT",
        "field": f"({phase})",
        "actor": "lane",
        "expected": "no state change",
        "observed": "no state change" if not changed else "CHANGED",
        "pass": not changed,
        "detail": json.dumps(changed, default=str)[:2000],
    }


def run_probe(spec: Mapping[str, Any], actor: str, tokens: Mapping[str, str], api_key: str) -> dict[str, Any]:
    args = dict((spec["cross"] if actor == "cross" else spec["args"])(actor))
    if actor == "api_key":
        body = gql_api_key(api_key, spec["doc"], args)
    else:
        token = (
            "" if actor == "anon" else tokens["casey" if actor == "casey" else ("alex" if actor == "cross" else actor)]
        )
        body = api.gql_raw(token, spec["doc"], args)
    codes = _codes(body)
    data = body.get("data")
    leaked = bool(data) and any(value is not None for value in data.values())
    expected = EXPECTED_BY_ACTOR[actor]
    refused = bool(codes) and all(code in expected for code in codes)
    passed = (not leaked) and refused
    if spec.get("caller_scoped") and actor == "casey":
        passed = leaked
        expected_text = "answered (own Scout view)"
    else:
        expected_text = "/".join(sorted(expected))
    return {
        "acceptance": {
            "riley": "AUTH-U-03",
            "casey": "AUTH-U-02",
            "cross": "AUTH-U-05",
            "anon": "AUTH-U-04",
            "api_key": "AUTH-C-01",
        }[actor],
        "field": str(spec["field"]),
        "actor": actor,
        "expected": expected_text,
        "observed": ",".join(codes) if codes else ("DATA" if leaked else "NO-CODE"),
        "pass": passed,
        "detail": (body.get("errors") or [{}])[0].get("message", "")[:200] if body.get("errors") else "",
    }


def _blocked_table(line: str) -> str:
    parts = str(line).split()
    return parts[1].rstrip(":") if len(parts) > 1 else ""


def _sweep_gate(
    classes: Mapping[str, Any], blocked: Sequence[str], code: int, census: Mapping[str, str], step_rows: Sequence[Any]
) -> dict[str, Any]:
    unproven = [
        line for line in classes["blocked"] if not stage3.is_census_statement(census.get(_blocked_table(line), ""))
    ]
    verdict = stage2.sweep_verdict(
        left=classes["left"],
        failed=classes["failed"],
        unknown=classes["unknown"],
        history=classes["history"],
        blocked=blocked,
        unproven=unproven,
        exit_code=code,
    )
    if stage2.cleanup_failures(step_rows) and verdict != stage2.CLEANUP_FAILED:
        verdict = stage2.CLEANUP_FAILED
    return {"unproven": unproven, "verdict": verdict}


def residue_census(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, str]:
    from tests.e2e import show_sell_signup_lane as lane3

    campaigns = [str(ctx["unitCampaignId"])] if ctx.get("unitCampaignId") else []
    for extra in ("limitsUnitCampaignId", "preflightUnitCampaignId"):
        if ctx.get(extra):
            campaigns.append(str(ctx[extra]))
    if ctx.get("outsider") and ctx["outsider"].get("unitCampaignId"):
        campaigns.append(str(ctx["outsider"]["unitCampaignId"]))
    scouts = [str(ctx["scoutCampaignId"])] if ctx.get("scoutCampaignId") else []
    if ctx.get("membership2"):
        scouts.append(str(ctx["membership2"]["scoutCampaignId"]))
    if ctx.get("limitsScoutCampaign"):
        scouts.append(str(ctx["limitsScoutCampaign"]["campaignId"]))
    orders = [str(ctx["order"]["orderId"])] if ctx.get("orderCreated") else []
    return stage3.stage_three_residue_census(lane3.census_transport(tokens["alex"]), campaigns, scouts, orders)


def post_teardown_read_back(tokens: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, Any]:

    uuid_re = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

    def collect_events(value: Any) -> list[str]:
        found: list[str] = []
        if isinstance(value, Mapping):
            for key, inner in value.items():
                if (
                    isinstance(inner, str)
                    and uuid_re.match(inner)
                    and (str(key).endswith("howAndSellId") or "Event" in str(key) or str(key).endswith("event"))
                ):
                    found.append(inner)
                elif isinstance(inner, (Mapping, list)):
                    found.extend(collect_events(inner))
        elif isinstance(value, list):
            for inner in value:
                found.extend(collect_events(inner))
        return found

    events = list(dict.fromkeys(collect_events(ctx)))
    alex = str(tokens["alex"])
    rows: list[dict[str, Any]] = []

    def gone(body: Mapping[str, Any]) -> bool:
        codes = _codes(body)
        data = body.get("data")
        answered = bool(data) and any(value is not None for value in data.values())
        if data and not answered:
            return not codes or all(code == "NOT_FOUND" for code in codes)
        if answered:
            items = next(
                (value.get("items") for value in data.values() if isinstance(value, Mapping) and "items" in value),
                None,
            )
            if isinstance(items, list):
                return not items
            return False
        return bool(codes) and all(code == "NOT_FOUND" for code in codes)

    def row(table: str, read: str, document: str, args: Mapping[str, Any]) -> None:
        body = api.gql_raw(alex, document, dict(args))
        cleared = gone(body)
        rows.append(
            {
                "table": table,
                "read": read,
                "names": {k: str(v)[:36] for k, v in args.items()},
                "observed": "gone" if cleared else ("DATA" if (body.get("data") or {}) else ",".join(_codes(body))),
                "pass": cleared,
            }
        )

    if ctx.get("unitId"):
        row("units", "unit", SETUP_DOCUMENTS["unitMetadata"], {"unitId": str(ctx["unitId"])})
    wave_membership = ctx.get("membershipWave") or {}
    if wave_membership.get("scoutCampaignId"):
        body = api.gql_raw(
            str(tokens["casey"]), DOCUMENTS["getCampaign"], {"campaignId": str(wave_membership["scoutCampaignId"])}
        )
        cleared = gone(body)
        rows.append(
            {
                "table": "scout-campaigns",
                "read": "getCampaign (wave Scout campaign, read by its own owner)",
                "names": {"campaignId": str(wave_membership["scoutCampaignId"])[:36]},
                "observed": "gone" if cleared else ("DATA" if (body.get("data") or {}) else ",".join(_codes(body))),
                "pass": cleared,
            }
        )
    for event in events:
        row("show-and-sells", "showAndSell", stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event})
        row(
            "allocations",
            "eventInventoryAllocations",
            stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
            {"unitCampaignId": str(ctx["unitCampaignId"]), "showAndSellId": event},
        )
        row(
            "signups",
            "showAndSellSignups",
            stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
            {"showAndSellId": event, "page": {"limit": 10}},
        )
        row("sales", "showAndSellSales", DOCUMENTS["showAndSellSales"], {"showAndSellId": event, "page": {"limit": 10}})
        row(
            "finalizations",
            "showAndSellFinalizations",
            DOCUMENTS["showAndSellFinalizations"],
            {"showAndSellId": event},
        )
    denied_tables, retained = amendment_b_inventories(ctx, events)

    unverified: list[str] = []
    ambiguous = {"units", "show-and-sells", "allocations", "signups", "sales", "finalizations"}
    guarded = sorted({str(row["table"]) for row in rows if str(row["table"]) in ambiguous})
    if guarded:
        unverified.append(
            ", ".join(guarded) + ": product reads answer through a Unit-admin guard that dies with the Unit, and the "
            "direct Sweep is BLOCKED to the QA identity (Scan denied, no grant minted by a lane) - "
            "removal rides the Unit-cascade product path, the only supported deletion, but no "
            "supported read distinguishes absence from lost access after it"
        )
    if rows and all(r["pass"] for r in rows):
        verdict = "cleared-unverified" if unverified else "cleared"
    else:
        verdict = "not-cleared"
    return {
        "rows": rows,
        "verdict": verdict,
        "unverified": unverified,
        "deniedTables": denied_tables,
        "retainedByDesign": retained,
    }


def extra_sweep_tokens(ctx: Mapping[str, Any], tokens: Mapping[str, str]) -> list[str]:
    data_id = str(ctx.get("dataId") or "")

    def bare(value: Any) -> str:
        return str(value).split("#", 1)[1] if "#" in str(value) else str(value)

    tokens = [f"data-id={data_id}"] if data_id else []
    answered_events = [str(ctx["showAndSellId"])] if ctx.get("showAndSellId") else []
    for key in ("wave", "authpWave"):
        entry = (ctx.get("progress") or {}).get(key) or ctx.get(key) or {}
        if isinstance(entry, Mapping) and entry.get("showAndSellId"):
            answered_events.append(str(entry["showAndSellId"]))
    for event_id in dict.fromkeys(answered_events):
        tokens.append(f"show-and-sell={bare(event_id)}")
    if ctx.get("outsider"):
        tokens += [
            f"unit={bare(ctx['outsider']['unitId'])}",
            f"unit-campaign={bare(ctx['outsider']['unitCampaignId'])}",
            f"show-and-sell={bare(ctx['outsider']['showAndSellId'])}",
        ]
    if (ctx.get("order") or {}).get("orderId"):
        tokens.append(f"order={ctx['order']['orderId']}")
    if ctx.get("membership2"):
        tokens.append(f"campaign={bare(ctx['membership2']['scoutCampaignId'])}")
    if ctx.get("membershipWave"):
        tokens.append(f"campaign={bare(ctx['membershipWave']['scoutCampaignId'])}")
    if ctx.get("scratchUnitId"):
        tokens.append(f"unit={bare(ctx['scratchUnitId'])}")
    for operation, step in (
        ("createUnit", "unit"),
        ("createUnitCampaign", "campaign"),
        ("joinUnitCampaign", "join"),
        ("createUnit", "outsider-unit"),
        ("createUnitCampaign", "outsider-campaign"),
        ("createShowAndSell", "outsider-event"),
        ("cancelShowAndSell", "outsider-cancel"),
        ("joinUnitCampaign", "join-second"),
        ("createUnitInvite", "invite-1"),
        ("createUnitInvite", "invite-2"),
        ("createUnitInvite", "invite-3"),
        ("revokeUnitInvite", "invite-2"),
        ("redeemUnitInvite", "casey"),
        ("createUnitPaymentMethod", "pm-1"),
        ("updateUnitPaymentMethod", "pm-1"),
        ("updateShowAndSell", "update"),
        ("confirmShowAndSellWork", "work"),
        ("issueStockToScout", "issue"),
        ("returnStockFromScout", "return"),
        ("createOrder", "sale"),
        ("fulfillIndividualOrderLine", "fulfil"),
        ("reverseIndividualOrderFulfillment", "reverse"),
        ("updateUnit", "rename"),
        ("updateUnitCampaign", "rename"),
        ("removeUnitCampaignMembership", "remove-second"),
        ("deactivateUnitPaymentMethod", "pm-1"),
    ):
        tokens.append(f"idem={stage3.idempotency_key_for(operation, data_id, step)}")
    return tokens


def census(tokens: Mapping[str, str]) -> dict[str, Any]:
    units = api.gql(tokens["alex"], stage2.STAGE_TWO_SUPPORT_DOCUMENTS["myUnits"], {"page": {"limit": 100}})
    profiles = api.my_profiles(tokens["morgan"])
    campaigns: list[str] = []
    positions: list[str] = []
    for row in units["myUnits"]["items"]:
        unit_id = str(row.get("unitId") or "")
        if not unit_id:
            continue
        for campaign in api.gql(
            tokens["alex"], stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": unit_id}
        )["unitCampaigns"]["items"]:
            campaign_id = str(campaign.get("unitCampaignId") or "")
            campaigns.append(f"{unit_id}/{campaign_id}:{campaign.get('campaignYear')}:{campaign.get('isActive')}")
            try:
                for position in api.gql(
                    tokens["alex"],
                    stage2.STAGE_TWO_DOCUMENTS["inventoryPositions"],
                    {"unitCampaignId": campaign_id},
                )["inventoryPositions"]["items"]:
                    positions.append(
                        f"{campaign_id}/{position.get('productId')}:k{position.get('kernelPhysicalQty')}"
                        f":s{position.get('soldInPossessionQty')}:c{position.get('councilOnOrderQty')}"
                        f":a{position.get('assignedOpenQty')}:u{position.get('unassignedKernelQty')}"
                    )
            except (
                api.GraphQLError,
                http.client.HTTPException,
                OSError,
                RuntimeError,
                ValueError,
                KeyError,
                TypeError,
            ) as exc:
                positions.append(f"{campaign_id}:position-read-error:{type(exc).__name__}")
    return {
        "alexUnits": sorted(str(row.get("displayName") or "") for row in units["myUnits"]["items"]),
        "alexUnitIds": {
            str(row.get("unitId") or ""): str(row.get("displayName") or "")
            for row in units["myUnits"]["items"]
            if row.get("unitId")
        },
        "morganProfiles": sorted(str(row.get("profileId") or "") for row in profiles),
        "alexCampaigns": sorted(campaigns),
        "alexPositions": sorted(positions),
    }


def deployment_identity(app_url: str) -> dict[str, Any]:
    return deploy_support.deployment_identity(app_url)


def _release_signups_direct(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> list[str]:
    released: list[str] = []
    morgan = tokens["morgan"]
    profile = str(ctx.get("profileId") or "")
    if not profile:
        return released
    try:
        commitments = api.gql(
            morgan,
            stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
            {"profileId": profile, "page": {"limit": 100}},
        )["myScoutCommitments"]["items"]
    except api.GraphQLError:
        return released
    data_id = str(ctx["dataId"])
    for event_id in {str(ctx.get("showAndSellId") or ""), str((ctx.get("outsider") or {}).get("showAndSellId") or "")}:
        for row in commitments:
            if str(row.get("showAndSellId")) != event_id or str(row.get("status")) == "CANCELLED":
                continue
            body = api.gql_raw(
                morgan,
                stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                {
                    "input": stage3.cancel_signup_input(
                        event_id,
                        str(row.get("slotId")),
                        profile,
                        int(row.get("signupVersion") or 1),
                        idempotency_key=stage3.idempotency_key_for("cancelShowAndSellSignup", data_id, "crash-release"),
                    )
                },
            )
            released.append(
                f"{event_id}/{row.get('slotId')}: {'cancelled' if not body.get('errors') else str(body['errors'][0].get('message'))[:80]}"
            )
    return released


def _payment_method_version(token: str, unit_id: str, payment_method_id: str) -> int:
    for row in api.gql(token, DOCUMENTS["unitPaymentMethods"], {"unitId": unit_id, "includeInactive": True})[
        "unitPaymentMethods"
    ]:
        if str(row.get("paymentMethodId")) == payment_method_id:
            return int(row.get("version") or 1)
    raise AssertionError("the payment method vanished before its teardown step")


def _wait_board_state(
    admin: str,
    event_id: str,
    want: Sequence[str],
    horizon: float,
    persona: str = "",
    tokens: dict[str, str] | None = None,
) -> str:
    deadline = time.monotonic() + horizon
    last = ""
    re_mints = 0
    while time.monotonic() < deadline:
        try:
            last = str(
                api.gql(admin, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id})["showAndSell"][
                    "status"
                ]
            )
        except api.GraphQLError as error:
            if persona and "Token has expired" in str(error) and persona in PERSONA_IDS:
                if re_mints >= 2:
                    raise RuntimeError(
                        f"identity {persona!r} answers 'Token has expired' after {re_mints} re-mints"
                    ) from error
                re_mints += 1
                admin = lane_sign_in(PERSONA_IDS[persona])
                _TOKENS[persona] = admin
                if tokens is not None:
                    tokens[persona] = admin
                time.sleep(1.0)
                continue
            raise
        if last in want:
            return admin
        time.sleep(15.0)
    raise RuntimeError(f"wave board {event_id} answers {last!r} after the horizon; expected {'/'.join(want)}")


def _void_wave_sale(admin: str, wave_event: str, sale_row: Mapping[str, Any], data_id: str) -> str:
    return str(
        api.gql(
            admin,
            DOCUMENTS["voidShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": wave_event,
                    "saleId": str(sale_row["saleId"]),
                    "saleVersion": {"expectedVersion": int(sale_row.get("revision") or 1)},
                    "version": {"expectedVersion": _event_version(admin, wave_event)},
                    "reason": "WORK-190 teardown: the pool closes with what the product lets it close",
                    **_key(
                        stage3.idempotency_key_for(
                            "voidShowAndSellSale", data_id, f"wave-teardown-void-{str(sale_row['saleId'])[:8]}"
                        )
                    ),
                }
            },
        )
    )


def _wave_place_released(casey_token: str, wave_event: str, profile_id: str) -> str:
    commitments = api.gql(
        casey_token,
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": profile_id, "page": {"limit": 100}},
    )["myScoutCommitments"]["items"]
    standing = next(
        (
            item
            for item in commitments
            if str(item.get("showAndSellId")) == wave_event and str(item.get("status")) not in ("CANCELLED",)
        ),
        None,
    )
    if standing is not None:
        raise AssertionError(
            f"the wave place still stands as {standing.get('status')!r} on the Scout's commitment read"
        )
    return "released: the commitment read answers no standing place for that board"


def _assert_delete_order_refused(token: str, order_id: str) -> str:
    raw = api.gql_raw(token, DOCUMENTS["deleteOrder"], {"orderId": order_id})
    codes = [str(item.get("code") or "") for item in api.error_summaries(raw)]
    assert "CONFLICT" in codes, f"expected deleteOrder to refuse {order_id} with CONFLICT, got {raw!r}"
    assert (raw.get("data") or {}).get("deleteOrder") is not True, (
        f"deleteOrder unexpectedly deleted {order_id}: {raw!r}"
    )
    return "refused with CONFLICT (rows retained for table sweep)"


def _assert_delete_campaign_refused(token: str, campaign_id: str) -> str:
    raw = api.gql_raw(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"], {"campaignId": campaign_id})
    errors = list(api.error_summaries(raw))
    codes = [str(item.get("code") or "") for item in errors]
    assert "CONFLICT" in codes, f"expected deleteCampaign to refuse {campaign_id} with CONFLICT, got {raw!r}"
    messages = " ".join(str(item.get("message") or "") for item in errors)
    assert "unit-linked order" in messages.lower(), (
        f"expected deleteCampaign refusal for {campaign_id} to cite the Unit-linked Order, got {raw!r}"
    )
    assert (raw.get("data") or {}).get("deleteCampaign") is not True, (
        f"deleteCampaign unexpectedly deleted {campaign_id}: {raw!r}"
    )
    return "refused with CONFLICT citing Unit-linked Order (rows retained for table sweep)"


def _run_lane_teardown_deferring_campaign_delete(
    lane3: Any,
    admin_token: str,
    scout_token: str,
    lane: Mapping[str, Any],
    progress: Mapping[str, Any],
    *,
    has_retained_order: bool,
) -> list[dict[str, str]]:
    """Run lane3.teardown without deleting the Scout Campaign while its Unit-linked Order stands."""
    if not has_retained_order or not lane.get("scoutCampaignId"):
        return list(lane3.teardown(admin_token, scout_token, lane, progress))
    rows = list(lane3.teardown(admin_token, scout_token, {**lane, "scoutCampaignId": ""}, progress))
    rows.append(
        stage3.run_cleanup_step(
            "§3.7.7 remove the lane's roster join",
            lambda: lane3._remove_join(admin_token, str(lane["dataId"]), lane),
        )
    )
    return rows


def _return_scout_custody(
    admin_token: str,
    unit_campaign_id: str,
    scout_campaign_id: str,
    scout_profile_id: str,
    idempotency_key: str,
) -> str:
    rows = list(
        (
            api.gql(
                admin_token,
                stage2.STAGE_TWO_DOCUMENTS["scoutCustodyBalances"],
                {"unitCampaignId": unit_campaign_id},
            ).get("scoutCustodyBalances")
            or {}
        ).get("items")
        or []
    )
    items = [
        {"productId": str(row["productId"]), "quantity": int(row["withScoutQty"])}
        for row in rows
        if str(row.get("profileId") or "") == scout_profile_id
        and str(row.get("campaignId") or "") == scout_campaign_id
        and int(row.get("withScoutQty") or 0) > 0
    ]
    if not items:
        return "no remaining custody for this Scout Campaign"
    api.gql(
        admin_token,
        stage2.STAGE_TWO_DOCUMENTS["returnStockFromScout"],
        {
            "input": stage2.return_input(
                unit_campaign_id,
                scout_campaign_id,
                scout_profile_id,
                items,
                idempotency_key=idempotency_key,
            )
        },
    )
    return f"returned {sum(item['quantity'] for item in items)} unit(s) across {len(items)} custody row(s)"


def teardown_and_sweep(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    from tests.e2e import show_sell_signup_lane as lane3

    census = residue_census(tokens, ctx)
    lane = ctx.get("lane") or {}
    progress = ctx.get("progress") or {}
    data_id = str(ctx.get("dataId") or "")
    has_retained_order = bool(ctx.get("orderCreated") or (ctx.get("order") or {}).get("orderId"))
    cleanup_rows = []
    if lane:
        cleanup_rows.extend(
            _run_lane_teardown_deferring_campaign_delete(
                lane3,
                tokens["alex"],
                tokens["morgan"],
                lane,
                progress,
                has_retained_order=has_retained_order,
            )
        )
    wave = progress.get("wave") or {}
    if wave:
        wave_event = str(wave["showAndSellId"])

        def _close_wave() -> str:
            wave_state = str(
                api.gql(tokens["alex"], stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": wave_event})[
                    "showAndSell"
                ]["status"]
            )
            if wave_state == "FINALIZED":
                notes: list[str] = []
                active = [
                    signup
                    for signup in api.gql(
                        tokens["alex"],
                        stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
                        {"showAndSellId": wave_event, "page": {"limit": 10}},
                    )["showAndSellSignups"]["items"]
                    if str(signup.get("status")) == "ACTIVE"
                ]
                for signup in active:
                    refusal = api.gql_raw(
                        tokens["alex"],
                        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                        {
                            "input": stage3.cancel_signup_input(
                                wave_event,
                                str(signup["slotId"]),
                                str(signup["profileId"]),
                                int(signup["version"]),
                                idempotency_key=stage3.idempotency_key_for(
                                    "cancelShowAndSellSignup",
                                    data_id,
                                    f"wave-finalized-refusal-{str(signup['slotId'])[:8]}-{str(signup['profileId'])[:8]}",
                                ),
                            )
                        },
                    )
                    if not refusal.get("errors"):
                        raise AssertionError(
                            "the admin cancel RELEASED a finalized board's place: the approved close is not immutable"
                        )
                    message = str((refusal.get("errors") or [{}])[0].get("message", ""))
                    if "finalized" not in message.lower() and "reopen" not in message.lower():
                        raise AssertionError(
                            f"the finalized-board cancel refused with the wrong sentence: {message[:160]!r}"
                        )
                    notes.append(f"finalized cancel refused by name ({message[:90]})")
                if active:
                    api.gql(
                        tokens["alex"],
                        RACE_DOCUMENTS["reopenShowAndSell"],
                        {
                            "input": {
                                "showAndSellId": wave_event,
                                "reason": "WORK-190 teardown: §5 reopen to release the place under the approval",
                                "version": {"expectedVersion": _event_version(tokens["alex"], wave_event)},
                                **_key(stage3.idempotency_key_for("reopenShowAndSell", data_id, "wave-teardown")),
                            }
                        },
                    )
                    for signup in active:
                        live = next(
                            row
                            for row in api.gql(
                                tokens["alex"],
                                stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
                                {"showAndSellId": wave_event, "page": {"limit": 10}},
                            )["showAndSellSignups"]["items"]
                            if str(row.get("slotId")) == str(signup["slotId"])
                            and str(row.get("profileId")) == str(signup["profileId"])
                        )
                        api.gql(
                            tokens["alex"],
                            stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                            {
                                "input": stage3.cancel_signup_input(
                                    wave_event,
                                    str(signup["slotId"]),
                                    str(signup["profileId"]),
                                    int(live["version"]),
                                    idempotency_key=stage3.idempotency_key_for(
                                        "cancelShowAndSellSignup",
                                        data_id,
                                        f"wave-teardown-release-{str(signup['slotId'])[:8]}-{str(signup['profileId'])[:8]}",
                                    ),
                                )
                            },
                        )
                        notes.append(f"place {str(signup['profileId'])[:12]} cancelled on the reopened board")
                    for sale_row in api.gql(
                        tokens["alex"],
                        DOCUMENTS["showAndSellSales"],
                        {"showAndSellId": wave_event, "page": {"limit": 20}},
                    )["showAndSellSales"]["items"]:
                        if str(sale_row.get("status")) == "VOIDED":
                            continue
                        try:
                            _void_wave_sale(tokens["alex"], wave_event, sale_row, data_id)
                        except api.GraphQLError as refusal:
                            message = str(refusal)
                            if "SALE-M-03-02" not in message and "cannot take back stock" not in message:
                                raise
                            notes.append(f"sale {str(sale_row['saleId'])[:12]} void refused by name ({message[:120]})")
                            continue
                try:
                    notes.append(_close_event_step(tokens["alex"], wave_event, data_id, "wave-teardown-re-close"))
                except RuntimeError as close_refusal:
                    message = str(close_refusal)
                    if "SPLIT-03" not in message and "needs confirmed work" not in message:
                        raise
                    notes.append(
                        "re-close refused by name ("
                        + message[:120]
                        + "); the board sits REOPENED with the un-voidable fulfilled-WeOwe sale, "
                        "and the lane's sweep takes the event-keyed rows - the commitment read-back below proves no place stands"
                    )
                return "released by the product's own ladder: " + "; ".join(notes)
            for signup in api.gql(
                tokens["alex"],
                stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
                {"showAndSellId": wave_event, "page": {"limit": 10}},
            )["showAndSellSignups"]["items"]:
                if str(signup.get("status")) == "ACTIVE":
                    api.gql(
                        tokens["alex"],
                        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                        {
                            "input": stage3.cancel_signup_input(
                                wave_event,
                                str(signup["slotId"]),
                                str(signup["profileId"]),
                                int(signup["version"]),
                                idempotency_key=stage3.idempotency_key_for(
                                    "cancelShowAndSellSignup", data_id, "wave-close"
                                ),
                            )
                        },
                    )
            return _close_event_step(tokens["alex"], wave_event, data_id, "wave-teardown")

        cleanup_rows.append(stage3.run_cleanup_step("6.3 close the wave-4/5 board", _close_wave))
    if ctx.get("membership2"):
        cleanup_rows.append(
            stage3.run_cleanup_step(
                "6.3 remove the second roster join (authorized removeUnitCampaignMembership)",
                lambda: (
                    api.gql(
                        tokens["alex"],
                        DOCUMENTS["removeUnitCampaignMembership"],
                        {
                            "input": stage2.remove_membership_input(
                                str(ctx["unitCampaignId"]),
                                str(ctx["membership2"]["campaignId"]),
                                int(ctx["membership2"]["version"]),
                                1,
                                idempotency_key=stage3.idempotency_key_for(
                                    "removeUnitCampaignMembership", data_id, "remove-second"
                                ),
                            )
                        },
                    )
                    and "removed"
                ),
            )
        )
        cleanup_rows.append(
            stage3.run_cleanup_step(
                "6.3 delete the second Scout Campaign",
                lambda: (
                    api.gql(
                        tokens["morgan"],
                        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"],
                        {"campaignId": str(ctx["membership2"]["scoutCampaignId"])},
                    )
                    and "deleted"
                ),
            )
        )
    wave_membership = ctx.get("membershipWave") or {}
    if wave_membership.get("scoutCampaignId"):
        cleanup_rows.append(
            stage3.run_cleanup_step(
                "6.3 remove the wave Scout roster join",
                lambda: (
                    (
                        api.gql(
                            tokens["alex"],
                            DOCUMENTS["removeUnitCampaignMembership"],
                            {
                                "input": stage2.remove_membership_input(
                                    str(ctx["unitCampaignId"]),
                                    str(wave_membership["campaignId"]),
                                    int(
                                        next(
                                            m.get("version") or 1
                                            for m in api.gql(
                                                tokens["alex"],
                                                stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"],
                                                {"unitCampaignId": str(ctx["unitCampaignId"])},
                                            )["unitCampaignRoster"]["items"]
                                            if str(m.get("campaignId")) == str(wave_membership["campaignId"])
                                        )
                                    ),
                                    1,
                                    idempotency_key=stage3.idempotency_key_for(
                                        "removeUnitCampaignMembership", data_id, "remove-wave"
                                    ),
                                )
                            },
                        )
                        and "removed"
                    )
                    if wave_membership.get("joined")
                    else "skipped: the wave Scout never joined the roster"
                ),
            )
        )
        cleanup_rows.append(
            stage3.run_cleanup_step(
                "6.3 delete the wave Scout campaign (read back as gone post-teardown)",
                lambda: (
                    api.gql(
                        tokens["casey"],
                        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"],
                        {"campaignId": str(wave_membership["scoutCampaignId"])},
                    )
                    and "deleted"
                ),
            )
        )
    if ctx.get("orderCreated"):
        cleanup_rows.append(
            stage3.run_cleanup_step(
                "6.3 verify deleteOrder refuses the lane's Order",
                lambda: _assert_delete_order_refused(tokens["morgan"], str(ctx["order"]["orderId"])),
            )
        )
    if ctx.get("paymentMethodId"):
        cleanup_rows.append(
            stage3.run_cleanup_step(
                "6.3 deactivate the lane's payment method (authorized deactivateUnitPaymentMethod)",
                lambda: (
                    api.gql(
                        tokens["alex"],
                        DOCUMENTS["deactivateUnitPaymentMethod"],
                        {
                            "input": {
                                "unitId": str(ctx["unitId"]),
                                "paymentMethodId": str(ctx["paymentMethodId"]),
                                "version": {
                                    "expectedVersion": _payment_method_version(
                                        tokens["alex"], str(ctx["unitId"]), str(ctx["paymentMethodId"])
                                    )
                                },
                                **_key(stage3.idempotency_key_for("deactivateUnitPaymentMethod", data_id, "pm-1")),
                            }
                        },
                    )
                    and "deactivated"
                ),
            )
        )
    if ctx.get("outsider"):
        cleanup_rows.append(
            stage3.run_cleanup_step(
                "6.3 cancel the outsider event",
                lambda: (
                    api.gql(
                        tokens["riley"],
                        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSell"],
                        {
                            "input": stage3.cancel_event_input(
                                str(ctx["outsider"]["showAndSellId"]),
                                1,
                                f"6.3 cleanup {data_id}",
                                idempotency_key=stage3.idempotency_key_for(
                                    "cancelShowAndSell", data_id, "outsider-cancel"
                                ),
                            )
                        },
                    )
                    and "cancelled"
                ),
            )
        )
    tokens_for_sweep = (sweep_tokens(lane, progress) if lane.get("dataId") else []) + extra_sweep_tokens(ctx, tokens)
    code, blocked, lines = stage2.fixture_sweep(tokens_for_sweep)
    classes = lane3.classify_sweep(lines)
    if has_retained_order and lane.get("scoutCampaignId"):
        cleanup_rows.append(
            stage3.run_cleanup_step(
                "§3.7.7 delete the lane's Scout Campaign after order sweep",
                lambda: lane3._remove_scout_campaign(tokens["morgan"], lane),
            )
        )
    if wave and wave_membership.get("profileId"):
        cleanup_rows.append(
            stage3.run_cleanup_step(
                "6.3 the wave place ends released: final commitment read-back on the Scout's own view",
                lambda: _wave_place_released(tokens["casey"], wave_event, str(wave_membership["profileId"])),
            )
        )
    gate = _sweep_gate(classes, blocked, code, census, cleanup_rows)
    return {
        "exitCode": code,
        "rows": cleanup_rows,
        "classes": classes,
        "unproven": gate["unproven"],
        "verdict": gate["verdict"],
    }


def write_markdown(path: Path, record: Mapping[str, Any]) -> None:
    lines = [
        f"# Stage 6.2 §6.3.1 — AUTH-U / AUTH-C lane on {record['app']}",
        "",
        f"- run: `{record['startedAt']}` · DATA_ID `{record['dataId']}`",
        f"- canary disturbed: **{record.get('canaryDisturbed')}**",
        "",
    ]
    cleanup = record.get("cleanup") or {}
    if cleanup:
        lines.append(f"- sweep exit: `{cleanup.get('exitCode')}` verdict: `{cleanup.get('verdict')}`")
        lines.append("")
    by_acceptance: dict[str, list[Mapping[str, Any]]] = {}
    for row in record["rows"]:
        by_acceptance.setdefault(str(row["acceptance"]), []).append(row)
    for acceptance in sorted(by_acceptance):
        rows = by_acceptance[acceptance]
        failures = [row for row in rows if row["pass"] is not True]
        lines.append(f"## {acceptance} — {len(rows) - len(failures)}/{len(rows)} pass")
        for row in failures:
            lines.append(
                f"- **FAIL** `{row['field']}` as `{row['actor']}`: expected {row['expected']}, "
                f"observed `{row['observed']}` — {row['detail']}"
            )
        lines.append("")
    lines.append("## Not run (named, never counted as passes)")
    for item in record.get("notRun") or []:
        lines.append(f"- {item}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


RECORD_NOT_RUN_BASE = ("AUTH-U-03 Global-ADMIN shape (no fixture identity holds a global application ADMIN)",)

RACE_DOCUMENTS: dict[str, str] = {
    "createShowAndSellSale": """
mutation Stage6RaceSale($input: CreateShowAndSellSaleInput!) {
  createShowAndSellSale(input: $input) {
    sale { saleId revision saleAt totalCents status lineItems { lineItemId productId immediateQty weOweQty unitPriceCentsSnapshot subtotalCents } }
    eventVersion
    draftOnly
    allocations { unitCampaignId productId showAndSellId startAt endAt status allocatedQty soldQty releasedQty remainingQty version }
  }
}
""".strip(),
    "finalizeShowAndSell": """
mutation Stage6RaceFinalize($input: FinalizeShowAndSellInput!) {
  finalizeShowAndSell(input: $input) {
    event { showAndSellId status version }
    finalization { finalizationId versionNumber status approvedAt }
    scoutAllocations { profileId campaignId unitCampaignId showAndSellId allocationId amountCents status }
    warnings { code productId currentStockQty assignedQty overageQty }
  }
}
""".strip(),
    "voidShowAndSellSale": """
mutation Stage6RaceVoidSale($input: VoidShowAndSellSaleInput!) {
  voidShowAndSellSale(input: $input) {
    sale { saleId revision status totalCents }
    eventVersion
  }
}
""".strip(),
    "reopenShowAndSell": """
mutation Stage6RaceReopen($input: ReopenShowAndSellInput!) {
  reopenShowAndSell(input: $input) {
    event { showAndSellId status version }
  }
}
""".strip(),
}


def _wait_until(when: dt.datetime, cap: float = 540.0) -> None:
    delay = (when - dt.datetime.now(dt.timezone.utc)).total_seconds()
    if delay > 0:
        time.sleep(min(delay, cap))


def _won(body: Mapping[str, Any]) -> bool:
    data = body.get("data") or {}
    return not _codes(body) and any(value is not None for value in data.values())


def _winner_data(body: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in (body.get("data") or {}).items() if v is not None}


def _positions(token: str, unit_campaign_id: str) -> dict[str, dict[str, Any]]:
    rows = api.gql(token, stage2.STAGE_TWO_DOCUMENTS["inventoryPositions"], {"unitCampaignId": unit_campaign_id})[
        "inventoryPositions"
    ]["items"]
    return {str(row["productId"]): dict(row) for row in rows}


def _sale_input(
    event_id: str, sale_at: str, product_id: str, quantity: int, buyer: str, version: int, idempotency_key: str
) -> dict[str, Any]:
    return {
        "showAndSellId": event_id,
        "saleAt": sale_at,
        "buyerName": buyer,
        "lineItems": [{"productId": product_id, "immediateQty": quantity, "weOweQty": 0}],
        "paymentMethodCode": "CASH",
        "version": {"expectedVersion": version},
        "idempotency": {"idempotencyKey": idempotency_key},
    }


def _finalize_input(
    event_id: str, returns: Sequence[Mapping[str, Any]], cash_cents: int, version: int, idempotency_key: str
) -> dict[str, Any]:
    return {
        "showAndSellId": event_id,
        "returns": list(returns),
        "cash": {"actualCashCents": cash_cents},
        "roundingAssignments": [],
        "version": {"expectedVersion": version},
        "idempotency": {"idempotencyKey": idempotency_key},
    }


def _close_event_step(token: str, event_id: str, data_id: str, key_step: str) -> str:
    view = api.gql(token, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id})["showAndSell"]
    status = str(view["status"])
    if status in ("FINALIZED", "CANCELLED"):
        return f"already {status}"
    if status in ("SCHEDULED",):
        try:
            api.gql(
                token,
                stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSell"],
                {
                    "input": stage3.cancel_event_input(
                        event_id,
                        int(view["version"]),
                        "WORK-190 lane fixture cleanup",
                        idempotency_key=stage3.idempotency_key_for("cancelShowAndSell", data_id, key_step),
                    )
                },
            )
            return "cancelled"
        except api.GraphQLError as exc:
            if "not started" not in str(exc):
                raise
    open_view = api.gql(token, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id})["showAndSell"]
    sales = api.gql(token, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_id})["showAndSellSales"]["items"]
    sold_cents = sum(int(row.get("expectedCashCents") or 0) for row in sales if str(row.get("status")) == "ACTIVE")
    last_error: Exception | None = None
    shape_errors: list[str] = []

    def return_rows(kind: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for a in open_view["allocations"]:
            actual = int(a["remainingQty"]) if kind == "remaining" else int(a["allocatedQty"])
            expected = int(a["allocatedQty"]) - int(a.get("soldQty") or 0)
            line: dict[str, Any] = {"productId": str(a["productId"]), "actualQty": actual}
            if actual != expected:
                line["reason"] = (
                    f"WORK-190 lane close ({kind} shape): {actual} handed back against {expected} owed "
                    "back by the live allocation rows (sales take their part; held or draft reservations "
                    "and unreturned stock are the variance)"
                )
            rows.append(line)
        return rows

    for shape, returns in (
        ("remaining", return_rows("remaining")),
        ("allocated", return_rows("allocated")),
    ):
        try:
            api.gql(
                token,
                RACE_DOCUMENTS["finalizeShowAndSell"],
                {
                    "input": _finalize_input(
                        event_id,
                        returns,
                        sold_cents,
                        _event_version(token, event_id),
                        stage3.idempotency_key_for("finalizeShowAndSell", data_id, f"{key_step}-close-{shape}"),
                    )
                },
            )
            return f"finalized ({shape} counts)"
        except api.GraphQLError as exc:
            shape_errors.append(f"{shape}: {exc}")
            last_error = exc
    if last_error:
        raise RuntimeError("finalize close answered neither shape — " + " | ".join(shape_errors)) from last_error
    raise RuntimeError("finalize close answered neither shape")


def race_teardown(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    from tests.e2e import show_sell_signup_lane as lane3

    census = residue_census(tokens, ctx)
    data_id = str(ctx.get("dataId") or "")
    lane = ctx.get("lane") or {}
    has_retained_order = bool(ctx.get("orderCreated") or (ctx.get("order") or {}).get("orderId"))
    cleanup: list[dict[str, str]] = []
    membership2 = ctx.get("membership2") or {}
    blake_campaign = str(membership2.get("campaignId") or "")

    if ctx.get("raceMainSignup"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.3 cancel the membership-race signup",
                lambda: (
                    api.gql(
                        tokens["morgan"],
                        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                        {
                            "input": stage3.cancel_signup_input(
                                str(ctx["showAndSellId"]),
                                str(ctx["raceMainSignup"]["slotId"]),
                                str(ctx["raceMainSignup"]["profileId"]),
                                1,
                                idempotency_key=stage3.idempotency_key_for(
                                    "cancelShowAndSellSignup", data_id, "race-main-cancel"
                                ),
                            )
                        },
                    )
                    and "cancelled"
                ),
            )
        )
    if ctx.get("raceEventId"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.3 close the race-day event (cancel before start, finalize once it has; signups and allocations ride its state)",
                lambda: _close_event_step(tokens["alex"], str(ctx["raceEventId"]), data_id, "race-event-close"),
            )
        )
    if ctx.get("rileyGrantAccountId"):
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.3.3 revoke the redemption-race grant",
                    lambda: (
                        api.gql(
                            tokens["alex"],
                            DOCUMENTS["revokeUnitAccessGrant"],
                            {
                                "input": {
                                    "unitId": str(ctx["unitId"]),
                                    "accountId": str(ctx["rileyGrantAccountId"]),
                                    "version": {"expectedVersion": unit_version_of(tokens["alex"], str(ctx["unitId"]))},
                                    **_key(stage3.idempotency_key_for("revokeUnitAccessGrant", data_id, "race-grant")),
                                }
                            },
                        )
                        and "revoked"
                    ),
                )
            )
    if blake_campaign and not ctx.get("membership2Removed"):
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.3.3 remove the second roster join",
                    lambda: (
                        api.gql(
                            tokens["alex"],
                            DOCUMENTS["removeUnitCampaignMembership"],
                            {
                                "input": stage2.remove_membership_input(
                                    str(ctx["unitCampaignId"]),
                                    blake_campaign,
                                    int(membership2.get("version") or 1),
                                    1,
                                    idempotency_key=stage3.idempotency_key_for(
                                        "removeUnitCampaignMembership", data_id, "race-teardown-remove"
                                    ),
                                )
                            },
                        )
                        and "removed"
                    ),
                )
            )
    if blake_campaign:
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.3.3 delete the second Scout Campaign",
                    lambda: (
                        api.gql(
                            tokens["morgan"],
                            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"],
                            {"campaignId": blake_campaign},
                        )
                        and "deleted"
                    ),
                )
            )
    if lane:
        cleanup.extend(
            _run_lane_teardown_deferring_campaign_delete(
                lane3,
                tokens["alex"],
                tokens["morgan"],
                lane,
                ctx.get("progress") or {},
                has_retained_order=has_retained_order,
            )
        )
    tokens_for_sweep = (
        (sweep_tokens(lane, ctx.get("progress") or {}) if lane.get("dataId") else [])
        + extra_sweep_tokens(ctx, tokens)
        + [f"idem={stage3.idempotency_key_for(op, data_id, step)}" for op, step in (ctx.get("raceKeys") or [])]
        + [
            f"idem={stage3.idempotency_key_for(op, data_id, step)}"
            for op, step in (
                ("cancelShowAndSellSignup", "race-main-cancel"),
                ("cancelShowAndSell", "race-event-cancel"),
                ("revokeUnitAccessGrant", "race-grant"),
                ("removeUnitCampaignMembership", "race-teardown-remove"),
            )
        ]
        + ([f"campaign={blake_campaign.split('#', 1)[-1]}"] if blake_campaign else [])
    )
    code, blocked, lines = stage2.fixture_sweep(tokens_for_sweep)
    classes = lane3.classify_sweep(lines)
    if has_retained_order and lane.get("scoutCampaignId"):
        cleanup.append(
            stage3.run_cleanup_step(
                "§3.7.7 delete the lane's Scout Campaign after order sweep",
                lambda: lane3._remove_scout_campaign(tokens["morgan"], lane),
            )
        )
    return {
        "exitCode": code,
        "rows": cleanup,
        "classes": classes,
        "unproven": _sweep_gate(classes, blocked, code, census, cleanup)["unproven"],
        "verdict": _sweep_gate(classes, blocked, code, census, cleanup)["verdict"],
    }


LIMITS_DOCUMENTS: dict[str, str] = {
    "createCatalog": """
mutation Stage6LimitsCreateCatalog($input: CreateCatalogInput!) {
  createCatalog(input: $input) { catalogId catalogName products { productId productName price } }
}
""".strip(),
    "deleteCatalog": """
mutation Stage6LimitsDeleteCatalog($catalogId: ID!) {
  deleteCatalog(catalogId: $catalogId)
}
""".strip(),
}


def _delete_catalog_after_sweep(token: str, catalog_id: str) -> str:
    deadline = time.monotonic() + 30.0
    while True:
        try:
            api.gql(token, LIMITS_DOCUMENTS["deleteCatalog"], {"catalogId": catalog_id})
            return "deleted"
        except api.GraphQLError as exc:
            in_use = "CatalogInUse" in exc.codes
            if not in_use or time.monotonic() >= deadline:
                raise
            time.sleep(1.0)
