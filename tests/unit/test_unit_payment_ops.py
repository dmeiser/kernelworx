"""Unit tests for the unit payment-method Lambda handlers (Show & Sell slice 2).

These call the op functions directly -- the #329 decorator lives on the
router, not here -- so errors arrive as AppError. They ride moto's in-memory
DynamoDB through the conftest ``dynamodb_table`` fixture and S3 through the
``s3_bucket`` fixture, which stack inside the same moto backend.
"""

import hashlib
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from src.domain import units as rules
from src.handlers import unit_payment_ops as ops
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-pay-1"
PM_ID = "PM#custom-1"
SUB = "pay-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
CREATED_AT = "2026-01-01T00:00:00+00:00"
BUCKET = "kernelworx-exports-ue1-dev"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"qr-image-bytes"
JPEG_BYTES = b"\xff\xd8\xff" + b"qr-image-bytes"
SHA = hashlib.sha256(PNG_BYTES).hexdigest()
JPEG_SHA = hashlib.sha256(JPEG_BYTES).hexdigest()
UPLOAD_KEY = rules.build_unit_qr_upload_key(UNIT, PM_ID, SHA, "png", "upload-uid")
ATTACH_KEY = rules.build_unit_qr_attachment_key(UNIT, PM_ID, SHA, "png", "attach-uid")
# The participant QR download's seller-campaign stack: a bare-id input
# exercises the CAMPAIGN# normalization, the guard points at this unit's row.
BARE_CAMPAIGN_ID = "pay-camp-1"
CAMPAIGN_ID = f"CAMPAIGN#{BARE_CAMPAIGN_ID}"
PROFILE_ID = "PROFILE#pay-p1"
FOREIGN_OWNER = "ACCOUNT#pay-other"
UC_ID = f"UC#{UNIT}#row-1"


def _expect_app_error(code: str, call: Any) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == code
    return raised.value


def _method_entry(*, qr_key: Optional[str] = None, version: int = 1, active: bool = True) -> Dict[str, Any]:
    """One stored custom payment-method entry (no QR unless asked)."""
    return {
        "paymentMethodId": PM_ID,
        "displayName": "Venmo",
        "isBuiltIn": False,
        "isActive": active,
        "hasQrCode": qr_key is not None,
        "qrCodeS3Key": qr_key,
        "pendingCleanupS3Keys": [],
        "version": version,
        "createdAt": CREATED_AT,
        "updatedAt": CREATED_AT,
    }


def _seed_unit(*, methods: Optional[List[Dict[str, Any]]] = None, version: int = 1) -> None:
    """Seed the caller's unit: METADATA plus their GRANT row."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": "METADATA",
            "adminCount": 2,
            "activeInviteCount": 0,
            "version": version,
            "paymentMethods": methods or [],
            "createdAt": CREATED_AT,
            "updatedAt": CREATED_AT,
        }
    )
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


def _stored_methods() -> List[Dict[str, Any]]:
    """The METADATA row's stored paymentMethods list."""
    item: Optional[Dict[str, Any]] = tables.units.get_item(Key={"pk": f"UNIT#{UNIT}", "sk": "METADATA"}).get("Item")
    assert item is not None
    methods: List[Dict[str, Any]] = item.get("paymentMethods", [])
    return methods


def _upload_args(*, sha: str = SHA, version: int = 1) -> Dict[str, Any]:
    """The confirm-op arguments for the staged UPLOAD_KEY object."""
    return {
        "unitId": UNIT,
        "paymentMethodId": PM_ID,
        "uploadS3Key": UPLOAD_KEY,
        "expectedSha256Hex": sha,
        "expectedUnitVersion": version,
        "idempotencyKey": "confirm-1",
    }


def _seed_seller_campaign_row() -> None:
    """Seed the seller campaign row behind the campaignId-index GSI."""
    tables.campaigns.put_item(Item={"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID, "campaignName": "Pay Camp"})


def _seed_owned_profile(*, owner: str = DB_CALLER) -> None:
    """Seed the profile row the participant query's READ access check rides."""
    tables.profiles.put_item(Item={"ownerAccountId": owner, "profileId": PROFILE_ID})


def _seed_unit_methods(methods: List[Dict[str, Any]]) -> None:
    """Seed the unit's METADATA row carrying the custom payment methods."""
    tables.units.put_item(Item={"pk": f"UNIT#{UNIT}", "sk": "METADATA", "version": 1, "paymentMethods": methods})


def _seed_join_guard(uc_id: Optional[str] = UC_ID) -> None:
    """Seed the campaign -> unit-campaign join guard; None seeds no guard row."""
    if uc_id is None:
        return
    tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "sk": "GUARD", "activeUnitCampaignId": uc_id})


class TestCleanText:
    """_clean_text: required, non-blank, trimmed."""

    def test_trims(self) -> None:
        assert ops._clean_text({"unitId": "  u1 "}, "unitId") == "u1"

    def test_blank(self) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._clean_text({"unitId": "   "}, "unitId"))
        assert "must not be blank" in error.message

    def test_missing(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._clean_text({}, "unitId"))


class TestExpectedUnitVersion:
    """_expected_unit_version: a true non-negative int, nothing else."""

    def test_valid(self) -> None:
        assert ops._expected_unit_version({"expectedUnitVersion": 3}) == 3

    @pytest.mark.parametrize("value", [True, None, -1, "3", 3.5])
    def test_rejected(self, value: Any) -> None:
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ops._expected_unit_version({"expectedUnitVersion": value})
        )
        assert "expectedUnitVersion" in error.message


class TestMethodView:
    """_method_view: the three QR arcs (none / wrong-section / valid attachment)."""

    def test_no_qr(self) -> None:
        view = ops._method_view(_method_entry(), UNIT)
        assert view["hasQrCode"] is False
        assert view["qrCodeUrl"] is None
        assert view["paymentMethodId"] == PM_ID
        assert view["version"] == 1

    def test_qr_key_from_wrong_section(self) -> None:
        view = ops._method_view(_method_entry(qr_key=UPLOAD_KEY), UNIT)
        assert view["hasQrCode"] is False
        assert view["qrCodeUrl"] is None

    def test_valid_attachment(self) -> None:
        view = ops._method_view(_method_entry(qr_key=ATTACH_KEY), UNIT)
        assert view["hasQrCode"] is True
        assert str(view["qrCodeUrl"]).startswith("https://")


class TestRefreshReplayQr:
    """_refresh_replay_qr: a replayed view re-mints its URL from current metadata."""

    def test_match_refreshes_url(self) -> None:
        replay: Dict[str, Any] = {"hasQrCode": True, "qrCodeUrl": "https://stale.example/x", "paymentMethodId": PM_ID}
        metadata: Dict[str, Any] = {"paymentMethods": [_method_entry(qr_key=ATTACH_KEY)]}
        refreshed = ops._refresh_replay_qr(replay, metadata, UNIT)
        assert refreshed["qrCodeUrl"] != "https://stale.example/x"

    def test_method_gone_returns_replay(self) -> None:
        replay: Dict[str, Any] = {"hasQrCode": True, "qrCodeUrl": "https://stale.example/x", "paymentMethodId": PM_ID}
        metadata: Dict[str, Any] = {"paymentMethods": [{"paymentMethodId": "PM#other"}]}
        assert ops._refresh_replay_qr(replay, metadata, UNIT) is replay

    def test_no_methods_returns_replay(self) -> None:
        replay: Dict[str, Any] = {"hasQrCode": True, "qrCodeUrl": None, "paymentMethodId": PM_ID}
        assert ops._refresh_replay_qr(replay, {}, UNIT) is replay


class TestRequireCustomMethod:
    """_require_custom_method: built-ins refused, customs copied, misses NOT_FOUND."""

    def test_builtin_refused(self) -> None:
        metadata: Dict[str, Any] = {"paymentMethods": [{"paymentMethodId": PM_ID, "isBuiltIn": True}]}
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._require_custom_method(metadata, PM_ID))
        assert "Built-in payment methods cannot be modified" in error.message

    def test_found_returns_copy(self) -> None:
        entry = _method_entry()
        other: Dict[str, Any] = {"paymentMethodId": "PM#other", "displayName": "Stripe", "isBuiltIn": False}
        metadata: Dict[str, Any] = {"paymentMethods": [other, entry]}
        found = ops._require_custom_method(metadata, PM_ID)
        assert found == entry
        assert found is not entry

    def test_missing(self) -> None:
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops._require_custom_method({"paymentMethods": []}, PM_ID)
        )
        assert error.message == "Payment method not found"


class TestReplaceMethod:
    """_replace_method: the target swaps, every other entry rides along."""

    def test_replaces_target_only(self) -> None:
        other: Dict[str, Any] = {"paymentMethodId": "PM#other", "displayName": "Stripe"}
        target = _method_entry()
        updated: Dict[str, Any] = {**target, "displayName": "PayPay"}
        result = ops._replace_method([target, other], PM_ID, updated)
        assert result[0]["displayName"] == "PayPay"
        assert result[1] == other


class TestDrainPendingCleanup:
    """_drain_pending_cleanup: best-effort deletes that never fail the write."""

    def test_empty_is_a_noop(self) -> None:
        client = MagicMock()
        ops._drain_pending_cleanup({"pendingCleanupS3Keys": []}, BUCKET, client)
        client.delete_object.assert_not_called()

    def test_deletes_each_key(self) -> None:
        client = MagicMock()
        ops._drain_pending_cleanup({"pendingCleanupS3Keys": ["k1", "k2"]}, BUCKET, client)
        assert client.delete_object.call_count == 2
        client.delete_object.assert_any_call(Bucket=BUCKET, Key="k1")

    def test_failure_is_swallowed(self) -> None:
        client = MagicMock()
        client.delete_object.side_effect = RuntimeError("boom")
        failed = ops._drain_pending_cleanup({"pendingCleanupS3Keys": ["k1"]}, BUCKET, client)
        assert failed == ["k1"]


class TestBestEffortDelete:
    """_best_effort_delete: the delete lands; a failure is logged, never raised."""

    def test_deletes(self) -> None:
        client = MagicMock()
        ops._best_effort_delete(client, BUCKET, "k1")
        client.delete_object.assert_called_once_with(Bucket=BUCKET, Key="k1")

    def test_failure_is_swallowed(self) -> None:
        client = MagicMock()
        client.delete_object.side_effect = RuntimeError("boom")
        ops._best_effort_delete(client, BUCKET, "k1")


class TestDownloadUpload:
    """_download_upload: success, missing-object mapping, and the bare re-raise."""

    def test_success(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        assert ops._download_upload(UPLOAD_KEY) == PNG_BYTES

    def test_missing_object(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._download_upload(UPLOAD_KEY))
        assert error.message == "Upload not found. Please upload the file first."

    def test_other_failure_reraises(self, dynamodb_table: Any, s3_bucket: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        def _broken_client() -> Any:
            raise ClientError({"Error": {"Code": "InternalError", "Message": "boom"}}, "GetObject")

        monkeypatch.setattr(ops, "get_s3_client", _broken_client)
        with pytest.raises(ClientError):
            ops._download_upload(UPLOAD_KEY)


class TestVerifyUpload:
    """_verify_upload: size, magic bytes, and digest gates."""

    def test_happy(self) -> None:
        assert ops._verify_upload(PNG_BYTES, UPLOAD_KEY, SHA) is None

    def test_oversize(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ops, "MAX_UNIT_QR_BYTES", 4)
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._verify_upload(PNG_BYTES, UPLOAD_KEY, SHA))
        assert "outside the allowed range" in error.message

    def test_empty(self) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._verify_upload(b"", UPLOAD_KEY, SHA))
        assert "outside the allowed range" in error.message

    def test_magic_mismatch(self) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._verify_upload(JPEG_BYTES, UPLOAD_KEY, JPEG_SHA))
        assert "does not match its format" in error.message

    def test_digest_mismatch(self) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._verify_upload(PNG_BYTES, UPLOAD_KEY, "0" * 64))
        assert "does not match the declared digest" in error.message


class TestUpsertUnitPaymentMethod:
    """upsert: create, update, replay, and the guards around the write."""

    def test_create_happy(self, dynamodb_table: Any) -> None:
        _seed_unit()
        view = ops.upsert_unit_payment_method(
            {
                "unitId": UNIT,
                "displayName": "Venmo",
                "isActive": True,
                "expectedUnitVersion": 1,
                "idempotencyKey": "k1",
            },
            SUB,
        )
        assert view["paymentMethodId"].startswith("PM#")
        assert view["displayName"] == "Venmo"
        assert view["hasQrCode"] is False
        assert view["qrCodeUrl"] is None
        methods = _stored_methods()
        assert len(methods) == 1
        assert methods[0]["displayName"] == "Venmo"
        item: Optional[Dict[str, Any]] = tables.units.get_item(Key={"pk": f"UNIT#{UNIT}", "sk": "METADATA"}).get("Item")
        assert item is not None
        assert item["version"] == 2

    def test_update_existing(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        view = ops.upsert_unit_payment_method(
            {
                "unitId": UNIT,
                "paymentMethodId": PM_ID,
                "displayName": "PayPay",
                "expectedUnitVersion": 1,
                "idempotencyKey": "k1",
            },
            SUB,
        )
        assert view["displayName"] == "PayPay"
        assert _stored_methods()[0]["version"] == 2

    def test_builtin_refused(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.upsert_unit_payment_method(
                {"unitId": UNIT, "paymentMethodId": "BUILTIN#CASH", "expectedUnitVersion": 1, "idempotencyKey": "k1"},
                SUB,
            ),
        )
        assert "Built-in payment methods cannot be modified" in error.message

    def test_update_missing_method(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.upsert_unit_payment_method(
                {"unitId": UNIT, "paymentMethodId": "PM#nope", "expectedUnitVersion": 1, "idempotencyKey": "k1"}, SUB
            ),
        )
        assert error.message == "Payment method not found"

    def test_non_string_id_creates(self, dynamodb_table: Any) -> None:
        _seed_unit()
        view = ops.upsert_unit_payment_method(
            {
                "unitId": UNIT,
                "paymentMethodId": 123,
                "displayName": "Venmo",
                "expectedUnitVersion": 1,
                "idempotencyKey": "k1",
            },
            SUB,
        )
        assert view["paymentMethodId"].startswith("PM#")

    def test_reserved_name(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.upsert_unit_payment_method(
                {"unitId": UNIT, "displayName": "Cash", "expectedUnitVersion": 1, "idempotencyKey": "k1"}, SUB
            ),
        )
        assert "reserved" in error.message

    def test_replay(self, dynamodb_table: Any) -> None:
        _seed_unit()
        args = {"unitId": UNIT, "displayName": "Venmo", "expectedUnitVersion": 1, "idempotencyKey": "k1"}
        first = ops.upsert_unit_payment_method(args, SUB)
        second = ops.upsert_unit_payment_method(args, SUB)
        assert second["paymentMethodId"] == first["paymentMethodId"]
        assert len(_stored_methods()) == 1

    def test_replay_conflict(self, dynamodb_table: Any) -> None:
        _seed_unit()
        ops.upsert_unit_payment_method(
            {"unitId": UNIT, "displayName": "Venmo", "expectedUnitVersion": 1, "idempotencyKey": "k1"}, SUB
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.upsert_unit_payment_method(
                {"unitId": UNIT, "displayName": "PayPay", "expectedUnitVersion": 1, "idempotencyKey": "k1"}, SUB
            ),
        )
        assert "different parameters" in error.message

    def test_version_conflict(self, dynamodb_table: Any) -> None:
        _seed_unit(version=5)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.upsert_unit_payment_method(
                {"unitId": UNIT, "displayName": "Venmo", "expectedUnitVersion": 1, "idempotencyKey": "k1"}, SUB
            ),
        )
        assert error.message == "Concurrent modification conflict"

    def test_not_admin(self, dynamodb_table: Any) -> None:
        tables.units.put_item(Item={"pk": f"UNIT#{UNIT}", "sk": "METADATA", "version": 1, "paymentMethods": []})
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.upsert_unit_payment_method(
                {"unitId": UNIT, "displayName": "Venmo", "expectedUnitVersion": 1, "idempotencyKey": "k1"}, SUB
            ),
        )
        assert error.message == "Unit not found"

    def test_missing_idempotency_key(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.upsert_unit_payment_method(
                {"unitId": UNIT, "displayName": "Venmo", "expectedUnitVersion": 1}, SUB
            ),
        )
        assert "Idempotency key" in error.message


class TestRequestUnitPaymentMethodQrUpload:
    """request: pre-signed POST credentials for one custom method's QR."""

    def test_happy(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        view = ops.request_unit_payment_method_qr_upload(
            {
                "unitId": UNIT,
                "paymentMethodId": PM_ID,
                "contentType": "image/png",
                "sha256Hex": SHA.upper(),
                "fileSizeBytes": 100,
                "idempotencyKey": "r1",
            },
            SUB,
        )
        assert str(view["uploadUrl"]).startswith("https://")
        assert isinstance(view["fields"], dict)
        assert view["fields"].get("Content-Type") == "image/png"
        assert view["s3Key"].startswith(f"payment-qr-codes/units/{UNIT}/{PM_ID}/uploads/")
        assert view["s3Key"].endswith(".png")
        assert view["paymentMethodId"] == PM_ID

    def test_builtin_refused(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[{"paymentMethodId": PM_ID, "isBuiltIn": True}])
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.request_unit_payment_method_qr_upload(
                {
                    "unitId": UNIT,
                    "paymentMethodId": PM_ID,
                    "contentType": "image/png",
                    "sha256Hex": SHA,
                    "fileSizeBytes": 100,
                    "idempotencyKey": "r1",
                },
                SUB,
            ),
        )
        assert "Built-in" in error.message

    def test_method_missing(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.request_unit_payment_method_qr_upload(
                {
                    "unitId": UNIT,
                    "paymentMethodId": PM_ID,
                    "contentType": "image/png",
                    "sha256Hex": SHA,
                    "fileSizeBytes": 100,
                    "idempotencyKey": "r1",
                },
                SUB,
            ),
        )
        assert error.message == "Payment method not found"

    @pytest.mark.parametrize(
        "overrides, expected",
        [
            ({"contentType": "application/pdf"}, "Unsupported QR content type"),
            ({"sha256Hex": "abc"}, "QR sha256"),
            ({"fileSizeBytes": 0}, "QR file size"),
            ({"contentType": "  "}, "must not be blank"),
        ],
    )
    def test_invalid_arguments(self, dynamodb_table: Any, overrides: Dict[str, Any], expected: str) -> None:
        _seed_unit(methods=[_method_entry()])
        args: Dict[str, Any] = {
            "unitId": UNIT,
            "paymentMethodId": PM_ID,
            "contentType": "image/png",
            "sha256Hex": SHA,
            "fileSizeBytes": 100,
            "idempotencyKey": "r1",
        }
        args.update(overrides)
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops.request_unit_payment_method_qr_upload(args, SUB))
        assert expected in error.message


class TestConfirmUnitPaymentMethodQrUpload:
    """confirm: verify the staged upload, point the method at its attachment copy."""

    def test_happy_first_upload(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        view = ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        assert view["hasQrCode"] is True
        assert str(view["qrCodeUrl"]).startswith("https://")
        methods = _stored_methods()
        stored: Dict[str, Any] = methods[0]
        assert str(stored["qrCodeS3Key"]).startswith(f"payment-qr-codes/units/{UNIT}/{PM_ID}/attachments/")
        assert stored["version"] == 2
        assert UPLOAD_KEY in stored["pendingCleanupS3Keys"]
        body = s3_bucket.get_object(Bucket=BUCKET, Key=str(stored["qrCodeS3Key"]))["Body"].read()
        assert body == PNG_BYTES

    def test_replaces_existing_qr(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry(qr_key=ATTACH_KEY)])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        view = ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        assert view["hasQrCode"] is True
        stored: Dict[str, Any] = _stored_methods()[0]
        assert str(stored["qrCodeS3Key"]) != ATTACH_KEY
        assert ATTACH_KEY in stored["pendingCleanupS3Keys"]
        assert UPLOAD_KEY in stored["pendingCleanupS3Keys"]

    def test_replay(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        second = ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        # The replay re-mints the presigned URL from current metadata (a cached URL can
        # expire), so it may differ from the first call's byte-for-byte; what must hold
        # is that it is a presigned URL for the stored attachment and the row is untouched.
        assert second["hasQrCode"] is True
        assert "attachments/" in str(second["qrCodeUrl"])
        assert _stored_methods()[0]["version"] == 2

    def test_replay_conflict(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.confirm_unit_payment_method_qr_upload(_upload_args(sha="0" * 64), SUB)
        )
        assert "different parameters" in error.message

    def test_foreign_upload_key_is_forbidden(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        # A units/-prefixed key bound to a DIFFERENT unit/method crosses the role's
        # authorization boundary, so it is refused as FORBIDDEN, not malformed input.
        args = {**_upload_args(), "uploadS3Key": "payment-qr-codes/units/other-unit/PM#x/uploads/x.png"}
        error = _expect_app_error(ErrorCode.FORBIDDEN, lambda: ops.confirm_unit_payment_method_qr_upload(args, SUB))
        assert error.message == "Upload S3 key does not belong to this unit payment method"

    def test_invalid_upload_key(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        # A key outside the payment-qr-codes/units/ prefix never reaches the role's scope.
        args = {**_upload_args(), "uploadS3Key": "payment-qr-codes/legacy/x.png"}
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops.confirm_unit_payment_method_qr_upload(args, SUB))
        assert "Invalid upload S3 key" in error.message

    def test_upload_missing(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        )
        assert error.message == "Upload not found. Please upload the file first."

    def test_digest_mismatch(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ops.confirm_unit_payment_method_qr_upload(_upload_args(sha="0" * 64), SUB)
        )
        assert "does not match the declared digest" in error.message

    def test_magic_mismatch(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=JPEG_BYTES)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        )
        assert "does not match its format" in error.message

    def test_version_conflict(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()], version=5)
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        )
        assert error.message == "Concurrent modification conflict"

    def test_builtin_refused(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[{"paymentMethodId": PM_ID, "isBuiltIn": True}])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        )
        assert "Built-in" in error.message

    def test_not_admin(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        tables.units.put_item(Item={"pk": f"UNIT#{UNIT}", "sk": "METADATA", "version": 1, "paymentMethods": []})
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.confirm_unit_payment_method_qr_upload(_upload_args(), SUB)
        )
        assert error.message == "Unit not found"

    def test_missing_idempotency_key(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        s3_bucket.put_object(Bucket=BUCKET, Key=UPLOAD_KEY, Body=PNG_BYTES)
        args = {k: v for k, v in _upload_args().items() if k != "idempotencyKey"}
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops.confirm_unit_payment_method_qr_upload(args, SUB))
        assert "Idempotency key" in error.message


class TestDeleteUnitPaymentMethodQrCode:
    """delete: clear the stored QR key and queue the object for cleanup."""

    def test_happy(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry(qr_key=ATTACH_KEY)])
        view = ops.delete_unit_payment_method_qr_code(
            {"unitId": UNIT, "paymentMethodId": PM_ID, "expectedUnitVersion": 1, "idempotencyKey": "d1"}, SUB
        )
        assert view["hasQrCode"] is False
        assert view["qrCodeUrl"] is None
        stored: Dict[str, Any] = _stored_methods()[0]
        assert stored["qrCodeS3Key"] is None
        assert ATTACH_KEY in stored["pendingCleanupS3Keys"]
        assert stored["version"] == 2

    def test_method_without_qr(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        view = ops.delete_unit_payment_method_qr_code(
            {"unitId": UNIT, "paymentMethodId": PM_ID, "expectedUnitVersion": 1, "idempotencyKey": "d1"}, SUB
        )
        assert view["hasQrCode"] is False
        assert _stored_methods()[0]["pendingCleanupS3Keys"] == []

    def test_replay(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry(qr_key=ATTACH_KEY)])
        args = {"unitId": UNIT, "paymentMethodId": PM_ID, "expectedUnitVersion": 1, "idempotencyKey": "d1"}
        first = ops.delete_unit_payment_method_qr_code(args, SUB)
        second = ops.delete_unit_payment_method_qr_code(args, SUB)
        assert second == first
        assert second["hasQrCode"] is False
        assert _stored_methods()[0]["version"] == 2

    def test_replay_conflict(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry(qr_key=ATTACH_KEY)])
        ops.delete_unit_payment_method_qr_code(
            {"unitId": UNIT, "paymentMethodId": PM_ID, "expectedUnitVersion": 1, "idempotencyKey": "d1"}, SUB
        )
        # Same scope (unit + method id), different fingerprint: the version arg moved.
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.delete_unit_payment_method_qr_code(
                {"unitId": UNIT, "paymentMethodId": PM_ID, "expectedUnitVersion": 2, "idempotencyKey": "d1"}, SUB
            ),
        )
        assert "different parameters" in error.message

    def test_version_conflict(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry(qr_key=ATTACH_KEY)], version=5)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.delete_unit_payment_method_qr_code(
                {"unitId": UNIT, "paymentMethodId": PM_ID, "expectedUnitVersion": 1, "idempotencyKey": "d1"}, SUB
            ),
        )
        assert error.message == "Concurrent modification conflict"

    def test_builtin_refused(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[{"paymentMethodId": PM_ID, "isBuiltIn": True}])
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.delete_unit_payment_method_qr_code(
                {"unitId": UNIT, "paymentMethodId": PM_ID, "expectedUnitVersion": 1, "idempotencyKey": "d1"}, SUB
            ),
        )
        assert "Built-in" in error.message

    def test_not_admin(self, dynamodb_table: Any) -> None:
        tables.units.put_item(Item={"pk": f"UNIT#{UNIT}", "sk": "METADATA", "version": 1, "paymentMethods": []})
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.delete_unit_payment_method_qr_code(
                {"unitId": UNIT, "paymentMethodId": PM_ID, "expectedUnitVersion": 1, "idempotencyKey": "d1"}, SUB
            ),
        )
        assert error.message == "Unit not found"

    def test_missing_idempotency_key(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry(qr_key=ATTACH_KEY)])
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.delete_unit_payment_method_qr_code(
                {"unitId": UNIT, "paymentMethodId": PM_ID, "expectedUnitVersion": 1}, SUB
            ),
        )
        assert "Idempotency key" in error.message


class TestUnitPaymentMethodQrDownloadUrl:
    """download-url: a pre-signed GET for a valid attachment, None otherwise."""

    def test_valid_attachment(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry(qr_key=ATTACH_KEY)])
        url = ops.unit_payment_method_qr_download_url({"unitId": UNIT, "paymentMethodId": PM_ID}, SUB)
        assert str(url).startswith("https://")

    def test_no_qr(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry()])
        assert ops.unit_payment_method_qr_download_url({"unitId": UNIT, "paymentMethodId": PM_ID}, SUB) is None

    def test_wrong_section_key(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_method_entry(qr_key=UPLOAD_KEY)])
        assert ops.unit_payment_method_qr_download_url({"unitId": UNIT, "paymentMethodId": PM_ID}, SUB) is None

    def test_method_missing(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.unit_payment_method_qr_download_url({"unitId": UNIT, "paymentMethodId": PM_ID}, SUB),
        )
        assert error.message == "Payment method not found"

    def test_not_admin(self, dynamodb_table: Any) -> None:
        tables.units.put_item(Item={"pk": f"UNIT#{UNIT}", "sk": "METADATA", "version": 1, "paymentMethods": []})
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.unit_payment_method_qr_download_url({"unitId": UNIT, "paymentMethodId": PM_ID}, SUB),
        )
        assert error.message == "Unit not found"

    def test_blank_unit_id(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.unit_payment_method_qr_download_url({"unitId": " ", "paymentMethodId": PM_ID}, SUB),
        )
        assert "must not be blank" in error.message


class TestParticipantPaymentMethodQrDownloadUrl:
    """The participant-scoped QR download: profile READ access, an active join, and an active method."""

    def _args(self, **overrides: Any) -> Dict[str, Any]:
        args: Dict[str, Any] = {"campaignId": BARE_CAMPAIGN_ID, "paymentMethodId": PM_ID}
        args.update(overrides)
        return args

    def test_active_method_with_qr_returns_presigned_url(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_unit_methods([_method_entry(qr_key=ATTACH_KEY)])
        _seed_join_guard()
        url = ops.participant_payment_method_qr_download_url(self._args(), SUB)
        assert str(url).startswith("https://")
        # The URL signs the immutable attachments/ copy, never the uploads/ staging key.
        assert "/attachments/" in str(url)
        assert "/uploads/" not in str(url)

    def test_inactive_method_never_yields_a_url(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_unit_methods([_method_entry(qr_key=ATTACH_KEY, active=False)])
        _seed_join_guard()
        assert ops.participant_payment_method_qr_download_url(self._args(), SUB) is None

    def test_method_without_qr_yields_none(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_unit_methods([_method_entry()])
        _seed_join_guard()
        assert ops.participant_payment_method_qr_download_url(self._args(), SUB) is None

    def test_wrong_section_key_yields_none(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_unit_methods([_method_entry(qr_key=UPLOAD_KEY)])
        _seed_join_guard()
        assert ops.participant_payment_method_qr_download_url(self._args(), SUB) is None

    def test_campaign_not_found(self, dynamodb_table: Any) -> None:
        _seed_owned_profile()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.participant_payment_method_qr_download_url(self._args(), SUB),
        )
        assert error.message == "Campaign not found"

    def test_non_owner_caller_denied(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile(owner=FOREIGN_OWNER)
        _seed_unit_methods([_method_entry(qr_key=ATTACH_KEY)])
        _seed_join_guard()
        error = _expect_app_error(
            ErrorCode.FORBIDDEN,
            lambda: ops.participant_payment_method_qr_download_url(self._args(), SUB),
        )
        assert error.message == "You do not have READ access to this profile"

    def test_unjoined_campaign_denied(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_unit_methods([_method_entry(qr_key=ATTACH_KEY)])
        _seed_join_guard(uc_id=None)  # no guard row at all
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.participant_payment_method_qr_download_url(self._args(), SUB),
        )
        assert error.message == "Campaign is not joined to a unit campaign"

    def test_guard_without_pointer_denied(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_unit_methods([_method_entry(qr_key=ATTACH_KEY)])
        _seed_join_guard(uc_id="")  # a guard row that carries no pointer
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.participant_payment_method_qr_download_url(self._args(), SUB),
        )
        assert error.message == "Campaign is not joined to a unit campaign"

    def test_malformed_uc_id_refused(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_unit_methods([_method_entry(qr_key=ATTACH_KEY)])
        _seed_join_guard(uc_id="garbage-pointer")
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.participant_payment_method_qr_download_url(self._args(), SUB),
        )
        assert error.message == "Invalid unit campaign id"

    def test_unit_metadata_missing(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_join_guard()  # the guard points at a unit whose METADATA row is missing
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.participant_payment_method_qr_download_url(self._args(), SUB),
        )
        assert error.message == "Unit not found"

    def test_method_not_found(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_unit_methods([])
        _seed_join_guard()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.participant_payment_method_qr_download_url(self._args(), SUB),
        )
        assert error.message == "Payment method not found"

    def test_blank_arguments_refused(self, dynamodb_table: Any) -> None:
        _seed_seller_campaign_row()
        _seed_owned_profile()
        _seed_unit_methods([_method_entry(qr_key=ATTACH_KEY)])
        _seed_join_guard()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.participant_payment_method_qr_download_url(self._args(campaignId=" "), SUB),
        )
        assert "must not be blank" in error.message
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.participant_payment_method_qr_download_url(self._args(paymentMethodId=" "), SUB),
        )
        assert "must not be blank" in error.message


class TestPaymentFieldHandlers:
    """The dispatch map the router merges: exactly the six payment fields."""

    def test_map_contents(self) -> None:
        assert set(ops.PAYMENT_FIELD_HANDLERS) == {
            "upsertUnitPaymentMethod",
            "requestUnitPaymentMethodQrUpload",
            "confirmUnitPaymentMethodQrUpload",
            "deleteUnitPaymentMethodQrCode",
            "unitPaymentMethodQrDownloadUrl",
            "participantPaymentMethodQrDownloadUrl",
        }
        assert ops.PAYMENT_FIELD_HANDLERS["upsertUnitPaymentMethod"] is ops.upsert_unit_payment_method
        assert ops.PAYMENT_FIELD_HANDLERS["unitPaymentMethodQrDownloadUrl"] is ops.unit_payment_method_qr_download_url
        assert (
            ops.PAYMENT_FIELD_HANDLERS["participantPaymentMethodQrDownloadUrl"]
            is ops.participant_payment_method_qr_download_url
        )
