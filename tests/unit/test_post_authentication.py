from typing import Any
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError

from src.handlers.post_authentication import lambda_handler
from src.utils.dynamodb import tables


@pytest.fixture
def cognito_event() -> dict[str, Any]:
    return {
        "version": "1",
        "triggerSource": "PostAuthentication_Authentication",
        "region": "us-east-1",
        "userPoolId": "us-east-1_TEST123",
        "userName": "google_123456789",
        "callerContext": {
            "awsSdkVersion": "aws-sdk-js-2.1055.0",
            "clientId": "1example23456789",
        },
        "request": {
            "userAttributes": {
                "sub": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
                "email": "user@example.com",
                "email_verified": "true",
            },
            "groupConfiguration": {
                "groupsToOverride": [],
            },
        },
        "response": {},
    }


@pytest.fixture
def lambda_context() -> MagicMock:
    context = MagicMock()
    context.function_name = "test-post-auth"
    context.aws_request_id = "test-request-id"
    return context


def get_accounts_table() -> Any:
    dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
    return dynamodb.Table("kernelworx-accounts-ue1-dev")


def test_create_new_account_admin_user(
    cognito_event: dict[str, Any],
    lambda_context: MagicMock,
    dynamodb_table: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")

    cognito_event["request"]["groupConfiguration"]["groupsToOverride"] = ["ADMIN"]

    result = lambda_handler(cognito_event, lambda_context)

    assert result == cognito_event

    accounts_table = get_accounts_table()
    response = accounts_table.get_item(Key={"accountId": "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890"})

    assert "Item" in response
    account = response["Item"]
    assert account["accountId"] == "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    assert account["email"] == "user@example.com"
    assert "createdAt" in account
    assert "updatedAt" in account


def test_create_new_account_regular_user(
    cognito_event: dict[str, Any],
    lambda_context: MagicMock,
    dynamodb_table: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")

    cognito_event["request"]["groupConfiguration"]["groupsToOverride"] = ["USER"]

    result = lambda_handler(cognito_event, lambda_context)

    assert result == cognito_event

    accounts_table = get_accounts_table()
    response = accounts_table.get_item(Key={"accountId": "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890"})

    assert "Item" in response
    account = response["Item"]
    assert account["email"] == "user@example.com"


def test_update_existing_account(
    cognito_event: dict[str, Any],
    lambda_context: MagicMock,
    dynamodb_table: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")

    cognito_event["request"]["groupConfiguration"]["groupsToOverride"] = ["ADMIN"]

    original_timestamp = "2024-01-01T00:00:00+00:00"
    accounts_table = get_accounts_table()
    accounts_table.put_item(
        Item={
            "accountId": "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890",
            "email": "old@example.com",
            "createdAt": original_timestamp,
            "updatedAt": original_timestamp,
        }
    )

    result = lambda_handler(cognito_event, lambda_context)

    assert result == cognito_event

    response = accounts_table.get_item(Key={"accountId": "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890"})

    account = response["Item"]
    assert account["email"] == "user@example.com"
    assert account["updatedAt"] > original_timestamp
    assert account["createdAt"] == original_timestamp


def test_update_existing_account_preserves_email_when_missing(
    cognito_event: dict[str, Any],
    lambda_context: MagicMock,
    dynamodb_table: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")

    original_timestamp = "2024-01-01T00:00:00+00:00"
    accounts_table = get_accounts_table()
    accounts_table.put_item(
        Item={
            "accountId": "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890",
            "email": "old@example.com",
            "createdAt": original_timestamp,
            "updatedAt": original_timestamp,
        }
    )

    cognito_event["request"]["userAttributes"].pop("email", None)

    result = lambda_handler(cognito_event, lambda_context)

    assert result == cognito_event

    response = accounts_table.get_item(Key={"accountId": "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890"})
    account = response["Item"]
    assert account["email"] == "old@example.com"
    assert account["updatedAt"] > original_timestamp


def test_missing_sub_in_event(lambda_context: MagicMock, dynamodb_table: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
    bad_event: dict[str, Any] = {
        "version": "1",
        "triggerSource": "PostAuthentication_Authentication",
        "request": {"userAttributes": {"email": "user@example.com"}},
        "response": {},
    }

    result = lambda_handler(bad_event, lambda_context)

    assert result == bad_event

    accounts_table = get_accounts_table()
    response = accounts_table.scan()
    assert response["Count"] == 0


def test_dynamodb_error_does_not_block_auth(cognito_event: dict[str, Any], lambda_context: MagicMock) -> None:
    with patch("boto3.resource") as mock_resource:
        mock_table = MagicMock()
        mock_table.get_item.side_effect = Exception("DynamoDB error")
        mock_resource.return_value.Table.return_value = mock_table

        result = lambda_handler(cognito_event, lambda_context)

        assert result == cognito_event


def test_email_gsi_available(
    cognito_event: dict[str, Any],
    lambda_context: MagicMock,
    dynamodb_table: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
    lambda_handler(cognito_event, lambda_context)

    accounts_table = get_accounts_table()
    response = accounts_table.query(
        IndexName="email-index",
        KeyConditionExpression="email = :email",
        ExpressionAttributeValues={":email": "user@example.com"},
    )

    assert response["Count"] == 1
    account = response["Items"][0]
    assert account["accountId"] == "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890"


def test_create_new_account_from_post_confirmation_trigger(
    cognito_event: dict[str, Any],
    lambda_context: MagicMock,
    dynamodb_table: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
    cognito_event["triggerSource"] = "PostConfirmation_ConfirmSignUp"

    result = lambda_handler(cognito_event, lambda_context)

    assert result == cognito_event

    accounts_table = get_accounts_table()
    response = accounts_table.get_item(Key={"accountId": "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890"})

    assert "Item" in response
    assert response["Item"]["email"] == "user@example.com"


def test_concurrent_account_creation_preserves_concurrently_written_attributes(
    cognito_event: dict[str, Any],
    lambda_context: MagicMock,
    dynamodb_table: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
    account_id_key = "ACCOUNT#a1b2c3d4-e5f6-7890-abcd-ef1234567890"

    modified_account = {
        "accountId": account_id_key,
        "email": "user@example.com",
        "givenName": "Jane",
        "familyName": "Doe",
        "city": "Seattle",
        "state": "WA",
        "unitType": "PACK",
        "preferences": {
            "paymentMethods": [{"id": "pm_custom_123", "type": "VENMO", "details": {"venmoHandle": "@jane"}}]
        },
        "createdAt": "2024-01-01T12:00:00+00:00",
        "updatedAt": "2024-01-01T12:00:00+00:00",
    }

    def simulate_race_get_item(*args: Any, **kwargs: Any) -> dict[str, Any]:
        tables.accounts.put_item(Item=modified_account)
        return {}

    with patch.object(tables.accounts, "get_item", side_effect=simulate_race_get_item):
        result = lambda_handler(cognito_event, lambda_context)

    assert result == cognito_event

    response = get_accounts_table().get_item(Key={"accountId": account_id_key})
    assert "Item" in response
    saved_account = response["Item"]
    assert saved_account["city"] == "Seattle"
    assert saved_account["state"] == "WA"
    assert saved_account["unitType"] == "PACK"
    assert saved_account["preferences"]["paymentMethods"] == [
        {"id": "pm_custom_123", "type": "VENMO", "details": {"venmoHandle": "@jane"}}
    ]
    assert saved_account["createdAt"] == "2024-01-01T12:00:00+00:00"


def test_put_item_client_error_other_than_conditional_check_failed(
    cognito_event: dict[str, Any],
    lambda_context: MagicMock,
    dynamodb_table: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")

    client_error = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Throughput exceeded"}},
        "PutItem",
    )

    with patch.object(tables.accounts, "put_item", side_effect=client_error):
        result = lambda_handler(cognito_event, lambda_context)

    assert result == cognito_event
