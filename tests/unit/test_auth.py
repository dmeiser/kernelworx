from typing import Any, Dict

import pytest

from src.utils.auth import (
    _is_profile_owner,
    batch_check_profile_access,
    check_profile_access,
    has_mfa,
    is_admin,
    require_admin_mfa,
    require_profile_access,
)
from src.utils.dynamodb import get_dynamodb_resource, tables
from src.utils.errors import AppError, ErrorCode


class TestInternalIsProfileOwner:
    def test_owner_returns_true_unprefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
    ) -> None:
        assert _is_profile_owner(tables.profiles, sample_account_id, sample_profile_id) is True

    def test_owner_returns_true_prefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
    ) -> None:
        assert _is_profile_owner(tables.profiles, f"ACCOUNT#{sample_account_id}", sample_profile_id) is True

    def test_non_owner_returns_false_unprefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        assert _is_profile_owner(tables.profiles, another_account_id, sample_profile_id) is False

    def test_non_owner_returns_false_prefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        assert _is_profile_owner(tables.profiles, f"ACCOUNT#{another_account_id}", sample_profile_id) is False

    def test_nonexistent_caller_returns_false_prefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
    ) -> None:
        assert _is_profile_owner(tables.profiles, "ACCOUNT#nonexistent-caller", sample_profile_id) is False


class TestCheckProfileAccess:
    def test_owner_has_read_access(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
    ) -> None:
        result = check_profile_access(sample_account_id, sample_profile_id, "READ")

        assert result is True

    def test_owner_has_write_access(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
    ) -> None:
        result = check_profile_access(sample_account_id, sample_profile_id, "WRITE")

        assert result is True

    def test_owner_has_read_access_prefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
    ) -> None:
        result = check_profile_access(f"ACCOUNT#{sample_account_id}", sample_profile_id, "READ")

        assert result is True

    def test_owner_has_write_access_prefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
    ) -> None:
        result = check_profile_access(f"ACCOUNT#{sample_account_id}", sample_profile_id, "WRITE")

        assert result is True

    def test_shared_user_with_read_has_access(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is True

    def test_shared_user_without_write_denied(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "WRITE")

        assert result is False

    def test_shared_user_with_read_has_access_prefixed(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        result = check_profile_access(f"ACCOUNT#{another_account_id}", sample_profile_id, "READ")

        assert result is True

    def test_shared_user_without_write_denied_prefixed(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        result = check_profile_access(f"ACCOUNT#{another_account_id}", sample_profile_id, "WRITE")

        assert result is False

    def test_unauthorized_user_denied_both_spellings(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        assert check_profile_access(another_account_id, sample_profile_id, "READ") is False
        assert check_profile_access(f"ACCOUNT#{another_account_id}", sample_profile_id, "READ") is False
        assert check_profile_access("ACCOUNT#nonexistent-caller", sample_profile_id, "READ") is False

    def test_nonexistent_profile_raises_not_found_prefixed(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            check_profile_access(f"ACCOUNT#{sample_account_id}", "PROFILE#nonexistent", "READ")

        assert exc_info.value.error_code == ErrorCode.NOT_FOUND

    def test_user_with_write_only_has_read_access(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["WRITE"],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is True

    def test_shared_user_with_write_has_access(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ", "WRITE"],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "WRITE")

        assert result is True

    def test_case_insensitive_permission_check(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "read")
        assert result is True

        result = check_profile_access(another_account_id, sample_profile_id, "Read")
        assert result is True

        result = check_profile_access(another_account_id, sample_profile_id, "READ")
        assert result is True

    def test_user_without_share_denied(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is False

    def test_nonexistent_profile_raises_not_found(self, dynamodb_table: Any, sample_account_id: str) -> None:
        with pytest.raises(AppError) as exc_info:
            check_profile_access(sample_account_id, "PROFILE#nonexistent", "READ")

        assert exc_info.value.error_code == ErrorCode.NOT_FOUND

    def test_check_profile_access_accepts_raw_profile_id(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
    ) -> None:
        raw_profile_id = sample_profile_id.replace("PROFILE#", "")

        result = check_profile_access(sample_account_id, raw_profile_id, "READ")
        assert result is True

    def test_profile_with_different_owner_denies_access(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
    ) -> None:
        profile_id = "PROFILE#other-owner-profile"
        other_owner = "other-owner-account"
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": other_owner,
                "profileId": profile_id,
                "sellerName": "Other Owner's Profile",
                "createdAt": "2025-01-01T00:00:00+00:00",
            }
        )

        result = check_profile_access(sample_account_id, profile_id, "READ")

        assert result is False

    def test_shared_user_with_dict_format_permissions(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": [{"S": "READ"}],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is True

    def test_shared_user_with_non_list_permissions(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": {"READ": True},
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is False

    def test_shared_user_with_mixed_permission_formats(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["WRITE", {"S": "READ"}],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is True

    def test_shared_user_with_write_only_for_write_request(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["WRITE"],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "WRITE")

        assert result is True

    def test_shared_user_with_read_only_denied_write(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "WRITE")

        assert result is False

    def test_shared_user_with_empty_permissions_list(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": [],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is False

    def test_shared_user_with_dict_permission_without_s_key(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": [{"N": "123"}],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is False

    def test_stale_share_after_ownership_transfer_denied(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        sample_account_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
                "ownerAccountId": f"ACCOUNT#{sample_account_id}",
            }
        )
        dynamodb_table.delete_item(
            Key={"ownerAccountId": f"ACCOUNT#{sample_account_id}", "profileId": sample_profile_id}
        )
        new_owner_id = "new-owner-account"
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{new_owner_id}",
                "profileId": sample_profile_id,
                "sellerName": "Transferred Profile",
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is False

    def test_share_without_owner_account_id_allowed_for_backward_compat(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is True

    def test_share_without_owner_account_id_denied_when_profile_missing(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        another_account_id: str,
    ) -> None:
        missing_profile_id = "PROFILE#missing-profile"
        shares_table.put_item(
            Item={
                "profileId": missing_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        with pytest.raises(AppError) as exc_info:
            check_profile_access(another_account_id, missing_profile_id, "READ")

        assert exc_info.value.error_code == ErrorCode.NOT_FOUND

    def test_owner_check_uses_consistent_read(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
        monkeypatch: Any,
    ) -> None:
        import src.utils.auth as auth_module

        original_get_item = auth_module.tables.profiles.get_item
        calls: list[Dict[str, Any]] = []

        def wrapped_get_item(**kwargs: Any) -> Dict[str, Any]:
            calls.append(kwargs)
            return original_get_item(**kwargs)

        monkeypatch.setattr(auth_module.tables.profiles, "get_item", wrapped_get_item)

        result = check_profile_access(sample_account_id, sample_profile_id, "READ")

        assert result is True
        owner_call = next(c for c in calls if c.get("Key", {}).get("ownerAccountId") == f"ACCOUNT#{sample_account_id}")
        assert owner_call.get("ConsistentRead") is True

    def test_share_validation_uses_consistent_read(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        sample_account_id: str,
        another_account_id: str,
        monkeypatch: Any,
    ) -> None:
        import src.utils.auth as auth_module

        original_profile_get_item = auth_module.tables.profiles.get_item
        original_share_get_item = auth_module.tables.shares.get_item
        profile_calls: list[Dict[str, Any]] = []
        share_calls: list[Dict[str, Any]] = []

        def wrapped_profile_get_item(**kwargs: Any) -> Dict[str, Any]:
            profile_calls.append(kwargs)
            return original_profile_get_item(**kwargs)

        def wrapped_share_get_item(**kwargs: Any) -> Dict[str, Any]:
            share_calls.append(kwargs)
            return original_share_get_item(**kwargs)

        monkeypatch.setattr(auth_module.tables.profiles, "get_item", wrapped_profile_get_item)
        monkeypatch.setattr(auth_module.tables.shares, "get_item", wrapped_share_get_item)

        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
                "ownerAccountId": f"ACCOUNT#{sample_account_id}",
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "READ")

        assert result is True
        assert len(share_calls) == 1
        assert share_calls[0].get("ConsistentRead") is True
        validation_call = next(
            c
            for c in profile_calls
            if c.get("Key", {}).get("profileId") == sample_profile_id
            and c.get("Key", {}).get("ownerAccountId") == f"ACCOUNT#{sample_account_id}"
        )
        assert validation_call.get("ConsistentRead") is True


class TestBatchCheckProfileAccess:
    def test_batch_owner_and_shared_access(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        sample_account_id: str,
        another_account_id: str,
    ) -> None:
        shared_profile_id = "PROFILE#shared-profile"
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{another_account_id}",
                "profileId": shared_profile_id,
                "sellerName": "Shared Profile",
            }
        )
        shares_table.put_item(
            Item={
                "profileId": shared_profile_id,
                "targetAccountId": f"ACCOUNT#{sample_account_id}",
                "permissions": ["READ"],
            }
        )

        result = batch_check_profile_access(
            sample_account_id,
            [sample_profile_id, shared_profile_id, "PROFILE#no-access"],
        )

        assert sample_profile_id in result
        assert shared_profile_id in result
        assert "PROFILE#no-access" not in result

    def test_batch_write_permission_filtering(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        read_result = batch_check_profile_access(another_account_id, [sample_profile_id], "READ")
        assert sample_profile_id in read_result

        with pytest.raises(AppError) as exc_info:
            batch_check_profile_access(another_account_id, [sample_profile_id], "WRITE")

        assert exc_info.value.error_code == ErrorCode.FORBIDDEN
        assert "WRITE" in str(exc_info.value)
        assert sample_profile_id in str(exc_info.value)

    def test_batch_empty_input(self, dynamodb_table: Any) -> None:
        result = batch_check_profile_access("any-account", [])

        assert result == set()

    def test_batch_ignores_duplicates(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        sample_account_id: str,
    ) -> None:
        result = batch_check_profile_access(
            sample_account_id,
            [sample_profile_id, sample_profile_id, sample_profile_id],
        )

        assert result == {sample_profile_id}

    def test_batch_ownership_keys_chunked_at_100(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_ids: list[str] = []
        for n in range(150):
            profile_id = f"PROFILE#owner-chunk-{n:03d}"
            dynamodb_table.put_item(
                Item={
                    "ownerAccountId": f"ACCOUNT#{sample_account_id}",
                    "profileId": profile_id,
                }
            )
            profile_ids.append(profile_id)

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        batch_sizes: list[int] = []

        def patched_batch_get_item(RequestItems: Dict[str, Any]) -> Dict[str, Any]:
            for spec in RequestItems.values():
                batch_sizes.append(len(spec.get("Keys", [])))
            return original_batch_get_item(RequestItems=RequestItems)

        monkeypatch.setattr(resource, "batch_get_item", patched_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)

        result = batch_check_profile_access(sample_account_id, profile_ids)

        assert len(result) == 150
        assert max(batch_sizes) <= 100
        assert sum(batch_sizes) == 150

    def test_batch_share_keys_chunked_at_100(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_account_id: str,
        another_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_ids: list[str] = []
        for n in range(150):
            profile_id = f"PROFILE#share-chunk-{n:03d}"
            dynamodb_table.put_item(
                Item={
                    "ownerAccountId": f"ACCOUNT#{another_account_id}",
                    "profileId": profile_id,
                }
            )
            shares_table.put_item(
                Item={
                    "profileId": profile_id,
                    "targetAccountId": f"ACCOUNT#{sample_account_id}",
                    "permissions": ["READ"],
                }
            )
            profile_ids.append(profile_id)

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        shares_table_name = shares_table.table_name
        batch_sizes: list[int] = []

        def patched_batch_get_item(RequestItems: Dict[str, Any]) -> Dict[str, Any]:
            for table_name, spec in RequestItems.items():
                if table_name == shares_table_name:
                    batch_sizes.append(len(spec.get("Keys", [])))
            return original_batch_get_item(RequestItems=RequestItems)

        monkeypatch.setattr(resource, "batch_get_item", patched_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)

        result = batch_check_profile_access(sample_account_id, profile_ids)

        assert len(result) == 150
        assert max(batch_sizes) <= 100
        assert sum(batch_sizes) == 150

    def test_batch_retries_unprocessed_ownership_keys(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_ids: list[str] = []
        for n in range(5):
            profile_id = f"PROFILE#unproc-owner-{n}"
            dynamodb_table.put_item(
                Item={
                    "ownerAccountId": f"ACCOUNT#{sample_account_id}",
                    "profileId": profile_id,
                }
            )
            profile_ids.append(profile_id)

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        profiles_table_name = dynamodb_table.table_name
        call_count = 0

        def patched_batch_get_item(RequestItems: Dict[str, Any]) -> Dict[str, Any]:
            nonlocal call_count
            table_name = next(iter(RequestItems))
            if table_name == profiles_table_name:
                call_count += 1
                if call_count == 1:
                    keys = RequestItems[table_name]["Keys"]
                    return {
                        "Responses": {table_name: []},
                        "UnprocessedKeys": {table_name: {"Keys": keys}},
                    }
            return original_batch_get_item(RequestItems=RequestItems)

        monkeypatch.setattr(resource, "batch_get_item", patched_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)
        monkeypatch.setattr("time.sleep", lambda _seconds: None)

        result = batch_check_profile_access(sample_account_id, profile_ids)

        assert result == set(profile_ids)
        assert call_count == 2

    def test_batch_retries_unprocessed_share_keys(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_account_id: str,
        another_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_ids: list[str] = []
        for n in range(5):
            profile_id = f"PROFILE#unproc-share-{n}"
            dynamodb_table.put_item(
                Item={
                    "ownerAccountId": f"ACCOUNT#{another_account_id}",
                    "profileId": profile_id,
                }
            )
            shares_table.put_item(
                Item={
                    "profileId": profile_id,
                    "targetAccountId": f"ACCOUNT#{sample_account_id}",
                    "permissions": ["READ"],
                }
            )
            profile_ids.append(profile_id)

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        shares_table_name = shares_table.table_name
        share_call_count = 0

        def patched_batch_get_item(RequestItems: Dict[str, Any]) -> Dict[str, Any]:
            nonlocal share_call_count
            table_name = next(iter(RequestItems))
            if table_name == shares_table_name:
                share_call_count += 1
                if share_call_count == 1:
                    keys = RequestItems[table_name]["Keys"]
                    return {
                        "Responses": {table_name: []},
                        "UnprocessedKeys": {table_name: {"Keys": keys}},
                    }
            return original_batch_get_item(RequestItems=RequestItems)

        monkeypatch.setattr(resource, "batch_get_item", patched_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)
        monkeypatch.setattr("time.sleep", lambda _seconds: None)

        result = batch_check_profile_access(sample_account_id, profile_ids)

        assert result == set(profile_ids)
        assert share_call_count == 2

    def test_batch_raises_when_ownership_unprocessed_exhausted(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_ids: list[str] = []
        for n in range(3):
            profile_id = f"PROFILE#unproc-owner-exhausted-{n}"
            dynamodb_table.put_item(
                Item={
                    "ownerAccountId": f"ACCOUNT#{sample_account_id}",
                    "profileId": profile_id,
                }
            )
            profile_ids.append(profile_id)

        resource = get_dynamodb_resource()

        def patched_batch_get_item(RequestItems: Dict[str, Any]) -> Dict[str, Any]:
            table_name = next(iter(RequestItems))
            keys = RequestItems[table_name]["Keys"]
            return {
                "Responses": {table_name: []},
                "UnprocessedKeys": {table_name: {"Keys": keys}},
            }

        monkeypatch.setattr(resource, "batch_get_item", patched_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)
        monkeypatch.setattr("time.sleep", lambda _seconds: None)

        with pytest.raises(AppError) as exc_info:
            batch_check_profile_access(sample_account_id, profile_ids)

        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_batch_raises_when_share_unprocessed_exhausted(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_account_id: str,
        another_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_ids: list[str] = []
        for n in range(3):
            profile_id = f"PROFILE#unproc-share-exhausted-{n}"
            dynamodb_table.put_item(
                Item={
                    "ownerAccountId": f"ACCOUNT#{another_account_id}",
                    "profileId": profile_id,
                }
            )
            shares_table.put_item(
                Item={
                    "profileId": profile_id,
                    "targetAccountId": f"ACCOUNT#{sample_account_id}",
                    "permissions": ["READ"],
                }
            )
            profile_ids.append(profile_id)

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        shares_table_name = shares_table.table_name

        def patched_batch_get_item(RequestItems: Dict[str, Any]) -> Dict[str, Any]:
            table_name = next(iter(RequestItems))
            keys = RequestItems[table_name]["Keys"]
            if table_name == shares_table_name:
                return {
                    "Responses": {table_name: []},
                    "UnprocessedKeys": {table_name: {"Keys": keys}},
                }
            return original_batch_get_item(RequestItems=RequestItems)

        monkeypatch.setattr(resource, "batch_get_item", patched_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)
        monkeypatch.setattr("time.sleep", lambda _seconds: None)

        with pytest.raises(AppError) as exc_info:
            batch_check_profile_access(sample_account_id, profile_ids)

        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_batch_owned_item_missing_profile_id_is_ignored(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_id = "PROFILE#missing-owned-id"
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{sample_account_id}",
                "profileId": profile_id,
            }
        )

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        profiles_table_name = dynamodb_table.table_name

        def patched_batch_get_item(RequestItems: Dict[str, Any]) -> Dict[str, Any]:
            table_name = next(iter(RequestItems))
            if table_name == profiles_table_name:
                return {
                    "Responses": {
                        table_name: [
                            {"ownerAccountId": f"ACCOUNT#{sample_account_id}", "profileId": profile_id},
                            {"ownerAccountId": f"ACCOUNT#{sample_account_id}"},
                        ]
                    },
                    "UnprocessedKeys": {},
                }
            return original_batch_get_item(RequestItems=RequestItems)

        monkeypatch.setattr(resource, "batch_get_item", patched_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)

        result = batch_check_profile_access(sample_account_id, [profile_id])

        assert result == {profile_id}

    def test_batch_share_item_missing_profile_id_is_ignored(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_account_id: str,
        another_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_id = "PROFILE#missing-share-id"

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        shares_table_name = shares_table.table_name

        def patched_batch_get_item(RequestItems: Dict[str, Any]) -> Dict[str, Any]:
            table_name = next(iter(RequestItems))
            if table_name == shares_table_name:
                return {
                    "Responses": {
                        table_name: [
                            {
                                "targetAccountId": f"ACCOUNT#{sample_account_id}",
                                "permissions": ["READ"],
                            }
                        ]
                    },
                    "UnprocessedKeys": {},
                }
            return original_batch_get_item(RequestItems=RequestItems)

        monkeypatch.setattr(resource, "batch_get_item", patched_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)

        result = batch_check_profile_access(sample_account_id, [profile_id])

        assert result == set()

    @pytest.mark.parametrize("required_permission", ["READ", "WRITE"])
    def test_batch_stale_share_after_ownership_transfer_is_dropped(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_account_id: str,
        another_account_id: str,
        required_permission: str,
    ) -> None:
        profile_id = "PROFILE#batch-transfer-profile"
        original_owner = sample_account_id
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{original_owner}",
                "profileId": profile_id,
                "sellerName": "Batch Transfer Profile",
            }
        )
        shares_table.put_item(
            Item={
                "profileId": profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
                "ownerAccountId": f"ACCOUNT#{original_owner}",
            }
        )
        dynamodb_table.delete_item(Key={"ownerAccountId": f"ACCOUNT#{original_owner}", "profileId": profile_id})
        new_owner_id = "batch-new-owner"
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{new_owner_id}",
                "profileId": profile_id,
                "sellerName": "Batch Transferred Profile",
            }
        )

        assert batch_check_profile_access(another_account_id, [profile_id], required_permission) == set()

    def test_batch_uses_extra_profile_read_to_validate_shares(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_account_id: str,
        another_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_id = "PROFILE#validated-share-profile"
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{another_account_id}",
                "profileId": profile_id,
                "sellerName": "Validated Share Profile",
            }
        )
        shares_table.put_item(
            Item={
                "profileId": profile_id,
                "targetAccountId": f"ACCOUNT#{sample_account_id}",
                "permissions": ["READ"],
                "ownerAccountId": f"ACCOUNT#{another_account_id}",
            }
        )

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        call_count = 0

        def counted_batch_get_item(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            nonlocal call_count
            call_count += 1
            return original_batch_get_item(*args, **kwargs)

        monkeypatch.setattr(resource, "batch_get_item", counted_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)

        result = batch_check_profile_access(sample_account_id, [profile_id])

        assert profile_id in result
        assert call_count == 3

    def test_batch_validated_profile_item_missing_profile_id_is_ignored(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_account_id: str,
        another_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_id = "PROFILE#missing-validated-id"
        profiles_table_name = dynamodb_table.table_name
        shares_table.put_item(
            Item={
                "profileId": profile_id,
                "targetAccountId": f"ACCOUNT#{sample_account_id}",
                "permissions": ["READ"],
                "ownerAccountId": f"ACCOUNT#{another_account_id}",
            }
        )

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item

        def patched_batch_get_item(RequestItems: Dict[str, Any]) -> Dict[str, Any]:
            for table_name in RequestItems:
                if table_name == profiles_table_name:
                    return {
                        "Responses": {table_name: [{"ownerAccountId": f"ACCOUNT#{another_account_id}"}]},
                        "UnprocessedKeys": {},
                    }
            return original_batch_get_item(RequestItems=RequestItems)

        monkeypatch.setattr(resource, "batch_get_item", patched_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)

        result = batch_check_profile_access(sample_account_id, [profile_id])

        assert result == set()

    def test_batch_share_without_owner_account_id_denied_when_profile_missing(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_account_id: str,
    ) -> None:
        missing_profile_id = "PROFILE#batch-missing-profile"
        shares_table.put_item(
            Item={
                "profileId": missing_profile_id,
                "targetAccountId": f"ACCOUNT#{sample_account_id}",
                "permissions": ["READ"],
            }
        )

        result = batch_check_profile_access(sample_account_id, [missing_profile_id])

        assert missing_profile_id not in result

    def test_batch_owned_check_uses_consistent_read(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
        monkeypatch: Any,
    ) -> None:
        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        calls: list[Dict[str, Any]] = []

        def wrapped_batch_get_item(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            request_items = kwargs.get("RequestItems") or (args[0] if args else {})
            calls.append(request_items)
            return original_batch_get_item(*args, **kwargs)

        monkeypatch.setattr(resource, "batch_get_item", wrapped_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)

        result = batch_check_profile_access(sample_account_id, [sample_profile_id])

        assert result == {sample_profile_id}
        profiles_table_name = dynamodb_table.table_name
        owner_request = next(req for req in calls if profiles_table_name in req)
        assert owner_request[profiles_table_name].get("ConsistentRead") is True

    def test_batch_share_check_uses_consistent_read(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        sample_account_id: str,
        another_account_id: str,
        monkeypatch: Any,
    ) -> None:
        profile_id = "PROFILE#consistent-read-share-profile"
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{another_account_id}",
                "profileId": profile_id,
                "sellerName": "Consistent Read Share Profile",
            }
        )
        shares_table.put_item(
            Item={
                "profileId": profile_id,
                "targetAccountId": f"ACCOUNT#{sample_account_id}",
                "permissions": ["READ"],
                "ownerAccountId": f"ACCOUNT#{another_account_id}",
            }
        )

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        calls: list[Dict[str, Any]] = []

        def wrapped_batch_get_item(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            request_items = kwargs.get("RequestItems") or (args[0] if args else {})
            calls.append(request_items)
            return original_batch_get_item(*args, **kwargs)

        monkeypatch.setattr(resource, "batch_get_item", wrapped_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)

        result = batch_check_profile_access(sample_account_id, [profile_id])

        assert result == {profile_id}
        profiles_table_name = dynamodb_table.table_name
        shares_table_name = shares_table.table_name
        share_request = next(req for req in calls if shares_table_name in req)
        validation_request = next(
            req
            for req in calls
            if profiles_table_name in req
            and req[profiles_table_name]["Keys"][0].get("ownerAccountId") == f"ACCOUNT#{another_account_id}"
        )
        assert share_request[shares_table_name].get("ConsistentRead") is True
        assert validation_request[profiles_table_name].get("ConsistentRead") is True

    def test_batch_default_drops_missing_profile_while_single_check_raises(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
    ) -> None:
        missing_profile_id = "PROFILE#batch-dropped-profile"

        with pytest.raises(AppError) as exc_info:
            check_profile_access(sample_account_id, missing_profile_id)
        assert exc_info.value.error_code == ErrorCode.NOT_FOUND

        assert batch_check_profile_access(sample_account_id, [missing_profile_id]) == set()

    def test_batch_drops_missing_profile_while_returning_accessible(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        sample_account_id: str,
    ) -> None:
        result = batch_check_profile_access(sample_account_id, [sample_profile_id, "PROFILE#gone-profile"])

        assert result == {sample_profile_id}

    def test_batch_drops_existing_profiles_the_caller_is_not_shared_with(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        sample_account_id: str,
        another_account_id: str,
    ) -> None:
        unshared_profile_id = "PROFILE#existing-not-shared"
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{another_account_id}",
                "profileId": unshared_profile_id,
                "sellerName": "Not Shared",
            }
        )

        result = batch_check_profile_access(sample_account_id, [sample_profile_id, unshared_profile_id])

        assert result == {sample_profile_id}

    def test_batch_raises_forbidden_for_read_share_when_write_requested(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_account_id: str,
        another_account_id: str,
    ) -> None:
        profile_id = "PROFILE#read-only-share"
        dynamodb_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{another_account_id}",
                "profileId": profile_id,
                "sellerName": "Read Only Share",
            }
        )
        shares_table.put_item(
            Item={
                "profileId": profile_id,
                "targetAccountId": f"ACCOUNT#{sample_account_id}",
                "permissions": ["READ"],
                "ownerAccountId": f"ACCOUNT#{another_account_id}",
            }
        )

        with pytest.raises(AppError) as exc_info:
            batch_check_profile_access(sample_account_id, [profile_id], "WRITE")

        assert exc_info.value.error_code == ErrorCode.FORBIDDEN
        assert profile_id in str(exc_info.value)

    def test_batch_skips_existence_check_when_all_accessible(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        sample_account_id: str,
        monkeypatch: Any,
    ) -> None:
        table = tables.profiles
        original_query = table.query
        queries: list[Dict[str, Any]] = []

        def wrapped_query(**kwargs: Any) -> Dict[str, Any]:
            queries.append(kwargs)
            return original_query(**kwargs)

        monkeypatch.setattr(table, "query", wrapped_query)

        result = batch_check_profile_access(sample_account_id, [sample_profile_id])

        assert result == {sample_profile_id}
        assert queries == []

    def test_batch_check_with_prefixed_caller_id(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        sample_account_id: str,
        another_account_id: str,
    ) -> None:
        result = batch_check_profile_access(
            f"ACCOUNT#{sample_account_id}",
            [sample_profile_id, "PROFILE#nonexistent"],
        )
        assert result == {sample_profile_id}

        result_unowned = batch_check_profile_access(
            f"ACCOUNT#{another_account_id}",
            [sample_profile_id],
        )
        assert result_unowned == set()

        result_nonexistent = batch_check_profile_access(
            "ACCOUNT#nonexistent-caller",
            [sample_profile_id],
        )
        assert result_nonexistent == set()


class TestRequireProfileAccess:
    def test_owner_allowed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
    ) -> None:
        require_profile_access(sample_account_id, sample_profile_id, "READ")

    def test_shared_user_allowed(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        require_profile_access(another_account_id, sample_profile_id, "READ")

    def test_unauthorized_user_raises_forbidden(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            require_profile_access(another_account_id, sample_profile_id, "READ")

        assert exc_info.value.error_code == ErrorCode.FORBIDDEN

    def test_owner_allowed_prefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_account_id: str,
        sample_profile_id: str,
    ) -> None:
        require_profile_access(f"ACCOUNT#{sample_account_id}", sample_profile_id, "READ")
        require_profile_access(f"ACCOUNT#{sample_account_id}", sample_profile_id, "WRITE")

    def test_shared_user_allowed_prefixed(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )
        require_profile_access(f"ACCOUNT#{another_account_id}", sample_profile_id, "READ")

    def test_unauthorized_user_raises_forbidden_prefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            require_profile_access(f"ACCOUNT#{another_account_id}", sample_profile_id, "READ")

        assert exc_info.value.error_code == ErrorCode.FORBIDDEN

    def test_nonexistent_caller_raises_forbidden_prefixed(
        self,
        dynamodb_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
    ) -> None:
        with pytest.raises(AppError) as exc_info:
            require_profile_access("ACCOUNT#nonexistent-caller", sample_profile_id, "READ")

        assert exc_info.value.error_code == ErrorCode.FORBIDDEN


class TestIsAdmin:
    def test_admin_group_in_jwt_returns_true(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["ADMIN"],
                    "sub": "test-user-123",
                }
            }
        }

        result = is_admin(event)

        assert result is True

    def test_admin_group_as_string_returns_true(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": "ADMIN",
                    "sub": "test-user-123",
                }
            }
        }

        result = is_admin(event)

        assert result is True

    def test_no_admin_group_returns_false(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["USER"],
                    "sub": "test-user-123",
                }
            }
        }

        result = is_admin(event)

        assert result is False

    def test_empty_groups_returns_false(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": [],
                    "sub": "test-user-123",
                }
            }
        }

        result = is_admin(event)

        assert result is False

    def test_missing_groups_claim_returns_false(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "sub": "test-user-123",
                }
            }
        }

        result = is_admin(event)

        assert result is False

    def test_missing_identity_returns_false(self) -> None:
        event: Dict[str, Any] = {}

        result = is_admin(event)

        assert result is False

    def test_none_event_returns_false(self) -> None:
        result = is_admin(None)  # type: ignore[arg-type]

        assert result is False

    def test_non_dict_event_returns_false(self) -> None:
        result = is_admin("not-an-event")  # type: ignore[arg-type]

        assert result is False

    def test_non_dict_identity_returns_false(self) -> None:
        event: Dict[str, Any] = {
            "identity": "not-a-dict",
        }

        result = is_admin(event)

        assert result is False

    def test_non_dict_claims_returns_false(self) -> None:
        event: Dict[str, Any] = {
            "identity": {
                "claims": "not-a-dict",
            }
        }

        result = is_admin(event)

        assert result is False

    def test_groups_unexpected_type_returns_false(self) -> None:
        event: Dict[str, Any] = {
            "identity": {
                "claims": {
                    "cognito:groups": 123,
                }
            }
        }

        result = is_admin(event)

        assert result is False

    def test_unexpected_error_propagates(self) -> None:

        class BrokenDict(dict):  # type: ignore[type-arg]
            def get(self, key: str, default: Any = None) -> Any:
                raise RuntimeError("boom")

        event: Dict[str, Any] = {
            "identity": {
                "claims": BrokenDict(),
            }
        }

        with pytest.raises(RuntimeError, match="boom"):
            is_admin(event)


class TestHasMfa:
    def test_mfa_claim_true_returns_true(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": True,
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is True

    def test_mfa_claim_true_with_amr_returns_true(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": True,
                    "amr": ["password"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is True

    def test_mfa_claim_true_with_pwd_amr_returns_true(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": True,
                    "amr": ["pwd"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is True

    def test_mfa_claim_true_with_webauthn_amr_returns_true(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": True,
                    "amr": ["webauthn"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is True

    def test_mfa_claim_false_returns_false(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": False,
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_mfa_claim_false_with_pwd_amr_rejected(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": False,
                    "amr": ["pwd"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_mfa_claim_false_with_mfa_amr_rejected(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": False,
                    "amr": ["mfa"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_mfa_claim_false_with_webauthn_amr_rejected(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": False,
                    "amr": ["webauthn"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_mfa_claim_false_with_federated_amr_rejected(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": False,
                    "amr": ["accounts.google.com"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_missing_mfa_claim_with_pwd_amr_rejected(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "amr": ["pwd"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_missing_mfa_claim_with_mfa_amr_rejected(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "amr": ["mfa"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_missing_mfa_claim_with_webauthn_amr_rejected(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "amr": ["webauthn"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_missing_mfa_claim_with_federated_amr_rejected(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "amr": ["Google", "accounts.google.com"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_mfa_claim_string_true_returns_false(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "mfa": "true",
                    "amr": ["password"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_missing_mfa_claim_returns_false(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["ADMIN"],
                    "sub": "test-user-123",
                }
            }
        }

        result = has_mfa(event)

        assert result is False

    def test_missing_identity_returns_false(self) -> None:
        event: Dict[str, Any] = {}

        result = has_mfa(event)

        assert result is False

    def test_none_event_returns_false(self) -> None:
        result = has_mfa(None)  # type: ignore[arg-type]

        assert result is False

    def test_non_dict_event_returns_false(self) -> None:
        result = has_mfa("not-an-event")  # type: ignore[arg-type]

        assert result is False

    def test_non_dict_identity_returns_false(self) -> None:
        event: Dict[str, Any] = {
            "identity": "not-a-dict",
        }

        result = has_mfa(event)

        assert result is False

    def test_non_dict_claims_returns_false(self) -> None:
        event: Dict[str, Any] = {
            "identity": {
                "claims": "not-a-dict",
            }
        }

        result = has_mfa(event)

        assert result is False


class TestRequireAdminMfa:
    def test_admin_with_injected_mfa_passes(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["ADMIN"],
                    "mfa": True,
                    "sub": "admin-123",
                }
            }
        }

        require_admin_mfa(event)

    def test_admin_without_mfa_raises_forbidden(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["ADMIN"],
                    "sub": "admin-123",
                }
            }
        }

        with pytest.raises(AppError) as exc_info:
            require_admin_mfa(event)

        assert exc_info.value.error_code == ErrorCode.MFA_REQUIRED
        assert exc_info.value.message == "MFA required"

    def test_admin_with_mfa_false_and_amr_mfa_raises_forbidden(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["ADMIN"],
                    "mfa": False,
                    "amr": ["mfa"],
                    "sub": "admin-123",
                }
            }
        }

        with pytest.raises(AppError) as exc_info:
            require_admin_mfa(event)

        assert exc_info.value.error_code == ErrorCode.MFA_REQUIRED
        assert exc_info.value.message == "MFA required"

    def test_admin_with_amr_pwd_only_raises_forbidden(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["ADMIN"],
                    "amr": ["pwd"],
                    "sub": "admin-123",
                }
            }
        }

        with pytest.raises(AppError) as exc_info:
            require_admin_mfa(event)

        assert exc_info.value.error_code == ErrorCode.MFA_REQUIRED
        assert exc_info.value.message == "MFA required"

    def test_admin_with_amr_webauthn_only_raises_forbidden(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["ADMIN"],
                    "amr": ["webauthn"],
                    "sub": "admin-123",
                }
            }
        }

        with pytest.raises(AppError) as exc_info:
            require_admin_mfa(event)

        assert exc_info.value.error_code == ErrorCode.MFA_REQUIRED
        assert exc_info.value.message == "MFA required"

    def test_admin_with_federated_amr_and_mfa_false_raises_forbidden(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["ADMIN"],
                    "mfa": False,
                    "amr": ["accounts.google.com"],
                    "sub": "admin-123",
                }
            }
        }

        with pytest.raises(AppError) as exc_info:
            require_admin_mfa(event)

        assert exc_info.value.error_code == ErrorCode.MFA_REQUIRED
        assert exc_info.value.message == "MFA required"

    def test_non_admin_raises_forbidden_admin_access_required(self) -> None:
        event = {
            "identity": {
                "claims": {
                    "cognito:groups": ["USER"],
                    "mfa": True,
                    "sub": "user-123",
                }
            }
        }

        with pytest.raises(AppError) as exc_info:
            require_admin_mfa(event)

        assert exc_info.value.error_code == ErrorCode.FORBIDDEN
        assert exc_info.value.message == "Admin access required"


class TestHasRequiredPermissionEdgeCases:
    def test_invalid_permission_returns_false(
        self,
        dynamodb_table: Any,
        shares_table: Any,
        sample_profile: Any,
        sample_profile_id: str,
        another_account_id: str,
    ) -> None:
        shares_table.put_item(
            Item={
                "profileId": sample_profile_id,
                "targetAccountId": f"ACCOUNT#{another_account_id}",
                "permissions": ["READ"],
            }
        )

        result = check_profile_access(another_account_id, sample_profile_id, "INVALID_PERMISSION")

        assert result is False
