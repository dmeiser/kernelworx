import os
from typing import Any, Dict, Generator
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from src.utils import payment_methods
from src.utils.errors import AppError, ErrorCode
from tests.unit.table_schemas import create_all_tables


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


class TestSlugify:
    def test_slugify_basic(self) -> None:
        assert payment_methods.slugify("Venmo") == "venmo"
        assert payment_methods.slugify("PayPal") == "paypal"

    def test_slugify_with_spaces(self) -> None:
        assert payment_methods.slugify("Venmo - Tom") == "venmo-tom"
        assert payment_methods.slugify("Apple Pay") == "apple-pay"

    def test_slugify_with_underscores(self) -> None:
        assert payment_methods.slugify("some_method") == "some-method"

    def test_slugify_with_special_chars(self) -> None:
        assert payment_methods.slugify("Venmo@Tom!") == "venmotom"
        assert payment_methods.slugify("Cash (USD)") == "cash-usd"

    def test_slugify_with_multiple_spaces(self) -> None:
        assert payment_methods.slugify("Multiple   Spaces") == "multiple-spaces"

    def test_slugify_with_leading_trailing_hyphens(self) -> None:
        assert payment_methods.slugify("---test---") == "test"
        assert payment_methods.slugify("  -test-  ") == "test"

    def test_slugify_empty(self) -> None:
        assert payment_methods.slugify("") == ""
        assert payment_methods.slugify("   ") == ""


class TestValidateQRS3Key:
    def test_valid_key_matches_account(self) -> None:
        account_id = "test-account-123"
        s3_key = f"payment-qr-codes/{account_id}/venmo.png"
        assert payment_methods.validate_qr_s3_key(s3_key, account_id) is True

    def test_valid_key_with_extension_jpg(self) -> None:
        account_id = "test-account-123"
        s3_key = f"payment-qr-codes/{account_id}/venmo.jpg"
        assert payment_methods.validate_qr_s3_key(s3_key, account_id) is True

    def test_valid_key_with_extension_webp(self) -> None:
        account_id = "test-account-123"
        s3_key = f"payment-qr-codes/{account_id}/venmo.webp"
        assert payment_methods.validate_qr_s3_key(s3_key, account_id) is True

    def test_invalid_wrong_account(self) -> None:
        account_id = "my-account"
        other_account_id = "other-account"
        s3_key = f"payment-qr-codes/{other_account_id}/venmo.png"
        assert payment_methods.validate_qr_s3_key(s3_key, account_id) is False

    def test_invalid_wrong_prefix(self) -> None:
        account_id = "test-account-123"
        s3_key = f"wrong-prefix/{account_id}/venmo.png"
        assert payment_methods.validate_qr_s3_key(s3_key, account_id) is False

    def test_invalid_malformed_key(self) -> None:
        account_id = "test-account-123"
        assert payment_methods.validate_qr_s3_key("malformed/key", account_id) is False
        assert payment_methods.validate_qr_s3_key("", account_id) is False
        assert payment_methods.validate_qr_s3_key("no-slashes.png", account_id) is False
        assert payment_methods.validate_qr_s3_key(f"payment-qr-codes/{account_id}", account_id) is False

    def test_invalid_extension(self) -> None:
        account_id = "test-account-123"
        assert payment_methods.validate_qr_s3_key(f"payment-qr-codes/{account_id}/venmo.gif", account_id) is False
        assert payment_methods.validate_qr_s3_key(f"payment-qr-codes/{account_id}/venmo.txt", account_id) is False

    def test_invalid_path_traversal_attempt(self) -> None:
        account_id = "test-account-123"
        s3_key = f"payment-qr-codes/{account_id}/../other-account/venmo.png"
        assert payment_methods.validate_qr_s3_key(s3_key, account_id) is False


class TestGetQRCodeS3Key:
    def test_builds_slug_shaped_key(self) -> None:
        assert payment_methods.get_qr_code_s3_key("acct-1", "Venmo") == "payment-qr-codes/acct-1/venmo.png"

    def test_slugifies_multiword_names(self) -> None:
        assert payment_methods.get_qr_code_s3_key("acct-1", "Venmo - Tom") == "payment-qr-codes/acct-1/venmo-tom.png"

    def test_custom_extension(self) -> None:
        assert payment_methods.get_qr_code_s3_key("acct-1", "Venmo", "jpg") == "payment-qr-codes/acct-1/venmo.jpg"

    def test_read_path_locates_pre_migration_slug_keyed_object(self, s3_bucket: Any, sample_account_id: str) -> None:
        bucket_name = os.environ.get("EXPORTS_BUCKET")
        slug_key = payment_methods.get_qr_code_s3_key(sample_account_id, "Venmo - Tom")
        s3_bucket.put_object(Bucket=bucket_name, Key=slug_key, Body=b"fake-qr")

        url = payment_methods.generate_presigned_get_url(sample_account_id, "Venmo - Tom")

        assert url is not None
        assert "venmo-tom.png" in url


class TestGenerateQRCodeS3Key:
    def test_generates_uuid_based_key(self) -> None:
        account_id = "test-account-123"
        key = payment_methods.generate_qr_code_s3_key(account_id)

        assert key.startswith(f"payment-qr-codes/{account_id}/")
        assert key.endswith(".png")

        filename = key.split("/")[-1]
        uuid_part = filename.replace(".png", "")
        assert len(uuid_part) == 32
        int(uuid_part, 16)

    def test_generates_unique_keys(self) -> None:
        account_id = "test-account-123"
        keys = [payment_methods.generate_qr_code_s3_key(account_id) for _ in range(10)]
        assert len(set(keys)) == 10

    def test_supports_different_extensions(self) -> None:
        account_id = "test-account-123"

        png_key = payment_methods.generate_qr_code_s3_key(account_id, "png")
        assert png_key.endswith(".png")

        jpg_key = payment_methods.generate_qr_code_s3_key(account_id, "jpg")
        assert jpg_key.endswith(".jpg")

        webp_key = payment_methods.generate_qr_code_s3_key(account_id, "webp")
        assert webp_key.endswith(".webp")


class TestIsReservedName:
    def test_reserved_cash(self) -> None:
        assert payment_methods.is_reserved_name("Cash") is True
        assert payment_methods.is_reserved_name("cash") is True
        assert payment_methods.is_reserved_name("CASH") is True

    def test_reserved_check(self) -> None:
        assert payment_methods.is_reserved_name("Check") is True
        assert payment_methods.is_reserved_name("check") is True
        assert payment_methods.is_reserved_name("CHECK") is True

    def test_not_reserved(self) -> None:
        assert payment_methods.is_reserved_name("Venmo") is False
        assert payment_methods.is_reserved_name("PayPal") is False
        assert payment_methods.is_reserved_name("") is False


class TestValidateNameUnique:
    def test_unique_name_no_existing(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.validate_name_unique(sample_account_id, "Venmo")

    def test_unique_name_with_different_existing(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        accounts_table.put_item(
            Item={
                "accountId": f"ACCOUNT#{sample_account_id}",
                "preferences": {"paymentMethods": [{"name": "PayPal", "qrCodeUrl": None}]},
            }
        )

        payment_methods.validate_name_unique(sample_account_id, "Venmo")

    def test_duplicate_name_case_insensitive(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        accounts_table.put_item(
            Item={
                "accountId": f"ACCOUNT#{sample_account_id}",
                "preferences": {"paymentMethods": [{"name": "Venmo", "qrCodeUrl": None}]},
            }
        )

        with pytest.raises(AppError) as exc_info:
            payment_methods.validate_name_unique(sample_account_id, "Venmo")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "already exists" in str(exc_info.value.message)

        with pytest.raises(AppError) as exc_info:
            payment_methods.validate_name_unique(sample_account_id, "venmo")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

    def test_exclude_current_on_update(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        accounts_table.put_item(
            Item={
                "accountId": f"ACCOUNT#{sample_account_id}",
                "preferences": {"paymentMethods": [{"name": "Venmo", "qrCodeUrl": None}]},
            }
        )

        payment_methods.validate_name_unique(sample_account_id, "venmo", exclude_current="Venmo")


class TestGetPaymentMethods:
    def test_get_no_methods(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        methods = payment_methods.get_payment_methods(sample_account_id)
        assert methods == []

    def test_get_existing_methods(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        accounts_table.put_item(
            Item={
                "accountId": f"ACCOUNT#{sample_account_id}",
                "preferences": {
                    "paymentMethods": [
                        {"name": "Venmo", "qrCodeUrl": None},
                        {"name": "PayPal", "qrCodeUrl": "s3://..."},
                    ]
                },
            }
        )

        methods = payment_methods.get_payment_methods(sample_account_id)
        assert len(methods) == 2
        assert methods[0]["name"] == "Venmo"
        assert methods[0]["qrCodeUrl"] is None
        assert methods[1]["name"] == "PayPal"
        assert methods[1]["qrCodeUrl"] == "s3://..."


class TestCreatePaymentMethod:
    def test_create_first_method(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        method = payment_methods.create_payment_method(sample_account_id, "Venmo")

        assert method["name"] == "Venmo"
        assert method["qrCodeUrl"] is None

        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        response = accounts_table.get_item(Key={"accountId": f"ACCOUNT#{sample_account_id}"})
        assert "Item" in response
        assert len(response["Item"]["preferences"]["paymentMethods"]) == 1
        assert response["Item"]["preferences"]["paymentMethods"][0]["name"] == "Venmo"

    def test_create_additional_method(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")

        method = payment_methods.create_payment_method(sample_account_id, "PayPal")

        assert method["name"] == "PayPal"

        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        response = accounts_table.get_item(Key={"accountId": f"ACCOUNT#{sample_account_id}"})
        assert len(response["Item"]["preferences"]["paymentMethods"]) == 2

    def test_create_with_whitespace(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        method = payment_methods.create_payment_method(sample_account_id, "  Venmo  ")

        assert method["name"] == "Venmo"

    def test_create_empty_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.create_payment_method(sample_account_id, "")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "required" in str(exc_info.value.message).lower()

    def test_create_name_too_long(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        long_name = "a" * 51
        with pytest.raises(AppError) as exc_info:
            payment_methods.create_payment_method(sample_account_id, long_name)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "50 characters" in str(exc_info.value.message)

    def test_create_reserved_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.create_payment_method(sample_account_id, "Cash")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "reserved" in str(exc_info.value.message).lower()

        with pytest.raises(AppError) as exc_info:
            payment_methods.create_payment_method(sample_account_id, "check")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

    def test_create_duplicate_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")

        with pytest.raises(AppError) as exc_info:
            payment_methods.create_payment_method(sample_account_id, "Venmo")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "already exists" in str(exc_info.value.message)

        with pytest.raises(AppError) as exc_info:
            payment_methods.create_payment_method(sample_account_id, "venmo")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT


class TestUpdatePaymentMethod:
    def test_update_method_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")

        updated = payment_methods.update_payment_method(sample_account_id, "Venmo", "Venmo - Tom")

        assert updated["name"] == "Venmo - Tom"

        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        response = accounts_table.get_item(Key={"accountId": f"ACCOUNT#{sample_account_id}"})
        assert response["Item"]["preferences"]["paymentMethods"][0]["name"] == "Venmo - Tom"

    def test_update_preserves_qr(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        accounts_table.put_item(
            Item={
                "accountId": f"ACCOUNT#{sample_account_id}",
                "preferences": {"paymentMethods": [{"name": "Venmo", "qrCodeUrl": "s3://test"}]},
            }
        )

        updated = payment_methods.update_payment_method(sample_account_id, "Venmo", "Venmo - Tom")

        assert updated["name"] == "Venmo - Tom"
        assert updated["qrCodeUrl"] == "s3://test"

    def test_update_nonexistent_method(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.update_payment_method(sample_account_id, "Zelle", "Zelle - Tom")
        assert exc_info.value.error_code == ErrorCode.NOT_FOUND
        assert "not found" in str(exc_info.value.message).lower()

    def test_update_to_reserved_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")

        with pytest.raises(AppError) as exc_info:
            payment_methods.update_payment_method(sample_account_id, "Venmo", "Cash")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "reserved" in str(exc_info.value.message).lower()

    def test_update_to_duplicate_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")
        payment_methods.create_payment_method(sample_account_id, "PayPal")

        with pytest.raises(AppError) as exc_info:
            payment_methods.update_payment_method(sample_account_id, "Venmo", "PayPal")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "already exists" in str(exc_info.value.message)

    def test_update_to_same_name_different_case(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")

        updated = payment_methods.update_payment_method(sample_account_id, "Venmo", "venmo")
        assert updated["name"] == "venmo"


class TestDeletePaymentMethod:
    def test_delete_method_no_qr(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")

        payment_methods.delete_payment_method(sample_account_id, "Venmo")

        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        response = accounts_table.get_item(Key={"accountId": f"ACCOUNT#{sample_account_id}"})
        assert "Item" in response
        assert response["Item"].get("paymentMethods", []) == []

    def test_delete_method_s3_delete_fails(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], s3_bucket: Any, sample_account_id: str
    ) -> None:

        payment_methods.create_payment_method(sample_account_id, "Venmo")
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        account_id_key = f"ACCOUNT#{sample_account_id}"

        response = accounts_table.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        methods[0]["qrCodeUrl"] = "s3://test/key"
        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        accounts_table.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        with patch("src.utils.payment_methods.delete_qr_from_s3", side_effect=Exception("S3 delete failed")):
            payment_methods.delete_payment_method(sample_account_id, "Venmo")

        response = accounts_table.get_item(Key={"accountId": account_id_key})
        assert response["Item"].get("preferences", {}).get("paymentMethods", []) == []

    def test_save_preferences_failure_preserves_s3_qr(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], s3_bucket: Any, sample_account_id: str
    ) -> None:
        uuid_s3_key = f"payment-qr-codes/{sample_account_id}/{'b' * 32}.png"

        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        accounts_table.put_item(
            Item={
                "accountId": f"ACCOUNT#{sample_account_id}",
                "preferences": {"paymentMethods": [{"name": "Venmo", "qrCodeUrl": uuid_s3_key}]},
            }
        )

        bucket_name = os.environ.get("EXPORTS_BUCKET")
        s3_bucket.put_object(Bucket=bucket_name, Key=uuid_s3_key, Body=b"fake-qr-image")

        with (
            patch(
                "src.utils.payment_methods._save_preferences",
                side_effect=AppError(ErrorCode.RESOURCE_BUSY, "Concurrent modification detected"),
            ),
            patch("src.utils.payment_methods.delete_qr_by_key") as mock_delete_key,
            patch("src.utils.payment_methods.delete_qr_from_s3") as mock_delete_slug,
            pytest.raises(AppError),
        ):
            payment_methods.delete_payment_method(sample_account_id, "Venmo")

        mock_delete_key.assert_not_called()
        mock_delete_slug.assert_not_called()

        s3_bucket.head_object(Bucket=bucket_name, Key=uuid_s3_key)

    def test_delete_method_with_multiple(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")
        payment_methods.create_payment_method(sample_account_id, "PayPal")

        payment_methods.delete_payment_method(sample_account_id, "Venmo")

        methods = payment_methods.get_payment_methods(sample_account_id)
        assert len(methods) == 1
        assert methods[0]["name"] == "PayPal"

    def test_delete_method_with_qr(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], s3_bucket: Any, sample_account_id: str
    ) -> None:
        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        accounts_table.put_item(
            Item={
                "accountId": f"ACCOUNT#{sample_account_id}",
                "preferences": {"paymentMethods": [{"name": "Venmo", "qrCodeUrl": "s3://test/key"}]},
            }
        )

        bucket_name = os.environ.get("EXPORTS_BUCKET")
        s3_bucket.put_object(
            Bucket=bucket_name, Key=f"payment-qr-codes/{sample_account_id}/venmo.png", Body=b"fake-qr-image"
        )

        payment_methods.delete_payment_method(sample_account_id, "Venmo")

        with pytest.raises(ClientError) as exc_info:
            s3_bucket.head_object(Bucket=bucket_name, Key=f"payment-qr-codes/{sample_account_id}/venmo.png")
        assert exc_info.value.response["Error"]["Code"] == "404"

    def test_delete_method_with_uuid_qr_key(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], s3_bucket: Any, sample_account_id: str
    ) -> None:
        uuid_s3_key = f"payment-qr-codes/{sample_account_id}/{'a' * 32}.png"
        slug_s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"

        tables_dict = dynamodb_tables
        accounts_table = tables_dict["accounts"]
        accounts_table.put_item(
            Item={
                "accountId": f"ACCOUNT#{sample_account_id}",
                "preferences": {"paymentMethods": [{"name": "Venmo", "qrCodeUrl": uuid_s3_key}]},
            }
        )

        bucket_name = os.environ.get("EXPORTS_BUCKET")
        s3_bucket.put_object(Bucket=bucket_name, Key=uuid_s3_key, Body=b"fake-qr-image")
        s3_bucket.put_object(Bucket=bucket_name, Key=slug_s3_key, Body=b"decoy")

        payment_methods.delete_payment_method(sample_account_id, "Venmo")

        with pytest.raises(ClientError) as exc_info:
            s3_bucket.head_object(Bucket=bucket_name, Key=uuid_s3_key)
        assert exc_info.value.response["Error"]["Code"] == "404"

        s3_bucket.head_object(Bucket=bucket_name, Key=slug_s3_key)

    def test_delete_nonexistent_method(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_payment_method(sample_account_id, "Zelle")
        assert exc_info.value.error_code == ErrorCode.NOT_FOUND
        assert "not found" in str(exc_info.value.message).lower()

    def test_delete_reserved_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_payment_method(sample_account_id, "Cash")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "reserved" in str(exc_info.value.message).lower()


class TestMutatePaymentMethods:
    def test_in_place_mutation_does_not_stale_optimistic_lock(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")
        new_key = f"payment-qr-codes/{sample_account_id}/{'e' * 32}.png"

        def _apply(methods: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
            for method in methods:
                if method["name"] == "Venmo":
                    method["qrCodeUrl"] = new_key
            return methods

        payment_methods._mutate_payment_methods(sample_account_id, _apply)

        stored = payment_methods.get_payment_methods(sample_account_id)
        venmo = next(m for m in stored if m["name"] == "Venmo")
        assert venmo["qrCodeUrl"] == new_key

    def test_none_return_leaves_payment_methods_unchanged(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")

        payment_methods._mutate_payment_methods(sample_account_id, lambda methods: None)

        stored = payment_methods.get_payment_methods(sample_account_id)
        assert [m["name"] for m in stored] == ["Venmo"]


class TestValidateQRFile:
    def test_validate_valid_png(self) -> None:
        file_bytes = b"fake-png-data" * 1000
        payment_methods.validate_qr_file(file_bytes, "image/png")

    def test_validate_valid_jpeg(self) -> None:
        file_bytes = b"fake-jpeg-data" * 1000
        payment_methods.validate_qr_file(file_bytes, "image/jpeg")

    def test_validate_valid_webp(self) -> None:
        file_bytes = b"fake-webp-data" * 1000
        payment_methods.validate_qr_file(file_bytes, "image/webp")

    def test_validate_file_too_large(self) -> None:
        file_bytes = b"x" * (6 * 1024 * 1024)
        with pytest.raises(AppError) as exc_info:
            payment_methods.validate_qr_file(file_bytes, "image/png")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "5MB" in str(exc_info.value.message)

    def test_validate_unsupported_type(self) -> None:
        file_bytes = b"fake-data"
        with pytest.raises(AppError) as exc_info:
            payment_methods.validate_qr_file(file_bytes, "image/gif")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "PNG, JPG, or WEBP" in str(exc_info.value.message)


class TestDeleteQRFromS3:
    def test_delete_existing_qr(self, s3_bucket: Any, sample_account_id: str) -> None:
        bucket_name = os.environ.get("EXPORTS_BUCKET")
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=b"fake-data")

        payment_methods.delete_qr_from_s3(sample_account_id, "Venmo")

        with pytest.raises(ClientError) as exc_info:
            s3_bucket.head_object(Bucket=bucket_name, Key=s3_key)
        assert exc_info.value.response["Error"]["Code"] == "404"

    def test_delete_nonexistent_qr(self, s3_bucket: Any, sample_account_id: str) -> None:
        payment_methods.delete_qr_from_s3(sample_account_id, "Venmo")

    def test_delete_all_extensions(self, s3_bucket: Any, sample_account_id: str) -> None:
        bucket_name = os.environ.get("EXPORTS_BUCKET")
        s3_bucket.put_object(
            Bucket=bucket_name, Key=f"payment-qr-codes/{sample_account_id}/venmo.png", Body=b"fake-png"
        )
        s3_bucket.put_object(
            Bucket=bucket_name, Key=f"payment-qr-codes/{sample_account_id}/venmo.jpg", Body=b"fake-jpg"
        )

        payment_methods.delete_qr_from_s3(sample_account_id, "Venmo")

        for ext in ["png", "jpg", "webp"]:
            s3_key = f"payment-qr-codes/{sample_account_id}/venmo.{ext}"
            try:
                s3_bucket.head_object(Bucket=bucket_name, Key=s3_key)
                assert False, f"Object {s3_key} should be deleted"
            except ClientError as e:
                assert e.response["Error"]["Code"] == "404"


class TestDeleteQRByKey:
    def test_delete_existing_qr_by_key(self, s3_bucket: Any, sample_account_id: str) -> None:
        bucket_name = os.environ.get("EXPORTS_BUCKET")
        s3_key = f"payment-qr-codes/{sample_account_id}/abc123.png"
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=b"fake-data")

        payment_methods.delete_qr_by_key(s3_key)

        with pytest.raises(ClientError) as exc_info:
            s3_bucket.head_object(Bucket=bucket_name, Key=s3_key)
        assert exc_info.value.response["Error"]["Code"] == "404"

    def test_delete_nonexistent_qr_by_key(self, s3_bucket: Any, sample_account_id: str) -> None:
        s3_key = f"payment-qr-codes/{sample_account_id}/does-not-exist.png"
        payment_methods.delete_qr_by_key(s3_key)

    def test_delete_qr_by_key_nosuchkey_error(self, monkeypatch: Any, sample_account_id: str) -> None:

        s3_key = f"payment-qr-codes/{sample_account_id}/test.png"

        mock_s3 = MagicMock()
        error_response = {"Error": {"Code": "NoSuchKey", "Message": "Key does not exist"}}
        mock_s3.delete_object.side_effect = ClientError(error_response, "DeleteObject")

        monkeypatch.setattr(payment_methods, "_s3_client_override", mock_s3)

        payment_methods.delete_qr_by_key(s3_key)

    def test_delete_qr_by_key_s3_error(self, monkeypatch: Any, sample_account_id: str) -> None:

        s3_key = f"payment-qr-codes/{sample_account_id}/test.png"

        mock_s3 = MagicMock()
        error_response = {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}
        mock_s3.delete_object.side_effect = ClientError(error_response, "DeleteObject")

        monkeypatch.setattr(payment_methods, "_s3_client_override", mock_s3)

        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_qr_by_key(s3_key)
        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR

    def test_delete_qr_by_key_generic_exception(self, monkeypatch: Any, sample_account_id: str) -> None:

        s3_key = f"payment-qr-codes/{sample_account_id}/test.png"

        mock_s3 = MagicMock()
        mock_s3.delete_object.side_effect = Exception("Unexpected error")

        monkeypatch.setattr(payment_methods, "_s3_client_override", mock_s3)

        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_qr_by_key(s3_key)
        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR


class TestGeneratePresignedGetURL:
    def test_generate_url_with_existing_qr(self, s3_bucket: Any, sample_account_id: str) -> None:
        bucket_name = os.environ.get("EXPORTS_BUCKET")
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=b"fake-data")

        url = payment_methods.generate_presigned_get_url(sample_account_id, "Venmo")

        assert url is not None
        assert "venmo.png" in url
        assert bucket_name in url

    def test_generate_url_with_s3_key_provided(self, s3_bucket: Any, sample_account_id: str) -> None:
        bucket_name = os.environ.get("EXPORTS_BUCKET")
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.jpg"
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=b"fake-data")

        url = payment_methods.generate_presigned_get_url(sample_account_id, "Venmo", s3_key=s3_key)

        assert url is not None
        assert "venmo.jpg" in url

    def test_generate_url_nonexistent_qr(self, s3_bucket: Any, sample_account_id: str) -> None:
        url = payment_methods.generate_presigned_get_url(sample_account_id, "Venmo")

        assert url is None

    def test_generate_url_custom_expiry(self, s3_bucket: Any, sample_account_id: str) -> None:
        bucket_name = os.environ.get("EXPORTS_BUCKET")
        s3_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        s3_bucket.put_object(Bucket=bucket_name, Key=s3_key, Body=b"fake-data")

        url = payment_methods.generate_presigned_get_url(sample_account_id, "Venmo", expiry_seconds=300)

        assert url is not None

    def test_generate_url_rejects_foreign_s3_key(self, s3_bucket: Any, sample_account_id: str) -> None:
        foreign_key = "payment-qr-codes/other-account/venmo.png"

        with pytest.raises(AppError) as exc_info:
            payment_methods.generate_presigned_get_url(sample_account_id, "Venmo", s3_key=foreign_key)

        assert exc_info.value.error_code == ErrorCode.FORBIDDEN

    def test_generate_url_rejects_malformed_s3_key(self, s3_bucket: Any, sample_account_id: str) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.generate_presigned_get_url(sample_account_id, "Venmo", s3_key="test.png")

        assert exc_info.value.error_code == ErrorCode.FORBIDDEN


class TestDeleteAllUserQRCodes:
    def test_delete_all_user_qr_codes(self, s3_bucket: Any, sample_account_id: str) -> None:
        bucket_name = os.environ.get("EXPORTS_BUCKET")
        key1 = f"payment-qr-codes/{sample_account_id}/code1.png"
        key2 = f"payment-qr-codes/{sample_account_id}/code2.jpg"
        other_key = "payment-qr-codes/other-user/code3.png"

        s3_bucket.put_object(Bucket=bucket_name, Key=key1, Body=b"1")
        s3_bucket.put_object(Bucket=bucket_name, Key=key2, Body=b"2")
        s3_bucket.put_object(Bucket=bucket_name, Key=other_key, Body=b"3")

        deleted = payment_methods.delete_all_user_qr_codes(sample_account_id)
        assert deleted >= 2

        objs = s3_bucket.list_objects_v2(Bucket=bucket_name, Prefix=f"payment-qr-codes/{sample_account_id}/")
        assert "Contents" not in objs or len(objs["Contents"]) == 0

        other_objs = s3_bucket.list_objects_v2(Bucket=bucket_name, Prefix="payment-qr-codes/other-user/")
        assert len(other_objs.get("Contents", [])) == 1

    def test_delete_all_user_qr_codes_with_account_prefix(self, s3_bucket: Any, sample_account_id: str) -> None:
        bucket_name = os.environ.get("EXPORTS_BUCKET")
        key1 = f"payment-qr-codes/{sample_account_id}/code1.png"
        s3_bucket.put_object(Bucket=bucket_name, Key=key1, Body=b"1")

        deleted = payment_methods.delete_all_user_qr_codes(f"ACCOUNT#{sample_account_id}")
        assert deleted >= 1

        objs = s3_bucket.list_objects_v2(Bucket=bucket_name, Prefix=f"payment-qr-codes/{sample_account_id}/")
        assert "Contents" not in objs or len(objs["Contents"]) == 0

    def test_delete_all_user_qr_codes_no_bucket(self, monkeypatch: Any, sample_account_id: str) -> None:
        monkeypatch.delenv("EXPORTS_BUCKET", raising=False)
        deleted = payment_methods.delete_all_user_qr_codes(sample_account_id)
        assert deleted == 0

    def test_delete_all_user_qr_codes_versions_and_markers(self, monkeypatch: Any, sample_account_id: str) -> None:
        monkeypatch.setenv("EXPORTS_BUCKET", "test-exports-bucket")
        mock_s3 = MagicMock()
        mock_paginator = MagicMock()
        mock_paginator.paginate.return_value = [
            {
                "Versions": [
                    {"Key": f"payment-qr-codes/{sample_account_id}/qr.png", "VersionId": "v1"},
                    {"Key": "", "VersionId": "v2"},
                    {"Key": f"payment-qr-codes/{sample_account_id}/qr.png"},
                ],
                "DeleteMarkers": [
                    {"Key": f"payment-qr-codes/{sample_account_id}/qr.png", "VersionId": "m1"},
                    {"Key": "", "VersionId": "m2"},
                    {"VersionId": "m3"},
                ],
            },
            {"Versions": [], "DeleteMarkers": []},
        ]
        mock_s3.get_paginator.return_value = mock_paginator
        mock_logger = MagicMock()

        monkeypatch.setattr(payment_methods, "_s3_client_override", mock_s3)

        deleted = payment_methods.delete_all_user_qr_codes(sample_account_id, logger=mock_logger)
        assert deleted == 2
        mock_s3.delete_objects.assert_called_once()
        mock_logger.info.assert_called_once()

    def test_delete_all_user_qr_codes_error_raises_app_error(self, monkeypatch: Any, sample_account_id: str) -> None:
        monkeypatch.setenv("EXPORTS_BUCKET", "test-exports-bucket")
        mock_s3 = MagicMock()
        mock_s3.get_paginator.side_effect = Exception("S3 error")
        mock_logger = MagicMock()

        monkeypatch.setattr(payment_methods, "_s3_client_override", mock_s3)

        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_all_user_qr_codes(sample_account_id, logger=mock_logger)
        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        assert exc_info.value.message == "Failed to purge payment QR codes from S3"
        assert "S3 error" not in exc_info.value.message
        mock_logger.error.assert_called()

    def test_delete_all_user_qr_codes_transient_error_then_success(
        self, monkeypatch: Any, sample_account_id: str
    ) -> None:
        monkeypatch.setenv("EXPORTS_BUCKET", "test-exports-bucket")
        sleep_mock = MagicMock()
        monkeypatch.setattr("src.utils.s3.time.sleep", sleep_mock)
        mock_s3 = MagicMock()
        mock_paginator = MagicMock()
        throttled = ClientError({"Error": {"Code": "Throttling", "Message": "rate limited"}}, "ListObjectVersions")
        mock_paginator.paginate.side_effect = [
            throttled,
            [{"Versions": [{"Key": f"payment-qr-codes/{sample_account_id}/qr.png", "VersionId": "v1"}]}],
        ]
        mock_s3.get_paginator.return_value = mock_paginator
        mock_logger = MagicMock()

        monkeypatch.setattr(payment_methods, "_s3_client_override", mock_s3)
        deleted = payment_methods.delete_all_user_qr_codes(sample_account_id, logger=mock_logger)

        assert deleted == 1
        assert mock_paginator.paginate.call_count == 2
        sleep_mock.assert_called_once()
        mock_s3.delete_objects.assert_called_once()

    def test_delete_all_user_qr_codes_transient_error_exhausts_retries(
        self, monkeypatch: Any, sample_account_id: str
    ) -> None:
        monkeypatch.setenv("EXPORTS_BUCKET", "test-exports-bucket")
        sleep_mock = MagicMock()
        monkeypatch.setattr("src.utils.s3.time.sleep", sleep_mock)
        mock_s3 = MagicMock()
        throttled = ClientError({"Error": {"Code": "Throttling", "Message": "rate limited"}}, "ListObjectVersions")
        mock_s3.get_paginator.side_effect = throttled
        mock_logger = MagicMock()

        monkeypatch.setattr(payment_methods, "_s3_client_override", mock_s3)
        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_all_user_qr_codes(sample_account_id, logger=mock_logger)

        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        assert mock_s3.get_paginator.call_count == 3
        assert sleep_mock.call_count == 2

    def test_delete_all_user_qr_codes_non_transient_error_fails_fast(
        self, monkeypatch: Any, sample_account_id: str
    ) -> None:
        monkeypatch.setenv("EXPORTS_BUCKET", "test-exports-bucket")
        sleep_mock = MagicMock()
        monkeypatch.setattr("src.utils.s3.time.sleep", sleep_mock)
        mock_s3 = MagicMock()
        denied = ClientError({"Error": {"Code": "AccessDenied", "Message": "denied"}}, "ListObjectVersions")
        mock_s3.get_paginator.side_effect = denied
        mock_logger = MagicMock()

        monkeypatch.setattr(payment_methods, "_s3_client_override", mock_s3)
        with pytest.raises(AppError):
            payment_methods.delete_all_user_qr_codes(sample_account_id, logger=mock_logger)

        mock_s3.get_paginator.assert_called_once()
        sleep_mock.assert_not_called()


class TestEdgeCases:
    def test_create_method_with_max_length_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        name = "a" * 50
        method = payment_methods.create_payment_method(sample_account_id, name)
        assert method["name"] == name

    def test_update_to_same_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")
        updated = payment_methods.update_payment_method(sample_account_id, "Venmo", "Venmo")
        assert updated["name"] == "Venmo"

    def test_multiple_accounts_isolated(self, dynamodb_tables: Dict[str, Any]) -> None:
        acc1 = "acc-111"
        acc2 = "acc-222"

        payment_methods.create_payment_method(acc1, "Venmo")
        payment_methods.create_payment_method(acc2, "PayPal")

        methods1 = payment_methods.get_payment_methods(acc1)
        methods2 = payment_methods.get_payment_methods(acc2)

        assert len(methods1) == 1
        assert methods1[0]["name"] == "Venmo"
        assert len(methods2) == 1
        assert methods2[0]["name"] == "PayPal"


class TestErrorHandling:
    def test_validate_name_unique_dynamodb_error(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:

        from src.utils.dynamodb import override_table

        mock_table = MagicMock()
        mock_table.get_item.side_effect = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "Test error"}}, "GetItem"
        )

        override_table("accounts", mock_table)
        try:
            with pytest.raises(AppError) as exc_info:
                payment_methods.validate_name_unique(sample_account_id, "Venmo")
            assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        finally:
            override_table("accounts", None)

    def test_get_payment_methods_dynamodb_error(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:

        from src.utils.dynamodb import override_table

        mock_table = MagicMock()
        mock_table.get_item.side_effect = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "Test error"}}, "GetItem"
        )

        override_table("accounts", mock_table)
        try:
            with pytest.raises(AppError) as exc_info:
                payment_methods.get_payment_methods(sample_account_id)
            assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        finally:
            override_table("accounts", None)

    def test_create_payment_method_dynamodb_error(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:

        from src.utils.dynamodb import override_table

        mock_table = MagicMock()
        mock_table.get_item.return_value = {
            "Item": {"accountId": f"ACCOUNT#{sample_account_id}", "preferences": {"paymentMethods": []}}
        }
        mock_table.update_item.side_effect = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "Test error"}}, "UpdateItem"
        )

        override_table("accounts", mock_table)
        try:
            with pytest.raises(AppError) as exc_info:
                payment_methods.create_payment_method(sample_account_id, "Venmo")
            assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        finally:
            override_table("accounts", None)

    def test_update_payment_method_dynamodb_error(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:

        from src.utils.dynamodb import override_table

        payment_methods.create_payment_method(sample_account_id, "Venmo")

        mock_table = MagicMock()
        mock_table.get_item.side_effect = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "Test error"}}, "GetItem"
        )

        override_table("accounts", mock_table)
        try:
            with pytest.raises(AppError) as exc_info:
                payment_methods.update_payment_method(sample_account_id, "Venmo", "Venmo - Tom")
            assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        finally:
            override_table("accounts", None)

    def test_update_payment_method_update_item_error(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:

        from src.utils.dynamodb import override_table

        payment_methods.create_payment_method(sample_account_id, "Venmo")

        from src.utils.dynamodb import tables

        real_response = tables.accounts.get_item(Key={"accountId": f"ACCOUNT#{sample_account_id}"})

        mock_table = MagicMock()
        mock_table.get_item.return_value = real_response
        mock_table.update_item.side_effect = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "Test error"}}, "UpdateItem"
        )

        override_table("accounts", mock_table)
        try:
            with pytest.raises(AppError) as exc_info:
                payment_methods.update_payment_method(sample_account_id, "Venmo", "Venmo - Tom")
            assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        finally:
            override_table("accounts", None)

    def test_delete_payment_method_dynamodb_error(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:

        from src.utils.dynamodb import override_table

        mock_table = MagicMock()
        mock_table.get_item.side_effect = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "Test error"}}, "GetItem"
        )

        override_table("accounts", mock_table)
        try:
            with pytest.raises(AppError) as exc_info:
                payment_methods.delete_payment_method(sample_account_id, "Venmo")
            assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        finally:
            override_table("accounts", None)

    def test_generate_presigned_url_s3_error(self, s3_bucket: Any, sample_account_id: str) -> None:

        mock_s3 = MagicMock()
        mock_s3.head_object.return_value = {}
        mock_s3.generate_presigned_url.side_effect = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "Test error"}}, "GeneratePresignedUrl"
        )

        payment_methods._s3_client_override = mock_s3

        with pytest.raises(AppError) as exc_info:
            payment_methods.generate_presigned_get_url(
                sample_account_id, "Venmo", s3_key=f"payment-qr-codes/{sample_account_id}/test.png"
            )
        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR

        payment_methods._s3_client_override = None

    def test_get_payment_methods_account_not_found(
        self, dynamodb_tables: Dict[str, Any], sample_account_id: str
    ) -> None:
        result = payment_methods.get_payment_methods("nonexistent-account-id")
        assert result == []

    def test_update_payment_method_account_not_found(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.update_payment_method("nonexistent-account-id", "Old", "New")
        assert exc_info.value.error_code == ErrorCode.NOT_FOUND
        assert "not found" in exc_info.value.message.lower()

    def test_update_payment_method_method_not_found(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.update_payment_method(sample_account_id, "NonExistent", "New")
        assert exc_info.value.error_code == ErrorCode.NOT_FOUND
        assert "not found" in exc_info.value.message.lower()

    def test_delete_payment_method_account_not_found(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_payment_method("nonexistent-account-id", "Venmo")
        assert exc_info.value.error_code == ErrorCode.NOT_FOUND
        assert "not found" in exc_info.value.message.lower()

    def test_delete_payment_method_method_not_found(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_payment_method(sample_account_id, "NonExistent")
        assert exc_info.value.error_code == ErrorCode.NOT_FOUND
        assert "not found" in exc_info.value.message.lower()

    def test_delete_qr_nosuchkey_error(self, s3_bucket: Any, sample_account_id: str) -> None:
        payment_methods.delete_qr_from_s3(sample_account_id, "Venmo")

    def test_delete_qr_with_other_s3_error(self, s3_bucket: Any, sample_account_id: str) -> None:

        mock_s3 = MagicMock()
        mock_s3.delete_object.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}, "DeleteObject"
        )

        payment_methods._s3_client_override = mock_s3

        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_qr_from_s3(sample_account_id, "Venmo")
        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        assert "failed to delete qr code" in exc_info.value.message.lower()

        payment_methods._s3_client_override = None

    def test_update_payment_method_empty_new_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")
        with pytest.raises(AppError) as exc_info:
            payment_methods.update_payment_method(sample_account_id, "Venmo", "")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "required" in exc_info.value.message.lower()

    def test_create_payment_method_detects_concurrent_modification(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import override_table

        mock_table = MagicMock()
        accounts_table = dynamodb_tables["accounts"]
        mock_table.get_item.return_value = accounts_table.get_item(Key={"accountId": f"ACCOUNT#{sample_account_id}"})
        mock_table.update_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException", "Message": "The conditional request failed"}},
            "UpdateItem",
        )

        override_table("accounts", mock_table)
        try:
            with pytest.raises(AppError) as exc_info:
                payment_methods.create_payment_method(sample_account_id, "Venmo")
            assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
            assert "modified by another request" in str(exc_info.value.message)
        finally:
            override_table("accounts", None)

    def test_update_payment_method_detects_concurrent_modification(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import override_table

        payment_methods.create_payment_method(sample_account_id, "Venmo")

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
            with pytest.raises(AppError) as exc_info:
                payment_methods.update_payment_method(sample_account_id, "Venmo", "Venmo - Tom")
            assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
            assert "modified by another request" in str(exc_info.value.message)
        finally:
            override_table("accounts", None)

    def test_delete_payment_method_detects_concurrent_modification(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        from src.utils.dynamodb import override_table

        payment_methods.create_payment_method(sample_account_id, "Venmo")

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
            with pytest.raises(AppError) as exc_info:
                payment_methods.delete_payment_method(sample_account_id, "Venmo")
            assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
            assert "modified by another request" in str(exc_info.value.message)
        finally:
            override_table("accounts", None)

    def test_update_payment_method_reserved_new_name(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")
        with pytest.raises(AppError) as exc_info:
            payment_methods.update_payment_method(sample_account_id, "Venmo", "Cash")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "reserved" in exc_info.value.message.lower()

    def test_delete_payment_method_no_qr_but_warns_on_delete_failure(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str, s3_bucket: Any
    ) -> None:

        payment_methods.create_payment_method(sample_account_id, "Venmo")
        accounts_table = dynamodb_tables["accounts"]
        account_id_key = f"ACCOUNT#{sample_account_id}"
        response = accounts_table.get_item(Key={"accountId": account_id_key})
        methods = response["Item"]["preferences"]["paymentMethods"]
        methods[0]["qrCodeUrl"] = f"payment-qr-codes/{sample_account_id}/venmo.png"
        preferences = response["Item"].get("preferences", {})
        preferences["paymentMethods"] = methods
        accounts_table.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": preferences},
        )

        mock_s3 = MagicMock()
        mock_s3.delete_object.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}, "DeleteObject"
        )

        payment_methods._s3_client_override = mock_s3

        payment_methods.delete_payment_method(sample_account_id, "Venmo")

        methods = payment_methods.get_payment_methods(sample_account_id)
        assert len(methods) == 0

        payment_methods._s3_client_override = None

    def test_delete_qr_outer_exception(self, s3_bucket: Any, sample_account_id: str) -> None:

        mock_s3 = MagicMock()
        mock_s3.delete_object.side_effect = Exception("Unexpected error")

        payment_methods._s3_client_override = mock_s3

        with pytest.raises(AppError) as exc_info:
            payment_methods.delete_qr_from_s3(sample_account_id, "Venmo")
        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR

        payment_methods._s3_client_override = None

    def test_update_payment_method_name_too_long(
        self, dynamodb_tables: Dict[str, Any], sample_account: Dict[str, Any], sample_account_id: str
    ) -> None:
        payment_methods.create_payment_method(sample_account_id, "Venmo")
        with pytest.raises(AppError) as exc_info:
            payment_methods.update_payment_method(sample_account_id, "Venmo", "X" * 51)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "50 characters" in exc_info.value.message or "must be" in exc_info.value.message.lower()
