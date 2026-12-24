from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List

import pytest
from botocore.exceptions import BotoCoreError, ClientError

SCRIPT_REL = Path("scripts") / "qa_fixture.py"


class CognitoError(BotoCoreError):
    fmt = "{message}"

    def __init__(self, message: str = "") -> None:
        super().__init__(message=message)


class DynamoError(BotoCoreError):
    fmt = "{message}"

    def __init__(self, message: str = "") -> None:
        super().__init__(message=message)


class DeleteRejected(DynamoError): ...


class UsernameExists(CognitoError):
    pass


class NotFound(CognitoError):
    pass


class StubCognito:
    class exceptions:  # mirrors the boto3 client's attribute
        UsernameExistsException = UsernameExists
        ResourceNotFoundException = NotFound

    def __init__(
        self,
        users: List[Dict[str, Any]] | None = None,
        group: List[str] | None = None,
        clients: List[Dict[str, str]] | None = None,
        pages: int = 1,
        fail_delete: List[str] | None = None,
    ) -> None:
        self.users: Dict[str, Dict[str, Any]] = {u["email"]: u for u in (users or [])}
        self.group = set(group or [])
        self.clients = clients or [{"ClientId": "client-real", "ClientName": "KernelWorx-Web"}]
        self.pages = pages
        self.calls: List[str] = []
        self.deleted: List[str] = []
        self.passwords: Dict[str, str] = {}
        self.fail_delete = set(fail_delete or [])

    def list_users(self, **kw: Any) -> Dict[str, Any]:
        if self.pages > 1:
            self.pages -= 1
            return {"Users": [], "PaginationToken": f"page-{self.pages}"}
        return {"Users": [self._record(m) for m in self.users]}

    def list_users_in_group(self, **_: Any) -> Dict[str, Any]:
        return {"Users": [self._record(m) for m in self.group]}

    def list_user_pool_clients(self, **_: Any) -> Dict[str, Any]:
        return {"UserPoolClients": list(self.clients)}

    def admin_create_user(self, *, Username: str, **_: Any) -> None:
        if Username in self.users:
            self.calls.append(f"create-duplicate:{Username}")
            raise UsernameExists
        self.calls.append(f"create:{Username}")
        self.users[Username] = {"email": Username, "sub": f"sub-{Username}", "status": "UNCONFIRMED"}

    def admin_set_user_password(self, *, Username: str, Password: str, **_: Any) -> None:
        self.calls.append(f"set-password:{Username}")
        self.passwords[Username] = Password

    def admin_update_user_attributes(self, *, Username: str, **_: Any) -> None:
        self.calls.append(f"attrs:{Username}")

    def admin_add_user_to_group(self, *, Username: str, **_: Any) -> None:
        self.calls.append(f"add-group:{Username}")
        self.group.add(Username)

    def admin_remove_user_from_group(self, *, Username: str, **_: Any) -> None:
        self.calls.append(f"remove-group:{Username}")
        if Username not in self.group:
            raise NotFound
        self.group.discard(Username)

    def admin_user_global_sign_out(self, *, Username: str, **_: Any) -> None:
        self.calls.append(f"sign-out:{Username}")

    def admin_delete_user(self, *, Username: str, **_: Any) -> None:
        self.calls.append(f"delete-user:{Username}")
        if Username in self.fail_delete:
            raise DeleteRejected("access denied")
        self.deleted.append(Username)
        self.users.pop(Username, None)

    def initiate_auth(self, *, ClientId: str, AuthParameters: Dict[str, str], **_: Any) -> Dict[str, Any]:
        self.calls.append(f"auth:{ClientId}")
        if ClientId != "client-real":
            raise NotFound("USER_PASSWORD_AUTH flow not enabled for this client")
        mail = AuthParameters["USERNAME"]
        if self.passwords.get(mail) != AuthParameters["PASSWORD"]:
            raise NotFound("wrong password")
        groups = [m for m in self.group if m == mail]
        return {"AuthenticationResult": {"IdToken": self._id_token(mail, groups)}}

    def _record(self, mail: str) -> Dict[str, Any]:
        u = self.users[mail]
        return {
            "Username": f"uuid-{mail}",
            "UserStatus": u.get("status", "CONFIRMED"),
            "Attributes": [
                {"Name": "email", "Value": mail},
                {"Name": "email_verified", "Value": "true"},
                {"Name": "sub", "Value": u["sub"]},
            ],
        }

    @staticmethod
    def _id_token(mail: str, groups: List[str]) -> str:
        import base64

        payload = {"email": mail, "cognito:groups": groups, "mfa": False}
        blob = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        return f"header.{blob}.sig"


class StubDynamo:
    def __init__(
        self,
        tables: Dict[str, List[Dict[str, Any]]],
        fail_keys: Dict[str, List[Dict[str, str]]] | None = None,
    ) -> None:
        self.tables = tables
        self.deleted: List[tuple[str, Dict[str, str]]] = []
        self.fail_keys = fail_keys or {}
        self.queries: List[Dict[str, Any]] = []

    def scan(self, *, TableName: str, **_: Any) -> Dict[str, Any]:
        return {"Items": list(self.tables.get(TableName, []))}

    def query(self, *, TableName: str, **kwargs: Any) -> Dict[str, Any]:
        self.queries.append({"TableName": TableName, **kwargs})
        pk = kwargs["ExpressionAttributeValues"][":pk"]["S"]
        rows = [item for item in self.tables.get(TableName, []) if item["pk"]["S"] == pk]
        limit = kwargs.get("Limit") or len(rows) or 1
        start = 0
        last_key = kwargs.get("ExclusiveStartKey")
        if last_key:
            for index, item in enumerate(rows):
                if {"pk": item["pk"]["S"], "sk": item["sk"]["S"]} == {
                    "pk": last_key["pk"]["S"],
                    "sk": last_key["sk"]["S"],
                }:
                    start = index + 1
                    break
        page = rows[start : start + limit]
        out: Dict[str, Any] = {"Items": list(page)}
        if start + limit < len(rows):
            last = page[-1]
            out["LastEvaluatedKey"] = {"pk": dict(last["pk"]), "sk": dict(last["sk"])}
        return out

    def get_item(self, *, TableName: str, Key: Dict[str, Any], **_: Any) -> Dict[str, Any]:
        key = {k: v["S"] for k, v in Key.items()}
        for item in self.tables.get(TableName, []):
            if {k: item[k]["S"] for k in key} == key:
                return {"Item": item}
        return {}

    def delete_item(self, *, TableName: str, Key: Dict[str, Any]) -> None:
        key = {k: v["S"] for k, v in Key.items()}
        for bad in self.fail_keys.get(TableName, []):
            if bad == key:
                self.fail_keys[TableName].remove(bad)
                raise DeleteRejected("ThrottlingException")
        self.deleted.append((TableName, key))
        self.tables[TableName] = [
            item for item in self.tables.get(TableName, []) if {k: item[k]["S"] for k in key} != key
        ]


def _s(value: str) -> Dict[str, Any]:
    return {"S": value}


def _item(**attrs: str) -> Dict[str, Any]:
    return {k: _s(v) for k, v in attrs.items()}


@pytest.fixture
def mod() -> ModuleType:
    assert SCRIPT_REL.is_file(), f"{SCRIPT_REL} must exist for the fixture script to be supported"
    spec = importlib.util.spec_from_file_location("qa_fixture", SCRIPT_REL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fixture_users(mod: ModuleType) -> List[Dict[str, Any]]:
    return [{"email": f"{local}@{mod.DOMAIN}", "sub": f"sub-{local}", "status": "CONFIRMED"} for local in mod.IDENTS]


def test_up_creates_missing_identities_and_leaves_the_group_empty(mod: ModuleType, tmp_path: Path) -> None:
    c = StubCognito()
    out = io.StringIO()
    values = mod.apply_up(c, out, secrets_file=str(tmp_path / "secrets.json"))

    for local in mod.IDENTS:
        mail = f"{local}@{mod.DOMAIN}"
        assert c.calls.count(f"create:{mail}") == 1
        assert c.calls.count(f"set-password:{mail}") == 1
    assert c.group == set(), "no fixture identity belongs to the retired preview group"
    assert values["TEST_QA_SHOW_SELL_BASE_URL"] == "https://dev.kernelworx.app"
    assert len(values) == 1 + 2 * len(mod.IDENTS)


def test_up_is_idempotent_when_the_users_already_exist(mod: ModuleType, tmp_path: Path) -> None:
    c = StubCognito(users=_fixture_users(mod), group=[f"qa-show-sell-admin@{mod.DOMAIN}"])
    out = io.StringIO()
    mod.apply_up(c, out, secrets_file=str(tmp_path / "secrets.json"))

    for local in mod.IDENTS:
        mail = f"{local}@{mod.DOMAIN}"
        assert f"create:{mail}" not in c.calls, "an existing identity must not be re-created"
        assert c.calls.count(f"create-duplicate:{mail}") == 1, "the refresh path must be taken"
        assert c.calls.count(f"set-password:{mail}") == 1
    assert "refreshed" in out.getvalue()
    assert len(c.users) == len(mod.IDENTS), "re-running up must not add an extra identity"
    assert f"remove-group:qa-show-sell-admin@{mod.DOMAIN}" in c.calls
    assert not any(call.startswith("add-group:") for call in c.calls)
    assert c.group == set(), "up must leave the retired preview group empty"


def test_up_writes_a_readable_secrets_file_outside_the_repo(mod: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "nested" / "secrets.json"
    c = StubCognito()
    mod.apply_up(c, io.StringIO(), secrets_file=str(path))

    mode = path.stat().st_mode & 0o777
    assert mode == 0o600, f"secrets file must be 0600, got {oct(mode)}"
    payload = json.loads(path.read_text())
    assert set(payload) >= {
        "TEST_QA_SHOW_SELL_ADMIN_EMAIL",
        "TEST_QA_SHOW_SELL_ADMIN2_EMAIL",
        "TEST_QA_SHOW_SELL_SCOUT_EMAIL",
        "TEST_QA_SHOW_SELL_OUTSIDE_EMAIL",
    }


def test_write_secrets_atomically_replaces_wider_mode_file(
    mod: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "secrets.json"
    path.write_text('{"old": "value"}', encoding="utf-8")
    os.chmod(path, 0o644)
    old_ino = path.stat().st_ino
    assert (path.stat().st_mode & 0o777) == 0o644

    replace_calls: List[tuple[str, str]] = []
    real_replace = os.replace

    def spy_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        src_s, dst_s = str(src), str(dst)
        assert src_s != dst_s
        assert Path(src_s).parent == Path(dst_s).parent
        assert (os.stat(src_s).st_mode & 0o777) == 0o600
        assert json.loads(Path(src_s).read_text(encoding="utf-8")) == payload
        assert Path(dst_s).read_text(encoding="utf-8") == '{"old": "value"}'
        replace_calls.append((src_s, dst_s))
        real_replace(src, dst)

    monkeypatch.setattr(mod.os, "replace", spy_replace)
    payload = {"TEST_QA_SHOW_SELL_ADMIN_PASSWORD": "secret-value"}
    mod.write_secrets(payload, str(path))

    assert len(replace_calls) == 1
    assert path.stat().st_ino != old_ino
    assert (path.stat().st_mode & 0o777) == 0o600
    assert json.loads(path.read_text(encoding="utf-8")) == payload
    assert list(tmp_path.iterdir()) == [path]


def test_write_secrets_bare_filename_uses_current_dir(
    mod: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    replace_calls: List[tuple[Path, Path]] = []
    real_replace = os.replace

    def spy_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        src_p = Path(src).resolve()
        dst_p = Path(dst).resolve()
        assert src_p.parent == tmp_path.resolve()
        assert dst_p == (tmp_path / "secrets.json").resolve()
        assert (os.stat(src_p).st_mode & 0o777) == 0o600
        replace_calls.append((src_p, dst_p))
        real_replace(src, dst)

    monkeypatch.setattr(mod.os, "replace", spy_replace)
    payload = {"TEST_QA_SHOW_SELL_ADMIN_PASSWORD": "secret-value"}
    mod.write_secrets(payload, "secrets.json")

    assert len(replace_calls) == 1
    dest = tmp_path / "secrets.json"
    assert (dest.stat().st_mode & 0o777) == 0o600
    assert json.loads(dest.read_text(encoding="utf-8")) == payload
    assert list(tmp_path.iterdir()) == [dest]


def test_write_secrets_cleans_up_temp_file_on_replace_failure(
    mod: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "secrets.json"
    path.write_text('{"old": "value"}', encoding="utf-8")
    os.chmod(path, 0o644)

    def fail_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(mod.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        mod.write_secrets({"TEST_QA_SHOW_SELL_ADMIN_PASSWORD": "secret-value"}, str(path))

    assert path.read_text(encoding="utf-8") == '{"old": "value"}'
    assert list(tmp_path.iterdir()) == [path]


def test_write_secrets_cleans_up_temp_file_on_write_failure(mod: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    path.write_text('{"old": "value"}', encoding="utf-8")

    with pytest.raises(TypeError):
        mod.write_secrets({"bad": object()}, str(path))  # type: ignore[dict-item]

    assert path.read_text(encoding="utf-8") == '{"old": "value"}'
    assert list(tmp_path.iterdir()) == [path]


def test_no_password_ever_reaches_stdout(mod: ModuleType, tmp_path: Path) -> None:
    c = StubCognito(users=_fixture_users(mod))
    secrets_file = str(tmp_path / "secrets.json")
    captured = io.StringIO()

    values = mod.apply_up(c, captured, secrets_file=secrets_file)
    mod.sign_in_proof(c, values, captured)
    mod.render_status(c, captured)
    code = mod.apply_down(c, StubDynamo({}), assume_yes=True, out=captured, secrets_file=secrets_file)

    printed = captured.getvalue()
    assert code == 0
    assert not c.deleted or code == 0
    for mail, pw in c.passwords.items():
        assert mail in printed, f"the address {mail} may be printed; the password may not"
        assert pw not in printed, "a generated password reached stdout"
    assert "PASSWORD" not in printed


def test_status_renders_an_empty_pool(mod: ModuleType) -> None:
    c = StubCognito()
    out = io.StringIO()
    mod.render_status(c, out)
    text = out.getvalue()

    assert "members: none" in text
    for local in mod.IDENTS:
        assert f"{local}@{mod.DOMAIN}" in text
    assert text.count("ABSENT") == len(mod.IDENTS)
    assert "users total=0  leaked strays=0" in text


def test_status_reports_membership_and_strays(mod: ModuleType) -> None:
    c = StubCognito(
        users=_fixture_users(mod)
        + [
            {"email": "e2e-signup-dead@example.com", "sub": "s1", "status": "UNCONFIRMED"},
            {"email": "qa-wave2-ab12@fldubai.com", "sub": "s2", "status": "UNCONFIRMED"},
        ],
        group=[f"qa-show-sell-admin@{mod.DOMAIN}"],
        clients=[
            {"ClientId": "a", "ClientName": "KernelWorx-Web"},
            {"ClientId": "b", "ClientName": "KernelWorx-Web"},
        ],
    )
    out = io.StringIO()
    mod.render_status(c, out)
    text = out.getvalue()

    assert "preview=yes" in text and "preview=no" in text
    assert "app clients named KernelWorx-Web: 2 of 2" in text
    assert "leaked strays=2" in text
    assert "e2e-signup-dead@example.com" in text and "qa-wave2-ab12@fldubai.com" in text


def test_pool_users_follows_the_pagination_token(mod: ModuleType) -> None:
    c = StubCognito(users=_fixture_users(mod), pages=3)
    assert len(mod.pool_users(c)) == len(mod.IDENTS)


def _rows() -> Dict[str, List[Dict[str, Any]]]:
    return {
        "kernelworx-accounts-ue1-dev": [
            _item(accountId="ACCOUNT#sub-admin"),
            _item(accountId="ACCOUNT#someone-else"),
        ],
        "kernelworx-units-ue1-dev": [
            _item(pk="UNIT#u1", sk="META", createdByAccountId="ACCOUNT#sub-admin"),
            _item(pk="UNIT#u1", sk="ROLE#qa-show-sell-admin@dev.kernelworx.app"),
            _item(pk="UNIT#u1", sk="ROLE#someone-else@example.com"),
            _item(pk="UNIT#u9", sk="META", createdByAccountId="ACCOUNT#someone-else"),
            _item(pk="IDEM#sub-admin#createUnit#BOOTSTRAP", sk="IDEM#req-1"),
            _item(pk="IDEM#someone-else#createUnit#BOOTSTRAP", sk="IDEM#req-2"),
        ],
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(pk="UNIT#u1", sk="CAMPAIGN#c1", createdByAccountId="ACCOUNT#sub-admin"),
            _item(pk="UNIT#u9", sk="CAMPAIGN#c9", createdByAccountId="ACCOUNT#someone-else"),
            _item(pk="UNIT#u9", sk="GRANT#ACCOUNT#sub-admin"),
        ],
    }


def test_down_deletes_only_fixture_owned_rows(mod: ModuleType) -> None:
    users = _fixture_users(mod)
    users[0]["sub"] = "sub-admin"
    c = StubCognito(users=users, group=[f"qa-show-sell-admin@{mod.DOMAIN}"])
    d = StubDynamo(_rows())
    out = io.StringIO()

    code = mod.apply_down(c, d, assume_yes=True, out=out, secrets_file="does-not-exist.json")
    text = out.getvalue()

    assert code == 0
    assert sorted(c.deleted) == sorted(mod.emails().values())
    deleted = {(t, k["pk"] if "pk" in k else k["accountId"]) for t, k in d.deleted}
    assert ("kernelworx-accounts-ue1-dev", "ACCOUNT#sub-admin") in deleted
    assert ("kernelworx-units-ue1-dev", "UNIT#u1") in deleted
    assert ("kernelworx-unit-campaigns-ue1-dev", "UNIT#u1") in deleted
    for _t, key in d.deleted:
        assert "someone-else" not in key.values() and "u9" not in key.values()
    assert f"plan: delete {len(mod.IDENTS)} fixture users" in text
    assert "sweep  tables: accounts, units, unit-campaigns" in text, "the sweep's coverage must be visible"
    assert text.index("plan:") < text.index("deleted user"), "the plan must precede the write"
    assert text.index("deleted row") < text.index("deleted user"), "rows go before the users they depend on"


def test_a_key_naming_a_fixture_identity_is_attributable(mod: ModuleType) -> None:
    users = _fixture_users(mod)
    users[0]["sub"] = "sub-admin"
    c = StubCognito(users=users)
    d = StubDynamo(_rows())

    mod.apply_down(c, d, assume_yes=True, out=io.StringIO(), secrets_file="does-not-exist.json")
    deleted = {(t, k.get("sk") or k.get("accountId")) for t, k in d.deleted}

    assert ("kernelworx-unit-campaigns-ue1-dev", "GRANT#ACCOUNT#sub-admin") in deleted
    assert ("kernelworx-units-ue1-dev", "ROLE#qa-show-sell-admin@dev.kernelworx.app") in deleted


def test_a_third_party_row_on_a_fixture_partition_is_never_deleted(mod: ModuleType) -> None:
    users = _fixture_users(mod)
    users[0]["sub"] = "sub-admin"
    c = StubCognito(users=users)
    d = StubDynamo(_rows())
    out = io.StringIO()

    mod.apply_down(c, d, assume_yes=True, out=out, secrets_file="does-not-exist.json")

    assert ("kernelworx-units-ue1-dev", {"pk": "UNIT#u1", "sk": "ROLE#someone-else@example.com"}) not in d.deleted
    assert "UNIT#u1/ROLE#someone-else@example.com  (not attributable to a fixture sub)" in out.getvalue()


def test_the_plan_says_which_evidence_owns_each_row(mod: ModuleType) -> None:
    users = _fixture_users(mod)
    users[0]["sub"] = "sub-admin"
    c = StubCognito(users=users)
    d = StubDynamo(_rows())
    out = io.StringIO()

    mod.apply_down(c, d, assume_yes=True, out=out, secrets_file="does-not-exist.json")
    text = out.getvalue()

    assert "UNIT#u1/META  [createdByAccountId names a fixture sub]" in text
    assert "ROLE#qa-show-sell-admin@dev.kernelworx.app  [key names a fixture address]" in text
    assert "GRANT#ACCOUNT#sub-admin  [key names a fixture sub]" in text
    assert "IDEM#sub-admin#createUnit#BOOTSTRAP/IDEM#req-1  [key names a fixture sub]" in text
    assert "IDEM#someone-else#createUnit#BOOTSTRAP/IDEM#req-2  [key names a fixture sub]" not in text
    assert "left   units          IDEM#someone-else#createUnit#BOOTSTRAP/IDEM#req-2" in text


def test_a_failed_row_delete_keeps_the_users_and_a_second_down_finishes(mod: ModuleType) -> None:
    users = _fixture_users(mod)
    users[0]["sub"] = "sub-admin"
    c = StubCognito(users=users)
    d = StubDynamo(_rows(), fail_keys={"kernelworx-units-ue1-dev": [{"pk": "UNIT#u1", "sk": "META"}]})
    first = io.StringIO()

    code = mod.apply_down(c, d, assume_yes=True, out=first, secrets_file="does-not-exist.json")
    text = first.getvalue()

    assert code == 1, "a partial teardown must not report success"
    assert "FAILED row   units          UNIT#u1/META  DeleteRejected" in text
    assert "re-run `down` to finish" in text
    assert c.deleted == [], "no fixture user may go while its rows are still there"

    second = io.StringIO()
    code = mod.apply_down(c, d, assume_yes=True, out=second, secrets_file="does-not-exist.json")

    assert code == 0
    assert sorted(c.deleted) == sorted(mod.emails().values())
    assert ("kernelworx-units-ue1-dev", {"pk": "UNIT#u1", "sk": "META"}) in d.deleted


def test_a_failed_user_delete_is_reported_without_losing_the_rest(mod: ModuleType, tmp_path: Path) -> None:
    survivors = f"qa-show-sell-scout@{mod.DOMAIN}"
    users = _fixture_users(mod)
    c = StubCognito(users=users, fail_delete=[survivors])
    path = tmp_path / "secrets.json"
    mod.apply_up(c, io.StringIO(), secrets_file=str(path))
    out = io.StringIO()

    code = mod.apply_down(c, StubDynamo({}), assume_yes=True, out=out, secrets_file=str(path))

    assert code == 1
    assert f"FAILED user  {survivors}" in out.getvalue()
    assert len(c.deleted) == len(mod.IDENTS) - 1, "the other identities still go"
    assert survivors in c.users


def test_sweep_refuses_rows_it_cannot_attribute(mod: ModuleType) -> None:
    users = _fixture_users(mod)
    users[0]["sub"] = "sub-admin"
    c = StubCognito(users=users)
    d = StubDynamo(_rows())
    out = io.StringIO()

    mod.apply_down(c, d, assume_yes=True, out=out, secrets_file="does-not-exist.json")

    assert ("kernelworx-units-ue1-dev", {"pk": "UNIT#u9", "sk": "META"}) not in d.deleted
    assert ("kernelworx-unit-campaigns-ue1-dev", {"pk": "UNIT#u9", "sk": "CAMPAIGN#c9"}) not in d.deleted
    text = out.getvalue()
    assert "not attributable to a fixture sub" in text
    assert "UNIT#u9/META" in text and "UNIT#u9/CAMPAIGN#c9" in text


def test_sweep_without_a_sub_touches_nothing(mod: ModuleType) -> None:
    c = StubCognito()
    d = StubDynamo(_rows())
    out = io.StringIO()

    code = mod.apply_down(c, d, assume_yes=True, out=out, secrets_file="does-not-exist.json")
    assert code == 0
    assert d.deleted == []
    assert c.deleted == []
    assert "no fixture-owned rows found" in out.getvalue()


class DeniedScanDynamo(StubDynamo):
    DENIED = (
        "An error occurred (AccessDeniedException) when calling the Scan operation: User: "
        "arn:aws:iam::750620721302:user/kernelworx-qa-ue1-dev is not authorized to perform: "
        "dynamodb:Scan on resource: arn:aws:dynamodb:us-east-1:750620721302:table/{table} because no "
        "identity-based policy allows the dynamodb:Scan action"
    )

    def __init__(self, tables: Dict[str, List[Dict[str, Any]]], denied: List[str], *, message: str = DENIED) -> None:
        super().__init__(tables)
        self.denied = set(denied)
        self.message = message

    def scan(self, *, TableName: str, **_: Any) -> Dict[str, Any]:
        if TableName in self.denied:
            raise ScanRejected(self.message.format(table=TableName))
        return super().scan(TableName=TableName, **_)


class ScanRejected(BotoCoreError):
    fmt = "{message}"

    def __init__(self, message: str = "") -> None:
        super().__init__(message=message)


_LANE = "stage2-1118140"
_LANE_UNIT = "11111111-1111-4111-8111-111111111111"
_OTHER_UNIT = "88888888-8888-4888-8888-888888888888"
_LANE_UC = "22222222-2222-4222-8222-222222222222"
_OTHER_UC = "33333333-3333-4333-8333-333333333333"
_LANE_CAMPAIGN = "44444444-4444-4444-8444-444444444444"
_OTHER_CAMPAIGN = "55555555-5555-4555-8555-555555555555"
_LANE_PROFILE = "66666666-6666-4666-8666-666666666666"
_OTHER_PROFILE = "77777777-7777-4777-8777-777777777777"
_LANE_ORDER = f"ORDER#{_LANE_CAMPAIGN}#a1b2c3d4"
_OTHER_ORDER = f"ORDER#{_OTHER_CAMPAIGN}#ff00ee11"
_LANE_CODE = "ABCD1234EFGH5678"
_OTHER_CODE = "ZZZZ9999YYYY8888"
_ADMIN_SUB = "sub-admin"
_LANE_SS = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_OTHER_SS = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _lane_tokens(mod: ModuleType) -> Dict[str, set[str]]:
    tokens, problems = mod.parse_lane_tokens(
        [
            f"data-id={_LANE}",
            f"unit={_LANE_UNIT}",
            f"unit-campaign={_LANE_UC}",
            f"campaign={_LANE_CAMPAIGN}",
            f"profile={_LANE_PROFILE}",
            f"order={_LANE_ORDER}",
            f"join-code={_LANE_CODE}",
        ]
    )
    assert not problems, problems
    return tokens


def _lane_rows(*, residue: bool = True) -> Dict[str, List[Dict[str, Any]]]:
    rows = {
        "kernelworx-units-ue1-dev": [
            _item(
                pk=f"UNIT#{_LANE_UNIT}",
                sk="METADATA",
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
                displayName="Stage 2 Pack stage2-1118140",
            ),
            _item(
                pk=f"UNIT#{_OTHER_UNIT}",
                sk="METADATA",
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
                displayName="Stage 2 Pack stage2-1118133",
            ),
            _item(pk=f"UNIT#{_LANE_UNIT}", sk=f"GRANT#ACCOUNT#{_ADMIN_SUB}"),
            _item(pk=f"UNIT#{_LANE_UNIT}", sk="GRANT#ACCOUNT#someone-else"),
            _item(pk=f"UNIT#{_LANE_UNIT}", sk="SOMETHING#ELSE"),
        ],
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(
                pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
                sk="METADATA",
                campaignName="Stage 2 Stock stage2-1118140",
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"UNIT_CAMPAIGN#{_OTHER_UC}",
                sk="METADATA",
                campaignName="Stage 2 Stock stage2-1118133",
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(pk=f"UNIT_CAMPAIGN#{_LANE_UC}", sk=f"MEMBERSHIP#PROFILE#{_LANE_PROFILE}"),
            _item(pk=f"UNIT_CAMPAIGN#{_LANE_UC}", sk=f"MEMBERSHIP#PROFILE#{_OTHER_PROFILE}"),
            _item(pk=f"SCOUT_CAMPAIGN#{_LANE_CAMPAIGN}", sk="MEMBERSHIP_GUARD"),
            _item(pk=f"SCOUT_CAMPAIGN#{_OTHER_CAMPAIGN}", sk="MEMBERSHIP_GUARD"),
            _item(
                pk=f"JOIN_CODE#{_LANE_CODE}", sk="POINTER", unitCampaignId=_LANE_UC, createdAt="2026-11-19T00:00:00Z"
            ),
            _item(
                pk=f"JOIN_CODE#{_OTHER_CODE}", sk="POINTER", unitCampaignId=_OTHER_UC, createdAt="2026-11-19T00:00:00Z"
            ),
            _item(
                pk=f"IDEM#{_ADMIN_SUB}#updateUnitCampaign#{_LANE_UC}",
                sk=f"IDEM#{_LANE}-stock-receipt",
                resultPayload='{"joinCode": "' + _LANE_CODE + '"}',
            ),
            _item(
                pk=f"IDEM#{_ADMIN_SUB}#joinUnitCampaign#{_LANE_CODE}",
                sk="IDEM#f4090f4f-1111-4111-8111-111111111111",
            ),
            _item(
                pk=f"IDEM#someone-else#joinUnitCampaign#{_LANE_CODE}",
                sk="IDEM#deadbeef-2222-4222-8222-222222222222",
            ),
            _item(
                pk=f"IDEM#{_ADMIN_SUB}#joinUnitCampaign#{_OTHER_CODE}",
                sk="IDEM#9b1c2d3e-3333-4333-8333-333333333333",
            ),
            {
                "pk": _s(f"UNIT_CAMPAIGN#{_OTHER_UC}"),
                "sk": _s("METADATA"),
                "isActive": {"BOOL": False},
                "createdByAccountId": _s(f"ACCOUNT#{_ADMIN_SUB}"),
            },
        ],
        "kernelworx-inventory-ue1-dev": [
            _item(
                pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
                sk="PRODUCT#p1#BALANCE",
                entityType="InventoryBalance",
                unitCampaignId=_LANE_UC,
                productId="PRODUCT#p1",
            ),
            _item(
                pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
                sk=f"PRODUCT#p1#CUSTODY#PROFILE#{_LANE_PROFILE}",
                entityType="ScoutCustodyBalance",
                unitCampaignId=_LANE_UC,
                productId="PRODUCT#p1",
                profileId=f"PROFILE#{_LANE_PROFILE}",
                campaignId=f"CAMPAIGN#{_LANE_CAMPAIGN}",
            ),
            _item(
                pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
                sk=f"PRODUCT#p1#CUSTODY#PROFILE#{_OTHER_PROFILE}",
                entityType="ScoutCustodyBalance",
                unitCampaignId=_LANE_UC,
                profileId=f"PROFILE#{_OTHER_PROFILE}",
            ),
            _item(
                pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
                sk="MOVEMENT#2026-11-19T00:00:00Z#m1",
                entityType="InventoryMovement",
                actorAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
                sk="MOVEMENT#2026-11-19T00:00:01Z#m2",
                entityType="InventoryMovement",
                actorAccountId="ACCOUNT#someone-else",
            ),
            _item(pk=f"UNIT_CAMPAIGN#{_OTHER_UC}", sk="PRODUCT#p1#BALANCE", entityType="InventoryBalance"),
        ],
        "kernelworx-orders-ue1-dev": [
            _item(
                campaignId=f"CAMPAIGN#{_LANE_CAMPAIGN}",
                orderId=_LANE_ORDER,
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
            _item(campaignId=f"CAMPAIGN#{_OTHER_CAMPAIGN}", orderId=_OTHER_ORDER),
        ],
        "kernelworx-order-fulfillments-ue1-dev": [
            _item(pk=_LANE_ORDER, sk="FULFILLMENT#2026-11-19T00:00:02Z#f1", campaignId=f"CAMPAIGN#{_LANE_CAMPAIGN}"),
            _item(pk=_OTHER_ORDER, sk="FULFILLMENT#2026-11-19T00:00:03Z#f2", campaignId=f"CAMPAIGN#{_OTHER_CAMPAIGN}"),
        ],
        "kernelworx-accounts-ue1-dev": [_item(accountId=f"ACCOUNT#{_ADMIN_SUB}")],
    }
    if not residue:
        rows["kernelworx-units-ue1-dev"] = [
            item for item in rows["kernelworx-units-ue1-dev"] if item["sk"]["S"] != "SOMETHING#ELSE"
        ]
        rows["kernelworx-inventory-ue1-dev"] = [
            item
            for item in rows["kernelworx-inventory-ue1-dev"]
            if not item["sk"]["S"].startswith("MOVEMENT#2026-11-19T00:00:00Z")
        ]
    return rows


def _survivors(d: StubDynamo) -> set[str]:
    survivors: set[str] = set()
    for table, items in d.tables.items():
        for item in items:
            parts = [
                value["S"] for name in ("pk", "sk", "campaignId", "orderId", "accountId") if (value := item.get(name))
            ]
            survivors.add(f"{table}/{'/'.join(parts)}")
    return survivors


def test_sweep_removes_lane_rows_that_carry_no_fixture_identity(mod: ModuleType) -> None:
    d = StubDynamo(_lane_rows())
    out = io.StringIO()

    code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out)
    deleted = {(t, tuple(sorted(k.items()))) for t, k in d.deleted}
    text = out.getvalue()

    assert code == 1, (
        "this fixture holds the lane's own movement history and a shape no rule describes, and a sweep "
        "that could not attribute everything it named never reports clean"
    )
    assert (
        "kernelworx-inventory-ue1-dev",
        (("pk", f"UNIT_CAMPAIGN#{_LANE_UC}"), ("sk", "PRODUCT#p1#BALANCE")),
    ) in deleted
    assert (
        "kernelworx-inventory-ue1-dev",
        (("pk", f"UNIT_CAMPAIGN#{_LANE_UC}"), ("sk", f"PRODUCT#p1#CUSTODY#PROFILE#{_LANE_PROFILE}")),
    ) in deleted
    assert (
        "kernelworx-unit-campaigns-ue1-dev",
        (("pk", f"JOIN_CODE#{_LANE_CODE}"), ("sk", "POINTER")),
    ) in deleted
    assert (
        "kernelworx-unit-campaigns-ue1-dev",
        (("pk", f"SCOUT_CAMPAIGN#{_LANE_CAMPAIGN}"), ("sk", "MEMBERSHIP_GUARD")),
    ) in deleted
    assert (
        "kernelworx-orders-ue1-dev",
        (("campaignId", f"CAMPAIGN#{_LANE_CAMPAIGN}"), ("orderId", _LANE_ORDER)),
    ) in deleted
    assert (
        "kernelworx-order-fulfillments-ue1-dev",
        (("pk", _LANE_ORDER), ("sk", "FULFILLMENT#2026-11-19T00:00:02Z#f1")),
    ) in deleted
    assert "inventory InventoryBalance row in lane Unit Campaign" in text
    assert "join-code pointer for lane Unit Campaign" in text
    assert "active-join guard" in text


def test_sweep_reports_every_lane_token_match_and_deletes_only_its_own(mod: ModuleType) -> None:
    d = StubDynamo(_lane_rows())
    out = io.StringIO()

    code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out)
    text = out.getvalue()
    survivors = _survivors(d)

    assert code == 1
    assert f"kernelworx-units-ue1-dev/UNIT#{_OTHER_UNIT}/METADATA" in survivors
    assert f"kernelworx-unit-campaigns-ue1-dev/UNIT_CAMPAIGN#{_OTHER_UC}/METADATA" in survivors
    assert f"kernelworx-inventory-ue1-dev/UNIT_CAMPAIGN#{_OTHER_UC}/PRODUCT#p1#BALANCE" in survivors
    assert f"kernelworx-orders-ue1-dev/CAMPAIGN#{_OTHER_CAMPAIGN}/{_OTHER_ORDER}" in survivors
    assert f"kernelworx-accounts-ue1-dev/ACCOUNT#{_ADMIN_SUB}" in survivors, "identities outlive a lane"
    assert f"kernelworx-units-ue1-dev/UNIT#{_LANE_UNIT}/GRANT#ACCOUNT#someone-else" in survivors
    assert (
        f"kernelworx-unit-campaigns-ue1-dev/UNIT_CAMPAIGN#{_LANE_UC}/MEMBERSHIP#PROFILE#{_OTHER_PROFILE}" in survivors
    )
    assert (
        f"kernelworx-inventory-ue1-dev/UNIT_CAMPAIGN#{_LANE_UC}/PRODUCT#p1#CUSTODY#PROFILE#{_OTHER_PROFILE}"
        in survivors
    )
    assert f"kernelworx-inventory-ue1-dev/UNIT_CAMPAIGN#{_LANE_UC}/MOVEMENT#2026-11-19T00:00:00Z#m1" in survivors, (
        "the lane's own movement trail is append-only history, never a teardown target"
    )
    assert f"kernelworx-inventory-ue1-dev/UNIT_CAMPAIGN#{_LANE_UC}/MOVEMENT#2026-11-19T00:00:01Z#m2" in survivors
    assert (
        f"kernelworx-unit-campaigns-ue1-dev/IDEM#someone-else#joinUnitCampaign#{_LANE_CODE}"
        "/IDEM#deadbeef-2222-4222-8222-222222222222"
    ) in survivors
    assert (
        f"kernelworx-unit-campaigns-ue1-dev/IDEM#{_ADMIN_SUB}#joinUnitCampaign#{_OTHER_CODE}"
        "/IDEM#9b1c2d3e-3333-4333-8333-333333333333"
    ) in survivors
    assert "kept   units" in text and "not a fixture identity" in text
    assert "that profile is not this lane" in text
    assert "written by ACCOUNT#someone-else, not a fixture identity" in text
    assert "names a lane resource but no fixture identity wrote it" in text
    assert "HISTORY  inventory" in text, "history is reported as history, not as a row the sweep could not remove"
    assert "append-only inventory movement history in lane Unit Campaign" in text
    assert _OTHER_CODE not in out.getvalue(), "a marker no lane token names is not this sweep's business"
    assert "UNKNOWN  units" in text
    assert "row shape 'SOMETHING#ELSE' on lane Unit" in text, "a shape no rule describes is reported, never deleted"
    assert "5 row(s) a rule reviewed and left" in text, "another tenant's rows are the proof, and they pass"
    assert "1 row(s) a lane token names are UNRESOLVED" in text
    assert "1 row(s) of this lane's own append-only history are retained on purpose and are NOT cleaned" in text


def test_a_guard_needs_its_exact_campaign_identity(mod: ModuleType) -> None:
    rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(
                pk=f"SCOUT_CAMPAIGN#CAMPAIGN#{_LANE_CAMPAIGN}",
                sk="MEMBERSHIP_GUARD",
                campaignId=f"CAMPAIGN#{_LANE_CAMPAIGN}",
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
            _item(
                pk=f"SCOUT_CAMPAIGN#CAMPAIGN#{_OTHER_CAMPAIGN}",
                sk="MEMBERSHIP_GUARD",
                campaignId=f"CAMPAIGN#{_OTHER_CAMPAIGN}",
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens([f"data-id={_LANE}", f"profile={_LANE_PROFILE}"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 1, (
        "a guard nobody may be said to own is unresolved residue, not a survivor to pass over"
    )
    deleted = {tuple(sorted(k.items())) for _t, k in d.deleted}
    text = out.getvalue()

    assert deleted == set(), "no Campaign token, no guard delete"
    assert (("pk", f"SCOUT_CAMPAIGN#CAMPAIGN#{_OTHER_CAMPAIGN}"), ("sk", "MEMBERSHIP_GUARD")) not in deleted
    assert "that Campaign is not named, and one profile holds a guard per Campaign" in text
    assert "2 row(s) a lane token names are UNRESOLVED" in text


def test_a_named_campaign_takes_the_guard_its_roster_row_points_at(mod: ModuleType) -> None:
    rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(
                pk=f"SCOUT_CAMPAIGN#CAMPAIGN#{_OTHER_CAMPAIGN}",
                sk="MEMBERSHIP_GUARD",
                campaignId=f"CAMPAIGN#{_OTHER_CAMPAIGN}",
                profileId=f"PROFILE#{_OTHER_PROFILE}",
            ),
            _item(
                pk=f"SCOUT_CAMPAIGN#CAMPAIGN#{_LANE_CAMPAIGN}",
                sk="MEMBERSHIP_GUARD",
                campaignId=f"CAMPAIGN#{_LANE_CAMPAIGN}",
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
            _item(
                pk=f"UNIT_CAMPAIGN#{_OTHER_UC}",
                sk=f"MEMBERSHIP#PROFILE#{_LANE_PROFILE}",
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
        ]
    }
    d = StubDynamo(rows)
    tokens, problems = mod.parse_lane_tokens(
        [
            f"data-id={_LANE}",
            f"unit-campaign={_OTHER_UC}",
            f"campaign={_LANE_CAMPAIGN}",
            f"profile={_LANE_PROFILE}",
        ]
    )
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, io.StringIO()) == 0
    deleted = {tuple(sorted(k.items())) for _t, k in d.deleted}

    assert (("pk", f"SCOUT_CAMPAIGN#CAMPAIGN#{_LANE_CAMPAIGN}"), ("sk", "MEMBERSHIP_GUARD")) in deleted
    assert (("pk", f"UNIT_CAMPAIGN#{_OTHER_UC}"), ("sk", f"MEMBERSHIP#PROFILE#{_LANE_PROFILE}")) in deleted
    assert all(_OTHER_PROFILE not in str(key) for key in deleted), "another run's guard is not this run's"


def test_the_lane_grant_and_its_own_membership_are_removed(mod: ModuleType) -> None:
    d = StubDynamo(_lane_rows(residue=False))

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), io.StringIO()) == 0
    deleted = {tuple(sorted(k.items())) for _t, k in d.deleted}

    assert (("pk", f"UNIT#{_LANE_UNIT}"), ("sk", f"GRANT#ACCOUNT#{_ADMIN_SUB}")) in deleted
    assert (("pk", f"UNIT_CAMPAIGN#{_LANE_UC}"), ("sk", f"MEMBERSHIP#PROFILE#{_LANE_PROFILE}")) in deleted


class CatalogClaimDynamo(StubDynamo):
    def __init__(self, tables: Dict[str, List[Dict[str, Any]]], catalog: Dict[str, Any]) -> None:
        super().__init__(tables)
        self.catalog = catalog
        self.transactions: List[List[Dict[str, Any]]] = []
        self.fail_claim = False
        self.get_item_error: Exception | None = None
        self.transact_error: Exception | None = None

    def get_item(self, *, TableName: str, Key: Dict[str, Any], ConsistentRead: bool) -> Dict[str, Any]:
        assert ConsistentRead is True
        if TableName == "kernelworx-catalogs-ue1-dev":
            assert Key == {"catalogId": {"S": "CATALOG#lane"}}
            if self.get_item_error is not None:
                raise self.get_item_error
            if self.fail_claim:
                raise DeleteRejected("AccessDeniedException")
            return {"Item": self.catalog}
        return super().get_item(TableName=TableName, Key=Key)

    def transact_write_items(self, *, TransactItems: List[Dict[str, Any]]) -> None:
        if self.transact_error is not None:
            raise self.transact_error
        if self.fail_claim:
            raise DeleteRejected("AccessDeniedException")
        self.transactions.append(TransactItems)
        metadata = TransactItems[0]["Delete"]
        self.delete_item(TableName=metadata["TableName"], Key=metadata["Key"])


def _campaign_metadata_row(*, claimed: bool = True) -> Dict[str, Any]:
    row = _item(
        pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
        sk="METADATA",
        catalogId="CATALOG#lane",
        createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
    )
    if claimed:
        row["catalogClaimed"] = {"BOOL": True}
    return row


def test_sweep_releases_the_catalog_claim_with_the_campaign_delete(mod: ModuleType) -> None:
    d = CatalogClaimDynamo(
        {"kernelworx-unit-campaigns-ue1-dev": [_campaign_metadata_row()]},
        {"catalogId": {"S": "CATALOG#lane"}, "unitCampaignCount": {"N": "1"}},
    )
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}"])
    assert not problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, io.StringIO()) == 0
    assert len(d.transactions) == 1
    delete = d.transactions[0][0]["Delete"]
    update = d.transactions[0][1]["Update"]
    assert delete["TableName"] == "kernelworx-unit-campaigns-ue1-dev"
    assert update["UpdateExpression"] == "SET unitCampaignCount = unitCampaignCount - :one"
    assert update["ConditionExpression"] == "unitCampaignCount > :zero"
    assert d.catalog is not None


def test_sweep_deletes_a_pre_counter_campaign_without_touching_a_counter(mod: ModuleType) -> None:
    d = CatalogClaimDynamo(
        {"kernelworx-unit-campaigns-ue1-dev": [_campaign_metadata_row()]},
        {"catalogId": {"S": "CATALOG#lane"}},
    )
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}"])
    assert not problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, io.StringIO()) == 0
    assert d.transactions == []
    assert len(d.deleted) == 1


def test_sweep_fails_closed_when_the_catalog_claim_cannot_be_released(mod: ModuleType) -> None:
    d = CatalogClaimDynamo(
        {"kernelworx-unit-campaigns-ue1-dev": [_campaign_metadata_row()]},
        {"catalogId": {"S": "CATALOG#lane"}, "unitCampaignCount": {"N": "1"}},
    )
    d.fail_claim = True
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}"])
    assert not problems
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 1
    assert "FAILED row   unit-campaigns" in out.getvalue()
    assert len(d.tables["kernelworx-unit-campaigns-ue1-dev"]) == 1


def _access_denied_client_error(operation: str, action: str, table: str) -> ClientError:
    return ClientError(
        {
            "Error": {
                "Code": "AccessDeniedException",
                "Message": (
                    "User: arn:aws:iam::750620721302:user/kernelworx-qa-ue1-dev is not authorized to perform: "
                    f"{action} on resource: arn:aws:dynamodb:us-east-1:750620721302:table/{table} "
                    f"because no identity-based policy allows the {action} action"
                ),
            }
        },
        operation,
    )


@pytest.mark.parametrize(
    ("error_attr", "operation", "action"),
    [
        ("get_item_error", "GetItem", "dynamodb:GetItem"),
        ("transact_error", "TransactWriteItems", "dynamodb:UpdateItem"),
    ],
)
def test_sweep_reports_catalog_access_denied_by_action_and_keeps_row_as_residue(
    mod: ModuleType, error_attr: str, operation: str, action: str
) -> None:
    d = CatalogClaimDynamo(
        {"kernelworx-unit-campaigns-ue1-dev": [_campaign_metadata_row()]},
        {"catalogId": {"S": "CATALOG#lane"}, "unitCampaignCount": {"N": "1"}},
    )
    setattr(d, error_attr, _access_denied_client_error(operation, action, "kernelworx-catalogs-ue1-dev"))
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}"])
    assert not problems
    out = io.StringIO()

    code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out)
    text = out.getvalue()

    assert code == 1
    assert f"BLOCKED kernelworx-catalogs-ue1-dev: {action} is not granted to this identity" in text
    assert f"kept as residue (kernelworx-catalogs-ue1-dev denied {action}; catalog claim not released)" in text
    assert f"catalog claim release was denied (kernelworx-catalogs-ue1-dev: {action})" in text
    assert f"LEFT   unit-campaigns     UNIT_CAMPAIGN#{_LANE_UC}/METADATA" in text
    assert f"UNIT_CAMPAIGN#{_LANE_UC}/METADATA  ClientError" not in text
    assert len(d.tables["kernelworx-unit-campaigns-ue1-dev"]) == 1


def test_sweep_does_not_blame_catalogs_when_unit_campaign_delete_is_denied(mod: ModuleType) -> None:
    d = CatalogClaimDynamo(
        {"kernelworx-unit-campaigns-ue1-dev": [_campaign_metadata_row()]},
        {"catalogId": {"S": "CATALOG#lane"}, "unitCampaignCount": {"N": "1"}},
    )
    d.transact_error = _access_denied_client_error(
        "TransactWriteItems", "dynamodb:DeleteItem", "kernelworx-unit-campaigns-ue1-dev"
    )
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}"])
    assert not problems
    out = io.StringIO()

    code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out)
    text = out.getvalue()

    assert code == 1
    assert "BLOCKED kernelworx-catalogs-ue1-dev" not in text
    assert f"FAILED row   unit-campaigns     UNIT_CAMPAIGN#{_LANE_UC}/METADATA  ClientError" in text
    assert len(d.tables["kernelworx-unit-campaigns-ue1-dev"]) == 1


def test_sweep_prints_each_catalog_blocked_line_once_across_multiple_rows(mod: ModuleType) -> None:
    second_row = _item(
        pk=f"UNIT_CAMPAIGN#{_OTHER_UC}",
        sk="METADATA",
        catalogId="CATALOG#lane",
        createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
    )
    d = CatalogClaimDynamo(
        {"kernelworx-unit-campaigns-ue1-dev": [_campaign_metadata_row(), second_row]},
        {"catalogId": {"S": "CATALOG#lane"}, "unitCampaignCount": {"N": "2"}},
    )
    d.get_item_error = _access_denied_client_error("GetItem", "dynamodb:GetItem", "kernelworx-catalogs-ue1-dev")
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}", f"unit-campaign={_OTHER_UC}"])
    assert not problems
    out = io.StringIO()

    code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out)
    text = out.getvalue()

    assert code == 1
    assert text.count("BLOCKED kernelworx-catalogs-ue1-dev: dynamodb:GetItem is not granted to this identity") == 1
    assert text.count("kept as residue (kernelworx-catalogs-ue1-dev denied dynamodb:GetItem;") == 2
    assert len(d.tables["kernelworx-unit-campaigns-ue1-dev"]) == 2


def test_down_reports_catalog_access_denied_by_action_and_keeps_row_as_residue(mod: ModuleType) -> None:
    users = _fixture_users(mod)
    users[0]["sub"] = _ADMIN_SUB
    c = StubCognito(users=users)
    d = CatalogClaimDynamo(
        {"kernelworx-unit-campaigns-ue1-dev": [_campaign_metadata_row()]},
        {"catalogId": {"S": "CATALOG#lane"}, "unitCampaignCount": {"N": "1"}},
    )
    d.get_item_error = _access_denied_client_error("GetItem", "dynamodb:GetItem", "kernelworx-catalogs-ue1-dev")
    out = io.StringIO()

    code = mod.apply_down(c, d, assume_yes=True, out=out, secrets_file="does-not-exist.json")
    text = out.getvalue()

    assert code == 1
    assert "BLOCKED kernelworx-catalogs-ue1-dev: dynamodb:GetItem is not granted to this identity" in text
    assert "kept as residue (kernelworx-catalogs-ue1-dev denied dynamodb:GetItem; catalog claim not released)" in text
    assert "_CatalogClaimDenied" not in text
    assert len(d.tables["kernelworx-unit-campaigns-ue1-dev"]) == 1


def test_catalog_metadata_pks_paginates_consistently(mod: ModuleType) -> None:
    calls: List[Dict[str, Any]] = []

    class PagedDynamo:
        def scan(self, **kwargs: Any) -> Dict[str, Any]:
            calls.append(kwargs)
            if "ExclusiveStartKey" not in kwargs:
                return {
                    "Items": [{"pk": {"S": "UNIT_CAMPAIGN#a"}}],
                    "LastEvaluatedKey": {"pk": {"S": "UNIT_CAMPAIGN#a"}},
                }
            return {"Items": [{"pk": {"S": "UNIT_CAMPAIGN#b"}}]}

    pks = mod._catalog_metadata_pks(PagedDynamo(), "CATALOG#lane")
    assert pks == ["UNIT_CAMPAIGN#a", "UNIT_CAMPAIGN#b"]
    assert len(calls) == 2
    assert all(call["ConsistentRead"] is True for call in calls)
    assert calls[1]["ExclusiveStartKey"] == {"pk": {"S": "UNIT_CAMPAIGN#a"}}


def _scoped_total(unit_campaign: str, campaign: str, *, cents: str, sk: str = "SHOW_AND_SELL_TOTAL") -> Dict[str, Any]:
    return _item(
        pk=f"UNIT_CAMPAIGN#{unit_campaign}#SCOUT_CAMPAIGN#CAMPAIGN#{campaign}",
        sk=sk,
        entityType="ScoutCampaignShowAndSellTotal",
        unitCampaignId=unit_campaign,
        campaignId=f"CAMPAIGN#{campaign}",
        profileId=f"PROFILE#{_LANE_PROFILE}",
        approvedAmountCents=cents,
        version="5",
        updatedAt="2026-12-02T00:00:00Z",
    )


def _scoped_total_rows() -> Dict[str, List[Dict[str, Any]]]:
    return {
        "kernelworx-unit-campaigns-ue1-dev": [
            _scoped_total(_LANE_UC, _LANE_CAMPAIGN, cents="16334"),
            _scoped_total(_OTHER_UC, _OTHER_CAMPAIGN, cents="5000"),
            _scoped_total(_LANE_UC, _OTHER_CAMPAIGN, cents="100"),
            _scoped_total(_OTHER_UC, _LANE_CAMPAIGN, cents="200"),
            _scoped_total(_LANE_UC, _LANE_CAMPAIGN, cents="1", sk="SOMETHING#ELSE"),
        ]
    }


def _half_matched_total_rows() -> Dict[str, List[Dict[str, Any]]]:
    return {
        "kernelworx-unit-campaigns-ue1-dev": [
            _scoped_total(_LANE_UC, _OTHER_CAMPAIGN, cents="100"),
            _scoped_total(_OTHER_UC, _LANE_CAMPAIGN, cents="200"),
            _scoped_total(_OTHER_UC, _OTHER_CAMPAIGN, cents="5000"),
        ]
    }


def test_a_scoped_credit_total_is_swept_by_its_pair_of_campaigns(mod: ModuleType) -> None:
    d = StubDynamo(_scoped_total_rows())
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens(
        [f"data-id={_LANE}", f"unit-campaign={_LANE_UC}", f"campaign={_LANE_CAMPAIGN}"]
    )
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 1
    deleted = {tuple(sorted(k.items())) for _t, k in d.deleted}
    text = out.getvalue()

    assert (
        ("pk", f"UNIT_CAMPAIGN#{_LANE_UC}#SCOUT_CAMPAIGN#CAMPAIGN#{_LANE_CAMPAIGN}"),
        ("sk", "SHOW_AND_SELL_TOTAL"),
    ) in deleted
    assert (
        f"scoped Show & Sell credit total of lane Scout Campaign {_LANE_CAMPAIGN} on lane Unit Campaign {_LANE_UC}"
        in text
    )
    foreign = f"UNIT_CAMPAIGN#{_OTHER_UC}#SCOUT_CAMPAIGN#CAMPAIGN#{_OTHER_CAMPAIGN}"
    assert foreign not in text, "another run's whole pair is not this sweep's business, reported or otherwise"
    assert all(foreign != key.get("pk", "") for _t, key in d.deleted)
    assert "LEFT" not in text, "the read-back must not find the swept total standing again"
    assert "3 row(s) a lane token names are UNRESOLVED" in text, (
        "the half-matched rows and the unruled shape are reported"
    )


def test_a_scoped_total_is_attributed_by_both_campaigns_never_one(mod: ModuleType) -> None:
    for named in (f"unit-campaign={_LANE_UC}", f"campaign={_LANE_CAMPAIGN}"):
        d = StubDynamo(_half_matched_total_rows())
        out = io.StringIO()
        tokens, problems = mod.parse_lane_tokens([f"data-id={_LANE}", named])
        assert not problems, problems

        code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out)
        text = out.getvalue()

        assert code == 1, f"{named}: a total nobody may be said to own is residue, not a survivor to pass over"
        assert d.deleted == [], f"{named}: one named half deletes nothing"
        assert "1 row(s) a lane token names are UNRESOLVED" in text, text
        assert "belongs to the pair of Campaigns, not to either half alone" in text, text


def test_a_shape_inside_the_scoped_total_partition_is_reported_and_left(mod: ModuleType) -> None:
    d = StubDynamo(_scoped_total_rows())
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens(
        [f"data-id={_LANE}", f"unit-campaign={_LANE_UC}", f"campaign={_LANE_CAMPAIGN}"]
    )
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 1
    deleted = {tuple(sorted(k.items())) for _t, k in d.deleted}

    assert (
        ("pk", f"UNIT_CAMPAIGN#{_LANE_UC}#SCOUT_CAMPAIGN#CAMPAIGN#{_LANE_CAMPAIGN}"),
        ("sk", "SOMETHING#ELSE"),
    ) not in deleted
    assert (
        ("pk", f"UNIT_CAMPAIGN#{_LANE_UC}#SCOUT_CAMPAIGN#CAMPAIGN#{_LANE_CAMPAIGN}"),
        ("sk", "SHOW_AND_SELL_TOTAL"),
    ) in deleted
    assert "row shape 'SOMETHING#ELSE' in lane Unit Campaign" in out.getvalue()


def test_a_token_naming_another_run_matches_nothing_here(mod: ModuleType) -> None:
    d = StubDynamo(_lane_rows())
    other, problems = mod.parse_lane_tokens(
        [
            "data-id=stage2-1118133",
            f"unit={_OTHER_UNIT}",
            f"unit-campaign={_OTHER_UC}",
            f"campaign={_OTHER_CAMPAIGN}",
            f"profile={_OTHER_PROFILE}",
            f"order={_OTHER_ORDER}",
            f"join-code={_OTHER_CODE}",
        ]
    )
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, other, io.StringIO()) == 0
    deleted_keys = {k["pk"] if "pk" in k else k["campaignId"] for _t, k in d.deleted}

    assert _LANE_UNIT not in deleted_keys
    assert _LANE_UC not in deleted_keys
    assert all(_LANE_PROFILE not in str(k) for _t, k in d.deleted)


@pytest.mark.parametrize(
    "value",
    [
        "stage2-1118140",
        "unit=11111111-1111-4111-8111-11111111",
        "unit=111111111111111111111111111111111111",
        "data-id=ab",
        "data-id=stage2",
        "join-code=ABCD1234",
        "join-code=abcd1234efgh5678",
        "order=ORDER#44444444-4444-4444-8444-444444444444",
        "profile=PROFILE#66666666-6666-4666-8666-666666666666",
        "tenant=66666666-6666-4666-8666-666666666666",
        "id=x",
    ],
)
def test_an_ambiguous_token_is_refused_before_any_table_is_read(mod: ModuleType, value: str) -> None:
    tokens, problems = mod.parse_lane_tokens([value])

    assert problems, f"{value!r} should be refused"
    assert not any(tokens[kind] for kind in tokens)


def test_a_valid_token_set_is_accepted_exactly(mod: ModuleType) -> None:
    tokens, problems = mod.parse_lane_tokens(
        [
            f"data-id={_LANE}",
            f"unit={_LANE_UNIT}",
            f"unit-campaign={_LANE_UC}",
            f"campaign={_LANE_CAMPAIGN}",
            f"profile={_LANE_PROFILE}",
            f"order={_LANE_ORDER}",
            f"join-code={_LANE_CODE}",
            f"idem={_LANE}-stock-receipt",
        ]
    )

    assert not problems
    assert tokens["data-id"] == {_LANE}
    assert tokens["idem"] == {f"{_LANE}-stock-receipt"}
    assert len(tokens["unit"]) == 1


def test_a_named_idempotency_key_selects_its_marker_and_no_other(mod: ModuleType) -> None:
    rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(pk=f"IDEM#{_ADMIN_SUB}#joinUnitCampaign#{_OTHER_CODE}", sk=f"IDEM#{_LANE}-odd-key"),
            _item(
                pk=f"IDEM#{_ADMIN_SUB}#joinUnitCampaign#{_OTHER_CODE}", sk="IDEM#deadbeef-2222-4222-8222-222222222222"
            ),
        ]
    }
    d = StubDynamo(rows)
    tokens, problems = mod.parse_lane_tokens([f"idem={_LANE}-odd-key"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, io.StringIO()) == 0
    assert [k["sk"] for _t, k in d.deleted] == [f"IDEM#{_LANE}-odd-key"]


def test_a_named_idempotency_key_never_reaches_another_actors_marker(mod: ModuleType) -> None:
    shared_key = "deadbeef-2222-4222-8222-222222222222"
    rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(pk=f"IDEM#{_ADMIN_SUB}#joinUnitCampaign#{_LANE_CODE}", sk=f"IDEM#{shared_key}"),
            _item(pk=f"IDEM#someone-else#joinUnitCampaign#{_LANE_CODE}", sk=f"IDEM#{shared_key}"),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens([f"idem={shared_key}", f"join-code={_LANE_CODE}"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 0
    text = out.getvalue()

    assert [k["pk"] for _t, k in d.deleted] == [f"IDEM#{_ADMIN_SUB}#joinUnitCampaign#{_LANE_CODE}"]
    assert (
        f"kernelworx-unit-campaigns-ue1-dev/IDEM#someone-else#joinUnitCampaign#{_LANE_CODE}/IDEM#{shared_key}"
        in _survivors(d)
    )
    assert "*" * 16 in text, "the report masks the join code in the row it names"
    assert "names a lane resource but no fixture identity wrote it" in text


def test_a_shape_no_rule_describes_fails_the_sweep_closed(mod: ModuleType) -> None:
    rows = {"kernelworx-unit-campaigns-ue1-dev": [_item(pk=f"UNIT_CAMPAIGN#{_LANE_UC}", sk="REPORT#pending")]}
    d = StubDynamo(rows)
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 1
    text = out.getvalue()

    assert "UNKNOWN  unit-campaigns" in text
    assert "row shape 'REPORT#pending' on lane Unit Campaign" in text
    assert "1 row(s) a lane token names are UNRESOLVED" in text
    assert d.deleted == [], "a row nobody reviewed is never deleted"


def test_the_lanes_own_history_is_residue_the_gate_stays_open_on(mod: ModuleType) -> None:
    rows = {
        "kernelworx-inventory-ue1-dev": [
            _item(pk=f"UNIT_CAMPAIGN#{_LANE_UC}", sk="PRODUCT#p1#BALANCE", entityType="InventoryBalance"),
            _item(
                pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
                sk="MOVEMENT#2026-11-19T00:00:00Z#m1",
                entityType="InventoryMovement",
                actorAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 1
    text = out.getvalue()

    assert [k["sk"] for _t, k in d.deleted] == ["PRODUCT#p1#BALANCE"], "the position goes, the trail stays"
    assert "HISTORY  inventory" in text
    assert "kept   inventory" not in text, "the lane's own trail is not another tenant's row"
    assert "1 row(s) of this lane's own append-only history are retained on purpose and are NOT cleaned" in text


def test_only_reviewed_foreign_survivors_leave_the_sweep_clean(mod: ModuleType) -> None:
    d = StubDynamo(_lane_rows(residue=False))
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out) == 0
    text = out.getvalue()

    assert "UNKNOWN" not in text and "HISTORY" not in text
    assert "5 row(s) a rule reviewed and left" in text
    assert "a re-scan finds no row these rules call this lane" in text


def test_a_verdict_this_command_does_not_know_about_fails_closed(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        mod, "_lane_rule", lambda label, item, tokens, subs: ("quarantine", "a class this command has never heard of")
    )
    d = StubDynamo({"kernelworx-units-ue1-dev": [_item(pk=f"UNIT#{_LANE_UNIT}", sk="METADATA")]})
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out) == 1
    text = out.getvalue()

    assert "rule verdict 'quarantine' is not one of" in text
    assert d.deleted == []


def test_every_rule_verdict_is_a_class_the_sweep_reports(mod: ModuleType) -> None:
    import ast

    tree = ast.parse(SCRIPT_REL.read_text(encoding="utf-8"))
    verdicts: set[str] = set()
    for fn in ast.walk(tree):
        if not (isinstance(fn, ast.FunctionDef) and fn.name.startswith("_rule_")):
            continue
        for ret in ast.walk(fn):
            value = ret.value if isinstance(ret, ast.Return) else None
            if isinstance(value, ast.Tuple) and value.elts:
                first = value.elts[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    verdicts.add(first.value)

    assert {"delete", "keep", "unknown", "history"} <= verdicts, sorted(verdicts)
    assert verdicts <= set(mod.LANE_VERDICTS), (
        f"a rule returned {sorted(verdicts - set(mod.LANE_VERDICTS))}, which sweep_lane_rows cannot classify"
    )


def test_attribution_alone_never_deletes_an_inventory_row(mod: ModuleType) -> None:
    d = StubDynamo(_lane_rows(residue=False))
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens([f"data-id={_LANE}", f"unit={_LANE_UNIT}", f"profile={_LANE_PROFILE}"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 0
    assert [t for t, _k in d.deleted if t == "kernelworx-inventory-ue1-dev"] == []
    assert f"reach {'kernelworx-inventory-ue1-dev':<34} scanned, 0 row(s) named by these tokens" in out.getvalue()


def test_a_join_code_never_reaches_the_report(mod: ModuleType) -> None:
    d = StubDynamo(_lane_rows(residue=False))
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out) == 0

    assert _LANE_CODE not in out.getvalue(), "a live join code must not be pasted into an issue"


def test_the_sweep_says_which_tables_it_could_actually_read(mod: ModuleType) -> None:
    out = io.StringIO()
    mod.sweep_lane_rows(StubDynamo(_lane_rows()), {_ADMIN_SUB}, _lane_tokens(mod), out)
    text = out.getvalue()

    for table in mod.SWEEP_TABLES.values():
        assert f"reach {table[0]:<34} scanned" in text


def test_a_lane_row_the_delete_left_behind_fails_the_sweep(mod: ModuleType) -> None:
    d = StubDynamo(
        _lane_rows(),
        fail_keys={"kernelworx-inventory-ue1-dev": [{"pk": f"UNIT_CAMPAIGN#{_LANE_UC}", "sk": "PRODUCT#p1#BALANCE"}]},
    )
    out = io.StringIO()

    code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out)
    text = out.getvalue()

    assert code == 1
    assert "FAILED row   inventory" in text
    assert f"LEFT   inventory          UNIT_CAMPAIGN#{_LANE_UC}/PRODUCT#p1#BALANCE" in text


def test_a_table_the_identity_cannot_read_is_reported_blocked_and_the_sweep_fails(mod: ModuleType) -> None:
    d = DeniedScanDynamo(_lane_rows(), denied=["kernelworx-inventory-ue1-dev"])
    out = io.StringIO()

    code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out)
    text = out.getvalue()

    assert code == 1
    assert "BLOCKED kernelworx-inventory-ue1-dev: dynamodb:Scan is not granted to this identity" in text
    assert "1 table(s) could not be read by this identity (kernelworx-inventory-ue1-dev: dynamodb:Scan)" in text
    assert all(table != "kernelworx-inventory-ue1-dev" for table, _key in d.deleted), "a denied table is not swept"


def test_a_read_that_fails_for_another_reason_is_not_blamed_on_a_missing_grant(mod: ModuleType) -> None:
    d = DeniedScanDynamo(
        _lane_rows(),
        denied=["kernelworx-orders-ue1-dev"],
        message="Could not connect to the endpoint URL: https://dynamodb.us-east-1.amazonaws.com/",
    )
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out) == 1
    text = out.getvalue()

    assert "BLOCKED kernelworx-orders-ue1-dev: ScanRejected: Could not connect" in text
    assert "kernelworx-orders-ue1-dev: ScanRejected)" in text
    assert "dynamodb:Scan is not granted" not in text


def test_an_explicit_order_token_deletes_the_order_without_a_profile_token(mod: ModuleType) -> None:
    rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(
                pk=f"SCOUT_CAMPAIGN#{_OTHER_CAMPAIGN}",
                sk="MEMBERSHIP_GUARD",
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
            _item(
                pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
                sk=f"MEMBERSHIP#PROFILE#{_LANE_PROFILE}",
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
        ],
        "kernelworx-orders-ue1-dev": [
            _item(
                campaignId=f"CAMPAIGN#{_LANE_CAMPAIGN}",
                orderId=_LANE_ORDER,
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
            _item(
                campaignId=f"CAMPAIGN#{_LANE_CAMPAIGN}",
                orderId=_OTHER_ORDER,
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
        ],
        "kernelworx-order-fulfillments-ue1-dev": [
            _item(pk=_LANE_ORDER, sk="FULFILLMENT#2026-11-19T00:00:02Z#f1", campaignId=f"CAMPAIGN#{_LANE_CAMPAIGN}"),
        ],
    }
    d = StubDynamo(rows)
    tokens, problems = mod.parse_lane_tokens(
        [
            f"unit-campaign={_LANE_UC}",
            f"order={_LANE_ORDER}",
        ]
    )
    assert not problems, problems
    out = io.StringIO()

    code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out)
    deleted = {(t, tuple(sorted(k.items()))) for t, k in d.deleted}

    assert code == 0, out.getvalue()
    assert (
        "kernelworx-orders-ue1-dev",
        (("campaignId", f"CAMPAIGN#{_LANE_CAMPAIGN}"), ("orderId", _LANE_ORDER)),
    ) in deleted
    assert (
        "kernelworx-order-fulfillments-ue1-dev",
        (("pk", _LANE_ORDER), ("sk", "FULFILLMENT#2026-11-19T00:00:02Z#f1")),
    ) in deleted
    assert (
        "kernelworx-orders-ue1-dev",
        (("campaignId", f"CAMPAIGN#{_LANE_CAMPAIGN}"), ("orderId", _OTHER_ORDER)),
    ) not in deleted
    assert (
        "kernelworx-unit-campaigns-ue1-dev",
        (("pk", f"UNIT_CAMPAIGN#{_LANE_UC}"), ("sk", f"MEMBERSHIP#PROFILE#{_LANE_PROFILE}")),
    ) not in deleted
    assert "UNKNOWN" not in out.getvalue()


def test_a_campaign_token_without_matching_order_still_requires_profile_token(mod: ModuleType) -> None:
    rows = {
        "kernelworx-orders-ue1-dev": [
            _item(
                campaignId=f"CAMPAIGN#{_LANE_CAMPAIGN}",
                orderId=_LANE_ORDER,
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
        ],
    }
    d = StubDynamo(rows)
    tokens, problems = mod.parse_lane_tokens([f"campaign={_LANE_CAMPAIGN}"])
    assert not problems, problems
    out = io.StringIO()

    code = mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out)

    assert code == 0, out.getvalue()
    assert d.deleted == []
    assert "kept   orders" in out.getvalue()
    assert "not named by this lane" in out.getvalue()


def test_the_residue_scan_follows_the_page_token(mod: ModuleType) -> None:

    class PagedDynamo(StubDynamo):
        def __init__(self, tables: Dict[str, List[Dict[str, Any]]]) -> None:
            super().__init__(tables)
            self.pages = 0

        def scan(self, *, TableName: str, **kwargs: Any) -> Dict[str, Any]:
            rows = self.tables.get(TableName, [])
            if not kwargs.get("ExclusiveStartKey"):
                self.pages += 1
                return {"Items": rows[:1], "LastEvaluatedKey": {"pk": "next"}} if len(rows) > 1 else {"Items": rows}
            return {"Items": rows[1:]}

    d = PagedDynamo(
        {
            "kernelworx-inventory-ue1-dev": [
                _item(pk=f"UNIT_CAMPAIGN#{_LANE_UC}", sk="PRODUCT#p1#BALANCE"),
                _item(pk=f"UNIT_CAMPAIGN#{_LANE_UC}", sk="PRODUCT#p2#BALANCE"),
            ]
        }
    )
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out) == 0
    assert len(d.deleted) == 2, "both pages are swept, not only the first"


def test_sweep_refuses_an_unbounded_run_and_a_run_that_deletes_nothing(mod: ModuleType) -> None:
    d = StubDynamo(_lane_rows())
    out = io.StringIO()
    empty_tokens = {kind: set() for kind in mod.TOKEN_SHAPES}

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, empty_tokens, out) == 1
    assert "refusing to run without a typed --lane" in out.getvalue()
    assert d.deleted == []

    again = io.StringIO()
    assert mod.sweep_lane_rows(StubDynamo(_lane_rows()), set(), _lane_tokens(mod), again) == 1
    assert "no fixture subs" in again.getvalue()


def test_sweep_never_touches_an_identity(mod: ModuleType) -> None:
    import inspect

    signature = inspect.signature(mod.sweep_lane_rows)

    assert [p.name for p in signature.parameters.values()][:2] == ["d", "subs"]
    assert "c" not in signature.parameters, "the sweeper holds no Cognito client"


def test_the_lane_token_kinds_are_the_sweepers_token_kinds(mod: ModuleType) -> None:
    from tests.e2e.utils import show_sell_stage2_support as stage2

    assert set(stage2.LANE_TOKEN_KINDS) <= set(mod.TOKEN_SHAPES), "the lane names a kind the sweeper refuses"
    assert set(mod.TOKEN_SHAPES) - set(stage2.LANE_TOKEN_KINDS) == {"idem", "show-and-sell"}, (
        "idem is the hand-run's narrowest form and show-and-sell the Stage 4 lane's: a lane reaches its own "
        "markers through the DATA_ID every key it sends is prefixed with, and a Stage 4 lane names its event "
        "partition by the showAndSellId it was answered — both kinds are added by the lane that emits them, "
        "so a new kind any lane must name belongs in that lane's token list too"
    )


def test_another_tenants_lane_shaped_marker_key_is_refused(mod: ModuleType) -> None:
    rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(pk=f"IDEM#someone-else#joinUnitCampaign#{_LANE_CODE}", sk=f"IDEM#{_LANE}-try-again"),
            _item(pk=f"IDEM#{_ADMIN_SUB}#joinUnitCampaign#{_LANE_CODE}", sk=f"IDEM#{_LANE}-mine"),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), out) == 0
    assert [k["sk"] for _t, k in d.deleted] == [f"IDEM#{_LANE}-mine"]
    assert "names a lane resource but no fixture identity wrote it" in out.getvalue()


def test_a_marker_key_segment_escaped_by_the_application_still_matches(mod: ModuleType) -> None:
    rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(
                pk=f"IDEM#{_ADMIN_SUB}#createOrder#CAMPAIGN%23{_LANE_CAMPAIGN}",
                sk="IDEM#f4090f4f-1111-4111-8111-111111111111",
            ),
        ]
    }
    d = StubDynamo(rows)

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _lane_tokens(mod), io.StringIO()) == 0
    assert [k["sk"] for _t, k in d.deleted] == ["IDEM#f4090f4f-1111-4111-8111-111111111111"]


def test_the_sweep_cli_requires_a_typed_lane_token_and_yes(mod: ModuleType) -> None:
    without_token = io.StringIO()
    assert mod.main(["qa_fixture.py", "sweep", "--yes"], out=without_token) == 2
    assert "at least one --lane" in without_token.getvalue()

    ambiguous = io.StringIO()
    assert mod.main(["qa_fixture.py", "sweep", "--lane", "stage2-1118140", "--yes"], out=ambiguous) == 2
    assert "refused" in ambiguous.getvalue()

    without_yes = io.StringIO()
    assert mod.main(["qa_fixture.py", "sweep", "--lane", f"unit={_LANE_UNIT}"], out=without_yes) == 2
    assert "--yes" in without_yes.getvalue()


def test_an_invalid_subcommand_prints_usage_not_the_stripped_docstring(mod: ModuleType) -> None:
    assert mod.__doc__ is None, "ADR-0001 stripped the module docstring"
    out = io.StringIO()
    assert mod.main(["qa_fixture.py", "--help"], out=out) == 2
    text = out.getvalue()
    assert "None" not in text, "the stripped docstring must never print"
    for action in ("status", "up", "down", "sweep"):
        assert action in text, f"{action} must be named in the usage"
    assert "--lane" in text and "--yes" in text, "the sweep flags must be named in the usage"


def test_down_asks_before_writing_and_aborts_on_any_answer_but_yes(mod: ModuleType) -> None:
    c = StubCognito(users=_fixture_users(mod))
    d = StubDynamo(_rows())
    out = io.StringIO()

    code = mod.apply_down(c, d, assume_yes=False, out=out, confirm=lambda _p: "n", secrets_file="does-not-exist.json")
    assert code == 1
    assert c.deleted == [] and d.deleted == []
    assert "aborted" in out.getvalue()


def test_down_removes_the_secrets_file_it_wrote(mod: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    c = StubCognito()
    mod.apply_up(c, io.StringIO(), secrets_file=str(path))
    assert path.exists()

    mod.apply_down(c, StubDynamo({}), assume_yes=True, out=io.StringIO(), secrets_file=str(path))
    assert not path.exists(), "teardown must not leave credentials behind"


def test_down_removes_a_stale_secrets_file_even_with_nothing_to_delete(mod: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    path.write_text('{"TEST_QA_SHOW_SELL_ADMIN_PASSWORD": "x"}', encoding="utf-8")
    out = io.StringIO()

    code = mod.apply_down(StubCognito(), StubDynamo({}), assume_yes=True, out=out, secrets_file=str(path))

    assert code == 0
    assert "nothing to delete" in out.getvalue()
    assert not path.exists(), "the empty path still has to drop the credentials"


def test_status_never_builds_a_dynamodb_client(mod: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:

    def no_dynamo() -> Any:
        raise AssertionError("status must not open a DynamoDB client")

    monkeypatch.setattr(mod, "cip", lambda: StubCognito())
    monkeypatch.setattr(mod, "ddb", no_dynamo)
    assert mod.main(["qa_fixture.py", "status"], io.StringIO()) == 0


def test_passwords_never_travel_through_argv_or_the_environment(mod: ModuleType) -> None:
    source = SCRIPT_REL.read_text()
    for banned in ("argparse", "--password", "load_dotenv", "TEST_OWNER_PASSWORD"):
        assert banned not in source, f"{banned} must not appear: credentials are generated here"
    assert "boto3.Session()" in source, "AWS identity comes from the ambient profile"


def test_signs_in_through_a_client_that_accepts_the_flow(mod: ModuleType, tmp_path: Path) -> None:
    c = StubCognito(
        clients=[
            {"ClientId": "client-no-flow", "ClientName": "KernelWorx-Web"},
            {"ClientId": "client-real", "ClientName": "KernelWorx-Web"},
        ]
    )
    values = mod.apply_up(c, io.StringIO(), secrets_file=str(tmp_path / "secrets.json"))
    out = io.StringIO()

    assert mod.sign_in_proof(c, values, out) is True
    assert "ok via client client-real" in out.getvalue()


def test_sign_in_proof_fails_loudly_when_no_client_accepts_the_flow(mod: ModuleType, tmp_path: Path) -> None:
    c = StubCognito(clients=[{"ClientId": "nope", "ClientName": "KernelWorx-Web"}])
    values = mod.apply_up(c, io.StringIO(), secrets_file=str(tmp_path / "secrets.json"))
    out = io.StringIO()

    assert mod.sign_in_proof(c, values, out) is False
    assert "FAILED" in out.getvalue()


def test_secrets_file_location_is_documented_and_outside_the_tree(mod: ModuleType) -> None:
    assert mod.SECRETS_FILE.startswith(os.path.expanduser("~")) or "QA_FIXTURE_SECRETS_FILE" in os.environ
    assert not mod.SECRETS_FILE.startswith(str(Path.cwd())), "secrets must not land in the repository"


def _stage4_tokens(mod: ModuleType) -> Dict[str, set[str]]:
    tokens, problems = mod.parse_lane_tokens(
        [
            f"data-id={_LANE}",
            f"unit={_LANE_UNIT}",
            f"unit-campaign={_LANE_UC}",
            f"campaign={_LANE_CAMPAIGN}",
            f"profile={_LANE_PROFILE}",
            f"join-code={_LANE_CODE}",
            f"show-and-sell={_LANE_SS}",
        ]
    )
    assert not problems, problems
    return tokens


def test_a_named_show_and_sell_partition_is_swept_whole_and_its_foreigners_survive(mod: ModuleType) -> None:
    rows = {
        "kernelworx-show-and-sells-ue1-dev": [
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="METADATA",
                entityType="ShowAndSell",
                unitCampaignId=_LANE_UC,
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(pk=f"SHOW_AND_SELL#{_LANE_SS}", sk="SLOT#slot-1", entityType="ShowAndSellSlot"),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk=f"SIGNUP#slot-1#PROFILE#{_LANE_PROFILE}",
                entityType="ShowAndSellSignup",
                profileId=f"PROFILE#{_LANE_PROFILE}",
                signedUpByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk=f"SIGNUP#slot-1#PROFILE#{_OTHER_PROFILE}",
                entityType="ShowAndSellSignup",
                profileId=f"PROFILE#{_OTHER_PROFILE}",
            ),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="SALE#sale-1",
                entityType="ShowAndSellSale",
                enteredByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="SALE#sale-1#REVISION#1",
                entityType="ShowAndSellSaleRevision",
                correctedByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="SALE#sale-2",
                entityType="ShowAndSellSale",
                enteredByAccountId="ACCOUNT#someone-else",
            ),
            _item(pk=f"SHOW_AND_SELL#{_LANE_SS}", sk="WE_OWE#owe-1", entityType="WeOweObligation", saleId="sale-1"),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="WE_OWE#owe-1#FULFILLMENT#f1",
                entityType="WeOweFulfillment",
                actorAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="WE_OWE#owe-1#FULFILLMENT#f2",
                entityType="WeOweFulfillment",
                actorAccountId="ACCOUNT#someone-else",
            ),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="SALE#sale-3",
                entityType="ShowAndSellSale",
                enteredByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
                voidedByAccountId="ACCOUNT#someone-else",
            ),
            _item(
                pk=f"IDEM#{_ADMIN_SUB}#createShowAndSellSale#{_LANE_SS}",
                sk=f"IDEM#{_LANE}-sale-quinn",
            ),
            _item(pk=f"SHOW_AND_SELL#{_OTHER_SS}", sk="METADATA", entityType="ShowAndSell"),
            _item(pk="SOMETHING_ELSE", sk="x"),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _stage4_tokens(mod), out) == 0
    text = out.getvalue()
    deleted = {(t, tuple(sorted(k.items()))) for t, k in d.deleted}

    assert ("kernelworx-show-and-sells-ue1-dev", (("pk", f"SHOW_AND_SELL#{_LANE_SS}"), ("sk", "METADATA"))) in deleted
    assert (
        "kernelworx-show-and-sells-ue1-dev",
        (("pk", f"SHOW_AND_SELL#{_LANE_SS}"), ("sk", "SLOT#slot-1")),
    ) in deleted
    assert (
        "kernelworx-show-and-sells-ue1-dev",
        (("pk", f"SHOW_AND_SELL#{_LANE_SS}"), ("sk", f"SIGNUP#slot-1#PROFILE#{_LANE_PROFILE}")),
    ) in deleted
    assert (
        "kernelworx-show-and-sells-ue1-dev",
        (("pk", f"SHOW_AND_SELL#{_LANE_SS}"), ("sk", "SALE#sale-1")),
    ) in deleted
    assert (
        "kernelworx-show-and-sells-ue1-dev",
        (("pk", f"SHOW_AND_SELL#{_LANE_SS}"), ("sk", "SALE#sale-1#REVISION#1")),
    ) in deleted
    assert (
        "kernelworx-show-and-sells-ue1-dev",
        (("pk", f"SHOW_AND_SELL#{_LANE_SS}"), ("sk", "WE_OWE#owe-1")),
    ) in deleted
    assert (
        "kernelworx-show-and-sells-ue1-dev",
        (("pk", f"SHOW_AND_SELL#{_LANE_SS}"), ("sk", "WE_OWE#owe-1#FULFILLMENT#f1")),
    ) in deleted
    assert (
        "kernelworx-show-and-sells-ue1-dev",
        (("pk", f"IDEM#{_ADMIN_SUB}#createShowAndSellSale#{_LANE_SS}"), ("sk", f"IDEM#{_LANE}-sale-quinn")),
    ) in deleted
    survivors = _survivors(d)
    assert f"kernelworx-show-and-sells-ue1-dev/SHOW_AND_SELL#{_LANE_SS}/SALE#sale-2" in survivors
    assert (
        f"kernelworx-show-and-sells-ue1-dev/SHOW_AND_SELL#{_LANE_SS}/SIGNUP#slot-1#PROFILE#{_OTHER_PROFILE}"
        in survivors
    )
    assert f"kernelworx-show-and-sells-ue1-dev/SHOW_AND_SELL#{_LANE_SS}/SALE#sale-3" in survivors, (
        "a sale the lane entered but an outsider voided is not the lane's to delete"
    )
    assert f"kernelworx-show-and-sells-ue1-dev/SHOW_AND_SELL#{_LANE_SS}/WE_OWE#owe-1#FULFILLMENT#f2" in survivors, (
        "a fulfillment acted by an outsider names its author only in actorAccountId"
    )
    assert f"kernelworx-show-and-sells-ue1-dev/SHOW_AND_SELL#{_OTHER_SS}/METADATA" in survivors
    assert "that profile is not this lane's" in text
    assert "written by ACCOUNT#someone-else, not a fixture identity" in text
    assert _OTHER_SS not in text, "an event no token names is not this sweep's business"


def test_finalization_and_credit_rows_are_swept_by_author_not_by_partition(mod: ModuleType) -> None:
    rows = {
        "kernelworx-show-and-sells-ue1-dev": [
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="FINALIZATION#fin-1",
                entityType="ShowAndSellFinalization",
                approvedByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="FINALIZATION#fin-2",
                entityType="ShowAndSellFinalization",
                approvedByAccountId="ACCOUNT#someone-else",
            ),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk="FINALIZATION#fin-3",
                entityType="ShowAndSellFinalization",
                approvedByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
                suspendedByAccountId="ACCOUNT#someone-else",
            ),
            _item(
                pk=f"SHOW_AND_SELL#{_LANE_SS}",
                sk=f"CREDIT#fin-1#PROFILE#{_LANE_PROFILE}",
                entityType="ScoutSalesAllocation",
                profileId=f"PROFILE#{_LANE_PROFILE}",
            ),
        ],
    }
    d = StubDynamo(rows)
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _stage4_tokens(mod), out) == 0
    deleted = {(t, tuple(sorted(k.items()))) for t, k in d.deleted}
    survivors = _survivors(d)

    assert (
        "kernelworx-show-and-sells-ue1-dev",
        (("pk", f"SHOW_AND_SELL#{_LANE_SS}"), ("sk", "FINALIZATION#fin-1")),
    ) in deleted
    assert (
        "kernelworx-show-and-sells-ue1-dev",
        (("pk", f"SHOW_AND_SELL#{_LANE_SS}"), ("sk", f"CREDIT#fin-1#PROFILE#{_LANE_PROFILE}")),
    ) in deleted, "the credit row the lane's approval minted is the lane's to take"
    assert f"kernelworx-show-and-sells-ue1-dev/SHOW_AND_SELL#{_LANE_SS}/FINALIZATION#fin-2" in survivors, (
        "a finalization approved by an account outside the fixture pool is not this lane's to delete"
    )
    assert f"kernelworx-show-and-sells-ue1-dev/SHOW_AND_SELL#{_LANE_SS}/FINALIZATION#fin-3" in survivors, (
        "a finalization an outsider suspended carries authorship the guard must read too"
    )
    text = out.getvalue()
    assert "written by ACCOUNT#someone-else, not a fixture identity" in text, (
        "the foreign finalizations must be reported, not silently kept"
    )


def test_an_unruled_shape_inside_a_named_event_fails_the_sweep_closed(mod: ModuleType) -> None:
    rows = {
        "kernelworx-show-and-sells-ue1-dev": [
            _item(pk=f"SHOW_AND_SELL#{_LANE_SS}", sk="MYSTERY#row"),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _stage4_tokens(mod), out) == 1
    assert "UNKNOWN  show-and-sells" in out.getvalue()
    assert "1 row(s) a lane token names are UNRESOLVED" in out.getvalue()


def test_the_lanes_payment_methods_capacity_counter_and_unit_markers_are_swept(mod: ModuleType) -> None:
    rows = {
        "kernelworx-units-ue1-dev": [
            _item(
                pk=f"UNIT#{_LANE_UNIT}",
                sk=f"PAYMENT#Venmo {_LANE}",
                paymentMethodId="pm-1",
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(pk=f"UNIT#{_LANE_UNIT}", sk="PAYMENT-CAPACITY", activeCustomCount="3"),
            _item(
                pk=f"UNIT#{_LANE_UNIT}",
                sk="INVITE-SLOT#00",
                inviteCode="AAAAAAAAAAAAAAAA",
                expiresAtEpoch="2000000000",
            ),
            _item(
                pk=f"UNIT#{_LANE_UNIT}",
                sk="PAYMENT#Someone else's",
                paymentMethodId="pm-9",
                createdByAccountId="ACCOUNT#someone-else",
            ),
            _item(
                pk=f"IDEM#{_ADMIN_SUB}#createUnitPaymentMethod#{_LANE_UNIT}",
                sk=f"IDEM#{_LANE}-payment-method-create",
            ),
            _item(
                pk=f"IDEM#someone-else#requestUnitPaymentMethodQrUpload#{_LANE_UNIT}",
                sk="IDEM#deadbeef-4444-4444-8444-444444444444",
            ),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _stage4_tokens(mod), out) == 0
    text = out.getvalue()
    deleted = {(t, tuple(sorted(k.items()))) for t, k in d.deleted}

    assert ("kernelworx-units-ue1-dev", (("pk", f"UNIT#{_LANE_UNIT}"), ("sk", f"PAYMENT#Venmo {_LANE}"))) in deleted
    assert ("kernelworx-units-ue1-dev", (("pk", f"UNIT#{_LANE_UNIT}"), ("sk", "PAYMENT-CAPACITY"))) in deleted
    assert ("kernelworx-units-ue1-dev", (("pk", f"UNIT#{_LANE_UNIT}"), ("sk", "INVITE-SLOT#00"))) in deleted
    assert (
        "kernelworx-units-ue1-dev",
        (
            ("pk", f"IDEM#{_ADMIN_SUB}#createUnitPaymentMethod#{_LANE_UNIT}"),
            ("sk", f"IDEM#{_LANE}-payment-method-create"),
        ),
    ) in deleted
    survivors = _survivors(d)
    assert f"kernelworx-units-ue1-dev/UNIT#{_LANE_UNIT}/PAYMENT#Someone else's" in survivors
    assert f"kernelworx-units-ue1-dev/UNIT#{_LANE_UNIT}/PAYMENT-CAPACITY" not in survivors
    assert f"kernelworx-units-ue1-dev/UNIT#{_LANE_UNIT}/INVITE-SLOT#00" not in survivors
    assert "carries no createdByAccountId naming a fixture identity" in text
    assert "names a lane resource but no fixture identity wrote it" in text
    assert "kept   units" in text


def _commitment_item(
    profile: str,
    unit_campaign: str,
    event: str,
    *,
    slot: str = "slot-1",
    entity_type: str = "ScoutCommitment",
    profile_attr: str | None = None,
    include_uc_attr: bool = True,
) -> Dict[str, Any]:
    row = _item(
        pk=f"PROFILE#{profile}",
        sk=f"COMMITMENT#2026-12-01T10:00:00Z#{unit_campaign}#{slot}",
        entityType=entity_type,
        profileId=profile_attr if profile_attr is not None else profile,
        showAndSellId=event,
        slotId=slot,
    )
    if include_uc_attr:
        row["unitCampaignId"] = _s(unit_campaign)
    return row


def test_unit_invite_is_swept_for_lane_unit_and_masks_code(mod: ModuleType) -> None:
    lane_invite = "ABCD2345EFGH6789"
    other_owner_invite = "ABCD2346EFGH6782"
    no_owner_invite = "WXYZ2345ABCD6789"
    sk_only_invite = "EFGH3456WXYZ7892"
    foreign_unit_invite = "ZZZZ9999YYYY8888"
    rows = {
        "kernelworx-units-ue1-dev": [
            _item(
                pk=f"INVITE#{lane_invite}",
                sk=f"UNIT#{_LANE_UNIT}",
                inviteCode=lane_invite,
                unitId=_LANE_UNIT,
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"INVITE#{sk_only_invite}",
                sk=f"UNIT#{_LANE_UNIT}",
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"INVITE#{other_owner_invite}",
                sk=f"UNIT#{_LANE_UNIT}",
                inviteCode=other_owner_invite,
                unitId=_LANE_UNIT,
                createdByAccountId="ACCOUNT#someone-else",
            ),
            _item(
                pk=f"INVITE#{no_owner_invite}",
                sk=f"UNIT#{_LANE_UNIT}",
                inviteCode=no_owner_invite,
                unitId=_LANE_UNIT,
            ),
            _item(
                pk=f"INVITE#{foreign_unit_invite}",
                sk=f"UNIT#{_OTHER_UNIT}",
                inviteCode=foreign_unit_invite,
                unitId=_OTHER_UNIT,
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens([f"unit={_LANE_UNIT}"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 0
    text = out.getvalue()
    deleted = {(t, tuple(sorted(k.items()))) for t, k in d.deleted}

    assert ("kernelworx-units-ue1-dev", (("pk", f"INVITE#{lane_invite}"), ("sk", f"UNIT#{_LANE_UNIT}"))) in deleted
    assert ("kernelworx-units-ue1-dev", (("pk", f"INVITE#{sk_only_invite}"), ("sk", f"UNIT#{_LANE_UNIT}"))) in deleted
    survivors = _survivors(d)
    assert f"kernelworx-units-ue1-dev/INVITE#{other_owner_invite}/UNIT#{_LANE_UNIT}" in survivors
    assert f"kernelworx-units-ue1-dev/INVITE#{no_owner_invite}/UNIT#{_LANE_UNIT}" in survivors
    assert f"kernelworx-units-ue1-dev/INVITE#{foreign_unit_invite}/UNIT#{_OTHER_UNIT}" in survivors
    for code in (lane_invite, sk_only_invite, other_owner_invite, no_owner_invite, foreign_unit_invite):
        assert code not in text, f"invite code {code} must never appear unmasked in output"
    assert "*" * 16 in text
    assert "carries no createdByAccountId naming a fixture identity" in text


def test_unit_invite_mismatched_or_unknown_shape_fails_closed(mod: ModuleType) -> None:
    mismatch_sk = "ABCD2345EFGH6789"
    mismatch_attr = "ABCD2346EFGH6782"
    unknown_lane_sk = "WXYZ2345ABCD6789"
    unknown_foreign_sk = "ZZZZ9999YYYY8888"
    rows = {
        "kernelworx-units-ue1-dev": [
            _item(
                pk=f"INVITE#{mismatch_sk}",
                sk=f"UNIT#{_LANE_UNIT}",
                unitId=_OTHER_UNIT,
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(
                pk=f"INVITE#{mismatch_attr}",
                sk=f"UNIT#{_OTHER_UNIT}",
                unitId=_LANE_UNIT,
                createdByAccountId=f"ACCOUNT#{_ADMIN_SUB}",
            ),
            _item(pk=f"INVITE#{unknown_lane_sk}", sk="SOMETHING#ELSE", unitId=_LANE_UNIT),
            _item(pk=f"INVITE#{unknown_foreign_sk}", sk="SOMETHING#ELSE", unitId=_OTHER_UNIT),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens([f"unit={_LANE_UNIT}"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 1
    text = out.getvalue()
    assert d.deleted == []
    assert "3 row(s) a lane token names are UNRESOLVED" in text
    assert "in sk but Unit" in text
    assert "row shape 'SOMETHING#ELSE' on invite INVITE#**************** for lane Unit" in text
    for code in (mismatch_sk, mismatch_attr, unknown_lane_sk, unknown_foreign_sk):
        assert code not in text


@pytest.mark.parametrize(
    ("raw_tokens", "include_uc_attr"),
    [
        ([f"profile={_LANE_PROFILE}", f"unit-campaign={_LANE_UC}", f"show-and-sell={_LANE_SS}"], True),
        ([f"profile={_LANE_PROFILE}", f"unit-campaign={_LANE_UC}"], True),
        ([f"profile={_LANE_PROFILE}", f"show-and-sell={_LANE_SS}"], True),
        ([f"profile={_LANE_PROFILE}", f"unit-campaign={_LANE_UC}"], False),
    ],
)
def test_scout_commitment_is_swept_when_profile_and_scope_match(
    mod: ModuleType, raw_tokens: List[str], include_uc_attr: bool
) -> None:
    rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _commitment_item(_LANE_PROFILE, _LANE_UC, _LANE_SS, include_uc_attr=include_uc_attr),
            _commitment_item(_OTHER_PROFILE, _LANE_UC, _LANE_SS, include_uc_attr=include_uc_attr),
            _commitment_item(_OTHER_PROFILE, _OTHER_UC, _OTHER_SS, include_uc_attr=include_uc_attr),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens(raw_tokens)
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 0
    text = out.getvalue()
    expected_sk = f"COMMITMENT#2026-12-01T10:00:00Z#{_LANE_UC}#slot-1"
    assert [k for _t, k in d.deleted] == [{"pk": f"PROFILE#{_LANE_PROFILE}", "sk": expected_sk}]
    survivors = _survivors(d)
    assert f"kernelworx-unit-campaigns-ue1-dev/PROFILE#{_OTHER_PROFILE}/{expected_sk}" in survivors
    assert (
        f"kernelworx-unit-campaigns-ue1-dev/PROFILE#{_OTHER_PROFILE}/COMMITMENT#2026-12-01T10:00:00Z#{_OTHER_UC}#slot-1"
        in survivors
    )
    assert "that profile is not this lane's" in text
    assert _OTHER_PROFILE in text
    assert _OTHER_UC not in text


def test_scout_commitment_ambiguous_or_corrupt_rows_fail_closed(mod: ModuleType) -> None:
    rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _commitment_item(_LANE_PROFILE, _OTHER_UC, _OTHER_SS, slot="s-other-both"),
            _commitment_item(_LANE_PROFILE, _LANE_UC, _OTHER_SS, slot="s-other-event"),
            _commitment_item(_LANE_PROFILE, _OTHER_UC, _LANE_SS, slot="s-other-uc"),
            _commitment_item(_LANE_PROFILE, _LANE_UC, _LANE_SS, slot="s-bad-profile", profile_attr=_OTHER_PROFILE),
            _commitment_item(_OTHER_PROFILE, _LANE_UC, _LANE_SS, slot="s-bad-foreign", profile_attr=_LANE_PROFILE),
            _commitment_item(_LANE_PROFILE, _LANE_UC, _LANE_SS, slot="s-bad-type", entity_type="OtherEntity"),
        ]
    }
    d = StubDynamo(rows)
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, _stage4_tokens(mod), out) == 1
    text = out.getvalue()
    assert d.deleted == []
    assert "6 row(s) a lane token names are UNRESOLVED" in text
    assert "is not uniquely named by this lane's unit-campaign/show-and-sell tokens" in text
    assert "in pk but profile" in text
    assert "is not a ScoutCommitment" in text

    profile_only, problems = mod.parse_lane_tokens([f"profile={_LANE_PROFILE}"])
    assert not problems, problems
    d_only = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [_commitment_item(_LANE_PROFILE, _LANE_UC, _LANE_SS)]})
    out_only = io.StringIO()
    assert mod.sweep_lane_rows(d_only, {_ADMIN_SUB}, profile_only, out_only) == 1
    assert d_only.deleted == []
    assert "1 row(s) a lane token names are UNRESOLVED" in out_only.getvalue()


def test_commitment_guard_requires_exact_profile_token_and_fails_closed(mod: ModuleType) -> None:
    guard_row = _item(
        pk=f"PROFILE#{_LANE_PROFILE}",
        sk="COMMITMENT_GUARD",
        entityType="ScoutCommitmentGuard",
        profileId=_LANE_PROFILE,
    )
    prefixed_guard = _item(
        pk=f"PROFILE#{_OTHER_PROFILE}",
        sk="COMMITMENT_GUARD",
        entityType="ScoutCommitmentGuard",
        profileId=f"PROFILE#{_OTHER_PROFILE}",
    )

    no_profile_tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}", f"show-and-sell={_LANE_SS}"])
    assert not problems, problems
    d_no_profile = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row, prefixed_guard]})
    out_no_profile = io.StringIO()
    assert mod.sweep_lane_rows(d_no_profile, {_ADMIN_SUB}, no_profile_tokens, out_no_profile) == 0
    assert d_no_profile.deleted == []
    assert _LANE_PROFILE not in out_no_profile.getvalue()

    profile_tokens, problems = mod.parse_lane_tokens([f"profile={_LANE_PROFILE}"])
    assert not problems, problems
    d_lane = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row, prefixed_guard]})
    out_lane = io.StringIO()
    assert mod.sweep_lane_rows(d_lane, {_ADMIN_SUB}, profile_tokens, out_lane) == 0
    assert [k for _t, k in d_lane.deleted] == [{"pk": f"PROFILE#{_LANE_PROFILE}", "sk": "COMMITMENT_GUARD"}]
    assert _OTHER_PROFILE not in out_lane.getvalue()

    other_profile_tokens, problems = mod.parse_lane_tokens([f"profile={_OTHER_PROFILE}"])
    assert not problems, problems
    d_prefixed = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [prefixed_guard]})
    assert mod.sweep_lane_rows(d_prefixed, {_ADMIN_SUB}, other_profile_tokens, io.StringIO()) == 0
    assert [k for _t, k in d_prefixed.deleted] == [{"pk": f"PROFILE#{_OTHER_PROFILE}", "sk": "COMMITMENT_GUARD"}]

    bad_rows = {
        "kernelworx-unit-campaigns-ue1-dev": [
            _item(
                pk=f"PROFILE#{_LANE_PROFILE}",
                sk="COMMITMENT_GUARD",
                entityType="WrongGuard",
                profileId=_LANE_PROFILE,
            ),
            _item(
                pk=f"PROFILE#{_LANE_PROFILE}",
                sk="COMMITMENT_GUARD",
                entityType="ScoutCommitmentGuard",
                profileId=_OTHER_PROFILE,
            ),
            _item(pk=f"PROFILE#{_LANE_PROFILE}", sk="MYSTERY#ROW", profileId=_LANE_PROFILE),
        ]
    }
    d_bad = StubDynamo(bad_rows)
    out_bad = io.StringIO()
    assert mod.sweep_lane_rows(d_bad, {_ADMIN_SUB}, profile_tokens, out_bad) == 1
    assert d_bad.deleted == []
    text_bad = out_bad.getvalue()
    assert "3 row(s) a lane token names are UNRESOLVED" in text_bad
    assert "is not a ScoutCommitmentGuard" in text_bad
    assert "in pk but profile" in text_bad
    assert "row shape 'MYSTERY#ROW' on lane profile" in text_bad


def test_commitment_guard_kept_when_other_profile_rows_survive(mod: ModuleType) -> None:
    guard_row = _item(
        pk=f"PROFILE#{_LANE_PROFILE}",
        sk="COMMITMENT_GUARD",
        entityType="ScoutCommitmentGuard",
        profileId=_LANE_PROFILE,
    )
    lane_commitment = _commitment_item(_LANE_PROFILE, _LANE_UC, _LANE_SS, slot="s-lane")
    other_uc_commitment = _commitment_item(_LANE_PROFILE, _OTHER_UC, _OTHER_SS, slot="s-other")
    mystery_row = _item(pk=f"PROFILE#{_LANE_PROFILE}", sk="MYSTERY#ROW", profileId=_LANE_PROFILE)
    lane_tokens = _stage4_tokens(mod)

    # All commitments on the profile are deleted -> commitments delete first, then guard deletes.
    d_clean = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row, lane_commitment]})
    out_clean = io.StringIO()
    assert mod.sweep_lane_rows(d_clean, {_ADMIN_SUB}, lane_tokens, out_clean) == 0
    assert [k for _t, k in d_clean.deleted] == [
        {"pk": f"PROFILE#{_LANE_PROFILE}", "sk": lane_commitment["sk"]["S"]},
        {"pk": f"PROFILE#{_LANE_PROFILE}", "sk": "COMMITMENT_GUARD"},
    ]

    # A surviving commitment from another campaign blocks guard deletion, even if the lane commitment deletes.
    d_mixed = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row, lane_commitment, other_uc_commitment]})
    out_mixed = io.StringIO()
    assert mod.sweep_lane_rows(d_mixed, {_ADMIN_SUB}, lane_tokens, out_mixed) == 1
    assert [k for _t, k in d_mixed.deleted] == [{"pk": f"PROFILE#{_LANE_PROFILE}", "sk": lane_commitment["sk"]["S"]}]
    text_mixed = out_mixed.getvalue()
    assert "cannot be deleted while other rows remain on that profile partition" in text_mixed
    assert "1 row(s) a lane token names are UNRESOLVED" in text_mixed
    assert guard_row in d_mixed.tables["kernelworx-unit-campaigns-ue1-dev"]

    # Profile-only token with a surviving commitment also blocks guard deletion.
    profile_only, problems = mod.parse_lane_tokens([f"profile={_LANE_PROFILE}"])
    assert not problems, problems
    d_profile_only = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row, lane_commitment]})
    out_profile_only = io.StringIO()
    assert mod.sweep_lane_rows(d_profile_only, {_ADMIN_SUB}, profile_only, out_profile_only) == 1
    assert d_profile_only.deleted == []
    assert "cannot be deleted while other rows remain on that profile partition" in out_profile_only.getvalue()

    # An unresolved non-guard row on the profile partition also blocks guard deletion.
    d_mystery = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row, mystery_row]})
    out_mystery = io.StringIO()
    assert mod.sweep_lane_rows(d_mystery, {_ADMIN_SUB}, profile_only, out_mystery) == 1
    assert d_mystery.deleted == []
    assert "cannot be deleted while other rows remain on that profile partition" in out_mystery.getvalue()

    # If deleting the lane commitment fails, the guard is NOT deleted either.
    class FailCommitmentDelete(StubDynamo):
        def delete_item(self, *, TableName: str, Key: Dict[str, Dict[str, str]]) -> None:
            if Key["sk"]["S"].startswith("COMMITMENT#"):
                raise DeleteRejected("boom")
            super().delete_item(TableName=TableName, Key=Key)

    d_fail = FailCommitmentDelete({"kernelworx-unit-campaigns-ue1-dev": [guard_row, lane_commitment]})
    out_fail = io.StringIO()
    assert mod.sweep_lane_rows(d_fail, {_ADMIN_SUB}, lane_tokens, out_fail) == 1
    assert d_fail.deleted == []
    assert "kept because another row on this profile partition failed to delete" in out_fail.getvalue()


@pytest.mark.parametrize(
    "raw_tokens",
    [
        [f"unit-campaign={_LANE_UC}"],
        [f"show-and-sell={_LANE_SS}"],
        [f"unit-campaign={_LANE_UC}", f"show-and-sell={_LANE_SS}"],
    ],
)
def test_scout_commitment_without_profile_token_is_swept_by_lane_uc_or_event(
    mod: ModuleType, raw_tokens: List[str]
) -> None:
    guard_row = _item(
        pk=f"PROFILE#{_LANE_PROFILE}",
        sk="COMMITMENT_GUARD",
        entityType="ScoutCommitmentGuard",
        profileId=_LANE_PROFILE,
    )
    lane_commitment = _commitment_item(_LANE_PROFILE, _LANE_UC, _LANE_SS)
    membership_row = _item(
        pk=f"UNIT_CAMPAIGN#{_LANE_UC}",
        sk=f"MEMBERSHIP#PROFILE#{_LANE_PROFILE}",
        profileId=f"PROFILE#{_LANE_PROFILE}",
    )
    d = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [lane_commitment, guard_row, membership_row]})
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens(raw_tokens)
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 0
    deleted = {k["sk"] for _t, k in d.deleted}
    assert deleted == {lane_commitment["sk"]["S"], "COMMITMENT_GUARD"}
    assert d.tables["kernelworx-unit-campaigns-ue1-dev"] == [membership_row]


def _guard_row(profile: str = _LANE_PROFILE) -> Dict[str, Any]:
    return _item(
        pk=f"PROFILE#{profile}",
        sk="COMMITMENT_GUARD",
        entityType="ScoutCommitmentGuard",
        profileId=profile,
    )


def test_commitment_guard_kept_alongside_non_lane_commitments_without_failing_sweep(mod: ModuleType) -> None:
    guard_row = _guard_row()
    lane_commitment = _commitment_item(_LANE_PROFILE, _LANE_UC, _LANE_SS, slot="s-lane")
    other_uc_commitment = _commitment_item(_LANE_PROFILE, _OTHER_UC, _OTHER_SS, slot="s-other")
    d = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row, lane_commitment, other_uc_commitment]})
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}", f"show-and-sell={_LANE_SS}"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 0
    assert [k for _t, k in d.deleted] == [{"pk": f"PROFILE#{_LANE_PROFILE}", "sk": lane_commitment["sk"]["S"]}]
    assert sorted(item["sk"]["S"] for item in d.tables["kernelworx-unit-campaigns-ue1-dev"]) == sorted(
        [other_uc_commitment["sk"]["S"], "COMMITMENT_GUARD"]
    )
    assert "cannot be deleted while other rows remain on that profile partition" in out.getvalue()


def test_lane_callers_sweep_tokens_clean_commitments_and_guards_but_keep_roster(mod: ModuleType) -> None:
    from tests.e2e import show_sell_stage3_lane as lane3
    from tests.e2e import show_sell_stage6_security as sec

    lane_uc = "22222222-2222-4222-8222-222222222222"
    other_uc = "33333333-3333-4333-8333-333333333333"
    profile = "66666666-6666-4666-8666-666666666666"
    event = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    other_event = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    lane = {
        "dataId": "stage3-12345",
        "unitId": "11111111-1111-4111-8111-111111111111",
        "unitCampaignId": lane_uc,
        "scoutCampaignId": "44444444-4444-4444-8444-444444444444",
        "profileId": f"PROFILE#{profile}",
    }
    ctx = {
        "dataId": "w190sec-test",
        "showAndSellId": event,
        "profileId": f"PROFILE#{profile}",
        "outsider": {
            "unitId": "55555555-5555-4555-8555-555555555555",
            "unitCampaignId": other_uc,
            "showAndSellId": other_event,
        },
    }
    raw_tokens = lane3.sweep_tokens(lane, {"showAndSellId": event}) + sec.extra_sweep_tokens(ctx, {})
    assert not any(token.startswith("profile=") for token in raw_tokens), "roster profile tokens stay omitted"
    tokens, problems = mod.parse_lane_tokens(raw_tokens)
    assert not problems, problems

    guard_row = _guard_row(profile)
    commitment = _commitment_item(profile, lane_uc, event)
    membership_row = _item(
        pk=f"UNIT_CAMPAIGN#{lane_uc}",
        sk=f"MEMBERSHIP#PROFILE#{profile}",
        profileId=f"PROFILE#{profile}",
    )
    d = StubDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row, commitment, membership_row]})
    out = io.StringIO()

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 0
    assert {k["sk"] for _t, k in d.deleted} == {commitment["sk"]["S"], "COMMITMENT_GUARD"}
    assert d.tables["kernelworx-unit-campaigns-ue1-dev"] == [membership_row]


def test_commitment_guard_strongly_consistent_recheck_blocks_delete_and_fail_closed(mod: ModuleType) -> None:
    guard_row = _guard_row()
    lane_commitment = _commitment_item(_LANE_PROFILE, _LANE_UC, _LANE_SS)
    surprise_commitment = _commitment_item(_LANE_PROFILE, _OTHER_UC, _OTHER_SS, slot="s-race")

    class LateCommitmentDynamo(StubDynamo):
        def query(self, *, TableName: str, **kwargs: Any) -> Dict[str, Any]:
            self.tables[TableName].append(surprise_commitment)
            return super().query(TableName=TableName, **kwargs)

    d = LateCommitmentDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row, lane_commitment]})
    out = io.StringIO()
    tokens, problems = mod.parse_lane_tokens([f"unit-campaign={_LANE_UC}"])
    assert not problems, problems

    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 1
    assert {k["sk"] for _t, k in d.deleted} == {lane_commitment["sk"]["S"]}
    assert guard_row in d.tables["kernelworx-unit-campaigns-ue1-dev"]
    assert "kept because a strongly consistent check found other rows on this profile partition" in out.getvalue()
    assert d.queries, "the guard delete must run a base-table query"
    assert all(q["ConsistentRead"] is True and q["KeyConditionExpression"] == "pk = :pk" for q in d.queries)


def test_commitment_guard_strongly_consistent_recheck_paginates_and_fails_closed_on_error(mod: ModuleType) -> None:
    guard_row = _guard_row()
    extra_item = _item(pk=f"PROFILE#{_LANE_PROFILE}", sk="OTHER#ROW")
    calls: List[Dict[str, Any]] = []

    class PagedQueryDynamo(StubDynamo):
        def query(self, *, TableName: str, **kwargs: Any) -> Dict[str, Any]:
            calls.append({"TableName": TableName, **kwargs})
            if "ExclusiveStartKey" not in kwargs:
                return {
                    "Items": [guard_row],
                    "LastEvaluatedKey": {"pk": {"S": f"PROFILE#{_LANE_PROFILE}"}, "sk": {"S": "COMMITMENT_GUARD"}},
                }
            return {"Items": [extra_item]}

    d = PagedQueryDynamo({"kernelworx-unit-campaigns-ue1-dev": [guard_row]})
    out = io.StringIO()
    tokens, _problems = mod.parse_lane_tokens([f"profile={_LANE_PROFILE}"])
    assert mod.sweep_lane_rows(d, {_ADMIN_SUB}, tokens, out) == 1
    assert d.deleted == []
    assert len(calls) == 2 and "ExclusiveStartKey" in calls[1]
    assert "kept because a strongly consistent check found other rows on this profile partition" in out.getvalue()

    class DeniedQueryDynamo(StubDynamo):
        def query(self, *, TableName: str, **kwargs: Any) -> Dict[str, Any]:
            raise ScanRejected("AccessDeniedException")

    d_denied = DeniedQueryDynamo({"kernelworx-unit-campaigns-ue1-dev": [_guard_row()]})
    assert mod.sweep_lane_rows(d_denied, {_ADMIN_SUB}, tokens, io.StringIO()) == 1
    assert d_denied.deleted == []


def _load_qa_fixture() -> ModuleType:
    spec = importlib.util.spec_from_file_location("qa_fixture_env_test", SCRIPT_REL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_env_constants_default_to_dev_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "TEST_USER_POOL_ID",
        "QA_FIXTURE_DOMAIN",
        "E2E_BASE_URL",
        "ACCOUNTS_TABLE_NAME",
        "UNITS_TABLE_NAME",
        "UNIT_CAMPAIGNS_TABLE_NAME",
    ):
        monkeypatch.delenv(name, raising=False)

    loaded = _load_qa_fixture()

    assert loaded.POOL == "us-east-1_sDiuCOarb"
    assert loaded.DOMAIN == "dev.kernelworx.app"
    assert loaded.BASE_URL == "https://dev.kernelworx.app"
    assert loaded.TABLES["accounts"][0] == "kernelworx-accounts-ue1-dev"
    assert loaded.TABLES["units"][0] == "kernelworx-units-ue1-dev"
    assert loaded.TABLES["unit-campaigns"][0] == "kernelworx-unit-campaigns-ue1-dev"
    assert loaded.SWEEP_TABLES["accounts"][0] == "kernelworx-accounts-ue1-dev"


def test_env_constants_accept_overrides_and_ignore_empty_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_USER_POOL_ID", "us-east-1_customPool")
    monkeypatch.setenv("QA_FIXTURE_DOMAIN", "staging.example.test")
    monkeypatch.setenv("E2E_BASE_URL", "https://staging.example.test")
    monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "accounts-custom")
    monkeypatch.setenv("UNITS_TABLE_NAME", "units-custom")
    monkeypatch.setenv("UNIT_CAMPAIGNS_TABLE_NAME", "unit-campaigns-custom")

    loaded = _load_qa_fixture()

    assert loaded.POOL == "us-east-1_customPool"
    assert loaded.DOMAIN == "staging.example.test"
    assert loaded.BASE_URL == "https://staging.example.test"
    assert loaded.TABLES["accounts"][0] == "accounts-custom"
    assert loaded.TABLES["units"][0] == "units-custom"
    assert loaded.TABLES["unit-campaigns"][0] == "unit-campaigns-custom"
    assert loaded.SWEEP_TABLES["unit-campaigns"][0] == "unit-campaigns-custom"

    for name in (
        "TEST_USER_POOL_ID",
        "QA_FIXTURE_DOMAIN",
        "E2E_BASE_URL",
        "ACCOUNTS_TABLE_NAME",
        "UNITS_TABLE_NAME",
        "UNIT_CAMPAIGNS_TABLE_NAME",
    ):
        monkeypatch.setenv(name, "")

    fallback = _load_qa_fixture()

    assert fallback.POOL == "us-east-1_sDiuCOarb"
    assert fallback.DOMAIN == "dev.kernelworx.app"
    assert fallback.BASE_URL == "https://dev.kernelworx.app"
    assert fallback.TABLES["accounts"][0] == "kernelworx-accounts-ue1-dev"
    assert fallback.TABLES["units"][0] == "kernelworx-units-ue1-dev"
    assert fallback.TABLES["unit-campaigns"][0] == "kernelworx-unit-campaigns-ue1-dev"
