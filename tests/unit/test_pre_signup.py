from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from src.handlers.pre_signup import FederatedIdentityLinkedException, lambda_handler
from src.utils.logging import mask_email


@pytest.fixture
def federated_signup_event() -> dict[str, Any]:
    return {
        "version": "1",
        "triggerSource": "PreSignUp_ExternalProvider",
        "region": "us-east-1",
        "userPoolId": "us-east-1_TEST123",
        "userName": "Google_123456789",
        "callerContext": {
            "awsSdkVersion": "aws-sdk-js-2.1055.0",
            "clientId": "1example23456789",
        },
        "request": {
            "userAttributes": {
                "email": "user@example.com",
                "email_verified": "true",
                "given_name": "Test",
                "family_name": "User",
            }
        },
        "response": {
            "autoConfirmUser": False,
            "autoVerifyEmail": False,
            "autoVerifyPhone": False,
        },
    }


@pytest.fixture
def native_signup_event() -> dict[str, Any]:
    return {
        "version": "1",
        "triggerSource": "PreSignUp_SignUp",
        "region": "us-east-1",
        "userPoolId": "us-east-1_TEST123",
        "userName": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
        "callerContext": {
            "awsSdkVersion": "aws-sdk-js-2.1055.0",
            "clientId": "1example23456789",
        },
        "request": {
            "userAttributes": {
                "email": "user@example.com",
            }
        },
        "response": {
            "autoConfirmUser": False,
            "autoVerifyEmail": False,
            "autoVerifyPhone": False,
        },
    }


@pytest.fixture
def lambda_context() -> MagicMock:
    context = MagicMock()
    context.function_name = "test-pre-signup"
    context.aws_request_id = "test-request-id"
    return context


class TestNativeSignup:
    def test_native_signup_passes_through(
        self,
        native_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        result = lambda_handler(native_signup_event, lambda_context)

        assert result == native_signup_event
        assert result["response"]["autoConfirmUser"] is False


class TestFederatedSignupNoExistingUser:
    def test_new_federated_user_auto_confirmed(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {"Users": []}
            mock_client.return_value = mock_cognito

            result = lambda_handler(federated_signup_event, lambda_context)

            assert result["response"]["autoConfirmUser"] is True
            assert result["response"]["autoVerifyEmail"] is True

    def test_federated_user_without_email(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        del federated_signup_event["request"]["userAttributes"]["email"]

        result = lambda_handler(federated_signup_event, lambda_context)

        assert result["response"]["autoConfirmUser"] is True
        assert result["response"]["autoVerifyEmail"] is False


class TestFederatedSignupExistingUser:
    def test_links_identity_and_raises_exception(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {
                "Users": [
                    {
                        "Username": "existing-user-uuid",
                        "UserStatus": "CONFIRMED",
                        "Attributes": [
                            {"Name": "email", "Value": "user@example.com"},
                            {"Name": "email_verified", "Value": "true"},
                            {"Name": "sub", "Value": "existing-user-uuid"},
                        ],
                    }
                ]
            }
            mock_cognito.exceptions = MagicMock()
            mock_cognito.exceptions.InvalidParameterException = type("InvalidParameterException", (Exception,), {})
            mock_client.return_value = mock_cognito

            with pytest.raises(Exception) as exc_info:
                lambda_handler(federated_signup_event, lambda_context)

            mock_cognito.admin_link_provider_for_user.assert_called_once_with(
                UserPoolId="us-east-1_TEST123",
                DestinationUser={
                    "ProviderName": "Cognito",
                    "ProviderAttributeValue": "existing-user-uuid",
                },
                SourceUser={
                    "ProviderName": "Google",
                    "ProviderAttributeName": "Cognito_Subject",
                    "ProviderAttributeValue": "123456789",
                },
            )

            assert "already exists" in str(exc_info.value)
            assert "Google" in str(exc_info.value)
            assert "linked" in str(exc_info.value)
            assert isinstance(exc_info.value, FederatedIdentityLinkedException)

    def test_facebook_user_linking(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        federated_signup_event["userName"] = "Facebook_987654321"

        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {
                "Users": [
                    {
                        "Username": "existing-user-uuid",
                        "UserStatus": "CONFIRMED",
                        "Attributes": [{"Name": "email_verified", "Value": "true"}],
                    }
                ]
            }
            mock_cognito.exceptions = MagicMock()
            mock_cognito.exceptions.InvalidParameterException = type("InvalidParameterException", (Exception,), {})
            mock_client.return_value = mock_cognito

            with pytest.raises(Exception) as exc_info:
                lambda_handler(federated_signup_event, lambda_context)

            call_args = mock_cognito.admin_link_provider_for_user.call_args
            assert call_args[1]["SourceUser"]["ProviderName"] == "Facebook"
            assert call_args[1]["SourceUser"]["ProviderAttributeValue"] == "987654321"
            assert "Facebook" in str(exc_info.value)

    def test_apple_user_linking(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        federated_signup_event["userName"] = "SignInWithApple_apple123456"

        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {
                "Users": [
                    {
                        "Username": "existing-user-uuid",
                        "UserStatus": "CONFIRMED",
                        "Attributes": [{"Name": "email_verified", "Value": "true"}],
                    }
                ]
            }
            mock_cognito.exceptions = MagicMock()
            mock_cognito.exceptions.InvalidParameterException = type("InvalidParameterException", (Exception,), {})
            mock_client.return_value = mock_cognito

            with pytest.raises(Exception) as exc_info:
                lambda_handler(federated_signup_event, lambda_context)

            call_args = mock_cognito.admin_link_provider_for_user.call_args
            assert call_args[1]["SourceUser"]["ProviderName"] == "SignInWithApple"
            assert call_args[1]["SourceUser"]["ProviderAttributeValue"] == "apple123456"
            assert "SignInWithApple" in str(exc_info.value)


class TestExistingUserStateCheck:
    @staticmethod
    def _run_with_existing_user(
        user: dict[str, Any], event: dict[str, Any], context: MagicMock
    ) -> tuple[MagicMock, str]:
        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {"Users": [user]}
            mock_client.return_value = mock_cognito
            with pytest.raises(FederatedIdentityLinkedException) as exc_info:
                lambda_handler(event, context)
            return mock_cognito, str(exc_info.value)

    def test_unconfirmed_existing_user_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        mock_cognito, message = self._run_with_existing_user(
            {
                "Username": "existing-user-uuid",
                "UserStatus": "UNCONFIRMED",
                "Attributes": [{"Name": "email_verified", "Value": "true"}],
            },
            federated_signup_event,
            lambda_context,
        )

        mock_cognito.admin_link_provider_for_user.assert_not_called()
        assert "not fully set up" in message

    def test_pending_existing_user_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        mock_cognito, message = self._run_with_existing_user(
            {"Username": "existing-user-uuid", "UserStatus": "PENDING"},
            federated_signup_event,
            lambda_context,
        )

        mock_cognito.admin_link_provider_for_user.assert_not_called()
        assert "not fully set up" in message

    def test_missing_user_status_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        mock_cognito, message = self._run_with_existing_user(
            {
                "Username": "existing-user-uuid",
                "Attributes": [{"Name": "email_verified", "Value": "true"}],
            },
            federated_signup_event,
            lambda_context,
        )

        mock_cognito.admin_link_provider_for_user.assert_not_called()
        assert "not fully set up" in message

    def test_unverified_email_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        mock_cognito, message = self._run_with_existing_user(
            {
                "Username": "existing-user-uuid",
                "UserStatus": "CONFIRMED",
                "Attributes": [
                    {"Name": "email", "Value": "user@example.com"},
                    {"Name": "email_verified", "Value": "false"},
                ],
            },
            federated_signup_event,
            lambda_context,
        )

        mock_cognito.admin_link_provider_for_user.assert_not_called()
        assert "email is not verified" in message

    def test_missing_email_verified_attribute_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        mock_cognito, message = self._run_with_existing_user(
            {
                "Username": "existing-user-uuid",
                "UserStatus": "CONFIRMED",
                "Attributes": [{"Name": "email", "Value": "user@example.com"}],
            },
            federated_signup_event,
            lambda_context,
        )

        mock_cognito.admin_link_provider_for_user.assert_not_called()
        assert "email is not verified" in message


class TestRefusalCounter:
    REFUSAL_MARKER = "pre-signup: refusing to link federated identity (fail closed)"

    @staticmethod
    def _logged_refusal(user: dict[str, Any], event: dict[str, Any], context: MagicMock):
        with patch("boto3.client") as mock_client, patch("src.handlers.pre_signup.logger") as mock_logger:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {"Users": [user]}
            mock_client.return_value = mock_cognito
            with pytest.raises(FederatedIdentityLinkedException):
                lambda_handler(event, context)
            assert mock_logger.warning.call_count == 1
            return mock_logger.warning.call_args

    def test_refusal_reason_not_confirmed(
        self, federated_signup_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        call = self._logged_refusal(
            {
                "Username": "user@example.com",
                "UserStatus": "UNCONFIRMED",
                "Attributes": [{"Name": "email_verified", "Value": "true"}],
            },
            federated_signup_event,
            lambda_context,
        )
        assert call.args[0] == self.REFUSAL_MARKER
        assert call.kwargs["reason"] == "existing_user_not_confirmed"

    def test_refusal_reason_unverified_email(
        self, federated_signup_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        call = self._logged_refusal(
            {
                "Username": "user@example.com",
                "UserStatus": "CONFIRMED",
                "Attributes": [{"Name": "email_verified", "Value": "false"}],
            },
            federated_signup_event,
            lambda_context,
        )
        assert call.args[0] == self.REFUSAL_MARKER
        assert call.kwargs["reason"] == "existing_user_email_unverified"


class TestErrorHandling:
    def test_link_already_exists_error(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        from botocore.exceptions import ClientError

        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {
                "Users": [
                    {
                        "Username": "existing-user-uuid",
                        "UserStatus": "CONFIRMED",
                        "Attributes": [{"Name": "email_verified", "Value": "true"}],
                    }
                ]
            }
            mock_cognito.admin_link_provider_for_user.side_effect = ClientError(
                {
                    "Error": {
                        "Code": "InvalidParameterException",
                        "Message": "Link already exists",
                    }
                },
                "AdminLinkProviderForUser",
            )
            mock_client.return_value = mock_cognito

            with pytest.raises(Exception) as exc_info:
                lambda_handler(federated_signup_event, lambda_context)

            assert "already exists" in str(exc_info.value)
            assert isinstance(exc_info.value, FederatedIdentityLinkedException)

    def test_cognito_invalid_parameter_without_link_message(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        from botocore.exceptions import ClientError

        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {
                "Users": [
                    {
                        "Username": "existing-user-uuid",
                        "UserStatus": "CONFIRMED",
                        "Attributes": [{"Name": "email_verified", "Value": "true"}],
                    }
                ]
            }
            mock_cognito.admin_link_provider_for_user.side_effect = ClientError(
                {
                    "Error": {
                        "Code": "InvalidParameterException",
                        "Message": "Invalid source user",
                    }
                },
                "AdminLinkProviderForUser",
            )
            mock_client.return_value = mock_cognito

            with pytest.raises(Exception) as exc_info:
                lambda_handler(federated_signup_event, lambda_context)

            assert "already exists" in str(exc_info.value)
            assert mask_email(federated_signup_event["request"]["userAttributes"]["email"]) in str(exc_info.value)
            assert isinstance(exc_info.value, FederatedIdentityLinkedException)

    def test_cognito_api_error_raises(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.side_effect = Exception("Network error")
            mock_cognito.exceptions = MagicMock()
            mock_cognito.exceptions.InvalidParameterException = type("InvalidParameterException", (Exception,), {})
            mock_client.return_value = mock_cognito

            with pytest.raises(Exception, match="Network error"):
                lambda_handler(federated_signup_event, lambda_context)

    def test_unexpected_username_format(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        federated_signup_event["userName"] = "malformed-username-no-underscore"

        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {
                "Users": [
                    {
                        "Username": "existing-user-uuid",
                        "UserStatus": "CONFIRMED",
                        "Attributes": [{"Name": "email_verified", "Value": "true"}],
                    }
                ]
            }
            mock_client.return_value = mock_cognito

            with pytest.raises(Exception) as exc_info:
                lambda_handler(federated_signup_event, lambda_context)

            assert "invalid username format" in str(exc_info.value).lower()
            assert isinstance(exc_info.value, FederatedIdentityLinkedException)


class TestFederatedSignupEmailVerification:
    def test_unverified_email_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        federated_signup_event["request"]["userAttributes"]["email_verified"] = "false"

        with patch("boto3.client") as mock_client:
            result = lambda_handler(federated_signup_event, lambda_context)

        mock_client.assert_not_called()
        assert result["response"]["autoConfirmUser"] is True
        assert result["response"]["autoVerifyEmail"] is False

    def test_missing_email_verified_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        del federated_signup_event["request"]["userAttributes"]["email_verified"]

        with patch("boto3.client") as mock_client:
            result = lambda_handler(federated_signup_event, lambda_context)

        mock_client.assert_not_called()
        assert result["response"]["autoConfirmUser"] is True
        assert result["response"]["autoVerifyEmail"] is False

    def test_invalid_email_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        federated_signup_event["request"]["userAttributes"]["email"] = 'user@example.com" OR 1=1'

        with patch("boto3.client") as mock_client:
            result = lambda_handler(federated_signup_event, lambda_context)

        mock_client.assert_not_called()
        assert result["response"]["autoConfirmUser"] is True
        assert result["response"]["autoVerifyEmail"] is False

    def test_list_users_uses_validated_email_filter(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        federated_signup_event["request"]["userAttributes"]["email"] = "  user@example.com  "

        with patch("boto3.client") as mock_client:
            mock_cognito = MagicMock()
            mock_cognito.list_users.return_value = {"Users": []}
            mock_client.return_value = mock_cognito

            lambda_handler(federated_signup_event, lambda_context)

            mock_cognito.list_users.assert_called_once_with(
                UserPoolId="us-east-1_TEST123",
                Filter='email = "user@example.com"',
                Limit=1,
            )

    def test_non_string_email_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        federated_signup_event["request"]["userAttributes"]["email"] = 12345

        with patch("boto3.client") as mock_client:
            result = lambda_handler(federated_signup_event, lambda_context)

        mock_client.assert_not_called()
        assert result["response"]["autoConfirmUser"] is True
        assert result["response"]["autoVerifyEmail"] is False

    def test_overlong_email_does_not_link(
        self,
        federated_signup_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        local = "a" * 250
        federated_signup_event["request"]["userAttributes"]["email"] = f"{local}@x.co"

        with patch("boto3.client") as mock_client:
            result = lambda_handler(federated_signup_event, lambda_context)

        mock_client.assert_not_called()
        assert result["response"]["autoConfirmUser"] is True
        assert result["response"]["autoVerifyEmail"] is False
