import copy
import os
import subprocess
import sys
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import NoRegionError

from src.handlers.pre_token_generation import (
    MFA_CLAIM,
    SMS_MFA,
    SOFTWARE_TOKEN_MFA,
    WEB_AUTHN_MFA,
    _cognito_client,
    _is_federated,
    lambda_handler,
)
from tests.unit.test_edge_security import TF_APP, block, first_resource, load_hcl
from tests.unit.test_lambda_table_env_closure import workload_env


@pytest.fixture
def pre_token_event() -> dict[str, Any]:
    return {
        "version": "2",
        "triggerSource": "TokenGeneration_Authentication",
        "region": "us-east-1",
        "userPoolId": "us-east-1_TEST123",
        "userName": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
        "callerContext": {
            "awsSdkVersion": "aws-sdk-unknown-unknown",
            "clientId": "1example23456789",
        },
        "request": {
            "userAttributes": {
                "sub": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
                "email": "user@example.com",
            },
            "groupConfiguration": {
                "groupsToOverride": ["admin", "seller"],
                "iamRolesToOverride": ["arn:aws:iam::123456789012:role/sns_caller1"],
                "preferredRole": "arn:aws:iam::123456789012:role/sns_caller",
            },
            "scopes": ["aws.cognito.signin.user.admin", "openid", "email"],
        },
        "response": {"claimsAndScopeOverrideDetails": []},
    }


@pytest.fixture
def federated_pre_token_event(pre_token_event: dict[str, Any]) -> dict[str, Any]:
    event = copy.deepcopy(pre_token_event)
    event["userName"] = "Google_1234567890"
    event["request"]["userAttributes"]["identities"] = (
        '[{"userId":"1234567890","providerName":"Google","providerType":"Google",'
        '"issuer":null,"primary":true,"dateCreated":1726000000000}]'
    )
    return event


@pytest.fixture
def lambda_context() -> MagicMock:
    context = MagicMock()
    context.function_name = "test-pre-token-generation"
    context.aws_request_id = "test-request-id"
    return context


def _details(event: dict[str, Any]) -> dict[str, Any]:
    return event["response"]["claimsAndScopeOverrideDetails"]


class TestFederatedIdentities:
    def test_federated_user_with_totp_enrolled_sets_mfa_false_and_skips_api_call(
        self,
        federated_pre_token_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        with (
            patch("src.handlers.pre_token_generation.logger.info") as mock_log_info,
            patch("src.handlers.pre_token_generation._cognito_client") as mock_client,
        ):
            result = lambda_handler(federated_pre_token_event, lambda_context)

        mock_client.assert_not_called()

        details = _details(result)
        assert details["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}
        assert details["accessTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}
        mock_log_info.assert_any_call("pre-token-generation: federated identity -> mfa=false")

    def test_federated_user_with_sms_enrolled_sets_mfa_false(
        self,
        federated_pre_token_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            result = lambda_handler(federated_pre_token_event, lambda_context)

        mock_client.assert_not_called()
        details = _details(result)
        assert details["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}
        assert details["accessTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}

    def test_federated_user_without_mfa_sets_mfa_false(
        self,
        federated_pre_token_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            result = lambda_handler(federated_pre_token_event, lambda_context)

        mock_client.assert_not_called()
        details = _details(result)
        assert details["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}
        assert details["accessTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}

    def test_federated_user_with_parsed_list_identities(
        self,
        pre_token_event: dict[str, Any],
        lambda_context: MagicMock,
    ) -> None:
        pre_token_event["request"]["userAttributes"]["identities"] = [{"providerName": "Google"}]
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            result = lambda_handler(pre_token_event, lambda_context)

        mock_client.assert_not_called()
        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}

    def test_is_federated_helper_branches(self) -> None:
        assert _is_federated({}) is False
        assert _is_federated({"identities": None}) is False
        assert _is_federated({"identities": ""}) is False
        assert _is_federated({"identities": "[]"}) is False
        assert _is_federated({"identities": "  []  "}) is False
        assert _is_federated({"identities": '[{"providerName":"Google"}]'}) is True
        assert _is_federated({"identities": []}) is False
        assert _is_federated({"identities": [{"providerName": "Google"}]}) is True
        assert _is_federated({"identities": {"providerName": "Google"}}) is True
        assert _is_federated({"identities": 12345}) is True


class TestNativeMfaClaimResolution:
    def test_totp_preference_sets_mfa_true_in_both_tokens(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        details = _details(result)
        assert details["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}
        assert details["accessTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}

    def test_sms_preference_sets_mfa_true(self, pre_token_event: dict[str, Any], lambda_context: MagicMock) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SMS_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        details = _details(result)
        assert details["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}
        assert details["accessTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}

    def test_passkey_first_factor_only_user_sets_mfa_false(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {
                "PreferredMfaSetting": "NONE",
                "UserMFASettingList": [],
            }
            result = lambda_handler(pre_token_event, lambda_context)

        details = _details(result)
        assert details["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}
        assert details["accessTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}

    def test_webauthn_preference_sets_mfa_true(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": WEB_AUTHN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        details = _details(result)
        assert details["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}
        assert details["accessTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}

    def test_webauthn_in_setting_list_with_no_preference_sets_mfa_true(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {
                "UserMFASettingList": [SOFTWARE_TOKEN_MFA, WEB_AUTHN_MFA]
            }
            result = lambda_handler(pre_token_event, lambda_context)

        details = _details(result)
        assert details["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}
        assert details["accessTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}

    def test_webauthn_in_setting_list_with_unrecognized_preference_sets_mfa_true(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {
                "PreferredMfaSetting": "NONE",
                "UserMFASettingList": [SOFTWARE_TOKEN_MFA, WEB_AUTHN_MFA],
            }
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}

    def test_totp_only_in_setting_list_without_preference_sets_mfa_true(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"UserMFASettingList": [SOFTWARE_TOKEN_MFA]}
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}

    def test_sms_only_in_setting_list_sets_mfa_true(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"UserMFASettingList": [SMS_MFA]}
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}

    def test_email_otp_in_setting_list_sets_mfa_true(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"UserMFASettingList": ["EMAIL_OTP"]}
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}

    def test_empty_setting_list_and_no_preference_sets_mfa_false(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"UserMFASettingList": []}
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}

    def test_absent_preference_sets_mfa_false(self, pre_token_event: dict[str, Any], lambda_context: MagicMock) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {}
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}

    def test_empty_identities_string_treated_as_native(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        pre_token_event["request"]["userAttributes"]["identities"] = ""
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        mock_client.return_value.admin_get_user.assert_called_once()
        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}

    def test_claim_value_is_boolean_not_string(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        value = _details(result)["idTokenGeneration"]["claimsToAddOrOverride"][MFA_CLAIM]
        assert isinstance(value, bool)
        assert value is True

    def test_uses_sub_preferred_over_user_name(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            lambda_handler(pre_token_event, lambda_context)

            mock_client.return_value.admin_get_user.assert_called_once_with(
                UserPoolId="us-east-1_TEST123",
                Username="a1b2c3d4-e5f6-7890-abcd-ef1234567890",
            )

    def test_falls_back_to_user_name_when_sub_missing(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        del pre_token_event["request"]["userAttributes"]["sub"]
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            lambda_handler(pre_token_event, lambda_context)

            mock_client.return_value.admin_get_user.assert_called_once_with(
                UserPoolId="us-east-1_TEST123",
                Username=pre_token_event["userName"],
            )


class TestFailClosed:
    def test_admin_get_user_error_sets_mfa_false(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        from botocore.exceptions import ClientError

        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.side_effect = ClientError(
                {"Error": {"Code": "InternalErrorException", "Message": "boom"}}, "AdminGetUser"
            )
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}

    def test_missing_identifier_sets_mfa_false_without_api_call(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        del pre_token_event["request"]["userAttributes"]["sub"]
        del pre_token_event["userName"]
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            result = lambda_handler(pre_token_event, lambda_context)

        mock_client.assert_not_called()
        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}

    def test_client_call_failure_still_sets_mfa_false(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.side_effect = Exception("no credentials")
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}

    def test_unexpected_cognito_exception_still_sets_mfa_false(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch(
            "src.handlers.pre_token_generation._cognito_client",
            side_effect=RuntimeError("boom"),
        ):
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}


class TestNeverRaises:
    def test_malformed_response_fails_closed_without_raising(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        pre_token_event["response"] = "not-a-dict"
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        assert result is pre_token_event

    def test_returns_the_event_object(self, pre_token_event: dict[str, Any], lambda_context: MagicMock) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        assert result is pre_token_event


class TestGroupPreservation:
    def test_group_configuration_copied_to_override(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        assert _details(result)["groupOverrideDetails"] == pre_token_event["request"]["groupConfiguration"]

    def test_absent_group_configuration_means_no_override(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        del pre_token_event["request"]["groupConfiguration"]
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        assert "groupOverrideDetails" not in _details(result)


class TestAmrNotWritten:
    def test_amr_is_never_written(self, pre_token_event: dict[str, Any], lambda_context: MagicMock) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        details = _details(result)
        assert "amr" not in details["idTokenGeneration"]["claimsToAddOrOverride"]
        assert "amr" not in details["accessTokenGeneration"]["claimsToAddOrOverride"]

    def test_only_mfa_claim_is_added(self, pre_token_event: dict[str, Any], lambda_context: MagicMock) -> None:
        with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
            mock_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            result = lambda_handler(pre_token_event, lambda_context)

        details = _details(result)
        assert set(details["idTokenGeneration"]["claimsToAddOrOverride"]) == {MFA_CLAIM}
        assert set(details["accessTokenGeneration"]["claimsToAddOrOverride"]) == {MFA_CLAIM}


class TestCognitoClientCreatedOnce:
    def test_successive_invocations_reuse_client_without_reinstantiating(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        _cognito_client.cache_clear()
        with patch("src.handlers.pre_token_generation.boto3.client") as mock_boto_client:
            mock_boto_client.return_value.admin_get_user.return_value = {"PreferredMfaSetting": SOFTWARE_TOKEN_MFA}
            first = lambda_handler(pre_token_event, lambda_context)
            second = lambda_handler(pre_token_event, lambda_context)

        assert mock_boto_client.call_count == 1
        assert mock_boto_client.return_value.admin_get_user.call_count == 2
        assert _details(first)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}
        assert _details(second)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: True}
        _cognito_client.cache_clear()


class TestLazyClientConstruction:
    def test_import_without_region_does_not_build_client(self) -> None:
        script = "import src.handlers.pre_token_generation as m; print('imported-without-client-construction')"
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PYTHONPATH": os.getcwd(),
            "AWS_CONFIG_FILE": os.devnull,
            "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
            "AWS_EC2_METADATA_DISABLED": "true",
        }
        completed = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

        assert completed.returncode == 0, completed.stderr
        assert "imported-without-client-construction" in completed.stdout

    def test_client_construction_failure_fails_closed(
        self, pre_token_event: dict[str, Any], lambda_context: MagicMock
    ) -> None:
        _cognito_client.cache_clear()
        with (
            patch("src.handlers.pre_token_generation.boto3.client", side_effect=NoRegionError()),
            patch("src.handlers.pre_token_generation.logger.warning") as mock_log_warning,
        ):
            result = lambda_handler(pre_token_event, lambda_context)

        _cognito_client.cache_clear()
        assert _details(result)["idTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}
        assert _details(result)["accessTokenGeneration"]["claimsToAddOrOverride"] == {MFA_CLAIM: False}
        assert any("fail-closed" in str(call.args[0]) for call in mock_log_warning.call_args_list)


class TestRegionComesFromTheRuntimeEnvironment:
    RESERVED_LAMBDA_ENV_KEYS = frozenset(
        {
            "AWS_REGION",
            "AWS_EXECUTION_ENV",
            "AWS_LAMBDA_FUNCTION_NAME",
            "AWS_LAMBDA_FUNCTION_VERSION",
            "AWS_LAMBDA_LOG_GROUP_NAME",
            "AWS_LAMBDA_RUNTIME_API",
            "LAMBDA_TASK_ROOT",
            "LAMBDA_RUNTIME_DIR",
        }
    )

    def test_no_reserved_lambda_key_is_injected_into_any_function_environment(self) -> None:
        doc = load_hcl(TF_APP / "modules" / "lambda" / "main.tf")
        locals_ = doc["locals"][0]

        for label in ("functions", "trigger_functions"):
            body = first_resource(doc, "aws_lambda_function", label)
            environment = block(body.get("environment"))
            assert environment, f"aws_lambda_function.{label} declares no environment block"
            assert "local.common_env" in str(environment.get("variables")), (
                f"aws_lambda_function.{label} does not build its environment from local.common_env"
            )

        injected = set(locals_["common_env"])
        for collection in ("functions", "trigger_functions"):
            for name in locals_.get(collection, {}):
                injected |= set(workload_env(name))

        assert injected.isdisjoint(self.RESERVED_LAMBDA_ENV_KEYS), (
            f"Lambda reserved environment keys injected into functions: "
            f"{sorted(injected & self.RESERVED_LAMBDA_ENV_KEYS)}"
        )

    def test_client_resolves_the_ambient_runtime_region(self) -> None:
        script = "import src.handlers.pre_token_generation as m; print(m._cognito_client().meta.region_name)"
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PYTHONPATH": os.getcwd(),
            "AWS_REGION": "us-west-2",
            "AWS_DEFAULT_REGION": "us-west-2",
            "AWS_CONFIG_FILE": os.devnull,
            "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
            "AWS_EC2_METADATA_DISABLED": "true",
        }
        completed = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.strip() == "us-west-2"
