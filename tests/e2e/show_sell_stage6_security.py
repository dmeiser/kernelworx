"""Stage 6 §6.3 — security, concurrency and idempotency lane against a deployed stack.

Checklist §6.3 asks for *direct* checks of the shipped vertical-slice resolvers: the ``AUTH-U``
and ``AUTH-C`` suites applied to every privileged resolver (leaf 6.3.1), ``AUTH-P`` against the
Profile personas (6.3.2), the race matrix (6.3.3) and the idempotency retries (6.3.4).  This module
is that lane: it builds one attempt-unique vertical slice through the shipped GraphQL surface,
probes the authorization matrix against exactly those rows, and takes every row back through the
product plus the sanctioned ``scripts/qa_fixture.py`` sweep.

Like the Stage 3 lane it extends, this file is a recorded observation about the stack it was pointed
at, not QA's verdict: the artifact is ``auth.json`` / ``auth.md`` under the evidence directory.

Why the probes run against a lane-built slice: every assertion of the form "a refused write wrote
nothing" and "a stranger sees nothing about this row" needs a *known* row with a known version on
both sides of the call.  Standing fixture data cannot carry that — another lane may move it between
the read and the probe — so the slice is built fresh under a ``DATA_ID`` (:func:`new_data_id`) and
swept at the end, and the standing identities are only ever signed in, never created or reset.

Persona map (smoke plan §2.1, the same identities :mod:`tests.e2e.show_sell_stage6_journey` drives):

* ``alex``   = the fixture ``admin``  — creator and Unit Admin of the slice's Unit.
* ``casey``  = the fixture ``admin2`` — redeems alex's invite, becomes an equal Unit Admin, and is
  revoked before the ``AUTH-U-02`` probes; the token those probes carry was issued *before* the
  revocation, which is the "previously issued tokens" half of leaf 6.3.1.
* ``morgan`` = the fixture ``scout``  — owns the joined Scout profile and the custody sale.
* ``riley``  = the fixture ``outside`` — holds no grant to the slice's Unit and owns a separate Unit
  whose ids are the cross-tenant material for ``AUTH-U-05``.

What is deliberately NOT run here, and is named as ``NOT_RUN`` in the record rather than passed:
the ``AUTH-U-03`` Global-ADMIN shape (no fixture identity holds a global application ADMIN —
Amendment A: the identity is owner-supplied, no lane mints grants) and the Profile-persona
``AUTH-P`` suite (leaf 6.3.2 — it runs as its own lane, ``--lane authp``).  The wave-4/5 sale,
finalization, We Owe, and payment-method QR surfaces ARE run: denial probes for every ungranted
caller shape, and the authorized half — a real sale, the QR upload round trip through S3, work
confirmation, the approval, and the reopen/re-approval pair — after the probe phases, on the
lane's own live board.  A ``NOT_RUN`` row blocks the lane's exit code from claiming the leaf; it
can never read as a pass.

Run:

```
uv run python -m tests.e2e.show_sell_stage6_security --app https://dev.kernelworx.app
```

Environment: the standing fixture secrets (``TEST_QA_SHOW_SELL_*``, published by
``scripts/qa_fixture.py``) and ``TEST_REGION``; the app client id is captured from the deployed
bundle when ``TEST_USER_POOL_CLIENT_ID`` is not set, the same public read the run manifest uses.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from tests.e2e.show_sell_stage3_lane import (
    SETUP_DOCUMENTS,
    _event_version,
    _shared_catalog,
    build_lane,
    new_data_id,
    sweep_tokens,
)
from tests.e2e.show_sell_stage3_lane import sign_in as lane_sign_in
from tests.e2e.show_sell_stage6_run_manifest import capture_deployed_app_config
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_stage2_support as stage2
from tests.e2e.utils import show_sell_stage3_support as stage3
from tests.e2e.utils import show_sell_stage6_deploy as deploy_support
from tests.e2e.utils.show_sell_stage6_canary import census_differences

__all__ = ["main", "run_auth_lane"]

#: The lane id prefix; the sweeper's ``data-id`` token shape accepts any word prefix
#: (see :func:`tests.e2e.show_sell_stage3_lane.new_data_id`).
LANE_PREFIX = "w190sec"

#: The four fixture identities behind the smoke-plan personas.
PERSONA_IDS = {"alex": "admin", "casey": "admin2", "morgan": "scout", "riley": "outside"}

UNIT_TYPE = "Pack"
UNIT_CITY = "Denver"
UNIT_STATE = "CO"
CAMPAIGN_YEAR = "2026"

#: Error codes a refusal may legally carry.  AUTH-U-02 words the pair exactly: "a visible
#: resource/action returns FORBIDDEN; a cross-tenant ID returns NOT_FOUND"; which half applies is a
#: property of the field's projection, so the lane pins the pair (never "any error") and records the
#: exact observed code per field in the evidence — the per-field split is QA's line item, the lane's
#: job is that no ungranted caller ever gets data and nothing moves.
DENIED_UNGRANTED = {"FORBIDDEN", "NOT_FOUND"}
#: Anonymous and API-key callers must be refused outright. The error contract names UNAUTHORIZED
#: (§3.3 of the API spec); the transport spells it two ways measured on dev at this head —
#: ``UnauthorizedException`` for a bearer request with no usable token and ``Unauthorized`` for a
#: field the API key does not reach (no ``@aws_api_key`` on it). The family is pinned, not "any
#: error": FORBIDDEN/NOT_FOUND/CONFLICT from these callers would all be findings.
DENIED_ANONYMOUS = {"UNAUTHENTICATED", "UNAUTHORIZED", "Unauthorized", "UnauthorizedException"}


# ---------------------------------------------------------------------------------------------
# Documents this lane adds (the stage-2/3 registries carry the rest of the vertical slice).
# ---------------------------------------------------------------------------------------------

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
    """The ``IdempotencyInput`` wrapper every new mutation takes."""
    return {"idempotency": {"idempotencyKey": idempotency_key}}


def _codes(payload: Mapping[str, Any]) -> list[str]:
    """Every error code a raw GraphQL body carried, in the four homes the code has."""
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
    """The public AppSync API key, read out of the bundle the deployment already serves.

    ``tofu/application/modules/appsync/api.tf`` states the key is baked into the frontend bundle
    (``VITE_APPSYNC_API_KEY``) and is expected to be public; it grants access only to the
    ``@aws_api_key`` root fields.  Reading it back is the same public read
    :func:`tests.e2e.show_sell_stage6_run_manifest.capture_deployed_app_config` performs for the
    pool and client ids — no administration, no secret store.
    """
    origin = app_url.rstrip("/")
    with urllib.request.urlopen(origin + "/", timeout=timeout) as response:  # noqa: S310 - the deployed origin
        html = response.read().decode("utf-8", errors="replace")
    import re

    sources = re.findall(r'src="(/assets/[^"]+\.js)"', html)
    for path in sources[:40]:
        with urllib.request.urlopen(origin + path, timeout=timeout) as response:  # noqa: S310
            body = response.read().decode("utf-8", errors="replace")
        match = re.search(r"da2-[a-z0-9]+", body)
        if match is not None:
            return match.group(0)
    raise AssertionError(f"the bundle served by {origin} carries no AppSync api key")


def gql_api_key(api_key: str, document: str, variables: Mapping[str, Any]) -> dict[str, Any]:
    """POST one operation with ``x-api-key`` and no bearer token (the AUTH-C caller)."""
    body = json.dumps({"query": document, "variables": dict(variables)}).encode("utf-8")
    request = urllib.request.Request(  # noqa: S310 - same-origin GraphQL over the deployed app
        f"{api.base_url()}/graphql",
        data=body,
        headers={"Content-Type": "application/json", "x-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read() or b"{}")


# ---------------------------------------------------------------------------------------------
# The slice: build, snapshot, probe table.
# ---------------------------------------------------------------------------------------------


def build_slice(tokens: Mapping[str, str], ctx: dict[str, Any]) -> list[dict[str, Any]]:
    """Build one attempt-unique vertical slice through the shipped GraphQL surface.

    Every authorized mutation this lane's probes will later deny is performed once here by its
    privileged caller, and each success becomes an ``AUTH-U-01`` evidence row — so "Alex can invoke
    the operation and receives the documented output" is the lane's own build answer, never a
    borrowed record.

    Returns:
        ``u01_rows`` — the authorized-call rows; the slice ids/versions are recorded into ``ctx``.
    """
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

    # A second Scout Campaign and join: the material for removeUnitCampaignMembership and, in the
    # next leaves, for the membership-removal-versus-signup race.  Only when the standing Scout
    # identity actually owns a second profile; the lane never creates profiles.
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

    # The wave-4/5 board's Scout place rides CASEY's account, not the lane Scout's.
    # The overlap guard is account-level on a 24-hour clock, and the standing Scout
    # fixture account carries a hundred-plus ACTIVE orphan rows on dev (measured:
    # 102 places at the first wave build, every today-hour CONFLICTed), so any
    # near-term wave slot the guard will ever accept must belong to an account with
    # no commitments at all. Casey is a Unit Admin with a Cognito profile and zero
    # Scout places; signup eligibility is ACTIVE roster membership (the shipped
    # identity rule), which this join mints, and the admin caller rule lets this
    # lane's admin write the place.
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
        # register the moment the campaign exists: a lane that dies before the join still
        # owes the campaign back, and teardown can only delete what it was told about.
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

    # Invites: one redeemed by casey (the grant the AUTH-U-02 probes revoke), one revoked, and one
    # left active as the argument for the anonymous redeem attempt.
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

    # A custom payment method, renamed once: the argument set for the payment-method probes.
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

    # The stage-3 ladder the lane3 writer already owns: event, receipts, assignment, two slots, one
    # signup.  Then the writes that ladder does not: event update, work confirmation, custody issue
    # and return, one door-to-door sale with a fulfillment and its reversal.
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
    # confirmShowAndSellWork is not called authorized here: the shipped rule refuses work on a
    # SCHEDULED event, and manufacturing an ENDED event is the 6.3.3 race lane's job.  Its denial
    # probes still run (authorization answers before the state rule); the missing authorized
    # answer is named in the record's not-run list.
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
    # Two sold against one kernel of custody: the custody half of the line auto-fulfills at the
    # sale and one unit stands unfulfilled, which is the fixture fulfill and then reverse need —
    # an already-fully-fulfilled line refuses a second fulfillment.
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
    # The custody consumption at the sale already advanced the Order's fulfillmentVersion, so the
    # fulfillment conditions on the version re-read after the sale, not the one the sale answered.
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

    # An extra slot to delete during teardown (deleteShowAndSellSlot's authorized call).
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

    # Riley's outsider Unit: its ids are the cross-tenant material, and its event is what makes an
    # id that genuinely exists in another tenant, rather than a made-up one.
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
    ctx["progress"] = progress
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
    """The lane's event ladder: event, receipts, assignment, two slots, one signup.

    The same ladder :func:`tests.e2e.show_sell_stage3_lane.write_stage_three_rows` drives, with one
    deliberate difference: the commitment overlap check is global across Units, so the window is an
    ungodly hour other lanes' 09:00-11:00 shifts never occupy.  A lane that collided with another
    card's standing shift would either lose its signup (this lane dies) or be tempted to cancel a
    commitment it does not own (never).
    """
    data_id = str(lane["dataId"])
    progress.setdefault("slots", [])
    progress.setdefault("assignedProducts", [])
    clock = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=9)
    clock = clock.replace(hour=2, minute=0, second=0, microsecond=0)

    def build_board(clock_at: dt.datetime) -> str:
        """Create the ladder board at the given clock and answer its event id."""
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
        # the assignment key the ladder actually consumed (a re-landed ladder consumed the
        # stamp-named key, and the 6.3.4 replay probes must re-fire THAT key, not the pre-slide name)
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

    # campaign-level receipts first, and exactly once: the ladder loop below re-lands boards
    # many times, and a receipt re-written on each re-land would move the stock ledger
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

    # The board ladder self-heals against Scout-hour poison: the overlap guard can refuse the
    # signup for places no profile view enumerates (measured at this head: a stopped attempt's
    # board, Unit deleted, left an ACTIVE signup row on an un-sweepable table that CONFLICTs
    # every later signup touching its hours - the event stays reachable, the place does not).
    # On refusal the just-created SCHEDULED board is cancelled and the whole ladder re-lands 45
    # minutes later on the 24-hour clock, dumping the Scout places the guard might be reading.
    event_id = ""
    last_conflict: api.GraphQLError | None = None
    for attempt in range(32):  # 45-minute steps: one full lap of the poisoned 24-hour clock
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

    # The wave-4/5 authorized board: the ladder event sits nine days out (SCHEDULED for the whole
    # run - the ladder's whole point for the denial matrix), so the granted-caller half of the
    # sale/approval surface gets its own race-shaped window: it opens minutes after the build and
    # closes inside the probe phases. Sales, work confirmation, and the approval all answer on an
    # ENDED board (only SCHEDULED refuses them), so the probe duration is not on the critical path.
    if not ctx.get("build_wave"):
        return
    wave_start = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=2)
    wave_end = wave_start + dt.timedelta(minutes=18)

    # The overlap guard is an hours-of-the-day rule: an ACTIVE signup row keeps its Scout out of
    # any later place whose hours touch its own, whatever the calendar date (measured the hard way
    # at this head: a yesterday-stopped board's unclosed place CONFLICTed today's attempt at the
    # same hours; the ladder's ungodly 02:00 UTC band is the fleet's standing workaround). So the
    # wave slides on the 24-hour clock until its hours touch none of the lane Scouts' places.
    def _minute_of_day(moment: dt.datetime) -> int:
        return moment.hour * 60 + moment.minute

    def _hours_touch(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
        # intervals on a 1440-minute clock; end exclusive, wrap allowed.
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
    # The slide searches the ACCOUNT whose place the wave actually takes. Casey's wave
    # account starts with no commitments at all (the standing Scout account carries 100+
    # orphan rows and is unreachable at any near-term hour), so this normally lands on
    # the first try; stopped attempts leave at most their own wave rows behind, and the
    # slide walks past those in 15-minute steps.
    wave_actor = casey if ctx.get("membershipWave") else morgan
    for _slide in range(96):  # 15-minute granularity on the 24-hour clock
        # Account-level hours: the guard counts every ACTIVE place on the Scout ACCOUNT's profiles,
        # not just the one signing up (measured at this head: a wave place CONFLICTed against a
        # profile the wave never touched).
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
        wave_hi = _minute_of_day(wave_start + dt.timedelta(minutes=30))  # the slot spans the 18-minute board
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
                we_owe_enabled=True,  # the second sale's We Owe line needs the event to offer it
                idempotency_key=key("createShowAndSell", "wave45"),
            )
        },
    )["createShowAndSell"]
    wave_event = str(wave_created["showAndSellId"])
    # registered the moment the board exists: a lane that dies before the signup still owes
    # the board a close, and teardown can only close a target it was told about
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
    # The signup is minted while the wave event is SCHEDULED - the shipped pre-registration rule,
    # the same one the ladder above rides. It is Blake's place, not the lane Scout's: the overlap
    # guard is global across Units and the lane Scout already carries the standing fixture
    # commitments (measured: the lane Scout's today-hours signup CONFLICTed at the first wave
    # build), while Blake joins this very campaign for the membership fixture and holds no
    # Show & Sell place of its own.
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
        # name the blocker exactly: every Scout place the guard could be looking at, with the
        # wave's own slot hours, before the lane dies on it.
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
    """The Unit's current version, read through the shipped metadata query."""
    return int(api.gql(token, SETUP_DOCUMENTS["unitMetadata"], {"unitId": unit_id})["unit"]["version"])


def _campaign_version(token: str, unit_id: str, unit_campaign_id: str) -> int:
    """The Unit Campaign's current version from the Unit's own campaign list."""
    rows = api.gql(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": unit_id})["unitCampaigns"][
        "items"
    ]
    return int(next(r["version"] for r in rows if r.get("unitCampaignId") == unit_campaign_id))


def _plus_hours(iso_utc: str, hours: int) -> str:
    """One ISO timestamp shifted by whole hours."""
    parsed = dt.datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    return (parsed + dt.timedelta(hours=hours)).isoformat()


# ---------------------------------------------------------------------------------------------
# State snapshot: the zero-partial-writes witness.
# ---------------------------------------------------------------------------------------------


def snapshot(admin: str, ctx: Mapping[str, Any]) -> dict[str, Any]:
    """The slice's observable state, in one comparable document.

    Every denied write the lane attempts would move at least one of these values (an inventory
    quantity, a roster status, an event version, an order line, an admin list).  One snapshot before
    the denial phases and one after them is therefore a witness for "zero partial writes" across the
    whole matrix without a per-call read costing a round trip each.
    """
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


# ---------------------------------------------------------------------------------------------
# The probe matrix.
# ---------------------------------------------------------------------------------------------


def build_probe_specs(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    """One spec per privileged vertical-slice resolver: documents, arguments, per-actor variants.

    ``args`` builds the unit-scoped argument set (the slice's own ids); ``cross`` builds the
    ``AUTH-U-05`` set — Alex naming the outsider Unit's ids, which must be refused as unknown, not
    as forbidden, and must never disclose the other tenant.  Mutations take ``actor`` so each denial
    gets its own idempotency key: a refusal must not consume the marker of a later authorized write,
    and a successful write under a denial key would be visible in both the read-back and the sweep.
    """
    data_id = str(ctx["dataId"])
    unit = str(ctx["unitId"])
    unit_campaign = str(ctx["unitCampaignId"])
    event = str(ctx["showAndSellId"])
    profile = str(ctx["profileId"])
    scout_campaign = str(ctx["scoutCampaignId"])
    outsider = ctx["outsider"]
    wave = (ctx.get("progress") or {}).get("wave") or {}
    wave_membership = ctx.get("membershipWave") or {}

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

    # --- Unit / Unit Campaign reads -----------------------------------------------------------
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
    # --- inventory / custody / orders ---------------------------------------------------------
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
    # --- event / signup / schedule ------------------------------------------------------------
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
        # the wave Scout membership makes casey a member caller of this Campaign: the field
        # answers the caller's OWN Scout view (§6.1 EVT-Q-02 - who may ask and what they are
        # shown are the same question), so DATA for casey is the shipped answer, not a leak;
        # the outsider, cross-tenant, anonymous, and api-key shapes must still refuse.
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
    # --- sales / finalization / credit / we-owe reads ------------------------------------------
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
    # --- mutations ----------------------------------------------------------------------------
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
                # the wave board in its eligible window: work confirmation refuses a SCHEDULED
                # board outright, so on the ladder every refusal here would be the state rule
                # standing in for the grant check (the minutes sit inside the wave slot)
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
    # ---- wave 4/5: Show & Sell sales, finalization, We Owe, and the QR upload trio ------------
    # (the leaf's "every privileged vertical-slice resolver"; a prior round of this card deferred
    # these until the 6.3.3 fixtures existed - they exist, so they are probed like every other
    # field). The own-unit arguments name real slice ids or well-formed nonexistent ones
    # ("SALE#..." - the shipped not-found shape); denial answers before any business validation,
    # which is what makes a denial probe legal on live state.
    fake_sale = "SALE#stage6-does-not-exist"
    fake_weowe = "WEOWE#stage6-does-not-exist"
    wave_ev = str(((ctx.get("progress") or {}).get("wave") or {}).get("showAndSellId") or "") or event

    def _live_sale_version(sale_id: str) -> int:
        # a denial probe only proves the GRANT check when every other part of the request is
        # valid: the sale is named under its own event at the version the read answers now
        rows = api.gql(
            alex_token(ctx),
            DOCUMENTS["showAndSellSales"],
            {"showAndSellId": wave_ev, "page": {"limit": 20}},
        )["showAndSellSales"]["items"]
        row = next((r for r in rows if str(r.get("saleId")) == sale_id), None)
        # the sale's optimistic-concurrency token is its revision counter - the field
        # correctShowAndSellSale and voidShowAndSellSale condition saleVersion on
        return int((row or {}).get("revision") or 1)

    def _wave_event_version() -> int:
        return int(
            api.gql(alex_token(ctx), stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": wave_ev})[
                "showAndSell"
            ]["version"]
        )

    def real_sale() -> str:
        # the denial probes name the lane's real sale wherever one exists: the refusal must be
        # the authorization answer, never a not-found a made-up id would also produce.
        return str((ctx.get("waveReal") or {}).get("saleId") or fake_sale)

    def real_weowe() -> str:
        return str((ctx.get("waveReal") or {}).get("weOweId") or fake_weowe)

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    m(
        "createShowAndSellSale",
        RACE_DOCUMENTS["createShowAndSellSale"],
        lambda a: {
            "input": _sale_input(
                # the wave board inside its immutable interval: sale entry on the SCHEDULED
                # ladder board is refused by business rule no matter who asks, so a refusal
                # there could never prove the grant check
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
                # an ACTIVE sale: a void of an already-voided sale is refused by the resolver
                # for reasons that have nothing to do with the grant, which is the very masking
                # this probe exists to rule out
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
                # the wave board, FINALIZED when window B runs: a reopen only ever comes off
                # a FINALIZED board, so on the SCHEDULED ladder this refusal would be the
                # state rule, not the grant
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


#: The nine dev tables whose dynamodb:Scan the QA sweep identity is denied, measured
#: 2026-11-16 (docs/QA_FIXTURE_RUNBOOK.md). Amendment B enumerates these per lane; the
#: scripted review pins the same set (tests/e2e/show_sell_stage6_review.py) and a unit
#: test fails if the two drift.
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
    """The Amendment B inventories: what the denied Scan cannot see, and what the sweep provably leaves.

    Pure over (ctx, events) so a unit test can hold the lane to the truth. Denied tables: the
    nine names, each carrying the key prefixes this attempt wrote in its STORED shape - event
    and unit-campaign ids arrive bare and partition as ``SHOW_AND_SELL#<id>`` /
    ``UNIT_CAMPAIGN#<id>`` (show_and_sell_models.py:589, unit_campaign_models.py:105); profile,
    Scout-campaign and Order ids arrive already prefixed (listMyProfiles answers PROFILE#<uuid>,
    createCampaign mints CAMPAIGN#<uuid>, order ids are ORDER#<campaign>#<suffix> -
    order_fulfillment_models.fulfillment_partition_key is idempotent for exactly this reason), so
    re-prefixing them would name keys that exist on no row. A table the attempt demonstrably
    wrote is marked ``written`` and MUST carry keys - the lane exit and the review aggregate
    both reject a written table with an empty inventory.

    Retained rows: only what the sanctioned sweep leaves standing. The sweep's units and
    unit-campaigns rules delete the UNIT#/UNIT_CAMPAIGN# metadata rows, its JOIN_CODE rule takes
    the pointers, and it routes IDEM# rows to _rule_marker - so none of those belong here. What
    stands: EVERY soft-removed roster row. The sweep deliberately sends NO profile= token
    (show_sell_stage3_lane.sweep_tokens docstring), so _rule_unit_campaigns answers keep for
    every ``UNIT_CAMPAIGN#<id>/MEMBERSHIP#<profile>`` row - the lane's own join included, since
    lane3.teardown soft-removes it and enumerates it as retained rather than claiming removal.
    Retention is keyed by the (Unit Campaign, profile) pairs the fixtures actually joined:
    main ladder, second and wave joins on the main Unit Campaign; the limits Scout campaigns on
    the limits Unit Campaign.
    """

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
    # the stock partitions this attempt wrote: main, limits and preflight Unit Campaigns. NOT
    # the outsider's Unit Campaign - nothing lands in its inventory partitions (its event is
    # created without products and every cross-tenant write is refused); that event is already
    # enumerated under show-and-sells via events.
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
    # order-fulfillments rows stand only where a fulfillment actually ran (the fulfillment
    # partition is written by fulfill/reverse, not by the Order itself)
    order_fulfillments_written = bool(order.get("fulfillmentId"))
    denial = "dynamodb:Scan denied to kernelworx-qa-ue1-dev (docs/QA_FIXTURE_RUNBOOK.md)"
    demonstrated: dict[str, list[str]] = {
        "show-and-sells": [f"SHOW_AND_SELL#{event}" for event in events],
        "user-profiles": [prefixed(pr, "PROFILE") for pr in profiles],
        "user-campaigns": [prefixed(c, "CAMPAIGN") for c in scouts],
        "campaign-inventory": [f"UNIT_CAMPAIGN#{uc}" for uc in unit_campaigns],
        "inventory": [f"UNIT_CAMPAIGN#{uc}" for uc in unit_campaigns],
        "order-fulfillments": [prefixed(order_id, "ORDER") for order_id in order_ids],
        # no we-owe entry: this lane writes no row into that table. The obligation its
        # finalization mints (and the lane then reserves/fulfills) is a WE_OWE#<weOweId> SORT
        # KEY inside the SHOW_AND_SELL partition of show-and-sells (show_and_sell_sale_models
        # .we_owe_sk; unit_operations writes it to the show-and-sells table), which the
        # show-and-sells entry above already names.
    }
    denied_tables: list[dict[str, Any]] = []
    for table in sorted(IAM_DENIED_TABLES):
        prefixes = sorted(set(demonstrated.get(table, [])))
        # written is declared from the attempt's write evidence, INDEPENDENT of whether a key
        # shape was demonstrated: a table the lane wrote whose prefix is unknown then trips the
        # consumers' "written without keys" gate instead of passing silently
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

    # Every roster row stands. The lane's OWN join is soft-removed at teardown
    # (lane3.teardown -> _remove_join: "the membership row is enumerated as a retained row
    # rather than claimed removed"), the second/wave joins likewise, and the sweep
    # deliberately sends NO profile= token (show_sell_stage3_lane.sweep_tokens docstring), so
    # _rule_unit_campaigns answers keep for every MEMBERSHIP# row on this Unit Campaign.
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


#: Tokens are threaded through a module-level handle because the version reads in the spec table
#: happen after the grant revocation and need the Alex token without re-signing in.
_TOKENS: dict[str, str] = {}


def alex_token(_ctx: Mapping[str, Any] | None = None) -> str:
    """The Alex token captured for this run."""
    return _TOKENS["alex"]


def join_code_of(admin: str, unit_id: str, unit_campaign_id: str) -> str:
    """The Unit Campaign's join code, read by its own Unit Admin."""
    rows = api.gql(admin, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": unit_id})["unitCampaigns"][
        "items"
    ]
    return str(next(r.get("joinCode") or "" for r in rows if r.get("unitCampaignId") == unit_campaign_id))


# ---------------------------------------------------------------------------------------------
# Probe execution.
# ---------------------------------------------------------------------------------------------


EXPECTED_BY_ACTOR: dict[str, set[str]] = {
    "riley": DENIED_UNGRANTED,
    "casey": DENIED_UNGRANTED,
    "cross": {"NOT_FOUND"},
    "anon": DENIED_ANONYMOUS,
    "api_key": DENIED_ANONYMOUS,
}


def _invariant_row(phase: str, before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """One zero-partial-writes verdict for one denial phase."""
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
    """Send one field under one ungranted caller and judge the answer.

    A pass is three things at once: no data came back, the refusal carried one of the codes the
    error contract allows this caller shape, and — read later from the state snapshots — nothing
    moved.  Anything else (a codeless refusal, an error that still answered data, a success) is a
    FAIL row whose payload is recorded whole, minus the request itself, which the evidence already
    names by field and args.
    """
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
        # a member caller of a caller-scoped read answers with its own view; the witness this
        # row carries is that the answer is scoped, so DATA is the pass condition here and the
        # refusal contract stays enforced for every other shape.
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


# ---------------------------------------------------------------------------------------------
# Teardown, sweep, canary.
# ---------------------------------------------------------------------------------------------


def _blocked_table(line: str) -> str:
    """The table a ``BLOCKED <table>: ...`` sweep line names."""
    parts = str(line).split()
    return parts[1].rstrip(":") if len(parts) > 1 else ""


def _sweep_gate(
    classes: Mapping[str, Any], blocked: Sequence[str], code: int, census: Mapping[str, str], step_rows: Sequence[Any]
) -> dict[str, Any]:
    """One cleanup verdict that every failure this lane owns is wired into.

    The sweep's classes cover the swept tables; the product cleanup's own rows cover the tables the
    sweep cannot reach. A refused teardown step must not survive as a green sweep over residue, so a
    :func:`tests.e2e.utils.show_sell_stage2_support.cleanup_failures` row forces the whole verdict to
    failed — the lane's exit and the scripted review's health gate both read exactly that word.
    """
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
    """What this lane leaves in each table the sweep identity cannot scan, read while the read answers.

    The window is the one the support module's doctrine allows - before any row this lane wrote is
    taken back, because after the sweep (or after a product delete) the keyed reads answer NOT_FOUND
    and say nothing about the rows sharing the partition key. What that count is used for is bounded
    honestly: it ATTRIBUTES the BLOCKED sweep lines to this lane's named ids, it does not certify
    their removal. Removal is certified by the cleanup steps themselves, and since the review-gate
    rework a refused cleanup step forces the whole cleanup verdict to failed (:func:`_sweep_gate`) -
    the census answers "what must close", the cleanup rows answer "did it close".
    """
    from tests.e2e import show_sell_stage3_lane as lane3

    campaigns = [str(ctx["unitCampaignId"])]
    for extra in ("limitsUnitCampaignId", "preflightUnitCampaignId"):
        if ctx.get(extra):
            campaigns.append(str(ctx[extra]))
    if ctx.get("outsider"):
        campaigns.append(str(ctx["outsider"]["unitCampaignId"]))
    scouts = [str(ctx["scoutCampaignId"])]
    if ctx.get("membership2"):
        scouts.append(str(ctx["membership2"]["scoutCampaignId"]))
    if ctx.get("limitsScoutCampaign"):
        scouts.append(str(ctx["limitsScoutCampaign"]["campaignId"]))
    orders = [str(ctx["order"]["orderId"])] if ctx.get("orderCreated") else []
    return stage3.stage_three_residue_census(lane3.census_transport(tokens["alex"]), campaigns, scouts, orders)


def post_teardown_read_back(tokens: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Read every record this lane named back through the product, after the teardown ran.

    The residue census is deliberately taken BEFORE teardown (a keyed read after a partition delete
    says nothing about its siblings); it names what must close. This read_back is the other half:
    every event this lane created, every allocation/signup/sale read on those events, and the Unit
    itself must answer gone - not-found, refused, or empty - once the lane is done. A record that
    still answers here is live residue on a table no sweep identity can scan, and the lane fails
    on it. (Review-gate order, 6.4.1 cleanup: lane-scoped, post-teardown, required.)
    """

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
            # the other answer a deleted record gives: the read resolves, every field comes
            # back null, no error rides along - the same removal shape the wave-campaign
            # read-back below accepts, mirrored here so a null-answering table cannot fail
            # the lane's read-back spuriously
            return not codes or all(code == "NOT_FOUND" for code in codes)
        if answered:
            items = next(
                (value.get("items") for value in data.values() if isinstance(value, Mapping) and "items" in value),
                None,
            )
            if isinstance(items, list):
                return not items
            return False
        # Removal, not lost access: only a NOT_FOUND answer proves the record itself went away.
        # FORBIDDEN/UNAUTHORIZED would also be what a surviving row answers to a caller who can
        # no longer reach it, and a read that cannot tell those apart cannot certify cleanup.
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
        rows.append(
            {
                "table": "scout-campaigns",
                "read": "getCampaign (wave Scout campaign, read by its own owner)",
                "names": {"campaignId": str(wave_membership["scoutCampaignId"])[:36]},
                # removal answers two ways: no answer at all (NOT_FOUND), or the read
                # answering nothing for an id that once resolved (null data)
                "observed": "gone"
                if not (body.get("data") or {}).get("getCampaign")
                and (not _codes(body) or all(code == "NOT_FOUND" for code in _codes(body)))
                else ("DATA" if (body.get("data") or {}).get("getCampaign") else ",".join(_codes(body))),
                "pass": not (body.get("data") or {}).get("getCampaign")
                and (not _codes(body) or all(code == "NOT_FOUND" for code in _codes(body))),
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
        # the finalization aggregate is read back too: the rule that will one day weigh this
        # partition covers the finalization rows, and the read-back must name a product read
        # for them today, not leave them unproven
        row(
            "finalizations",
            "showAndSellFinalizations",
            DOCUMENTS["showAndSellFinalizations"],
            {"showAndSellId": event},
        )
    # An honest limit on what "gone" can certify here. Every Unit-scoped read below answers
    # through a Unit-admin guard, and the teardown deletes the Unit itself - the guard dies
    # with the record. A NOT_FOUND after that cannot distinguish "the row was removed (by the
    # Unit cascade, the only supported deletion)" from "the row stands and the reader lost the
    # way in", and the Sweep that could weigh the partition directly is BLOCKED to this
    # identity (Scan denied on show-and-sells; no grant is minted by a lane). Those tables are
    # listed as unverified and the verdict says so; only reads the caller still positively
    # holds - like the Scout campaign read by its own owner - certify removal on their own.
    # Amendment B (acceptance 5 restated): the denied-table inventory and the retained-by-
    # design inventory, built by the pure helper (unit-tested in
    # tests/unit/test_show_sell_stage6_tokens.py) so the reader-verifiable claims are exact.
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
    """Markers and rows this lane wrote beyond the stage-3 ladder :func:`sweep_tokens` already names."""
    data_id = str(ctx["dataId"])

    def bare(value: Any) -> str:
        """The stored id without its application kind prefix."""
        return str(value).split("#", 1)[1] if "#" in str(value) else str(value)

    tokens = [f"data-id={data_id}"]
    # every Show & Sell event this lane was ANSWERED rides its own token: the sweeper's
    # show-and-sells rule skips any SHOW_AND_SELL#<id> partition the lane does not name. The
    # table is BLOCKED to this identity today (Scan denied - the BLOCKED lines in the record
    # say so), so the tokens weigh nothing until that changes; the rule's shapes now include
    # the finalization aggregate, so when it is granted they weigh the WHOLE partition,
    # FINALIZED boards included. Until then the event aggregates are certified through the
    # product reads in post_teardown_read_back, not claimed clean here.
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
    if ctx.get("membership2"):
        tokens.append(f"campaign={bare(ctx['membership2']['scoutCampaignId'])}")
    if ctx.get("membershipWave"):
        # the wave Scout Campaign rides the sweep tokens too: its join guard and the
        # pair-scoped Show & Sell total on the Unit Campaign partition are only reviewed
        # rows when the sweep names that Campaign exactly - without the token the total
        # answers UNKNOWN and no later run can certify it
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
    """The standing-identity counts the canary compares across the whole run.

    The lane builds and removes its own Units, Campaigns and Scout Campaigns under shared fixture
    accounts, so "another lane's data is untouched" is observed as: after this lane's sweep, every
    fixture account's Unit and profile census is exactly what it was before the lane started.
    """
    units = api.gql(tokens["alex"], stage2.STAGE_TWO_SUPPORT_DOCUMENTS["myUnits"], {"page": {"limit": 100}})
    profiles = api.my_profiles(tokens["morgan"])
    # A Unit name unmoved says the Unit list is unmoved, not that nothing INSIDE a surviving Unit
    # changed: the standing fixture's campaign rows and inventory balances ride the canary too, so a
    # lane that touched a fixture Campaign or position moves the comparison even when every name stays.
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
            # isActive is the field the campaign document answers (round-thirteen finding: 'status'
            # read None on every row, making the campaign half of the disturbance check blind).
            campaigns.append(f"{unit_id}/{campaign_id}:{campaign.get('campaignYear')}:{campaign.get('isActive')}")
            try:
                for position in api.gql(
                    tokens["alex"],
                    # inventoryPositions lives in STAGE_TWO_DOCUMENTS (round-thirteen HIGH finding:
                    # the support-dict lookup raised KeyError, swallowed below into a constant
                    # error line - the position half of this canary never read a position at all).
                    stage2.STAGE_TWO_DOCUMENTS["inventoryPositions"],
                    {"unitCampaignId": campaign_id},
                )["inventoryPositions"]["items"]:
                    positions.append(
                        f"{campaign_id}/{position.get('productId')}:k{position.get('kernelPhysicalQty')}"
                        f":s{position.get('soldInPossessionQty')}:c{position.get('councilOnOrderQty')}"
                        f":a{position.get('assignedOpenQty')}:u{position.get('unassignedKernelQty')}"
                    )
            except Exception as exc:  # noqa: BLE001 - a position read the resolver refuses is a canary line of its own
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


# ---------------------------------------------------------------------------------------------
# The lane.
# ---------------------------------------------------------------------------------------------


def deployment_identity(app_url: str) -> dict[str, Any]:
    """Which commit the deployment under the lane was built from, and which run put it there.

    Thin delegation to :mod:`tests.e2e.utils.show_sell_stage6_deploy`: the release verdict needs
    every ``Deploy Dev`` run (any status), the runs that intervened after the deployed one, and
    the resolved checkout SHA behind a manual dispatch.
    """
    return deploy_support.deployment_identity(app_url)


def run_auth_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
    """Run §6.3.1: the AUTH-U and AUTH-C matrix against one built slice, then take it back."""
    os.environ.setdefault("TEST_QA_SHOW_SELL_BASE_URL", app)
    if not os.environ.get("TEST_USER_POOL_CLIENT_ID", "").strip():
        captured = capture_deployed_app_config(app)
        os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    tokens = {persona: lane_sign_in(fixture) for persona, fixture in PERSONA_IDS.items()}
    _TOKENS.update(tokens)
    api_key = api_key_from_bundle(app)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    # Bound at both ends: a newer Deploy Dev publishing mid-lane must be visible, not stamped over.
    deployment_start = deployment_identity(app)
    census_before = census(tokens)
    ctx: dict[str, Any] = {}
    try:
        ctx["build_wave"] = True
        rows = build_slice(tokens, ctx)
    except Exception:
        # A lane that dies mid-build still owes its rows back: the sweep cannot reach the event
        # tables (the fixture identity is denied those scans by design), so the product's own
        # cancel/delete paths are the only way a half-built slice leaves. Best-effort, then the
        # stop is reported unchanged. The release goes first and unconditionally because the
        # board-version read inside the shipped teardown is the step that can refuse, and a
        # refused cancellation is exactly the commitment that outlives the crash.
        try:
            print("[stage6-security] crash path: release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = teardown_and_sweep(tokens, ctx)
            for row in crash_cleanup.get("rows") or []:
                print(
                    f"[stage6-security] crash cleanup {row.get('result')}: {row.get('acceptance')} {row.get('summary')[:120]}"
                )
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:  # noqa: BLE001 - the stop is still the original one
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    rows.append(
        {
            "acceptance": "AUTH-C-01",
            "field": "(api key discovered in the deployed bundle)",
            "actor": "api_key",
            "expected": "present",
            "observed": "present",
            "pass": True,
            "detail": "the public key the frontend bundle carries, read back as the AUTH-C caller",
        }
    )

    try:
        # ---- AUTH-U-01 authorized wave 4/5: the sale, the QR trio, work, and the approval ---------
        # Every denial above answers before business validation; this block is the other half of the
        # leaf - the granted caller CAN invoke each field, on the lane's own live board. The ladder
        # event opened when the lane built it (startAt at build time), so it is a legal sale board
        # now; work confirmation takes the lane's one ACTIVE signup; the approval closes the event
        # through the same state-aware close step the race teardown proved, and the reopen/re-approval
        # pair exercises finalize's second spelling (re-approving a REOPENED event).
        alex = tokens["alex"]
        data_id = str(ctx["dataId"])
        event = str(ctx["progress"]["wave"]["showAndSellId"])
        products = list(ctx["products"])
        pm_id = str(ctx["paymentMethodId"])
        # the slide may have parked the wave hours ahead; the granted half needs the board open
        _wait_until(
            dt.datetime.fromisoformat(str(ctx["progress"]["wave"]["startAt"])).replace(tzinfo=dt.timezone.utc)
            + dt.timedelta(seconds=30),
            cap=14400.0,
        )
        # _wait_until sleeps in capped steps and does NOT confirm the clock crossed - a wave
        # parked past the wait horizon would leave the board SCHEDULED, and sales on a
        # SCHEDULED board are refused. The board's own status is the gate, read after waiting.
        # ACTIVE is the condition: the ops write saleAt = now, and the backend refuses any
        # sale whose instant falls outside the immutable [startAt, endAt] interval, so an
        # ENDED board is not a legal ops target either. A build that parks past wave_end
        # gets the named fixture failure from the wait horizon, not a business-rule INVALID.
        alex = _wait_board_state(alex, event, ("ACTIVE",), horizon=300.0, persona="alex", tokens=tokens)

        def auth_row(acceptance: str, field: str, actor: str, observed: str, passed: bool, detail: str = "") -> None:
            rows.append(
                {
                    "acceptance": acceptance,
                    "field": field,
                    "actor": actor,
                    "expected": "answer",
                    "observed": observed,
                    "pass": passed,
                    "detail": detail[:400],
                }
            )

        sale_body = api.gql(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": _sale_input(
                    event,
                    dt.datetime.now(dt.timezone.utc).isoformat(),
                    str(ctx["products"][0]),
                    1,
                    "Wave 4/5 authorized probe",
                    _event_version(alex, event),
                    stage3.idempotency_key_for("createShowAndSellSale", data_id, "wave45-authorized"),
                )
            },
        )["createShowAndSellSale"]
        ctx["laneSale"] = {
            "saleId": str(sale_body["sale"]["saleId"]),
            "revision": int(sale_body["sale"].get("revision") or 1),
        }
        auth_row(
            "AUTH-U-01",
            "createShowAndSellSale (authorized)",
            "alex",
            "answer",
            str(sale_body["sale"]["status"]) == "ACTIVE" and int(sale_body["sale"]["totalCents"]) > 0,
            f"saleId {ctx['laneSale']['saleId']} totalCents {sale_body['sale']['totalCents']} status {sale_body['sale']['status']}",
        )

        # The correction pair on the sale just written: correct it (real saleId, real revision),
        # then a second line whose We Owe half becomes the obligation the denial matrix probes
        # against a real record, then a third sale on the other product that is voided whole.
        corrected = api.gql(
            alex,
            DOCUMENTS["correctShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event,
                    "saleId": ctx["laneSale"]["saleId"],
                    "saleVersion": {"expectedVersion": int(ctx["laneSale"]["revision"])},
                    "version": {"expectedVersion": _event_version(alex, event)},
                    "buyerName": "Wave 4/5 corrected buyer",
                    "lineItems": [{"productId": str(products[0]), "immediateQty": 1, "weOweQty": 0}],
                    "paymentMethodCode": "CASH",
                    "reason": "WORK-190 auth lane: authorized correction surface on the lane's own sale",
                    **_key(stage3.idempotency_key_for("correctShowAndSellSale", data_id, "wave45-authorized")),
                }
            },
        )["correctShowAndSellSale"]
        auth_row(
            "AUTH-U-01",
            "correctShowAndSellSale (authorized)",
            "alex",
            "answer",
            str(corrected.get("sale", corrected).get("status") or "ACTIVE") == "ACTIVE",
            f"saleId {ctx['laneSale']['saleId']} corrected buyer",
        )
        weowe_sale = api.gql(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event,
                    "saleAt": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "buyerName": "Wave 4/5 We Owe buyer",
                    "lineItems": [{"productId": str(products[1]), "immediateQty": 0, "weOweQty": 1}],
                    "paymentMethodCode": "CASH",
                    "version": {"expectedVersion": _event_version(alex, event)},
                    "idempotency": {
                        "idempotencyKey": stage3.idempotency_key_for("createShowAndSellSale", data_id, "wave45-weowe")
                    },
                }
            },
        )["createShowAndSellSale"]
        voided_sale = api.gql(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": _sale_input(
                    event,
                    dt.datetime.now(dt.timezone.utc).isoformat(),
                    str(products[0]),
                    1,
                    "Wave 4/5 to be voided",
                    _event_version(alex, event),
                    stage3.idempotency_key_for("createShowAndSellSale", data_id, "wave45-void"),
                )
            },
        )["createShowAndSellSale"]
        voided = api.gql(
            alex,
            DOCUMENTS["voidShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event,
                    "saleId": str(voided_sale["sale"]["saleId"]),
                    "saleVersion": {"expectedVersion": int(voided_sale["sale"].get("revision") or 1)},
                    "version": {"expectedVersion": _event_version(alex, event)},
                    "reason": "WORK-190 auth lane: authorized void surface on the lane's own sale",
                    **_key(stage3.idempotency_key_for("voidShowAndSellSale", data_id, "wave45-authorized")),
                }
            },
        )["voidShowAndSellSale"]
        auth_row(
            "AUTH-U-01",
            "voidShowAndSellSale (authorized)",
            "alex",
            "answer",
            str(voided.get("sale", voided).get("status") or "").upper() in ("VOIDED", "CANCELLED"),
            f"saleId {voided_sale['sale']['saleId']} status {voided.get('sale', voided).get('status')}",
        )
        ctx["waveReal"] = {
            "saleId": ctx["laneSale"]["saleId"],
            "weOweSaleId": str(weowe_sale["sale"]["saleId"]),
        }

        # The QR upload trio against a real object: request a presigned post, put a tiny PNG through
        # it, confirm, read the download URL back, delete. The download read is the AUTH-U-01 half of
        # the unitPaymentMethodQrDownloadUrl field the denial matrix probes.
        tiny_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        digest = hashlib.sha256(tiny_png).hexdigest()
        upload = api.gql(
            alex,
            DOCUMENTS["requestUnitPaymentMethodQrUpload"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": pm_id,
                    "contentType": "image/png",
                    "sha256": digest,
                    "idempotency": {
                        "idempotencyKey": stage3.idempotency_key_for(
                            "requestUnitPaymentMethodQrUpload", data_id, "wave45-authorized"
                        )
                    },
                }
            },
        )["requestUnitPaymentMethodQrUpload"]
        boundary = "stage6wave45"
        # The presigned POST hands back its own form fields (key, policy, signature - the S3 contract
        # requires them, in order, before the file part); AWSJSON spells them as a JSON string.
        upload_fields = (
            json.loads(upload["fields"]) if isinstance(upload.get("fields"), str) else dict(upload.get("fields") or {})
        )
        parts = [
            b"--"
            + boundary.encode()
            + b'\r\nContent-Disposition: form-data; name="'
            + name.encode()
            + b'"\r\n\r\n'
            + str(value).encode()
            + b"\r\n"
            for name, value in upload_fields.items()
        ]
        parts.append(
            b"--"
            + boundary.encode()
            + b'\r\nContent-Disposition: form-data; name="file"\r\nContent-Type: image/png\r\n\r\n'
            + tiny_png
            + b"\r\n"
        )
        parts.append(b"--" + boundary.encode() + b"--\r\n")
        form = b"".join(parts)
        upload_request = urllib.request.Request(
            upload["uploadUrl"],
            data=form,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(upload_request, timeout=60) as put_response:
            put_status = put_response.status
        pm_version = next(
            int(row["version"])
            for row in api.gql(
                alex, DOCUMENTS["unitPaymentMethods"], {"unitId": str(ctx["unitId"]), "includeInactive": True}
            )["unitPaymentMethods"]  # the shipped payload is the list itself, not a connection
            if str(row["paymentMethodId"]) == pm_id
        )
        confirmed = api.gql(
            alex,
            DOCUMENTS["confirmUnitPaymentMethodQrUpload"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": pm_id,
                    "s3Key": upload["s3Key"],
                    "version": {"expectedVersion": pm_version},
                    "idempotency": {
                        "idempotencyKey": stage3.idempotency_key_for(
                            "confirmUnitPaymentMethodQrUpload", data_id, "wave45-authorized"
                        )
                    },
                }
            },
        )["confirmUnitPaymentMethodQrUpload"]
        qr_read = api.gql(
            alex, DOCUMENTS["unitPaymentMethodQrDownloadUrl"], {"unitId": str(ctx["unitId"]), "paymentMethodId": pm_id}
        )["unitPaymentMethodQrDownloadUrl"]
        auth_row(
            "AUTH-U-01",
            "requestUnitPaymentMethodQrUpload/confirmUnitPaymentMethodQrUpload/unitPaymentMethodQrDownloadUrl (authorized round trip)",
            "alex",
            "answer",
            200 <= put_status < 300 and bool(confirmed.get("qrCodeS3Key")) and bool(qr_read.get("downloadUrl")),
            f"put HTTP {put_status}; s3Key {upload['s3Key'][:60]}; downloadUrl present {bool(qr_read.get('downloadUrl'))}",
        )
        deleted = api.gql(
            alex,
            DOCUMENTS["deleteUnitPaymentMethodQrCode"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": pm_id,
                    "version": {"expectedVersion": int(confirmed["version"])},
                    "idempotency": {
                        "idempotencyKey": stage3.idempotency_key_for(
                            "deleteUnitPaymentMethodQrCode", data_id, "wave45-authorized"
                        )
                    },
                }
            },
        )["deleteUnitPaymentMethodQrCode"]
        auth_row(
            "AUTH-U-01",
            "deleteUnitPaymentMethodQrCode (authorized)",
            "alex",
            "answer",
            not deleted.get("qrCodeS3Key"),
            "qrCodeS3Key null after delete",
        )
        # A null reference is not a deleted object: _retire_qr_objects can clear the reference while an
        # S3 delete remains owed (unit_operations.py). Reading the freshly minted presigned GET URL again
        # after the delete proves the object itself is gone (S3 answers 404 NoSuchKey).
        qr_s3_status: int | None = None
        try:
            with urllib.request.urlopen(qr_read["downloadUrl"], timeout=30) as still_there:  # noqa: S310
                qr_s3_status = int(still_there.status)
        except urllib.error.HTTPError as exc:
            qr_s3_status = int(exc.code)
        except OSError, ValueError:
            # A read-back that never reached S3 is not evidence of absence: record it and let the
            # witness fail the gate rather than aborting every remaining row of the lane.
            qr_s3_status = None
        # The presigned URL names the confirmed attachment key, not the browser upload target, so the
        # witness records the key that was actually probed.
        rows[-1]["qrWitness"] = {
            "s3Key": str(confirmed["qrCodeS3Key"]),
            "statusAfterDelete": qr_s3_status,
            "absentVerified": qr_s3_status == 404,
        }

        signup_row = next(
            row
            for row in api.gql(
                alex,
                stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
                {"showAndSellId": event, "page": {"limit": 10}},
            )["showAndSellSignups"]["items"]
            if str(row.get("status")) == "ACTIVE"
        )
        work = api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
            {
                "input": stage3.confirm_work_input(
                    event,
                    _event_version(alex, event),
                    # the wave slot is the 18-minute board: the shipped rule refuses confirmed
                    # minutes longer than the slot itself (measured: "45 minutes is longer than
                    # this slot runs (18 minutes)")
                    [(str(signup_row["slotId"]), str(signup_row["profileId"]), 18)],
                    idempotency_key=stage3.idempotency_key_for("confirmShowAndSellWork", data_id, "wave45-authorized"),
                )
            },
        )["confirmShowAndSellWork"]
        auth_row(
            "AUTH-U-01",
            "confirmShowAndSellWork (authorized, open lane event)",
            "alex",
            "answer",
            True,
            str(work)[:200],
        )
        preview = api.gql(alex, DOCUMENTS["showAndSellFinalizationPreview"], {"showAndSellId": event})[
            "showAndSellFinalizationPreview"
        ]
        rounding = api.gql(
            alex,
            DOCUMENTS["updateShowAndSellRoundingDraft"],
            {
                "input": {
                    "showAndSellId": event,
                    "assignments": [
                        {"profileId": str(signup_row["profileId"]), "cents": int(preview.get("unassignedCents") or 0)}
                    ],
                    "version": {"expectedVersion": _event_version(alex, event)},
                    **_key(stage3.idempotency_key_for("updateShowAndSellRoundingDraft", data_id, "wave45-authorized")),
                }
            },
        )["updateShowAndSellRoundingDraft"]
        auth_row(
            "AUTH-U-01",
            "updateShowAndSellRoundingDraft (authorized)",
            "alex",
            "answer",
            True,
            f"unassignedCents {preview.get('unassignedCents')} drafted: {str(rounding)[:120]}",
        )

        # approval waits for the clock like everything else: the ops above ran inside the
        # open window (sales answer on an ACTIVE board), and finalize refuses anything that
        # has not reached its endAt (measured: "only an ended or a reopened event has a
        # finalization to approve"). Wait the window out before closing.
        _wait_until(
            dt.datetime.fromisoformat(str(ctx["progress"]["wave"]["endAt"])).replace(tzinfo=dt.timezone.utc)
            + dt.timedelta(seconds=45),
            cap=3600.0,
        )
        # Cognito mints the access token at sign-in and the auth lane outlives it on an
        # 18-minute board (measured: "Token has expired." raised from the ENDED wait). Re-mint
        # every persona identity at the boundary before the long wait, so the approval, the
        # denial matrix and the teardown all run on tokens with a fresh TTL.
        for persona, fixture in PERSONA_IDS.items():
            tokens[persona] = lane_sign_in(fixture)
        _TOKENS.update(tokens)
        alex = tokens["alex"]
        # same discipline before the approval: the close step is state-aware, but the row
        # it reports must name a board the clock actually ended, not one still running
        alex = _wait_board_state(alex, event, ("ENDED",), horizon=600.0, persona="alex", tokens=tokens)
        close_once = _close_event_step(alex, event, data_id, "wave45")
        auth_row(
            "AUTH-U-01",
            "finalizeShowAndSell (authorized)",
            "alex",
            close_once,
            close_once.startswith("finalized"),
            close_once,
        )
        # the We Owe obligation this lane's own finalize minted (the second sale's weOweQty line):
        # the authorized reservation and fulfillment pair runs against it, and the denial matrix
        # below probes the same real obligation - never a made-up id whose refusal could be
        # mistaken for a not-found answer.
        obligations = api.gql(
            alex,
            DOCUMENTS["weOweObligations"],
            {"unitCampaignId": str(ctx["unitCampaignId"]), "showAndSellId": event, "page": {"limit": 10}},
        )["weOweObligations"]["items"]
        obligation = obligations[0] if obligations else {}
        ctx.setdefault("waveReal", {})["weOweId"] = str(obligation.get("weOweId") or "")
        reserved = api.gql(
            alex,
            DOCUMENTS["setWeOweReservation"],
            {
                "input": {
                    "weOweId": str(obligation.get("weOweId") or "WEOWE#none"),
                    "targetReservedQty": 1,
                    "version": {"expectedVersion": int(obligation.get("version") or 1)},
                    **_key(stage3.idempotency_key_for("setWeOweReservation", data_id, "wave45-authorized")),
                }
            },
        )["setWeOweReservation"]
        reserved_obligation = reserved.get("obligation") or {}
        auth_row(
            "AUTH-U-01",
            "setWeOweReservation (authorized, obligation minted by the lane's own finalize)",
            "alex",
            "answer",
            # the reservation moves reservedQty (remainingQty is originalQty - fulfilled - cancelled
            # and never moves for a reservation), and it is a write, so the obligation's version
            # must move too - targetReservedQty is an INPUT field and witnesses nothing
            int(reserved_obligation.get("reservedQty") or 0) == 1
            and int(reserved_obligation.get("version") or 0) > int(obligation.get("version") or 0),
            "weOweId "
            f"{obligation.get('weOweId')} reservedQty {reserved_obligation.get('reservedQty')} "
            f"uncoveredQty {reserved_obligation.get('uncoveredQty')} "
            f"version {obligation.get('version')}->{reserved_obligation.get('version')}",
        )
        fulfilled = api.gql(
            alex,
            DOCUMENTS["fulfillWeOwe"],
            {
                "input": {
                    "weOweId": str(obligation.get("weOweId") or "WEOWE#none"),
                    "quantity": 1,
                    "source": "KERNEL_STOCK",
                    # the reservation response nests the obligation row - its version is the one the
                    # fulfillment must condition on (the pre-reservation version is stale by then,
                    # measured: "this obligation changed since you read it")
                    "version": {
                        "expectedVersion": int(
                            (reserved.get("obligation") or {}).get("version") or obligation.get("version") or 1
                        )
                    },
                    **_key(stage3.idempotency_key_for("fulfillWeOwe", data_id, "wave45-authorized")),
                }
            },
        )["fulfillWeOwe"]
        fulfilled_obligation = fulfilled.get("obligation") or {}
        auth_row(
            "AUTH-U-01",
            "fulfillWeOwe (authorized, KERNEL_STOCK against the lane's own obligation)",
            "alex",
            "answer",
            # derived from the fields the mutation actually moves: the payload answers no status,
            # and a fulfillment is one more fulfilledQty and a newer version than the reservation
            int(fulfilled_obligation.get("fulfilledQty") or 0) >= int(obligation.get("fulfilledQty") or 0) + 1
            and int(fulfilled_obligation.get("version") or 0) > int(reserved_obligation.get("version") or 0),
            "weOweId "
            f"{obligation.get('weOweId')} fulfilledQty {obligation.get('fulfilledQty')}->"
            f"{fulfilled_obligation.get('fulfilledQty')} remainingQty {fulfilled_obligation.get('remainingQty')} "
            f"version {reserved_obligation.get('version')}->{fulfilled_obligation.get('version')}",
        )
        reopened = api.gql(
            alex,
            RACE_DOCUMENTS["reopenShowAndSell"],
            {
                "input": {
                    "showAndSellId": event,
                    "reason": "WORK-190 auth lane: wave-4/5 approval is fixture material, not a live approval",
                    "version": {"expectedVersion": _event_version(alex, event)},
                    **_key(stage3.idempotency_key_for("reopenShowAndSell", data_id, "wave45-reopen")),
                }
            },
        )["reopenShowAndSell"]
        auth_row(
            "AUTH-U-01",
            "reopenShowAndSell (authorized)",
            "alex",
            "answer",
            str(reopened["event"]["status"]) == "REOPENED",
            f"status {reopened['event']['status']}",
        )
        # Denial-probe eligibility, per window: create/correct/void/rounding/finalize/work are
        # writes the board ACCEPTS while ACTIVE/ENDED/REOPENED but refuses even to its own Unit
        # Admin once FINALIZED (show_and_sell_sale_models refuses correction and void on a
        # finalized board). Probing those denials after the re-approval would let a business-rule
        # refusal stand in for the grant check - the masking this matrix exists to rule out - so
        # they run now, in the REOPENED window, where the only possible refusal is the caller's
        # missing grant.
        specs = build_probe_specs(ctx)
        window_a_fields = {
            "createShowAndSellSale",
            "correctShowAndSellSale",
            "voidShowAndSellSale",
            "updateShowAndSellRoundingDraft",
            "finalizeShowAndSell",
            "confirmShowAndSellWork",
        }
        window_a = [spec for spec in specs if str(spec.get("field")) in window_a_fields]
        before_a1 = snapshot(tokens["alex"], ctx)
        for actor in ("riley", "cross", "anon", "api_key"):
            for spec in window_a:
                if spec.get("only") is not None and actor not in spec["only"]:
                    continue
                if actor == "cross" and spec.get("cross") is None:
                    continue
                rows.append(run_probe(spec, actor, tokens, api_key))
        rows.append(_invariant_row("phase A1 (reopen-window denials)", before_a1, snapshot(tokens["alex"], ctx)))
        close_twice = _close_event_step(alex, event, data_id, "wave45-reapprove")
        auth_row(
            "AUTH-U-01",
            "finalizeShowAndSell (authorized re-approval of the reopened event)",
            "alex",
            close_twice,
            close_twice.startswith("finalized") or close_twice.startswith("already"),
            close_twice,
        )

        # The authorized signup release runs on the LADDER board, not the wave: a finalized
        # event refuses signup correction until reopened (measured), and releasing the wave's
        # work-confirmed place before its approval empties the pool (measured SPLIT-03) - so
        # the shipped legal window for an admin-signed release is before the event starts.
        # The wave's own place is released by the teardown (reopen, release, close).
        ladder_signup_now = next(
            row
            for row in api.gql(
                alex,
                stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
                {"showAndSellId": str(ctx["showAndSellId"]), "page": {"limit": 10}},
            )["showAndSellSignups"]["items"]
            if str(row.get("status")) == "ACTIVE"
        )
        cancelled_signup = api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
            {
                "input": stage3.cancel_signup_input(
                    str(ctx["showAndSellId"]),
                    str(ladder_signup_now["slotId"]),
                    str(ladder_signup_now["profileId"]),
                    int(ladder_signup_now["version"]),  # the admin signups read spells it version (measured KeyError)
                    idempotency_key=stage3.idempotency_key_for("cancelShowAndSellSignup", data_id, "ladder-release"),
                )
            },
        )["cancelShowAndSellSignup"]
        auth_row(
            "AUTH-U-01",
            "cancelShowAndSellSignup (authorized, Kernel release on the pre-start ladder board)",
            "alex",
            "answer",
            str(cancelled_signup.get("status") or "") in ("CANCELLED", "cancelled"),
            f"status {cancelled_signup.get('status')}",
        )

        # window B: the post-approval surface - reopen (a FINALIZED board is ITS eligible
        # source), the QR trio and download, the We Owe pair (the obligation exists because a
        # finalization minted it) and the participant reads. For each of these the board is in
        # the state an authorized Kernel write would answer on, so only the grant can refuse.
        before_a = snapshot(tokens["alex"], ctx)
        for actor in ("riley", "cross", "anon", "api_key"):
            for spec in specs:
                if str(spec.get("field")) in window_a_fields:
                    continue
                if spec.get("only") is not None and actor not in spec["only"]:
                    continue
                if actor == "cross" and spec.get("cross") is None:
                    continue
                rows.append(run_probe(spec, actor, tokens, api_key))
        rows.append(
            _invariant_row("phase A (riley/cross/anon/API-key denials)", before_a, snapshot(tokens["alex"], ctx))
        )

        # AUTH-U-02: revoke Casey's grant, then probe with the token the lane signed in with *before*
        # the revocation.  The same token string is used both sides, which is the leaf's
        # "previously issued tokens cannot gain access" half stated as a procedure.
        revocation = api.gql(
            tokens["alex"],
            DOCUMENTS["revokeUnitAccessGrant"],
            {
                "input": {
                    "unitId": ctx["unitId"],
                    "accountId": str(ctx["caseyAccountId"]),
                    "version": {"expectedVersion": unit_version_of(tokens["alex"], ctx["unitId"])},
                    **_key(stage3.idempotency_key_for("revokeUnitAccessGrant", ctx["dataId"], "casey")),
                }
            },
        )["revokeUnitAccessGrant"]
        rows.append(
            {
                "acceptance": "AUTH-U-01",
                "field": "revokeUnitAccessGrant",
                "actor": "alex",
                "expected": "answer",
                "observed": "answer",
                "pass": True,
                "detail": f"adminCount {revocation['adminCount']} after revoking the second grant",
            }
        )
        before_c = snapshot(tokens["alex"], ctx)
        for spec in specs:
            if str(spec.get("field")) in window_a_fields:
                continue
            if spec.get("only") is not None and "casey" not in spec["only"]:
                continue
            rows.append(run_probe(spec, "casey", tokens, api_key))
        rows.append(_invariant_row("phase B (revoked-grant Casey denials)", before_c, snapshot(tokens["alex"], ctx)))
        # The removed-grant actor needs the SAME eligibility discipline as window A: the sale/
        # approval pair is refused on a FINALIZED board even to an authorized Kernel, so Casey's
        # probes for those fields run against a board the product itself reopens. The re-approval
        # that follows answers because the lane's confirmed work rows still stand (the places are
        # released only at teardown) - a refusal here is a real regression and raises.
        api.gql(
            tokens["alex"],
            RACE_DOCUMENTS["reopenShowAndSell"],
            {
                "input": {
                    "showAndSellId": event,
                    "reason": "WORK-190 auth lane: eligibility window for the removed-grant sale/approval probes",
                    "version": {"expectedVersion": _event_version(tokens["alex"], event)},
                    **_key(stage3.idempotency_key_for("reopenShowAndSell", data_id, "casey-window")),
                }
            },
        )
        before_c2 = snapshot(tokens["alex"], ctx)
        for spec in specs:
            if str(spec.get("field")) not in window_a_fields:
                continue
            if spec.get("only") is not None and "casey" not in spec["only"]:
                continue
            rows.append(run_probe(spec, "casey", tokens, api_key))
        rows.append(
            _invariant_row(
                "phase B2 (revoked-grant Casey denials on the reopened board)", before_c2, snapshot(tokens["alex"], ctx)
            )
        )
        re_closed = _close_event_step(tokens["alex"], event, data_id, "casey-window-reapprove")
        auth_row(
            "AUTH-U-02",
            "finalizeShowAndSell (re-approval after the Casey eligibility window)",
            "alex",
            re_closed,
            re_closed.startswith("finalized") or re_closed.startswith("already"),
            re_closed,
        )
    except Exception:
        try:
            print("[stage6-security] crash path (wave ops): release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = teardown_and_sweep(tokens, ctx)
            for row in crash_cleanup.get("rows") or []:
                print(
                    f"[stage6-security] crash cleanup {row.get('result')}: "
                    f"{row.get('acceptance')} {row.get('summary')[:120]}"
                )
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:  # noqa: BLE001 - the stop is still the original one
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise

    record: dict[str, Any] = {
        "lane": "stage6-security/auth",
        "app": app,
        "startedAt": started,
        "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
        "dataId": ctx["dataId"],
        "rows": rows,
        "notRun": list(RECORD_NOT_RUN_BASE) + ["the AUTH-P lane runs separately (--lane authp)"],
    }
    if not keep:
        record["cleanup"] = teardown_and_sweep(tokens, ctx)
        record["postTeardown"] = post_teardown_read_back(tokens, ctx)
    record["censusBefore"] = census_before
    record["censusAfter"] = census(tokens)
    record["canaryDisturbed"] = (not keep) and bool(
            census_differences(record["censusBefore"], record["censusAfter"])
        )
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "auth.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "auth.md", record)
    return record


def _release_signups_direct(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> list[str]:
    """Best-effort signup release using the Scout's own commitment version.

    The product keeps ``myScoutCommitments.signupVersion`` in step with the signup row, so a lane
    that died mid-build can cancel without a board read — which is also the only path that still
    answers when the lane's Unit row has already been swept away.  Used before
    :func:`tests.e2e.show_sell_stage3_lane.teardown` on the crash path so a refused board-version
    read cannot strand a commitment that would collide with every later run's window.
    """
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
    """The payment method's live version - the QR round trip moves it mid-run."""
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
    """Poll the board's own status until the clock has taken it into ``want``.

    :func:`_wait_until` sleeps toward a timestamp in capped steps and returns without
    confirming anything: a wave parked further out than the cap would otherwise fire the
    granted-caller half against a board that never opened (sales on a SCHEDULED board are
    refused) or approve one that never ended. The status read is the truth; the horizon
    bounds the wait and the failure names the fixture problem.
    """
    deadline = time.monotonic() + horizon
    last = ""
    # Cognito expires the token on its own clock, and a board's clock can cross that expiry
    # mid-wait (measured: "Token has expired." from an ENDED wait). The wait re-mints the
    # persona identity on that answer and keeps polling; the caller takes the live token
    # back so the reads after the boundary run on it too, and _TOKENS carries it to the
    # probe table, which resolves the actor token at call time.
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
                # bound the sign-ins: a refreshed identity that is STILL rejected is a fixture
                # problem (clock skew, rejected identity), not something to hammer Cognito over
                if re_mints >= 2:
                    raise RuntimeError(
                        f"identity {persona!r} answers 'Token has expired' after {re_mints} re-mints"
                    ) from error
                re_mints += 1
                admin = lane_sign_in(PERSONA_IDS[persona])
                _TOKENS[persona] = admin
                # propagate into the caller's map the moment it is minted: the snapshots, the
                # teardown and the post-teardown read-back all read tokens[persona] LATER, and
                # a refresh that only reaches _TOKENS leaves the teardown on the dead token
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
    """Kernel-side void of one wave-board sale, read at its live revision and version."""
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
    """The wave place must not stand after teardown, whichever close path the board took.

    The FINALIZED close releases through §5 (reopen, Kernel cancel, zero-pool re-close); the
    crash-path close releases at the state rule or the event cancel's own cascade. Either way the
    Scout's own commitment read - the projection the window search actually consults - must no
    longer answer a standing place. A standing row here is the residue this gate exists to catch:
    wave hours that poison every later lane's Scout-window search on this account.
    """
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


def teardown_and_sweep(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Take every row this lane wrote back through the product, then the sanctioned sweep."""
    from tests.e2e import show_sell_stage3_lane as lane3

    census = residue_census(tokens, ctx)
    lane = ctx["lane"]
    progress = ctx.get("progress") or {}
    data_id = str(ctx["dataId"])
    cleanup_rows = lane3.teardown(tokens["alex"], tokens["morgan"], lane, progress)
    wave = progress.get("wave") or {}
    if wave:
        wave_event = str(wave["showAndSellId"])

        def _close_wave() -> str:
            # a board the lane APPROVED is history the product keeps: finalization is what
            # closes an event, and no removal path reopens a finalized split (the approval is
            # the close). This teardown asks nothing of it - the Unit's cascade deletes the
            # row, and the standing place it carries rides with it. A crash before approval
            # leaves a board the teardown still closes by its state rule: release the places
            # first (a signup survives its own event's end as an ACTIVE row and keeps its
            # Scout committed), then close by state.
            wave_state = str(
                api.gql(tokens["alex"], stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": wave_event})[
                    "showAndSell"
                ]["status"]
            )
            if wave_state == "FINALIZED":
                # the shipped close refuses to release a finalized board's place - witnessed
                # HERE, while the board row and the Kernel's grant still exist, so the refusal
                # answers the finalized rule itself (after sweep/cascade it would only answer
                # NOT_FOUND or the grant check and prove nothing). The release that follows is
                # the product's own ladder, §5: reopen, correct the record as the Kernel, zero
                # the pool, close again. No residue is left on the Scout's clock.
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
                    # the pool must be zero to close again: a zero-pool finalization needs no
                    # confirmed participant (SPLIT-03 guards only a pool WITH cents), so the
                    # remaining ACTIVE sales are voided by the Kernel - fixture material, not
                    # slice history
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
                            # only the ONE refusal this tolerance exists for: a fulfilled We Owe
                            # line's stock is the buyer's (SALE-M-03-02), so the product itself
                            # will never take that sale back and the re-close below answers the
                            # pool it leaves. A stale-version CONFLICT or any other state refusal
                            # is a real defect and still raises.
                            message = str(refusal)
                            if "SALE-M-03-02" not in message and "cannot take back stock" not in message:
                                raise
                            notes.append(f"sale {str(sale_row['saleId'])[:12]} void refused by name ({message[:120]})")
                            continue
                try:
                    notes.append(_close_event_step(tokens["alex"], wave_event, data_id, "wave-teardown-re-close"))
                except RuntimeError as close_refusal:
                    # the pool holds exactly one sale the product itself will never take back:
                    # its We Owe line was fulfilled - "a correction or void cannot take back
                    # stock the buyer has" (SALE-M-03-02) - and a pool with cents needs a
                    # confirmed participant (SPLIT-03), which the released place was. The
                    # board then leaves no residue at all: it sits REOPENED and the lane's own
                    # sanctioned sweep deletes its row and every event-keyed row under it -
                    # the commitment read-back already answers the place released. Anything
                    # but that named pair of rules still raises.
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
                        if wave_membership.get("joined")
                        else None
                    )
                    and "removed"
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
                "6.3 delete the lane's Order",
                lambda: (
                    api.gql(
                        tokens["morgan"],
                        DOCUMENTS["deleteOrder"],
                        {"orderId": str(ctx["order"]["orderId"])},
                    )
                    and "deleted"
                ),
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
                                # not a constant: the QR round trip (upload/confirm/delete) moves this
                                # row's version mid-run, and the teardown conditions on the live one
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
    tokens_for_sweep = sweep_tokens(lane, progress) + extra_sweep_tokens(ctx, tokens)
    code, blocked, lines = stage2.fixture_sweep(tokens_for_sweep)
    classes = lane3.classify_sweep(lines)
    # An APPROVED wave board closes with its finalization, and the cascade takes the board row -
    # but the place Casey's Scout holds on it is history the product never releases (a finalized
    # event refuses signup correction, and reopening one to free a place would starve the approved
    # split of its participants - both halves measured). The row outlives its board exactly like
    # the standing orphans this board's fixture carries, and the same release answers it: the
    # Scout's own commitment version, cancelled after the board row is gone, which is the only
    # read that still resolves for an orphan. Without this the wave hours poison every later
    # lane's Scout-window search on this account.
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
    """The human-readable record: one line per acceptance row, grouped by acceptance id."""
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


def main(argv: list[str] | None = None) -> int:
    """Run the lane; exit 0 only when every row passed and the sweep came back clean."""
    parser = argparse.ArgumentParser(prog="python -m tests.e2e.show_sell_stage6_security")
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
        except Exception as exc:  # noqa: BLE001 - a lane reports its stop in words
            traceback.print_exc()
            print(f"[stage6-security:{name}] STOPPED: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        exit_code = max(exit_code, _report_lane(record, name))
    return exit_code


def _report_lane(record: dict[str, Any], name: str) -> int:
    """Print one lane's verdict and map it to an exit code."""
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
    # the read-back is the independent proof that no event/allocation/signup/sale row of this
    # run survives teardown - a green sweep over an unweighed REOPENED board must not exit 0
    if post and post.get("verdict") not in {"cleared", "cleared-unverified"}:
        print(f"[stage6-security:{name}] POST-TEARDOWN READ-BACK {post.get('verdict')}", file=sys.stderr)
        return 1
    # Amendment B: an unverified verdict passes a lane only WITH its enumeration - the denied-
    # table list and the retained-by-design list. Omission fails the lane, not just the aggregate.
    if (
        post
        and post.get("verdict") == "cleared-unverified"
        and (
            not post.get("retainedByDesign")
            or not IAM_DENIED_TABLES <= {str(entry.get("table")) for entry in post.get("deniedTables") or []}
            # a table the attempt demonstrably wrote must carry its keys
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


# ---------------------------------------------------------------------------------------------
# Leaf 6.3.2 — the AUTH-P lane: Morgan (Owner), Riley (READ-only share), Taylor (non-owner WRITE).
# ---------------------------------------------------------------------------------------------

#: The fifth fixture identity: the smoke plan's Taylor, an API-only lane Account (no preview group).
API_IDENTITY_ENV = ("TEST_QA_SHOW_SELL_API_EMAIL", "TEST_QA_SHOW_SELL_API_PASSWORD")

#: What the shipped lanes do not yet cover, named in every record so a NOT_RUN can never read
#: as a pass. The global-ADMIN row needs an identity the fixture tool does not mint (an owner
#: decision, raised on the card); the rest ride the 6.3.3/6.3.4 fixture work on this card.
RECORD_NOT_RUN_BASE = ("AUTH-U-03 Global-ADMIN shape (no fixture identity holds a global application ADMIN)",)

#: Fields a participant-facing projection must never answer (§2.2 AUTH-P-04 of the GraphQL E2E
#: descriptions). Asserted against the *raw response bodies* of every participant read the lane
#: takes, not against the SDL — the SDL can promise a projection while the resolver answers more.
PARTICIPANT_FORBIDDEN = (
    "actorAccountId",
    "confirmedByAccountId",
    "signedUpByAccountId",
    "inventoryMovementId",
    "finalizationId",
    "customerName",
    "buyerName",
    "expectedCashCents",
    "adjustedCashCents",
    "actualCashCents",
    "createdByAccountId",
    "grantedByAccountId",
)

AUTHP_DOCUMENTS: dict[str, str] = {
    "scoutCampaignPending": """
query AuthPPending($campaignId: ID!) {
  scoutCampaignPendingAllocations(campaignId: $campaignId, page: {limit: 10}) {
    items { showAndSellId pendingAmountCents eventVersion }
  }
}
""".strip(),
}


def _token_sub(token: str) -> str:
    """The ``sub`` claim of a Cognito ID token (the account id the share mutations key on)."""
    import base64

    payload = token.split(".")[1]
    padded = payload + "=" * (-len(payload) % 4)
    return str(json.loads(base64.urlsafe_b64decode(padded)).get("sub") or "")


def run_authp_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
    """§6.3.2: AUTH-P against Morgan, READ-only Riley and non-owner WRITE Taylor, live on one slice."""
    os.environ.setdefault("TEST_QA_SHOW_SELL_BASE_URL", app)
    if not os.environ.get("TEST_USER_POOL_CLIENT_ID", "").strip():
        captured = capture_deployed_app_config(app)
        os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    tokens = {persona: lane_sign_in(fixture) for persona, fixture in PERSONA_IDS.items()}
    api_email = os.environ.get(API_IDENTITY_ENV[0], "").strip()
    api_password = os.environ.get(API_IDENTITY_ENV[1], "").strip()
    if not api_email or not api_password:
        raise EnvironmentError(
            f"the API lane identity is not in this environment: set {API_IDENTITY_ENV[0]} and {API_IDENTITY_ENV[1]}"
        )
    tokens["taylor"] = api.sign_in(api_email, api_password, api.client_id(), api.region())
    _TOKENS.update(tokens)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    # Bound at both ends: a newer Deploy Dev publishing mid-lane must be visible, not stamped over.
    deployment_start = deployment_identity(app)
    census_before = census(tokens)

    def key_of(ctx: Mapping[str, Any], operation: str, step: str) -> str:
        return stage3.idempotency_key_for(operation, str(ctx["dataId"]), step)

    rows: list[dict[str, Any]] = []

    def verdict(
        acceptance: str, field: str, actor: str, expected: str, observed: str, ok: bool, detail: str = ""
    ) -> None:
        ok = ok is True  # round-nine gate: pass is a boolean; a slipped positional never rides on truthiness
        rows.append(
            {
                "acceptance": acceptance,
                "field": field,
                "actor": actor,
                "expected": expected,
                "observed": observed,
                "pass": ok,
                "detail": detail[:200],
            }
        )

    ctx: dict[str, Any] = {}
    try:
        build_rows = build_slice(tokens, ctx)
        rows.extend(
            r for r in build_rows if r["acceptance"] == "AUTH-U-01" and r["field"] == "joinUnitCampaign (second)"
        )
        rows.append(
            {
                "acceptance": "AUTH-P-01",
                "field": "createOrder (custody sale, Owner)",
                "actor": "morgan",
                "expected": "answer",
                "observed": "answer",
                "pass": True,
                "detail": "the slice's own sale, answered during the build",
            }
        )
        if not ctx.get("membership2"):
            raise AssertionError("the Scout identity owns no second profile: the Blake fixture for AUTH-P cannot exist")
        _authp_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/authp",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "notRun": [item for item in RECORD_NOT_RUN_BASE]
            + [
                "the AUTH-P wave-4/5 authorized answers (sale, approval, QR trio granted to a Unit Admin) - "
                "exercised under AUTH-U-01 in the auth lane record; the AUTH-P lane proves the denial half"
            ],
        }
        if not keep:
            record["cleanup"] = authp_teardown(tokens, ctx)
        if record.get("cleanup"):
            record["postTeardown"] = post_teardown_read_back(tokens, ctx)
        record["censusBefore"] = census_before
        record["censusAfter"] = census(tokens)
        record["canaryDisturbed"] = (not keep) and bool(
            census_differences(record["censusBefore"], record["censusAfter"])
        )
    except Exception:
        try:
            print("[stage6-security] crash path: release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = authp_teardown(tokens, ctx)
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:  # noqa: BLE001
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "authp.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "authp.md", record)
    return record


def _authp_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[Mapping[str, Any], str, str], str],
) -> None:
    """The AUTH-P matrix, in the order the leaf states it."""
    blake = str(ctx["membership2"]["campaignId"])  # the second Scout Campaign, joined to the slice
    blake_profile = str(ctx["membership2"]["profileId"])
    avery_profile = str(ctx["profileId"])
    unit_campaign = str(ctx["unitCampaignId"])
    event = str(ctx["showAndSellId"])
    slot_two = str(ctx["progress"]["slots"][1]["slotId"])
    products = list(ctx["products"])
    morgan, taylor = tokens["morgan"], tokens["taylor"]

    def allowed(
        field: str, doc: str, args: Mapping[str, Any], actor: str, acceptance: str, detail: str = ""
    ) -> dict[str, Any] | None:
        body = api.gql_raw(tokens[actor], doc, dict(args))
        leaked_codes = _codes(body)
        data = body.get("data") or {}
        ok = not leaked_codes and any(value is not None for value in data.values())
        verdict(
            acceptance,
            field,
            actor,
            "answer",
            leaked_codes[0] if leaked_codes else "answer",
            ok,
            detail or str(next(iter(data.values()), ""))[:80],
        )
        return data if ok else None

    def denied(
        field: str,
        doc: str,
        args: Mapping[str, Any],
        actor: str,
        acceptance: str,
        expected: set[str] = DENIED_UNGRANTED,
    ) -> None:
        body = api.gql_raw(tokens[actor], doc, dict(args))
        codes = _codes(body)
        data = body.get("data")
        leaked = bool(data) and any(value is not None for value in data.values())
        ok = (not leaked) and bool(codes) and all(code in expected for code in codes)
        verdict(
            acceptance,
            field,
            actor,
            "/".join(sorted(expected)),
            ",".join(codes) if codes else ("DATA" if leaked else "NO-CODE"),
            ok,
            json.dumps(body.get("errors") or body.get("data") or {}, default=str)[:190],
        )

    # ---- grants: Riley READ on Avery, Taylor WRITE on Blake (API-FIX-02) --------------------
    share_riley = api.gql(
        morgan,
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["shareRead"],
        {"input": stage2.share_read_input(avery_profile, os.environ[_EMAIL["riley"]])},
    )["shareProfileDirect"]
    share_taylor = api.gql(
        morgan,
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["shareRead"],
        {
            "input": {
                "profileId": blake_profile,
                "targetAccountEmail": os.environ[API_IDENTITY_ENV[0]],
                "permissions": ["WRITE"],
            }
        },
    )["shareProfileDirect"]
    ctx["shareRiley"] = share_riley
    ctx["shareTaylor"] = share_taylor
    verdict(
        "API-FIX-02",
        "shareProfileDirect READ/WRITE",
        "morgan",
        "answer",
        "answer",
        True,
        f"Riley {share_riley.get('permissions')} on Avery; Taylor {share_taylor.get('permissions')} on Blake",
    )
    # custody for Blake so Taylor's sale has something to consume
    api.gql(
        tokens["alex"],
        stage2.STAGE_TWO_DOCUMENTS["issueStockToScout"],
        {
            "input": stage2.issue_input(
                unit_campaign,
                blake,
                blake_profile,
                products[0],
                2,
                idempotency_key=key_of(ctx, "issueStockToScout", "issue-blake"),
            )
        },
    )
    ctx["blakeSignup"] = None
    signed = api.gql(
        taylor,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event,
                slot_two,
                blake,
                blake_profile,
                idempotency_key=key_of(ctx, "signupScoutForShowAndSellSlot", "signup-blake"),
            )
        },
    )["signupScoutForShowAndSellSlot"]
    ctx["blakeSignup"] = {"slotId": slot_two, "profileId": blake_profile}
    verdict(
        "AUTH-P-05",
        "signupScoutForShowAndSellSlot (Blake)",
        "taylor",
        "answer",
        str(signed.get("status")),
        True,
        "non-owner WRITE places its collaborator's Scout on the board",
    )

    # ---- allowed reads per grant -------------------------------------------------------------
    allowed(
        "myScoutCustody(Avery)",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": avery_profile},
        "morgan",
        "AUTH-P-01",
    )
    allowed(
        "myScoutCommitments(Avery)",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": avery_profile, "page": {"limit": 10}},
        "morgan",
        "AUTH-P-01",
    )
    Riley_allowed_data = {}
    Riley_allowed_data["custody"] = allowed(
        "myScoutCustody(Avery)",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": avery_profile},
        "riley",
        "AUTH-P-02",
    )
    Riley_allowed_data["commit"] = allowed(
        "myScoutCommitments(Avery)",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": avery_profile, "page": {"limit": 10}},
        "riley",
        "AUTH-P-02",
    )
    Riley_allowed_data["opp"] = allowed(
        "showAndSellOpportunity(Avery)",
        stage3.STAGE_THREE_DOCUMENTS["showAndSellOpportunity"],
        {"showAndSellId": event, "profileId": avery_profile},
        "riley",
        "AUTH-P-02",
    )
    Riley_allowed_data["ucopp"] = allowed(
        "unitCampaignOpportunities",
        stage3.STAGE_THREE_DOCUMENTS["unitCampaignOpportunities"],
        {"unitCampaignId": unit_campaign, "page": {"limit": 10}},
        "riley",
        "AUTH-P-02",
    )
    taylor_data = {}
    taylor_data["custody"] = allowed(
        "myScoutCustody(Blake)",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": blake_profile},
        "taylor",
        "AUTH-P-05",
    )
    taylor_data["commit"] = allowed(
        "myScoutCommitments(Blake)",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": blake_profile, "page": {"limit": 10}},
        "taylor",
        "AUTH-P-05",
    )
    taylor_data["ics"] = allowed(
        "showAndSellSignupCalendarData(Blake)",
        stage3.STAGE_THREE_DOCUMENTS["showAndSellSignupCalendarData"],
        {"showAndSellId": event, "slotId": slot_two, "profileId": blake_profile},
        "taylor",
        "AUTH-P-05",
    )
    taylor_data["pending"] = allowed(
        "scoutCampaignPendingAllocations(Blake)",
        AUTHP_DOCUMENTS["scoutCampaignPending"],
        {"campaignId": blake},
        "taylor",
        "AUTH-P-05",
    )
    sale = api.gql(
        taylor,
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                blake_profile,
                blake,
                products[0],
                1,
                "Taylor Collaborator Buyer",
                idempotency_key=key_of(ctx, "createOrder", "sale-blake"),
            )
        },
    )["createOrder"]
    ctx["blakeOrder"] = {"orderId": sale["orderId"]}
    verdict("AUTH-P-05", "createOrder (custody sale, non-owner WRITE)", "taylor", "answer", sale["orderId"], True)

    # ---- AUTH-P-04: participant-safe response shapes -----------------------------------------
    bodies = {
        "Riley custody": Riley_allowed_data["custody"],
        "Riley commitments": Riley_allowed_data["commit"],
        "Riley opportunity": Riley_allowed_data["opp"],
        "Riley opportunities": Riley_allowed_data["ucopp"],
        "Taylor custody": taylor_data["custody"],
        "Taylor commitments": taylor_data["commit"],
        "Taylor calendar data": taylor_data["ics"],
        "Taylor pending": taylor_data["pending"],
    }
    for name, body in bodies.items():
        text = json.dumps(body or {})
        found = [word for word in PARTICIPANT_FORBIDDEN if word in text]
        verdict(
            "AUTH-P-04",
            f"participant-safe shape ({name})",
            "riley/taylor",
            "no administrative fields",
            ",".join(found) if found else "clean",
            not found,
        )
    pending_text = json.dumps(taylor_data["pending"] or {})
    verdict(
        "AUTH-P-04",
        "no other Scout's data in the collaborator's pending view",
        "taylor",
        "Avery's profile id absent",
        "present" if avery_profile in pending_text else "absent",
        avery_profile not in pending_text,
    )

    # ---- AUTH-P-02: Riley's mutations are refused, with no state change -----------------------
    before = snapshot(tokens["alex"], ctx)
    denied(
        "signupScoutForShowAndSellSlot(Avery)",
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event,
                slot_two,
                blake,
                avery_profile,
                idempotency_key=key_of(ctx, "signupScoutForShowAndSellSlot", "riley-denied"),
            )
        },
        "riley",
        "AUTH-P-02",
    )
    denied(
        "cancelShowAndSellSignup(Avery's row)",
        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
        {
            "input": stage3.cancel_signup_input(
                event,
                str(ctx["progress"]["slots"][0]["slotId"]),
                avery_profile,
                1,
                idempotency_key=key_of(ctx, "cancelShowAndSellSignup", "riley-denied"),
            )
        },
        "riley",
        "AUTH-P-02",
    )
    denied(
        "createOrder(Avery custody)",
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                avery_profile,
                str(ctx["scoutCampaignId"]),
                products[0],
                1,
                "Riley Read-Only",
                idempotency_key=key_of(ctx, "createOrder", "riley-denied"),
            )
        },
        "riley",
        "AUTH-P-02",
    )

    # ---- AUTH-P-03: no Scout-ID substitution --------------------------------------------------
    denied(
        "myScoutCustody(Blake id)",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": blake_profile},
        "riley",
        "AUTH-P-03",
    )
    denied(
        "myScoutCommitments(Blake id)",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": blake_profile, "page": {"limit": 10}},
        "riley",
        "AUTH-P-03",
    )
    denied(
        "showAndSellOpportunity(Blake id)",
        stage3.STAGE_THREE_DOCUMENTS["showAndSellOpportunity"],
        {"showAndSellId": event, "profileId": blake_profile},
        "riley",
        "AUTH-P-03",
    )
    denied(
        "scoutCampaignPendingAllocations(Blake id)",
        AUTHP_DOCUMENTS["scoutCampaignPending"],
        {"campaignId": blake},
        "riley",
        "AUTH-P-03",
    )
    denied(
        "signupScoutForShowAndSellSlot(Blake ids)",
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event,
                str(ctx["progress"]["slots"][1]["slotId"]),
                blake,
                blake_profile,
                idempotency_key=key_of(ctx, "signupScoutForShowAndSellSlot", "riley-substitution"),
            )
        },
        "riley",
        "AUTH-P-03",
    )

    # ---- AUTH-P-05 revocation half: revoke Taylor's WRITE, replay, re-grant as READ -----------
    revoked = api.gql(
        morgan,
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["revokeShare"],
        {"input": stage2.revoke_share_input(blake_profile, _token_sub(taylor))},
    )
    verdict(
        "AUTH-P-05",
        "revokeShare (Taylor WRITE)",
        "morgan",
        "answer",
        str(revoked.get("revokeShare")),
        bool(revoked.get("revokeShare")),
    )
    denied(
        "myScoutCustody(Blake) after revocation",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": blake_profile},
        "taylor",
        "AUTH-P-05",
    )
    denied(
        "cancelShowAndSellSignup(Blake's live row) after revocation",
        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
        {
            "input": stage3.cancel_signup_input(
                event,
                slot_two,
                blake_profile,
                1,
                idempotency_key=key_of(ctx, "cancelShowAndSellSignup", "taylor-revoked"),
            )
        },
        "taylor",
        "AUTH-P-05",
    )
    denied(
        "createOrder(Blake) after revocation",
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                blake_profile,
                blake,
                products[0],
                1,
                "Taylor Revoked",
                idempotency_key=key_of(ctx, "createOrder", "taylor-revoked"),
            )
        },
        "taylor",
        "AUTH-P-05",
    )
    api.gql(
        morgan,
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["shareRead"],
        {"input": stage2.share_read_input(blake_profile, os.environ[API_IDENTITY_ENV[0]])},
    )
    ctx["shareTaylorRead"] = True
    allowed(
        "myScoutCommitments(Blake) at READ",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": blake_profile, "page": {"limit": 10}},
        "taylor",
        "AUTH-P-05",
        "the appropriate READ-only behaviour survives the WRITE revocation",
    )
    allowed(
        "myScoutCustody(Blake) at READ",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": blake_profile},
        "taylor",
        "AUTH-P-05",
    )
    denied(
        "createOrder(Blake) at READ",
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                blake_profile,
                blake,
                products[0],
                1,
                "Taylor Read-Only",
                idempotency_key=key_of(ctx, "createOrder", "taylor-read"),
            )
        },
        "taylor",
        "AUTH-P-05",
    )
    # the AUTH-P-02 denial half gets its own zero-partial-writes witness BEFORE the target
    # board is written: the fixture's own event row and inventory reservation would otherwise
    # read as movement inside this bracket
    rows.append(_invariant_row("AUTH-P-02 denial sequence", before, snapshot(tokens["alex"], ctx)))
    # ---- wave 4/5 mutations under AUTH-P ------------------------------------------------------
    # A prior round deferred these until the fixture existed; on this same live board they run
    # now: the Show & Sell sale/correct/void pair, the approval pair, and the payment-method QR
    # trio are unit-admin surfaces, so no Profile grant - not Owner, not READ, not WRITE on a
    # Scout profile - reaches them, and the participant reads stay participant-safe.
    # The sale pair needs a REAL sale at its CURRENT revision on a board where sales are legal:
    # the resolvers load the sale under its own event after the grant check, so an absent sale
    # id would let a not-found mask a broken grant check. The Kernel opens a small board on its
    # own Campaign, assigns the lane's pooled products, and mints the denial target sale the
    # moment that board is ACTIVE; the teardown voids it and closes the board.
    target_start = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=2)
    target_end = target_start + dt.timedelta(minutes=2)
    target_created = api.gql(
        tokens["alex"],
        stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
        {
            "input": stage3.create_event_input(
                unit_campaign,
                f"AUTH-P sale target {ctx['dataId']}",
                target_start.isoformat(),
                target_end.isoformat(),
                idempotency_key=key_of(ctx, "createShowAndSell", "authp-target"),
            )
        },
    )["createShowAndSell"]
    target_event = str(target_created["showAndSellId"])
    ctx["authpWave"] = {
        "showAndSellId": target_event,
        "startAt": target_start.isoformat(),
        "endAt": target_end.isoformat(),
    }
    api.gql(
        tokens["alex"],
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                target_event,
                [(product, 2) for product in products],
                _event_version(tokens["alex"], target_event),
                idempotency_key=key_of(ctx, "assignShowAndSellInventory", "authp-target"),
            )
        },
    )
    _wait_until(target_start + dt.timedelta(seconds=40), cap=300.0)
    target_sale = api.gql(
        tokens["alex"],
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": _sale_input(
                target_event,
                dt.datetime.now(dt.timezone.utc).isoformat(),
                products[0],
                1,
                "AUTH-P denial target sale",
                _event_version(tokens["alex"], target_event),
                key_of(ctx, "createShowAndSellSale", "authp-deny-target"),
            )
        },
    )["createShowAndSellSale"]
    target_sale_id = str((target_sale.get("sale") or {}).get("saleId") or "")
    target_sale_revision = int((target_sale.get("sale") or {}).get("revision") or 1)
    ctx.setdefault("authpReal", {})["saleId"] = target_sale_id
    # the target board is a fixture write, not a probe: the denial-sequence invariant snapshots
    # AFTER it, or its own inventory reservation would read as a moved slice
    before = snapshot(tokens["alex"], ctx)
    wave_sale_input = {
        "input": _sale_input(
            target_event,
            dt.datetime.now(dt.timezone.utc).isoformat(),
            products[0],
            1,
            "AUTH-P wave 4/5 probe",
            _event_version(tokens["alex"], target_event),
            key_of(ctx, "createShowAndSellSale", "authp-denied"),
        )
    }
    for actor in ("morgan", "riley", "taylor"):
        denied(
            "createShowAndSellSale",
            RACE_DOCUMENTS["createShowAndSellSale"],
            wave_sale_input,
            actor,
            "AUTH-P-03",
        )
    denied(
        "voidShowAndSellSale (real sale, current revision, on its own event)",
        DOCUMENTS["voidShowAndSellSale"],
        {
            "input": {
                "showAndSellId": target_event,
                "saleId": target_sale_id,
                "saleVersion": {"expectedVersion": target_sale_revision},
                "version": {"expectedVersion": _event_version(tokens["alex"], target_event)},
                "reason": "AUTH-P denial probe",
                "idempotency": {"idempotencyKey": key_of(ctx, "voidShowAndSellSale", "authp-denied")},
            }
        },
        "taylor",
        "AUTH-P-03",
    )
    for actor in ("riley", "taylor"):
        denied(
            "correctShowAndSellSale",
            DOCUMENTS["correctShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": target_event,
                    "saleId": target_sale_id,
                    "saleVersion": {"expectedVersion": target_sale_revision},
                    "version": {"expectedVersion": _event_version(tokens["alex"], target_event)},
                    "buyerName": f"AUTH-P corrected {actor}",
                    "lineItems": [{"productId": str(products[0]), "immediateQty": 1, "weOweQty": 0}],
                    "paymentMethodCode": "CASH",
                    "reason": "AUTH-P denial probe",
                    "idempotency": {"idempotencyKey": key_of(ctx, "correctShowAndSellSale", f"authp-denied-{actor}")},
                }
            },
            actor,
            "AUTH-P-03",
        )
        denied(
            "voidShowAndSellSale",
            DOCUMENTS["voidShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": target_event,
                    "saleId": target_sale_id,
                    "saleVersion": {"expectedVersion": target_sale_revision},
                    "version": {"expectedVersion": _event_version(tokens["alex"], target_event)},
                    "reason": "AUTH-P denial probe",
                    "idempotency": {"idempotencyKey": key_of(ctx, "voidShowAndSellSale", f"authp-denied-{actor}")},
                }
            },
            actor,
            "AUTH-P-03",
        )
    denied(
        "finalizeShowAndSell",
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event, [], 0, _event_version(tokens["alex"], event), key_of(ctx, "finalizeShowAndSell", "authp-denied")
            )
        },
        "morgan",
        "AUTH-P-03",
    )
    denied(
        "reopenShowAndSell",
        RACE_DOCUMENTS["reopenShowAndSell"],
        {
            "input": {
                "showAndSellId": event,
                "reason": "AUTH-P denial probe",
                "version": {"expectedVersion": _event_version(tokens["alex"], event)},
                "idempotency": {"idempotencyKey": key_of(ctx, "reopenShowAndSell", "authp-denied")},
            }
        },
        "riley",
        "AUTH-P-03",
    )
    qr_trio = (
        (
            "requestUnitPaymentMethodQrUpload",
            DOCUMENTS["requestUnitPaymentMethodQrUpload"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": str(ctx["paymentMethodId"]),
                    "contentType": "image/png",
                    "sha256": "0" * 64,
                    "idempotency": {"idempotencyKey": key_of(ctx, "requestUnitPaymentMethodQrUpload", "authp-denied")},
                }
            },
        ),
        (
            "confirmUnitPaymentMethodQrUpload",
            DOCUMENTS["confirmUnitPaymentMethodQrUpload"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": str(ctx["paymentMethodId"]),
                    "s3Key": f"unit-payment-qr/{ctx['unitId']}/stage6-does-not-exist",
                    "version": {"expectedVersion": 1},
                    "idempotency": {"idempotencyKey": key_of(ctx, "confirmUnitPaymentMethodQrUpload", "authp-denied")},
                }
            },
        ),
        (
            "deleteUnitPaymentMethodQrCode",
            DOCUMENTS["deleteUnitPaymentMethodQrCode"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": str(ctx["paymentMethodId"]),
                    "version": {"expectedVersion": 1},
                    "idempotency": {"idempotencyKey": key_of(ctx, "deleteUnitPaymentMethodQrCode", "authp-denied")},
                }
            },
        ),
    )
    for field_name, doc, args in qr_trio:
        for actor in ("riley", "taylor"):
            denied(field_name, doc, args, actor, "AUTH-P-03")
    for field_name, doc, args in (
        (
            "showAndSellSales",
            DOCUMENTS["showAndSellSales"],
            {"showAndSellId": event, "page": {"limit": 20}},
        ),
        (
            "showAndSellFinalizationPreview",
            DOCUMENTS["showAndSellFinalizationPreview"],
            {"showAndSellId": event},
        ),
    ):
        denied(field_name, doc, args, "riley", "AUTH-P-03")
    rows.append(_invariant_row("AUTH-P denial sequence", before, snapshot(tokens["alex"], ctx)))


_EMAIL = {"riley": "TEST_QA_SHOW_SELL_OUTSIDE_EMAIL"}


def authp_teardown(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Take the AUTH-P lane back: collaborator rows first, then the standard slice teardown."""
    from tests.e2e import show_sell_stage3_lane as lane3

    census = residue_census(tokens, ctx)
    data_id = str(ctx["dataId"])
    cleanup: list[dict[str, str]] = []
    target = ctx.get("authpWave") or {}
    target_sale_id = str((ctx.get("authpReal") or {}).get("saleId") or "")
    if target.get("showAndSellId"):
        target_event = str(target["showAndSellId"])

        def _close_authp_target_board() -> str:
            # the denial target sale must go before the board can close: an approved pool with
            # cents needs confirmed work, and this board never had a place to confirm - void
            # the target (authorized Kernel cleanup), then close by state rule with a zero pool
            if target_sale_id:
                sale_rows = api.gql(
                    tokens["alex"],
                    DOCUMENTS["showAndSellSales"],
                    {"showAndSellId": target_event, "page": {"limit": 20}},
                )["showAndSellSales"]["items"]
                sale_row = next((r for r in sale_rows if str(r.get("saleId")) == target_sale_id), None)
                if sale_row is not None and str(sale_row.get("status")) != "VOIDED":
                    api.gql(
                        tokens["alex"],
                        DOCUMENTS["voidShowAndSellSale"],
                        {
                            "input": {
                                "showAndSellId": target_event,
                                "saleId": target_sale_id,
                                "saleVersion": {"expectedVersion": int(sale_row.get("revision") or 1)},
                                "version": {"expectedVersion": _event_version(tokens["alex"], target_event)},
                                "reason": "AUTH-P lane teardown: the denial target is not slice history",
                                "idempotency": {
                                    "idempotencyKey": stage3.idempotency_key_for(
                                        "voidShowAndSellSale", data_id, "authp-target-void"
                                    )
                                },
                            }
                        },
                    )
            end_at = dt.datetime.fromisoformat(str(target["endAt"]))
            _wait_until(end_at + dt.timedelta(seconds=30), cap=900.0)
            return _close_event_step(tokens["alex"], target_event, data_id, "authp-target-close")

        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 void the AUTH-P denial-target sale and close its board", _close_authp_target_board
            )
        )
    blake = str((ctx.get("membership2") or {}).get("campaignId") or "")
    blake_profile = str((ctx.get("membership2") or {}).get("profileId") or "")
    if ctx.get("blakeSignup") and ctx.get("showAndSellId"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 cancel the collaborator signup",
                lambda: (
                    api.gql(
                        tokens["morgan"],
                        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                        {
                            "input": stage3.cancel_signup_input(
                                str(ctx["showAndSellId"]),
                                str(ctx["blakeSignup"]["slotId"]),
                                blake_profile,
                                1,
                                idempotency_key=stage3.idempotency_key_for(
                                    "cancelShowAndSellSignup", data_id, "cancel-blake"
                                ),
                            )
                        },
                    )
                    and "cancelled"
                ),
            )
        )
    if ctx.get("blakeOrder"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 delete the collaborator Order",
                lambda: (
                    api.gql(tokens["morgan"], DOCUMENTS["deleteOrder"], {"orderId": str(ctx["blakeOrder"]["orderId"])})
                    and "deleted"
                ),
            )
        )
    for acceptance, profile_id, account in (
        ("6.3.2 revoke the Taylor shares", blake_profile, _token_sub(tokens["taylor"])),
        ("6.3.2 revoke the Riley share", str(ctx.get("profileId") or ""), _token_sub(tokens["riley"])),
    ):
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    acceptance,
                    lambda profile_id=profile_id, account=account: (
                        api.gql(
                            tokens["morgan"],
                            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["revokeShare"],
                            {"input": stage2.revoke_share_input(profile_id, account)},
                        )
                        and "revoked"
                    ),
                )
            )
    if blake:
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 remove the second roster join",
                lambda: (
                    api.gql(
                        tokens["alex"],
                        DOCUMENTS["removeUnitCampaignMembership"],
                        {
                            "input": stage2.remove_membership_input(
                                str(ctx["unitCampaignId"]),
                                blake,
                                int((ctx["membership2"] or {}).get("version") or 1),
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
    if blake:
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 delete the second Scout Campaign",
                lambda: (
                    api.gql(
                        tokens["morgan"],
                        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"],
                        {"campaignId": blake},
                    )
                    and "deleted"
                ),
            )
        )
    cleanup.extend(lane3.teardown(tokens["alex"], tokens["morgan"], ctx["lane"], ctx.get("progress") or {}))
    tokens_for_sweep = (
        sweep_tokens(ctx["lane"], ctx.get("progress") or {})
        + extra_sweep_tokens(ctx, tokens)
        + [
            f"idem={stage3.idempotency_key_for(op, data_id, step)}"
            for op, step in (
                ("issueStockToScout", "issue-blake"),
                ("signupScoutForShowAndSellSlot", "signup-blake"),
                ("cancelShowAndSellSignup", "cancel-blake"),
                ("createOrder", "sale-blake"),
            )
        ]
        + [f"campaign={blake.split('#', 1)[-1]}"]
    )
    code, blocked, lines = stage2.fixture_sweep(tokens_for_sweep)
    classes = lane3.classify_sweep(lines)
    return {
        "exitCode": code,
        "rows": cleanup,
        "classes": classes,
        "unproven": _sweep_gate(classes, blocked, code, census, cleanup)["unproven"],
        "verdict": _sweep_gate(classes, blocked, code, census, cleanup)["verdict"],
    }


# ---------------------------------------------------------------------------------------------
# Leaf 6.3.3 — the race lane: two callers, one barrier, one coherent result per contested row.
# ---------------------------------------------------------------------------------------------

#: The wave-4/5 documents the races need and no earlier registry carries.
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

#: The eight scenarios §6.3.3 names; every race row cites one.
RACE_SCENARIOS = (
    "R1 last-stock assignment",
    "R2 final slot capacity",
    "R3 membership removal versus signup",
    "R4 cancellation versus signup",
    "R5 last-unit sales",
    "R6 duplicate fulfillment reversal",
    "R7 finalization versus source changes",
    "R8 final-grant revocation versus redemption",
)


def _wait_until(when: dt.datetime, cap: float = 540.0) -> None:
    """Sleep to an absolute UTC instant; a capped wait never outscores the lane's timeout."""
    delay = (when - dt.datetime.now(dt.timezone.utc)).total_seconds()
    if delay > 0:
        time.sleep(min(delay, cap))


def _race(calls: Sequence[Callable[[], dict[str, Any]]], timeout: float = 90.0) -> list[dict[str, Any]]:
    """Fire every call the instant the barrier opens; return each response body by index."""
    barrier = threading.Barrier(len(calls))
    bodies: list[dict[str, Any] | None] = [None] * len(calls)
    errors: list[str] = []

    def fire(index: int, call: Callable[[], dict[str, Any]]) -> None:
        try:
            barrier.wait(timeout=timeout)
            bodies[index] = call()
        except Exception as exc:  # noqa: BLE001 - a thread's stop belongs in the row
            errors.append(f"call {index}: {type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=fire, args=(i, call), daemon=True) for i, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=timeout + 60)
    if errors:
        raise AssertionError(f"a racer never answered: {errors}")
    return [body if body is not None else {} for body in bodies]


def _won(body: Mapping[str, Any]) -> bool:
    """A racer won when its body answers with data and no error codes."""
    data = body.get("data") or {}
    return not _codes(body) and any(value is not None for value in data.values())


def _outcome(bodies: Sequence[Mapping[str, Any]]) -> str:
    """``W`` per winner, the observed code per loser — the row's measured outcome pair."""
    return " / ".join("W" if _won(body) else (",".join(_codes(body)) or "NO-CODE") for body in bodies)


def _winner_data(body: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in (body.get("data") or {}).items() if v is not None}


def _positions(token: str, unit_campaign_id: str) -> dict[str, dict[str, Any]]:
    rows = api.gql(token, stage2.STAGE_TWO_DOCUMENTS["inventoryPositions"], {"unitCampaignId": unit_campaign_id})[
        "inventoryPositions"
    ]["items"]
    return {str(row["productId"]): dict(row) for row in rows}


def _custody(token: str, unit_campaign_id: str, profile_id: str, product_id: str) -> int:
    rows = api.gql(token, stage2.STAGE_TWO_DOCUMENTS["scoutCustodyBalances"], {"unitCampaignId": unit_campaign_id})[
        "scoutCustodyBalances"
    ]["items"]
    return sum(
        int(row["withScoutQty"] or 0)
        for row in rows
        if str(row.get("profileId")) == profile_id and str(row.get("productId")) == product_id
    )


def _sale_input(
    event_id: str, sale_at: str, product_id: str, quantity: int, buyer: str, version: int, idempotency_key: str
) -> dict[str, Any]:
    """``CreateShowAndSellSaleInput``: an all-immediate CASH line inside the event's interval."""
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
    """Close a lane event by whichever state rule actually fits the board it is standing on.

    Cancellation answers only an event that has not started; an event the lane watched open (the
    signups under test need that) is closed by finalizing it against its live state - signups are
    already cancelled by the steps before this one, work is whatever the board recorded, cash is
    what the desk sold. A board the lane already finalized is simply reported. A step that closes
    nothing ends as a failed cleanup row, which the sweep gate turns into a failed verdict: an
    ACTIVE event left on a table no sweep identity can read is exactly the residue this gate exists
    to refuse.
    """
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
    # Finalization counts CASH: calculatedExpectedCents sums CASH-snapshot sales only.
    sold_cents = sum(int(row.get("expectedCashCents") or 0) for row in sales if str(row.get("status")) == "ACTIVE")
    # The counted quantity the resolver expects is what the board owes back: what the allocation
    # still holds once its own sales have taken their part (the first shape), or the full allocated
    # count when the event sold nothing (the SDL's first-approval wording). Both are read from the
    # lane's own allocation rows; whichever answers, the close is recorded with the shape that took.
    last_error: Exception | None = None
    shape_errors: list[str] = []

    def return_rows(kind: str) -> list[dict[str, Any]]:
        # FIN-03/INV-03 (measured on a 3-unit race board): a return line whose count differs from
        # what the live allocation owes back (allocated minus sold - e.g. a draft sale holding a
        # unit without selling it) is a stock-only adjustment and MUST carry its reason; a line
        # with no variance may NOT carry one. Build each line to that rule.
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


def run_race_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
    """§6.3.3: race every contested pair on dev; one coherent result, zero partial writes."""
    os.environ.setdefault("TEST_QA_SHOW_SELL_BASE_URL", app)
    if not os.environ.get("TEST_USER_POOL_CLIENT_ID", "").strip():
        captured = capture_deployed_app_config(app)
        os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    tokens = {persona: lane_sign_in(fixture) for persona, fixture in PERSONA_IDS.items()}
    _TOKENS.update(tokens)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    # Bound at both ends: a newer Deploy Dev publishing mid-lane must be visible, not stamped over.
    deployment_start = deployment_identity(app)
    census_before = census(tokens)
    ctx: dict[str, Any] = {"raceKeys": []}

    def key_of(operation: str, step: str) -> str:
        ctx["raceKeys"].append((operation, step))
        return stage3.idempotency_key_for(operation, str(ctx["dataId"]), step)

    rows: list[dict[str, Any]] = []

    def verdict(race: str, field: str, expected: str, observed: str, ok: bool, detail: str = "") -> None:
        ok = ok is True  # round-nine gate: pass is a boolean; a slipped positional never rides on truthiness
        rows.append(
            {
                "acceptance": "RACE-6.3.3",
                "field": field,
                "actor": race,
                "expected": expected,
                "observed": observed,
                "pass": ok,
                "detail": detail[:200],
            }
        )

    try:
        build_slice(tokens, ctx)
        _race_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/race",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "scenarios": list(RACE_SCENARIOS),
            "notRun": [item for item in RECORD_NOT_RUN_BASE if "race matrix" not in item]
            + ["idempotency retry matrix (leaf 6.3.4, next order on this card)"],
        }
        if not keep:
            record["cleanup"] = race_teardown(tokens, ctx)
        if record.get("cleanup"):
            record["postTeardown"] = post_teardown_read_back(tokens, ctx)
        record["censusBefore"] = census_before
        record["censusAfter"] = census(tokens)
        record["canaryDisturbed"] = (not keep) and bool(
            census_differences(record["censusBefore"], record["censusAfter"])
        )
    except Exception:
        try:
            print("[stage6-security] crash path: release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = race_teardown(tokens, ctx)
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:  # noqa: BLE001
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "race.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "race.md", record)
    return record


def _race_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[str, str], str],
) -> None:
    """The eight races, each followed by the read-back that proves the loser wrote nothing."""
    alex, casey, morgan, riley = tokens["alex"], tokens["casey"], tokens["morgan"], tokens["riley"]
    unit_campaign, unit_id = str(ctx["unitCampaignId"]), str(ctx["unitId"])
    main_event = str(ctx["showAndSellId"])
    products = list(ctx["products"])
    avery_profile, avery_campaign = str(ctx["profileId"]), str(ctx["scoutCampaignId"])
    membership2 = ctx.get("membership2") or {}
    blake_profile, blake_campaign = str(membership2.get("profileId") or ""), str(membership2.get("campaignId") or "")

    # ---- R1: last-stock assignment (two issues against the last unassigned kernels) -----------
    before_r1 = _positions(alex, unit_campaign)
    unassigned = int(before_r1[products[0]]["unassignedKernelQty"])
    issue_qty = unassigned // 2 + 1
    custody_before = _custody(alex, unit_campaign, avery_profile, products[0])

    def issue_call(step: str) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            stage2.STAGE_TWO_DOCUMENTS["issueStockToScout"],
            {
                "input": stage2.issue_input(
                    unit_campaign,
                    avery_campaign,
                    avery_profile,
                    products[0],
                    issue_qty,
                    idempotency_key=key_of("issueStockToScout", step),
                )
            },
        )

    bodies_r1 = _race([lambda: issue_call("issue-a"), lambda: issue_call("issue-b")])
    after_r1 = _positions(alex, unit_campaign)
    physical_delta = int(before_r1[products[0]]["kernelPhysicalQty"]) - int(after_r1[products[0]]["kernelPhysicalQty"])
    custody_delta = _custody(alex, unit_campaign, avery_profile, products[0]) - custody_before
    winners_r1 = sum(1 for body in bodies_r1 if _won(body))
    verdict(
        "R1 last-stock assignment",
        "issueStockToScout x2 (qty each, unassigned=" + str(unassigned) + ")",
        "exactly one winner; physical -qty, custody +qty",
        f"{winners_r1} winners; physical -{physical_delta}, custody +{custody_delta} [{_outcome(bodies_r1)}]",
        winners_r1 == 1 and physical_delta == issue_qty and custody_delta == issue_qty,
    )

    # ---- R6: duplicate fulfillment reversal (two reversals of one fresh fulfillment) ---------
    order_ctx = ctx["order"]
    fulfillment_version = int(
        next(
            row["fulfillmentVersion"]
            for row in api.gql(
                alex,
                stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
                {"unitCampaignId": unit_campaign, "campaignId": avery_campaign},
            )["unitScoutCampaignOrders"]["items"]
            if row.get("orderId") == order_ctx["orderId"]
        )
    )
    fulfilled = api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["fulfillIndividualOrderLine"],
        {
            "input": stage2.fulfill_input(
                str(order_ctx["orderId"]),
                str(order_ctx["lineItemId"]),
                1,
                fulfillment_version,
                idempotency_key=key_of("fulfillIndividualOrderLine", "race-fulfil"),
            )
        },
    )["fulfillIndividualOrderLine"]
    race_fulfillment_id = str(fulfilled["fulfillment"]["fulfillmentId"])

    def order_fv() -> int:
        return int(
            next(
                row["fulfillmentVersion"]
                for row in api.gql(
                    alex,
                    stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
                    {"unitCampaignId": unit_campaign, "campaignId": avery_campaign},
                )["unitScoutCampaignOrders"]["items"]
                if row.get("orderId") == order_ctx["orderId"]
            )
        )

    fv_after_fulfil = order_fv()
    reversal_product = str(order_ctx["productId"])
    positions_before_reversal = _positions(alex, unit_campaign)
    movement_ids_before_reversal = {
        str(row.get("movementId"))
        for row in api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["inventoryMovements"], {"unitCampaignId": unit_campaign})[
            "inventoryMovements"
        ]["items"]
    }

    def reverse_call(step: str) -> dict[str, Any]:
        # The shipped Stage 2 lane measures the guard: a door-to-door sale never advances
        # ``fulfillmentVersion`` (it starts at 0), and every fulfillment and reversal increments
        # it. So the FULFILL record written above left the Order at ``fv_after_fulfil`` — that is
        # the version both reversal racers read, and the loser's stale guard is the CONFLICT the
        # scenario asks for.
        return api.gql_raw(
            alex,
            stage2.STAGE_TWO_DOCUMENTS["reverseIndividualOrderFulfillment"],
            {
                "input": stage2.reverse_input(
                    str(order_ctx["orderId"]),
                    race_fulfillment_id,
                    fv_after_fulfil,
                    idempotency_key=key_of("reverseIndividualOrderFulfillment", step),
                )
            },
        )

    # Both racers can come back RESOURCE_BUSY when their transactions collide — a retryable
    # answer that wrote nothing. The lane re-fires the not-yet-won callers until the row has
    # one winner or three rounds have spoken; a duplicate reversal across rounds is the failure
    # the scenario is about, so the round ledger and the reversal-record count both have to agree.
    outstanding = [("reverse-a", "reverse-b"), ("reverse-c", "reverse-d"), ("reverse-e", "reverse-f")]
    won_r6: list[str] = []
    round_lines: list[str] = []
    for round_index, (step_a, step_b) in enumerate(outstanding):
        live_a = "a" not in "".join(won_r6)
        live_b = "b" not in "".join(won_r6)
        if not (live_a and live_b):
            break
        bodies_r6 = _race([lambda: reverse_call(step_a), lambda: reverse_call(step_b)])
        messages = "; ".join(str((body.get("errors") or [{}])[0].get("message", ""))[:110] for body in bodies_r6)
        round_lines.append(f"round{round_index + 1}: [{_outcome(bodies_r6)}] fv={order_fv()} {messages}")
        for who, body in zip((step_a, step_b), bodies_r6):
            if _won(body):
                won_r6.append("a" if who == step_a else "b")
    reversal_rows = [
        row
        for row in api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": order_ctx["orderId"]})[
            "orderFulfillments"
        ]["items"]
        if str(row.get("reversalOfFulfillmentId") or "") == race_fulfillment_id
    ]
    positions_after_reversal = _positions(alex, unit_campaign)
    # Count EVERY reversal movement this attempt wrote on the campaign before filtering by
    # product/fulfillment: a filter-then-count could pass on one clean row while a duplicate
    # reversal for the same fulfillment (the failure R6 exists to catch) hides outside it.
    new_reversal_movements = [
        dict(row)
        for row in api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["inventoryMovements"], {"unitCampaignId": unit_campaign})[
            "inventoryMovements"
        ]["items"]
        if str(row.get("movementId")) not in movement_ids_before_reversal
        and str(row.get("movementType")) == "REVERSAL"
    ]
    reversal_movements = [
        row
        for row in new_reversal_movements
        if str(row.get("productId")) == reversal_product and str(row.get("fulfillmentId")) == race_fulfillment_id
    ]
    assert all(isinstance(row.get("kernelPhysicalDelta"), int) for row in reversal_movements), (
        "reversal movement missing explicit kernelPhysicalDelta: "
        + ", ".join(str(row.get("movementId")) for row in reversal_movements)
    )
    assert all(isinstance(row.get("soldPossessionDelta"), int) for row in reversal_movements), (
        "reversal movement missing explicit soldPossessionDelta: "
        + ", ".join(str(row.get("movementId")) for row in reversal_movements)
    )
    physical_before = int(positions_before_reversal[reversal_product]["kernelPhysicalQty"])
    physical_after = int(positions_after_reversal[reversal_product]["kernelPhysicalQty"])
    sold_before = int(positions_before_reversal[reversal_product]["soldInPossessionQty"])
    sold_after = int(positions_after_reversal[reversal_product]["soldInPossessionQty"])
    verdict(
        "R6 duplicate fulfillment reversal",
        f"reverseIndividualOrderFulfillment x2 (fulfillment {race_fulfillment_id})",
        "exactly one winner; exactly one reversal record and one unit restored",
        f"{len(won_r6)} winners, {len(reversal_rows)} reversal records, physical {physical_before}->{physical_after}, "
        f"soldPossession {sold_before}->{sold_after}, "
        f"fv@start={fv_after_fulfil}; {' | '.join(round_lines)}",
        len(won_r6) == 1
        and len(reversal_rows) == 1
        and len(reversal_movements) == 1
        and len(new_reversal_movements) == 1
        and physical_after - physical_before == 1
        and sum(int(m["kernelPhysicalDelta"]) for m in reversal_movements) == 1,
    )
    rows[-1]["balanceWitness"] = {
        "productId": reversal_product,
        "quantity": 1,
        "physicalBefore": physical_before,
        "physicalAfter": physical_after,
        "soldPossessionBefore": sold_before,
        "soldPossessionAfter": sold_after,
        "reversalMovements": reversal_movements,
    }

    # ---- R8: final-grant revocation versus redemption (one invite, two callers) --------------
    invite_code = str(ctx["invites"]["active"])

    bodies_r8 = _race(
        [
            lambda: api.gql_raw(
                alex,
                DOCUMENTS["revokeUnitInvite"],
                {
                    "input": {
                        "unitId": unit_id,
                        "inviteCode": invite_code,
                        **_key(key_of("revokeUnitInvite", "race-invite")),
                    }
                },
            ),
            lambda: api.gql_raw(
                riley,
                DOCUMENTS["redeemUnitInvite"],
                {"input": {"inviteCode": invite_code, **_key(key_of("redeemUnitInvite", "race-invite"))}},
            ),
        ]
    )
    winners_r8 = sum(1 for body in bodies_r8 if _won(body))
    redeemed = _winner_data(bodies_r8[1]).get("redeemUnitInvite") or {}
    if redeemed:
        ctx["rileyGrantAccountId"] = str(redeemed.get("accountId") or "")
    verdict(
        "R8 final-grant revocation versus redemption",
        "revokeUnitInvite vs redeemUnitInvite (same invite)",
        "exactly one of revoke/redeem takes effect",
        f"{winners_r8} winners [{_outcome(bodies_r8)}]",
        winners_r8 == 1,
        f"redeemed={'yes' if redeemed else 'no'}",
    )

    # ---- R8b: the actual grant-revocation pair (revokeUnitAccessGrant vs redemption) -----------
    # The invite revoke/redemption pair above serializes on the invite row. The grant edge the
    # checklist names is the LAST Unit Admin grant: revokeUnitAccessGrant refuses the last grant with
    # CONFLICT (SDL: "the last grant returns CONFLICT"), and a redemption racing that refusal decides
    # whether the grant was "last" at all. A scratch Unit keeps the lane's own board authorized:
    # whichever of the two identities survives owns the scratch Unit, and its rows ride the sweep.
    scratch = api.gql(
        casey,
        SETUP_DOCUMENTS["createUnit"],
        {
            "input": {
                "unitType": UNIT_TYPE,
                "unitNumber": int(ctx["dataId"].split("-")[1]) + 7,
                "city": UNIT_CITY,
                "state": UNIT_STATE,
                "displayName": f"Race grants {ctx['dataId']}",
                "timezone": stage3.UNIT_TIMEZONE,
                **_key(key_of("createUnit", "race-scratch")),
            }
        },
    )["createUnit"]["unit"]
    scratch_unit = str(scratch["unitId"])
    ctx["scratchUnitId"] = scratch_unit
    scratch_admins = api.gql(casey, DOCUMENTS["unitAdmins"], {"unitId": scratch_unit})["unitAdmins"]["items"]
    scratch_last = str(scratch_admins[0]["accountId"])
    scratch_invite = api.gql(
        casey,
        DOCUMENTS["createUnitInvite"],
        {"input": {"unitId": scratch_unit, **_key(key_of("createUnitInvite", "race-scratch-invite"))}},
    )["createUnitInvite"]
    last_refuse = api.gql_raw(
        casey,
        DOCUMENTS["revokeUnitAccessGrant"],
        {
            "input": {
                "unitId": scratch_unit,
                "accountId": scratch_last,
                "version": {"expectedVersion": unit_version_of(casey, scratch_unit)},
                **_key(key_of("revokeUnitAccessGrant", "race-last-refuse")),
            }
        },
    )
    admins_after_refuse = api.gql(casey, DOCUMENTS["unitAdmins"], {"unitId": scratch_unit})["unitAdmins"]["items"]
    verdict(
        "R8b last Unit Admin grant revocation",
        "revokeUnitAccessGrant against the Unit's only grant",
        "CONFLICT; the grant survives the refusal (read back)",
        f"codes={','.join(_codes(last_refuse)) or 'W'}; admins after={len(admins_after_refuse)}",
        "CONFLICT" in _codes(last_refuse) and len(admins_after_refuse) == 1,
    )

    def _r8b_revoke() -> dict[str, Any]:
        return api.gql_raw(
            casey,
            DOCUMENTS["revokeUnitAccessGrant"],
            {
                "input": {
                    "unitId": scratch_unit,
                    "accountId": scratch_last,
                    "version": {"expectedVersion": unit_version_of(casey, scratch_unit)},
                    **_key(key_of("revokeUnitAccessGrant", "race-scratch-revoke")),
                }
            },
        )

    def _r8b_redeem() -> dict[str, Any]:
        return api.gql_raw(
            riley,
            DOCUMENTS["redeemUnitInvite"],
            {
                "input": {
                    "inviteCode": str(scratch_invite["inviteCode"]),
                    **_key(key_of("redeemUnitInvite", "race-scratch-redeem")),
                }
            },
        )

    bodies_r8b = _race([_r8b_revoke, _r8b_redeem])
    r8b_rounds = [
        "revoke=" + (",".join(_codes(bodies_r8b[0])) or "W") + " redeem=" + (",".join(_codes(bodies_r8b[1])) or "W")
    ]
    for _round in range(2):
        # RESOURCE_BUSY is a retryable collision that wrote nothing: re-fire only the caller that has
        # no terminal answer, so the race decides on its conditionals, not on a transient collision.
        revoke_busy = (
            bool(_codes(bodies_r8b[0])) and not _won(bodies_r8b[0]) and "CONFLICT" not in _codes(bodies_r8b[0])
        )
        redeem_busy = (
            bool(_codes(bodies_r8b[1])) and not _won(bodies_r8b[1]) and "CONFLICT" not in _codes(bodies_r8b[1])
        )
        if not (revoke_busy or redeem_busy):
            break
        bodies_r8b = [
            (call() if busy else previous)
            for call, busy, previous in (
                (_r8b_revoke, revoke_busy, bodies_r8b[0]),
                (_r8b_redeem, redeem_busy, bodies_r8b[1]),
            )
        ]
        r8b_rounds.append(
            f"retry: revoke={','.join(_codes(bodies_r8b[0])) or 'W'} redeem={','.join(_codes(bodies_r8b[1])) or 'W'}"
        )
    riley_grant = str((_winner_data(bodies_r8b[1]).get("redeemUnitInvite") or {}).get("accountId") or "")
    revoke_accepted = _won(bodies_r8b[0])
    revoke_refused = "CONFLICT" in _codes(bodies_r8b[0])
    # the read-back is taken by a caller the outcome leaves holding a grant: unitAdmins requires an
    # active grant for the reader (unit_operations.py:1206), and the accepted branch has just
    # revoked casey's - riley, the redemption winner, is the witness there.
    r8b_reader = riley if revoke_accepted else casey
    admins_final = api.gql(r8b_reader, DOCUMENTS["unitAdmins"], {"unitId": scratch_unit})["unitAdmins"]["items"]
    admins_final_ids = sorted(str(row["accountId"]) for row in admins_final)
    # The two legal orders, each with its read-back: redemption first means the revoke was no longer
    # the last grant and landed; revoke-first means the last-grant CONFLICT stands and the grant row
    # survived the racing call untouched.
    if revoke_accepted:
        r8b_ok = admins_final_ids == sorted({riley_grant}) and bool(riley_grant)
        r8b_detail = (
            f"revoke accepted; admins read by the surviving grant (riley)={admins_final_ids}: "
            "redemption landed first, the revoke followed it, the grant set is exactly riley's"
        )
    elif revoke_refused:
        r8b_ok = admins_final_ids == sorted({scratch_last, riley_grant}) and bool(riley_grant)
        r8b_detail = (
            f"revoke CONFLICTed as the last grant; admins read by casey={admins_final_ids}: "
            "the grant survived the race, the grant set is exactly casey+riley"
        )
    else:
        r8b_ok, r8b_detail = False, f"revoke never reached a terminal answer: {' | '.join(r8b_rounds)}"
    verdict(
        "R8b Unit Admin grant revocation versus redemption",
        "revokeUnitAccessGrant(last grant) vs redeemUnitInvite(same Unit, same instant)",
        "exactly one of the two legal orders persists, matching the revoke's own answer; loser wrote nothing",
        f"{r8b_detail}; {' | '.join(r8b_rounds)}",
        r8b_ok,
    )

    # ---- the race-day event: the board the timing races share --------------------------------
    now = dt.datetime.now(dt.timezone.utc)
    race_start = (now + dt.timedelta(minutes=4)).replace(second=0, microsecond=0)
    race_end = race_start + dt.timedelta(minutes=5)
    race_event = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    unit_campaign,
                    f"Race day {ctx['dataId']}",
                    race_start.isoformat(),
                    race_end.isoformat(),
                    we_owe_enabled=False,
                    idempotency_key=key_of("createShowAndSell", "race-event"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["raceEventId"] = race_event
    # name the board in the run log so a stopped attempt's residue is enumerable by hand
    print(f"[limits-race] race event {race_event}")
    race_view = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": race_event})["showAndSell"]
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                race_event,
                # (ocr finding) 3 units, not 2: the R5 pair still has exactly one winner (two 2-unit
                # sales, only one fits), and the leftover unit leaves the R7 1-unit contender genuinely
                # eligible at the fire — a two-unit allocation would make that pair a stock refusal,
                # not the version race it claims.
                [(products[1], 3)],
                int(race_view["version"]),
                idempotency_key=key_of("assignShowAndSellInventory", "race-event"),
            )
        },
    )
    race_slot = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    race_event,
                    _event_version(alex, race_event),
                    race_start.isoformat(),
                    race_end.isoformat(),
                    1,
                    label="Race gate",
                    idempotency_key=key_of("upsertShowAndSellSlot", "race-gate"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )

    # ---- R2: final slot capacity (two candidates, one seat) -----------------------------------
    def race_signup(step: str, campaign_id: str, profile_id: str) -> dict[str, Any]:
        return api.gql_raw(
            morgan,
            stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
            {
                "input": stage3.signup_input(
                    race_event,
                    race_slot,
                    campaign_id,
                    profile_id,
                    idempotency_key=key_of("signupScoutForShowAndSellSlot", step),
                )
            },
        )

    bodies_r2 = _race(
        [
            lambda: race_signup("race-signup-a", avery_campaign, avery_profile),
            lambda: race_signup("race-signup-b", blake_campaign, blake_profile),
        ]
    )
    board_r2 = [
        row
        for row in api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
            {"showAndSellId": race_event, "page": {"limit": 10}},
        )["showAndSellSignups"]["items"]
        if str(row.get("status")) == "ACTIVE"
    ]
    winners_r2 = sum(1 for body in bodies_r2 if _won(body))
    verdict(
        "R2 final slot capacity",
        "signupScoutForShowAndSellSlot x2 (capacity 1)",
        "exactly one winner; exactly one ACTIVE row",
        f"{winners_r2} winners, {len(board_r2)} ACTIVE rows [{_outcome(bodies_r2)}]",
        winners_r2 == 1 and len(board_r2) == 1,
    )
    if len(board_r2) != 1:
        raise AssertionError(f"the capacity race left {len(board_r2)} ACTIVE rows; the later races need one")
    winner_row = board_r2[0]
    loser_profile, loser_campaign = (
        (blake_profile, blake_campaign)
        if str(winner_row["profileId"]) == avery_profile
        else (avery_profile, avery_campaign)
    )

    # ---- R4: cancellation versus signup (the released seat is the prize) ----------------------
    bodies_r4 = _race(
        [
            lambda: api.gql_raw(
                morgan,
                stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                {
                    "input": stage3.cancel_signup_input(
                        race_event,
                        race_slot,
                        str(winner_row["profileId"]),
                        int(winner_row["version"]),
                        idempotency_key=key_of("cancelShowAndSellSignup", "race"),
                    )
                },
            ),
            lambda: race_signup("race-signup-c", loser_campaign, loser_profile),
        ]
    )
    board_r4 = [
        row
        for row in api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
            {"showAndSellId": race_event, "page": {"limit": 10}},
        )["showAndSellSignups"]["items"]
        if str(row.get("status")) == "ACTIVE"
    ]
    cancel_won = _won(bodies_r4[0])
    verdict(
        "R4 cancellation versus signup",
        "cancelShowAndSellSignup vs signupScoutForShowAndSellSlot (same seat)",
        "cancel always lands; never more than one ACTIVE row for a capacity-1 seat",
        f"cancel={'W' if cancel_won else _codes(bodies_r4[0])}, signup={'W' if _won(bodies_r4[1]) else _codes(bodies_r4[1])}, {len(board_r4)} ACTIVE",
        cancel_won and len(board_r4) <= 1,
    )
    if not board_r4:
        # The coherent "cancel first, racer refused" branch leaves the seat empty; the later
        # races (work, sales, finalization) need a Scout on the board, so the lane puts one
        # back through the ordinary signup path, marked as a repair rather than a race.  It
        # must be the profile that never held this slot: a cancelled signup stays history and
        # the same (profile, slot) pair can never be signed up again.
        api.gql(
            morgan,
            stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
            {
                "input": stage3.signup_input(
                    race_event,
                    race_slot,
                    loser_campaign,
                    loser_profile,
                    idempotency_key=key_of("signupScoutForShowAndSellSlot", "race-signup-repair"),
                )
            },
        )

    # ---- R5: last-unit sales (two table sales against a two-unit allocation) ------------------
    _wait_until(race_start + dt.timedelta(seconds=40))
    before_r5 = _positions(alex, unit_campaign)
    race_version = _event_version(alex, race_event)

    def table_sale(step: str) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": _sale_input(
                    race_event,
                    (race_start + dt.timedelta(minutes=1)).isoformat(),
                    products[1],
                    2,
                    f"Race buyer {step}",
                    race_version,
                    key_of("createShowAndSellSale", step),
                )
            },
        )

    bodies_r5 = _race([lambda: table_sale("sale-a"), lambda: table_sale("sale-b")])
    after_r5 = _positions(alex, unit_campaign)
    allocations_r5 = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": race_event},
    )["eventInventoryAllocations"]["items"]
    allocation_r5 = next(row for row in allocations_r5 if str(row["productId"]) == products[1])
    winners_r5 = sum(1 for body in bodies_r5 if _won(body))
    sale_winner = next((_winner_data(body).get("createShowAndSellSale") or {} for body in bodies_r5 if _won(body)), {})
    ctx["raceSaleCents"] = int((sale_winner.get("sale") or {}).get("totalCents") or 0)
    sold_delta = int(after_r5[products[1]]["soldInPossessionQty"]) - int(before_r5[products[1]]["soldInPossessionQty"])
    physical_delta_r5 = int(before_r5[products[1]]["kernelPhysicalQty"]) - int(
        after_r5[products[1]]["kernelPhysicalQty"]
    )
    verdict(
        "R5 last-unit sales",
        "createShowAndSellSale x2 (immediateQty 2 against allocated 3: exactly one 2-unit sale fits)",
        "exactly one winner; allocation soldQty=2 remainingQty=1; physical -2 exactly",
        f"{winners_r5} winners; sold={allocation_r5['soldQty']} remaining={allocation_r5['remainingQty']} physical -{physical_delta_r5} [{_outcome(bodies_r5)}]",
        winners_r5 == 1
        and int(allocation_r5["soldQty"]) == 2
        and int(allocation_r5["remainingQty"]) == 1
        and physical_delta_r5 == 2,
        f"cash cents {ctx['raceSaleCents']}; soldInPossession delta {sold_delta}",
    )

    # ---- confirmed work while the event is open: finalize's precondition ----------------------
    active_row = next(
        row
        for row in api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
            {"showAndSellId": race_event, "page": {"limit": 10}},
        )["showAndSellSignups"]["items"]
        if str(row.get("status")) == "ACTIVE"
    )
    work = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                race_event,
                _event_version(alex, race_event),
                [(race_slot, str(active_row["profileId"]), 3)],
                idempotency_key=key_of("confirmShowAndSellWork", "race"),
            )
        },
    )["confirmShowAndSellWork"]
    rows.append(
        {
            "acceptance": "AUTH-U-01",
            "field": "confirmShowAndSellWork (open race event)",
            "actor": "alex",
            "expected": "answer",
            "observed": "answer",
            "pass": True,
            "detail": str(work)[:120],
        }
    )

    # ---- R7: finalization versus source changes (the finalized board is the prize) ------------
    _wait_until(race_end + dt.timedelta(seconds=25))
    race_view = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": race_event})["showAndSell"]
    returns = [
        {
            "productId": product_id,
            "actualQty": int(
                next((a["remainingQty"] for a in race_view["allocations"] if str(a["productId"]) == product_id), 0)
            ),
        }
        for product_id in race_view["productIds"]
    ]

    def finalize_call(step: str) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["finalizeShowAndSell"],
            {
                "input": _finalize_input(
                    race_event,
                    returns,
                    int(ctx.get("raceSaleCents") or 0),
                    _event_version(alex, race_event),
                    key_of("finalizeShowAndSell", step),
                )
            },
        )

    # The contending change is a sale with saleAt INSIDE the interval: at the firing instant both
    # callers are eligible (the event closed but is not finalized; the sale window is the event's own),
    # so this pair races on the event version itself, not on a state guard one caller had already
    # forfeited. The allocation row carries the winner's write and the loser's silence.
    def _race_allocation(product_id: str) -> dict[str, Any]:
        rows = api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
            {"unitCampaignId": unit_campaign, "showAndSellId": race_event},
        )["eventInventoryAllocations"]["items"]
        return next(row for row in rows if str(row["productId"]) == str(product_id))

    sold_base = int(_race_allocation(products[1])["soldQty"])
    bodies_r7 = _race(
        [
            lambda: finalize_call("race-finalize"),
            lambda: api.gql_raw(
                alex,
                RACE_DOCUMENTS["createShowAndSellSale"],
                {
                    "input": _sale_input(
                        race_event,
                        (race_start + dt.timedelta(minutes=2)).isoformat(),
                        products[1],
                        1,
                        "Race contending sale",
                        _event_version(alex, race_event),
                        key_of("createShowAndSellSale", "race-contend"),
                    )
                },
            ),
        ]
    )
    finalize_won, sale_won = _won(bodies_r7[0]), _won(bodies_r7[1])

    def _loser_refusal(body: dict[str, Any]) -> tuple[str, bool]:
        """How a losing caller is refused, in its own words.

        A loser that read its version BEFORE the winner landed answers CONFLICT on the moved
        version. A loser whose version read happened after the winner landed (each racing
        thread reads the live version when it starts) answers the moved-plan guard instead -
        INVALID_INPUT naming the plan the race made stale. Both refusals are the same proof:
        the pair serializes and the loser's write never lands. Anything else - a second
        success, or a refusal that names neither moved version nor moved plan - fails.
        """
        codes = _codes(body)
        message = ((body.get("errors") or [{}])[0].get("message") or "")[:160]
        refused = bool(codes) and all(code in ("CONFLICT", "INVALID_INPUT") for code in codes)
        names_move = any(
            needle in message.lower()
            for needle in (
                # the event-state guard: finalize landed during the loser's read, so the event is
                # FINALIZED when the sale's own state check runs (EVENT_STATE_REFUSES_SALE)
                "pooled sales are entered while an event is active",
                "changed since you read it",  # the version guard, in the product's sentence
                "needs confirmed work",  # pool guard against the moved participants
                "unassigned cent",  # rounding guard against the moved pool
                # the cash guard against a plan the race moved: a sale that landed first
                # changes the pool the finalize plan was computed from (CASH-04)
                "cash discrepancy",
                # the stock-variance guard against moved allocation, in the product's own
                # full sentence (FIN-03) - a bare word like "reason" would match any
                # INVALID_INPUT that merely mentions one
                "changes stock only through a linked stock-only adjustment with a reason",
                # the same moved-allocation guard from the other side (INV-03): the race moved
                # stock under the finalize plan and the plan's stock delta now needs a link
                "reason is required with a stock-only adjustment",
                "released",  # the allocation guard: finalize released what the sale would sell
                "no longer",
                # the platform's own concurrency CONFLICT sentence (mutations.py conflict
                # helper): the version guard speaking directly, the plainest moved-version
                # answer a loser can give
                "the resource changed underneath this request",
            )
        )
        return (f"{','.join(codes)} [{message}]", refused and (bool(codes) and names_move))

    finalize_answer, finalize_ok = ("W", True) if finalize_won else _loser_refusal(bodies_r7[0])
    sale_answer_r7, sale_ok = ("W", True) if sale_won else _loser_refusal(bodies_r7[1])
    verdict(
        "R7 finalization versus source changes",
        "finalizeShowAndSell vs createShowAndSellSale (saleAt inside the interval; both callers eligible at the fire)",
        "exactly one lands; the other is refused before writing - CONFLICT on the moved version or the moved-plan guard on a plan the race made stale",
        f"finalize={finalize_answer}, sale={sale_answer_r7}",
        ((finalize_won and not sale_won and sale_ok) or (sale_won and not finalize_won and finalize_ok))
        and (finalize_won != sale_won),
        "the pair serializes on the event version: the loser's write never lands",
    )
    sale_answer = _winner_data(bodies_r7[1]).get("createShowAndSellSale") or {}
    sale_cents = int((sale_answer.get("sale") or {}).get("totalCents") or 0)
    sold_after_race = int(_race_allocation(products[1])["soldQty"])
    if sale_won:
        persisted_ok, persisted_detail = (
            sold_after_race == sold_base + 1,
            (f"soldQty {sold_base}->{sold_after_race}: the sale is the winner's persisted write"),
        )
    else:
        persisted_ok, persisted_detail = (
            sold_after_race == sold_base,
            (f"soldQty {sold_after_race}: the refused sale wrote nothing (zero-partial witness)"),
        )
    verdict(
        "R7 finalization versus source changes",
        "persisted winner and absent loser write after the race",
        "soldQty moved by exactly the winner's one item, or not at all",
        persisted_detail,
        persisted_ok,
    )
    if not finalize_won:
        # The sale won the version; the lane still owes finalize's authorized answer, recomputed
        # against the post-sale state (returns from the current allocation rows, cash including the
        # winning sale's cents) - the stale-source guard refuses the pre-race plan, and that is R7's
        # other half.
        stale = finalize_call("race-finalize-stale")
        verdict(
            "R7 finalization versus source changes",
            "finalizeShowAndSell with the pre-race plan after the sale moved stock",
            "refused: the read event version no longer matches",
            ",".join(_codes(stale)) if not _won(stale) else "W (the stale plan answered - version guard not proven)",
            not _won(stale),
        )
        fresh_view = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": race_event})[
            "showAndSell"
        ]
        fresh_returns = [
            {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])} for a in fresh_view["allocations"]
        ]
        retry = api.gql_raw(
            alex,
            RACE_DOCUMENTS["finalizeShowAndSell"],
            {
                "input": _finalize_input(
                    race_event,
                    fresh_returns,
                    int(ctx.get("raceSaleCents") or 0) + sale_cents,
                    _event_version(alex, race_event),
                    key_of("finalizeShowAndSell", "race-finalize-retry"),
                )
            },
        )
        finalize_won = _won(retry)
        verdict(
            "R7 finalization versus source changes",
            "finalizeShowAndSell retry recomputed against the post-sale state",
            "answer",
            ",".join(_codes(retry)) if not finalize_won else "W",
            finalize_won,
        )
    finalized = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": race_event})["showAndSell"]
    verdict(
        "R7 finalization versus source changes",
        "event state after the finalization race",
        "FINALIZED",
        str(finalized["status"]),
        str(finalized["status"]) == "FINALIZED",
    )
    # A sale after the interval is a source change the finalized board must refuse while it is still
    # FINALIZED - taken before the reopen, so the guard under test is the finalized event's own, not
    # the reopened one; the saleAt is past endAt. The zero-partial-writes half rides on the allocation
    # read, not on the error code.
    allocation_pre_late = _race_allocation(products[1])
    late_sale = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": _sale_input(
                race_event,
                (race_end + dt.timedelta(minutes=1)).isoformat(),
                products[1],
                1,
                "Race buyer late",
                _event_version(alex, race_event),
                key_of("createShowAndSellSale", "race-late"),
            )
        },
    )
    allocations_late = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": race_event},
    )["eventInventoryAllocations"]["items"]
    allocation_late = next(row for row in allocations_late if str(row["productId"]) == products[1])
    verdict(
        "R7 finalization versus source changes",
        "createShowAndSellSale after finalization, before any reopen",
        "refused (finalized event refuses source changes) or draft-only; allocation row unmoved",
        f"{','.join(_codes(late_sale)) or ('draftOnly=' + str(_winner_data(late_sale).get('createShowAndSellSale', {}).get('draftOnly')))}; sold={allocation_late['soldQty']}",
        (
            (not _won(late_sale) and bool(_codes(late_sale)))
            or bool(_winner_data(late_sale).get("createShowAndSellSale", {}).get("draftOnly"))
        )
        # the late sale must change nothing on the allocation: bracket the attempt with a read,
        # compare against that (the row carries whatever R7, the sale-won branch, and the
        # approval's own stock release left), never an arithmetic model of it (measured at
        # w190sec-1209210515-df84: the released board answered remainingQty 0 where the model said 1).
        and int(allocation_late["soldQty"]) == int(allocation_pre_late["soldQty"])
        and int(allocation_late["remainingQty"]) == int(allocation_pre_late["remainingQty"]),
        f"soldQty {allocation_pre_late['soldQty']}->{allocation_late['soldQty']}, remainingQty "
        f"{allocation_pre_late['remainingQty']}->{allocation_late['remainingQty']} (the sale changed nothing)",
    )
    if str(finalized["status"]) == "FINALIZED":
        reopened = api.gql(
            alex,
            RACE_DOCUMENTS["reopenShowAndSell"],
            {
                "input": {
                    "showAndSellId": race_event,
                    "reason": "WORK-190 race lane: race-day event is fixture material, not a live approval",
                    "version": {"expectedVersion": int(finalized["version"])},
                    **_key(key_of("reopenShowAndSell", "race")),
                }
            },
        )["reopenShowAndSell"]
        rows.append(
            {
                "acceptance": "AUTH-U-01",
                "field": "reopenShowAndSell",
                "actor": "alex",
                "expected": "answer",
                "observed": str(reopened["event"]["status"]),
                "pass": str(reopened["event"]["status"]) == "REOPENED",
                "detail": race_event,
            }
        )

    # ---- R3: membership removal versus signup -------------------------------------------------
    slot_open = str(ctx["progress"]["slots"][1]["slotId"])

    def r3_signup() -> dict[str, Any]:
        return api.gql_raw(
            morgan,
            stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
            {
                "input": stage3.signup_input(
                    main_event,
                    slot_open,
                    blake_campaign,
                    blake_profile,
                    idempotency_key=key_of("signupScoutForShowAndSellSlot", "race-membership"),
                )
            },
        )

    bodies_r3 = _race(
        [
            lambda: api.gql_raw(
                alex,
                DOCUMENTS["removeUnitCampaignMembership"],
                {
                    "input": stage2.remove_membership_input(
                        unit_campaign,
                        blake_campaign,
                        int(membership2.get("version") or 1),
                        1,
                        idempotency_key=key_of("removeUnitCampaignMembership", "race"),
                    )
                },
            ),
            r3_signup,
        ]
    )
    remove_won, signup_won = _won(bodies_r3[0]), _won(bodies_r3[1])
    if signup_won:
        ctx["raceMainSignup"] = {"slotId": slot_open, "profileId": blake_profile, "campaignId": blake_campaign}
    if remove_won:
        ctx["membership2Removed"] = True
    board_after_r3 = api.gql(
        alex, stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"], {"showAndSellId": main_event, "page": {"limit": 25}}
    )["showAndSellSignups"]["items"]
    blake_rows = sum(
        1 for row in board_after_r3 if str(row.get("profileId")) == blake_profile and str(row.get("status")) == "ACTIVE"
    )
    verdict(
        "R3 membership removal versus signup",
        "removeUnitCampaignMembership vs signupScoutForShowAndSellSlot (same roster row)",
        "never both refused; at most one ACTIVE signup for the removed Scout",
        f"remove={'W' if remove_won else _codes(bodies_r3[0])}, signup={'W' if signup_won else _codes(bodies_r3[1])}, {blake_rows} ACTIVE rows",
        remove_won != signup_won and blake_rows <= 1,
    )


def race_teardown(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Take the race lane back: race-day rows first, then the standard slice teardown."""
    from tests.e2e import show_sell_stage3_lane as lane3

    census = residue_census(tokens, ctx)
    data_id = str(ctx["dataId"])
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
    cleanup.extend(lane3.teardown(tokens["alex"], tokens["morgan"], ctx["lane"], ctx.get("progress") or {}))
    tokens_for_sweep = (
        sweep_tokens(ctx["lane"], ctx.get("progress") or {})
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
    return {
        "exitCode": code,
        "rows": cleanup,
        "classes": classes,
        "unproven": _sweep_gate(classes, blocked, code, census, cleanup)["unproven"],
        "verdict": _sweep_gate(classes, blocked, code, census, cleanup)["verdict"],
    }


# ---------------------------------------------------------------------------------------------
# Leaf 6.3.4 — the idempotency lane: the same key replays its answer; changed content under that
# key is refused INVALID_INPUT and writes nothing.
# ---------------------------------------------------------------------------------------------


def run_idemp_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
    """§6.3.4: retry createUnit, invite redemption, assignment, sale, fulfillment and finalization."""
    os.environ.setdefault("TEST_QA_SHOW_SELL_BASE_URL", app)
    if not os.environ.get("TEST_USER_POOL_CLIENT_ID", "").strip():
        captured = capture_deployed_app_config(app)
        os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    tokens = {persona: lane_sign_in(fixture) for persona, fixture in PERSONA_IDS.items()}
    _TOKENS.update(tokens)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    # Bound at both ends: a newer Deploy Dev publishing mid-lane must be visible, not stamped over.
    deployment_start = deployment_identity(app)
    census_before = census(tokens)
    ctx: dict[str, Any] = {"raceKeys": []}

    def key_of(operation: str, step: str) -> str:
        ctx["raceKeys"].append((operation, step))
        return stage3.idempotency_key_for(operation, str(ctx["dataId"]), step)

    rows: list[dict[str, Any]] = []

    def verdict(field: str, expected: str, observed: str, ok: bool, detail: str = "") -> None:
        ok = ok is True  # round-nine gate: pass is a boolean; a slipped positional never rides on truthiness
        rows.append(
            {
                "acceptance": "IDEM-6.3.4",
                "field": field,
                "actor": "same key / changed content",
                "expected": expected,
                "observed": observed,
                "pass": ok,
                "detail": detail[:200],
            }
        )

    try:
        build_slice(tokens, ctx)
        _idemp_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/idemp",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "notRun": [item for item in RECORD_NOT_RUN_BASE if "idempotency" not in item]
            + [
                "the operating-limit boundaries (leaf 6.4.1) and the scripted product review (leaf 6.4.2), later orders on this card"
            ],
        }
        if not keep:
            record["cleanup"] = race_teardown(tokens, ctx)
            if record.get("cleanup"):
                record["postTeardown"] = post_teardown_read_back(tokens, ctx)
        record["censusBefore"] = census_before
        record["censusAfter"] = census(tokens)
        record["canaryDisturbed"] = (not keep) and bool(
            census_differences(record["censusBefore"], record["censusAfter"])
        )
    except Exception:
        try:
            print("[stage6-security] crash path: release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = race_teardown(tokens, ctx)
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:  # noqa: BLE001
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "idemp.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "idemp.md", record)
    return record


def _idemp_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[str, str], str],
) -> None:
    """One original write per operation (the build already made it), then its replay and its
    changed-content twin; the read-back after each pair proves the changed attempt wrote nothing."""
    alex, morgan, casey = tokens["alex"], tokens["morgan"], tokens["casey"]
    data_id = str(ctx["dataId"])
    unit_number = int(data_id.split("-")[1])
    unit_campaign, main_event = str(ctx["unitCampaignId"]), str(ctx["showAndSellId"])
    products = list(ctx["products"])
    order_ctx = ctx["order"]

    def idem(op: str, step: str) -> dict[str, Any]:
        return _key(key_of(op, step))

    # ---- createUnit -------------------------------------------------------------------------
    unit_input = {
        "unitType": UNIT_TYPE,
        "unitNumber": unit_number,
        "city": UNIT_CITY,
        "state": UNIT_STATE,
        "displayName": f"Stage 6 security {data_id}",
        "timezone": stage3.UNIT_TIMEZONE,
        "idempotency": {"idempotencyKey": stage3.idempotency_key_for("createUnit", data_id, "unit")},
    }
    replay = api.gql_raw(alex, SETUP_DOCUMENTS["createUnit"], {"input": unit_input})
    replay_unit = str((_winner_data(replay).get("createUnit") or {}).get("unit", {}).get("unitId") or "")
    verdict(
        "createUnit identical replay",
        "the original answer, one Unit",
        f"unitId match={replay_unit == str(ctx['unitId'])}",
        _won(replay) and replay_unit == str(ctx["unitId"]),
        json.dumps(replay.get("errors") or replay.get("data") or {})[:180],
    )
    units_before = len(
        api.gql(alex, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["myUnits"], {"page": {"limit": 100}})["myUnits"]["items"]
    )
    changed = api.gql_raw(
        alex,
        SETUP_DOCUMENTS["createUnit"],
        {"input": {**unit_input, "displayName": f"Stage 6 security {data_id} changed"}},
    )
    units_after = len(
        api.gql(alex, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["myUnits"], {"page": {"limit": 100}})["myUnits"]["items"]
    )
    verdict(
        "createUnit changed content, same key",
        "INVALID_INPUT; no second Unit",
        f"{_codes(changed)}; units {units_before}->{units_after}",
        _codes(changed) == ["INVALID_INPUT"] and units_before == units_after,
        json.dumps(changed.get("errors") or changed.get("data") or {})[:180],
    )

    # ---- redeemUnitInvite ---------------------------------------------------------------------
    # (ocr finding) the admin baseline is read before the replay is sent: a baseline read after
    # it would compare two post-replay states and could never witness a replay-caused grant.
    admins_before = api.gql(alex, DOCUMENTS["unitAdmins"], {"unitId": ctx["unitId"]})["unitAdmins"]["items"]
    replay = api.gql_raw(
        casey,
        DOCUMENTS["redeemUnitInvite"],
        {
            "input": {
                "inviteCode": str(ctx["invites"]["redeemed"]),
                **_key(stage3.idempotency_key_for("redeemUnitInvite", data_id, "casey")),
            }
        },
    )
    grant = _winner_data(replay).get("redeemUnitInvite") or {}
    verdict(
        "redeemUnitInvite identical replay",
        "the original grant, no second admin",
        f"accountId match={str(grant.get('accountId') or '') == str(ctx['caseyAccountId'])}",
        _won(replay) and str(grant.get("accountId") or "") == str(ctx["caseyAccountId"]),
    )
    # The redemption half of the idempotency contract, per §API 3.1 as ruled on this card: the key is
    # scoped to actor + operation + resource scope, and for redemption the content IS the scope (the
    # inviteCode). Changed-content INVALID_INPUT is therefore unreachable here by design — a different
    # code is a different key — and the evidence the card asks for instead is (a) identical content
    # replays the original grant with no second consume and no second adminCount increment, and
    # (b) no cross-scope replay: a different code runs in its own scope, and a consumed code under a
    # fresh key is not the cached first grant. The INVALID_INPUT half stays asserted on the mutations
    # whose scope is stable while content varies (createUnit, assignment, sale, fulfillment,
    # finalization — all above/below in this record).
    replay_admins = api.gql(alex, DOCUMENTS["unitAdmins"], {"unitId": ctx["unitId"]})["unitAdmins"]["items"]
    verdict(
        "redeemUnitInvite identical replay: no second grant",
        "adminCount unchanged across the identical replay",
        f"admins {len(admins_before)}->{len(replay_admins)}",
        len(admins_before) == len(replay_admins),
    )
    changed = api.gql_raw(
        casey,
        DOCUMENTS["redeemUnitInvite"],
        {
            "input": {
                "inviteCode": str(ctx["invites"]["active"]),
                **_key(stage3.idempotency_key_for("redeemUnitInvite", data_id, "casey")),
            }
        },
    )
    admins_after = api.gql(alex, DOCUMENTS["unitAdmins"], {"unitId": ctx["unitId"]})["unitAdmins"]["items"]
    invites_after_scope = api.gql(alex, DOCUMENTS["unitInvites"], {"unitId": ctx["unitId"]})["unitInvites"]["items"]
    active_still_listed = any(
        str(row.get("inviteCode") or "") == str(ctx["invites"]["active"]) for row in invites_after_scope
    )
    grant2 = _winner_data(changed).get("redeemUnitInvite") or {}
    verdict(
        "redeemUnitInvite same key under a different inviteCode (the scope moves with the code)",
        "the redemption runs in the second code's scope — that invite stops answering as unused — and no second grant moves adminCount",
        f"codes={_codes(changed)}; second code still active={active_still_listed}; admins {len(admins_before)}->{len(admins_after)}",
        (not active_still_listed)
        and bool(grant2)
        and str(grant2.get("accountId") or "") == str(ctx["caseyAccountId"])
        and len(admins_before) == len(admins_after),
        "a replay of the cached first answer would leave the second invite unused; the consume is the scope's own witness",
    )
    consumed_replay = api.gql_raw(
        casey,
        DOCUMENTS["redeemUnitInvite"],
        {
            "input": {
                "inviteCode": str(ctx["invites"]["redeemed"]),
                **_key(stage3.idempotency_key_for("redeemUnitInvite", data_id, "casey-consumed")),
            }
        },
    )
    admins_after_consumed = api.gql(alex, DOCUMENTS["unitAdmins"], {"unitId": ctx["unitId"]})["unitAdmins"]["items"]
    verdict(
        "redeemUnitInvite consumed code under a fresh key (no cross-scope replay)",
        "the shipped consumed-answer: NOT_FOUND for the invite's own scope, no grant in the data, "
        "and the admin grant SET unchanged (a key cache replaying the original grant is the named regression)",
        f"codes={','.join(_codes(consumed_replay)) or 'W'}; data grant={(_winner_data(consumed_replay).get('redeemUnitInvite') or {}).get('accountId')!r}; admins {sorted(str(r['accountId']) for r in admins_after)}->{sorted(str(r['accountId']) for r in admins_after_consumed)}",
        _codes(consumed_replay) == ["NOT_FOUND"]
        and (_winner_data(consumed_replay).get("redeemUnitInvite") or {}).get("accountId") is None
        and sorted(str(r["accountId"]) for r in admins_after)
        == sorted(str(r["accountId"]) for r in admins_after_consumed),
        json.dumps(consumed_replay.get("errors") or consumed_replay.get("data") or {})[:180],
    )

    # ---- assignShowAndSellInventory -----------------------------------------------------------
    replay = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                main_event,
                [(p, 2) for p in products],
                1,
                idempotency_key=stage3.idempotency_key_for(
                    "assignShowAndSellInventory", data_id, str(ctx["progress"]["assignStep"])
                ),
            )
        },
    )
    alloc = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": main_event},
    )["eventInventoryAllocations"]["items"]
    verdict(
        "assignShowAndSellInventory identical replay",
        "the original answer; allocations still 2 per product",
        f"allocated={[int(a['allocatedQty']) for a in alloc]}",
        _won(replay) and all(int(a["allocatedQty"]) == 2 for a in alloc),
    )
    changed = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                main_event,
                [(p, 3) for p in products],
                _event_version(alex, main_event),
                idempotency_key=stage3.idempotency_key_for(
                    "assignShowAndSellInventory", data_id, str(ctx["progress"]["assignStep"])
                ),
            )
        },
    )
    alloc = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": main_event},
    )["eventInventoryAllocations"]["items"]
    verdict(
        "assignShowAndSellInventory changed content (qty 3), same key",
        "INVALID_INPUT; allocations unmoved",
        f"{_codes(changed)}; allocated={[int(a['allocatedQty']) for a in alloc]}",
        _codes(changed) == ["INVALID_INPUT"] and all(int(a["allocatedQty"]) == 2 for a in alloc),
    )

    # ---- createOrder (the custody sale) --------------------------------------------------------
    replay = api.gql_raw(
        morgan,
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                str(ctx["profileId"]),
                str(ctx["scoutCampaignId"]),
                products[0],
                2,
                "Security Probe Buyer",
                idempotency_key=stage3.idempotency_key_for("createOrder", data_id, "sale"),
            )
        },
    )
    replay_order = str((_winner_data(replay).get("createOrder") or {}).get("orderId") or "")
    orders_before = api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
        {"unitCampaignId": unit_campaign, "campaignId": str(ctx["scoutCampaignId"])},
    )["unitScoutCampaignOrders"]["items"]
    verdict(
        "createOrder identical replay",
        "the original Order, no second row",
        f"orderId match={replay_order == str(order_ctx['orderId'])}",
        _won(replay) and replay_order == str(order_ctx["orderId"]),
    )
    changed = api.gql_raw(
        morgan,
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                str(ctx["profileId"]),
                str(ctx["scoutCampaignId"]),
                products[0],
                1,
                "Security Probe Buyer changed",
                idempotency_key=stage3.idempotency_key_for("createOrder", data_id, "sale"),
            )
        },
    )
    orders_after = api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
        {"unitCampaignId": unit_campaign, "campaignId": str(ctx["scoutCampaignId"])},
    )["unitScoutCampaignOrders"]["items"]
    verdict(
        "createOrder changed content (qty 1), same key",
        "INVALID_INPUT; no second Order",
        f"{_codes(changed)}; orders {len(orders_before)}->{len(orders_after)}",
        _codes(changed) == ["INVALID_INPUT"] and len(orders_before) == len(orders_after),
    )

    # ---- fulfillIndividualOrderLine ------------------------------------------------------------
    fulfil_key = stage3.idempotency_key_for("fulfillIndividualOrderLine", data_id, "fulfil")
    replay = api.gql_raw(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["fulfillIndividualOrderLine"],
        {
            "input": stage2.fulfill_input(
                str(order_ctx["orderId"]), str(order_ctx["lineItemId"]), 1, 0, idempotency_key=fulfil_key
            )
        },
    )
    repl_fill = (_winner_data(replay).get("fulfillIndividualOrderLine") or {}).get("fulfillment") or {}
    verdict(
        "fulfillIndividualOrderLine identical replay",
        "the original fulfillment, no second record",
        f"fulfillmentId match={str(repl_fill.get('fulfillmentId') or '') == str(order_ctx['fulfillmentId'])}",
        _won(replay) and str(repl_fill.get("fulfillmentId") or "") == str(order_ctx["fulfillmentId"]),
    )
    fills_before = api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": order_ctx["orderId"]})[
        "orderFulfillments"
    ]["items"]
    changed = api.gql_raw(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["fulfillIndividualOrderLine"],
        {
            "input": stage2.fulfill_input(
                str(order_ctx["orderId"]), str(order_ctx["lineItemId"]), 2, 0, idempotency_key=fulfil_key
            )
        },
    )
    fills_after = api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": order_ctx["orderId"]})[
        "orderFulfillments"
    ]["items"]
    verdict(
        "fulfillIndividualOrderLine changed content (qty 2), same key",
        "INVALID_INPUT; no second fulfillment record",
        f"{_codes(changed)}; records {len(fills_before)}->{len(fills_after)}",
        _codes(changed) == ["INVALID_INPUT"] and len(fills_before) == len(fills_after),
    )

    # ---- finalizeShowAndSell: its own race-day event -------------------------------------------
    now = dt.datetime.now(dt.timezone.utc)
    race_start = (now + dt.timedelta(minutes=4)).replace(second=0, microsecond=0)
    race_end = race_start + dt.timedelta(minutes=5)
    idem_event = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    unit_campaign,
                    f"Idemp day {data_id}",
                    race_start.isoformat(),
                    race_end.isoformat(),
                    we_owe_enabled=False,
                    idempotency_key=key_of("createShowAndSell", "idem-event"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["raceEventId"] = idem_event
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                idem_event, [(products[1], 2)], 1, idempotency_key=key_of("assignShowAndSellInventory", "idem-assign")
            )
        },
    )
    idem_slot = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    idem_event,
                    _event_version(alex, idem_event),
                    race_start.isoformat(),
                    race_end.isoformat(),
                    1,
                    label="Idemp shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "idem-slot"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                idem_event,
                idem_slot,
                str(ctx["scoutCampaignId"]),
                str(ctx["profileId"]),
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "idem-signup"),
            )
        },
    )
    _wait_until(race_start + dt.timedelta(seconds=40))
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                idem_event,
                _event_version(alex, idem_event),
                [(idem_slot, str(ctx["profileId"]), 3)],
                idempotency_key=key_of("confirmShowAndSellWork", "idem-work"),
            )
        },
    )
    _wait_until(race_end + dt.timedelta(seconds=25))
    view = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": idem_event})["showAndSell"]
    finalize_body = {
        "showAndSellId": idem_event,
        "returns": [
            {
                "productId": pid,
                "actualQty": int(
                    next((a["remainingQty"] for a in view["allocations"] if str(a["productId"]) == pid), 0)
                ),
            }
            for pid in view["productIds"]
        ],
        "cash": {"actualCashCents": 0},
        "roundingAssignments": [],
        "version": {"expectedVersion": int(view["version"])},
        "idempotency": {"idempotencyKey": key_of("finalizeShowAndSell", "idem-final")},
    }
    first = api.gql_raw(alex, RACE_DOCUMENTS["finalizeShowAndSell"], {"input": finalize_body})
    finalization_id = str(
        ((_winner_data(first).get("finalizeShowAndSell") or {}).get("finalization") or {}).get("finalizationId") or ""
    )
    verdict(
        "finalizeShowAndSell first answer", "answer", f"finalizationId={finalization_id[:8]}", bool(finalization_id)
    )
    replay = api.gql_raw(alex, RACE_DOCUMENTS["finalizeShowAndSell"], {"input": finalize_body})
    replay_fid = str(
        ((_winner_data(replay).get("finalizeShowAndSell") or {}).get("finalization") or {}).get("finalizationId") or ""
    )
    finals = api.gql(alex, DOCUMENTS["showAndSellFinalizations"], {"showAndSellId": idem_event})[
        "showAndSellFinalizations"
    ]["items"]
    verdict(
        "finalizeShowAndSell identical replay",
        "the original finalization, exactly one version",
        f"finalizationId match={replay_fid == finalization_id}; versions={len(finals)}",
        replay_fid == finalization_id and len(finals) == 1,
    )
    changed_body = {
        **finalize_body,
        "cash": {"actualCashCents": 1, "discrepancyExplanation": "changed-content idempotency probe"},
    }
    changed = api.gql_raw(alex, RACE_DOCUMENTS["finalizeShowAndSell"], {"input": changed_body})
    finals = api.gql(alex, DOCUMENTS["showAndSellFinalizations"], {"showAndSellId": idem_event})[
        "showAndSellFinalizations"
    ]["items"]
    verdict(
        "finalizeShowAndSell changed content (cash 1), same key",
        "INVALID_INPUT; no second finalization version",
        f"{_codes(changed)}; versions={len(finals)}",
        _codes(changed) == ["INVALID_INPUT"] and len(finals) == 1,
    )
    reopened = api.gql(
        alex,
        RACE_DOCUMENTS["reopenShowAndSell"],
        {
            "input": {
                "showAndSellId": idem_event,
                "reason": "WORK-190 idempotency lane cleanup",
                "version": {"expectedVersion": _event_version(alex, idem_event)},
                **idem("reopenShowAndSell", "idem-reopen"),
            }
        },
    )["reopenShowAndSell"]
    verdict(
        "reopenShowAndSell after the replays",
        "REOPENED",
        str(reopened["event"]["status"]),
        str(reopened["event"]["status"]) == "REOPENED",
    )


# ---------------------------------------------------------------------------------------------
# Leaf 6.4.1 — the operating-limit lane: the boundaries the board publishes, exercised at the
# boundary and one past it (EVT-M-04-03, SLOT-M-01-02, EVT-M-04-01's concurrent half).
# ---------------------------------------------------------------------------------------------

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
    """Soft-delete a lane catalog after the fixture sweep removed its Unit Campaign.

    ``deleteCatalog`` refuses while ``catalogId-index`` still answers a Unit Campaign.
    The sweep deletes the base-table row first, so the GSI needs a brief window to
    catch up; only the in-use refusal is retried, and every other error fails at once.
    """
    deadline = time.monotonic() + 30.0
    while True:
        try:
            api.gql(token, LIMITS_DOCUMENTS["deleteCatalog"], {"catalogId": catalog_id})
            return "deleted"
        except api.GraphQLError as exc:
            in_use = "CatalogInUse" in str(exc) or "Cannot delete catalog" in str(exc)
            if not in_use or time.monotonic() >= deadline:
                raise
            time.sleep(1.0)


LIMITS_SCENARIOS = (
    "20-slot board; the 21st slot refused",
    "capacity 100 accepted; 101 refused",
    "the finalized fixture carries the 20-slot board and the capacity-100 slot",
    "16th distinct product batch, all-or-nothing, idempotent replay",
    "largest computed immediate and mixed We Owe sale; exact cash and credit",
    "the money ceiling is taken AT the boundary with the widest legal batches: an exact 100,000,000-cent line and total accepted, one item past refused fail-before-write",
    "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
    "the whole-event sale pool is capped at approval: a board over the pool bound is refused pre-write, and voiding the probe sales plus one exact-boundary sale takes approval AT 100,000,000 cents",
    "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
    "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
    "concurrent over-assignment refused with no stock change",
    "a later event's open allocation is reduced by earlier-event priority at finalization",
    "every accepted maximal fixture finalizes (returns/work/credit complete)",
)


def run_limits_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
    """§6.4.1: exercise the published operating limits on dev at and one past each boundary."""
    os.environ.setdefault("TEST_QA_SHOW_SELL_BASE_URL", app)
    if not os.environ.get("TEST_USER_POOL_CLIENT_ID", "").strip():
        captured = capture_deployed_app_config(app)
        os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    tokens = {persona: lane_sign_in(fixture) for persona, fixture in PERSONA_IDS.items()}
    _TOKENS.update(tokens)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    # Bound at both ends: a newer Deploy Dev publishing mid-lane must be visible, not stamped over.
    deployment_start = deployment_identity(app)
    census_before = census(tokens)
    ctx: dict[str, Any] = {"raceKeys": []}

    def key_of(operation: str, step: str) -> str:
        ctx["raceKeys"].append((operation, step))
        return stage3.idempotency_key_for(operation, str(ctx["dataId"]), step)

    rows: list[dict[str, Any]] = []

    def verdict(
        scenario: str,
        field: str,
        expected: str,
        observed: str,
        ok: bool,
        detail: str = "",
        row_id: str = "",
    ) -> None:
        ok = ok is True  # round-nine gate: pass is a boolean; a slipped positional never rides on truthiness
        row: dict[str, Any] = {
            "acceptance": "LIMITS-6.4.1",
            "field": field,
            "actor": scenario,
            "expected": expected,
            "observed": observed,
            "pass": ok,
            "detail": detail[:200],
        }
        if row_id:
            row["rowId"] = row_id
        rows.append(row)

    try:
        build_slice(tokens, ctx)
        _limits_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/limits",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "scenarios": list(LIMITS_SCENARIOS),
            "notRun": list(RECORD_NOT_RUN_BASE)
            + ["the scripted product review (leaf 6.4.2, the next order on this card)"],
        }
        if not keep:
            record["cleanup"] = limits_teardown(tokens, ctx)
        if record.get("cleanup"):
            record["postTeardown"] = post_teardown_read_back(tokens, ctx)
        record["censusBefore"] = census_before
        record["censusAfter"] = census(tokens)
        record["canaryDisturbed"] = (not keep) and bool(
            census_differences(record["censusBefore"], record["censusAfter"])
        )
    except Exception:
        try:
            print("[stage6-security] crash path: release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = limits_teardown(tokens, ctx)
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
            for row in crash_cleanup.get("rows", []):
                if str(row.get("status")) not in ("ok", "deleted", "cancelled", "removed", "reopened"):
                    print(f"[stage6-security] cleanup row: {json.dumps(row)[:300]}")
        except Exception as cleanup_exc:  # noqa: BLE001
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "limits.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "limits.md", record)
    return record


def _limits_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[str, str], str],
) -> None:
    """Each boundary is taken at its maximum, then one past it; the refusal must change nothing."""
    alex, morgan = tokens["alex"], tokens["morgan"]
    data_id = str(ctx["dataId"])
    unit_id = str(ctx["unitId"])
    main_event = str(ctx["showAndSellId"])
    clock = dt.datetime.fromisoformat(str(ctx["progress"]["startAt"]).replace("Z", "+00:00"))

    # ---- the 20-slot board, then the 21st (SLOT-M-01-02) --------------------------------------
    # The ladder built three slots; seventeen small ones fill the unoccupied 04:00-05:00 hour,
    # one of them at the capacity maximum, and every version token is re-read from the board.
    def board_slots() -> list[dict[str, Any]]:
        return api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": main_event})["showAndSell"][
            "slots"
        ]

    for index in range(17):
        start = clock + dt.timedelta(hours=2, seconds=index * 170)
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    main_event,
                    _event_version(alex, main_event),
                    start.isoformat(),
                    (start + dt.timedelta(seconds=160)).isoformat(),
                    100 if index == 8 else 1,
                    label=f"Limits {index}",
                    idempotency_key=key_of("upsertShowAndSellSlot", f"slot-extra-{index}"),
                )
            },
        )
    board = board_slots()
    verdict(
        "20-slot board; the 21st slot refused",
        "20th slot accepted",
        "20 slots on the board",
        f"{len(board)} slots",
        len(board) == 20,
    )
    over_at = clock + dt.timedelta(hours=2, seconds=17 * 170)
    refused = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
        {
            "input": stage3.upsert_slot_input(
                main_event,
                _event_version(alex, main_event),
                over_at.isoformat(),
                (over_at + dt.timedelta(seconds=160)).isoformat(),
                1,
                label="Limits 21st",
                idempotency_key=key_of("upsertShowAndSellSlot", "slot-21st"),
            )
        },
    )
    board = board_slots()
    verdict(
        "20-slot board; the 21st slot refused",
        "the 21st slot refused; the twenty already on the board unchanged",
        "refused; still 20 slots",
        f"{','.join(_codes(refused)) or 'ACCEPTED'}; {len(board)} slots",
        (not _won(refused) and bool(_codes(refused))) and len(board) == 20,
    )

    # ---- capacity at the maximum and one past it ----------------------------------------------
    wide = next(s for s in board if int(s["capacity"] or 0) == 100)
    updated = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
        {
            "input": stage3.upsert_slot_input(
                main_event,
                _event_version(alex, main_event),
                str(wide["startAt"]),
                str(wide["endAt"]),
                100,
                slot_id=str(wide["slotId"]),
                slot_version=int(wide["version"]),
                label="Limits 8",
                idempotency_key=key_of("upsertShowAndSellSlot", "cap-100"),
            )
        },
    )
    verdict(
        "capacity 100 accepted; 101 refused",
        "capacity 100 update",
        "answer",
        "W" if _won(updated) else ",".join(_codes(updated)),
        _won(updated),
    )
    over = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
        {
            "input": stage3.upsert_slot_input(
                main_event,
                _event_version(alex, main_event),
                str(wide["startAt"]),
                str(wide["endAt"]),
                101,
                slot_id=str(wide["slotId"]),
                slot_version=int(wide["version"]),
                label="Limits 8",
                idempotency_key=key_of("upsertShowAndSellSlot", "cap-101"),
            )
        },
    )
    board = board_slots()
    wide_after = next(s for s in board if str(s["slotId"]) == wide["slotId"])
    verdict(
        "capacity 100 accepted; 101 refused",
        "capacity 101 refused; the slot keeps capacity 100",
        "refused; capacity 100",
        f"{','.join(_codes(over)) or 'ACCEPTED'}; capacity={wide_after['capacity']}",
        (not _won(over) and bool(_codes(over))) and int(wide_after["capacity"]) == 100,
    )

    # ---- a 16-product catalog and the 90-action preflight (EVT-M-04-03) ------------------------
    catalog = api.gql(
        alex,
        LIMITS_DOCUMENTS["createCatalog"],
        {
            "input": {
                "catalogName": f"W190 limits16 {data_id}",
                # isPublic True by measurement: a USER_CREATED private catalog is not answerable to
                # its own creator through _require_usable_catalog (the owner leg of the visibility
                # rule does not hold for the user-path createCatalog), so the lane takes the public
                # branch — visibility-scoped to nothing here, since only this lane's Unit Campaign
                # ever names this catalog id.
                "isPublic": True,
                "products": [
                    {
                        "productName": f"Limits kernel {i}",
                        # i=16 prices the width-board product at 100 cents; i=26 (p_money) prices the
                        # money-boundary product at 1,000 cents (100,000 items hit the 100,000,000-cent
                        # MAX_MONEY_CENTS line and total exactly while staying under MAX_QUANTITY);
                        # i=17 (p_pri) and i=18 (p_red, the reduction fixture's four-box Kernel) price
                        # at 5 cents; i=19..25 are overflow products the width board's plan grows
                        # through until the shipped 90-action finalization budget refuses the next one.
                        "price": 12.34
                        if i == 0
                        else 7.0
                        if i == 1
                        else 1.0
                        if i == 16
                        else 0.05
                        if i in (17, 18)
                        else 10.0
                        if i == 26
                        else 5.0,
                        "sortOrder": i,
                    }
                    for i in range(27)
                ],
            }
        },
    )["createCatalog"]
    catalog16 = str(catalog["catalogId"])
    ctx["catalog16"] = {"catalogId": catalog16}
    priced = {str(p["productId"]): float(p["price"]) for p in catalog["products"]}
    product_ids = list(priced)
    p_a, p_b = product_ids[0], product_ids[1]
    # index-pinned (several products share the 5-cent price): 16 width-boundary, 17 the sale-shape
    # shelf product, 18 the reduction fixture's Kernel, 19..25 the overflow products, 26 money boundary.
    p_bnd = product_ids[16]
    p_pri = product_ids[17]
    p_red = product_ids[18]
    probe_ids = product_ids[2:16]
    overflow_ids = product_ids[19:26]
    p_money = product_ids[26]
    uc2 = api.gql(
        alex,
        SETUP_DOCUMENTS["createUnitCampaign"],
        {
            "input": {
                "unitId": unit_id,
                "campaignName": f"Stage 6 limits16 {data_id}",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": catalog16,
                **_key(key_of("createUnitCampaign", "limits-uc2")),
            }
        },
    )["createUnitCampaign"]
    uc2_id = str(uc2["unitCampaignId"])
    ctx["limitsUnitCampaignId"] = uc2_id
    join_code2 = next(
        str(r.get("joinCode") or "")
        for r in api.gql(alex, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": unit_id})[
            "unitCampaigns"
        ]["items"]
        if str(r.get("unitCampaignId")) == uc2_id
    )
    blake_profile = str((ctx.get("membership2") or {}).get("profileId") or "")
    if not blake_profile:
        raise AssertionError("the Scout identity owns no second profile: the limits lane needs a second Kernel")
    sc3 = api.gql(
        morgan,
        DOCUMENTS["createScoutCampaign"],
        {
            "input": {
                "profileId": blake_profile,
                "campaignName": f"Stage 6 Scout limits {data_id}",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": catalog16,
            }
        },
    )["createCampaign"]
    ctx["limitsScoutCampaign"] = {"campaignId": str(sc3["campaignId"]), "profileId": blake_profile}
    api.gql(
        morgan,
        SETUP_DOCUMENTS["joinUnitCampaign"],
        {
            "input": {
                "joinCode": join_code2,
                "campaignId": str(sc3["campaignId"]),
                **_key(key_of("joinUnitCampaign", "join-uc2")),
            }
        },
    )

    # +35 min, not +4: earlier stopped attempts of this lane left orphaned events and ACTIVE
    # signups on the un-scannable show-and-sells table (the crash sweep cannot prove those tables),
    # and the Scout overlap guard refuses a new place inside their hours. The lane waits at the
    # frontier instead of sharing the immediate horizon.
    now = dt.datetime.now(dt.timezone.utc)
    f_start = (now + dt.timedelta(minutes=35)).replace(second=0, microsecond=0)
    f_end = f_start + dt.timedelta(minutes=6)
    ev_f_key = key_of("createShowAndSell", "limits-f")
    print(f"[limits] event-f key={ev_f_key}")
    ev_f = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
        {
            "input": stage3.create_event_input(
                uc2_id,
                f"Limits max {data_id}",
                f_start.isoformat(),
                f_end.isoformat(),
                we_owe_enabled=True,
                idempotency_key=ev_f_key,
            )
        },
    )
    if not _won(ev_f):
        print(f"[limits] event-f refused: codes={_codes(ev_f)} data={json.dumps(ev_f)[:400]}")
        raise RuntimeError(f"limits event-f refused: {_codes(ev_f)}")
    event_f = str(_winner_data(ev_f)["createShowAndSell"]["showAndSellId"])
    ctx["limitsEventF"] = event_f
    # every one of the sixteen gets a receipt: assigning an item of a product the Unit Campaign
    # has never received is over its unassigned stock, and the batch is all-or-nothing — the
    # refusal names the product and the overage.
    # 260 per probe product: 1 for the 16-product assignment batch, 200 for the width-sale board
    # (two 100-item draws of the widest batch), and the over-assignment probe goes one PAST the
    # unassigned remainder (260 over 260-1 = 259) exactly as it did when the receipt read 5.
    extra_receipt_qty = 260
    for index, (pid, qty) in enumerate(
        ((p_a, 1200), (p_b, 999), (p_bnd, 60000), (p_red, 4), (p_pri, 24), (p_money, 500000))
        + tuple((pid, extra_receipt_qty) for pid in probe_ids)
        + tuple((pid, 60) for pid in overflow_ids)
    ):
        rc_key = key_of("recordInventoryReceipt", f"limits-rc{index}")
        print(f"[limits] receipt key={rc_key} product={pid} qty={qty}")
        rc = api.gql_raw(
            alex,
            stage2.STAGE_TWO_DOCUMENTS["recordInventoryReceipt"],
            {"input": stage2.receipt_input(uc2_id, pid, qty, idempotency_key=rc_key)},
        )
        if not _won(rc):
            print(f"[limits] receipt refused: codes={_codes(rc)} data={json.dumps(rc)[:400]}")
            raise RuntimeError(f"limits receipt refused: {_codes(rc)}")
    targets = [(p_a, 500), (p_b, 547)] + [(pid, 1) for pid in probe_ids]
    assign_f = stage3.assign_inventory_input(
        event_f, targets, 1, idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-16")
    )
    assigned = api.gql_raw(alex, stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"], {"input": assign_f})
    alloc_f = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_f, "page": {"limit": 30}},
    )["eventInventoryAllocations"]["items"]
    allocated_ids = {str(a["productId"]) for a in alloc_f}
    print(f"[limits] assign16 won={_won(assigned)} codes={_codes(assigned)} allocs={len(alloc_f)} p_a={p_a} p_b={p_b}")
    if not _won(assigned):
        raise RuntimeError(f"limits assign16 refused: {_codes(assigned)} data={json.dumps(assigned)[:500]}")
    verdict(
        "16th distinct product batch, all-or-nothing, idempotent replay",
        "the 16-product assignment answers all sixteen or none; never a partial batch",
        "answered all sixteen; sixteen allocation rows",
        f"answered={_won(assigned)}; allocations={len(alloc_f)}",
        (_won(assigned) and len(alloc_f) == 16) or (not _won(assigned) and len(alloc_f) == 0),
        f"codes={_codes(assigned)}",
    )
    replay = api.gql_raw(alex, stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"], {"input": assign_f})
    alloc_f = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_f, "page": {"limit": 30}},
    )["eventInventoryAllocations"]["items"]
    distinct_now = len({str(a["productId"]) for a in alloc_f})
    verdict(
        "16th distinct product batch, all-or-nothing, idempotent replay",
        "the same key replays; no new allocation rows",
        "same answer; the same allocation rows",
        f"allocations={len(alloc_f)} (distinct {distinct_now})",
        _won(replay) == _won(assigned) and len(alloc_f) == len(allocated_ids) and distinct_now == len(allocated_ids),
        f"codes={_codes(replay)}",
    )

    p_c = product_ids[2]
    snapshot = {(str(a["productId"]), int(a["remainingQty"])) for a in alloc_f}
    # measured (r6): a fresh assignment of a product the event already holds REPLACES the row's
    # quantity (upsert), and the overage guard sums committed rows of overlapping events against
    # sellable - so the over-budget line is the receipt quantity plus an overage, not the receipt
    # plus the event's own first row.
    over_batch = (
        [(p_c, extra_receipt_qty + 40)] + [(pid, 1) for pid in probe_ids if pid != p_c] + [(p_a, 500), (p_b, 547)]
    )
    refused_batch = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_f,
                over_batch,
                _event_version(alex, event_f),
                idempotency_key=key_of("assignShowAndSellInventory", "limits-atomic-over"),
            )
        },
    )
    alloc_after = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_f, "page": {"limit": 30}},
    )["eventInventoryAllocations"]["items"]
    after_snapshot = {(str(a["productId"]), int(a["remainingQty"])) for a in alloc_after}
    print(f"[limits] atomic-over codes={_codes(refused_batch)} rows {len(snapshot)}->{len(after_snapshot)}")
    verdict(
        "16th distinct product batch, all-or-nothing, idempotent replay",
        "one product over its unassigned stock refuses the whole batch; no partial write of the valid 15",
        "refused; allocation rows and quantities unchanged",
        f"codes={','.join(_codes(refused_batch)) or 'ACCEPTED'}; rows {len(snapshot)}->{len(after_snapshot)}; changed={sorted(snapshot ^ after_snapshot)[:3]}",
        (not _won(refused_batch) and bool(_codes(refused_batch))) and snapshot == after_snapshot,
    )

    # The finalized fixture must itself carry the capacity combination the order names: this board
    # ends with twenty slots, one of them at the capacity maximum. (The 21st-slot and 101-capacity
    # refusals are proven on the ladder board; what this section owes is that the SAME combination
    # finalizes, not only that it refuses one past it.)
    assign_bnd = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_f,
                [(p_bnd, 40000), (p_money, 400000)],
                _event_version(alex, event_f),
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-bnd"),
            )
        },
    )
    if not _won(assign_bnd):
        print(f"[limits] assign-bnd refused: codes={_codes(assign_bnd)} data={json.dumps(assign_bnd)[:400]}")
        raise RuntimeError(f"limits boundary assign refused: {_codes(assign_bnd)}")
    slot_f = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_f,
                    _event_version(alex, event_f),
                    f_start.isoformat(),
                    f_end.isoformat(),
                    5,
                    label="Max shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-f"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    for slot_index in range(19):
        slot_start = f_start + dt.timedelta(seconds=20 + slot_index * 15)
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_f,
                    _event_version(alex, event_f),
                    slot_start.isoformat(),
                    (slot_start + dt.timedelta(seconds=10)).isoformat(),
                    100 if slot_index == 9 else 1,
                    label=f"Max board {slot_index}",
                    idempotency_key=key_of("upsertShowAndSellSlot", f"limits-slot-extra-{slot_index}"),
                )
            },
        )
    board_f = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})["showAndSell"]
    verdict(
        "the finalized fixture carries the 20-slot board and the capacity-100 slot",
        "the maximal board stands at twenty slots with one at capacity 100 before finalization",
        "20 slots; max capacity 100",
        f"slots={len(board_f['slots'])}; maxCapacity={max(int(sl['capacity']) for sl in board_f['slots'])}",
        len(board_f["slots"]) == 20 and max(int(sl["capacity"]) for sl in board_f["slots"]) == 100,
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_f,
                slot_f,
                str(sc3["campaignId"]),
                blake_profile,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-f"),
            )
        },
    )

    # ---- concurrent over-assignment (EVT-M-04-01's concurrent half) ---------------------------
    event_g = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits overlap {data_id}",
                    (f_start + dt.timedelta(minutes=1)).isoformat(),
                    (f_end + dt.timedelta(minutes=1)).isoformat(),
                    idempotency_key=key_of("createShowAndSell", "limits-g"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventG"] = event_g
    positions_before = _positions(alex, uc2_id)
    over_g = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_g, [(p_a, 900)], 1, idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-g")
            )
        },
    )
    positions_after = _positions(alex, uc2_id)
    print(f"[limits] G-over codes={_codes(over_g)}")
    alloc_g = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_g, "page": {"limit": 10}},
    )["eventInventoryAllocations"]["items"]
    verdict(
        "concurrent over-assignment refused with no stock change",
        "overlapping assignment above sellable stock returns CONFLICT; physical unchanged; no allocation row",
        "CONFLICT; physical unchanged; no allocation row",
        f"codes={','.join(_codes(over_g)) or 'ACCEPTED'}; physical {positions_before[p_a]['kernelPhysicalQty']}->{positions_after[p_a]['kernelPhysicalQty']}; G rows={len(alloc_g)}",
        (not _won(over_g) and "CONFLICT" in _codes(over_g))
        and positions_before[p_a]["kernelPhysicalQty"] == positions_after[p_a]["kernelPhysicalQty"]
        and len(alloc_g) == 0,
        f"warnings branch: {json.dumps(_winner_data(over_g).get('assignShowAndSellInventory', {}).get('warnings', []))[:120]}",
    )

    # ---- largest computed sales, then the maximal fixture finalizes ----------------------------
    _wait_until(f_start + dt.timedelta(seconds=40), cap=2600.0)  # the frontier wait, not the capped race wait
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_f,
                _event_version(alex, event_f),
                [(slot_f, blake_profile, 3)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-f"),
            )
        },
    )
    sale_body = {
        "showAndSellId": event_f,
        "saleAt": (f_start + dt.timedelta(minutes=1)).isoformat(),
        "buyerName": "Maximal buyer",
        "lineItems": [
            # the stack puts MAX_MONEY_CENTS (100,000,000 cents) on EACH line subtotal (counting
            # immediate AND We Owe items), on the sale totalCents, AND on the whole event pool at
            # approval (wholePoolCents). This fixture sits well under that bound: 12.34 x
            # (100 immediate + 400 owed = 500) = 617,000 for line A, 7.00 x 547 = 382,900 for
            # line B, total 999,900. The money-boundary probes below take p_money to the exact
            # 100,000,000-cent bound and one unit past it in the same fail-before-write shape.
            {"productId": p_a, "immediateQty": 100, "weOweQty": 400},
            {"productId": p_b, "immediateQty": 547, "weOweQty": 0},
        ],
        "paymentMethodCode": "CASH",
        "version": {"expectedVersion": _event_version(alex, event_f)},
        "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", "limits-sale-max")},
    }
    sale = api.gql(alex, RACE_DOCUMENTS["createShowAndSellSale"], {"input": sale_body})["createShowAndSellSale"]
    lines = sale["sale"]["lineItems"]
    computed = sum(
        int(line["unitPriceCentsSnapshot"]) * (int(line["immediateQty"]) + int(line["weOweQty"])) for line in lines
    )
    verdict(
        "largest computed immediate and mixed We Owe sale; exact cash and credit",
        "sale total equals the line-by-line cent computation",
        "totalCents equals the line-by-line cent computation",
        f"total={sale['sale']['totalCents']} computed={computed}",
        int(sale["sale"]["totalCents"]) == computed,
        f"lines={[(line['immediateQty'], line['weOweQty']) for line in lines]}",
    )
    obligations = api.gql(alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_f})[
        "weOweObligations"
    ]["items"]
    verdict(
        "largest computed immediate and mixed We Owe sale; exact cash and credit",
        "one We Owe obligation with the 400 owed items",
        "exactly one obligation, remainingQty 400",
        f"obligations={[(o['remainingQty']) for o in obligations]}",
        len(obligations) == 1 and int(obligations[0]["remainingQty"]) == 400,
    )

    # ---- the money ceiling AT the boundary (the transaction boundary, not under it) ------------
    # The money ceiling is MAX_MONEY_CENTS = 100,000,000 cents on each line subtotal (immediate
    # AND We Owe items counted together) and on the sale total. Both sale shapes are taken exactly
    # AT that boundary and one unit past it on p_money ($10.00 = 1,000 cents): 100,000 units hit
    # 100,000,000 cents on the nose, and 100,001 units is 100,001,000 cents while staying under
    # the 1,000,000-unit quantity cap and the board's 400,000-unit allocation.
    past_line_items = [{"productId": p_money, "immediateQty": 100001, "weOweQty": 0}]

    def boundary_sale(step: str, lines: list[tuple[int, int]]) -> dict[str, Any]:
        # Lines on the 1,000-cent product: a multi-line batch widens the transaction the money
        # rule is applied to without touching any other product.
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_f,
                    "saleAt": (f_start + dt.timedelta(minutes=2)).isoformat(),
                    "buyerName": f"Boundary {step}",
                    "lineItems": [
                        {"productId": p_money, "immediateQty": immediate, "weOweQty": owed} for immediate, owed in lines
                    ],
                    # CHECK, not CASH: the per-sale line/total ceiling these probes take at the
                    # boundary is method-agnostic, while the SAME 100,000,000-cent cap measured again
                    # at finalization is the CASH reconciliation field (calculatedExpectedCents sums
                    # CASH-snapshot sales only). Paying these by CHECK keeps the probe on the rule
                    # it is about and leaves the event's cash reconciliation for the CASH fixture.
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_f)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", f"limits-bnd-{step}")},
                }
            },
        )

    def alloc_bnd() -> dict[str, Any]:
        return next(
            (
                a
                for a in api.gql(
                    alex,
                    stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
                    {"unitCampaignId": uc2_id, "showAndSellId": event_f, "page": {"limit": 30}},
                )["eventInventoryAllocations"]["items"]
                if str(a["productId"]) == p_money
            ),
            None,
        )

    def sold_at() -> int:
        return int((alloc_bnd() or {}).get("soldQty") or 0)

    def boundary_witness() -> tuple[int, int, int, int]:
        """(event version, ACTIVE sale count, p_money physical, obligation count) - the state a
        refused oversized sale must leave exactly as it found it, including no marker of a
        committed write: the show-and-sells marker rows are unreadable to this identity, and the
        event version is the product surface such a commit would have moved."""
        sales_now = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_f})["showAndSellSales"][
            "items"
        ]
        obligations_now = api.gql(
            alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_f}
        )["weOweObligations"]["items"]
        return (
            _event_version(alex, event_f),
            sum(1 for row in sales_now if str(row.get("status")) == "ACTIVE"),
            int(_positions(alex, uc2_id)[p_money]["kernelPhysicalQty"]),
            len(obligations_now),
        )

    def money_refused(body: dict[str, Any], field: str) -> bool:
        messages = [str(err.get("message") or "") for err in (body.get("errors") or [])]
        pattern = rf"\b{re.escape(field)}\b must be at most 100000000\b"
        return not _won(body) and any(re.search(pattern, message) for message in messages)

    money_scenario = (
        "the money ceiling is taken AT the boundary with the widest legal batches: "
        "an exact 100,000,000-cent single line (immediate-only) and a two-line mixed "
        "immediate+We Owe total accepted; one item past refused on subtotalCents (single line) "
        "and totalCents (two lines) fail-before-write"
    )
    sold_before_boundary = sold_at()
    at_line = boundary_sale("at-line", [(100000, 0)])
    at_line_sale = ((_winner_data(at_line).get("createShowAndSellSale") or {}).get("sale")) or {}
    at_mixed_sale: dict[str, Any] = {}
    verdict(
        money_scenario,
        "immediate-only line at exactly 100,000,000 cents (100,000 x 1,000) accepted; the sale total is the same 100,000,000",
        "accepted; soldQty +100000",
        f"codes={','.join(_codes(at_line)) or 'W'}; soldQty {sold_before_boundary}->{sold_at()}",
        _won(at_line) and sold_at() == sold_before_boundary + 100000,
    )
    # Past the boundary the probe stays stock-eligible on purpose - the board holds far more of
    # this product than the probe asks for, so only the MONEY rule can refuse it, and the
    # assertion pins the money message rather than any error.
    witness_before = boundary_witness()
    past_line = boundary_sale("past-line", [(100001, 0)])
    witness_after = boundary_witness()
    verdict(
        money_scenario,
        "one item past the boundary, still inside the board's allocation (stock-eligible), refused on the MONEY rule; sales, stock, obligations and the event version unmoved (no marker of a committed write)",
        "refused with the 100000000-ceiling message; witness unmoved",
        f"codes={','.join(_codes(past_line)) or 'W'}; witness {witness_before}->{witness_after}",
        money_refused(past_line, "subtotalCents") and witness_before == witness_after,
    )
    # Two lines, each well inside the per-line subtotalCents cap: the aggregate totalCents guard
    # is the only money rule that can refuse the one-item-past twin below (review round 2).
    at_mixed = boundary_sale("at-mixed", [(60000, 0), (0, 40000)])
    at_mixed_sale = ((_winner_data(at_mixed).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        money_scenario,
        "the largest legal mixed batch as TWO lines: 60,000 immediate + 40,000 owed = exactly 100,000,000 cents accepted (each line 60,000,000 / 40,000,000 cents, inside the per-line subtotal cap)",
        "accepted",
        f"codes={','.join(_codes(at_mixed)) or 'W'}; soldQty={sold_at()}",
        _won(at_mixed),
        json.dumps(_winner_data(at_mixed).get("createShowAndSellSale", {}).get("sale", {}).get("lineItems", []))[:180],
    )
    witness_before2 = boundary_witness()
    past_mixed = boundary_sale("past-mixed", [(60000, 0), (0, 40001)])
    witness_after2 = boundary_witness()
    verdict(
        money_scenario,
        "one owed item past on a TWO-line mixed sale (both lines individually inside the subtotal cap) refused on totalCents; sales, stock, obligations and the event version unmoved",
        "refused on totalCents with the 100000000-ceiling message; witness unmoved",
        f"codes={','.join(_codes(past_mixed)) or 'W'}; witness {witness_before2}->{witness_after2}",
        money_refused(past_mixed, "totalCents") and witness_before2 == witness_after2,
    )

    # ---- the same-key follow-ups to a money refusal, WITH their control ------------------------
    # What this trio MEASURES, without claims about the mechanism: a money-refused sale's key,
    # asked again with the SAME content, answers a refusal again; asked with CHANGED valid
    # content, WRITES - byte-identical to what a fresh key answers (preconditions unchanged, the
    # same-content ask attempted FIRST so no control write moves the event version between them).
    # Whether the same-content refusal is a recorded replay or the same pre-write money guard
    # validated twice is NOT separable from these probes (the sale resolver scopes its idempotency
    # marker by event and checks the request fingerprint separately, unit_operations.py:11532),
    # and the owner's content-as-scope ruling belongs to invite redemption - it is not extended
    # here. The earlier ledger reading ("a money refusal burns its key") is retracted in the run
    # notes; every sale this section writes is tracked by ID for the void pass below.
    probe_payload = {
        "showAndSellId": event_f,
        "saleAt": (f_start + dt.timedelta(minutes=2)).isoformat(),
        "buyerName": "Boundary probe",
        "lineItems": [{"productId": p_money, "immediateQty": 99999, "weOweQty": 0}],
        "paymentMethodCode": "CHECK",
    }
    past_line_key = key_of("createShowAndSellSale", "limits-bnd-past-line")
    identical_replay = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                "showAndSellId": event_f,
                "saleAt": (f_start + dt.timedelta(minutes=2)).isoformat(),
                "buyerName": "Boundary past-line",
                "lineItems": past_line_items,
                "paymentMethodCode": "CHECK",
                "version": {"expectedVersion": _event_version(alex, event_f)},
                "idempotency": {"idempotencyKey": past_line_key},
            }
        },
    )
    identical_sale = ((_winner_data(identical_replay).get("createShowAndSellSale") or {}).get("sale")) or {}
    replay_messages = " ".join(str(err.get("message") or "") for err in (identical_replay.get("errors") or []))
    verdict(
        money_scenario,
        "the money refusal's key asked again with the SAME content answers a refusal again (exact message recorded) - recorded replay or re-validation is not separable from this probe; no sale written",
        "refused; no saleId",
        f"codes={','.join(_codes(identical_replay)) or 'W'}; messages={replay_messages[:200]}; saleId set: {bool(identical_sale.get('saleId'))}",
        (not _won(identical_replay)) and not identical_sale.get("saleId"),
    )
    reuse = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                **probe_payload,
                "version": {"expectedVersion": _event_version(alex, event_f)},
                "idempotency": {"idempotencyKey": past_line_key},
            }
        },
    )
    reuse_sale = ((_winner_data(reuse).get("createShowAndSellSale") or {}).get("sale")) or {}
    reuse_messages = " ".join(str(err.get("message") or "") for err in (reuse.get("errors") or []))
    control = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                **probe_payload,
                "version": {"expectedVersion": _event_version(alex, event_f)},
                "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", "limits-bnd-control")},
            }
        },
    )
    control_sale = ((_winner_data(control).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        money_scenario,
        "CHANGED valid content under the money refusal's key WRITES (r13/r14 measured): the refusal left the key free for a different request - the key is not burned; nothing beyond the observed refusal and the successful same-key write is claimed",
        "accepted under the used key with changed content",
        f"codes={','.join(_codes(reuse)) or 'W'}; messages={reuse_messages[:120]}; saleId set: {bool(reuse_sale.get('saleId'))}",
        _won(reuse) and bool(reuse_sale.get("saleId")),
    )
    verdict(
        money_scenario,
        "control, byte-identical to the changed-content probe (buyer, lines, sale time, method, event state) under a FRESH key: accepted identically - the used-key answer above is about the request, not a stale marker blocking every later request",
        "accepted under a fresh key",
        f"codes={','.join(_codes(control)) or 'W'}; saleId set: {bool(control_sale.get('saleId'))}",
        _won(control) and bool(control_sale.get("saleId")),
    )

    # ---- the widest transaction the sale write planner carries, on its own short board ---------
    # The planner groups stock writes by product (sale_line_quantities), so the transaction WIDTH
    # that matters is distinct products per sale, and the money ceiling applies to the plan as a
    # whole. 16 distinct products at 100 cents of plan each is the widest batch this fixture can
    # compute to exactly 1,000,000 cents; the first plan past that budget must change nothing,
    # including leaving no idempotency marker - proven by running the SAME key afterwards with
    # valid content: had the refusal left a marker, that retry would answer as a replay of the
    # refusal instead of writing. The width fixture finalizes on its own board (event_w) with an
    # ACTIVE pool of exactly 1,000,000 cents ($10,000) - an aggregate well above the old quantity
    # ceiling, accepted under the 100,000,000-cent money bound.
    w_start = f_start + dt.timedelta(seconds=90)
    w_end = f_start + dt.timedelta(minutes=4)
    event_w = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits width {data_id}",
                    w_start.isoformat(),
                    w_end.isoformat(),
                    we_owe_enabled=True,
                    idempotency_key=key_of("createShowAndSell", "limits-w"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventW"] = event_w
    profile1 = str(ctx.get("profileId") or "")
    if not profile1:
        raise AssertionError("the lane has no first Scout profile for the width board's participation")
    sc4 = api.gql(
        morgan,
        DOCUMENTS["createScoutCampaign"],
        {
            "input": {
                "profileId": profile1,
                "campaignName": f"Stage 6 Scout width {data_id}",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": catalog16,
            }
        },
    )["createCampaign"]
    ctx["limitsScoutCampaign2"] = {"campaignId": str(sc4["campaignId"]), "profileId": profile1}
    api.gql(
        morgan,
        SETUP_DOCUMENTS["joinUnitCampaign"],
        {
            "input": {
                "joinCode": join_code2,
                "campaignId": str(sc4["campaignId"]),
                **_key(key_of("joinUnitCampaign", "join-uc2-w")),
            }
        },
    )
    width_ids = probe_ids[:13]
    width_qty = {pid: 50 for pid in width_ids}
    width_qty[p_a] = 50
    width_qty[p_b] = 25
    width_qty[p_bnd] = 958  # 13x50x500 + 50x1234 + 25x700 + 958x100 = exactly 500,000 cents
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w,
                # room for BOTH accepted shapes (each draw consumes its allocation) - the mixed
                # sale is NOT voided: both shapes stand ACTIVE into this board's approval, whose
                # pool is then exactly 1,000,000 cents ($10,000, well inside MAX_MONEY_CENTS).
                [(pid, 100) for pid in width_ids] + [(p_bnd, 2000)],
                1,
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-w1"),
            )
        },
    )
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w,
                [(p_a, 100), (p_b, 100)],
                _event_version(alex, event_w),
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-w2"),
            )
        },
    )
    slot_w = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_w,
                    _event_version(alex, event_w),
                    w_start.isoformat(),
                    w_end.isoformat(),
                    5,
                    label="Width shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-w"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_w,
                slot_w,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-w"),
            )
        },
    )

    def width_sale(step: str, key_step: str, lines: list[dict[str, Any]]) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_w,
                    "saleAt": (w_start + dt.timedelta(seconds=30)).isoformat(),
                    "buyerName": f"Width {step}",
                    "lineItems": lines,
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_w)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", key_step)},
                }
            },
        )

    def width_lines(mixed: bool) -> list[dict[str, Any]]:
        # The mixed shape keeps its We Owe items on the boundary product's line - one plan with
        # both immediate and owed, one obligation riding the approval's reconciliation: the width
        # probe tests plan WIDTH against the action budget, not obligation count.
        owed_split = {p_bnd: 479} if mixed else {}
        return [
            {
                "productId": pid,
                "immediateQty": qty - owed_split.get(pid, 0),
                "weOweQty": owed_split.get(pid, 0),
            }
            for pid, qty in width_qty.items()
        ]

    # r13 measured the shipped open-window rule the hard way: these shapes sold while the board
    # was still SCHEDULED (the width section runs minutes before this board opens) and every sale
    # was refused. The window opens first, then the board sells.
    _wait_until(w_start + dt.timedelta(seconds=20))
    at_w = width_sale("at-total", "limits-width-at-total", width_lines(mixed=False))
    at_w_sale = ((_winner_data(at_w).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "the widest immediate batch: 16 lines over 16 distinct products, line-by-line cent computation exactly 500,000, accepted",
        "accepted; totalCents 500000",
        f"codes={','.join(_codes(at_w)) or 'W'}; total={at_w_sale.get('totalCents')}",
        _won(at_w) and int(at_w_sale.get("totalCents") or 0) == 500000,
    )
    mixed_w = width_sale("at-mixed", "limits-width-at-mixed", width_lines(mixed=True))
    mixed_w_sale = ((_winner_data(mixed_w).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "the widest mixed batch: the same 16 distinct products with We Owe items on three lines, total exactly 500,000, accepted; BOTH shapes stay ACTIVE into this board's approval",
        "accepted; totalCents 500000",
        f"codes={','.join(_codes(mixed_w)) or 'W'}; total={mixed_w_sale.get('totalCents')}",
        _won(mixed_w) and int(mixed_w_sale.get("totalCents") or 0) == 500000,
    )

    _wait_until(w_end + dt.timedelta(seconds=25))

    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_w,
                _event_version(alex, event_w),
                [(slot_w, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-w"),
            )
        },
    )

    # The work is confirmed BEFORE the budget growth on purpose: the shipped assignment-time
    # ceiling estimate reads the participant set, and the confirmation belongs to the live board.
    # ---- the 90-action finalization budget of THIS board, one product at a time -----------------
    # The shipped preflight enforces the 90-action finalization ceiling AT ASSIGNMENT against the
    # complete plan - allocations and the PARTICIPANT SET - so the growth runs after work is
    # confirmed (measured at r10: growing before confirmation left the assign-time estimate blind
    # to the work row, the board stood at 21 products the assignment guard allowed, and the
    # approval itself refused at 92 actions). Now the addition the budget refuses at assignment is
    # the same one the approval would refuse, and everything the guard accepted finalizes. The
    # refusal must change nothing and leave no marker: the same key re-answers the same refusal
    # with the event version and the allocation rows unmoved, the evidence shape the preflight
    # lane pins for assignment refusals.
    def w_alloc_rows() -> set[tuple[str, int]]:
        return {
            (str(a["productId"]), int(a["remainingQty"]))
            for a in api.gql(
                alex,
                stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
                {"unitCampaignId": uc2_id, "showAndSellId": event_w, "page": {"limit": 40}},
            )["eventInventoryAllocations"]["items"]
        }

    grow_plan = [(probe_ids[13], 1), (p_pri, 1), (p_red, 4)] + [(pid, 1) for pid in overflow_ids]
    grow_refusal: dict[str, Any] = {}
    grow_key = ""
    grow_content: list[tuple[str, int]] = []
    accepted_extra = 0
    # The witness snapshots belong to the REFUSED attempt, not to the top of the loop: accepted
    # iterations legitimately write rows and move the version, and comparing across them would
    # fail an honest product (Maintainer finding). Snapshot immediately before the first refused
    # addition; compare after it and after its same-key replay.
    rows_pre_refusal: set[tuple[str, int]] = set()
    version_pre_refusal = 0
    for grow_index, (pid, qty) in enumerate(grow_plan):
        grow_key = key_of("assignShowAndSellInventory", f"limits-w-grow-{grow_index}")
        grow_content = [(pid, qty)]
        rows_pre_refusal = w_alloc_rows()
        version_pre_refusal = _event_version(alex, event_w)
        attempt = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_w, grow_content, version_pre_refusal, idempotency_key=grow_key
                )
            },
        )
        if _won(attempt):
            accepted_extra += 1
        else:
            grow_refusal = attempt
            break
    grow_messages = " ".join(str(err.get("message") or "") for err in (grow_refusal.get("errors") or []))
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "past the two accepted shape sales the plan grows one product at a time until the shipped 90-action finalization budget refuses the next addition naming the ceiling; the write count changes only for plans the budget can carry",
        "refused naming the 90-action ceiling",
        f"accepted extra={accepted_extra}; codes={','.join(_codes(grow_refusal)) or 'ACCEPTED'}; names 90: {'90' in grow_messages}; messages={grow_messages[:160]}",
        bool(grow_refusal) and not _won(grow_refusal) and "90" in grow_messages,
        row_id="w190-grow-budget",
    )
    replay_grow = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w, grow_content, _event_version(alex, event_w), idempotency_key=grow_key
            )
        },
    )
    rows_post_refusal = w_alloc_rows()
    version_post_refusal = _event_version(alex, event_w)
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "the same key re-answers the same refusal; no marker of a committed write exists - the event version and the allocation rows are unmoved across the refused attempt and its same-key replay (snapshots taken around the refusal, not around the accepted growth)",
        f"same codes={','.join(_codes(grow_refusal))}; rows unmoved; version unmoved",
        f"replay codes={','.join(_codes(replay_grow)) or 'W'}; rows {len(rows_pre_refusal)}->{len(rows_post_refusal)} ({sorted(rows_pre_refusal ^ rows_post_refusal)[:3]}); version {version_pre_refusal}->{version_post_refusal}",
        _codes(replay_grow) == _codes(grow_refusal)
        and rows_post_refusal == rows_pre_refusal
        and version_post_refusal == version_pre_refusal,
    )
    # Valid same-key control (the marker read itself would need the denied table): the refused
    # addition's key, reused with content the budget CAN carry - bumping an already-allocated
    # product's row changes no action count, so a free key accepts it (and a consumed key would
    # answer the §3.1 changed-content refusal instead).
    w_alloc_now = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_w, "page": {"limit": 40}},
    )["eventInventoryAllocations"]["items"]
    p_bnd_qty = int(next(a["allocatedQty"] for a in w_alloc_now if str(a["productId"]) == p_bnd))
    control_grow = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w,
                [(p_bnd, p_bnd_qty + 1)],
                _event_version(alex, event_w),
                idempotency_key=grow_key,
            )
        },
    )
    w_alloc_after_control = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_w, "page": {"limit": 40}},
    )["eventInventoryAllocations"]["items"]
    p_bnd_qty_after = int(next(a["allocatedQty"] for a in w_alloc_after_control if str(a["productId"]) == p_bnd))
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "valid same-key control: the refused addition's key reused with content that still fits the budget WRITES (a +1 to an already-allocated product's row changes no action count) - the refusal left no idempotency marker, the opposite of the measured sale money-refusal key consumption above",
        "accepted under the reused key; allocation row moved by one",
        f"codes={','.join(_codes(control_grow)) or 'W'}; p_bnd allocated {p_bnd_qty}->{p_bnd_qty_after}",
        _won(control_grow) and p_bnd_qty_after == p_bnd_qty + 1,
    )

    view_w = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_w})["showAndSell"]
    sales_w = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w})["showAndSellSales"]["items"]
    active_w = [row for row in sales_w if str(row.get("status")) == "ACTIVE"]
    total_w = sum(int(row.get("totalCents") or 0) for row in active_w)
    cash_w = sum(int(row.get("expectedCashCents") or 0) for row in active_w)
    print(
        f"[limits] finalize-W pool={total_w} cash={cash_w} active={[(r['status'], r['totalCents'], r['expectedCashCents']) for r in sales_w]}"
    )
    finalized_w = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_w,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_w["allocations"]
                ],
                cash_w,
                int(view_w["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-w"),
            )
        },
    )["finalizeShowAndSell"]
    credit_w = finalized_w["scoutAllocations"]
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "the width board finalizes with BOTH accepted shapes ACTIVE - an event pool of exactly 1,000,000 cents ($10,000), accepted under the 100,000,000-cent MAX_MONEY_CENTS bound - and exact cent credit to the worked Scout",
        "FINALIZED; pool 1000000; one credit at 1000000",
        f"status={finalized_w['event']['status']}; pool={total_w}; credits={[(c['profileId'], c['amountCents']) for c in credit_w]}",
        str(finalized_w["event"]["status"]) == "FINALIZED"
        and total_w == 1000000
        and len(credit_w) == 1
        and str(credit_w[0]["profileId"]) == profile1
        and int(credit_w[0]["amountCents"]) == 1000000,
        f"warnings={json.dumps(finalized_w.get('warnings'))[:120]}",
        row_id="w190-width-finalize",
    )

    # ---- the shipped sequential-allocation reduction, per the Stage 5 unit precedent ------------
    # tests/unit/test_stage5_return_and_cash.py:345 is the shipped shape: two NON-OVERLAPPING
    # events hold more between them than the Kernel owns (3 + 3 of 4 boxes - the assignment guard
    # only counts overlapping windows, so the over-commit is legal until an approval settles who
    # keeps what), the earlier one sells 2, its approval counts the honest return (1 of an
    # expected 1, no variance) and releases the unclaimed box, and the shortfall cuts the LATER
    # event's claim by start-time order: the later allocation row goes 3 -> 2, the later event's
    # version moves, and the approval answers an AUTOMATIC_ALLOCATION_REDUCTION warning naming
    # the product, the reduction and the stock left. Same numbers on the live stack with p_red.
    r1_start = f_start + dt.timedelta(minutes=5)
    r1_end = f_start + dt.timedelta(minutes=6)
    r2_start = f_start + dt.timedelta(minutes=12)
    r2_end = f_start + dt.timedelta(minutes=13)
    event_r1 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits reduce early {data_id}",
                    r1_start.isoformat(),
                    r1_end.isoformat(),
                    idempotency_key=key_of("createShowAndSell", "limits-r1"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    event_r2 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits reduce later {data_id}",
                    r2_start.isoformat(),
                    r2_end.isoformat(),
                    idempotency_key=key_of("createShowAndSell", "limits-r2"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventR1"] = event_r1
    ctx["limitsEventR2"] = event_r2
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_r1, [(p_red, 3)], 1, idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-r1")
            )
        },
    )
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_r2, [(p_red, 3)], 1, idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-r2")
            )
        },
    )

    def red_alloc(event_id: str) -> dict[str, Any]:
        return next(
            (
                a
                for a in api.gql(
                    alex,
                    stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
                    {"unitCampaignId": uc2_id, "showAndSellId": event_id, "page": {"limit": 10}},
                )["eventInventoryAllocations"]["items"]
                if str(a["productId"]) == p_red
            ),
            None,
        )

    def red_view(event_id: str) -> dict[str, Any]:
        return api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id})["showAndSell"]

    alloc_r2_before = red_alloc(event_r2)
    version_r2_before = int(red_view(event_r2)["version"])
    position_red_before = _positions(alex, uc2_id)[p_red]
    # SPLIT-03 (measured at r11) and the SCHEDULED guard (show_and_sell_models.py:843/:878, per the
    # Maintainer's finding): slots and signups need the board SCHEDULED, and an approval that splits
    # a cents pool needs confirmed work - the precedent test arranges Scout work for exactly this
    # reason. The slot and signup are therefore minted while r1 is SCHEDULED (before its window),
    # and the work is confirmed once the board is live and drawn.
    slot_r1 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_r1,
                    _event_version(alex, event_r1),
                    r1_start.isoformat(),
                    r1_end.isoformat(),
                    5,
                    label="Reduction shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-r1"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_r1,
                slot_r1,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-r1"),
            )
        },
    )
    _wait_until(r1_start + dt.timedelta(seconds=20))
    api.gql(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                "showAndSellId": event_r1,
                "saleAt": (r1_start + dt.timedelta(seconds=30)).isoformat(),
                "buyerName": "Reduction draw",
                "lineItems": [{"productId": p_red, "immediateQty": 2, "weOweQty": 0}],
                "paymentMethodCode": "CHECK",
                "version": {"expectedVersion": _event_version(alex, event_r1)},
                "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", "limits-r1-sale")},
            }
        },
    )
    # round-nine review: the post-sale baseline is read AFTER the sale call (the sale handler
    # stages balance and allocation writes, unit_operations.py:11580), and the sale's effects and
    # the approval's effects are asserted separately against the stock contract:
    # the sale takes its two units out of physical and out of the event's open claim; the
    # approval leaves physical standing (its returns are counted, not re-moved), releases the
    # earlier row's unclaimed remainder and cuts the later row by the shortfall - assignedOpen
    # falls by exactly those two units - while unassigned stays clamped at zero
    # (inventory_models.py:904/:921).
    position_red_after_sale = _positions(alex, uc2_id)[p_red]
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_r1,
                _event_version(alex, event_r1),
                [(slot_r1, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-r1"),
            )
        },
    )
    _wait_until(r1_end + dt.timedelta(seconds=25))
    finalized_r1 = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_r1,
                [{"productId": p_red, "actualQty": 1}],
                0,
                int(red_view(event_r1)["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-r1"),
            )
        },
    )["finalizeShowAndSell"]
    alloc_r2_after = red_alloc(event_r2)
    version_r2_after = int(red_view(event_r2)["version"])
    position_red_after = _positions(alex, uc2_id)[p_red]
    reduction_warnings = [
        w for w in (finalized_r1.get("warnings") or []) if str(w.get("code")) == "AUTOMATIC_ALLOCATION_REDUCTION"
    ]
    verdict(
        "a later event's open allocation is reduced by earlier-event priority at finalization",
        "four boxes, two non-overlapping events holding three each: the earlier approval sells 2, counts the honest return of 1 (no variance), releases the unclaimed box, and the shortfall cuts the LATER event's claim by start-time order - the later allocation row (identified by its event and product) goes allocatedQty 3 -> 2 and remainingQty 3 -> 2, the later event's version moves by one, the campaign balance moves in two distinct steps read at each: the SALE takes its two units out of physical and out of the event's open claim, and the APPROVAL moves physical not at all while assignedOpen falls by exactly two more (the earlier row's released remainder and the later row's cut unit), unassigned staying clamped at zero throughout, and the approval answers exactly one AUTOMATIC_ALLOCATION_REDUCTION warning naming the product with overageQty 1",
        "later row 3 -> 2 (allocated and remaining); later event version +1; balance: sale moves physical -2 and assignedOpen -2, approval moves physical 0 and assignedOpen -2; unassigned zero at every read; one warning naming p_red, overageQty 1",
        f"later row {json.dumps({k: (alloc_r2_before or {}).get(k) for k in ('showAndSellId', 'productId', 'allocatedQty', 'remainingQty')})} -> {json.dumps({k: (alloc_r2_after or {}).get(k) for k in ('allocatedQty', 'remainingQty')})}; version {version_r2_before}->{version_r2_after}; pre-sale physical {position_red_before['kernelPhysicalQty']} assignedOpen {position_red_before['assignedOpenQty']}, post-sale physical {position_red_after_sale['kernelPhysicalQty']} assignedOpen {position_red_after_sale['assignedOpenQty']} unassigned {position_red_after_sale['unassignedKernelQty']}, post-finalize physical {position_red_after['kernelPhysicalQty']} assignedOpen {position_red_after['assignedOpenQty']} unassigned {position_red_after['unassignedKernelQty']}",
        str((alloc_r2_before or {}).get("showAndSellId")) == event_r2
        and str((alloc_r2_before or {}).get("productId")) == p_red
        and int((alloc_r2_before or {}).get("allocatedQty") or 0) == 3
        and int((alloc_r2_after or {}).get("allocatedQty") or 0) == 2
        and int((alloc_r2_after or {}).get("remainingQty") or 0) == 2
        and version_r2_after == version_r2_before + 1
        and int(position_red_after_sale["kernelPhysicalQty"])
        == int(position_red_before["kernelPhysicalQty"]) - 2  # the sale's two units leave physical
        and int(position_red_after_sale["assignedOpenQty"])
        == int(position_red_before["assignedOpenQty"]) - 2  # and the event's open claim
        and int(position_red_after["kernelPhysicalQty"]) == int(position_red_after_sale["kernelPhysicalQty"])
        and int(position_red_after["assignedOpenQty"])
        == int(position_red_after_sale["assignedOpenQty"]) - 2  # release + cut, no more
        and int(position_red_after["unassignedKernelQty"]) == 0
        and int(position_red_after_sale["unassignedKernelQty"]) == 0
        and len(reduction_warnings) == 1
        and str(reduction_warnings[0].get("productId")) == p_red
        and int(reduction_warnings[0].get("overageQty") or 0) == 1,
        f"warnings={json.dumps(reduction_warnings)[:200]}",
        row_id="w190-reduction-priority-cut",
    )

    _wait_until(f_end + dt.timedelta(seconds=25))
    print("[limits] milestone: f-end reached; pool-cap probe next")
    # ---- the whole-event pool cap at approval --------------------------------------------------
    # With the at-boundary sales and the fresh-key control ACTIVE, the event's whole sale pool is
    # 400,997,900 cents - well past MAX_MONEY_CENTS (100,000,000) even though every individual
    # sale is legal. Approval refuses over that pool naming wholePoolCents before writing anything;
    # the board, its version and the finalization answer all stay unchanged. Then the probe sales
    # are VOIDED (a sale leaves the pool only through the product's own void), restoring a pool the
    # approval can take - the order's "finalization write budgets" half. The width board carries a
    # 1,000,000-cent ($10,000) pool and is accepted (both shape sales ACTIVE at its approval).
    view_pre_pool = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})[
        "showAndSell"
    ]
    pool_probe = api.gql_raw(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_f,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_pre_pool["allocations"]
                ],
                999900,
                int(view_pre_pool["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-pool-probe"),
            )
        },
    )
    pool_probe_messages = " ".join(str(err.get("message") or "") for err in (pool_probe.get("errors") or []))
    view_post_pool = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})[
        "showAndSell"
    ]
    verdict(
        "the whole-event sale pool is capped at approval: a board over the pool bound is refused pre-write, and the product's own void restores a finalizable pool",
        "approval over a board whose Σ ACTIVE totalCents sit past the 100,000,000-cent money bound (999,900 CASH, the two at-boundary 100,000,000-cent shapes, and the 99,999,000-cent used-key and fresh-key probe sales, every sale legal) is refused naming wholePoolCents and the 100000000 bound - the bound lands on the SERVER-COMPUTED pool, not the input argument; read back: no finalization is answered, the event is not FINALIZED and its version is unmoved",
        "refused naming wholePoolCents and 100000000; no finalization row; status not FINALIZED; version unmoved",
        f"codes={','.join(_codes(pool_probe)) or 'W'}; names wholePoolCents: {'wholePoolCents' in pool_probe_messages}; names 100000000: {'100000000' in pool_probe_messages}; status {view_pre_pool['status']}->{view_post_pool['status']}; version {view_pre_pool['version']}->{view_post_pool['version']}; finalization answered: {bool(((_winner_data(pool_probe).get('finalizeShowAndSell') or {}).get('finalization')))}",
        (not _won(pool_probe))
        and "wholePoolCents" in pool_probe_messages
        and "100000000" in pool_probe_messages
        and str(view_post_pool["status"]) != "FINALIZED"
        and int(view_post_pool["version"]) == int(view_pre_pool["version"])
        and not ((_winner_data(pool_probe).get("finalizeShowAndSell") or {}).get("finalization")),
    )

    def void_sale(step: str, sale: Mapping[str, Any]) -> None:
        api.gql(
            alex,
            RACE_DOCUMENTS["voidShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_f,
                    "saleId": str(sale["saleId"]),
                    # the create mutation answers revision (ocr finding: an unverified fallback to 1);
                    # refuse loudly rather than void against a guessed version.
                    "saleVersion": {"expectedVersion": int(sale["revision"])},
                    "version": {"expectedVersion": _event_version(alex, event_f)},
                    "reason": "WORK-190 limits lane: probe sale released before approval (a void is the only path off the pool)",
                    "idempotency": {"idempotencyKey": key_of("voidShowAndSellSale", f"limits-void-{step}")},
                }
            },
        )

    # Every probe sale this section wrote is voided BY THE CAPTURED saleId (the reviewer's
    # tracking rule) - never by guessing at a read-back. r13: the approval bound lands on the
    # SERVER-COMPUTED pool (Σ ACTIVE totalCents, payment methods included - a 999,900-cent CHECK
    # contributes in full even with zero expectedCashCents), so every CHECK probe must leave the
    # pool before this board can be approved. The void is the shipped path off the pool.
    for void_step, void_row in (
        ("at-line", at_line_sale),
        ("at-mixed", at_mixed_sale),
        ("changed-content-used-key", reuse_sale),
        ("control", control_sale),
    ):
        if void_row.get("saleId"):
            void_sale(void_step, void_row)
    # Review round 2: with the four probe sales VOIDED, the CASH fixture leaves a 999,900-cent
    # pool. One more CHECK sale (99,000 x 1,000-cent p_money + 1 x 100-cent p_bnd = 99,000,100
    # cents) brings the ACTIVE pool to EXACTLY 100,000,000 cents, so approval at the ceiling is
    # proven alongside the refusal above it. Active sales drop to 2, keeping the board at 84 of
    # the 90 finalization actions.
    exact_pool_sale = api.gql(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                "showAndSellId": event_f,
                "saleAt": (f_start + dt.timedelta(minutes=2)).isoformat(),
                "buyerName": "Pool ceiling exact",
                "lineItems": [
                    {"productId": p_money, "immediateQty": 99000, "weOweQty": 0},
                    {"productId": p_bnd, "immediateQty": 1, "weOweQty": 0},
                ],
                "paymentMethodCode": "CHECK",
                "version": {"expectedVersion": _event_version(alex, event_f)},
                "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", "limits-sale-pool-exact")},
            }
        },
    )["createShowAndSellSale"]["sale"]
    verdict(
        "every accepted maximal fixture finalizes (returns/work/credit complete)",
        "a board whose server-computed ACTIVE pool is exactly 100,000,000 cents approves and credits the worked Scout at that exact ceiling",
        "ACCEPTED; pool == 100000000",
        f"saleId={exact_pool_sale['saleId']} saleTotalCents={exact_pool_sale['totalCents']}",
        int(exact_pool_sale["totalCents"]) == 99000100,
    )
    view_f = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})["showAndSell"]
    returns_f = [
        {
            "productId": pid,
            "actualQty": int(next((a["remainingQty"] for a in view_f["allocations"] if str(a["productId"]) == pid), 0)),
        }
        for pid in view_f["productIds"]
    ]
    # The honest count for p_pri is the allocation's live remainder: the 800-item immediate side
    # of the draw left 0 of its 800 allocated, and the 400-item We Owe side is an obligation, not
    # a return. The shortage against the later claim is not a counting variance here - it is that
    # the draw consumed 200 more than the shelf holds, which is what the priority order settles.
    # The counted cash is every sale the maximal board took, read live: the largest computed sale,
    # the two at-boundary shapes (since VOIDED) and the fresh-key control (since VOIDED). Approval
    # credits the worked Scout to the
    # cent of that whole, and the We Owe reconciliation rides the same approval.
    print("[limits] milestone: pool probe answered; probe sales voided; f finalize next")
    sales_f = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_f})["showAndSellSales"]["items"]
    # Sale status is ACTIVE or VOIDED (schema): the credit pool counts ACTIVE sales, and the cash
    # drawer rides the shipped expectedCashCents projection - the total exactly when the
    # snapshotted method is CASH, nothing otherwise, never parsed from a display name.
    active_sales = [row for row in sales_f if str(row.get("status")) == "ACTIVE"]
    total_cents = sum(int(row.get("totalCents") or 0) for row in active_sales)
    cash_cents = sum(int(row.get("expectedCashCents") or 0) for row in active_sales)
    print(
        f"[limits] finalize-F pool={total_cents} cash={cash_cents} sales={[(r['status'], r['totalCents'], r['expectedCashCents']) for r in sales_f]}"
    )
    finalized = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_f,
                returns_f,
                cash_cents,
                int(view_f["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-f"),
            )
        },
    )["finalizeShowAndSell"]
    credit_rows = finalized["scoutAllocations"]
    # The field texts of this verdict and of the width-board finalization and the preflight
    # maximal-set row are consumed VERBATIM as lookup keys by the review (AREAS local rows in
    # tests/e2e/show_sell_stage6_review.py) - renaming one without updating the review breaks the
    # aggregate review with a missing-row failure. Keep notes in the detail argument, not the field.
    verdict(
        "every accepted maximal fixture finalizes (returns/work/credit complete)",
        "finalization answers every product's returns, exact cent credit for the worked Scout",
        "FINALIZED; exactly one credit at the whole live sale pool",
        f"status=FINALIZED; one credit to the worked Scout at the whole live sale pool {total_cents} (exactly the 100,000,000-cent MAX_MONEY_CENTS ceiling: the CASH fixture {computed} plus the CHECK pool-exact sale 99,000,100; every probe CHECK sale - boundary shapes, the changed-content used-key sale, the fresh-key control - stands VOIDED by captured saleId; cash reconciliation counts only the {cash_cents} CASH-cent pool)",
        str(finalized["event"]["status"]) == "FINALIZED"
        and total_cents == 100000000
        and len(credit_rows) == 1
        and str(credit_rows[0]["profileId"]) == blake_profile
        and int(credit_rows[0]["amountCents"]) == 100000000,
        f"warnings={json.dumps(finalized.get('warnings'))[:120]}",
        row_id="w190-maximal-credit",
    )
    board_after = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})["showAndSell"]
    verdict(
        "the finalized fixture carries the 20-slot board and the capacity-100 slot",
        "the FINALIZED approval stands over the same twenty-slot board with the capacity-100 slot",
        "20 slots; max capacity 100",
        f"slots={len(board_after['slots'])}; maxCapacity={max(int(sl['capacity']) for sl in board_after['slots'])}",
        len(board_after["slots"]) == 20 and max(int(sl["capacity"]) for sl in board_after["slots"]) == 100,
    )

    # ---- the SALE plans' own write budgets: the largest immediate and mixed sale plans ----------
    # The width board's growth probed ASSIGNMENT against finalization feasibility; what the order
    # still owes is the largest sale PLAN each shape supports under the sale transaction's own
    # write budget, and the first sale plan past it. On a dedicated board (w2, disjoint window so
    # its Scout commitments do not collide), every catalog product the board can legally hold is
    # allocated, and immediate sales grow 16 -> 20 -> 24 -> 25 -> 30 -> 40 -> 50 one-unit lines
    # across distinct products (duplicated lines consume one allocation - measured behaviour).
    # The largest accepted width is then taken in the mixed shape too, the first refused plan is
    # witnessed unmoved (event version, allocation rows, sale count read around it), and the
    # largest accepted fixtures stand ACTIVE into this board's approval.
    w2_start = f_start + dt.timedelta(minutes=12)
    w2_end = f_start + dt.timedelta(minutes=14)
    event_w2 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits sale-width {data_id}",
                    w2_start.isoformat(),
                    w2_end.isoformat(),
                    we_owe_enabled=True,
                    idempotency_key=key_of("createShowAndSell", "limits-w2"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventW2"] = event_w2
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w2,
                # Sized WELL above the cumulative ladder consumption (every accepted step draws
                # again from the same board): stock is never the reason a step is refused, so any
                # refusal inside the ladder can only be a budget answer, and a full-ladder
                # acceptance is a clean statement that no sale-plan budget sits below the money
                # and stock ceilings.
                [(p_a, 16), (p_b, 16), (p_bnd, 600), (p_pri, 16)] + [(pid, 16) for pid in probe_ids[:12]],
                1,
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-w2a"),
            )
        },
    )
    # Seventeen allocations: the assignment-time finalization preflight refuses boards whose plan
    # passes 90 actions, so this board stays inside what the shipped guard (and its own approval)
    # can carry - 16 in one batch plus a 17th, mirroring the 16-product batch shape.
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w2,
                [(probe_ids[12], 16)],
                _event_version(alex, event_w2),
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-w2b"),
            )
        },
    )
    slot_w2 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_w2,
                    _event_version(alex, event_w2),
                    w2_start.isoformat(),
                    w2_end.isoformat(),
                    5,
                    label="Sale-width shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-w2"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_w2,
                slot_w2,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-w2"),
            )
        },
    )
    # Lines cycle across the 17 allocated products (probe_ids[13] may stand on the width board's
    # disjoint plan, and p_red belongs to the reduction fixture's accounting - both excluded).
    w2_sale_ids = [p_a, p_b, p_bnd, p_pri] + probe_ids[:13]

    def w2_lines(count: int, mixed: bool) -> list[dict[str, Any]]:
        lines = [
            {"productId": w2_sale_ids[i % len(w2_sale_ids)], "immediateQty": 1, "weOweQty": 0} for i in range(count)
        ]
        if mixed:
            lines[0] = {"productId": p_bnd, "immediateQty": 0, "weOweQty": 1}
        return lines

    def w2_sale(step: str, count: int, mixed: bool = False) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_w2,
                    "saleAt": (w2_start + dt.timedelta(seconds=30)).isoformat(),
                    "buyerName": f"Sale width {step}",
                    "lineItems": w2_lines(count, mixed),
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_w2)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", f"limits-w2-sale-{step}")},
                }
            },
        )

    def w2_witness() -> tuple[int, int, int, int]:
        return (
            _event_version(alex, event_w2),
            sum(
                int(a["remainingQty"])
                for a in api.gql(
                    alex,
                    stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
                    {"unitCampaignId": uc2_id, "showAndSellId": event_w2, "page": {"limit": 40}},
                )["eventInventoryAllocations"]["items"]
            ),
            len(api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w2})["showAndSellSales"]["items"]),
            len(
                api.gql(alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_w2})[
                    "weOweObligations"
                ]["items"]
            ),
        )

    _wait_until(w2_start + dt.timedelta(seconds=20))
    ladder = [16, 17, 20, 25, 30, 34]
    largest_accepted = 0
    largest_sale: dict[str, Any] = {}
    refused_width: dict[str, Any] = {}
    refused_count = 0
    refused_witness_before: tuple[int, int, int, int] = (0, 0, 0, 0)
    refused_witness_after: tuple[int, int, int, int] = (0, 0, 0, 0)
    for width in ladder:
        witness_before = w2_witness()
        attempt = w2_sale(f"imm{width}", width)
        if _won(attempt):
            largest_accepted = width
            largest_sale = ((_winner_data(attempt).get("createShowAndSellSale") or {}).get("sale")) or {}
        else:
            refused_width = attempt
            refused_count = width
            refused_witness_before = witness_before
            refused_witness_after = w2_witness()
            break
    refused_messages = " ".join(str(err.get("message") or "") for err in (refused_width.get("errors") or []))
    verdict(
        "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
        "immediate sale plans grow across distinct products on fresh ample stock (allocations sized above the cumulative ladder draw, so no step can be refused for availability); either a width is refused - version, allocation remaining, sale count and obligation count all witnessed unmoved around it - or the full ladder is accepted, measuring that the shipped product applies NO sale-plan width budget below its money and stock ceilings, in which case the first over-budget sale plans are the money-boundary refusals proven fail-before-write with their controls on the boundary board",
        "largest accepted recorded; a refusal (if any) leaves version, allocations, sales and obligations unmoved",
        f"largest accepted={largest_accepted} lines (saleId set: {bool(largest_sale.get('saleId'))}); first refused={refused_count or 'none inside the ladder'}; codes={','.join(_codes(refused_width)) or 'ACCEPTED-LADDER'}; messages={refused_messages[:180]}; witness {refused_witness_before}->{refused_witness_after}",
        largest_accepted >= 16
        and (
            (bool(refused_width) and not _won(refused_width) and refused_witness_after == refused_witness_before)
            or (not refused_width and largest_accepted == ladder[-1])
        ),
    )
    # round-nine finding: plan WIDTH means distinct products, because the sale planner groups the
    # immediate stock writes by product (show_and_sell_sale_models.py:925). The twin below sells
    # the SAME distinct-product set in one line each, so the two plans carry identical stock-write
    # width; both accepted measures that the shipped SALE path answers no finalization-style
    # 90-action preflight - the documented action ceiling sits on the FINALIZATION plan and is
    # enforced at assignment (the grow row above, refusal replayed marker-free with version,
    # rows and a valid same-key control as the no-write evidence), while the first budget a SALE
    # plan meets is the money ceiling, proven fail-before-write with controls on the boundary
    # board. The computed widths ride the observed text.
    twin = w2_sale("twin-17-distinct", 17)
    twin_sale = ((_winner_data(twin).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
        "width twin on the same board: the 17-line one-each plan and the 34-line two-each plan over the SAME 17 distinct products both accepted - the planner groups stock writes by product, so the sale transaction width is the distinct-product count, and no action-budget refusal stands on the sale path below that; the shipped action refusals are the assignment-time finalization preflight (grow row, marker-free) and the sale money ceiling (boundary board)",
        "both accepted; widths recorded",
        f"twin codes={','.join(_codes(twin)) or 'W'} saleId set: {bool(twin_sale.get('saleId'))}; widest accepted ladder step={largest_accepted} lines over {len(w2_sale_ids)} distinct products",
        _won(twin) and bool(twin_sale.get("saleId")),
    )
    mixed_large = w2_sale(f"mixed{largest_accepted}", largest_accepted, mixed=True)
    mixed_sale = ((_winner_data(mixed_large).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
        "the same width in the mixed shape (a We Owe line inside the full plan) is accepted at the largest supported width",
        f"accepted at {largest_accepted} lines",
        f"codes={','.join(_codes(mixed_large)) or 'W'}; saleId set: {bool(mixed_sale.get('saleId'))}",
        _won(mixed_large) and bool(mixed_sale.get("saleId")),
    )
    print(f"[limits] w2 ladder done: largest accepted={largest_accepted}, refused={refused_count or 'none'}")
    _wait_until(w2_end + dt.timedelta(seconds=25))
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_w2,
                _event_version(alex, event_w2),
                [(slot_w2, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-w2"),
            )
        },
    )
    view_w2 = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_w2})["showAndSell"]
    sales_w2 = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w2})["showAndSellSales"]["items"]
    active_w2 = [row for row in sales_w2 if str(row.get("status")) == "ACTIVE"]
    total_w2 = sum(int(row.get("totalCents") or 0) for row in active_w2)
    cash_w2 = sum(int(row.get("expectedCashCents") or 0) for row in active_w2)
    print(
        f"[limits] finalize-W2 pool={total_w2} cash={cash_w2} largest={largest_accepted} refused={refused_count or 'none'}"
    )
    finalized_w2 = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_w2,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_w2["allocations"]
                ],
                cash_w2,
                int(view_w2["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-w2"),
            )
        },
    )["finalizeShowAndSell"]
    credit_w2 = finalized_w2["scoutAllocations"]
    verdict(
        "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
        "the largest accepted immediate and mixed sale fixtures stand ACTIVE into this board's approval: FINALIZED with returns for every allocated product and exact cent credit to the worked Scout at the live pool",
        "FINALIZED; credit equals the live ACTIVE pool",
        f"status={finalized_w2['event']['status']}; pool={total_w2}; allocations={len(view_w2['allocations'])}; credits={[(c['profileId'], c['amountCents']) for c in credit_w2]}",
        str(finalized_w2["event"]["status"]) == "FINALIZED"
        and len(credit_w2) == 1
        and str(credit_w2[0]["profileId"]) == profile1
        and int(credit_w2[0]["amountCents"]) == total_w2,
        f"warnings={json.dumps(finalized_w2.get('warnings'))[:120]}",
    )

    # ---- the SALE's own 90-action write-plan ceiling, located on its own board -----------------
    # The sale handler runs its writes through the capped WritePlan (unit_operations.py executes
    # the plan; mutations.py re-checks MAX_TRANSACTION_ACTIONS = 90, data model 8.10). Stock caps
    # the immediate shape (19 products is the whole catalog this board can carry), and repeated
    # lines share one product's writes - so the plan the SALE path can drive past 90 actions is
    # the We Owe shape: every owed product stages its obligation row on top of the stock trio.
    # A dedicated no-work board (w3, no slot, no signup: its own finalization plan stays inside
    # the assignment guard at 19 allocations) sells owed-only plans across k distinct products
    # until the shipped guard refuses one naming the ceiling; the largest accepted immediate and
    # mixed plans then stand ACTIVE into this board's approval.
    w3_start = f_start + dt.timedelta(minutes=16)
    w3_end = f_start + dt.timedelta(minutes=18)
    event_w3 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits sale-budget {data_id}",
                    w3_start.isoformat(),
                    w3_end.isoformat(),
                    we_owe_enabled=True,
                    idempotency_key=key_of("createShowAndSell", "limits-w3"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventW3"] = event_w3
    w3_products = [p_a, p_b, p_bnd, p_pri] + list(probe_ids) + [overflow_ids[0]]
    # Stock sized for two boards sharing this window: the shipped overlap guard counts
    # concurrent commitments per product (r20 measured: 10+10 over 12 sellable is an overage
    # CONFLICT), and every product in this set holds at least 10 - r17-r19 assigned 10 to one
    # board without refusal - so 5+5 across the boundary and fixture boards is inside both the
    # single-board and the overlap limit while covering every sale the lane writes (at most
    # two immediate units of any product).
    for batch_index, batch in enumerate((w3_products[:16], w3_products[16:])):
        assign_w3 = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_w3,
                    [(pid, 5) for pid in batch],
                    _event_version(alex, event_w3),
                    idempotency_key=key_of("assignShowAndSellInventory", f"limits-assign-w3-{batch_index}"),
                )
            },
        )
        if not _won(assign_w3):
            raise RuntimeError(f"limits w3 assign refused: {_codes(assign_w3)} {json.dumps(assign_w3)[:400]}")

    def w3_sale(step: str, lines: list[dict[str, Any]]) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_w3,
                    "saleAt": (w3_start + dt.timedelta(seconds=30)).isoformat(),
                    "buyerName": f"Sale budget {step}",
                    "lineItems": lines,
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_w3)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", f"limits-w3-{step}")},
                }
            },
        )

    def w4_sale(step: str, lines: list[dict[str, Any]]) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_w4,
                    "saleAt": (w4_start + dt.timedelta(seconds=30)).isoformat(),
                    "buyerName": f"Mixed fixture {step}",
                    "lineItems": lines,
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_w4)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", f"limits-w4-{step}")},
                }
            },
        )

    def w3_witness() -> tuple[int, int, int]:
        return (
            _event_version(alex, event_w3),
            len(api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w3})["showAndSellSales"]["items"]),
            len(
                api.gql(alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_w3})[
                    "weOweObligations"
                ]["items"]
            ),
        )

    # r16 measured the SPLIT-03 rule on this board from the finalize side: a pool with cents
    # needs confirmed Scout work before the approval can split it - so w3 carries one slot and
    # one signup (minted while SCHEDULED, as the shipped guard requires), confirmed once live.
    slot_w3 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_w3,
                    _event_version(alex, event_w3),
                    w3_start.isoformat(),
                    w3_end.isoformat(),
                    5,
                    label="Sale-budget shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-w3"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_w3,
                slot_w3,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-w3"),
            )
        },
    )
    # An INDEPENDENT equivalent fixture board for the mixed boundary (round-twelve finding:
    # voided obligation rows stay in the preflight budget, so an equivalent baseline for the
    # mixed probe means an equivalent event, not a voided one). Same window, same products,
    # same worked-signup participant set, its own clean rows.
    # The fixture board runs immediately AFTER the boundary board's window: a Scout may not
    # hold two overlapping Show & Sell places (r21 measured the refusal), so profile1's worked
    # slots must sit at disjoint hours even across two equivalent boards. The sale phase for
    # this board therefore runs after the boundary board's approval, once its own window opens.
    w4_start = w3_end
    w4_end = w3_end + dt.timedelta(minutes=2)
    event_w4 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits mixed-fixture {data_id}",
                    w4_start.isoformat(),
                    w4_end.isoformat(),
                    we_owe_enabled=True,
                    idempotency_key=key_of("createShowAndSell", "limits-w4"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventW4"] = event_w4
    for batch_index, batch in enumerate((w3_products[:16], w3_products[16:])):
        assign_w4 = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_w4,
                    [(pid, 5) for pid in batch],
                    _event_version(alex, event_w4),
                    idempotency_key=key_of("assignShowAndSellInventory", f"limits-assign-w4-{batch_index}"),
                )
            },
        )
        if not _won(assign_w4):
            raise RuntimeError(f"limits w4 assign refused: {_codes(assign_w4)} {json.dumps(assign_w4)[:400]}")
    slot_w4 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_w4,
                    _event_version(alex, event_w4),
                    w4_start.isoformat(),
                    w4_end.isoformat(),
                    5,
                    label="Mixed-fixture shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-w4"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_w4,
                slot_w4,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-w4"),
            )
        },
    )
    _wait_until(w3_start + dt.timedelta(seconds=20))
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_w3,
                _event_version(alex, event_w3),
                [(slot_w3, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-w3"),
            )
        },
    )
    # largest immediate: every distinct product, one unit - accepted at the whole-catalog width.
    imm_max = w3_sale("immediate-19", [{"productId": pid, "immediateQty": 1, "weOweQty": 0} for pid in w3_products])
    imm_sale = ((_winner_data(imm_max).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "the whole-catalog immediate plan (19 distinct products, one line each) is accepted - immediate stock writes group by product and stay inside the plan ceiling at the catalog's full width",
        "accepted",
        f"codes={','.join(_codes(imm_max)) or 'W'}; saleId set: {bool(imm_sale.get('saleId'))}",
        _won(imm_max) and bool(imm_sale.get("saleId")),
    )

    owed_largest = 0
    # r17/r18 measured the guard that refuses a SALE plan past the ceiling: the SALE runs the
    # finalization-feasibility preflight over its own resulting plan (unit_operations.py:11568,
    # before the sale builds its write plan) - the refusal names the shipped 90-action cap
    # ("would need 91 actions to finalize, over the 90 a single transaction allows").
    # Round twelve: voiding a sale does NOT release its budget - the preflight counts obligation
    # rows whatever their state (unit_operations.py:11817, :11863), so a void-restored baseline is
    # not a clean baseline (r19 measured candidate three refused at 92 = the 89-action clean plan
    # plus three historical rows). Equivalent baselines therefore need the walk never to write on
    # the way down: it DESCENDS from six distinct products to the first acceptance, so every
    # candidate is priced against the same baseline - nineteen allocations, one worked signup, and
    # only the whole-catalog immediate sale on the board (repository estimator: 86 + k actions for
    # k obligations). The refusals at largest+1 and largest+2 name their own plan's action counts,
    # and the counts differ by exactly one per obligation.
    owed_keys: dict[int, str] = {}
    owed_refusals: dict[int, dict[str, Any]] = {}
    for k in (6, 5, 4, 3, 2, 1):
        step = f"owed-{k}"
        owed_keys[k] = key_of("createShowAndSellSale", f"limits-w3-{step}")
        witness = w3_witness()
        attempt = w3_sale(step, [{"productId": pid, "immediateQty": 0, "weOweQty": 1} for pid in w3_products[:k]])
        print(f"[limits] w3 owed k={k} won={_won(attempt)} codes={_codes(attempt) or 'W'}")
        if _won(attempt):
            owed_largest = k
            break
        owed_refusals[k] = {"attempt": attempt, "before": witness, "after": w3_witness()}
    owed_refused_k = owed_largest + 1
    owed_refusal = owed_refusals.get(owed_refused_k, {}).get("attempt") or {}
    owed_key = owed_keys.get(owed_refused_k, "")
    owed_before = owed_refusals.get(owed_refused_k, {}).get("before") or (0, 0, 0)
    owed_after = owed_refusals.get(owed_refused_k, {}).get("after") or (0, 0, 0)

    def _named_actions(refusal: Mapping[str, Any]) -> int:
        text = " ".join(str(err.get("message") or "") for err in (refusal.get("errors") or []))
        marker = "would need "
        start_at = text.find(marker)
        if start_at < 0:
            return -1
        digits = ""
        for ch in text[start_at + len(marker) :]:
            if ch.isdigit():
                digits += ch
            else:
                break
        return int(digits) if digits else -1

    named_at_boundary = _named_actions(owed_refusal)
    named_above = _named_actions(owed_refusals.get(owed_refused_k + 1, {}).get("attempt") or {})
    owed_messages = " ".join(str(err.get("message") or "") for err in (owed_refusal.get("errors") or []))
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "owed-only plans walked DOWN from six distinct products to the first acceptance on a boundary board that never writes on the way down - a round-twelve finding: voided obligation rows still count against the preflight budget, so no void restores a clean baseline; the largest accepted k is recorded and k+1 and k+2 are refused by the sale-triggered finalization preflight naming the shipped 90-action ceiling with EXACT counts - 91 actions at the first over-budget width, 92 one obligation further, one action per obligation over the 86-action baseline of nineteen allocations, one worked signup and the whole-catalog immediate sale; every refusal leaves version, sale count and obligation count unmoved",
        f"largest accepted owed width: {owed_largest or 'none inside the walk'}; k+1 refused naming 91 actions, k+2 naming 92; witness unmoved across every refusal",
        f"largest accepted k={owed_largest}; named actions k+1={named_at_boundary}; named actions k+2={named_above}; refused widths={sorted(owed_refusals)}; codes={','.join(_codes(owed_refusal)) or 'NONE'}; messages={owed_messages[:200]}; witness {owed_before}->{owed_after}",
        owed_largest > 0
        and owed_refused_k in owed_refusals
        and owed_refused_k + 1 in owed_refusals
        and all(entry["after"] == entry["before"] for entry in owed_refusals.values())
        and named_at_boundary == 91
        and named_above == 92,
    )
    # The replay's own pair brackets only the replay (the walk's accepted width lands between
    # the refusal and the replay, so the ladder's refusal pair is not the replay's baseline).
    owed_before = w3_witness()
    replay_w3 = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                "showAndSellId": event_w3,
                "saleAt": (w3_start + dt.timedelta(seconds=30)).isoformat(),
                "buyerName": f"Sale budget owed-{owed_largest + 1}",
                "lineItems": [
                    {"productId": pid, "immediateQty": 0, "weOweQty": 1} for pid in w3_products[:owed_refused_k]
                ],
                "paymentMethodCode": "CHECK",
                "version": {"expectedVersion": _event_version(alex, event_w3)},
                "idempotency": {"idempotencyKey": owed_key},
            }
        },
    )
    replay_after = w3_witness()
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "the first over-budget request re-asked under its own key answers the same refusal, and version, sale count and obligation count stay unmoved across the replay itself (the walk's accepted width lands between the refusal and this replay, so the replay is bracketed by its own pair; the ladder row already asserts the per-refusal pairs - together they show the guard stages no write past the ceiling, no marker)",
        f"same codes={','.join(_codes(owed_refusal))}; witness unmoved",
        f"replay codes={','.join(_codes(replay_w3)) or 'W'}; replay witness pair {owed_before}->{replay_after}",
        bool(owed_refusal) and _codes(replay_w3) == _codes(owed_refusal) and replay_after == owed_before,
    )
    _wait_until(w3_end + dt.timedelta(seconds=25))
    view_w3 = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_w3})["showAndSell"]
    sales_w3 = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w3})["showAndSellSales"]["items"]
    active_w3 = [row for row in sales_w3 if str(row.get("status")) == "ACTIVE"]
    total_w3 = sum(int(row.get("totalCents") or 0) for row in active_w3)
    cash_w3 = sum(int(row.get("expectedCashCents") or 0) for row in active_w3)
    finalized_w3 = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_w3,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_w3["allocations"]
                ],
                cash_w3,
                int(view_w3["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-w3"),
            )
        },
    )["finalizeShowAndSell"]
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "the boundary board itself approves with its accepted owed plan and the whole-catalog immediate sale ACTIVE - the 91-action plan was refused, the 90-action plan was accepted, and this approval commits exactly that 90-action plan: FINALIZED answers returns for all nineteen allocations, settles the accepted plan's obligations inside the approval, and credits the worked Scout at the live pool (SPLIT-03 was measured from this side too: a pool with cents needs confirmed Scout work before the approval can split it)",
        "FINALIZED; nineteen allocation rows answered; one credit at the live pool equal to the live ACTIVE pool",
        f"status={finalized_w3['event']['status']}; accepted owed width={owed_largest}; active sales into approval={len(active_w3)}; pool={total_w3}; allocations={len(view_w3['allocations'])}; credits={[(c['profileId'], c['amountCents']) for c in finalized_w3['scoutAllocations']]}",
        str(finalized_w3["event"]["status"]) == "FINALIZED"
        and len(active_w3) == 2
        and len(view_w3["allocations"]) == len(w3_products)
        and len(finalized_w3["scoutAllocations"]) == 1
        and str(finalized_w3["scoutAllocations"][0]["profileId"]) == profile1
        and int(finalized_w3["scoutAllocations"][0]["amountCents"]) == total_w3,
        f"warnings={json.dumps(finalized_w3.get('warnings'))[:120]}",
    )
    # The fixture board's own live phase, after the boundary board's approval: the same
    # whole-catalog immediate baseline, then the MIXED boundary - two immediate lines over
    # already-allocated products plus one We Owe line for each of `width` further products,
    # starting at the boundary board's largest accepted owed width (mixed adds no allocations,
    # so the preflight prices it identically - that equivalence is what the fixture proves at
    # approval). It descends one owed unit at a time only if the guard refuses.
    _wait_until(w4_start + dt.timedelta(seconds=20))
    # Work is confirmed only while the event is active/ended/reopened (r23 measured the
    # SCHEDULED refusal) - the fixture board's confirmation waits for its own window.
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_w4,
                _event_version(alex, event_w4),
                [(slot_w4, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-w4"),
            )
        },
    )
    imm_w4 = w4_sale("immediate-19", [{"productId": pid, "immediateQty": 1, "weOweQty": 0} for pid in w3_products])
    imm_w4_sale = ((_winner_data(imm_w4).get("createShowAndSellSale") or {}).get("sale")) or {}
    if not (_won(imm_w4) and imm_w4_sale.get("saleId")):
        raise RuntimeError(f"limits w4 immediate fixture refused: {_codes(imm_w4)}")
    # The MIXED boundary is probed on the independent equivalent fixture board: two immediate
    # lines over already-allocated products plus one We Owe line for each of `width` further
    # products, starting at the boundary board's largest accepted owed width (mixed adds no
    # allocations, so the preflight prices it identically - that equivalence is what the
    # fixture proves at approval). It descends one owed unit at a time only if the guard refuses.
    mixed_width = max(owed_largest, 1)
    while True:
        mixed_w4 = w4_sale(
            f"mixed-{mixed_width}",
            [{"productId": pid, "immediateQty": 1, "weOweQty": 0} for pid in w3_products[:2]]
            + [{"productId": pid, "immediateQty": 0, "weOweQty": 1} for pid in w3_products[2 : 2 + mixed_width]],
        )
        if _won(mixed_w4) or mixed_width <= 1:
            break
        mixed_width -= 1
    print(f"[limits] w4 mixed accepted at owed width={mixed_width if _won(mixed_w4) else 'none'}")
    mixed_w4_sale = ((_winner_data(mixed_w4).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "on the independent equivalent fixture board - nineteen allocations, one worked signup, the whole-catalog immediate sale active, none of the boundary board's rows - the mixed plan carrying the boundary board's largest accepted obligation width (immediate lines over two already-allocated products plus one We Owe line each for further products) is accepted at write time and stands ACTIVE: the mixed shape is priced like the owed-only shape at the same width because it adds no allocations, and its refusal (if the width had descended) would name the same ceiling",
        f"mixed accepted at owed width {mixed_width} equal to the boundary largest {owed_largest}; saleId set",
        f"mixed codes={','.join(_codes(mixed_w4)) or 'W'}; owed width={mixed_width}; totalCents={mixed_w4_sale.get('totalCents')}",
        _won(mixed_w4) and bool(mixed_w4_sale.get("saleId")) and mixed_width == owed_largest,
    )
    _wait_until(w4_end + dt.timedelta(seconds=25))
    # The independent fixture board approves with the largest accepted MIXED sale still ACTIVE
    # and its obligations present (round-twelve finding: the claimed maximum must be proven at
    # the approval itself, on a board whose budget was never spent by the boundary walk).
    view_w4 = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_w4})["showAndSell"]
    sales_w4 = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w4})["showAndSellSales"]["items"]
    active_w4 = [row for row in sales_w4 if str(row.get("status")) == "ACTIVE"]
    total_w4 = sum(int(row.get("totalCents") or 0) for row in active_w4)
    cash_w4 = sum(int(row.get("expectedCashCents") or 0) for row in active_w4)
    obligations_w4_pre = api.gql(
        alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_w4}
    )["weOweObligations"]["items"]
    finalized_w4 = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_w4,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_w4["allocations"]
                ],
                cash_w4,
                int(view_w4["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-w4"),
            )
        },
    )["finalizeShowAndSell"]
    obligations_w4_post = api.gql(
        alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_w4}
    )["weOweObligations"]["items"]
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "the independent fixture board approves with the largest accepted mixed sale still ACTIVE and its obligations rows present: FINALIZED answers returns for all nineteen allocations, settles those obligations against the approved version, and credits the worked Scout at the live pool - the mixed maximum lives and dies by the same 90-action plan the sale-triggered preflight guarded at write time",
        "FINALIZED; mixed sale ACTIVE into the approval; obligation rows present before and after; nineteen allocation rows answered; one credit at the live pool",
        f"status={finalized_w4['event']['status']}; active sales into approval={len(active_w4)} (mixed saleId among them: {any(str(r.get('saleId')) == str(mixed_w4_sale.get('saleId')) for r in active_w4)}); obligations pre={len(obligations_w4_pre)} post={len(obligations_w4_post)}; pool={total_w4}; allocations={len(view_w4['allocations'])}; credits={[(c['profileId'], c['amountCents']) for c in finalized_w4['scoutAllocations']]}",
        str(finalized_w4["event"]["status"]) == "FINALIZED"
        and len(active_w4) == 2
        and any(str(r.get("saleId")) == str(mixed_w4_sale.get("saleId")) for r in active_w4)
        and len(obligations_w4_pre) == mixed_width
        and len(obligations_w4_post) == mixed_width
        and len(view_w4["allocations"]) == len(w3_products)
        and len(finalized_w4["scoutAllocations"]) == 1
        and str(finalized_w4["scoutAllocations"][0]["profileId"]) == profile1
        and int(finalized_w4["scoutAllocations"][0]["amountCents"]) == total_w4,
        f"warnings={json.dumps(finalized_w4.get('warnings'))[:120]}",
    )


def limits_teardown(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Take the limits lane back: maximal fixtures cancelled, the extra Unit Campaign and catalog
    deleted, then the standard slice teardown and one sweep over every token this lane minted."""
    from tests.e2e import show_sell_stage3_lane as lane3

    census = residue_census(tokens, ctx)

    data_id = str(ctx["dataId"])
    cleanup: list[dict[str, str]] = []
    for event_key in (
        "limitsEventW4",
        "limitsEventW3",
        "limitsEventW2",
        "limitsEventR2",
        "limitsEventR1",
        "limitsEventW",
        "limitsEventG",
        "limitsEventF",
    ):
        event_id = str(ctx.get(event_key) or "")
        if not event_id:
            continue
        # These boards are watched open and closed by the lane itself: past startAt the shipped rule
        # finishes an event by FINALIZING it, never by cancelling it. Reopen-then-cancel (the old step)
        # was a refusal the old gate silently swallowed - the ACTIVE-event residue this card's review
        # caught. The state-fit close is the honest path: an approved board stays approved history,
        # attributed by the census; a board still open is finalized with its live counts.
        cleanup.append(
            stage3.run_cleanup_step(
                f"6.4.1 close the limits event {event_id[:8]} (finalize by state; cancel only pre-start)",
                lambda event_id=event_id: _close_event_step(
                    tokens["alex"], event_id, data_id, f"limits-close-{event_key.removeprefix('limitsEvent')}"
                ),
            )
        )
    limits_uc = str(ctx.get("limitsUnitCampaignId") or "")
    for scout_key, key_tag in (("limitsScoutCampaign2", "w"), ("limitsScoutCampaign", "3")):
        sc = ctx.get(scout_key) or {}
        if not (limits_uc and sc):
            continue
        with contextlib.suppress(api.GraphQLError):
            roster = api.gql(
                tokens["alex"], stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": limits_uc}
            )["unitCampaignRoster"]["items"]
            mem = next((r for r in roster if r.get("campaignId") == sc["campaignId"]), None)
            if mem:
                cleanup.append(
                    stage3.run_cleanup_step(
                        f"6.4.1 remove the limits Scout join ({key_tag})",
                        lambda sc=sc, mem=mem: (
                            api.gql(
                                tokens["alex"],
                                DOCUMENTS["removeUnitCampaignMembership"],
                                {
                                    "input": stage2.remove_membership_input(
                                        limits_uc,
                                        str(sc["campaignId"]),
                                        int(mem.get("version") or 1),
                                        1,
                                        idempotency_key=stage3.idempotency_key_for(
                                            "removeUnitCampaignMembership", data_id, f"limits-remove-sc{key_tag}"
                                        ),
                                    )
                                },
                            )
                            and "removed"
                        ),
                    )
                )
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    f"6.4.1 delete the limits Scout Campaign ({key_tag})",
                    lambda sc=sc: (
                        api.gql(
                            tokens["morgan"],
                            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"],
                            {"campaignId": str(sc["campaignId"])},
                        )
                        and "deleted"
                    ),
                )
            )
    cleanup.extend(lane3.teardown(tokens["alex"], tokens["morgan"], ctx["lane"], ctx.get("progress") or {}))
    membership2 = ctx.get("membership2") or {}
    blake_campaign = str(membership2.get("campaignId") or "")
    if blake_campaign and not ctx.get("membership2Removed"):
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.4.1 remove the second roster join",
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
                                        "removeUnitCampaignMembership", data_id, "limits-remove-second"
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
                    "6.4.1 delete the second Scout Campaign",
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
    tokens_for_sweep = (
        sweep_tokens(ctx["lane"], ctx.get("progress") or {})
        + extra_sweep_tokens(ctx, tokens)
        + [f"idem={stage3.idempotency_key_for(op, data_id, step)}" for op, step in (ctx.get("raceKeys") or [])]
        + [
            f"idem={stage3.idempotency_key_for(op, data_id, step)}"
            for op, step in (
                ("cancelShowAndSell", "limits-cancel-G"),
                ("cancelShowAndSell", "limits-cancel-F"),
                ("reopenShowAndSell", "limits-reopen-F"),
                ("finalizeShowAndSell", "limits-close-W3"),
                ("finalizeShowAndSell", "limits-close-W2"),
                ("finalizeShowAndSell", "limits-close-R2"),
                ("finalizeShowAndSell", "limits-close-R1"),
                ("finalizeShowAndSell", "limits-close-W"),
                ("finalizeShowAndSell", "limits-close-G"),
                ("finalizeShowAndSell", "limits-close-F"),
                ("removeUnitCampaignMembership", "limits-remove-sc3"),
                ("removeUnitCampaignMembership", "limits-remove-scw"),
                ("removeUnitCampaignMembership", "limits-remove-second"),
            )
        ]
        + ([f"unit-campaign={limits_uc.split('#', 1)[-1]}" for _ in [0] if limits_uc] if limits_uc else [])
        + (
            [f"campaign={str((ctx.get('limitsScoutCampaign') or {}).get('campaignId') or '').split('#', 1)[-1]}"]
            if ctx.get("limitsScoutCampaign")
            else []
        )
        + (
            [f"campaign={str((ctx.get('limitsScoutCampaign2') or {}).get('campaignId') or '').split('#', 1)[-1]}"]
            if ctx.get("limitsScoutCampaign2")
            else []
        )
        + ([f"campaign={blake_campaign.split('#', 1)[-1]}"] if blake_campaign else [])
    )
    code, blocked, lines = stage2.fixture_sweep(tokens_for_sweep)
    if ctx.get("catalog16"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.4.1 delete the 16-product catalog",
                lambda: _delete_catalog_after_sweep(tokens["alex"], str(ctx["catalog16"]["catalogId"])),
            )
        )
    classes = lane3.classify_sweep(lines)
    return {
        "exitCode": code,
        "rows": cleanup,
        "classes": classes,
        "unproven": _sweep_gate(classes, blocked, code, census, cleanup)["unproven"],
        "verdict": _sweep_gate(classes, blocked, code, census, cleanup)["verdict"],
    }


# ---------------------------------------------------------------------------------------------
# Leaf 6.4.1b — the over-90 half of the operating-limit order: plans above the 90-action
# ceiling must fail before a single DynamoDB call (data model SS8.10, EVT-M-04-03).
# ---------------------------------------------------------------------------------------------

PREFLIGHT_SCENARIOS = (
    "91-product assignment: refused pre-write with zero partials",
    "a refused oversized plan commits nothing: the same key answers the same refusal",
    "splits land until the event would become un-finalizable; the feasibility preflight refuses pre-write",
    "the maximal landable fixture finalizes atomically",
)


def run_preflight_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
    """SS6.4.1's "over-90 plans fail before writing", end to end on dev."""
    os.environ.setdefault("TEST_QA_SHOW_SELL_BASE_URL", app)
    if not os.environ.get("TEST_USER_POOL_CLIENT_ID", "").strip():
        captured = capture_deployed_app_config(app)
        os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    tokens = {persona: lane_sign_in(fixture) for persona, fixture in PERSONA_IDS.items()}
    _TOKENS.update(tokens)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    # Bound at both ends: a newer Deploy Dev publishing mid-lane must be visible, not stamped over.
    deployment_start = deployment_identity(app)
    census_before = census(tokens)
    ctx: dict[str, Any] = {"raceKeys": []}

    def key_of(operation: str, step: str) -> str:
        ctx["raceKeys"].append((operation, step))
        return stage3.idempotency_key_for(operation, str(ctx["dataId"]), step)

    rows: list[dict[str, Any]] = []

    def verdict(scenario: str, field: str, expected: str, observed: str, ok: bool, detail: str = "") -> None:
        ok = ok is True  # round-nine gate: pass is a boolean; a slipped positional never rides on truthiness
        rows.append(
            {
                "acceptance": "PREFLIGHT-6.4.1",
                "field": field,
                "actor": scenario,
                "expected": expected,
                "observed": observed,
                "pass": ok,
                "detail": detail[:200],
            }
        )

    try:
        build_slice(tokens, ctx)
        _preflight_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/preflight",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "scenarios": list(PREFLIGHT_SCENARIOS),
            "notRun": list(RECORD_NOT_RUN_BASE)
            + ["the scripted product review (leaf 6.4.2, the next order on this card)"],
        }
        if not keep:
            record["cleanup"] = preflight_teardown(tokens, ctx)
        if record.get("cleanup"):
            record["postTeardown"] = post_teardown_read_back(tokens, ctx)
        record["censusBefore"] = census_before
        record["censusAfter"] = census(tokens)
        record["canaryDisturbed"] = (not keep) and bool(
            census_differences(record["censusBefore"], record["censusAfter"])
        )
    except Exception:
        try:
            print("[stage6-security] crash path: release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = preflight_teardown(tokens, ctx)
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:  # noqa: BLE001
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "preflight.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "preflight.md", record)
    return record


def _preflight_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[str, str], str],
) -> None:
    """One 91-product event: the oversized assignment and the oversized finalization plan."""
    alex = tokens["alex"]
    data_id = str(ctx["dataId"])
    unit_id = str(ctx["unitId"])

    catalog = api.gql(
        alex,
        LIMITS_DOCUMENTS["createCatalog"],
        {
            "input": {
                "catalogName": f"W190 preflight91 {data_id}",
                # public by the measured rule recorded in the limits lane; only this lane's Unit
                # Campaign ever names the id.
                "isPublic": True,
                "products": [{"productName": f"PF kernel {i}", "price": 1.0, "sortOrder": i} for i in range(91)],
            }
        },
    )["createCatalog"]
    catalog91 = str(catalog["catalogId"])
    ctx["preflightCatalog"] = {"catalogId": catalog91}
    pids = [str(p["productId"]) for p in catalog["products"]]

    uc3 = api.gql(
        alex,
        SETUP_DOCUMENTS["createUnitCampaign"],
        {
            "input": {
                "unitId": unit_id,
                "campaignName": f"Stage 6 preflight91 {data_id}",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": catalog91,
                **_key(key_of("createUnitCampaign", "preflight-uc3")),
            }
        },
    )["createUnitCampaign"]
    uc3_id = str(uc3["unitCampaignId"])
    ctx["preflightUnitCampaignId"] = uc3_id

    now = dt.datetime.now(dt.timezone.utc)
    h_start = (now + dt.timedelta(minutes=2)).replace(second=0, microsecond=0)
    h_end = h_start + dt.timedelta(minutes=6)
    event_h = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc3_id,
                    f"Preflight91 {data_id}",
                    h_start.isoformat(),
                    h_end.isoformat(),
                    idempotency_key=key_of("createShowAndSell", "preflight-h"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["preflightEventH"] = event_h
    for index, pid in enumerate(pids):
        api.gql(
            alex,
            stage2.STAGE_TWO_DOCUMENTS["recordInventoryReceipt"],
            {
                "input": stage2.receipt_input(
                    uc3_id, pid, 1, idempotency_key=key_of("recordInventoryReceipt", f"pf-rc{index}")
                )
            },
        )

    big_plan = [(pid, 1) for pid in pids]
    big_key = key_of("assignShowAndSellInventory", "preflight-big")
    # The marker of a committed write on the show-and-sells aggregate is on a table this identity
    # cannot read (Scan/GetItem denied), so the witness is the product surface the commit WOULD have
    # moved: the event version and the allocation row count, read on both sides of the refusal and
    # its replay. An unmoved version plus zero rows is "no marker of a committed write" in the only
    # read this lane is granted.
    version_before_big = _event_version(alex, event_h)
    big = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {"input": stage3.assign_inventory_input(event_h, big_plan, version_before_big, idempotency_key=big_key)},
    )
    alloc_h = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
    )["eventInventoryAllocations"]["items"]
    refused_big = not _won(big) and bool(_codes(big))
    verdict(
        "91-product assignment: refused pre-write with zero partials",
        "an over-90-action plan answers CONFLICT with zero allocation rows written",
        "refused; rows=0",
        f"codes={','.join(_codes(big)) or 'ACCEPTED'}; rows={len(alloc_h)}",
        refused_big and len(alloc_h) == 0,
        f"payload={json.dumps(big)[:280]}",
    )
    replay_big = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_h, big_plan, _event_version(alex, event_h), idempotency_key=big_key
            )
        },
    )
    alloc_h = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
    )["eventInventoryAllocations"]["items"]
    version_after_replay = _event_version(alex, event_h)
    verdict(
        "a refused oversized plan commits nothing: the same key answers the same refusal",
        "the same key re-answers the same refusal; no marker of a committed write exists — the event version and the allocation rows are unmoved on both sides of the refusal and its replay",
        f"same codes={','.join(_codes(big))}; rows=0; event version unmoved",
        f"replay codes={','.join(_codes(replay_big)) or 'W'}; rows={len(alloc_h)}; event version {version_before_big}->{version_after_replay}",
        _codes(replay_big) == _codes(big) and len(alloc_h) == 0 and version_after_replay == version_before_big,
    )

    # EVT-M-04-03's split half, measured on dev: the product itself refuses any assignment that
    # would push the event's finalization plan past the 90-action ceiling ("X allocated product(s)
    # and this event's participant set would need N actions to finalize, over the 90 allowed"),
    # so "split the excess" lands exactly as far as the event stays finalizable and no further.
    # (Probe measurement: 20 products answer inside the ceiling, 30 answer 124 actions and are
    # refused; zero participants.)
    accepted, refused_at = 0, None
    part_codes: list[str] = []
    for chunk in range(7):
        part = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_h,
                    big_plan[chunk * 13 : (chunk + 1) * 13],
                    _event_version(alex, event_h),
                    idempotency_key=key_of("assignShowAndSellInventory", f"pf-split{chunk}"),
                )
            },
        )
        if _won(part):
            accepted += 1
        else:
            refused_at = chunk
            part_codes = _codes(part)
            break
    alloc_at_refusal = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
    )["eventInventoryAllocations"]["items"]
    rows_at_refusal = len(alloc_at_refusal)
    if refused_at is None:
        verdict(
            "splits land until the event would become un-finalizable; the feasibility preflight refuses pre-write",
            "the ceiling must refuse some 13-product chunk once the event stops being finalizable",
            "at least one refusal inside seven chunks",
            f"all 7 chunks answered accepted ({accepted} landed)",
            False,
            "the ceiling moved or the plan accounting changed: re-measure the feasibility rule before asserting it",
        )
    else:
        one_more = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_h,
                    big_plan[refused_at * 13 : (refused_at + 1) * 13],
                    _event_version(alex, event_h),
                    idempotency_key=key_of("assignShowAndSellInventory", "pf-split-retry"),
                )
            },
        )
        alloc_retry = api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
            {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
        )["eventInventoryAllocations"]["items"]
        verdict(
            "splits land until the event would become un-finalizable; the feasibility preflight refuses pre-write",
            "13-product assignments answer accepted while the event stays finalizable, then the first over-ceiling chunk is refused with rows unchanged; the retry is refused the same way",
            "accepted chunks land their 13 rows each; refusal changes nothing",
            f"accepted={accepted}; refused at chunk {refused_at} codes={','.join(part_codes)}; rows {rows_at_refusal}->{len(alloc_retry)}; retry codes={','.join(_codes(one_more))}",
            accepted >= 1
            and rows_at_refusal == accepted * 13
            and len(alloc_retry) == rows_at_refusal
            and not _won(one_more)
            and _codes(one_more) == part_codes,
        )

    _wait_until(h_end + dt.timedelta(seconds=25))
    positions_before = _positions(alex, uc3_id)
    view_h = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_h})["showAndSell"]
    returns_h = [{"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])} for a in view_h["allocations"]]
    final = api.gql_raw(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_h, returns_h, 0, int(view_h["version"]), key_of("finalizeShowAndSell", "preflight-finalize")
            )
        },
    )
    view_h = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_h})["showAndSell"]
    alloc_h = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
    )["eventInventoryAllocations"]["items"]
    positions_after = _positions(alex, uc3_id)
    physical_same = all(
        positions_before[pid]["kernelPhysicalQty"] == positions_after[pid]["kernelPhysicalQty"]
        for pid in positions_before
    )
    verdict(
        "the maximal landable fixture finalizes atomically",
        "the event with the maximal landable allocation set finalizes: FINALIZED, every allocation row still answered, physical stock unmoved",
        "FINALIZED; rows unchanged; physical unchanged",
        f"final won={_won(final)} status={view_h['status']} rows={len(alloc_h)} of {rows_at_refusal} physicalSame={physical_same}",
        _won(final) and str(view_h["status"]) == "FINALIZED" and len(alloc_h) == rows_at_refusal and physical_same,
        f"payload={json.dumps(final)[:240]}",
    )


def preflight_teardown(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Cancel the 91-product event, delete the 91-product catalog, run the standard slice teardown,
    then one sweep naming every token the lane minted."""
    from tests.e2e import show_sell_stage3_lane as lane3

    census = residue_census(tokens, ctx)

    data_id = str(ctx["dataId"])
    cleanup: list[dict[str, str]] = []
    event_h = str(ctx.get("preflightEventH") or "")
    if event_h:
        with contextlib.suppress(api.GraphQLError):
            view = api.gql(tokens["alex"], stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_h})[
                "showAndSell"
            ]
            if str(view["status"]) == "FINALIZED":
                api.gql(
                    tokens["alex"],
                    RACE_DOCUMENTS["reopenShowAndSell"],
                    {
                        "input": {
                            "showAndSellId": event_h,
                            "reason": "WORK-190 preflight lane fixture cleanup",
                            "version": {"expectedVersion": int(view["version"])},
                            **_key(stage3.idempotency_key_for("reopenShowAndSell", data_id, "pf-reopen-h")),
                        }
                    },
                )
                view = api.gql(tokens["alex"], stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_h})[
                    "showAndSell"
                ]
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.4.1 close the preflight event",
                    # The lane watched this event's window open (the 91-action probe needs a live
                    # board), and the shipped rule finishes an under-way event by FINALIZING it -
                    # cancellation answers only an event that has not started. Use the same
                    # state-aware close step the other lanes take.
                    lambda: _close_event_step(tokens["alex"], event_h, data_id, "pf-close-h"),
                )
            )
    cleanup.extend(lane3.teardown(tokens["alex"], tokens["morgan"], ctx["lane"], ctx.get("progress") or {}))
    membership2 = ctx.get("membership2") or {}
    blake_campaign = str(membership2.get("campaignId") or "")
    if blake_campaign and not ctx.get("membership2Removed"):
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.4.1 remove the second roster join",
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
                                        "removeUnitCampaignMembership", data_id, "pf-remove-second"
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
                    "6.4.1 delete the second Scout Campaign",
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
    uc3 = str(ctx.get("preflightUnitCampaignId") or "")
    tokens_for_sweep = (
        sweep_tokens(ctx["lane"], ctx.get("progress") or {})
        + extra_sweep_tokens(ctx, tokens)
        + [f"idem={stage3.idempotency_key_for(op, data_id, step)}" for op, step in (ctx.get("raceKeys") or [])]
        + [
            f"idem={stage3.idempotency_key_for(op, data_id, step)}"
            for op, step in (
                ("cancelShowAndSell", "pf-cancel-h"),
                ("reopenShowAndSell", "pf-reopen-h"),
                ("removeUnitCampaignMembership", "pf-remove-second"),
            )
        ]
        + ([f"unit-campaign={uc3.split('#', 1)[-1]}" for _ in [0] if uc3] if uc3 else [])
        + ([f"campaign={blake_campaign.split('#', 1)[-1]}"] if blake_campaign else [])
    )
    code, blocked, lines = stage2.fixture_sweep(tokens_for_sweep)
    if ctx.get("preflightCatalog"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.4.1 delete the 91-product catalog",
                lambda: _delete_catalog_after_sweep(tokens["alex"], str(ctx["preflightCatalog"]["catalogId"])),
            )
        )
    classes = lane3.classify_sweep(lines)
    return {
        "exitCode": code,
        "rows": cleanup,
        "classes": classes,
        "unproven": _sweep_gate(classes, blocked, code, census, cleanup)["unproven"],
        "verdict": _sweep_gate(classes, blocked, code, census, cleanup)["verdict"],
    }


if __name__ == "__main__":
    raise SystemExit(main())
