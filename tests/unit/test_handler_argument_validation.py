from typing import Any, Dict
from unittest.mock import MagicMock

import pytest

from src.handlers.transfer_profile_ownership import lambda_handler as transfer_profile_ownership
from src.utils.errors import ErrorCode


@pytest.fixture
def ctx() -> MagicMock:
    return MagicMock()


def _event(arguments: Dict[str, Any], *, sub: str = "test-account-123") -> Dict[str, Any]:
    return {"arguments": arguments, "identity": {"sub": sub}}


class TestTransferProfileOwnershipArgumentValidation:
    def test_missing_profile_id_is_invalid_input(self, ctx: MagicMock) -> None:
        result = transfer_profile_ownership(_event({"input": {}}), ctx)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT

    def test_missing_new_owner_account_id_is_invalid_input(self, ctx: MagicMock) -> None:
        result = transfer_profile_ownership(_event({"input": {"profileId": "PROFILE#p1"}}), ctx)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT

    def test_empty_profile_id_is_invalid_input(self, ctx: MagicMock) -> None:
        result = transfer_profile_ownership(_event({"input": {"profileId": "", "newOwnerAccountId": "ACCOUNT#a"}}), ctx)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT

    def test_missing_input_object_is_invalid_input(self, ctx: MagicMock) -> None:
        result = transfer_profile_ownership(_event({}), ctx)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT

    def test_missing_identity_is_unauthorized(self, ctx: MagicMock) -> None:
        event = _event({"input": {"profileId": "PROFILE#p1", "newOwnerAccountId": "ACCOUNT#a"}})
        del event["identity"]
        result = transfer_profile_ownership(event, ctx)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED
