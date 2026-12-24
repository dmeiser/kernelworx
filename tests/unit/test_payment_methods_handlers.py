import copy
import os
from typing import Any, Dict, Generator
from unittest.mock import ANY, MagicMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from src.handlers.payment_methods_handlers import (
    confirm_qr_upload,
    delete_qr_code,
    request_qr_upload,
)
from src.utils.errors import ErrorCode
from src.utils.payment_methods import create_payment_method
from tests.unit.table_schemas import create_all_tables

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"qr-image-bytes"
JPEG_BYTES = b"\xff\xd8\xff" + b"qr-image-bytes"
WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBP" + b"qr-image-bytes"


@pytest.fixture
def aws_credentials() -> None:
    os.environ["AWS_ACCESS_KEY_ID"] = "testing"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
    os.environ["AWS_SECURITY_TOKEN"] = "testing"
    os.environ["AWS_SESSION_TOKEN"] = "testing"
    os.environ["AWS_DEFAULT_REGION"] = "us-east-1"
    os.environ["ACCOUNTS_TABLE_NAME"] = "kernelworx-accounts-ue1-dev"
    os.environ["EXPORTS_BUCKET"] = "test-exports-bucket"


@pytest.fixture
def dynamodb_tables(aws_credentials: None) -> Generator[Dict[str, Any], None, None]:
    with mock_aws():
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        tables = create_all_tables(dynamodb)
        yield tables


@pytest.fixture
def s3_bucket(aws_credentials: None) -> Generator[Any, None, None]:
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3.create_bucket(Bucket=bucket_name)
        yield s3


@pytest.fixture
def sample_account_id() -> str:
    return "acc-123-456"


@pytest.fixture
def sample_account(dynamodb_tables: Dict[str, Any], sample_account_id: str) -> Dict[str, Any]:
    account_id_key = f"ACCOUNT#{sample_account_id}"
    account = {
        "accountId": account_id_key,
        "email": "test@example.com",
        "givenName": "Test",
        "familyName": "User",
        "createdAt": "2026-01-01T00:00:00Z",
        "updatedAt": "2026-01-01T00:00:00Z",
    }

    tables_dict = dynamodb_tables
    accounts_table = tables_dict["accounts"]
    accounts_table.put_item(Item=account)

    return account


class TestRequestQRUpload:
    def test_request_upload_success(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        create_payment_method(sample_account_id, "Venmo")

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo"},
        }

        result = request_qr_upload(event, None)

        assert "uploadUrl" in result
        assert "fields" in result
        assert "s3Key" in result
        assert result["s3Key"].startswith(f"payment-qr-codes/{sample_account_id}/")
        assert result["s3Key"].endswith(".png")
        key_parts = result["s3Key"].split("/")
        filename = key_parts[2]
        assert len(filename.replace(".png", "")) == 32
        assert isinstance(result["fields"], dict)

    def test_request_upload_reserved_name(self, dynamodb_tables: Dict[str, Any], sample_account_id: str) -> None:
        event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": "Cash"}}

        result = request_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert "reserved" in result["message"].lower()

    def test_request_upload_nonexistent_method(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": "Zelle"}}

        result = request_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND
        assert "not found" in result["message"].lower()

    def test_request_upload_unauthenticated(self) -> None:
        event = {"identity": {}, "arguments": {"paymentMethodName": "Venmo"}}

        result = request_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED

    def test_request_upload_empty_name(self, sample_account_id: str) -> None:
        event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": ""}}

        result = request_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT


class TestConfirmQRUpload:
    def test_confirm_upload_success(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        create_payment_method(sample_account_id, "Venmo")

        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)

        assert result["name"] == "Venmo"
        assert result["qrCodeUrl"] is not None
        assert result["qrCodeUrl"] == s3_key

    def test_confirm_upload_deletes_replaced_qr_object(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        old_s3_key = f"payment-qr-codes/{sample_account_id}/{'a' * 32}.png"
        new_s3_key = f"payment-qr-codes/{sample_account_id}/{'b' * 32}.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=old_s3_key, Body=PNG_BYTES)
        s3_bucket.put_object(Bucket=bucket_name, Key=new_s3_key, Body=PNG_BYTES)

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = old_s3_key
        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": new_s3_key},
        }

        result = confirm_qr_upload(event, None)

        assert result["qrCodeUrl"] is not None
        s3_bucket.head_object(Bucket=bucket_name, Key=new_s3_key)
        with pytest.raises(ClientError) as exc_info:
            s3_bucket.head_object(Bucket=bucket_name, Key=old_s3_key)
        assert exc_info.value.response["Error"]["Code"] == "404"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        venmo = next(m for m in methods if m["name"] == "Venmo")
        assert venmo["qrCodeUrl"] == new_s3_key

    def test_confirm_upload_old_delete_failure_surfaces_error(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        old_s3_key = f"payment-qr-codes/{sample_account_id}/{'a' * 32}.png"
        new_s3_key = f"payment-qr-codes/{sample_account_id}/{'b' * 32}.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=old_s3_key, Body=PNG_BYTES)
        s3_bucket.put_object(Bucket=bucket_name, Key=new_s3_key, Body=PNG_BYTES)

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = old_s3_key
        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": new_s3_key},
        }

        with patch("src.utils.payment_methods.delete_qr_by_key", side_effect=Exception("S3 delete failed")):
            result = confirm_qr_upload(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        venmo = next(m for m in methods if m["name"] == "Venmo")
        assert venmo["qrCodeUrl"] == old_s3_key
        s3_bucket.head_object(Bucket=bucket_name, Key=old_s3_key)

    def test_confirm_upload_put_failure_after_old_deleted(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        old_s3_key = f"payment-qr-codes/{sample_account_id}/{'a' * 32}.png"
        new_s3_key = f"payment-qr-codes/{sample_account_id}/{'b' * 32}.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=old_s3_key, Body=PNG_BYTES)
        s3_bucket.put_object(Bucket=bucket_name, Key=new_s3_key, Body=PNG_BYTES)

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = old_s3_key
        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": new_s3_key},
        }

        with patch(
            "src.handlers.payment_methods_handlers._update_payment_method_qr_url",
            side_effect=Exception("DynamoDB unavailable"),
        ):
            result = confirm_qr_upload(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
            assert "re-upload" in result["message"].lower()

        with pytest.raises(ClientError):
            s3_bucket.head_object(Bucket=bucket_name, Key=old_s3_key)
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        venmo = next(m for m in methods if m["name"] == "Venmo")
        assert venmo["qrCodeUrl"] == old_s3_key

    def test_confirm_upload_account_removed_between_reads(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import override_table

        create_payment_method(sample_account_id, "Venmo")
        s3_key = f"payment-qr-codes/{sample_account_id}/{'b' * 32}.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        mock_table = MagicMock()
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        account_id_key = f"ACCOUNT#{sample_account_id}"
        mock_table.get_item.side_effect = [
            accounts_table.get_item(Key={"accountId": account_id_key}),
            {},
        ]

        override_table("accounts", mock_table)
        try:
            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
            }

            result = confirm_qr_upload(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.NOT_FOUND
        finally:
            override_table("accounts", None)

    def test_confirm_upload_method_removed_between_reads(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import override_table

        create_payment_method(sample_account_id, "Venmo")
        create_payment_method(sample_account_id, "PayPal")
        s3_key = f"payment-qr-codes/{sample_account_id}/{'b' * 32}.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        mock_table = MagicMock()
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        account_id_key = f"ACCOUNT#{sample_account_id}"
        first_read = accounts_table.get_item(Key={"accountId": account_id_key})
        second_item = copy.deepcopy(first_read["Item"])
        second_item["preferences"]["paymentMethods"] = [
            m for m in second_item["preferences"]["paymentMethods"] if m["name"] == "PayPal"
        ]
        mock_table.get_item.side_effect = [first_read, {"Item": second_item}]

        override_table("accounts", mock_table)
        try:
            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
            }

            result = confirm_qr_upload(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.NOT_FOUND
        finally:
            override_table("accounts", None)

    def test_confirm_upload_replacement_deletes_old_before_put(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from unittest.mock import call

        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        old_s3_key = f"payment-qr-codes/{sample_account_id}/{'a' * 32}.png"
        new_s3_key = f"payment-qr-codes/{sample_account_id}/{'b' * 32}.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=old_s3_key, Body=PNG_BYTES)
        s3_bucket.put_object(Bucket=bucket_name, Key=new_s3_key, Body=PNG_BYTES)

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = old_s3_key
        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": new_s3_key},
        }

        with (
            patch("src.handlers.payment_methods_handlers._delete_qr_if_exists") as mock_delete,
            patch("src.handlers.payment_methods_handlers._update_payment_method_qr_url") as mock_update,
        ):
            manager = MagicMock()
            manager.attach_mock(mock_delete, "delete_old")
            manager.attach_mock(mock_update, "put_new")

            result = confirm_qr_upload(event, None)

            assert result["qrCodeUrl"] == new_s3_key
            assert manager.mock_calls == [
                call.delete_old(ANY, sample_account_id, "Venmo", {"qrCodeUrl": old_s3_key}, raise_on_error=True),
                call.put_new(sample_account_id, "Venmo", new_s3_key),
            ]

    def test_confirm_upload_same_key_keeps_object(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        s3_key = f"payment-qr-codes/{sample_account_id}/{'c' * 32}.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = s3_key
        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)

        assert result["qrCodeUrl"] is not None
        s3_bucket.head_object(Bucket=bucket_name, Key=s3_key)

    def test_confirm_upload_nonexistent_s3_object(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        create_payment_method(sample_account_id, "Venmo")

        s3_key = f"payment-qr-codes/{sample_account_id}/nonexistent.png"
        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND
        assert "upload not found" in result["message"].lower()

    @pytest.mark.parametrize("error_code", ["404", "NoSuchKey", "NotFound"])
    def test_confirm_upload_missing_s3_error_codes_return_not_found(
        self,
        dynamodb_tables: Dict[str, Any],
        sample_account: Dict[str, Any],
        sample_account_id: str,
        error_code: str,
    ) -> None:
        create_payment_method(sample_account_id, "Venmo")
        s3_key = f"payment-qr-codes/{sample_account_id}/missing.png"
        mock_s3 = MagicMock()
        mock_s3.head_object.side_effect = ClientError(
            {"Error": {"Code": error_code, "Message": "Not found"}},
            "HeadObject",
        )

        with patch("src.utils.qr_objects.get_s3_client", return_value=mock_s3):
            result = confirm_qr_upload(
                {
                    "identity": {"sub": sample_account_id},
                    "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
                },
                None,
            )

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND
        assert "upload not found" in result["message"].lower()

    def test_confirm_upload_rejects_non_image_bytes_and_purges_object(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(
            Bucket=bucket_name,
            Key=s3_key,
            Body=b"<html><script>alert(1)</script></html>",
            ContentType="image/png",
        )

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert "not a valid image" in result["message"]
        assert s3_bucket.list_objects_v2(Bucket=bucket_name, Prefix="payment-qr-codes/").get("KeyCount", 0) == 0
        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        assert all(m.get("qrCodeUrl") is None for m in methods if m["name"] == "Venmo")

    def test_confirm_upload_rejects_empty_object(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        s3_key = f"payment-qr-codes/{sample_account_id}/empty.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=b"")

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }
        create_payment_method(sample_account_id, "Venmo")

        result = confirm_qr_upload(event, None)

        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert "not a valid image" in result["message"]
        assert s3_bucket.list_objects_v2(Bucket=bucket_name, Prefix="payment-qr-codes/").get("KeyCount", 0) == 0

    def test_confirm_upload_accepts_permitted_image_formats(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        create_payment_method(sample_account_id, "Venmo")
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")

        for extension, body in ((".jpg", JPEG_BYTES), (".webp", WEBP_BYTES)):
            s3_key = f"payment-qr-codes/{sample_account_id}/{extension.lstrip('.')}-qr{extension}"
            s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=body)
            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
            }

            result = confirm_qr_upload(event, None)

            assert result["qrCodeUrl"] == s3_key

    def test_confirm_upload_rejects_body_mismatching_key_format(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        create_payment_method(sample_account_id, "Venmo")
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_key = f"payment-qr-codes/{sample_account_id}/mismatch.png"
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=JPEG_BYTES)

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)

        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert s3_bucket.list_objects_v2(Bucket=bucket_name, Prefix="payment-qr-codes/").get("KeyCount", 0) == 0

    def test_confirm_upload_rejects_truncated_webp(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        create_payment_method(sample_account_id, "Venmo")
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_key = f"payment-qr-codes/{sample_account_id}/truncated.webp"
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=b"RIFF\x24\x00\x00\x00")

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)

        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert s3_bucket.list_objects_v2(Bucket=bucket_name, Prefix="payment-qr-codes/").get("KeyCount", 0) == 0

    def test_confirm_upload_nonexistent_method(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        s3_key = f"payment-qr-codes/{sample_account_id}/zelle.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Zelle", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND
        assert "not found" in result["message"].lower()

    def test_confirm_upload_account_not_exists(self, dynamodb_tables: Dict[str, Any], s3_bucket: Any) -> None:
        from src.handlers.payment_methods_handlers import confirm_qr_upload

        fake_account_id = "nonexistent-account"
        s3_key = f"payment-qr-codes/{fake_account_id}/venmo.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        event = {
            "identity": {"sub": fake_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND
        assert "not found" in result["message"].lower()

    def test_confirm_upload_unauthenticated(self) -> None:
        event = {
            "identity": {},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": "payment-qr-codes/acc/venmo.png"},
        }

        result = confirm_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED

    def test_confirm_upload_empty_parameters(self, sample_account_id: str) -> None:
        event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": "", "s3Key": ""}}

        result = confirm_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT

    def test_confirm_upload_wrong_account_s3_key(self, sample_account_id: str) -> None:
        other_account_id = "other-user-12345"
        s3_key = f"payment-qr-codes/{other_account_id}/venmo.png"

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.FORBIDDEN
        assert "access denied" in result["message"].lower()

    def test_confirm_upload_malformed_s3_key(self, sample_account_id: str) -> None:
        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": "malformed/key.png"},
        }

        result = confirm_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.FORBIDDEN

    def test_confirm_upload_detects_concurrent_modification(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import override_table

        create_payment_method(sample_account_id, "Venmo")
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        mock_table = MagicMock()
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        mock_table.get_item.return_value = accounts_table.get_item(Key={"accountId": f"ACCOUNT#{sample_account_id}"})
        mock_table.update_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException", "Message": "The conditional request failed"}},
            "UpdateItem",
        )

        override_table("accounts", mock_table)
        try:
            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
            }

            result = confirm_qr_upload(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INVALID_INPUT
            assert "modified by another request" in result["message"]
        finally:
            override_table("accounts", None)


class TestDeleteQRCode:
    def test_delete_qr_success(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code

        create_payment_method(sample_account_id, "Venmo")

        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        from src.utils.dynamodb import tables

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = s3_key

        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": "Venmo"}}

        result = delete_qr_code(event, None)

        assert result is True

        with pytest.raises(ClientError):
            s3_bucket.head_object(Bucket=bucket_name, Key=s3_key)

    def test_delete_qr_no_qr_exists(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code

        create_payment_method(sample_account_id, "Venmo")

        event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": "Venmo"}}

        result = delete_qr_code(event, None)
        assert result is True

    def test_delete_qr_reserved_name(self, sample_account_id: str) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code

        event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": "Cash"}}

        result = delete_qr_code(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert "reserved" in result["message"].lower()

    def test_delete_qr_nonexistent_method(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code

        event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": "Zelle"}}

        result = delete_qr_code(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND
        assert "not found" in result["message"].lower()

    def test_delete_qr_account_not_exists(self, dynamodb_tables: Dict[str, Any]) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code

        fake_account_id = "nonexistent-account"
        event = {"identity": {"sub": fake_account_id}, "arguments": {"paymentMethodName": "Venmo"}}

        result = delete_qr_code(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND
        assert "not found" in result["message"].lower()

    def test_delete_qr_unauthenticated(self) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code

        event = {"identity": {}, "arguments": {"paymentMethodName": "Venmo"}}

        result = delete_qr_code(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED

    def test_delete_qr_empty_name(self, sample_account_id: str) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code

        event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": ""}}

        result = delete_qr_code(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT

    def test_delete_qr_purge_s3_only_skips_preferences_write(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        preferences = response["Item"]["preferences"]
        for m in preferences["paymentMethods"]:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = s3_key
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo"},
            "purgeS3Only": True,
        }

        result = delete_qr_code(event, None)

        assert result is True

        with pytest.raises(ClientError):
            s3_bucket.head_object(Bucket=bucket_name, Key=s3_key)

        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        venmo = next(m for m in methods if m["name"] == "Venmo")
        assert venmo["qrCodeUrl"] == s3_key

    def test_delete_qr_detects_concurrent_modification(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code
        from src.utils.dynamodb import override_table

        create_payment_method(sample_account_id, "Venmo")

        mock_table = MagicMock()
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        mock_table.get_item.return_value = accounts_table.get_item(Key={"accountId": f"ACCOUNT#{sample_account_id}"})
        mock_table.update_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException", "Message": "The conditional request failed"}},
            "UpdateItem",
        )

        override_table("accounts", mock_table)
        try:
            event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": "Venmo"}}

            result = delete_qr_code(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INVALID_INPUT
            assert "modified by another request" in result["message"]
        finally:
            override_table("accounts", None)


class TestExceptionHandling:
    def test_request_qr_upload_generic_exception(self, sample_account_id: str) -> None:
        with patch("boto3.client") as mock_client:
            mock_s3 = MagicMock()
            mock_s3.generate_presigned_post.side_effect = Exception("Unexpected S3 error")
            mock_client.return_value = mock_s3

            with patch("src.handlers.payment_methods_handlers.get_payment_methods", return_value=[{"name": "Venmo"}]):
                event = {"identity": {"sub": sample_account_id}, "arguments": {"paymentMethodName": "Venmo"}}

                result = request_qr_upload(event, None)
                assert result["__isError"] is True
                assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

    def test_confirm_qr_upload_generic_exception(self, sample_account_id: str) -> None:
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"

        with patch("boto3.client") as mock_client:
            mock_s3 = MagicMock()
            mock_s3.head_object.side_effect = Exception("Unexpected S3 error")
            mock_client.return_value = mock_s3

            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
            }

            result = confirm_qr_upload(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

    def test_confirm_qr_upload_s3_client_error_non_404(self, sample_account_id: str) -> None:
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"

        with patch("boto3.client") as mock_client:
            mock_s3 = MagicMock()
            error_response = {"Error": {"Code": "InternalError", "Message": "Internal S3 error"}}
            mock_s3.head_object.side_effect = ClientError(error_response, "HeadObject")
            mock_client.return_value = mock_s3

            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
            }

            result = confirm_qr_upload(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

    @pytest.mark.parametrize(
        "head_code,listing,expected",
        [
            ("403", "DENIED", ErrorCode.FORBIDDEN),
            ("403", "MATCH", ErrorCode.FORBIDDEN),
            ("403", None, ErrorCode.NOT_FOUND),
            ("AccessDenied", None, ErrorCode.NOT_FOUND),
        ],
    )
    def test_confirm_qr_upload_denied_head_uses_refused_read_probe(
        self, sample_account_id: str, head_code: str, listing: str | None, expected: ErrorCode
    ) -> None:
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        mock_s3 = MagicMock()
        mock_s3.head_object.side_effect = ClientError(
            {"Error": {"Code": head_code, "Message": "Forbidden"}},
            "HeadObject",
        )
        if listing == "DENIED":
            mock_s3.list_objects_v2.side_effect = ClientError(
                {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}},
                "ListObjectsV2",
            )
        elif listing == "MATCH":
            mock_s3.list_objects_v2.return_value = {"Contents": [{"Key": s3_key}]}
        else:
            mock_s3.list_objects_v2.return_value = {}

        with patch("src.utils.qr_objects.get_s3_client", return_value=mock_s3):
            result = confirm_qr_upload(
                {
                    "identity": {"sub": sample_account_id},
                    "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
                },
                None,
            )

        assert result["__isError"] is True
        assert result["errorCode"] == expected
        mock_s3.list_objects_v2.assert_called_once_with(Bucket="test-exports-bucket", Prefix=s3_key, MaxKeys=1)

    def test_delete_qr_account_deleted_after_s3_delete(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = s3_key

        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        with patch("src.utils.payment_methods.delete_qr_by_key") as mock_delete:
            mock_delete.side_effect = lambda *args: tables.accounts.delete_item(Key={"accountId": account_id_key})

            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo"},
            }

            result = delete_qr_code(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.NOT_FOUND
            assert "not found" in result["message"]

    def test_confirm_upload_method_not_found_in_loop(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        create_payment_method(sample_account_id, "PayPal")

        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=PNG_BYTES)

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo", "s3Key": s3_key},
        }

        result = confirm_qr_upload(event, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND
        assert "not found" in result["message"]

    def test_delete_qr_clears_qr_and_keeps_other_methods(
        self, dynamodb_tables: Dict[str, Any], s3_bucket: Any, sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.handlers.payment_methods_handlers import delete_qr_code
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "PayPal")
        create_payment_method(sample_account_id, "Venmo")

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        paypal_key = f"payment-qr-codes/{sample_account_id}/paypal.png"
        venmo_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = venmo_key
            else:
                m["qrCodeUrl"] = paypal_key

        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        bucket_name = os.environ.get("EXPORTS_BUCKET", "test-exports-bucket")
        s3_bucket.put_object(Bucket=bucket_name, Key=venmo_key, Body=PNG_BYTES)
        s3_bucket.put_object(Bucket=bucket_name, Key=paypal_key, Body=b"fake-qr-data")

        event = {
            "identity": {"sub": sample_account_id},
            "arguments": {"paymentMethodName": "Venmo"},
        }

        result = delete_qr_code(event, None)
        assert result is True

        with pytest.raises(ClientError):
            s3_bucket.head_object(Bucket=bucket_name, Key=venmo_key)
        s3_bucket.head_object(Bucket=bucket_name, Key=paypal_key)

        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        venmo = next(m for m in methods if m["name"] == "Venmo")
        paypal = next(m for m in methods if m["name"] == "PayPal")
        assert venmo.get("qrCodeUrl") is None
        assert paypal.get("qrCodeUrl") == paypal_key

    def test_delete_qr_s3_delete_failure_surfaces_error(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from unittest.mock import patch

        from src.handlers.payment_methods_handlers import delete_qr_code
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = s3_key

        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        with patch("src.utils.payment_methods.delete_qr_by_key", side_effect=Exception("S3 error")):
            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo"},
            }
            result = delete_qr_code(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        venmo = next(m for m in methods if m["name"] == "Venmo")
        assert venmo.get("qrCodeUrl") == s3_key

    def test_delete_qr_legacy_http_url(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from unittest.mock import patch

        from src.handlers.payment_methods_handlers import delete_qr_code
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = "https://dev.kernelworx.app/payment-qr-codes/acc-123/venmo.png"

        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        with patch("src.utils.payment_methods.delete_qr_from_s3") as mock_delete:
            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo"},
            }
            result = delete_qr_code(event, None)
            assert result is True
            mock_delete.assert_called_once_with(sample_account_id, "Venmo")

    def test_delete_qr_legacy_s3_failure_surfaces_error(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from unittest.mock import patch

        from src.handlers.payment_methods_handlers import delete_qr_code
        from src.utils.dynamodb import tables

        create_payment_method(sample_account_id, "Venmo")

        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        for m in methods:
            if m["name"] == "Venmo":
                m["qrCodeUrl"] = "https://dev.kernelworx.app/payment-qr-codes/acc-123/venmo.png"

        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        with patch("src.utils.payment_methods.delete_qr_from_s3", side_effect=Exception("S3 delete failed")):
            event = {
                "identity": {"sub": sample_account_id},
                "arguments": {"paymentMethodName": "Venmo"},
            }
            result = delete_qr_code(event, None)
            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

        response = tables.accounts.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        venmo = next(m for m in methods if m["name"] == "Venmo")
        assert venmo.get("qrCodeUrl") == "https://dev.kernelworx.app/payment-qr-codes/acc-123/venmo.png"
