"""Behavioral scope check for the unit-ops execution role (Show & Sell slice 2).

The unit-operations Lambda runs under the scoped per-domain role in
``tofu/application/modules/iam/main.tf``: full CRUD on ``units`` (the primary
writable DynamoDB table), keyed GetItem/UpdateItem on
``public_order_throttles``, PutItem + ConditionCheckItem on ``campaigns`` and
UpdateItem ONLY on ``profiles`` (the one-click join's seller-campaign writes:
the campaign row a join provisions, the in-transaction check that an existing
campaign is still joinable, and the profile's latestCampaignId stamp, #331 —
no whole-item PutItem on ``profiles``), read-only joins for the
authorization reads (accounts, catalogs, campaigns,
profiles, shares) and the ledger's
active-signup guard query (unit_campaign_ledger), and S3 scoped to
``payment-qr-codes/units/*``. No Scan anywhere in the unit-ops policy.

The behavioral tests invoke the real handlers against moto DynamoDB while
recording every DynamoDB and S3 API call at the botocore layer, then assert
the recorded (operation, table) pairs stay within what the scoped role
permits. IAM authorizes a TransactWriteItems call through its PER-ITEM
actions, so the recorder expands each transaction into its
PutItem/UpdateItem/DeleteItem/ConditionCheckItem operations -- the exact
signal needed to re-scope the domain role if a handler ever escapes it.
Pre-signed URL generation never reaches this layer (it is pure client-side
signing), so no S3 call is recorded for the URL fields -- but the role still
grants s3:PutObject on the QR prefix, because S3 authorizes the browser's
pre-signed POST against the signing role's policy at request time.

The static tie-in tests read the tofu modules themselves, so a role grant
that drifts from what the handlers actually need fails the suite.
"""

import hashlib
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import botocore.client
import pytest

from src.domain import units as rules
from src.handlers import unit_operations as router
from src.handlers import unit_payment_ops as payment
from src.utils.dynamodb import tables

REPO_ROOT = Path(__file__).resolve().parents[2]
IAM_MAIN_TF = REPO_ROOT / "tofu" / "application" / "modules" / "iam" / "main.tf"
LAMBDA_MAIN_TF = REPO_ROOT / "tofu" / "application" / "modules" / "lambda" / "main.tf"

UNITS_TABLE = "kernelworx-units-ue1-dev"
THROTTLES_TABLE = "kernelworx-public-order-throttles-ue1-dev"
ACCOUNTS_TABLE = "kernelworx-accounts-ue1-dev"
CATALOGS_TABLE = "kernelworx-catalogs-ue1-dev"
CAMPAIGNS_TABLE = "kernelworx-campaigns-v2-ue1-dev"
PROFILES_TABLE = "kernelworx-profiles-v2-ue1-dev"
SHARES_TABLE = "kernelworx-shares-ue1-dev"
LEDGER_TABLE = "kernelworx-unit-campaign-ledger-ue1-dev"
BUCKET = "kernelworx-exports-ue1-dev"

UNIT = "unit-scope-1"
SUB = "scope-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
OTHER_SUB = "other-sub-2"
DB_OTHER = f"ACCOUNT#{OTHER_SUB}"
PM_ID = "PM#scope-1"
CREATED_AT = "2026-01-01T00:00:00+00:00"
JOIN_CODE = "ABCD1234"
INVITE_CODE = "ABCD1234EFGH5678"
PROFILE_ID = "PROFILE#p1"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
CATALOG_ID = "CATALOG#cat-1"
UC_ID = f"UC#{UNIT}#row-1"
UC_SK = "UC#row-1"

# The role's action sets, mirroring tofu/application/modules/iam/main.tf.
UNIT_OPS_WRITE_ACTIONS = {
    "GetItem",
    "PutItem",
    "UpdateItem",
    "DeleteItem",
    "ConditionCheckItem",
    "Query",
    "BatchGetItem",
}
THROTTLE_ACTIONS = {"GetItem", "UpdateItem"}
READ_ONLY_ACTIONS = {"GetItem", "Query", "BatchGetItem"}
# The one-click join's seller-campaign writes, split per table: campaigns
# carries the provisioned row's PutItem plus the ConditionCheckItem that
# refuses to bind a membership to a campaign that vanished or deactivated
# since it was read; profiles carries ONLY the latestCampaignId stamp's
# UpdateItem (#331) — never a whole-item PutItem.
CAMPAIGN_JOIN_ACTIONS = {"PutItem", "ConditionCheckItem"}
PROFILE_STAMP_ACTIONS = {"UpdateItem"}
READ_ONLY_TABLES = {ACCOUNTS_TABLE, CATALOGS_TABLE, CAMPAIGNS_TABLE, PROFILES_TABLE, SHARES_TABLE, LEDGER_TABLE}
ALLOWED_S3_OPERATIONS = {"PutObject", "GetObject", "DeleteObject"}
ALLOWED_S3_PREFIX = "payment-qr-codes/units/"

# QR objects must carry the magic numbers of their key's extension.
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"qr-image-bytes"


class ApiCallRecorder:
    """Records DynamoDB and S3 API calls once ``attach()`` is invoked.

    Hooks botocore's ``BaseClient._make_api_call`` so resource-style
    (Table.get_item/update_item) and client-style calls are captured with
    their real operation names. TransactWriteItems expands into the per-item
    actions IAM actually authorizes (PutItem/UpdateItem/DeleteItem/
    ConditionCheckItem with the item's TableName -- which rides INSIDE the
    operation dict, not at the item's top level). Seeding performed before
    ``attach()`` is not recorded.
    """

    _TWI_ACTIONS = {
        "Put": "PutItem",
        "Update": "UpdateItem",
        "Delete": "DeleteItem",
        "ConditionCheck": "ConditionCheckItem",
    }

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.dynamodb_calls: List[Tuple[str, str]] = []
        self.s3_calls: List[Tuple[str, str]] = []
        self._monkeypatch = monkeypatch

    def attach(self) -> None:
        original = botocore.client.BaseClient._make_api_call
        dynamodb_calls = self.dynamodb_calls
        s3_calls = self.s3_calls

        def recording_call(self: Any, operation_name: str, params: Any) -> Any:
            service = self.meta.service_model.service_name
            if service == "dynamodb" and isinstance(params, dict):
                if operation_name == "TransactWriteItems":
                    for item in params.get("TransactItems", []):
                        for op_key, action in ApiCallRecorder._TWI_ACTIONS.items():
                            if op_key in item:
                                operation = item[op_key]
                                table = operation.get("TableName") if isinstance(operation, dict) else None
                                if isinstance(table, str):
                                    dynamodb_calls.append((action, table))
                else:
                    call_tables: List[str] = []
                    if isinstance(params.get("TableName"), str):
                        call_tables.append(params["TableName"])
                    if isinstance(params.get("RequestItems"), dict):
                        call_tables.extend(params["RequestItems"].keys())
                    for table in call_tables:
                        dynamodb_calls.append((operation_name, table))
            elif service == "s3" and isinstance(params, dict):
                key = params.get("Key")
                if isinstance(key, str):
                    s3_calls.append((operation_name, key))
            return original(self, operation_name, params)

        self._monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", recording_call)


@pytest.fixture
def api_calls(monkeypatch: pytest.MonkeyPatch) -> ApiCallRecorder:
    """Provide an API call recorder; call ``attach()`` after seeding data."""
    return ApiCallRecorder(monkeypatch)


def assert_within_unit_ops_role_scope(recorder: ApiCallRecorder, *, expect_dynamodb: bool = True) -> None:
    """Assert recorded calls stay within the unit-ops scoped role policy."""
    if expect_dynamodb:
        assert recorder.dynamodb_calls, "expected the handler to issue DynamoDB calls"
    for op, table in recorder.dynamodb_calls:
        if table == UNITS_TABLE:
            assert op in UNIT_OPS_WRITE_ACTIONS, f"unexpected units action: {op}"
        elif table == THROTTLES_TABLE:
            assert op in THROTTLE_ACTIONS, f"throttle table write action beyond Get/Update: {op}"
        elif table == CAMPAIGNS_TABLE:
            allowed = READ_ONLY_ACTIONS | CAMPAIGN_JOIN_ACTIONS
            assert op in allowed, f"action beyond the join campaign grants: {op} on campaigns"
        elif table == PROFILES_TABLE:
            allowed = READ_ONLY_ACTIONS | PROFILE_STAMP_ACTIONS
            assert op in allowed, f"action beyond the latestCampaignId stamp grant: {op} on profiles"
        elif table in READ_ONLY_TABLES:
            assert op in READ_ONLY_ACTIONS, f"write action on a read-only joined table: {op} on {table}"
        else:
            pytest.fail(f"handler touched a table outside the unit-ops role scope: {table}")
    for op, key in recorder.s3_calls:
        assert op in ALLOWED_S3_OPERATIONS, f"unexpected S3 operation: {op}"
        assert key.startswith(ALLOWED_S3_PREFIX), f"S3 access outside the units QR prefix: {key!r}"


def _seed_unit(*, methods: Optional[List[Dict[str, Any]]] = None, version: int = 1) -> None:
    """Seed the caller's unit: METADATA plus their GRANT row."""
    item: Dict[str, Any] = {
        "pk": f"UNIT#{UNIT}",
        "sk": "METADATA",
        "unitType": "Pack",
        "unitNumber": 158,
        "city": "Springfield",
        "state": "IL",
        "displayName": "Pack 158",
        "metadataKey": "pack#158#springfield#il",
        "adminCount": 2,
        "activeInviteCount": 1,
        "version": version,
        "paymentMethods": methods or [],
        "createdAt": CREATED_AT,
        "updatedAt": CREATED_AT,
    }
    tables.units.put_item(Item=item)
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"GRANT#{DB_CALLER}",
            "accountId": DB_CALLER,
            "unitId": UNIT,
            "role": rules.UNIT_ROLE_ADMIN,
            "createdAt": CREATED_AT,
        }
    )


def _seed_account() -> None:
    """Seed the caller's accounts row for the grant-view projection."""
    tables.accounts.put_item(
        Item={"accountId": DB_CALLER, "email": "caller@example.com", "givenName": "Callie", "familyName": "Caller"}
    )


def _seed_invite_and_pointer() -> None:
    """Seed a redeemable invite plus its pointer row."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"INVITE#{INVITE_CODE}",
            "inviteCode": INVITE_CODE,
            "unitId": UNIT,
            "createdByAccountId": DB_CALLER,
            "createdAt": CREATED_AT,
            "expiresAtEpoch": int(time.time()) + 86400,
        }
    )
    tables.units.put_item(Item={"pk": f"INVITE#{INVITE_CODE}", "sk": "POINTER", "unitId": UNIT})


def _seed_uc_row_and_pointer() -> None:
    """Seed an active unit campaign row plus its join pointer."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "campaignName": "Spring",
            "campaignYear": 2026,
            "catalogId": CATALOG_ID,
            "joinCode": JOIN_CODE,
            "isActive": True,
            "version": 1,
            "createdAt": CREATED_AT,
            "updatedAt": CREATED_AT,
        }
    )
    tables.units.put_item(Item={"pk": f"JOIN#{JOIN_CODE}", "sk": "POINTER", "unitCampaignId": UC_ID})


# The router's query fields take their arguments at the top level; every other
# field is a mutation whose payload rides under "input".
_QUERY_FIELDS = frozenset(
    {
        "myUnits",
        "myShowAndSellAccess",
        "unit",
        "unitPaymentMethodQrDownloadUrl",
        "participantPaymentMethodQrDownloadUrl",
        "unitCampaignJoinInfo",
    }
)


def _event(field: str, arguments: Dict[str, Any], sub: str = SUB) -> Dict[str, Any]:
    """A minimal AppSync event for one unit field, wrapped the way the router expects."""
    payload: Dict[str, Any] = arguments if field in _QUERY_FIELDS else {"input": arguments}
    return {"arguments": payload, "identity": {"sub": sub}, "info": {"fieldName": field}}


def _dispatch(field: str, arguments: Dict[str, Any], sub: str = SUB) -> Any:
    """Dispatch one field through the router, failing loudly on an error payload."""
    result = router.lambda_handler(_event(field, arguments, sub), None)
    if isinstance(result, dict) and result.get("__isError") is True:
        pytest.fail(f"{field} errored: {result}")
    return result


class TestUnitReadPaths:
    """The read-only paths: get_unit and myUnits never write."""

    def test_get_unit(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_unit()
        _seed_account()
        api_calls.attach()
        view = _dispatch("unit", {"unitId": UNIT})
        assert view["unitId"] == UNIT
        assert_within_unit_ops_role_scope(api_calls)
        writes = {
            op for op, table in api_calls.dynamodb_calls if table == UNITS_TABLE and op not in {"GetItem", "Query"}
        }
        assert not writes, f"get_unit issued writes: {writes}"

    def test_my_units(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_unit()
        _seed_account()
        api_calls.attach()
        views = _dispatch("myUnits", {})
        assert isinstance(views, list)
        assert [view["unitId"] for view in views] == [UNIT]
        assert_within_unit_ops_role_scope(api_calls)
        writes = {
            op for op, table in api_calls.dynamodb_calls if table == UNITS_TABLE and op not in {"GetItem", "Query"}
        }
        assert not writes, f"myUnits issued writes: {writes}"

    def test_my_show_and_sell_access(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        # The hub-eligibility read touches every joined table the role already
        # grants: the units GSIs plus the strongly consistent GRANT/METADATA
        # GetItem confirmations (admin side) and the membership confirmation
        # GetItem, the shares GSI locator plus the strongly consistent base-table
        # share re-read (GetItem), and BOTH share-validation paths on profiles —
        # the consistent GetItem for a share that stores its ownerAccountId (#432)
        # and the profileId-index Query for a legacy share without one. Nothing
        # writes and no table outside the role's scope is touched.
        _seed_unit()
        _seed_account()
        # Share WITH a stored owner: the #432 owner check is a consistent
        # GetItem on the profiles base table keyed by the share's owner.
        tables.profiles.put_item(Item={"ownerAccountId": DB_OTHER, "profileId": PROFILE_ID, "sellerName": "Sam Seller"})
        tables.shares.put_item(
            Item={
                "profileId": PROFILE_ID,
                "targetAccountId": DB_CALLER,
                "permissions": ["WRITE"],
                "ownerAccountId": DB_OTHER,
            }
        )
        # Legacy share WITHOUT an ownerAccountId: validated through the
        # eventually consistent profileId-index instead of a keyed GetItem.
        legacy_profile_id = "PROFILE#p-legacy"
        tables.profiles.put_item(Item={"ownerAccountId": DB_OTHER, "profileId": legacy_profile_id})
        tables.shares.put_item(
            Item={"profileId": legacy_profile_id, "targetAccountId": DB_CALLER, "permissions": ["READ"]}
        )
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "profileId": PROFILE_ID,
                "unitCampaignId": UC_ID,
                "unitId": UNIT,
                "campaignId": CAMPAIGN_ID,
                "status": "ACTIVE",
                "joinedByAccountId": DB_CALLER,
                "joinedAt": CREATED_AT,
                "version": 1,
            }
        )
        api_calls.attach()
        result = _dispatch("myShowAndSellAccess", {})
        assert result == {"isUnitAdmin": True, "hasJoinedScoutCampaign": True}
        assert_within_unit_ops_role_scope(api_calls)
        writes = {op for op, _ in api_calls.dynamodb_calls if op not in READ_ONLY_ACTIONS}
        assert not writes, f"myShowAndSellAccess issued writes: {writes}"
        assert ("Query", UNITS_TABLE) in api_calls.dynamodb_calls
        assert ("GetItem", UNITS_TABLE) in api_calls.dynamodb_calls
        assert ("Query", PROFILES_TABLE) in api_calls.dynamodb_calls
        assert ("GetItem", PROFILES_TABLE) in api_calls.dynamodb_calls
        assert ("Query", SHARES_TABLE) in api_calls.dynamodb_calls
        assert ("GetItem", SHARES_TABLE) in api_calls.dynamodb_calls


class TestCreateUnit:
    """createUnit: the only writes are the units-table puts inside the transaction."""

    def test_create(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_account()
        api_calls.attach()
        view = _dispatch(
            "createUnit",
            {
                "unitType": "Pack",
                "unitNumber": 158,
                "city": "Springfield",
                "state": "IL",
                "timezone": "America/Chicago",
                "idempotencyKey": "scope-1",
            },
        )
        assert view["unitType"] == "Pack"
        assert_within_unit_ops_role_scope(api_calls)
        assert ("PutItem", UNITS_TABLE) in api_calls.dynamodb_calls


class TestRedeemInvite:
    """redeem: the throttle table's keyed Get plus units writes; a miss still records."""

    def test_redeem(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        # The redeemer is a DIFFERENT account: the caller's own seeded GRANT
        # row would cancel the transaction's attribute_not_exists guard.
        _seed_unit()
        _seed_invite_and_pointer()
        api_calls.attach()
        grant = _dispatch("redeemUnitInvite", {"inviteCode": INVITE_CODE, "idempotencyKey": "scope-1"}, sub=OTHER_SUB)
        assert grant["accountId"] == DB_OTHER
        assert grant["role"] == rules.UNIT_ROLE_ADMIN
        assert_within_unit_ops_role_scope(api_calls)
        # A successful redemption only READS the throttle window; it is not a failed attempt.
        assert ("GetItem", THROTTLES_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", THROTTLES_TABLE) not in api_calls.dynamodb_calls

    def test_failed_redeem_records_the_attempt(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        # The pointer survives but the INVITE row is gone: the miss path records
        # the failed attempt in the throttle window (UpdateItem) and errors NOT-OK.
        _seed_unit()
        _seed_account()
        tables.units.put_item(Item={"pk": f"INVITE#{INVITE_CODE}", "sk": "POINTER", "unitId": UNIT})
        api_calls.attach()
        result = router.lambda_handler(
            _event("redeemUnitInvite", {"inviteCode": INVITE_CODE, "idempotencyKey": "scope-1"}, sub=OTHER_SUB), None
        )
        assert isinstance(result, dict)
        assert result.get("__isError") is True
        assert result.get("errorCode") == "INVITE_ALREADY_USED"
        assert_within_unit_ops_role_scope(api_calls)
        assert ("GetItem", THROTTLES_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", THROTTLES_TABLE) in api_calls.dynamodb_calls


class TestPaymentConfirm:
    """confirm upload: S3 stays inside the units QR prefix; units carries the write."""

    def test_confirm(self, dynamodb_table: Any, api_calls: ApiCallRecorder, s3_bucket: Any) -> None:
        sha = hashlib.sha256(PNG_BYTES).hexdigest()
        upload_key = rules.build_unit_qr_upload_key(UNIT, PM_ID, sha, "png", "upload-uid")
        _seed_unit(
            methods=[
                {
                    "paymentMethodId": PM_ID,
                    "displayName": "Venmo",
                    "isBuiltIn": False,
                    "isActive": True,
                    "qrCodeS3Key": None,
                    "version": 1,
                }
            ]
        )
        s3_bucket.put_object(Bucket=BUCKET, Key=upload_key, Body=PNG_BYTES)
        api_calls.attach()
        payment.confirm_unit_payment_method_qr_upload(
            {
                "unitId": UNIT,
                "paymentMethodId": PM_ID,
                "uploadS3Key": upload_key,
                "expectedSha256Hex": sha,
                "expectedUnitVersion": 1,
                "idempotencyKey": "scope-1",
            },
            SUB,
        )
        assert_within_unit_ops_role_scope(api_calls)
        assert ("GetObject", upload_key) in api_calls.s3_calls
        assert any(op == "PutObject" and key.startswith(ALLOWED_S3_PREFIX) for op, key in api_calls.s3_calls)
        assert ("DeleteObject", upload_key) in api_calls.s3_calls
        assert ("UpdateItem", UNITS_TABLE) in api_calls.dynamodb_calls
        assert ("PutItem", UNITS_TABLE) in api_calls.dynamodb_calls


class TestParticipantQrDownload:
    """The participant-scoped QR download stays inside the role's read grants.

    The path proves profile READ access (a keyed profiles GetItem), resolves
    the seller campaign through the campaignId-index GSI (a campaigns Query --
    the join grant's read half), reads the join guard and the unit METADATA
    (units GetItems), and pre-signs the attachment URL client-side: no S3 API
    call is recorded, and nothing writes.
    """

    def test_participant_qr_download_stays_in_scope(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        sha = hashlib.sha256(PNG_BYTES).hexdigest()
        attach_key = rules.build_unit_qr_attachment_key(UNIT, PM_ID, sha, "png", "attach-uid")
        _seed_unit(
            methods=[
                {
                    "paymentMethodId": PM_ID,
                    "displayName": "Venmo",
                    "isBuiltIn": False,
                    "isActive": True,
                    "qrCodeS3Key": attach_key,
                    "version": 1,
                }
            ]
        )
        tables.campaigns.put_item(Item={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID, "campaignName": "Camp"})
        tables.profiles.put_item(Item={"ownerAccountId": DB_CALLER, "profileId": PROFILE_ID})
        tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "sk": "GUARD", "activeUnitCampaignId": UC_ID})
        api_calls.attach()
        url = _dispatch("participantPaymentMethodQrDownloadUrl", {"campaignId": "camp-1", "paymentMethodId": PM_ID})
        assert str(url).startswith("https://")
        assert_within_unit_ops_role_scope(api_calls)
        assert not api_calls.s3_calls, "pre-signing is client-side; no S3 API call may ride along"
        writes = {op for op, _ in api_calls.dynamodb_calls if op not in READ_ONLY_ACTIONS}
        assert not writes, f"the participant QR download issued writes: {writes}"
        assert ("Query", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls
        assert ("GetItem", PROFILES_TABLE) in api_calls.dynamodb_calls
        assert ("GetItem", UNITS_TABLE) in api_calls.dynamodb_calls


class TestJoinAndRemove:
    """join/remove: authorization reads stay read-only; the explicit join's writes ride the units table plus the campaigns ConditionCheckItem bind check, and the one-click join's provisioning writes ride the campaigns PutItem / profiles UpdateItem grants."""

    def test_join(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_uc_row_and_pointer()
        tables.profiles.put_item(
            Item={"ownerAccountId": DB_CALLER, "profileId": PROFILE_ID, "sellerName": "Sam Seller"}
        )
        tables.campaigns.put_item(
            Item={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID, "campaignName": "Fall", "catalogId": CATALOG_ID}
        )
        api_calls.attach()
        view = _dispatch(
            "joinUnitCampaign",
            {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "scope-1"},
        )
        assert view["status"] == "ACTIVE"
        assert_within_unit_ops_role_scope(api_calls)
        assert ("GetItem", PROFILES_TABLE) in api_calls.dynamodb_calls
        assert ("GetItem", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls
        assert ("PutItem", UNITS_TABLE) in api_calls.dynamodb_calls
        # The bind-existing path queues the in-transaction campaign
        # existence/isActive check (ConditionCheckItem on campaigns).
        assert ("ConditionCheckItem", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls

    def test_join_auto_provision(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        # The one-click join (no campaignId) on a zero-campaign profile: the
        # provisioned campaign row and the latestCampaignId stamp are the only
        # campaigns/profiles writes, and both stay inside the split grants.
        _seed_uc_row_and_pointer()
        tables.profiles.put_item(
            Item={"ownerAccountId": DB_CALLER, "profileId": PROFILE_ID, "sellerName": "Sam Seller"}
        )
        api_calls.attach()
        view = _dispatch("joinUnitCampaign", {"profileId": "p1", "joinCode": JOIN_CODE, "idempotencyKey": "scope-1"})
        assert view["status"] == "ACTIVE"
        assert_within_unit_ops_role_scope(api_calls)
        assert ("PutItem", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", PROFILES_TABLE) in api_calls.dynamodb_calls
        assert ("PutItem", UNITS_TABLE) in api_calls.dynamodb_calls
        # The provision path queues no campaign-bind check, and neither table
        # receives a DeleteItem or a whole-item PutItem on profiles.
        assert ("ConditionCheckItem", CAMPAIGNS_TABLE) not in api_calls.dynamodb_calls
        for op, table in api_calls.dynamodb_calls:
            if table == CAMPAIGNS_TABLE:
                assert op in CAMPAIGN_JOIN_ACTIONS | READ_ONLY_ACTIONS, f"{op} on campaigns"
            if table == PROFILES_TABLE:
                assert op in PROFILE_STAMP_ACTIONS | READ_ONLY_ACTIONS, f"{op} on profiles"

    def test_remove(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_unit()
        _seed_uc_row_and_pointer()
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "profileId": PROFILE_ID,
                "unitCampaignId": UC_ID,
                "unitId": UNIT,
                "campaignId": CAMPAIGN_ID,
                "status": "ACTIVE",
                "joinedByAccountId": DB_CALLER,
                "joinedAt": CREATED_AT,
                "version": 1,
            }
        )
        tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "sk": "GUARD", "activeUnitCampaignId": UC_ID})
        api_calls.attach()
        view = _dispatch(
            "removeUnitCampaignMembership",
            {"unitCampaignId": UC_ID, "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "scope-1"},
        )
        assert view["status"] == "REMOVED"
        assert_within_unit_ops_role_scope(api_calls)
        assert ("UpdateItem", UNITS_TABLE) in api_calls.dynamodb_calls
        # The active-signup guard reads the ledger; the removal writes nothing there.
        assert ("Query", LEDGER_TABLE) in api_calls.dynamodb_calls


class TestTofuRoleScopeTieIn:
    """The static half: the tofu grants match the behavioral scope asserted above."""

    def test_table_key_scopes(self) -> None:
        normalized = " ".join(IAM_MAIN_TF.read_text().split())
        assert 'unit_ops_write_table_keys = ["units"]' in normalized
        assert (
            'unit_ops_read_table_keys = ["accounts", "catalogs", "campaigns", "profiles", "shares", "unit_campaign_ledger"]'
            in normalized
        )
        # The per-table split replaced the old combined provision local.
        assert "unit_ops_provision" not in normalized

    def test_split_provision_statements(self) -> None:
        normalized = " ".join(IAM_MAIN_TF.read_text().split())
        # campaigns: the provisioned row's PutItem + the bind check's ConditionCheckItem.
        assert 'actions = ["dynamodb:PutItem", "dynamodb:ConditionCheckItem"]' in normalized
        assert 'resources = [var.dynamodb_table_arns["campaigns"]]' in normalized
        # profiles: the latestCampaignId stamp's UpdateItem ONLY — no PutItem.
        assert 'actions = ["dynamodb:UpdateItem"]' in normalized
        assert 'resources = [var.dynamodb_table_arns["profiles"]]' in normalized

    def test_granted_actions(self) -> None:
        text = IAM_MAIN_TF.read_text()
        for action in sorted(UNIT_OPS_WRITE_ACTIONS):
            assert f'"dynamodb:{action}"' in text, f"the role no longer grants dynamodb:{action}"
        for action in sorted(ALLOWED_S3_OPERATIONS):
            assert f'"s3:{action}"' in text, f"the role no longer grants s3:{action}"
        assert "payment-qr-codes/units/*" in text

    def test_no_scan_in_the_unit_ops_policy(self) -> None:
        text = IAM_MAIN_TF.read_text()
        marker = 'data "aws_iam_policy_document" "lambda_unit_ops_dynamodb"'
        assert marker in text, "the unit-ops DynamoDB policy document is gone"
        start = text.index(marker)
        end = text.index('resource "aws_iam_role_policy" "lambda_unit_ops_dynamodb"', start)
        assert "dynamodb:Scan" not in text[start:end]

    def test_lambda_wiring(self) -> None:
        text = LAMBDA_MAIN_TF.read_text()
        assert '"unit-operations"' in text
        assert "handlers.unit_operations.lambda_handler" in text
