from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from botocore.config import Config

from src.utils.boto import (
    _validated_endpoint_override,
    get_cognito_client,
    get_s3_client,
    reset_s3_client,
    validated_endpoint_override,
)
from src.utils.dynamodb import reset_dynamodb_resource


class TestGetCognitoClient:
    def test_default_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("COGNITO_ENDPOINT", raising=False)
        with patch("src.utils.boto.boto3.client") as mock_client:
            mock_client.return_value = MagicMock()
            get_cognito_client()
            mock_client.assert_called_once_with("cognito-idp", endpoint_url=None)

    def test_endpoint_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("COGNITO_ENDPOINT", "http://localhost:4566")
        with patch("src.utils.boto.boto3.client") as mock_client:
            mock_client.return_value = MagicMock()
            get_cognito_client()
            mock_client.assert_called_once_with("cognito-idp", endpoint_url="http://localhost:4566")

    def test_https_endpoint_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("COGNITO_ENDPOINT", "https://cognito-idp.us-east-1.amazonaws.com")
        with patch("src.utils.boto.boto3.client") as mock_client:
            mock_client.return_value = MagicMock()
            get_cognito_client()
            mock_client.assert_called_once_with(
                "cognito-idp", endpoint_url="https://cognito-idp.us-east-1.amazonaws.com"
            )


class TestGetS3Client:
    def test_default_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("S3_ENDPOINT", raising=False)
        with patch("src.utils.boto.boto3.client") as mock_client:
            mock_client.return_value = MagicMock()
            get_s3_client()
            mock_client.assert_called_once_with("s3", endpoint_url=None)

    def test_endpoint_override_uses_sigv4_path_style(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("S3_ENDPOINT", "http://localhost:4566")
        with patch("src.utils.boto.boto3.client") as mock_client:
            mock_client.return_value = MagicMock()
            get_s3_client()
            mock_client.assert_called_once()
            args, kwargs = mock_client.call_args
            assert args == ("s3",)
            assert kwargs["endpoint_url"] == "http://localhost:4566"
            config: Any = kwargs["config"]
            assert isinstance(config, Config)
            assert config.signature_version == "s3v4"
            assert config.s3 == {"addressing_style": "path"}

    def test_override_slot_returned_as_is(self) -> None:
        sentinel_client = object()
        with patch("src.utils.boto.boto3.client") as mock_client:
            assert get_s3_client(sentinel_client) is sentinel_client
            mock_client.assert_not_called()

    def test_override_slot_wins_over_endpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("S3_ENDPOINT", "http://localhost:4566")
        sentinel_client = object()
        with patch("src.utils.boto.boto3.client") as mock_client:
            assert get_s3_client(sentinel_client) is sentinel_client
            mock_client.assert_not_called()

    def test_memoization_cache_key_and_reset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("S3_ENDPOINT", raising=False)
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        monkeypatch.delenv("AWS_REGION", raising=False)
        reset_s3_client()
        with patch("src.utils.boto.boto3.client") as mock_client:
            c1, c2, c3, c4 = MagicMock(), MagicMock(), MagicMock(), MagicMock()
            mock_client.side_effect = [c1, c2, c3, c4]
            assert get_s3_client() is c1
            assert get_s3_client() is c1
            assert mock_client.call_count == 1

            monkeypatch.setenv("AWS_REGION", "us-west-2")
            assert get_s3_client() is c2
            assert mock_client.call_count == 2

            monkeypatch.setenv("S3_ENDPOINT", "http://localhost:4566")
            assert get_s3_client() is c3
            assert mock_client.call_count == 3

            reset_dynamodb_resource()
            assert get_s3_client() is c4
            assert mock_client.call_count == 4
        reset_s3_client()


class TestEndpointOverrideValidation:
    @pytest.mark.parametrize("env_name", ["S3_ENDPOINT", "COGNITO_ENDPOINT"])
    def test_missing_variable_is_not_an_error(self, monkeypatch: pytest.MonkeyPatch, env_name: str) -> None:
        monkeypatch.delenv(env_name, raising=False)
        with patch("src.utils.boto.boto3.client") as mock_client:
            mock_client.return_value = MagicMock()
            if env_name == "S3_ENDPOINT":
                get_s3_client()
            else:
                get_cognito_client()
            assert mock_client.call_args.kwargs["endpoint_url"] is None

    @pytest.mark.parametrize("bad_value", ["localhost:4566", "ftp://localhost:4566", "http://", ""])
    def test_invalid_s3_endpoint_rejected(self, monkeypatch: pytest.MonkeyPatch, bad_value: str) -> None:
        monkeypatch.setenv("S3_ENDPOINT", bad_value)
        with pytest.raises(ValueError, match="S3_ENDPOINT"):
            get_s3_client()

    @pytest.mark.parametrize("bad_value", ["localhost:4566", "ftp://localhost:4566", "http://", ""])
    def test_invalid_cognito_endpoint_rejected(self, monkeypatch: pytest.MonkeyPatch, bad_value: str) -> None:
        monkeypatch.setenv("COGNITO_ENDPOINT", bad_value)
        with pytest.raises(ValueError, match="COGNITO_ENDPOINT"):
            get_cognito_client()


class TestDirectEndpointOverride:
    def test_public_name_and_private_alias_are_same_function(self) -> None:
        assert _validated_endpoint_override is validated_endpoint_override

    @pytest.mark.parametrize("env_name", ["DYNAMODB_ENDPOINT", "SES_ENDPOINT", "S3_ENDPOINT", "COGNITO_ENDPOINT"])
    def test_unset_returns_none(self, monkeypatch: pytest.MonkeyPatch, env_name: str) -> None:
        monkeypatch.delenv(env_name, raising=False)
        assert validated_endpoint_override(env_name) is None

    @pytest.mark.parametrize("env_name", ["DYNAMODB_ENDPOINT", "SES_ENDPOINT"])
    @pytest.mark.parametrize(
        "bad_value",
        [
            "localhost:4566",
            "ftp://localhost:4566",
            "http://",
            "https://",
            "http://:4566",
            "http://[::1",
            "http://example.com",
            "http://169.254.169.254",
            "http://localhost.evil.com",
            "https://example.com?a=1",
            "http://localhost:4566#frag",
            " http://localhost:4566",
            "http://local host:4566",
            "http://localhost:4566\n",
            "http://localhost:4566\r",
            "http://localhost:4566\t",
            "http://localhost:4566\x7f",
            "http://localhost:99999",
            "http://localhost:abc",
        ],
    )
    def test_invalid_overrides_raise_value_error(
        self, monkeypatch: pytest.MonkeyPatch, env_name: str, bad_value: str
    ) -> None:
        monkeypatch.setenv(env_name, bad_value)
        with pytest.raises(ValueError, match=env_name):
            validated_endpoint_override(env_name)

    def test_null_byte_override_raises_value_error(self) -> None:
        with patch("src.utils.boto.os.getenv", return_value="http://localhost:4566\x00"):
            with pytest.raises(ValueError, match="DYNAMODB_ENDPOINT"):
                validated_endpoint_override("DYNAMODB_ENDPOINT")

    @pytest.mark.parametrize(
        "bad_value",
        [
            "http://alice:supersecret@localhost:4566",
            "https://alice:supersecret@example.com",
            "http://alice@localhost:4566",
            "http://:supersecret@localhost:4566",
        ],
    )
    def test_credentials_rejected_without_leaking(self, monkeypatch: pytest.MonkeyPatch, bad_value: str) -> None:
        monkeypatch.setenv("DYNAMODB_ENDPOINT", bad_value)
        with pytest.raises(ValueError, match="DYNAMODB_ENDPOINT") as exc:
            validated_endpoint_override("DYNAMODB_ENDPOINT")
        assert "alice" not in str(exc.value)
        assert "supersecret" not in str(exc.value)

    @pytest.mark.parametrize("env_name", ["DYNAMODB_ENDPOINT", "SES_ENDPOINT"])
    @pytest.mark.parametrize(
        "valid_value",
        [
            "http://localhost:4566",
            "http://LOCALHOST:4566",
            "http://127.0.0.1:4566",
            "http://[::1]:4566",
            "https://dynamodb.us-east-1.amazonaws.com",
        ],
    )
    def test_valid_override_returned(self, monkeypatch: pytest.MonkeyPatch, env_name: str, valid_value: str) -> None:
        monkeypatch.setenv(env_name, valid_value)
        assert validated_endpoint_override(env_name) == valid_value
