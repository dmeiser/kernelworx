# cspell:ignore nonmap
from __future__ import annotations

import base64
import json
from collections.abc import Iterator, Mapping
from typing import Any
from urllib.parse import quote

import boto3
import pytest
from moto import mock_aws

from src.handlers import rest_datasets, ui_datasets
from src.storage import unit_ledger as ledger
from src.utils import unit_auth
from src.utils.dynamodb import reset_dynamodb_resource
from src.utils.errors import AppError, ErrorCode
from tests.unit.table_schemas import TABLE_NAMES, get_all_table_schemas

ADMIN_SUB = "p6-ds-admin"
ADMIN_ACCOUNT = f"ACCOUNT#{ADMIN_SUB}"
UC2_ADMIN_SUB = "p6-ds-uc2-admin"
UC2_ADMIN_ACCOUNT = f"ACCOUNT#{UC2_ADMIN_SUB}"
OWNER_SUB = "p6-ds-owner"
OWNER_ACCOUNT = f"ACCOUNT#{OWNER_SUB}"
OWNER2_SUB = "p6-ds-owner2"
OWNER2_ACCOUNT = f"ACCOUNT#{OWNER2_SUB}"
OWNER_NP_SUB = "p6-ds-owner-np"
OWNER_NP_ACCOUNT = f"ACCOUNT#{OWNER_NP_SUB}"
WRITER_SUB = "p6-ds-writer"
WRITER_ACCOUNT = f"ACCOUNT#{WRITER_SUB}"
READER_SUB = "p6-ds-reader"
READER_ACCOUNT = f"ACCOUNT#{READER_SUB}"
STRANGER_SUB = "p6-ds-stranger"
GLOBAL_ADMIN_SUB = "p6-ds-global-admin"

UNIT_PK = "UNIT#u-ds"
UNIT2_PK = "UNIT#u-ds-2"
UC_PK = "UC#uc-ds"
UC2_PK = "UC#uc-ds-2"
CAT_ID = "CATALOG#cat-ds"
P_CARAMEL = "PRODUCT#caramel"
P_CHOC = "PRODUCT#choc"

PID_1 = "PROFILE#p-alice"
PID_2 = "PROFILE#p-bob"
PID_NP = "PROFILE#p-np"
CID_1 = "CAMPAIGN#camp-alice"
CID_2 = "CAMPAIGN#camp-bob"
CID_GUARDED = "CAMPAIGN#camp-guarded"
CID_HIST = "CAMPAIGN#camp-hist"
CID_SOLO = "CAMPAIGN#camp-solo"
CID_MM = "CAMPAIGN#camp-mm"
CID_NP = "CAMPAIGN#camp-np"

EID = "EVENT#ev-ds-1"
EID_2 = "EVENT#ev-ds-2"
EID_NOLOC = "EVENT#ev-noloc"
SLOT_1 = "SLOT#s1"
SLOT_2 = "SLOT#s2"
SLOT_3 = "SLOT#s3"
SALE_ID = "SALE#sale-ds-1"
WID = "WE_OWE#wo-ds-1"
WID_2 = "WE_OWE#wo-ds-2"
NOW = "2026-10-10T20:00:00.000000Z"

BUYER_PII_KEYS = {"buyerName", "buyerPhone", "buyerEmail"}
CUSTOMER_PII_KEYS = {
    "customerName",
    "customerPhone",
    "customerEmail",
    "customerAddress",
    "notes",
    "receiptToken",
}
AUDIT_BANNED_KEYS = {"actorAccountId"}
CASH_BANNED_KEYS = {
    "cash",
    "expectedCashCents",
    "actualCashCents",
    "cashDiscrepancyCents",
    "cashDiscrepancyReason",
    "manualAdjustmentCents",
    "manualCashAdjustmentCents",
    "manualAdjustmentReason",
    "weOwe",
    "weOweQty",
    "weOweEnabled",
    "boothSales",
    "saleSnapshots",
    "totalRevenue",
    "totalAmount",
    "pricePerUnit",
    "subtotal",
}


@pytest.fixture
def ddb(aws_credentials: None) -> Iterator[Any]:
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        for schema in get_all_table_schemas():
            resource.create_table(**schema).wait_until_exists()
        reset_dynamodb_resource()
        _seed_all(resource)
        yield resource
        reset_dynamodb_resource()


def _put(ddb: Any, table: str, item: dict[str, Any]) -> None:
    ddb.Table(TABLE_NAMES[table]).put_item(Item=item)


def _event_item(eid: str, *, location: str = "Booth A", status: str = "FINALIZED") -> dict[str, Any]:
    return {
        "pk": UC_PK,
        "sk": eid,
        "showAndSellId": eid,
        "unitId": UNIT_PK,
        "unitCampaignId": UC_PK,
        "locationName": location,
        "address": "123 Main St, Denver, CO",
        "startAt": "2026-10-10T15:00:00Z",
        "endAt": "2026-10-10T19:00:00Z",
        "status": status,
        "splitMethod": "EQUAL",
        "weOweEnabled": True,
        "productIds": [P_CARAMEL, P_CHOC],
        "slots": [
            {
                "slotId": SLOT_1,
                "label": "Morning",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T17:00:00Z",
                "capacity": 3,
                "activeCount": 1,
            },
            {
                "slotId": SLOT_2,
                "label": "Midday",
                "startAt": "2026-10-10T17:00:00Z",
                "endAt": "2026-10-10T19:00:00Z",
                "capacity": 3,
                "activeCount": 1,
            },
        ],
        "roundingDraftByProfileId": {},
        "version": 5,
        "createdAt": NOW,
        "updatedAt": NOW,
    }


def _signup_item(eid: str, slot_id: str, pid: str, cid: str, status: str = "ACTIVE") -> dict[str, Any]:
    return {
        "pk": UC_PK,
        "sk": ledger.signup_sk(eid, slot_id, pid),
        "showAndSellId": eid,
        "slotId": slot_id,
        "scoutProfileId": pid,
        "campaignId": cid,
        "status": status,
        "actualMinutes": 45,
        "version": 1,
    }


def _order_item(cid: str, oid: str, pid: str | None, osk: str, *, uc_pk: str = UC_PK) -> dict[str, Any]:
    item: dict[str, Any] = {
        "campaignId": cid,
        "orderId": oid,
        "unitCampaignId": uc_pk,
        "orderSortKey": osk,
        "orderDate": "2026-10-01",
        "status": "PLACED",
        "paymentMethod": "Cash",
        "totalAmountCents": 6000,
        "customerName": "Customer Secret",
        "customerPhone": "555-000-1111",
        "customerEmail": "cust@example.com",
        "customerAddress": {"street": "9 Private Ln"},
        "notes": "Private delivery note",
        "receiptToken": "receipt-secret-token",
        "lineItems": [
            {
                "lineItemId": "li-1",
                "productId": P_CARAMEL,
                "productName": "Caramel",
                "quantity": 2,
                "pricePerUnitCents": 3000,
                "subtotalCents": 6000,
                "fulfilledQuantity": 1,
                "customerName": "Nested Customer",
            }
        ],
        "fulfillments": [
            {
                "fulfillmentId": "ff-1",
                "lineItemId": "li-1",
                "productId": P_CARAMEL,
                "quantity": 1,
                "source": "KERNEL_STOCK",
                "createdAt": NOW,
                "actorAccountId": ADMIN_ACCOUNT,
                "notes": "internal fulfillment note",
            }
        ],
    }
    if pid is not None:
        item["profileId"] = pid
    return item


def _final_row(eid: str, ver: int, status: str = "APPROVED") -> dict[str, Any]:
    fid = ledger.finalization_sk(eid, ver)
    return {
        "pk": UC_PK,
        "sk": fid,
        "finalizationId": fid,
        "showAndSellId": eid,
        "unitCampaignId": UC_PK,
        "versionNumber": ver,
        "status": status,
        "approvedAt": f"2026-10-10T2{ver}:00:00Z",
        "wholePoolCents": 6000,
        "returnLines": [{"productId": P_CARAMEL, "immediateSoldQty": 1 + ver, "actualReturnQty": 0}],
    }


def _seed_units(ddb: Any) -> None:
    _put(
        ddb,
        "units",
        {
            "pk": UNIT_PK,
            "sk": "METADATA",
            "unitId": UNIT_PK,
            "unitType": "Pack",
            "unitNumber": 3149,
            "city": "Denver",
            "state": "CO",
            "displayName": "Pack 3149",
            "timezone": "America/Denver",
            "splitDefault": "EQUAL",
            "councilNeedBasis": "PHYSICAL_STOCK",
            "version": 1,
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": UNIT_PK,
            "sk": f"GRANT#{ADMIN_ACCOUNT}",
            "unitId": UNIT_PK,
            "accountId": ADMIN_ACCOUNT,
            "role": "UNIT_ADMIN",
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": UNIT2_PK,
            "sk": "METADATA",
            "unitId": UNIT2_PK,
            "unitType": "Troop",
            "unitNumber": 77,
            "displayName": "Troop 77",
            "timezone": "America/Chicago",
            "version": 1,
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": UNIT2_PK,
            "sk": f"GRANT#{UC2_ADMIN_ACCOUNT}",
            "unitId": UNIT2_PK,
            "accountId": UC2_ADMIN_ACCOUNT,
            "role": "UNIT_ADMIN",
        },
    )
    for uc_id, uid in ((UC_PK, UNIT_PK), (UC2_PK, UNIT2_PK)):
        _put(
            ddb,
            "units",
            {
                "pk": uc_id,
                "sk": "METADATA",
                "unitCampaignId": uc_id,
                "unitId": uid,
                "campaignName": "Fall 2026",
                "campaignYear": 2026,
                "catalogId": CAT_ID,
                "isActive": True,
                "version": 1,
            },
        )
    _put(
        ddb,
        "units",
        {
            "pk": UC_PK,
            "sk": f"MEMBER#{PID_1}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": PID_1,
            "profileOwnerAccountId": OWNER_ACCOUNT,
            "campaignId": CID_1,
            "sellerName": "Alice Stored",
            "status": "ACTIVE",
            "version": 1,
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": UC_PK,
            "sk": f"MEMBER#{PID_2}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": PID_2,
            "campaignId": CID_2,
            "sellerName": "Bob Stored",
            "status": "ACTIVE",
            "version": 1,
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": UC_PK,
            "sk": f"MEMBER#{PID_NP}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": PID_NP,
            "profileOwnerAccountId": OWNER_NP_ACCOUNT,
            "campaignId": CID_NP,
            "sellerName": "Member Stored Name",
            "status": "ACTIVE",
            "version": 1,
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": UC_PK,
            "sk": "MEMBER#ghost-no-pid",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "campaignId": "CAMPAIGN#other-member-cid",
            "sellerName": "Ghost Member",
            "status": "ACTIVE",
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": UC_PK,
            "sk": f"MEMBER#{PID_1}#hist",
            "unitCampaignId": UC_PK,
            "profileId": PID_1,
            "campaignId": CID_HIST,
            "status": "REMOVED",
            "unitId": UNIT_PK,
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": f"CAMPAIGN_JOIN#{CID_GUARDED}",
            "sk": "GUARD",
            "campaignId": CID_GUARDED,
            "profileId": PID_1,
            "unitId": UNIT_PK,
            "activeUnitCampaignId": UC_PK,
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": f"CAMPAIGN_JOIN#{CID_SOLO}",
            "sk": "GUARD",
            "campaignId": CID_SOLO,
            "profileId": PID_1,
            "unitId": UNIT_PK,
        },
    )


def _seed_profiles_campaigns_shares(ddb: Any) -> None:
    _put(ddb, "profiles", {"ownerAccountId": OWNER_ACCOUNT, "profileId": PID_1, "sellerName": "Alice Live"})
    _put(ddb, "profiles", {"ownerAccountId": OWNER2_ACCOUNT, "profileId": PID_2, "sellerName": "Bob Live"})
    _put(ddb, "profiles", {"ownerAccountId": OWNER_NP_ACCOUNT, "profileId": PID_NP})
    for pid, cid, owner_acct in (
        (PID_1, CID_1, OWNER_ACCOUNT),
        (PID_2, CID_2, OWNER2_ACCOUNT),
        (PID_NP, CID_NP, OWNER_NP_ACCOUNT),
    ):
        _put(
            ddb,
            "campaigns",
            {
                "profileId": pid,
                "campaignId": cid,
                "campaignName": f"Campaign {cid[-4:]}",
                "campaignYear": 2026,
                "catalogId": CAT_ID,
                "startDate": "2026-09-01",
                "endDate": "2026-11-01",
                "isActive": True,
                "totalOrders": 2,
                "totalRevenueCents": 12000,
                "unitId": UNIT_PK,
                "unitCampaignId": UC_PK,
                "createdByAccountId": owner_acct,
                "updatedByAccountId": owner_acct,
            },
        )
    _put(
        ddb,
        "campaigns",
        {
            "profileId": PID_1,
            "campaignId": CID_GUARDED,
            "campaignName": "Guarded Camp",
            "campaignYear": 2026,
            "catalogId": CAT_ID,
            "isActive": True,
            "unitId": UNIT_PK,
            "unitCampaignId": None,
            "updatedByAccountId": OWNER_ACCOUNT,
        },
    )
    _put(
        ddb,
        "campaigns",
        {
            "profileId": PID_1,
            "campaignId": CID_HIST,
            "campaignName": "Historical Camp",
            "campaignYear": 2025,
            "catalogId": CAT_ID,
            "isActive": False,
            "unitId": None,
            "unitCampaignId": None,
        },
    )
    _put(
        ddb,
        "campaigns",
        {
            "profileId": PID_1,
            "campaignId": CID_SOLO,
            "campaignName": "Solo Camp",
            "campaignYear": 2026,
            "isActive": True,
            "unitId": None,
            "unitCampaignId": None,
        },
    )
    _put(
        ddb,
        "campaigns",
        {
            "profileId": PID_2,
            "campaignId": CID_MM,
            "campaignName": "Mismatch Member Camp",
            "campaignYear": 2026,
            "catalogId": CAT_ID,
            "isActive": True,
            "unitId": UNIT_PK,
            "unitCampaignId": UC_PK,
        },
    )
    for target, perms in ((WRITER_ACCOUNT, ["WRITE"]), (READER_ACCOUNT, ["READ"])):
        _put(
            ddb,
            "shares",
            {
                "profileId": PID_1,
                "targetAccountId": target,
                "ownerAccountId": OWNER_ACCOUNT,
                "permissions": perms,
            },
        )
    _put(
        ddb,
        "shares",
        {
            "profileId": PID_2,
            "targetAccountId": READER_ACCOUNT,
            "ownerAccountId": OWNER2_ACCOUNT,
            "permissions": ["READ"],
        },
    )
    _put(
        ddb,
        "catalogs",
        {
            "catalogId": CAT_ID,
            "catalogName": "Fall Catalog",
            "products": [
                {"productId": P_CARAMEL, "productName": "Caramel", "priceCents": 3000, "sortOrder": 0},
                {"productId": P_CHOC, "productName": "Chocolate", "priceCents": 2500, "sortOrder": 1},
                "bad-product-entry",
            ],
        },
    )


def _seed_ledger(ddb: Any) -> None:
    for eid in (EID, EID_2):
        _put(
            ddb,
            "unit_campaign_ledger",
            {
                "pk": ledger.event_lookup_pk(eid),
                "sk": "POINTER",
                "showAndSellId": eid,
                "unitCampaignId": UC_PK,
                "unitId": UNIT_PK,
            },
        )
    _put(ddb, "unit_campaign_ledger", _event_item(EID))
    ev2 = _event_item(EID_2, location="Booth B")
    _put(ddb, "unit_campaign_ledger", ev2)
    _put(ddb, "unit_campaign_ledger", _event_item(EID_NOLOC, location=""))
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC_PK,
            "sk": "EVENT#no-showAndSellId-attr",
            "unitId": UNIT_PK,
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T19:00:00Z",
            "status": "SCHEDULED",
        },
    )
    for pid in (P_CARAMEL, P_CHOC):
        _put(
            ddb,
            "unit_campaign_ledger",
            {
                "pk": UC_PK,
                "sk": ledger.balance_sk(pid),
                "productId": pid,
                "kernelPhysicalQty": 10,
                "soldInPossessionQty": 2,
                "councilOnOrderQty": 5,
                "version": 3,
                "updatedAt": NOW,
            },
        )
    for pid in (PID_1, PID_2):
        _put(
            ddb,
            "unit_campaign_ledger",
            {
                "pk": UC_PK,
                "sk": ledger.custody_sk(pid, P_CARAMEL),
                "profileId": pid,
                "campaignId": CID_1 if pid == PID_1 else CID_2,
                "productId": P_CARAMEL,
                "withScoutQty": 4,
                "version": 1,
            },
        )
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC2_PK,
            "sk": ledger.custody_sk(PID_1, P_CARAMEL),
            "profileId": PID_1,
            "campaignId": CID_1,
            "productId": P_CARAMEL,
            "withScoutQty": 99,
            "version": 1,
        },
    )
    for eid, alloc_pid in ((EID, P_CARAMEL), (EID_2, P_CHOC)):
        _put(
            ddb,
            "unit_campaign_ledger",
            {
                "pk": UC_PK,
                "sk": ledger.alloc_sk(alloc_pid, eid),
                "productId": alloc_pid,
                "showAndSellId": eid,
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T19:00:00Z",
                "status": "OPEN",
                "allocatedQty": 6,
                "soldQty": 2,
                "releasedQty": 0,
                "remainingQty": 4,
                "version": 2,
            },
        )
    _put(ddb, "unit_campaign_ledger", _signup_item(EID, "SLOT#s-guarded", PID_1, CID_GUARDED))
    _put(ddb, "unit_campaign_ledger", _signup_item(EID, SLOT_1, PID_1, CID_1))
    _put(ddb, "unit_campaign_ledger", _signup_item(EID, SLOT_2, PID_1, CID_1))
    _put(ddb, "unit_campaign_ledger", _signup_item(EID, SLOT_3, PID_1, CID_1, status="CANCELLED"))
    _put(ddb, "unit_campaign_ledger", _signup_item(EID, SLOT_1, PID_2, CID_2))
    _put(ddb, "unit_campaign_ledger", _signup_item(EID, "SLOT#s4-diff-cid", PID_1, "CAMPAIGN#different-cid"))
    ghost_su = _signup_item(EID, "SLOT#missing-ev", PID_1, CID_1)
    ghost_su["showAndSellId"] = "EVENT#ev-ghost-missing"
    _put(ddb, "unit_campaign_ledger", ghost_su)
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC_PK,
            "sk": f"SIGNUP#{EID}#{SLOT_3}#no-showAndSellId",
            "slotId": SLOT_3,
            "scoutProfileId": PID_1,
            "campaignId": CID_1,
            "status": "ACTIVE",
        },
    )

    for sale_id, eid in ((SALE_ID, EID), ("SALE#sale-other", EID_2)):
        _put(
            ddb,
            "unit_campaign_ledger",
            {
                "pk": UC_PK,
                "sk": ledger.sale_sk(eid, sale_id),
                "saleId": sale_id,
                "showAndSellId": eid,
                "unitCampaignId": UC_PK,
                "saleAt": "2026-10-10T16:00:00Z",
                "status": "ACTIVE",
                "revision": 1,
                "paymentMethodSnapshot": {"methodCode": "cash", "displayName": "Cash", "feeCents": 0},
                "lineItems": [
                    {
                        "lineItemId": "li-1",
                        "productId": P_CARAMEL,
                        "immediateQty": 1,
                        "weOweQty": 1,
                        "unitPriceCents": 3000,
                    }
                ],
                "totalCents": 6000,
                "priorRevisions": [
                    {"revision": 0, "buyerPhone": "555-OLD", "buyerEmail": "old@x.com", "totalCents": 3000}
                ],
                "buyerName": "Buyer Quinn",
                "buyerPhone": "555-1234",
                "buyerEmail": "quinn@example.com",
                "enteredByAccountId": ADMIN_ACCOUNT,
                "createdAt": NOW,
                "updatedAt": NOW,
            },
        )
    for wid, eid in ((WID, EID), (WID_2, EID_2)):
        _put(
            ddb,
            "unit_campaign_ledger",
            {
                "pk": UC_PK,
                "sk": wid,
                "weOweId": wid,
                "unitCampaignId": UC_PK,
                "showAndSellId": eid,
                "saleId": SALE_ID,
                "lineItemId": "li-1",
                "productId": P_CARAMEL,
                "productNameSnapshot": "Caramel",
                "unitPriceCentsSnapshot": 3000,
                "buyerName": "Buyer Quinn",
                "buyerPhone": "555-1234",
                "buyerEmail": "quinn@example.com",
                "originalQty": 1,
                "fulfilledQty": 0,
                "cancelledQty": 0,
                "remainingQty": 1,
                "reservedQty": 0,
                "status": "OPEN",
                "fulfillments": [],
                "version": 1,
            },
        )
    for ver, st in ((1, "SUPERSEDED"), (2, "APPROVED")):
        _put(ddb, "unit_campaign_ledger", _final_row(EID, ver, st))
    _put(ddb, "unit_campaign_ledger", _final_row(EID_2, 1))
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC_PK,
            "sk": ledger.credit_summary_sk(CID_1),
            "campaignId": CID_1,
            "profileId": PID_1,
            "approvedAmountCents": 1500,
            "byShowAndSellId": {
                EID: {"finalizationId": "FINAL#x", "amountCents": 1500, "actualMinutes": 45},
                "bad-entry": "not-a-map",
            },
            "version": 2,
            "updatedAt": NOW,
        },
    )
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC_PK,
            "sk": ledger.credit_summary_sk(CID_GUARDED),
            "campaignId": CID_GUARDED,
            "profileId": PID_1,
            "approvedAmountCents": 500,
            "version": 1,
            "updatedAt": NOW,
        },
    )
    mov = ledger.build_movement_item(
        unit_campaign_pk=UC_PK,
        movement_type="SHOW_AND_SELL_FINALIZATION_VARIANCE",
        product_id=P_CARAMEL,
        quantity_delta=1,
        actor_account_id=ADMIN_ACCOUNT,
        actor_label="admin@example.com",
        reason="Variance",
        occurred_at=NOW,
        show_and_sell_id=EID,
    )
    _put(ddb, "unit_campaign_ledger", mov)


def _seed_orders(ddb: Any) -> None:
    _put(ddb, "orders", _order_item(CID_1, "ORDER#o-1", PID_1, "2026-10-01T00:00:00Z#ORDER#o-1"))
    _put(ddb, "orders", _order_item(CID_2, "ORDER#o-2", PID_2, "2026-10-02T00:00:00Z#ORDER#o-2"))
    _put(ddb, "orders", _order_item(CID_NP, "ORDER#o-3", PID_NP, "2026-10-03T00:00:00Z#ORDER#o-3"))
    _put(
        ddb,
        "orders",
        _order_item(CID_1, "ORDER#o-4", "PROFILE#unlisted-pid", "2026-10-04T00:00:00Z#ORDER#o-4"),
    )
    _put(ddb, "orders", _order_item(CID_1, "ORDER#o-5-no-pid", None, "2026-10-05T00:00:00Z#ORDER#o-5"))
    _put(ddb, "orders", _order_item(CID_1, "ORDER#other-uc", PID_1, "2026-10-06T00:00:00Z#ORDER#o-6", uc_pk=UC2_PK))


def _seed_all(ddb: Any) -> None:
    _seed_units(ddb)
    _seed_profiles_campaigns_shares(ddb)
    _seed_ledger(ddb)
    _seed_orders(ddb)


def _apigw_event(
    method: str,
    path: str,
    *,
    sub: str | None = ADMIN_SUB,
    query: dict[str, str] | None = None,
    groups: list[str] | None = None,
    is_htmx: bool = False,
) -> dict[str, Any]:
    claims: dict[str, Any] = {}
    headers: dict[str, str] = {"content-type": "application/json", "x-requested-with": "fetch"}
    if sub is not None:
        claims = {"sub": sub, "token_use": "id", "mfa": False}
        if groups:
            claims["cognito:groups"] = groups
    if is_htmx:
        headers["hx-request"] = "true"
    return {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "queryStringParameters": query or {},
        "body": "",
        "requestContext": {"requestId": "req-p6-ds", "authorizer": {"claims": claims}},
    }


def _resp(
    method: str,
    path: str,
    *,
    sub: str | None = ADMIN_SUB,
    query: dict[str, str] | None = None,
    groups: list[str] | None = None,
    is_htmx: bool = False,
) -> tuple[int, dict[str, str], Any]:
    raw = rest_datasets.lambda_handler(
        _apigw_event(method, path, sub=sub, query=query, groups=groups, is_htmx=is_htmx), None
    )
    headers = raw["headers"]
    ctype = headers.get("Content-Type", "")
    body: Any = json.loads(raw["body"]) if ctype.startswith("application/json") else raw["body"]
    return int(raw["statusCode"]), headers, body


def _walk_keys(obj: Any) -> Iterator[str]:
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            yield str(k)
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_keys(item)


def _assert_int_cents_fields(obj: Any) -> None:
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if str(k).endswith("Cents"):
                assert isinstance(v, int) and not isinstance(v, bool), f"{k} not int: {v!r}"
            _assert_int_cents_fields(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_int_cents_fields(item)


def _enc(raw: str) -> str:
    return quote(raw, safe="")


def test_route_specs_auth_and_cache_defaults() -> None:
    specs = rest_datasets.router.list_routes()
    assert len(specs) == 8
    v1 = [s for s in specs if s.pattern.startswith("/api/v1/datasets/")]
    ui = [s for s in specs if s.pattern.startswith("/api/ui/datasets/")]
    assert len(v1) == 5 and len(ui) == 3
    for spec in specs:
        assert spec.auth == "cognito" and spec.require_mfa is False and spec.require_admin is False
        assert spec.cache_control == "no-store"
    assert ui_datasets._unit_campaign_reports_ui is not None


def test_unit_campaign_dataset_shape_redaction_and_auth(ddb: Any) -> None:
    path = f"/api/v1/datasets/unit-campaigns/{_enc(UC_PK)}/dataset"
    st, headers, body = _resp("GET", path)
    assert st == 200 and headers["Cache-Control"] == "no-store"
    assert "Authorization" in headers["Vary"]
    assert set(body.keys()) == {
        "unit",
        "unitCampaign",
        "products",
        "members",
        "balances",
        "custody",
        "events",
        "allocations",
        "signups",
        "sales",
        "weOwe",
        "finalizations",
        "creditSummaries",
        "movements",
    }
    assert body["unit"]["unitId"] == UNIT_PK and body["unit"]["timezone"] == "America/Denver"
    assert body["unitCampaign"]["unitCampaignId"] == UC_PK and body["unitCampaign"]["catalogName"] == "Fall Catalog"
    assert [p["productId"] for p in body["products"]] == [P_CARAMEL, P_CHOC]
    assert all(isinstance(p["priceCents"], int) for p in body["products"])

    names = {m["profileId"]: m["sellerName"] for m in body["members"]}
    assert names[PID_1] == "Alice Live"
    assert names[PID_2] == "Bob Live"
    assert names[PID_NP] == "Member Stored Name"
    assert "ghost-no-pid" not in json.dumps(body["members"])

    assert body["sales"], "expected seeded sales"
    for sale in body["sales"]:
        assert sale["buyerName"] == "Buyer Quinn"
        assert "buyerPhone" not in sale and "buyerEmail" not in sale
        assert "priorRevisions" not in sale
    assert {a["productName"] for a in body["allocations"] if a["productId"] == P_CARAMEL} == {"Caramel"}
    cs_1 = next(c for c in body["creditSummaries"] if c["campaignId"] == CID_1)
    assert cs_1["byShowAndSellId"][EID] == {
        "amountCents": 1500,
        "actualMinutes": 45,
        "locationName": "Booth A",
    }
    _assert_int_cents_fields(body)
    for section in ("balances", "custody", "events", "allocations", "signups", "products", "members"):
        assert not (set(_walk_keys(body[section])) & BUYER_PII_KEYS)
    assert body["weOwe"] and not (set(_walk_keys(body["weOwe"])) & {"buyerPhone", "buyerEmail"})
    assert all(w["buyerName"] == "Buyer Quinn" and w["unitPriceCentsSnapshot"] == 3000 for w in body["weOwe"])
    member_camps = {m["campaignId"]: m["campaignName"] for m in body["members"]}
    assert member_camps[CID_1] == "Campaign lice 2026" and member_camps[CID_HIST] == "Historical Camp 2025"
    assert member_camps[CID_2] == "Campaign -bob 2026" and member_camps[CID_NP] == "Campaign p-np 2026"

    fin_keys = [(f["showAndSellId"], -f["versionNumber"]) for f in body["finalizations"]]
    assert fin_keys == sorted(fin_keys)
    assert len(body["finalizations"]) == 3 and len(body["creditSummaries"]) == 2
    assert len(body["movements"]) == 1

    # Invalid syntax -> 400; unknown/cross-unit/unauthorized -> uniform 404.
    st_bad, _, bad_body = _resp("GET", f"/api/v1/datasets/unit-campaigns/{_enc('UC#bad#part')}/dataset")
    assert st_bad == 400 and bad_body["errorCode"] == ErrorCode.INVALID_INPUT
    st_bad2, _, _ = _resp("GET", f"/api/v1/datasets/unit-campaigns/{_enc('   ')}/dataset")
    assert st_bad2 == 400
    for raw_id in ("UC#missing-campaign",):
        assert _resp("GET", f"/api/v1/datasets/unit-campaigns/{_enc(raw_id)}/dataset")[0] == 404
    for sub, groups in (
        (STRANGER_SUB, None),
        (OWNER_SUB, None),
        (UC2_ADMIN_SUB, None),
        (GLOBAL_ADMIN_SUB, ["ADMIN"]),
    ):
        st_denied, h_denied, b_denied = _resp("GET", path, sub=sub, groups=groups)
        assert st_denied == 404 and b_denied["errorCode"] == ErrorCode.NOT_FOUND
        assert h_denied["Cache-Control"] == "no-store"
    st_anon, _, _ = _resp("GET", path, sub=None)
    assert st_anon == 401


def test_order_lines_pagination_cursor_tamper_and_pii(ddb: Any) -> None:
    base = f"/api/v1/datasets/unit-campaigns/{_enc(UC_PK)}/order-lines"
    st, headers, body = _resp("GET", base)
    assert st == 200 and headers["Cache-Control"] == "no-store" and body["nextToken"] is None
    assert len(body["orderLines"]) == 5
    expected_item_keys = {
        "orderId",
        "campaignId",
        "profileId",
        "sellerName",
        "orderDate",
        "orderSortKey",
        "status",
        "paymentMethod",
        "totalAmountCents",
        "lineItems",
        "fulfillments",
    }
    by_id = {o["orderId"]: o for o in body["orderLines"]}
    assert "ORDER#other-uc" not in by_id
    assert by_id["ORDER#o-1"]["sellerName"] == "Alice Live"
    assert by_id["ORDER#o-3"]["sellerName"] == "Member Stored Name"
    assert by_id["ORDER#o-4"]["sellerName"] == "PROFILE#unlisted-pid"
    assert by_id["ORDER#o-5-no-pid"]["sellerName"] == ""
    for item in body["orderLines"]:
        assert set(item.keys()) == expected_item_keys
        for ln in item["lineItems"]:
            assert set(ln.keys()) == {
                "lineItemId",
                "productId",
                "productName",
                "quantity",
                "pricePerUnitCents",
                "subtotalCents",
                "fulfilledQuantity",
            }
        for ff in item["fulfillments"]:
            assert set(ff.keys()) == {
                "fulfillmentId",
                "recordType",
                "lineItemId",
                "productId",
                "quantity",
                "source",
                "createdAt",
            }
            assert ff["recordType"] == "FULFILLMENT"
    assert not (set(_walk_keys(body)) & CUSTOMER_PII_KEYS)
    _assert_int_cents_fields(body)

    seen_ids: list[str] = []
    token: str | None = None
    pages = 0
    while True:
        q = {"limit": "2"}
        if token is not None:
            q["nextToken"] = token
        st_p, _, b_p = _resp("GET", base, query=q)
        assert st_p == 200
        assert len(b_p["orderLines"]) <= 2
        seen_ids.extend(o["orderId"] for o in b_p["orderLines"])
        token = b_p["nextToken"]
        pages += 1
        if token is None:
            break
        assert pages < 10
    assert pages >= 2 and sorted(seen_ids) == sorted(by_id.keys())

    for bad_limit in ("0", "101", "-1", "abc", "1.5"):
        assert _resp("GET", base, query={"limit": bad_limit})[0] == 400

    valid_key = {"unitCampaignId": UC_PK, "orderSortKey": "s", "campaignId": CID_1, "orderId": "ORDER#o-1"}
    tampered = [
        "!!!not-base64",
        unit_auth.encode_cursor({"unitCampaignId": UC_PK}),
        unit_auth.encode_cursor({**valid_key, "extra": "x"}),
        unit_auth.encode_cursor({**valid_key, "unitCampaignId": UC2_PK}),
        unit_auth.encode_cursor({**valid_key, "orderSortKey": ""}),
        unit_auth.encode_cursor({**valid_key, "orderId": "bad\x00id"}),
        "a" * (unit_auth._MAX_CURSOR_TOKEN_LENGTH + 5),
    ]
    tampered.append(base64.urlsafe_b64encode(b"[1,2]").decode("ascii"))
    tampered.append(base64.urlsafe_b64encode(b"not json").decode("ascii"))
    for token_bad in tampered:
        st_t, _, b_t = _resp("GET", base, query={"nextToken": token_bad})
        assert st_t == 400 and b_t["errorCode"] == ErrorCode.INVALID_INPUT, token_bad

    assert _resp("GET", base, sub=STRANGER_SUB)[0] == 404
    assert _resp("GET", base, sub=GLOBAL_ADMIN_SUB, groups=["ADMIN"])[0] == 404


def test_show_and_sell_dataset_live_snapshot_and_versions(ddb: Any) -> None:
    base = f"/api/v1/datasets/show-and-sells/{_enc(EID)}/dataset"
    st, headers, live = _resp("GET", base)
    assert st == 200 and headers["Cache-Control"] == "no-store"
    assert live["mode"] == "live"
    assert set(live.keys()) == {
        "mode",
        "unit",
        "unitCampaign",
        "event",
        "products",
        "members",
        "allocations",
        "signups",
        "sales",
        "weOwe",
        "finalizations",
        "availableFinalizationVersions",
    }
    assert [v["versionNumber"] for v in live["availableFinalizationVersions"]] == [2, 1]
    assert all(
        set(v.keys()) == {"versionNumber", "finalizationId", "status", "approvedAt"}
        for v in live["availableFinalizationVersions"]
    )
    assert all(a["showAndSellId"] == EID for a in live["allocations"])
    assert all(a["productName"] == "Caramel" for a in live["allocations"])
    assert all(s["showAndSellId"] == EID for s in live["sales"])
    assert all("priorRevisions" not in s for s in live["sales"])
    assert all(w["showAndSellId"] == EID for w in live["weOwe"])
    assert live["weOwe"] and all("buyerPhone" not in w and "buyerEmail" not in w for w in live["weOwe"])
    assert len(live["finalizations"]) == 2 and len(live["allocations"]) == 1

    st_cur, h_cur, b_cur = _resp("GET", base, query={"finalizationVersion": "2"})
    assert st_cur == 200 and b_cur["selectedFinalization"]["status"] == "APPROVED"
    assert h_cur["Cache-Control"] == "no-store"

    st_snap, h_snap, snap = _resp("GET", base, query={"finalizationVersion": "1"})
    assert st_snap == 200
    assert h_snap["Cache-Control"] == "private, max-age=86400, immutable"
    assert "Authorization" in h_snap["Vary"]
    assert snap["mode"] == "snapshot" and snap["finalizationVersion"] == 1
    assert snap["selectedFinalization"]["versionNumber"] == 1
    assert set(snap.keys()) == {
        "mode",
        "finalizationVersion",
        "unit",
        "unitCampaign",
        "event",
        "products",
        "members",
        "selectedFinalization",
        "availableFinalizationVersions",
    }

    for bad_v in ("", "0", "-1", "abc", "1.5", " 1 ", "²", "9" * 5000):
        st_v, h_v, b_v = _resp("GET", base, query={"finalizationVersion": bad_v})
        assert st_v == 400 and b_v["errorCode"] == ErrorCode.INVALID_INPUT
        assert h_v["Cache-Control"] == "no-store"
    st_miss, h_miss, b_miss = _resp("GET", base, query={"finalizationVersion": "99"})
    assert st_miss == 404 and b_miss["errorCode"] == ErrorCode.NOT_FOUND and h_miss["Cache-Control"] == "no-store"

    assert _resp("GET", f"/api/v1/datasets/show-and-sells/{_enc('EVENT#bad#id')}/dataset")[0] == 400
    assert _resp("GET", f"/api/v1/datasets/show-and-sells/{_enc('unknown-but-safe-id')}/dataset")[0] == 404
    for sub, groups in ((STRANGER_SUB, None), (OWNER_SUB, None), (GLOBAL_ADMIN_SUB, ["ADMIN"])):
        assert _resp("GET", base, sub=sub, groups=groups)[0] == 404


def test_scout_campaign_dataset_access_and_strict_redaction(ddb: Any) -> None:
    base = f"/api/v1/datasets/scout-campaigns/{_enc(CID_1)}/dataset"
    for sub in (OWNER_SUB, WRITER_SUB, READER_SUB):
        st, headers, body = _resp("GET", base, sub=sub)
        assert st == 200 and headers["Cache-Control"] == "no-store"
    assert set(body.keys()) == {"campaign", "products", "orders", "custody", "creditSummary", "mySignups"}
    assert body["campaign"]["campaignId"] == CID_1 and body["campaign"]["profileId"] == PID_1
    assert body["campaign"]["unitCampaignId"] == UC_PK

    all_keys = set(_walk_keys(body))
    assert not (all_keys & BUYER_PII_KEYS)
    assert not (all_keys & AUDIT_BANNED_KEYS)
    assert not (all_keys & CASH_BANNED_KEYS)
    assert not any(k.endswith("ByAccountId") for k in all_keys)
    _assert_int_cents_fields(body)
    assert all(o["profileId"] == PID_1 for o in body["orders"])
    assert all(
        set(o.keys())
        == {
            "orderId",
            "campaignId",
            "profileId",
            "orderDate",
            "status",
            "paymentMethod",
            "totalAmountCents",
            "lineItems",
        }
        for o in body["orders"]
    )
    assert not (all_keys & CUSTOMER_PII_KEYS)
    assert len(body["orders"]) == 3  # All CID_1 orders belong to this Scout, including ORDER#o-5-no-pid.
    # Active UC custody plus recovered non-zero orphan custody from UC2_PK for the same product.
    assert len(body["custody"]) == 2 and sorted(c["withScoutQty"] for c in body["custody"]) == [4, 99]
    assert {c["unitCampaignId"] for c in body["custody"]} == {UC_PK, UC2_PK}
    assert all(c["productName"] == "Caramel" for c in body["custody"])
    assert body["campaign"]["unitDisplayName"] == "Pack 3149" and body["campaign"]["timezone"] == "America/Denver"
    assert body["creditSummary"]["approvedAmountCents"] == 1500
    assert body["creditSummary"]["byShowAndSellId"][EID] == {
        "amountCents": 1500,
        "actualMinutes": 45,
        "locationName": "Booth A",
        "startAt": "2026-10-10T15:00:00Z",
        "endAt": "2026-10-10T19:00:00Z",
        "timezone": "America/Denver",
        "unitDisplayName": "Pack 3149",
    }
    assert all(c["profileId"] == PID_1 for c in body["custody"])
    my_slots = {(s["slotId"], s["status"]) for s in body["mySignups"]}
    assert (SLOT_1, "ACTIVE") in my_slots and (SLOT_3, "CANCELLED") in my_slots
    assert all(s["profileId"] == PID_1 for s in body["mySignups"])
    assert all(
        s["unitDisplayName"] == "Pack 3149" and s["campaignName"] == "Campaign lice" and s["eventStatus"]
        for s in body["mySignups"]
    )
    s1_signup = next(s for s in body["mySignups"] if s["slotId"] == SLOT_1 and s["status"] == "ACTIVE")
    assert s1_signup["slotLabel"] == "Morning" and s1_signup["eventStatus"] == "FINALIZED"

    # Access denials: unrelated, unit admin without profile share, global ADMIN without access.
    assert _resp("GET", base, sub=STRANGER_SUB)[0] == 404
    assert _resp("GET", base, sub=ADMIN_SUB)[0] == 404
    assert _resp("GET", base, sub=GLOBAL_ADMIN_SUB, groups=["ADMIN"])[0] == 404
    assert _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc('BAD#id#x')}/dataset")[0] == 400
    assert _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc('CAMPAIGN#missing-camp')}/dataset")[0] == 404

    # Guard-based uc_pk resolution (campaign.unitCampaignId is None) + missing byShowAndSellId map.
    st_g, _, body_g = _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_GUARDED)}/dataset", sub=OWNER_SUB)
    assert st_g == 200 and body_g["campaign"]["unitCampaignId"] == UC_PK
    assert body_g["creditSummary"]["byShowAndSellId"] == {} and body_g["creditSummary"]["approvedAmountCents"] == 500
    assert body_g["mySignups"], "expected guard-based lookup to find signups for this Scout"

    # Historical REMOVED membership via profileId-unitCampaignId GSI fallback.
    st_h, _, body_h = _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_HIST)}/dataset", sub=OWNER_SUB)
    assert st_h == 200 and body_h["campaign"]["unitCampaignId"] == UC_PK

    # Standalone campaign with no UC: custody/creditSummary/mySignups empty, catalog absent -> products [].
    st_s, _, body_s = _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_SOLO)}/dataset", sub=OWNER_SUB)
    assert st_s == 200
    assert body_s["custody"] == [] and body_s["creditSummary"] is None and body_s["mySignups"] == []
    assert body_s["products"] == []

    from unittest.mock import patch

    with patch.object(rest_datasets.tables.orders, "query", side_effect=AssertionError("orders queried")):
        st_no_ord, _, body_no_ord = _resp("GET", base, sub=OWNER_SUB, query={"includeOrders": "false"})
    assert st_no_ord == 200 and body_no_ord["orders"] == []
    assert body_no_ord["custody"] and body_no_ord["mySignups"]


def test_calendar_data_auth_matrix_and_entries(ddb: Any) -> None:
    base = f"/api/v1/datasets/scout-campaigns/{_enc(CID_1)}/calendar-data"
    st_owner, h_owner, owner_body = _resp("GET", base, sub=OWNER_SUB)
    assert st_owner == 200 and h_owner["Cache-Control"] == "no-store"
    for sub in (WRITER_SUB, ADMIN_SUB):
        st_ok, _, b_ok = _resp("GET", base, sub=sub)
        assert st_ok == 200 and b_ok == owner_body
    assert set(owner_body.keys()) == {
        "campaignId",
        "profileId",
        "sellerName",
        "unitId",
        "unitCampaignId",
        "unitDisplayName",
        "campaignName",
        "timezone",
        "entries",
    }
    assert owner_body["sellerName"] == "Alice Live" and owner_body["timezone"] == "America/Denver"
    assert owner_body["unitDisplayName"] == "Pack 3149" and owner_body["campaignName"] == "Campaign lice"
    assert owner_body["unitId"] == UNIT_PK and owner_body["unitCampaignId"] == UC_PK
    entries = owner_body["entries"]
    # 2 ACTIVE signups on SLOT#s1, SLOT#s2 plus SLOT#missing-ev ghost event skipped; CANCELLED & Bob excluded.
    assert len(entries) == 2 and all(e["profileId"] == PID_1 for e in entries)
    for entry in entries:
        assert set(entry.keys()) == {
            "uid",
            "showAndSellId",
            "slotId",
            "profileId",
            "summary",
            "locationName",
            "address",
            "startAt",
            "endAt",
            "timezone",
            "slotLabel",
        }
        assert entry["uid"].endswith("@kernelworx.app")
        assert entry["startAt"] != "2026-10-10T15:00:00Z" or entry["slotId"] == SLOT_1
    s1_entry = next(e for e in entries if e["slotId"] == SLOT_1)
    assert s1_entry["startAt"] == "2026-10-10T15:00:00Z"
    assert s1_entry["slotLabel"] == "Morning"
    s2_entry = next(e for e in entries if e["slotId"] == SLOT_2)
    assert s2_entry["startAt"] == "2026-10-10T17:00:00Z"
    assert s2_entry["slotLabel"] == "Midday"
    all_keys = set(_walk_keys(owner_body))
    assert not (all_keys & BUYER_PII_KEYS) and not (all_keys & AUDIT_BANNED_KEYS)
    assert not any(k.endswith("ByAccountId") for k in all_keys)

    # READ-only share without Unit Admin -> 403 FORBIDDEN.
    st_read, h_read, b_read = _resp("GET", base, sub=READER_SUB)
    assert st_read == 403 and b_read["errorCode"] == ErrorCode.FORBIDDEN and h_read["Cache-Control"] == "no-store"

    # READ share + Unit Admin grant -> allowed.
    _put(
        ddb,
        "units",
        {
            "pk": UNIT_PK,
            "sk": f"GRANT#{READER_ACCOUNT}",
            "unitId": UNIT_PK,
            "accountId": READER_ACCOUNT,
            "role": "UNIT_ADMIN",
        },
    )
    assert _resp("GET", base, sub=READER_SUB)[0] == 200
    ddb.Table(TABLE_NAMES["units"]).delete_item(Key={"pk": UNIT_PK, "sk": f"GRANT#{READER_ACCOUNT}"})

    # Neither profile access nor Unit Admin grant -> uniform 404.
    assert _resp("GET", base, sub=STRANGER_SUB)[0] == 404
    assert _resp("GET", base, sub=GLOBAL_ADMIN_SUB, groups=["ADMIN"])[0] == 404
    assert _resp("GET", base, sub=UC2_ADMIN_SUB)[0] == 404

    # Pre-validation 400 / missing campaign 404.
    assert _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc('BAD#id#x')}/calendar-data")[0] == 400
    assert _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc('CAMPAIGN#missing-cal')}/calendar-data")[0] == 404

    # Mismatched member campaignId + READ share -> 403 (READ cannot pass via mismatched member).
    st_mm, _, _ = _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_MM)}/calendar-data", sub=READER_SUB)
    assert st_mm == 403

    # unit_id present, member None, caller NONE -> 404; then unit_id absent -> READ 403, NONE 404, OWNER 200 empty.
    ddb.Table(TABLE_NAMES["campaigns"]).update_item(
        Key={"profileId": PID_1, "campaignId": CID_SOLO},
        UpdateExpression="SET unitId = :u",
        ExpressionAttributeValues={":u": UNIT_PK},
    )
    assert _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_SOLO)}/calendar-data", sub=STRANGER_SUB)[0] == 404
    ddb.Table(TABLE_NAMES["campaigns"]).update_item(
        Key={"profileId": PID_1, "campaignId": CID_SOLO},
        UpdateExpression="REMOVE unitId",
    )
    assert _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_SOLO)}/calendar-data", sub=READER_SUB)[0] == 403
    assert _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_SOLO)}/calendar-data", sub=STRANGER_SUB)[0] == 404

    # Seller name fallback from member when profile row has no sellerName.
    st_np, _, np_body = _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_NP)}/calendar-data", sub=OWNER_NP_SUB)
    assert st_np == 200 and np_body["sellerName"] == "Member Stored Name"

    # Standalone campaign Owner (no UC, no unitId) -> 200 with empty entries and empty unit fields.
    st_solo_cal, _, solo_cal = _resp(
        "GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_SOLO)}/calendar-data", sub=OWNER_SUB
    )
    assert st_solo_cal == 200 and solo_cal["entries"] == []
    assert solo_cal["unitId"] == "" and solo_cal["unitCampaignId"] == "" and solo_cal["timezone"] == "UTC"

    # Slot fallback to event times and empty locationName summary fallback.
    _put(ddb, "unit_campaign_ledger", _signup_item(EID_NOLOC, "SLOT#not-in-slots", PID_1, CID_1))
    # Point CID_1 temporarily? Instead call helpers or seed a calendar campaign on event without slots match.
    direct_ev = ledger.get_ledger_item(UC_PK, EID_NOLOC)
    assert direct_ev is not None
    entry_direct = rest_datasets._calendar_entry(
        {"showAndSellId": EID_NOLOC, "slotId": "SLOT#not-in-slots", "scoutProfileId": PID_1},
        direct_ev,
        "America/Denver",
    )
    assert entry_direct["summary"] == "Show & Sell" and entry_direct["startAt"] == "2026-10-10T15:00:00Z"


def test_ui_dataset_routes_render_and_uniform_404(ddb: Any) -> None:
    uc_path = f"/api/ui/datasets/unit-campaigns/{_enc(UC_PK)}/reports"
    st, headers, html = _resp("GET", uc_path, is_htmx=True)
    assert st == 200 and headers["Cache-Control"] == "no-store"
    assert headers["Content-Type"].startswith("text/html")
    assert "<kw-report-viewer" in html
    assert 'data-mode="unit-campaign"' in html
    assert f'data-unit-campaign-id="{UC_PK}"' in html
    assert f'data-unit-id="{UNIT_PK}"' in html
    assert 'data-council-need-basis="PHYSICAL_STOCK"' in html
    assert 'id="kw-uc-shell-header"' in html and 'hx-swap-oob="outerHTML"' in html
    assert "Fall Catalog" in html

    ss_path = f"/api/ui/datasets/show-and-sells/{_enc(EID)}/report"
    st2, h2, html2 = _resp("GET", ss_path, is_htmx=True)
    assert st2 == 200 and h2["Cache-Control"] == "no-store"
    assert 'data-mode="show-and-sell"' in html2
    assert f'data-show-and-sell-id="{EID}"' in html2
    assert f'data-unit-campaign-id="{UC_PK}"' in html2
    assert 'id="kw-ss-shell-header"' in html2 and 'hx-swap-oob="outerHTML"' in html2
    assert "Booth A" in html2 and "kw-status-chip" in html2

    for sub, groups in ((STRANGER_SUB, None), (OWNER_SUB, None), (GLOBAL_ADMIN_SUB, ["ADMIN"])):
        assert _resp("GET", uc_path, sub=sub, groups=groups)[0] == 404
        assert _resp("GET", ss_path, sub=sub, groups=groups)[0] == 404
    assert _resp("GET", f"/api/ui/datasets/unit-campaigns/{_enc('UC#missing')}/reports")[0] == 404
    assert _resp("GET", f"/api/ui/datasets/unit-campaigns/{_enc('!!bad')}/reports")[0] == 404
    assert _resp("GET", f"/api/ui/datasets/show-and-sells/{_enc('EVENT#missing')}/report")[0] == 404
    assert _resp("GET", f"/api/ui/datasets/show-and-sells/{_enc('!!bad')}/report")[0] == 404
    assert _resp("GET", uc_path, sub=None)[0] == 401


def test_helper_edge_branches(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.utils import ids as ids_mod

    assert rest_datasets._opt_id(None, ids_mod.ensure_unit_campaign_id) is None
    assert rest_datasets._opt_id("   ", ids_mod.ensure_unit_campaign_id) is None
    assert rest_datasets._opt_id("UC#", ids_mod.ensure_unit_campaign_id) is None
    assert rest_datasets._opt_id("UC#a#b", ids_mod.ensure_unit_campaign_id) is None
    assert rest_datasets._first_str(None, "", 123) == ""
    assert rest_datasets._credit_events_map("not-a-map", {}) == {}
    mapped = rest_datasets._credit_events_map(
        {"E1": {"amountCents": 10}, "bad": "x", "E3": {"amountCents": 20}},
        {"E1": {"locationName": "Booth Z"}},
    )
    assert mapped == {
        "E1": {"amountCents": 10, "actualMinutes": 0, "locationName": "Booth Z"},
        "E3": {"amountCents": 20, "actualMinutes": 0, "locationName": ""},
    }
    assert rest_datasets._format_event_rows([{"sk": "EVENT#x"}]) == []
    assert rest_datasets._format_signup_rows([{"pk": UC_PK, "sk": "SIGNUP#x"}], {}) == []
    rev_ff = rest_datasets._format_order_ds_fulfillment(
        {"fulfillmentId": "f2", "recordType": "REVERSAL", "reversalOfFulfillmentId": "f1", "quantity": 1}
    )
    assert rev_ff["recordType"] == "REVERSAL" and rev_ff["reversalOfFulfillmentId"] == "f1"
    default_ff = rest_datasets._format_order_ds_fulfillment({"fulfillmentId": "f1"})
    assert default_ff["recordType"] == "FULFILLMENT" and "reversalOfFulfillmentId" not in default_ff
    fallback_alloc = rest_datasets._format_alloc_row(
        {"productId": "PRODUCT#other", "showAndSellId": EID, "productName": "Row Name", "startAt": NOW, "endAt": NOW},
        {},
    )
    assert fallback_alloc["productName"] == "Row Name"
    assert unit_auth._member_campaign_matches(None, CID_1) is False
    assert unit_auth._member_campaign_matches({"status": "REMOVED", "campaignId": CID_1}, CID_1) is False

    assert unit_auth.resolve_campaign_uc_pk(CID_1, {"unitCampaignId": 123}, PID_1) is not None
    assert unit_auth.resolve_campaign_uc_pk(CID_SOLO, {"unitCampaignId": "UC#bad#id"}, PID_1) is None

    # _unit_timezone_for_uc with missing uc metadata or missing unitId.
    assert rest_datasets._unit_timezone_for_uc("UC#completely-missing") == "UTC"
    with monkeypatch.context() as mp:
        mp.setattr(
            rest_datasets.common,
            "get_unit_item",
            lambda pk, sk: {"pk": pk, "sk": sk} if sk == "METADATA" else None,
        )
        assert rest_datasets._unit_timezone_for_uc(UC_PK) == "UTC"

    assert unit_auth.hydrate_live_seller_names([], profile_ids={"PROFILE#nobody-exists"}) == {}

    def _raise_busy(_caller: str, _unit: str) -> Any:
        raise AppError(ErrorCode.RESOURCE_BUSY, "busy")

    with monkeypatch.context() as mp:
        mp.setattr(unit_auth, "verify_unit_admin", _raise_busy)
        with pytest.raises(AppError) as busy_exc:
            unit_auth._is_unit_admin_for_member(
                ADMIN_ACCOUNT,
                UNIT_PK,
                {"status": "ACTIVE", "campaignId": CID_1},
                CID_1,
            )
        assert busy_exc.value.error_code == ErrorCode.RESOURCE_BUSY

    assert rest_datasets._catalog_for_id(None) == {} and rest_datasets._catalog_for_id("") == {}
    assert ui_datasets._council_basis({}) == "PHYSICAL_STOCK"
    assert ui_datasets._council_basis({"councilNeedBasis": "CUSTOM"}) == "CUSTOM"

    camp_1 = {"campaignId": CID_1, "profileId": PID_1, "unitCampaignId": UC_PK}
    assert unit_auth.can_view_campaign_calendar(OWNER_ACCOUNT, camp_1) is True
    assert unit_auth.can_view_campaign_calendar(ADMIN_ACCOUNT, camp_1) is True
    assert unit_auth.can_view_campaign_calendar(READER_ACCOUNT, camp_1) is False
    assert unit_auth.can_view_campaign_calendar(ADMIN_ACCOUNT, {"campaignId": "", "profileId": PID_1}) is False
    assert unit_auth.can_view_campaign_calendar(ADMIN_ACCOUNT, {"campaignId": CID_1, "profileId": ""}) is False


def test_order_lines_empty_page_short_circuits_and_reversal_shape(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    path = f"/api/v1/datasets/unit-campaigns/{_enc(UC_PK)}/order-lines"
    last_key = {"unitCampaignId": UC_PK, "orderSortKey": "k", "campaignId": CID_1, "orderId": "ORDER#x"}

    def _no_page_members(_uc: str, _profile_ids: set[str]) -> list[dict[str, Any]]:
        raise AssertionError("member lookup ran for empty order page")

    seen_kwargs: list[dict[str, Any]] = []

    def _spy_query(**kw: Any) -> dict[str, Any]:
        seen_kwargs.append(kw)
        return {"Items": [], "LastEvaluatedKey": last_key}

    with monkeypatch.context() as mp:
        mp.setattr(rest_datasets.tables.orders, "query", _spy_query)
        mp.setattr(rest_datasets, "_page_members", _no_page_members)
        st, _, body = _resp("GET", path)
    assert st == 200 and body["orderLines"] == []
    assert seen_kwargs and seen_kwargs[0]["ScanIndexForward"] is False
    assert unit_auth.decode_cursor_dict(body["nextToken"], {"unitCampaignId", "orderSortKey", "campaignId", "orderId"})


def test_scout_custody_uses_consistent_uc_prefix_query(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    prefixes: list[str] = []
    orig = ledger.query_ledger_prefix

    def _spy(uc_pk: str, prefix: str) -> list[dict[str, Any]]:
        prefixes.append(prefix)
        return orig(uc_pk, prefix)

    monkeypatch.setattr(rest_datasets.ledger, "query_ledger_prefix", _spy)
    st, _, body = _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_1)}/dataset", sub=OWNER_SUB)
    assert st == 200
    assert f"CUSTODY#{PID_1}#" in prefixes
    assert all(c["profileId"] == PID_1 for c in body["custody"])
    assert rest_datasets._clean_uid_part("a/b c#é") == "a_2fb_20c_23_e9"


def test_removed_member_former_unit_admin_cannot_view_calendar(ddb: Any) -> None:
    pid_rem = "PROFILE#p-former"
    cid_rem = "CAMPAIGN#camp-former"
    former_admin_sub = "p6-ds-former-admin"
    former_admin_acct = f"ACCOUNT#{former_admin_sub}"

    _put(ddb, "profiles", {"ownerAccountId": OWNER_ACCOUNT, "profileId": pid_rem, "sellerName": "Former"})
    _put(
        ddb,
        "campaigns",
        {
            "profileId": pid_rem,
            "campaignId": cid_rem,
            "campaignName": "Former Camp",
            "campaignYear": 2026,
            "catalogId": CAT_ID,
            "unitId": UNIT_PK,
            "unitCampaignId": UC_PK,
            "isActive": True,
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": UC_PK,
            "sk": f"MEMBER#{pid_rem}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": pid_rem,
            "campaignId": cid_rem,
            "status": "REMOVED",
        },
    )
    _put(
        ddb,
        "units",
        {
            "pk": UNIT_PK,
            "sk": f"GRANT#{former_admin_acct}",
            "unitId": UNIT_PK,
            "accountId": former_admin_acct,
            "role": "UNIT_ADMIN",
        },
    )
    path = f"/api/v1/datasets/scout-campaigns/{_enc(cid_rem)}/calendar-data"
    st_none, _, body_none = _resp("GET", path, sub=former_admin_sub)
    assert st_none == 404 and body_none["errorCode"] == ErrorCode.NOT_FOUND

    _put(
        ddb,
        "shares",
        {
            "profileId": pid_rem,
            "targetAccountId": former_admin_acct,
            "ownerAccountId": OWNER_ACCOUNT,
            "permissions": ["READ"],
        },
    )
    st_read, _, body_read = _resp("GET", path, sub=former_admin_sub)
    assert st_read == 403 and body_read["errorCode"] == ErrorCode.FORBIDDEN
    camp = ddb.Table(TABLE_NAMES["campaigns"]).get_item(Key={"profileId": pid_rem, "campaignId": cid_rem})["Item"]
    assert unit_auth.can_view_campaign_calendar(former_admin_sub, camp) is False


def _credit_summary_item(uc_pk: str, cid: str, cents: Any, events: Any, pid: str = PID_1) -> dict[str, Any]:
    item: dict[str, Any] = {
        "pk": uc_pk,
        "sk": ledger.credit_summary_sk(cid),
        "campaignId": cid,
        "profileId": pid,
        "approvedAmountCents": cents,
        "version": 1,
        "updatedAt": NOW,
    }
    if events is not False:
        item["byShowAndSellId"] = events
    return item


def test_cross_partition_credit_summary_and_orphan_custody(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    uc_hist2 = "UC#uc-hist-2"
    _put(
        ddb,
        "units",
        {
            "pk": uc_hist2,
            "sk": "METADATA",
            "unitId": UNIT2_PK,
            "unitCampaignId": uc_hist2,
            "catalogId": CAT_ID,
            "campaignName": "Winter 2026",
            "campaignYear": 2026,
        },
    )
    cid_x = "CAMPAIGN#camp-cross"
    _put(
        ddb,
        "campaigns",
        {
            "profileId": PID_1,
            "campaignId": cid_x,
            "campaignName": "Cross Camp",
            "campaignYear": 2026,
            "catalogId": CAT_ID,
            "unitId": UNIT_PK,
            "unitCampaignId": UC_PK,
            "isActive": True,
        },
    )
    ev_hist2 = dict(_event_item(EID_2, location="Booth Hist2"))
    ev_hist2["pk"] = uc_hist2
    ev_hist2["unitCampaignId"] = uc_hist2
    _put(ddb, "unit_campaign_ledger", ev_hist2)

    _put(
        ddb,
        "unit_campaign_ledger",
        _credit_summary_item(UC_PK, cid_x, 1000, {EID: {"amountCents": 1000, "actualMinutes": 30}}),
    )
    _put(
        ddb,
        "unit_campaign_ledger",
        _credit_summary_item(
            uc_hist2, cid_x, 2500, {EID_2: {"amountCents": 2500, "actualMinutes": 60}, "ghost-ev": {"amountCents": 0}}
        ),
    )
    _put(ddb, "unit_campaign_ledger", _credit_summary_item("UC#uc-empty-map", cid_x, 700, {}))
    _put(ddb, "unit_campaign_ledger", _credit_summary_item("UC#uc-zero-only", cid_x, 0, {}))
    _put(ddb, "unit_campaign_ledger", _credit_summary_item("UC#uc-nonmap", cid_x, 300, "not-a-mapping"))

    # Active UC custody item matching cid_x (distinct from CID_1's P_CARAMEL row).
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC_PK,
            "sk": ledger.custody_sk(PID_1, "PRODUCT#active-cross"),
            "profileId": PID_1,
            "campaignId": cid_x,
            "productId": "PRODUCT#active-cross",
            "withScoutQty": 4,
            "version": 1,
        },
    )
    # Orphan custody in uc_hist2: zero qty filtered, positive qty recovered with source catalog name.
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": uc_hist2,
            "sk": ledger.custody_sk(PID_1, P_CARAMEL),
            "profileId": PID_1,
            "campaignId": cid_x,
            "productId": P_CARAMEL,
            "withScoutQty": 0,
            "version": 1,
        },
    )
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": uc_hist2,
            "sk": ledger.custody_sk(PID_1, P_CHOC),
            "profileId": PID_1,
            "campaignId": cid_x,
            "productId": P_CHOC,
            "withScoutQty": 5,
            "version": 2,
        },
    )
    # Orphan custody for a different campaign in uc_hist2 must not leak into cid_x.
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": uc_hist2,
            "sk": ledger.custody_sk(PID_1, "PRODUCT#other-camp-prod"),
            "profileId": PID_1,
            "campaignId": "CAMPAIGN#unrelated-camp",
            "productId": "PRODUCT#other-camp-prod",
            "withScoutQty": 12,
            "version": 1,
        },
    )

    base = f"/api/v1/datasets/scout-campaigns/{_enc(cid_x)}/dataset"
    st, _, body = _resp("GET", base, sub=OWNER_SUB)
    assert st == 200
    cs = body["creditSummary"]
    assert cs["approvedAmountCents"] == 1000 + 2500 + 700 + 300
    assert set(cs["byShowAndSellId"]) == {EID, EID_2, "ghost-ev"}
    assert cs["byShowAndSellId"][EID_2] == {
        "amountCents": 2500,
        "actualMinutes": 60,
        "locationName": "Booth Hist2",
        "startAt": "2026-10-10T15:00:00Z",
        "endAt": "2026-10-10T19:00:00Z",
        "timezone": "America/Chicago",
        "unitDisplayName": "Troop 77",
    }
    assert cs["byShowAndSellId"]["ghost-ev"]["locationName"] == ""
    assert cs["byShowAndSellId"]["ghost-ev"]["unitDisplayName"] == "Troop 77"

    custody_by_key = {(c["unitCampaignId"], c["productId"]): c for c in body["custody"]}
    # Active UC custody for cid_x is kept while CID_1's P_CARAMEL is filtered out; P_CHOC from uc_hist2 is recovered.
    assert (UC_PK, "PRODUCT#active-cross") in custody_by_key
    assert custody_by_key[(UC_PK, "PRODUCT#active-cross")]["withScoutQty"] == 4
    assert (UC_PK, P_CARAMEL) not in custody_by_key and (UC_PK, P_CHOC) not in custody_by_key
    assert custody_by_key[(uc_hist2, P_CHOC)]["withScoutQty"] == 5
    assert custody_by_key[(uc_hist2, P_CHOC)]["productName"] == "Chocolate"
    assert (uc_hist2, P_CARAMEL) not in custody_by_key
    assert (uc_hist2, "PRODUCT#other-camp-prod") not in custody_by_key

    # Inject stale GSI projection rows (deleted base rows) and active-pk GSI rows via monkeypatch.
    real_query = rest_datasets._query_profile_gsi

    def _with_stale(key_condition: Any) -> list[dict[str, Any]]:
        return real_query(key_condition) + [
            {"pk": "UC#deleted-partition", "sk": ledger.credit_summary_sk(cid_x)},
            {"pk": "UC#deleted-partition", "sk": f"CUSTODY#{PID_1}#PRODUCT#ghost"},
            {"pk": UC_PK, "sk": ledger.credit_summary_sk(cid_x)},
        ]

    monkeypatch.setattr(rest_datasets, "_query_profile_gsi", _with_stale)
    st2, _, body2 = _resp("GET", base, sub=OWNER_SUB)
    assert st2 == 200
    assert body2["creditSummary"]["approvedAmountCents"] == cs["approvedAmountCents"]
    assert len(body2["custody"]) == len(body["custody"])


def test_standalone_campaign_recovers_credit_and_custody_metadata(ddb: Any) -> None:
    uc_hist3 = "UC#uc-hist-3"
    _put(
        ddb,
        "units",
        {
            "pk": uc_hist3,
            "sk": "METADATA",
            "unitId": UNIT2_PK,
            "unitCampaignId": uc_hist3,
            "catalogId": CAT_ID,
            "campaignName": "Spring 2026",
            "campaignYear": 2026,
        },
    )
    cid_sa = "CAMPAIGN#camp-sa-rec"
    _put(
        ddb,
        "campaigns",
        {
            "profileId": PID_1,
            "campaignId": cid_sa,
            "campaignName": "Standalone Recovered",
            "campaignYear": 2026,
            "catalogId": CAT_ID,
            "isActive": True,
        },
    )
    ev_sa = dict(_event_item(EID, location="Booth SA"))
    ev_sa["pk"] = uc_hist3
    _put(ddb, "unit_campaign_ledger", ev_sa)
    _put(
        ddb,
        "unit_campaign_ledger",
        _credit_summary_item(uc_hist3, cid_sa, 800, {EID: {"amountCents": 800, "actualMinutes": 20}}),
    )
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": uc_hist3,
            "sk": ledger.custody_sk(PID_1, P_CHOC),
            "profileId": PID_1,
            "campaignId": cid_sa,
            "productId": P_CHOC,
            "withScoutQty": 3,
            "version": 1,
        },
    )
    st, _, body = _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(cid_sa)}/dataset", sub=OWNER_SUB)
    assert st == 200 and body["campaign"]["unitCampaignId"] == ""
    assert body["campaign"]["unitDisplayName"] == "Troop 77" and body["campaign"]["timezone"] == "America/Chicago"
    assert body["creditSummary"]["approvedAmountCents"] == 800
    assert body["creditSummary"]["byShowAndSellId"][EID]["locationName"] == "Booth SA"
    assert len(body["custody"]) == 1 and body["custody"][0]["withScoutQty"] == 3
    assert body["mySignups"] == []


def test_cross_partition_helper_edge_branches(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    assert rest_datasets._pk_sk({}) == ("", "")
    assert rest_datasets._pk_sk({"pk": 123, "sk": None}) == ("", "")
    assert rest_datasets._pk_sk({"pk": "a", "sk": "b"}) == ("a", "b")
    assert rest_datasets._confirmed_other_item({"pk": "", "sk": "s"}, None) is None
    assert rest_datasets._confirmed_other_item({"pk": "p", "sk": ""}, None) is None
    assert rest_datasets._confirmed_other_item({"pk": UC_PK, "sk": "s"}, UC_PK) is None
    assert rest_datasets._confirmed_other_item({"pk": "UC#missing-pk", "sk": "s"}, None) is None
    assert rest_datasets._confirmed_other_items([], None) == []

    existing = ledger.get_ledger_item(UC_PK, ledger.credit_summary_sk(CID_1))
    assert existing is not None
    assert rest_datasets._confirmed_other_items(
        [{"pk": UC_PK, "sk": "x"}, {"pk": "UC#missing-pk2", "sk": "s"}, existing], "UC#active-other"
    ) == [existing]

    active = [
        (UC_PK, {"productId": "PR1", "unitCampaignId": UC_PK, "withScoutQty": 1}),
        (UC_PK, {"productId": "PR_ZERO", "unitCampaignId": UC_PK, "campaignId": CID_1, "withScoutQty": 0}),
        (UC_PK, {"productId": "PR_OTHER", "unitCampaignId": UC_PK, "campaignId": "CAMPAIGN#other", "withScoutQty": 3}),
        (UC_PK, {"productId": "PR_MATCH", "unitCampaignId": UC_PK, "campaignId": CID_1, "withScoutQty": 4}),
    ]
    others = [
        ("UC#b", {"productId": "PR1", "campaignId": CID_1, "withScoutQty": 5, "sk": "CUSTODY#x#PR1"}),
        ("UC#a", {"productId": "PR2", "campaignId": CID_1, "withScoutQty": 2, "sk": "CUSTODY#x#PR2"}),
        ("UC#a", {"productId": "PR2", "campaignId": CID_1, "withScoutQty": 9, "sk": "CUSTODY#y#PR2"}),
        ("UC#c", {"productId": "PR3", "campaignId": "CAMPAIGN#other", "withScoutQty": 4}),
        ("UC#c", {"productId": "PR4", "campaignId": CID_1, "withScoutQty": 0}),
    ]
    # Duplicate unitCampaignId across partitions via explicit attribute collision dedupes by (unitCampaignId, productId).
    others.append((UC_PK, {"productId": "PR1", "unitCampaignId": UC_PK, "campaignId": CID_1, "withScoutQty": 99}))
    merged = rest_datasets._merge_custody_rows(active, others, CID_1)
    merged_keys = [(pk, r["productId"]) for pk, r in merged]
    assert (UC_PK, "PR1") in merged_keys and ("UC#a", "PR2") in merged_keys
    assert (UC_PK, "PR_MATCH") in merged_keys
    assert (UC_PK, "PR_ZERO") not in merged_keys
    assert (UC_PK, "PR_OTHER") not in merged_keys
    assert len(merged_keys) == len(set(merged_keys))
    pr2_rows = [r for pk, r in merged if pk == "UC#a"]
    assert len(pr2_rows) == 1 and pr2_rows[0]["withScoutQty"] == 2

    assert rest_datasets._safe_catalog_products_for_uc("UC#no-meta-at-all") == {}
    _put(ddb, "units", {"pk": "UC#meta-no-cat", "sk": "METADATA", "unitId": UNIT_PK})
    assert rest_datasets._safe_catalog_products_for_uc("UC#meta-no-cat") == {}
    _put(ddb, "units", {"pk": "UC#meta-bad-cat", "sk": "METADATA", "unitId": UNIT_PK, "catalogId": "CATALOG#missing"})
    assert rest_datasets._safe_catalog_products_for_uc("UC#meta-bad-cat") == {}
    assert P_CARAMEL in rest_datasets._safe_catalog_products_for_uc(UC_PK)
    assert rest_datasets._unit_meta_for_uc(UC_PK) != {}

    assert rest_datasets._product_name_for_row({"productId": "P1"}, {"P1": {"productName": "Name"}}) == "Name"
    assert rest_datasets._product_name_for_row({"productId": "P2", "productName": "Row N"}, {}) == "Row N"
    assert rest_datasets._product_name_for_row({"productId": "P3"}, {}) == "P3"

    assert rest_datasets._slot_label({"slots": "bad"}, "S1") == ""
    ev_slots = {"slots": ["bad-slot", {"slotId": "S1", "label": "  "}, {"slotId": "S2", "label": "AM"}]}
    assert rest_datasets._slot_label(ev_slots, "S1") == "  "
    assert rest_datasets._slot_label(ev_slots, "S2") == "AM"
    assert rest_datasets._slot_label(ev_slots, "S3") == ""

    assert rest_datasets._unit_meta_for_uc("UC#no-unit-meta-xyz") == {}
    _put(ddb, "units", {"pk": "UC#no-unit-id-meta", "sk": "METADATA"})
    assert rest_datasets._unit_meta_for_uc("UC#no-unit-id-meta") == {}
    _put(ddb, "units", {"pk": "UC#unit-missing-meta", "sk": "METADATA", "unitId": "UNIT#no-such-unit"})
    assert rest_datasets._unit_meta_for_uc("UC#unit-missing-meta") == {}

    assert rest_datasets._hydrated_credit_event({"amountCents": 5}, None, "UTC", "") == {
        "amountCents": 5,
        "actualMinutes": 0,
        "locationName": "",
        "startAt": "",
        "endAt": "",
        "timezone": "UTC",
        "unitDisplayName": "",
    }
    assert (
        rest_datasets._hydrated_credit_event({}, {"timezone": "Europe/Paris", "locationName": ""}, "UTC", "U")[
            "locationName"
        ]
        == ""
    )

    assert rest_datasets._member_campaign_keys(
        [{"profileId": "P1", "campaignId": "C1"}, {"profileId": "P2"}, {"campaignId": "C3"}, {}]
    ) == [{"profileId": "P1", "campaignId": "C1"}]
    assert rest_datasets._campaign_display_name({"campaignName": "Fall"}) == "Fall"
    assert rest_datasets._campaign_display_name({"campaignName": "Fall 2026", "campaignYear": 2026}) == "Fall 2026"
    assert rest_datasets._campaign_display_name({"campaignName": "Fall", "campaignYear": 2026}) == "Fall 2026"
    from src.handlers import show_sell_common

    assert (
        show_sell_common.format_finalization({"pk": "p", "sk": "s", "totalConfirmedMinutes": 75})[
            "totalConfirmedMinutes"
        ]
        == 75
    )
    assert (
        show_sell_common.format_finalization(
            {"pk": "p", "sk": "s", "credits": [{"actualMinutes": 30}, {"actualMinutes": 45}, "skip"]}
        )["totalConfirmedMinutes"]
        == 75
    )
    members = [
        {"profileId": PID_1, "campaignId": "CAMPAIGN#nonexistent-camp"},
        {"profileId": PID_1, "campaignId": CID_1},
    ]
    out_members = rest_datasets._attach_member_campaign_names(members)
    assert out_members[0]["campaignName"] == "" and out_members[1]["campaignName"] == "Campaign lice 2026"
    assert rest_datasets._attach_member_campaign_names([]) == []

    assert rest_datasets._summary_has_credits({"approvedAmountCents": 0, "byShowAndSellId": {"E": {"amountCents": 0}}})
    assert not rest_datasets._summary_has_credits({"approvedAmountCents": 0, "byShowAndSellId": {}})
    assert rest_datasets._ev_str(None, "startAt") == ""
    assert rest_datasets._my_signup_rows(None, PID_1, CID_1) == []

    with monkeypatch.context() as mp:
        mp.setattr(rest_datasets.ledger, "batch_get_ledger_items", lambda uc, sks: [])
        assert rest_datasets._hydrate_merged_credit_events({}) == {}


def test_product_name_and_catalog_fallbacks_via_handler(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    uc_hist4 = "UC#uc-hist-4"
    _put(ddb, "units", {"pk": uc_hist4, "sk": "METADATA", "unitId": UNIT2_PK, "unitCampaignId": uc_hist4})
    cid_h4 = "CAMPAIGN#camp-h4"
    _put(
        ddb,
        "campaigns",
        {"profileId": PID_1, "campaignId": cid_h4, "campaignName": "H4", "campaignYear": 2026, "isActive": True},
    )
    # uc_hist4 has no catalogId on UC metadata -> _safe_catalog_products_for_uc returns {}; productName falls back to row.
    for prod_id, qty, name in (("PRODUCT#p-row-name", 2, "Row Custody Name"), ("PRODUCT#p-id-only", 1, None)):
        row: dict[str, Any] = {
            "pk": uc_hist4,
            "sk": ledger.custody_sk(PID_1, prod_id),
            "profileId": PID_1,
            "campaignId": cid_h4,
            "productId": prod_id,
            "withScoutQty": qty,
            "version": 1,
        }
        if name is not None:
            row["productName"] = name
        _put(ddb, "unit_campaign_ledger", row)
    st, _, body = _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(cid_h4)}/dataset", sub=OWNER_SUB)
    assert st == 200 and body["creditSummary"] is None
    # Standalone campaign with only orphan custody recovery also derives campaign unit metadata from custody source UC.
    assert len(body["custody"]) == 2
    names = {c["productId"]: c["productName"] for c in body["custody"]}
    assert names == {"PRODUCT#p-row-name": "Row Custody Name", "PRODUCT#p-id-only": "PRODUCT#p-id-only"}


def test_unit_and_scout_datasets_filter_zero_and_mismatched_active_custody(ddb: Any) -> None:
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC_PK,
            "sk": ledger.custody_sk(PID_1, "PRODUCT#returned-zero"),
            "profileId": PID_1,
            "campaignId": CID_1,
            "productId": "PRODUCT#returned-zero",
            "withScoutQty": 0,
            "version": 2,
        },
    )
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC_PK,
            "sk": ledger.custody_sk(PID_1, "PRODUCT#neg"),
            "profileId": PID_1,
            "campaignId": CID_1,
            "productId": "PRODUCT#neg",
            "withScoutQty": -1,
            "version": 1,
        },
    )
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC_PK,
            "sk": ledger.custody_sk(PID_1, "PRODUCT#other-camp"),
            "profileId": PID_1,
            "campaignId": "CAMPAIGN#different-camp",
            "productId": "PRODUCT#other-camp",
            "withScoutQty": 7,
            "version": 1,
        },
    )
    _put(
        ddb,
        "unit_campaign_ledger",
        {
            "pk": UC_PK,
            "sk": ledger.custody_sk(PID_1, "PRODUCT#no-camp-id"),
            "profileId": PID_1,
            "productId": "PRODUCT#no-camp-id",
            "withScoutQty": 2,
            "version": 1,
        },
    )

    st_u, _, unit_body = _resp("GET", f"/api/v1/datasets/unit-campaigns/{_enc(UC_PK)}/dataset", sub=ADMIN_SUB)
    assert st_u == 200
    assert all(c["withScoutQty"] > 0 for c in unit_body["custody"])
    unit_prods = {c["productId"] for c in unit_body["custody"]}
    assert "PRODUCT#returned-zero" not in unit_prods and "PRODUCT#neg" not in unit_prods
    assert {"PRODUCT#other-camp", "PRODUCT#no-camp-id"} <= unit_prods

    st_s, _, scout_body = _resp("GET", f"/api/v1/datasets/scout-campaigns/{_enc(CID_1)}/dataset", sub=OWNER_SUB)
    assert st_s == 200
    assert all(c["withScoutQty"] > 0 for c in scout_body["custody"])
    scout_prods = {c["productId"] for c in scout_body["custody"]}
    assert "PRODUCT#returned-zero" not in scout_prods and "PRODUCT#neg" not in scout_prods
    assert "PRODUCT#other-camp" not in scout_prods
    assert "PRODUCT#no-camp-id" in scout_prods
