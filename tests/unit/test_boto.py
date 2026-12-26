from unittest.mock import MagicMock, patch

import pytest

from src.utils.boto import get_cognito_client, get_s3_client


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

    def test_endpoint_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("S3_ENDPOINT", "http://localhost:4566")

        with patch("src.utils.boto.boto3.client") as mock_client:
            mock_client.return_value = MagicMock()

            get_s3_client()

            mock_client.assert_called_once_with("s3", endpoint_url="http://localhost:4566")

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

    @pytest.mark.parametrize(
        "bad_value",
        [
            "localhost:4566",
            "ftp://localhost:4566",
            "http://",
            "",
        ],
    )
    def test_invalid_s3_endpoint_rejected(self, monkeypatch: pytest.MonkeyPatch, bad_value: str) -> None:
        monkeypatch.setenv("S3_ENDPOINT", bad_value)

        with pytest.raises(ValueError, match="S3_ENDPOINT"):
            get_s3_client()

    @pytest.mark.parametrize(
        "bad_value",
        [
            "localhost:4566",
            "ftp://localhost:4566",
            "http://",
            "",
        ],
    )
    def test_invalid_cognito_endpoint_rejected(self, monkeypatch: pytest.MonkeyPatch, bad_value: str) -> None:
        monkeypatch.setenv("COGNITO_ENDPOINT", bad_value)

        with pytest.raises(ValueError, match="COGNITO_ENDPOINT"):
            get_cognito_client()
