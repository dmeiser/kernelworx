from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.utils.show_sell_lane_ids import generate_run_id
from tests.e2e.utils.show_sell_lane_provisioning import (
    GLOBAL_ADMIN_GROUP,
    LANE_PERSONAS,
    LaneAccount,
    LaneProvisioningError,
    PoolMode,
    SecretLeakError,
    SharePermission,
    assert_no_global_admin,
    authenticate_lane_sessions,
    build_lane_specs,
    generate_strong_password,
    load_credentials_from_env,
    load_credentials_from_secrets_file,
    provision_lane_pool,
    provision_pool_before_workers,
    scan_for_secrets,
    setup_revocable_share,
)


class _UsernameExistsError(Exception):
    def __init__(self, message: str = "User already exists") -> None:
        super().__init__(message)
        self.response = {"Error": {"Code": "UsernameExistsException"}}


class _FakeCognitoClient:
    def __init__(
        self,
        *,
        existing: set[str] | None = None,
        groups: dict[str, list[str]] | None = None,
        create_error: Exception | None = None,
    ) -> None:
        self.existing = set(existing or ())
        self.groups = {key: list(value) for key, value in (groups or {}).items()}
        self.create_error = create_error
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def admin_create_user(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("admin_create_user", kwargs))
        if self.create_error is not None:
            raise self.create_error
        username = kwargs["Username"]
        if username in self.existing:
            raise _UsernameExistsError(f"{username} exists")
        self.existing.add(username)
        return {"User": {"Username": username, "UserStatus": "FORCE_CHANGE_PASSWORD"}}

    def admin_set_user_password(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("admin_set_user_password", kwargs))
        return {}

    def admin_update_user_attributes(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("admin_update_user_attributes", kwargs))
        return {}

    def admin_list_groups_for_user(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("admin_list_groups_for_user", kwargs))
        names = self.groups.get(kwargs["Username"], [])
        return {"Groups": [{"GroupName": name} for name in names]}


def _build_credentials(pool_mode: PoolMode, lane_count: int = 4, run_id: str | None = None) -> dict[str, str]:
    specs = build_lane_specs(lane_count=lane_count, pool_mode=pool_mode, run_id=run_id)
    return {acct.username: generate_strong_password() for lane in specs.values() for acct in lane.accounts.values()}


class TestAuthenticationAndProvisioning:
    def test_persistent_dev_pool_provisions_all_five_personas_with_display_names(self) -> None:
        cognito = _FakeCognitoClient()
        credentials = _build_credentials(PoolMode.PERSISTENT_DEV, lane_count=4)

        pool = provision_lane_pool(
            cognito_client=cognito,
            user_pool_id="us-east-1_Pool123",
            credentials=credentials,
            lane_count=4,
            pool_mode=PoolMode.PERSISTENT_DEV,
        )

        assert pool.provisioned_before_workers is True
        assert sorted(pool.lanes.keys()) == ["L01", "L02", "L03", "L04"]
        lane1 = pool.lanes["L01"]
        assert tuple(lane1.accounts.keys()) == LANE_PERSONAS
        assert lane1.accounts["alex"].username == "ss-lane-01-alex@example.com"
        assert lane1.accounts["alex"].display_name == "Alex Kernel L01"
        assert lane1.accounts["casey"].display_name == "Casey Kernel L01"
        assert lane1.accounts["morgan"].display_name == "Morgan Parent L01"
        assert lane1.accounts["riley"].display_name == "Riley Outsider L01"
        assert lane1.accounts["taylor"].display_name == "Taylor Collaborator L01"
        assert all(acct.confirmed for acct in lane1.accounts.values())
        assert all(not acct.is_global_admin for acct in lane1.accounts.values())

        set_pw_calls = [payload for op, payload in cognito.calls if op == "admin_set_user_password"]
        assert len(set_pw_calls) == 20
        assert all(call["Permanent"] is True for call in set_pw_calls)

        attr_calls = [payload for op, payload in cognito.calls if op == "admin_update_user_attributes"]
        assert len(attr_calls) == 20
        assert all({"Name": "email_verified", "Value": "true"} in call["UserAttributes"] for call in attr_calls)

    def test_ephemeral_pool_uses_run_scoped_usernames_and_requires_valid_run_id(self) -> None:
        with pytest.raises(LaneProvisioningError, match="ephemeral lane pools require"):
            build_lane_specs(lane_count=2, pool_mode=PoolMode.EPHEMERAL, run_id=None)
        with pytest.raises(LaneProvisioningError, match="ephemeral lane pools require"):
            build_lane_specs(lane_count=2, pool_mode=PoolMode.EPHEMERAL, run_id="bad-run-id")

        run_id = generate_run_id(1_735_420_800)
        credentials = _build_credentials(PoolMode.EPHEMERAL, lane_count=2, run_id=run_id)
        cognito = _FakeCognitoClient()
        pool = provision_lane_pool(
            cognito_client=cognito,
            user_pool_id="us-east-1_EphPool",
            credentials=credentials,
            lane_count=2,
            pool_mode=PoolMode.EPHEMERAL,
            run_id=run_id,
        )
        assert pool.lanes["L02"].accounts["taylor"].username == f"ss-{run_id}-lane-02-taylor@kernelworx.test"
        assert pool.lanes["L02"].accounts["taylor"].display_name == "Taylor Collaborator L02"

    def test_repeat_provisioning_is_idempotent_on_username_exists(self) -> None:
        specs = build_lane_specs(lane_count=1, pool_mode=PoolMode.PERSISTENT_DEV)
        existing = {acct.username for acct in specs["L01"].accounts.values()}
        credentials = _build_credentials(PoolMode.PERSISTENT_DEV, lane_count=1)
        cognito = _FakeCognitoClient(existing=existing)

        pool = provision_lane_pool(
            cognito_client=cognito,
            user_pool_id="us-east-1_Pool123",
            credentials=credentials,
            lane_count=1,
        )
        assert all(acct.confirmed for acct in pool.lanes["L01"].accounts.values())

    def test_non_exists_create_error_fails_closed(self) -> None:
        credentials = _build_credentials(PoolMode.PERSISTENT_DEV, lane_count=1)
        cognito = _FakeCognitoClient(create_error=RuntimeError("TooManyRequestsException"))
        with pytest.raises(LaneProvisioningError, match="failed to create lane user"):
            provision_lane_pool(
                cognito_client=cognito,
                user_pool_id="us-east-1_Pool123",
                credentials=credentials,
                lane_count=1,
            )


class TestNoGlobalAdmin:
    def test_lane_account_rejects_global_admin_flag(self) -> None:
        with pytest.raises(LaneProvisioningError, match=GLOBAL_ADMIN_GROUP):
            LaneAccount(
                lane_id="L01",
                lane_index=1,
                persona="alex",
                username="ss-lane-01-alex@example.com",
                display_name="Alex Kernel L01",
                pool_mode=PoolMode.PERSISTENT_DEV,
                is_global_admin=True,
            )

    def test_assert_no_global_admin_rejects_member_of_admin_group(self) -> None:
        cognito = _FakeCognitoClient(groups={"ss-lane-01-alex@example.com": ["ADMIN"]})
        with pytest.raises(LaneProvisioningError, match="must never carry global ADMIN"):
            assert_no_global_admin(cognito, "us-east-1_Pool123", ["ss-lane-01-alex@example.com"])

    def test_assert_no_global_admin_follows_pagination_to_later_pages(self) -> None:
        def paging_client(pages: list[dict[str, Any]]) -> Any:
            class PagingCognito:
                def __init__(self) -> None:
                    self.calls = 0

                def admin_list_groups_for_user(self, **kwargs: Any) -> dict[str, Any]:
                    response = pages[self.calls]
                    self.calls += 1
                    return response

            return PagingCognito()

        with pytest.raises(LaneProvisioningError, match="must never carry global ADMIN"):
            assert_no_global_admin(
                paging_client(
                    [
                        {"Groups": [{"GroupName": "show-sell-preview"}], "NextToken": "page-2"},
                        {"Groups": [{"GroupName": "ADMIN"}]},
                    ]
                ),
                "us-east-1_Pool123",
                ["ss-lane-01-alex@example.com"],
            )

        # No ADMIN on any page: the walk completes without raising.
        assert_no_global_admin(
            paging_client(
                [
                    {"Groups": [{"GroupName": "show-sell-preview"}], "NextToken": "page-2"},
                    {"Groups": []},
                ]
            ),
            "us-east-1_Pool123",
            ["ss-lane-01-alex@example.com"],
        )

    def test_provision_lane_pool_validates_all_credentials_before_creating_any_user(self) -> None:
        specs = build_lane_specs(lane_count=2, pool_mode=PoolMode.PERSISTENT_DEV)
        credentials = {
            account.username: generate_strong_password()
            for lane in specs.values()
            for account in lane.accounts.values()
        }
        del credentials[specs["L02"].accounts["taylor"].username]
        created: list[str] = []

        class CountingCognito:
            def admin_create_user(self, **kwargs: Any) -> dict[str, Any]:
                created.append(str(kwargs.get("Username", "")))
                return {}

            def admin_set_user_password(self, **kwargs: Any) -> dict[str, Any]:
                return {}

            def admin_update_user_attributes(self, **kwargs: Any) -> dict[str, Any]:
                return {}

            def admin_list_groups_for_user(self, **kwargs: Any) -> dict[str, Any]:
                return {"Groups": []}

        with pytest.raises(LaneProvisioningError, match="missing secret credential"):
            provision_lane_pool(
                cognito_client=CountingCognito(),
                user_pool_id="us-east-1_Pool123",
                credentials=credentials,
                lane_count=2,
                pool_mode=PoolMode.PERSISTENT_DEV,
            )
        assert created == []

    def test_provisioning_fails_if_any_lane_persona_is_in_admin_group(self) -> None:
        credentials = _build_credentials(PoolMode.PERSISTENT_DEV, lane_count=1)
        cognito = _FakeCognitoClient(groups={"ss-lane-01-casey@example.com": ["show-sell-preview", "ADMIN"]})
        with pytest.raises(LaneProvisioningError, match="ss-lane-01-casey@example.com"):
            provision_lane_pool(
                cognito_client=cognito,
                user_pool_id="us-east-1_Pool123",
                credentials=credentials,
                lane_count=1,
            )
        assert not any(op == "admin_add_user_to_group" for op, _ in cognito.calls)


class TestApiSessionsAndRevocableShares:
    def test_authenticate_lane_sessions_binds_distinct_tokens_per_persona(self) -> None:
        credentials = _build_credentials(PoolMode.PERSISTENT_DEV, lane_count=2)
        pool = provision_lane_pool(
            cognito_client=_FakeCognitoClient(),
            user_pool_id="us-east-1_Pool123",
            credentials=credentials,
            lane_count=2,
        )
        observed_calls: list[tuple[str, str]] = []

        def fake_auth(username: str, password: str) -> str:
            assert password == credentials[username]
            return f"jwt-for-{username}"

        def fake_gql(token: str, query: str, variables: dict[str, Any] | None) -> dict[str, Any]:
            observed_calls.append((token, query))
            return {"ok": True, "variables": variables}

        sessions = authenticate_lane_sessions(pool, "L01", auth_fn=fake_auth, gql_fn=fake_gql)
        assert set(sessions.keys()) == set(LANE_PERSONAS)
        assert len({s.token for s in sessions.values()}) == 5

        sessions["morgan"].query("query { myUnits { items { unitId } } }")
        assert observed_calls[-1][0] == "jwt-for-ss-lane-01-morgan@example.com"
        assert "jwt-for-" not in repr(sessions["morgan"])

    def test_revocable_read_and_write_shares_setup_and_revoke_idempotently(self) -> None:
        credentials = _build_credentials(PoolMode.PERSISTENT_DEV, lane_count=2)
        pool = provision_lane_pool(
            cognito_client=_FakeCognitoClient(),
            user_pool_id="us-east-1_Pool123",
            credentials=credentials,
            lane_count=2,
        )
        share_table: dict[str, dict[str, Any]] = {}
        counter = [0]

        def fake_gql(token: str, query: str, variables: dict[str, Any] | None) -> dict[str, Any]:
            payload = (variables or {}).get("input") or {}
            # Validate against tofu/application/schema/schema.graphql contracts.
            if "shareProfileDirect" in query:
                assert "ShareProfileDirectInput!" in query
                assert "createShare" not in query
                assert set(payload.keys()) == {"profileId", "targetAccountEmail", "permissions"}
                assert isinstance(payload["permissions"], list)
                assert all(perm in ("READ", "WRITE") for perm in payload["permissions"])
                counter[0] += 1
                sid = f"SHARE#{counter[0]}"
                target_account_id = f"ACCOUNT#{payload['targetAccountEmail']}"
                share_table[sid] = {
                    "token": token,
                    "profileId": payload["profileId"],
                    "targetAccountId": target_account_id,
                    "targetAccountEmail": payload["targetAccountEmail"],
                    "permissions": list(payload["permissions"]),
                    "revoked": False,
                }
                return {
                    "shareProfileDirect": {
                        "shareId": sid,
                        "profileId": payload["profileId"],
                        "targetAccountId": target_account_id,
                        "permissions": list(payload["permissions"]),
                    }
                }
            if "revokeShare" in query:
                assert "RevokeShareInput!" in query
                assert set(payload.keys()) == {"profileId", "targetAccountId"}
                # revokeShare returns Boolean! so no subfield selection set is valid.
                after_call = query.split("revokeShare(input: $input)", 1)[1].strip()
                assert not after_call.startswith("{")
                matched = [
                    sid
                    for sid, row in share_table.items()
                    if row["profileId"] == payload["profileId"] and row["targetAccountId"] == payload["targetAccountId"]
                ]
                assert len(matched) == 1
                share_table[matched[0]]["revoked"] = True
                return {"revokeShare": True}
            raise AssertionError(f"unexpected GraphQL operation: {query}")

        l1 = authenticate_lane_sessions(pool, "L01", auth_fn=lambda u, _p: f"tok:{u}", gql_fn=fake_gql)
        l2 = authenticate_lane_sessions(pool, "L02", auth_fn=lambda u, _p: f"tok:{u}", gql_fn=fake_gql)

        read_handle = setup_revocable_share(
            owner_session=l1["morgan"],
            target_session=l1["riley"],
            profile_id="PROFILE#avery",
            permission=SharePermission.READ,
        )
        write_handle = setup_revocable_share(
            owner_session=l1["morgan"],
            target_session=l1["taylor"],
            profile_id="PROFILE#blake",
            permission=SharePermission.WRITE,
        )
        assert share_table[read_handle.share_id]["permissions"] == ["READ"]
        assert share_table[write_handle.share_id]["permissions"] == ["WRITE"]
        assert read_handle.target_account_id == "ACCOUNT#ss-lane-01-riley@example.com"
        assert write_handle.target_account_id == "ACCOUNT#ss-lane-01-taylor@example.com"

        with pytest.raises(LaneProvisioningError, match="cross-lane share"):
            setup_revocable_share(
                owner_session=l1["morgan"],
                target_session=l2["riley"],
                profile_id="PROFILE#avery",
                permission=SharePermission.READ,
            )

        first = read_handle.revoke()
        second = read_handle.revoke()
        assert first == {"revokeShare": True, "shareId": read_handle.share_id}
        assert second["alreadyRevoked"] is True
        assert read_handle.revocation_count == 1
        assert share_table[read_handle.share_id]["revoked"] is True
        assert share_table[write_handle.share_id]["revoked"] is False

    def test_revoke_share_false_raises_and_stays_retryable(self) -> None:
        credentials = _build_credentials(PoolMode.PERSISTENT_DEV, lane_count=1)
        pool = provision_lane_pool(
            cognito_client=_FakeCognitoClient(),
            user_pool_id="us-east-1_Pool123",
            credentials=credentials,
            lane_count=1,
        )
        revoke_responses = [False, True]

        def flaky_gql(_token: str, query: str, variables: dict[str, Any] | None) -> dict[str, Any]:
            payload = (variables or {}).get("input") or {}
            if "shareProfileDirect" in query:
                return {
                    "shareProfileDirect": {
                        "shareId": "SHARE#99",
                        "profileId": payload["profileId"],
                        "targetAccountId": "ACCOUNT#riley",
                        "permissions": list(payload["permissions"]),
                    }
                }
            if "revokeShare" in query:
                return {"revokeShare": revoke_responses.pop(0)}
            raise AssertionError(f"unexpected query: {query}")

        sessions = authenticate_lane_sessions(pool, "L01", auth_fn=lambda u, _p: f"tok:{u}", gql_fn=flaky_gql)
        handle = setup_revocable_share(
            owner_session=sessions["morgan"],
            target_session=sessions["riley"],
            profile_id="PROFILE#avery",
            permission=SharePermission.READ,
        )
        with pytest.raises(LaneProvisioningError, match="revokeShare failed"):
            handle.revoke()
        assert handle.revoked is False
        assert handle.revocation_count == 0

        retried = handle.revoke()
        assert retried == {"revokeShare": True, "shareId": "SHARE#99"}
        assert handle.revoked is True
        assert handle.revocation_count == 1


class TestStartupBottleneck:
    def test_provisioning_completes_before_any_worker_starts(self) -> None:
        timeline: list[str] = []
        cognito = _FakeCognitoClient()
        credentials = _build_credentials(PoolMode.PERSISTENT_DEV, lane_count=2)

        def provision_fn() -> Any:
            timeline.append("provision_start")
            pool = provision_lane_pool(
                cognito_client=cognito,
                user_pool_id="us-east-1_Pool123",
                credentials=credentials,
                lane_count=2,
            )
            timeline.append("provision_done")
            return pool

        def start_workers_fn(pool: Any) -> int:
            assert pool.provisioned_before_workers is True
            before_count = len(cognito.calls)
            timeline.append("workers_start")
            timeline.append("workers_done")
            assert len(cognito.calls) == before_count
            return len(pool.lanes)

        worker_lanes = provision_pool_before_workers(
            provision_fn=provision_fn,
            start_workers_fn=start_workers_fn,
        )
        assert worker_lanes == 2
        assert timeline == ["provision_start", "provision_done", "workers_start", "workers_done"]


class TestSecretScanAndCredentialHandling:
    def test_manifest_and_repr_never_expose_credentials(self) -> None:
        credentials = _build_credentials(PoolMode.PERSISTENT_DEV, lane_count=1)
        pool = provision_lane_pool(
            cognito_client=_FakeCognitoClient(),
            user_pool_id="us-east-1_Pool123",
            credentials=credentials,
            lane_count=1,
        )
        manifest = pool.public_manifest()
        serialized = json.dumps(manifest)
        repr_text = repr(pool)
        for secret in credentials.values():
            assert secret not in serialized
            assert secret not in repr_text

    def test_scan_for_secrets_catches_leaked_values_and_key_names(self) -> None:
        secret = "Secret!LanePass2026"
        with pytest.raises(SecretLeakError, match="leaked"):
            scan_for_secrets({"nested": [{"note": f"prefix {secret} suffix"}]}, [secret])
        with pytest.raises(SecretLeakError, match="secret key"):
            scan_for_secrets({"meta": {"idToken": "fake-token-value"}}, [])
        scan_for_secrets({"meta": {"password": "***", "displayName": "Alex Kernel L01"}}, [secret])

    def test_scan_for_secrets_flags_embedded_secret_key_names(self) -> None:
        for key in ("temporaryPassword", "clientSecret", "bearerToken", "authorization", "user_password"):
            with pytest.raises(SecretLeakError, match="secret key"):
                scan_for_secrets({"meta": {key: "opaque-value"}}, [])

    def test_scan_for_secrets_flags_auth_token_key_names(self) -> None:
        for key in ("token", "shareToken", "receiptToken", "idToken", "accessToken", "refreshToken"):
            with pytest.raises(SecretLeakError, match="secret key"):
                scan_for_secrets({"meta": {key: "opaque-value"}}, [])

    def test_scan_for_secrets_allows_pagination_cursors_and_boolean_flags(self) -> None:
        # Pagination cursors are not credentials, whatever their value.
        scan_for_secrets({"pagination": {"nextToken": "page-2"}}, [])
        scan_for_secrets({"pagination": {"NextToken": "page-3"}}, [])
        scan_for_secrets({"pagination": {"pagination_token": "page-4"}}, [])
        # Boolean flags carry no capability either.
        scan_for_secrets({"flags": {"rotateToken": False}}, [])
        scan_for_secrets({"flags": {"rotateToken": True}}, [])

    def test_load_credentials_from_env_and_secrets_file_mode_check(self, tmp_path: Path) -> None:
        specs = build_lane_specs(lane_count=1, pool_mode=PoolMode.PERSISTENT_DEV)
        env = {f"SS_LANE_L01_{persona.upper()}_PASSWORD": generate_strong_password() for persona in LANE_PERSONAS}
        loaded = load_credentials_from_env(specs, env=env)
        assert len(loaded) == 5

        with pytest.raises(LaneProvisioningError, match="missing lane credential"):
            load_credentials_from_env(specs, env={})

        secrets_file = tmp_path / "lane-secrets.json"
        secrets_file.write_text(json.dumps(loaded), encoding="utf-8")
        os.chmod(secrets_file, 0o644)
        with pytest.raises(LaneProvisioningError, match="overly permissive mode"):
            load_credentials_from_secrets_file(secrets_file)

        os.chmod(secrets_file, 0o600)
        assert load_credentials_from_secrets_file(secrets_file) == loaded

    def test_load_credentials_from_secrets_file_rejects_whitespace_passwords(self, tmp_path: Path) -> None:
        secrets_file = tmp_path / "lane-secrets.json"
        secrets_file.write_text(json.dumps({"ss-lane-01-alex@example.com": "   "}), encoding="utf-8")
        os.chmod(secrets_file, 0o600)
        with pytest.raises(LaneProvisioningError, match="invalid credential entry"):
            load_credentials_from_secrets_file(secrets_file)
