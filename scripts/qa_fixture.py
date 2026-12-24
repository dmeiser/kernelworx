#!/usr/bin/env python3

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import secrets
import string
import sys
import tempfile
from typing import Any, Callable, Iterable, TextIO

import boto3
from botocore.exceptions import BotoCoreError, ClientError

REGION = "us-east-1"
POOL = os.environ.get("TEST_USER_POOL_ID") or "us-east-1_sDiuCOarb"
GROUP = "show-sell-preview"
DOMAIN = os.environ.get("QA_FIXTURE_DOMAIN") or "dev.kernelworx.app"
BASE_URL = os.environ.get("E2E_BASE_URL") or "https://dev.kernelworx.app"
CLIENT_NAME = "KernelWorx-Web"

IDENTS: dict[str, tuple[str, bool]] = {
    "qa-show-sell-admin": ("ADMIN", False),
    "qa-show-sell-admin2": ("ADMIN2", False),
    "qa-show-sell-scout": ("SCOUT", False),
    "qa-show-sell-outside": ("OUTSIDE", False),
    "qa-show-sell-api": ("API", False),
}

TABLES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "accounts": (os.environ.get("ACCOUNTS_TABLE_NAME") or "kernelworx-accounts-ue1-dev", ("accountId",), "accountId"),
    "units": (os.environ.get("UNITS_TABLE_NAME") or "kernelworx-units-ue1-dev", ("pk", "sk"), "createdByAccountId"),
    "unit-campaigns": (
        os.environ.get("UNIT_CAMPAIGNS_TABLE_NAME") or "kernelworx-unit-campaigns-ue1-dev",
        ("pk", "sk"),
        "createdByAccountId",
    ),
}

LANE_TABLES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "inventory": ("kernelworx-inventory-ue1-dev", ("pk", "sk"), "actorAccountId"),
    "orders": ("kernelworx-orders-ue1-dev", ("campaignId", "orderId"), "createdByAccountId"),
    "order-fulfillments": ("kernelworx-order-fulfillments-ue1-dev", ("pk", "sk"), "createdByAccountId"),
    "show-and-sells": ("kernelworx-show-and-sells-ue1-dev", ("pk", "sk"), "createdByAccountId"),
}

SWEEP_TABLES: dict[str, tuple[str, tuple[str, ...], str]] = {**TABLES, **LANE_TABLES}

CATALOGS_TABLE = "kernelworx-catalogs-ue1-dev"

LEAK_PREFIXES = ("e2e-signup-", "qa-wave2-", "qa-probe")

ALPHABET = string.ascii_letters + string.digits + "!@#$%^&*-_+="

SECRETS_FILE = os.environ.get("QA_FIXTURE_SECRETS_FILE") or os.path.expanduser("~/.kernelworx/qa-fixture-secrets.json")

USAGE = """\
usage: uv run python scripts/qa_fixture.py <action>

    status   read-only: fixture identities, group membership, leaked strays
    up       create or refresh the fixture identities
    down     plan, confirm, delete fixture rows + identities (--yes skips confirmation)
    sweep    delete one acceptance lane's rows: --lane <kind>=<value> tokens, --yes required
"""


def cip() -> Any:
    return boto3.Session().client("cognito-idp", region_name=REGION)


def ddb() -> Any:
    return boto3.Session().client("dynamodb", region_name=REGION)


_PASSWORD_CHECKS: tuple[Callable[[str], bool], ...] = (
    str.islower,
    str.isupper,
    str.isdigit,
    lambda c: not c.isalnum(),
)


def _has_all_password_classes(pw: str) -> bool:
    return all(any(check(c) for c in pw) for check in _PASSWORD_CHECKS)


def password(n: int = 24) -> str:
    while True:
        pw = "".join(secrets.choice(ALPHABET) for _ in range(n))
        if _has_all_password_classes(pw):
            return pw


def emails() -> dict[str, str]:
    return {local: f"{local}@{DOMAIN}" for local in IDENTS}


def _attrs(user: dict[str, Any]) -> dict[str, str]:
    return {a["Name"]: a["Value"] for a in user.get("Attributes", [])}


def pool_users(c: Any) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    token = None
    while True:
        kw: dict[str, Any] = {"UserPoolId": POOL, "Limit": 60}
        if token:
            kw["PaginationToken"] = token
        page = c.list_users(**kw)
        for u in page.get("Users", []):
            mail = _attrs(u).get("email")
            if mail:
                out[mail] = u
        token = page.get("PaginationToken")
        if not token:
            return out


def group_members(c: Any) -> set[str]:
    try:
        users = c.list_users_in_group(UserPoolId=POOL, GroupName=GROUP)["Users"]
    except c.exceptions.ResourceNotFoundException:
        return set()
    return {_attrs(u).get("email") or u["Username"] for u in users}


def leaked_users(known: dict[str, dict[str, Any]]) -> list[str]:
    return sorted(mail for mail in known if mail.split("@")[0].startswith(LEAK_PREFIXES))


def render_status(c: Any, out: TextIO) -> None:
    have = pool_users(c)
    mem = group_members(c)
    print(f"pool {POOL}  group {GROUP}  members: {sorted(mem) or 'none'}", file=out)
    for local, (_key, want) in IDENTS.items():
        mail = f"{local}@{DOMAIN}"
        u = have.get(mail)
        if not u:
            print(f"  {mail:<44} ABSENT", file=out)
            continue
        a = _attrs(u)
        print(
            f"  {mail:<44} {u['UserStatus']:<10} verified={str(a.get('email_verified')):<5} "
            f"preview={'yes' if mail in mem else 'no':<3} want={want}",
            file=out,
        )
    clients = c.list_user_pool_clients(UserPoolId=POOL, MaxResults=60)["UserPoolClients"]
    named = [cl for cl in clients if cl["ClientName"] == CLIENT_NAME]
    print(
        f"  app clients named {CLIENT_NAME}: {len(named)} of {len(clients)} "
        f"(a name lookup is only safe when this is 1)",
        file=out,
    )
    leaks = leaked_users(have)
    print(f"  users total={len(have)}  leaked strays={len(leaks)}", file=out)
    for mail in leaks:
        print(f"    stray {mail} [{have[mail]['UserStatus']}]", file=out)


def apply_up(c: Any, out: TextIO, secrets_file: str = SECRETS_FILE) -> dict[str, str]:
    values: dict[str, str] = {"TEST_QA_SHOW_SELL_BASE_URL": BASE_URL}
    for local, (key, want_group) in IDENTS.items():
        mail = f"{local}@{DOMAIN}"
        pw = password()
        try:
            c.admin_create_user(
                UserPoolId=POOL,
                Username=mail,
                MessageAction="SUPPRESS",
                UserAttributes=[
                    {"Name": "email", "Value": mail},
                    {"Name": "email_verified", "Value": "true"},
                ],
            )
            verb = "created"
        except c.exceptions.UsernameExistsException:
            verb = "refreshed"
        c.admin_set_user_password(UserPoolId=POOL, Username=mail, Password=pw, Permanent=True)
        c.admin_update_user_attributes(
            UserPoolId=POOL,
            Username=mail,
            UserAttributes=[{"Name": "email_verified", "Value": "true"}],
        )
        if want_group:
            c.admin_add_user_to_group(UserPoolId=POOL, Username=mail, GroupName=GROUP)
        else:
            try:
                c.admin_remove_user_from_group(UserPoolId=POOL, Username=mail, GroupName=GROUP)
            except c.exceptions.ResourceNotFoundException:
                pass
        values[f"TEST_QA_SHOW_SELL_{key}_EMAIL"] = mail
        values[f"TEST_QA_SHOW_SELL_{key}_PASSWORD"] = pw
        print(f"  {mail:<44} {verb}{' +' + GROUP if want_group else ''}", file=out)
    write_secrets(values, secrets_file)
    print(f"\nwrote {secrets_file} (mode 0600); no password is printed here", file=out)
    return values


def write_secrets(values: dict[str, str], path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, mode=0o700, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".qa-fixture-secrets-", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            os.chmod(fh.fileno(), 0o600)
            json.dump(values, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise


def sign_in_proof(c: Any, values: dict[str, str], out: TextIO) -> bool:
    admin = values["TEST_QA_SHOW_SELL_ADMIN_EMAIL"]
    pw = values["TEST_QA_SHOW_SELL_ADMIN_PASSWORD"]
    for cl in c.list_user_pool_clients(UserPoolId=POOL, MaxResults=60)["UserPoolClients"]:
        try:
            r = c.initiate_auth(
                ClientId=cl["ClientId"],
                AuthFlow="USER_PASSWORD_AUTH",
                AuthParameters={"USERNAME": admin, "PASSWORD": pw},
            )
        except BotoCoreError, ClientError:
            continue
        result = r.get("AuthenticationResult")
        if not result:
            continue
        token = result["IdToken"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        print(
            f"  sign-in ok via client {cl['ClientId']}: groups={claims.get('cognito:groups')} mfa={claims.get('mfa')}",
            file=out,
        )
        return True
    print("  sign-in proof FAILED: no app client in the pool accepted USER_PASSWORD_AUTH", file=out)
    return False


def _flatten(item: dict[str, Any]) -> dict[str, str]:
    return {k: next(iter(v.values())) for k, v in item.items() if isinstance(v, dict) and len(v) == 1}


def _segments(value: str) -> set[str]:
    return set(value.split("#")) if value else set()


def _owner_ids(value: str) -> set[str]:
    parts = value.split("#") if value else []
    embedded = {parts[i + 1] for i, p in enumerate(parts) if p == "ACCOUNT" and i + 1 < len(parts)}
    return embedded | set(parts)


def _attribution(
    item: dict[str, Any], key_names: tuple[str, ...], owner_attr: str, wanted: set[str], mails: set[str]
) -> tuple[dict[str, str], str] | None:
    flat = _flatten(item)
    key_vals = {k: str(flat.get(k, "")) for k in key_names}
    parts = {p for v in key_vals.values() for p in _segments(v)}
    owner_value = flat.get(owner_attr, "")
    owners = _owner_ids(owner_value) if isinstance(owner_value, str) else set()
    if parts & mails:
        return key_vals, "key names a fixture address"
    if parts & wanted:
        return key_vals, "key names a fixture sub"
    if owners & wanted:
        return key_vals, f"{owner_attr} names a fixture sub"
    return None


_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
TOKEN_SHAPES: dict[str, tuple[str, int]] = {
    "data-id": (r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+", 8),
    "unit": (_UUID, 36),
    "unit-campaign": (_UUID, 36),
    "campaign": (_UUID, 36),
    "profile": (_UUID, 36),
    "order": (r"ORDER#" + _UUID + r"#[A-Za-z0-9_-]{4,64}", 12),
    "join-code": (r"[A-Z0-9]{16}", 16),
    "idem": (r"[A-Za-z][A-Za-z0-9_-]{7,127}", 8),
    "show-and-sell": (_UUID, 36),
}

LANE_VERDICTS: tuple[str, ...] = ("delete", "keep", "unknown", "history")


def parse_lane_tokens(values: Iterable[str]) -> tuple[dict[str, set[str]], list[str]]:
    tokens: dict[str, set[str]] = {kind: set() for kind in TOKEN_SHAPES}
    problems: list[str] = []
    for value in values:
        kind, sep, raw = value.partition("=")
        if not sep:
            problems.append(f"{value!r}: a lane token names its kind, e.g. --lane unit-campaign=<uuid>")
            continue
        if kind not in TOKEN_SHAPES:
            problems.append(f"{value!r}: unknown token kind; expected one of {', '.join(sorted(TOKEN_SHAPES))}")
            continue
        pattern, minimum = TOKEN_SHAPES[kind]
        if len(raw) < minimum or not re.fullmatch(pattern, raw):
            problems.append(
                f"{value!r}: {kind} must match {pattern}; a short or partial token could name another run's rows"
            )
            continue
        tokens[kind].add(raw)
    return tokens, problems


def _bare(value: str, prefix: str) -> str:
    head, sep, rest = value.partition("#")
    return rest if sep and head == prefix else value


def _strings(item: dict[str, Any]) -> dict[str, str]:
    return {k: v for k, v in _flatten(item).items() if isinstance(v, str)}


def _mask_secret(value: str) -> str:
    return re.sub(r"[A-Z0-9]{16}", "*" * 16, value)


_DENIED_ACTION = re.compile(r"not authorized to perform:\s*([A-Za-z0-9:*_-]+)")


def _denied_action(exc: BaseException) -> str:
    message = str(exc)
    denied = _DENIED_ACTION.search(message)
    return denied.group(1) if denied else type(exc).__name__


def _blocked_line(table: str, exc: BaseException) -> str:
    message = str(exc)[:300]
    action = _denied_action(exc)
    if action == type(exc).__name__:
        return f"BLOCKED {table}: {type(exc).__name__}: {message}"
    return f"BLOCKED {table}: {action} is not granted to this identity ({type(exc).__name__}: {message})"


def _rule_unit_invite(flat: dict[str, str], tokens: dict[str, set[str]], subs: set[str]) -> tuple[str, str] | None:
    pk, sk = flat.get("pk", ""), flat.get("sk", "")
    unit_attr = _bare(flat.get("unitId", ""), "UNIT")
    masked = _mask_secret(pk)
    if not sk.startswith("UNIT#"):
        if unit_attr in tokens["unit"]:
            return (
                "unknown",
                f"row shape {sk!r} on invite {masked} for lane Unit {unit_attr} is not described by any rule",
            )
        return None
    sk_unit = sk[len("UNIT#") :]
    if sk_unit not in tokens["unit"] and unit_attr not in tokens["unit"]:
        return None
    if unit_attr and unit_attr != sk_unit:
        return "unknown", f"invite row {masked} names Unit {sk_unit} in sk but Unit {unit_attr} in unitId"
    if _owner_ids(flat.get("createdByAccountId", "")) & subs:
        return "delete", f"Unit invite {masked} for lane Unit {sk_unit}, created by a fixture identity"
    return (
        "keep",
        f"Unit invite {masked} for lane Unit {sk_unit} carries no createdByAccountId naming a fixture identity",
    )


def _rule_unit_grant(unit: str, sk: str, subs: set[str]) -> tuple[str, str]:
    named = {p for p in _owner_ids(sk) if p not in {"GRANT", "ACCOUNT"}}
    foreign = sorted(p for p in named if p not in subs)
    if named and not foreign:
        return "delete", f"Unit Admin grant held by a fixture identity on lane Unit {unit}"
    who = ", ".join(foreign) or _mask_secret(sk)
    return "keep", f"grant on lane Unit {unit} names {who}: not a fixture identity"


def _rule_unit_row(unit: str, sk: str, flat: dict[str, str], subs: set[str]) -> tuple[str, str]:
    if sk == "METADATA":
        if _owner_ids(flat.get("createdByAccountId", "")) & subs:
            return "delete", f"Unit metadata row for lane Unit {unit}, created by a fixture identity"
        return "keep", f"Unit {unit} carries no createdByAccountId naming a fixture identity"
    if sk.startswith("GRANT#"):
        return _rule_unit_grant(unit, sk, subs)
    if sk == "PAYMENT-CAPACITY":
        return "delete", f"payment-method ceiling counter of lane Unit {unit}"
    if sk.startswith("INVITE-SLOT#"):
        return "delete", f"invite slot lease of lane Unit {unit}"
    if sk.startswith("PAYMENT#"):
        created = flat.get("createdByAccountId", "")
        if _owner_ids(created) & subs:
            return "delete", f"custom payment method {sk} of lane Unit {unit}, created by a fixture identity"
        return (
            "keep",
            f"payment method row {sk} on lane Unit {unit} carries no createdByAccountId naming a fixture identity",
        )
    return "unknown", f"row shape {sk!r} on lane Unit {unit} is not described by any rule"


def _rule_units(item: dict[str, Any], tokens: dict[str, set[str]], subs: set[str]) -> tuple[str, str] | None:
    flat = _strings(item)
    pk, sk = flat.get("pk", ""), flat.get("sk", "")
    if pk.startswith("INVITE#"):
        return _rule_unit_invite(flat, tokens, subs)
    if not pk.startswith("UNIT#"):
        return None
    unit = pk[len("UNIT#") :]
    if unit not in tokens["unit"]:
        return None
    return _rule_unit_row(unit, sk, flat, subs)


def _rule_marker(pk: str, sk: str, tokens: dict[str, set[str]], subs: set[str]) -> tuple[str, str] | None:
    if not pk.startswith("IDEM#") or not sk.startswith("IDEM#"):
        return None
    key = sk[len("IDEM#") :]
    segments = _owner_ids(pk.replace("%23", "#"))
    authored = bool(segments & subs)
    scopes = (
        tokens["unit"]
        | tokens["unit-campaign"]
        | tokens["campaign"]
        | tokens["join-code"]
        | tokens["order"]
        | tokens["show-and-sell"]
    )
    scoped = bool(segments & scopes)
    if not authored:
        if scoped or key in tokens["idem"]:
            return "keep", f"marker key {key} names a lane resource but no fixture identity wrote it"
        return None
    if key in tokens["idem"]:
        return "delete", f"marker for an idempotency key the caller named ({key}), written by a fixture identity"
    if any(key.startswith(f"{data_id}-") for data_id in tokens["data-id"]):
        return "delete", f"marker this lane's DATA_ID wrote ({key})"
    if scoped:
        return "delete", f"marker written by a fixture identity scoped to a lane resource ({key})"
    return None


SCOPED_TOTAL_PARTITION_MARKER = "#SCOUT_CAMPAIGN#"
SCOPED_TOTAL_SK = "SHOW_AND_SELL_TOTAL"


def _rule_scoped_total(
    unit_campaign: str, campaign: str, sk: str, tokens: dict[str, set[str]]
) -> tuple[str, str] | None:
    named_unit_campaign = unit_campaign in tokens["unit-campaign"]
    named_campaign = campaign in tokens["campaign"]
    if not named_unit_campaign and not named_campaign:
        return None
    if named_unit_campaign and named_campaign:
        if sk == SCOPED_TOTAL_SK:
            return (
                "delete",
                f"scoped Show & Sell credit total of lane Scout Campaign {campaign} on lane Unit Campaign {unit_campaign}",
            )
        return (
            "unknown",
            f"row shape {sk!r} in lane Unit Campaign {unit_campaign} / Scout Campaign {campaign}'s "
            "scoped-total partition is not described by any rule",
        )
    half = (
        f"Scout Campaign {campaign} is not a named token"
        if named_unit_campaign
        else f"Unit Campaign {unit_campaign} is not a named token"
    )
    return (
        "unknown",
        f"{half}, and a scoped Show & Sell total belongs to the pair of Campaigns, not to either half alone",
    )


def _commitment_unit_campaign(flat: dict[str, str], sk: str) -> str:
    unit_campaign = _bare(flat.get("unitCampaignId", ""), "CAMPAIGN")
    if unit_campaign:
        return unit_campaign
    parts = sk.split("#")
    return _bare(parts[2], "CAMPAIGN") if len(parts) >= 4 else ""


def _commitment_verdict(
    profile: str,
    sk: str,
    unit_campaign: str,
    event: str,
    profile_named: bool,
    uc_match: bool,
    event_match: bool,
    tokens: dict[str, set[str]],
) -> tuple[str, str]:
    target = f"event {event}" if event_match else f"Unit Campaign {unit_campaign}"
    if not profile_named:
        return _commitment_unnamed_profile_verdict(profile, target, bool(tokens["profile"]))
    if _commitment_matches_named_filters(uc_match, event_match, tokens):
        return "delete", f"Scout commitment of lane profile {profile} for {target}"
    return (
        "unknown",
        f"commitment {sk!r} of profile {profile} (Unit Campaign {unit_campaign or '?'}, "
        f"event {event or '?'}) is not uniquely named by this lane's unit-campaign/show-and-sell tokens",
    )


def _commitment_unnamed_profile_verdict(profile: str, target: str, has_profile_tokens: bool) -> tuple[str, str]:
    if not has_profile_tokens:
        return (
            "delete",
            f"Scout commitment on lane {target} for profile {profile}, named by a lane unit-campaign/show-and-sell token",
        )
    return "keep", f"commitment on lane {target} belongs to profile {profile}: that profile is not this lane's"


def _commitment_matches_named_filters(uc_match: bool, event_match: bool, tokens: dict[str, set[str]]) -> bool:
    uc_ok = uc_match if tokens["unit-campaign"] else True
    event_ok = event_match if tokens["show-and-sell"] else True
    return (uc_match or event_match) and uc_ok and event_ok


def _commitment_is_relevant(
    profile_named: bool,
    profile_attr: str,
    uc_match: bool,
    event_match: bool,
    tokens: dict[str, set[str]],
) -> bool:
    return profile_named or profile_attr in tokens["profile"] or uc_match or event_match


def _rule_profile_commitment(flat: dict[str, str], tokens: dict[str, set[str]]) -> tuple[str, str] | None:
    pk, sk = flat.get("pk", ""), flat.get("sk", "")
    profile = pk[len("PROFILE#") :]
    profile_attr = _bare(flat.get("profileId", ""), "PROFILE")
    entity_type = flat.get("entityType", "")
    unit_campaign = _commitment_unit_campaign(flat, sk)
    event = _bare(flat.get("showAndSellId", ""), "SHOW_AND_SELL")
    profile_named = profile in tokens["profile"]
    uc_match = bool(unit_campaign) and unit_campaign in tokens["unit-campaign"]
    event_match = bool(event) and event in tokens["show-and-sell"]
    if not _commitment_is_relevant(profile_named, profile_attr, uc_match, event_match, tokens):
        return None
    if profile_attr and profile_attr != profile:
        return "unknown", f"commitment row {sk!r} names profile {profile} in pk but profile {profile_attr} in profileId"
    if entity_type and entity_type != "ScoutCommitment":
        return "unknown", f"row shape {sk!r} (entityType {entity_type!r}) on profile {profile} is not a ScoutCommitment"
    return _commitment_verdict(profile, sk, unit_campaign, event, profile_named, uc_match, event_match, tokens)


def _rule_profile(flat: dict[str, str], tokens: dict[str, set[str]]) -> tuple[str, str] | None:
    pk, sk = flat.get("pk", ""), flat.get("sk", "")
    if sk.startswith("COMMITMENT#"):
        return _rule_profile_commitment(flat, tokens)
    profile = pk[len("PROFILE#") :]
    profile_attr = _bare(flat.get("profileId", ""), "PROFILE")
    entity_type = flat.get("entityType", "")
    if profile not in tokens["profile"] and profile_attr not in tokens["profile"]:
        return None
    if profile_attr and profile_attr != profile:
        return "unknown", f"profile row {sk!r} names profile {profile} in pk but profile {profile_attr} in profileId"
    if sk == "COMMITMENT_GUARD":
        if entity_type and entity_type != "ScoutCommitmentGuard":
            return (
                "unknown",
                f"row shape {sk!r} (entityType {entity_type!r}) on profile {profile} is not a ScoutCommitmentGuard",
            )
        return "delete", f"Scout commitment guard for lane profile {profile}"
    return "unknown", f"row shape {sk!r} on lane profile {profile} is not described by any rule"


def _rule_unit_campaign_pk(
    pk: str, sk: str, flat: dict[str, str], tokens: dict[str, set[str]], subs: set[str]
) -> tuple[str, str] | None:
    suffix = pk[len("UNIT_CAMPAIGN#") :]
    unit_campaign, marker, scoped_campaign = suffix.partition(SCOPED_TOTAL_PARTITION_MARKER)
    if marker:
        return _rule_scoped_total(unit_campaign, _bare(scoped_campaign, "CAMPAIGN"), sk, tokens)
    campaign = _bare(suffix, "CAMPAIGN")
    if campaign not in tokens["unit-campaign"]:
        return None
    if sk == "METADATA":
        if _owner_ids(flat.get("createdByAccountId", "")) & subs:
            return "delete", f"Unit Campaign metadata row for lane Unit Campaign {campaign}"
        return "keep", f"Unit Campaign {campaign} carries no createdByAccountId naming a fixture identity"
    if sk.startswith("MEMBERSHIP#"):
        profile = _bare(flat.get("profileId") or sk[len("MEMBERSHIP#") :], "PROFILE")
        if profile in tokens["profile"]:
            return "delete", f"roster membership of the lane's own Scout profile on Unit Campaign {campaign}"
        return (
            "keep",
            f"membership of profile {profile} on lane Unit Campaign {campaign}: that profile is not this lane's",
        )
    return "unknown", f"row shape {sk!r} on lane Unit Campaign {campaign} is not described by any rule"


def _rule_scout_campaign_pk(
    pk: str, sk: str, flat: dict[str, str], tokens: dict[str, set[str]]
) -> tuple[str, str] | None:
    campaign = _bare(pk[len("SCOUT_CAMPAIGN#") :], "CAMPAIGN")
    profile = _bare(flat.get("profileId", ""), "PROFILE")
    if campaign not in tokens["campaign"] and profile not in tokens["profile"]:
        return None
    if sk == "MEMBERSHIP_GUARD":
        if campaign not in tokens["campaign"]:
            return (
                "unknown",
                f"active-join guard of profile {profile}'s Scout Campaign {campaign}: that Campaign is not "
                "named, and one profile holds a guard per Campaign, so a profile token cannot say which is joined",
            )
        return "delete", f"active-join guard of lane Scout Campaign {campaign}"
    return "unknown", f"row shape {sk!r} for lane Scout Campaign {campaign} is not described by any rule"


def _rule_join_code_pk(pk: str, sk: str, flat: dict[str, str], tokens: dict[str, set[str]]) -> tuple[str, str] | None:
    code = pk[len("JOIN_CODE#") :]
    unit_campaign = _bare(flat.get("unitCampaignId", ""), "CAMPAIGN")
    if sk == "POINTER" and (code in tokens["join-code"] or unit_campaign in tokens["unit-campaign"]):
        return "delete", f"join-code pointer for lane Unit Campaign {unit_campaign or code}"
    return None


def _rule_unit_campaigns(item: dict[str, Any], tokens: dict[str, set[str]], subs: set[str]) -> tuple[str, str] | None:
    flat = _strings(item)
    pk, sk = flat.get("pk", ""), flat.get("sk", "")
    if pk.startswith("UNIT_CAMPAIGN#"):
        return _rule_unit_campaign_pk(pk, sk, flat, tokens, subs)
    if pk.startswith("SCOUT_CAMPAIGN#"):
        return _rule_scout_campaign_pk(pk, sk, flat, tokens)
    if pk.startswith("JOIN_CODE#"):
        return _rule_join_code_pk(pk, sk, flat, tokens)
    if pk.startswith("PROFILE#"):
        return _rule_profile(flat, tokens)
    if pk.startswith("IDEM#"):
        return _rule_marker(pk, sk, tokens, subs)
    return None


SHOW_AND_SELL_ROW_SHAPES: frozenset[str] = frozenset(
    {
        "ShowAndSell",
        "ShowAndSellSlot",
        "ShowAndSellSignup",
        "ShowAndSellSale",
        "ShowAndSellSaleRevision",
        "WeOweObligation",
        "WeOweFulfillment",
        "ShowAndSellFinalization",
        "ShowAndSellFinalizationReturnLine",
        "FinalizationSaleSnapshot",
        "FinalizationWorkSnapshot",
        "ScoutSalesAllocation",
    }
)


_SHOW_AND_SELL_ACTOR_KEYS: tuple[str, ...] = (
    "signedUpByAccountId",
    "confirmedByAccountId",
    "enteredByAccountId",
    "correctedByAccountId",
    "voidedByAccountId",
    "createdByAccountId",
    "actorAccountId",
    "approvedByAccountId",
    "suspendedByAccountId",
)


def _outsider_actors(flat: dict[str, str], subs: set[str]) -> list[str]:
    actors = [flat[key] for key in _SHOW_AND_SELL_ACTOR_KEYS if flat.get(key)]
    return sorted({actor for actor in actors if not (_owner_ids(actor) & subs)})


def _rule_show_and_sells(item: dict[str, Any], tokens: dict[str, set[str]], subs: set[str]) -> tuple[str, str] | None:
    flat = _strings(item)
    pk, sk = flat.get("pk", ""), flat.get("sk", "")
    if pk.startswith("IDEM#"):
        return _rule_marker(pk, sk, tokens, subs)
    if not pk.startswith("SHOW_AND_SELL#"):
        return None
    event = pk[len("SHOW_AND_SELL#") :]
    if event not in tokens["show-and-sell"]:
        return None
    profile = _bare(flat.get("profileId", ""), "PROFILE")
    if profile and profile not in tokens["profile"]:
        return (
            "keep",
            f"row {sk!r} in lane Show & Sell {event} for profile {profile}: that profile is not this lane's",
        )
    outsiders = _outsider_actors(flat, subs)
    if outsiders:
        return (
            "keep",
            f"event row in lane Show & Sell {event} written by {', '.join(outsiders)}, not a fixture identity",
        )
    what = flat.get("entityType")
    if what not in SHOW_AND_SELL_ROW_SHAPES:
        return (
            "unknown",
            f"row shape {sk!r} (entityType {what!r}) in lane Show & Sell {event} is not one of the "
            "shapes the Show & Sell, sale and finalization builders mint",
        )
    return "delete", f"{what} row in lane Show & Sell event {event}"


def _is_inventory_movement(flat: dict[str, str]) -> bool:
    sk = flat.get("sk", "")
    return flat.get("entityType") == "InventoryMovement" or sk.startswith("MOVEMENT#") or "#MOVEMENT#" in sk


def _rule_inventory(item: dict[str, Any], tokens: dict[str, set[str]], subs: set[str]) -> tuple[str, str] | None:
    flat = _strings(item)
    pk = flat.get("pk", "")
    if not pk.startswith("UNIT_CAMPAIGN#"):
        return None
    campaign = _bare(pk[len("UNIT_CAMPAIGN#") :], "CAMPAIGN")
    if campaign not in tokens["unit-campaign"]:
        return None
    profile = _bare(flat.get("profileId", ""), "PROFILE")
    if profile and profile not in tokens["profile"]:
        return (
            "keep",
            f"custody row for profile {profile} in lane Unit Campaign {campaign}: that profile is not this lane's",
        )
    actor = flat.get("actorAccountId", "")
    if actor and not (_owner_ids(actor) & subs):
        return "keep", f"inventory row in lane Unit Campaign {campaign} written by {actor}, not a fixture identity"
    if _is_inventory_movement(flat):
        return (
            "history",
            f"append-only inventory movement history in lane Unit Campaign {campaign}: immutable audit record, "
            "reported as history this sweep does not delete",
        )
    what = flat.get("entityType") or flat.get("sk", "").split("#")[-1]
    return "delete", f"inventory {what} row in lane Unit Campaign {campaign}"


def _rule_orders(item: dict[str, Any], tokens: dict[str, set[str]]) -> tuple[str, str] | None:
    flat = _strings(item)
    campaign = _bare(flat.get("campaignId", ""), "CAMPAIGN")
    order = flat.get("orderId", "")
    explicit_order = order in tokens["order"]
    if campaign not in tokens["campaign"] and not explicit_order:
        return None
    if not explicit_order:
        profile = _bare(flat.get("profileId", ""), "PROFILE")
        if profile and profile not in tokens["profile"]:
            return "keep", f"Order {order} on campaign {campaign} belongs to profile {profile}, not named by this lane"
    return "delete", f"Order row of lane Scout Campaign {campaign} ({order})"


def _rule_fulfillments(item: dict[str, Any], tokens: dict[str, set[str]]) -> tuple[str, str] | None:
    flat = _strings(item)
    pk = flat.get("pk", "")
    order = pk if pk.startswith("ORDER#") else ""
    campaign = _bare(flat.get("campaignId", ""), "CAMPAIGN")
    if order not in tokens["order"] and campaign not in tokens["campaign"]:
        return None
    return "delete", f"fulfillment row of lane Order {_mask_secret(order or campaign)}"


def _lane_rule(label: str, item: dict[str, Any], tokens: dict[str, set[str]], subs: set[str]) -> tuple[str, str] | None:
    if label == "accounts":
        return None
    if label == "units":
        unit_flat = _strings(item)
        if unit_flat.get("pk", "").startswith("IDEM#"):
            return _rule_marker(unit_flat.get("pk", ""), unit_flat.get("sk", ""), tokens, subs)
        return _rule_units(item, tokens, subs)
    if label == "unit-campaigns":
        return _rule_unit_campaigns(item, tokens, subs)
    if label == "inventory":
        return _rule_inventory(item, tokens, subs)
    if label == "orders":
        return _rule_orders(item, tokens)
    if label == "order-fulfillments":
        return _rule_fulfillments(item, tokens)
    if label == "show-and-sells":
        return _rule_show_and_sells(item, tokens, subs)
    return None


def _scan_owned_table(
    d: Any,
    label: str,
    table: str,
    key_names: tuple[str, ...],
    owner_attr: str,
    wanted: set[str],
    mails: set[str],
) -> tuple[list[tuple[str, str, dict[str, str], str]], list[tuple[str, str]]]:
    skipped: list[tuple[str, str]] = []
    scan_kw: dict[str, Any] = {"TableName": table, "ConsistentRead": False}
    rows: list[tuple[dict[str, str], str]] = []
    while True:
        page = d.scan(**scan_kw)
        for item in page.get("Items", []):
            found = _attribution(item, key_names, owner_attr, wanted, mails)
            if found is None:
                flat = _flatten(item)
                skipped.append((label, "/".join(flat.get(k, "") for k in key_names)))
            else:
                rows.append(found)
        if "LastEvaluatedKey" not in page:
            break
        scan_kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    deletable = [
        (label, "/".join(key_vals.values()), {k: key_vals[k] for k in key_names}, reason) for key_vals, reason in rows
    ]
    return deletable, skipped


def owned_rows(d: Any, subs: Iterable[str]) -> tuple[list[tuple[str, str, dict[str, str], str]], list[tuple[str, str]]]:
    wanted = {s for s in subs if s}
    mails = set(emails().values())
    deletable: list[tuple[str, str, dict[str, str], str]] = []
    unattributed: list[tuple[str, str]] = []
    if not wanted:
        return deletable, unattributed
    for label, (table, key_names, owner_attr) in TABLES.items():
        table_deletable, table_skipped = _scan_owned_table(d, label, table, key_names, owner_attr, wanted, mails)
        deletable.extend(table_deletable)
        unattributed.extend(table_skipped)
    return deletable, unattributed


def _remove_secrets(secrets_file: str, out: TextIO) -> None:
    if os.path.exists(secrets_file):
        os.remove(secrets_file)
        print(f"removed {secrets_file}", file=out)


def _present_fixture_users(have: dict[str, dict[str, Any]]) -> tuple[list[str], set[str]]:
    present = [m for m in emails().values() if m in have]
    subs = {s for s in (_attrs(have[m]).get("sub") for m in present) if s}
    return present, subs


def _print_down_plan(
    present: list[str],
    rows: list[tuple[str, str, dict[str, str], str]],
    unattributed: list[tuple[str, str]],
    out: TextIO,
) -> None:
    print(f"plan: delete {len(present)} fixture users", file=out)
    for mail in present:
        print(f"  user   {mail}", file=out)
    if not present:
        print("  user   (none present)", file=out)
    for label, key, _key_doc, reason in rows:
        print(f"  row    {label:<14} {key}  [{reason}]", file=out)
    if not rows:
        print("  row    (no fixture-owned rows found)", file=out)
    for label, key in unattributed:
        print(f"  left   {label:<14} {key}  (not attributable to a fixture sub)", file=out)
    print(
        f"  sweep  tables: {', '.join(TABLES)} — rows in any other table are left behind",
        file=out,
    )


def _delete_single_row(
    d: Any, table: str, label: str, key_doc: dict[str, str], catalog_rows: dict[str, list[str]]
) -> None:
    if label == "unit-campaigns" and key_doc.get("sk") == "METADATA":
        _delete_unit_campaign_metadata(d, key_doc, catalog_rows)
    else:
        d.delete_item(TableName=table, Key={k: {"S": v} for k, v in key_doc.items()})


def _report_catalog_claim_denied(
    label: str,
    key: str,
    width: int,
    exc: _CatalogClaimDenied,
    blocked_catalog: list[str],
    denied_catalog: list[str] | None,
    out: TextIO,
) -> None:
    action = _denied_action(exc.cause)
    blocked_line = _blocked_line(CATALOGS_TABLE, exc.cause)
    if blocked_line not in blocked_catalog:
        blocked_catalog.append(blocked_line)
        if denied_catalog is not None:
            denied_catalog.append(f"{CATALOGS_TABLE}: {action}")
        print(f"  {blocked_line}", file=out)
    print(
        f"  FAILED row   {label:<{width}} {key}  "
        f"kept as residue ({CATALOGS_TABLE} denied {action}; catalog claim not released)",
        file=out,
    )


def _delete_down_rows(d: Any, rows: list[tuple[str, str, dict[str, str], str]], out: TextIO) -> int:
    row_failures = 0
    blocked_catalog: list[str] = []
    catalog_rows: dict[str, list[str]] = {}
    for label, key, key_doc, _reason in rows:
        table = TABLES[label][0]
        try:
            _delete_single_row(d, table, label, key_doc, catalog_rows)
            print(f"  deleted row  {label:<14} {key}", file=out)
        except _CatalogClaimDenied as exc:
            row_failures += 1
            _report_catalog_claim_denied(label, key, 14, exc, blocked_catalog, None, out)
        except (BotoCoreError, ClientError, ValueError) as exc:
            row_failures += 1
            print(f"  FAILED row   {label:<14} {key}  {type(exc).__name__}", file=out)
    return row_failures


def _delete_single_user(c: Any, mail: str, mem: set[str], out: TextIO) -> bool:
    try:
        c.admin_user_global_sign_out(UserPoolId=POOL, Username=mail)
    except BotoCoreError, ClientError:
        pass
    try:
        if mail in mem:
            c.admin_remove_user_from_group(UserPoolId=POOL, Username=mail, GroupName=GROUP)
    except BotoCoreError, ClientError:
        pass
    try:
        c.admin_delete_user(UserPoolId=POOL, Username=mail)
        print(f"  deleted user {mail}", file=out)
        return True
    except (BotoCoreError, ClientError) as exc:
        print(f"  FAILED user  {mail}  {type(exc).__name__}", file=out)
        return False


def _delete_down_users(c: Any, present: list[str], mem: set[str], out: TextIO) -> int:
    return sum(1 for mail in present if not _delete_single_user(c, mail, mem, out))


def apply_down(
    c: Any,
    d: Any,
    assume_yes: bool,
    out: TextIO,
    confirm: Callable[[str], str] = input,
    secrets_file: str = SECRETS_FILE,
) -> int:
    have = pool_users(c)
    mem = group_members(c)
    present, subs = _present_fixture_users(have)
    rows, unattributed = owned_rows(d, subs)
    _print_down_plan(present, rows, unattributed, out)

    if not present and not rows:
        print("nothing to delete", file=out)
        _remove_secrets(secrets_file, out)
        return 0
    if not assume_yes and confirm("proceed? [y/N] ").strip().lower() != "y":
        print("aborted", file=out)
        return 1

    row_failures = _delete_down_rows(d, rows, out)
    if row_failures:
        print(
            f"  {row_failures} row delete(s) failed: the fixture users are kept so their rows "
            "stay attributable — re-run `down` to finish",
            file=out,
        )
        return 1

    user_failures = _delete_down_users(c, present, mem, out)
    _remove_secrets(secrets_file, out)
    if user_failures:
        print(f"  {user_failures} user delete(s) failed; their rows are already gone — re-run `down`", file=out)
        return 1
    return 0


def _is_unclaimed_guard(pk: str, flat: dict[str, str]) -> str | None:
    profile = pk[len("PROFILE#") :]
    profile_attr = _bare(flat.get("profileId", ""), "PROFILE")
    entity_type = flat.get("entityType", "")
    if (not profile_attr or profile_attr == profile) and entity_type in ("", "ScoutCommitmentGuard"):
        return f"Scout commitment guard for lane profile {profile}"
    return None


def _finalize_profile_guard_hits(
    hits: list[tuple[dict[str, str], str, str]],
    unclaimed_guards: list[tuple[dict[str, str], str]],
    deleted_profile_pks: set[str],
    surviving_profile_rows: set[str],
) -> list[tuple[dict[str, str], str, str]]:
    for key_vals, reason in unclaimed_guards:
        if key_vals.get("pk", "") in deleted_profile_pks:
            hits.append((key_vals, "delete", reason))
    if not surviving_profile_rows:
        return hits
    return [
        (
            key_vals,
            "keep",
            f"Scout commitment guard for lane profile {key_vals['pk'][len('PROFILE#') :]} cannot be deleted "
            "while other rows remain on that profile partition",
        )
        if (
            key_vals.get("pk", "") in surviving_profile_rows
            and key_vals.get("sk", "") == "COMMITMENT_GUARD"
            and decision == "delete"
        )
        else (key_vals, decision, reason)
        for key_vals, decision, reason in hits
    ]


def _record_profile_guard_state(
    pk: str,
    sk: str,
    flat: dict[str, str],
    found: tuple[str, str] | None,
    key_vals: dict[str, str],
    unclaimed_guards: list[tuple[dict[str, str], str]],
    surviving_profile_rows: set[str],
    deleted_profile_pks: set[str],
) -> bool:
    if sk != "COMMITMENT_GUARD":
        target = deleted_profile_pks if found is not None and found[0] == "delete" else surviving_profile_rows
        target.add(pk)
        return False
    if found is not None:
        return False
    reason = _is_unclaimed_guard(pk, flat)
    if reason is not None:
        unclaimed_guards.append((key_vals, reason))
    return True


def _scan_lane_item(
    label: str,
    item: dict[str, Any],
    key_names: tuple[str, ...],
    tokens: dict[str, set[str]],
    subs: set[str],
    hits: list[tuple[dict[str, str], str, str]],
    unclaimed_guards: list[tuple[dict[str, str], str]],
    surviving_profile_rows: set[str],
    deleted_profile_pks: set[str],
) -> None:
    flat = _strings(item)
    pk, sk = flat.get("pk", ""), flat.get("sk", "")
    found = _lane_rule(label, item, tokens, subs)
    key_vals = {k: flat.get(k, "") for k in key_names}
    if label == "unit-campaigns" and pk.startswith("PROFILE#"):
        handled = _record_profile_guard_state(
            pk, sk, flat, found, key_vals, unclaimed_guards, surviving_profile_rows, deleted_profile_pks
        )
        if handled:
            return
    if found is not None:
        hits.append((key_vals, found[0], found[1]))


def _scan_lane_rows(
    d: Any, label: str, table: str, tokens: dict[str, set[str]], subs: set[str]
) -> list[tuple[dict[str, str], str, str]]:
    key_names = SWEEP_TABLES[label][1]
    hits: list[tuple[dict[str, str], str, str]] = []
    unclaimed_guards: list[tuple[dict[str, str], str]] = []
    surviving_profile_rows: set[str] = set()
    deleted_profile_pks: set[str] = set()
    scan_kw: dict[str, Any] = {"TableName": table, "ConsistentRead": False}
    while True:
        page = d.scan(**scan_kw)
        for item in page.get("Items", []):
            _scan_lane_item(
                label,
                item,
                key_names,
                tokens,
                subs,
                hits,
                unclaimed_guards,
                surviving_profile_rows,
                deleted_profile_pks,
            )
        if "LastEvaluatedKey" not in page:
            break
        scan_kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return _finalize_profile_guard_hits(hits, unclaimed_guards, deleted_profile_pks, surviving_profile_rows)


def _profile_partition_has_other_rows(d: Any, table: str, pk: str) -> bool:
    query_kw: dict[str, Any] = {
        "TableName": table,
        "KeyConditionExpression": "pk = :pk",
        "ExpressionAttributeValues": {":pk": {"S": pk}},
        "ConsistentRead": True,
    }
    while True:
        page = d.query(**query_kw)
        for item in page.get("Items", []):
            if _strings(item).get("sk") != "COMMITMENT_GUARD":
                return True
        last = page.get("LastEvaluatedKey")
        if not last:
            return False
        query_kw["ExclusiveStartKey"] = last


def _catalog_metadata_pks(d: Any, catalog_id: str) -> list[str]:
    pks: list[str] = []
    scan_kw: dict[str, Any] = {
        "TableName": SWEEP_TABLES["unit-campaigns"][0],
        "ConsistentRead": True,
        "FilterExpression": "catalogId = :catalogId AND #sk = :metadata",
        "ExpressionAttributeNames": {"#sk": "sk"},
        "ExpressionAttributeValues": {":catalogId": {"S": catalog_id}, ":metadata": {"S": "METADATA"}},
    }
    while True:
        scan_resp = d.scan(**scan_kw)
        pks.extend(row["pk"]["S"] for row in scan_resp.get("Items", []))
        if "LastEvaluatedKey" not in scan_resp:
            return pks
        scan_kw["ExclusiveStartKey"] = scan_resp["LastEvaluatedKey"]


class _CatalogClaimDenied(RuntimeError):
    def __init__(self, cause: BaseException) -> None:
        super().__init__(str(cause))
        self.cause = cause


def _fetch_catalog_item(d: Any, catalog_id: str) -> dict[str, Any]:
    try:
        return (
            d.get_item(TableName=CATALOGS_TABLE, Key={"catalogId": {"S": catalog_id}}, ConsistentRead=True).get("Item")
            or {}
        )
    except Exception as exc:
        if _denied_action(exc) != type(exc).__name__:
            raise _CatalogClaimDenied(exc) from exc
        raise


def _transact_delete_unit_campaign_metadata(d: Any, table: str, key: dict[str, Any], catalog_id: str) -> None:
    try:
        d.transact_write_items(
            TransactItems=[
                {
                    "Delete": {
                        "TableName": table,
                        "Key": key,
                        "ConditionExpression": "attribute_exists(pk) AND catalogId = :catalogId",
                        "ExpressionAttributeValues": {":catalogId": {"S": catalog_id}},
                    }
                },
                {
                    "Update": {
                        "TableName": CATALOGS_TABLE,
                        "Key": {"catalogId": {"S": catalog_id}},
                        "UpdateExpression": "SET unitCampaignCount = unitCampaignCount - :one",
                        "ConditionExpression": "unitCampaignCount > :zero",
                        "ExpressionAttributeValues": {":one": {"N": "1"}, ":zero": {"N": "0"}},
                    }
                },
            ]
        )
    except Exception as exc:
        if _denied_action(exc) != type(exc).__name__ and CATALOGS_TABLE in str(exc):
            raise _CatalogClaimDenied(exc) from exc
        raise


def _should_decrement_catalog(d: Any, catalog_id: str, pk: str, catalog_rows: dict[str, list[str]]) -> bool:
    catalog = _fetch_catalog_item(d, catalog_id)
    raw_count = (catalog.get("unitCampaignCount") or {}).get("N")
    count = int(raw_count) if raw_count is not None else 0
    if catalog_id not in catalog_rows:
        catalog_rows[catalog_id] = _catalog_metadata_pks(d, catalog_id)
    remaining = sum(1 for row_pk in catalog_rows[catalog_id] if row_pk != pk)
    return count > remaining


def _delete_unit_campaign_metadata(d: Any, key_doc: dict[str, str], catalog_rows: dict[str, list[str]]) -> None:
    table = SWEEP_TABLES["unit-campaigns"][0]
    key = {k: {"S": v} for k, v in key_doc.items()}
    item = d.get_item(TableName=table, Key=key, ConsistentRead=True).get("Item") or {}
    catalog_id = (item.get("catalogId") or {}).get("S", "")
    if not catalog_id:
        d.delete_item(TableName=table, Key=key)
        return
    if _should_decrement_catalog(d, catalog_id, key["pk"]["S"], catalog_rows):
        _transact_delete_unit_campaign_metadata(d, table, key, catalog_id)
    else:
        d.delete_item(TableName=table, Key=key)
    catalog_rows[catalog_id].remove(key["pk"]["S"])


def _classify_lane_hit(
    label: str,
    key_vals: dict[str, str],
    decision: str,
    reason: str,
    plan: list[tuple[str, str, dict[str, str], str]],
    kept: list[str],
    unknown: list[str],
    history: list[str],
) -> None:
    key = _mask_secret("/".join(key_vals.values()))
    if decision == "delete":
        plan.append((label, key, dict(key_vals), reason))
    elif decision == "unknown":
        unknown.append(f"UNKNOWN  {label:<18} {key}  [{reason}]")
    elif decision == "history":
        history.append(f"HISTORY  {label:<18} {key}  [{reason}]")
    elif decision == "keep":
        kept.append(f"kept   {label:<18} {key}  [{reason}]")
    else:
        unknown.append(f"UNKNOWN  {label:<18} {key}  [rule verdict {decision!r} is not one of {LANE_VERDICTS}]")


def _collect_sweep_plan(
    d: Any, tokens: dict[str, set[str]], wanted: set[str]
) -> tuple[
    list[tuple[str, str, dict[str, str], str]],
    list[str],
    list[str],
    list[str],
    list[str],
    list[str],
    list[str],
]:
    plan: list[tuple[str, str, dict[str, str], str]] = []
    kept: list[str] = []
    unknown: list[str] = []
    history: list[str] = []
    blocked: list[str] = []
    denied: list[str] = []
    scanned: list[str] = []
    for label, (table, _key_names, _owner_attr) in SWEEP_TABLES.items():
        try:
            found = _scan_lane_rows(d, label, table, tokens, wanted)
        except (BotoCoreError, ClientError) as exc:
            blocked.append(_blocked_line(table, exc))
            denied.append(f"{table}: {_denied_action(exc)}")
            continue
        scanned.append(f"reach {table:<34} scanned, {len(found)} row(s) named by these tokens")
        for key_vals, decision, reason in found:
            _classify_lane_hit(label, key_vals, decision, reason, plan, kept, unknown, history)
    return plan, kept, unknown, history, blocked, denied, scanned


def _print_sweep_plan(
    named: int,
    scanned: list[str],
    blocked: list[str],
    plan: list[tuple[str, str, dict[str, str], str]],
    unknown: list[str],
    history: list[str],
    kept: list[str],
    out: TextIO,
) -> None:
    print(f"plan: sweep {named} lane token(s) over {len(SWEEP_TABLES)} table(s)", file=out)
    for line in scanned:
        print(f"  {line}", file=out)
    for line in blocked:
        print(f"  {line}", file=out)
    for label, key, _key_doc, reason in plan:
        print(f"  row    {label:<18} {key}  [{reason}]", file=out)
    for line in unknown:
        print(f"  {line}", file=out)
    for line in history:
        print(f"  {line}", file=out)
    for line in kept:
        print(f"  {line}", file=out)
    if not plan:
        print("  row    (no row names these lane tokens in a shape a rule deletes)", file=out)


def _try_delete_sweep_row(
    d: Any,
    label: str,
    key: str,
    key_doc: dict[str, str],
    catalog_rows: dict[str, list[str]],
    failed_profile_pks: set[str],
    blocked_catalog: list[str],
    denied_catalog: list[str],
    out: TextIO,
) -> int:
    is_guard = label == "unit-campaigns" and key_doc.get("sk") == "COMMITMENT_GUARD"
    if is_guard and key_doc.get("pk", "") in failed_profile_pks:
        print(
            f"  FAILED row   {label:<18} {key}  kept because another row on this profile partition failed to delete",
            file=out,
        )
        return 1
    table = SWEEP_TABLES[label][0]
    try:
        if is_guard and _profile_partition_has_other_rows(d, table, key_doc.get("pk", "")):
            failed_profile_pks.add(key_doc["pk"])
            print(
                f"  FAILED row   {label:<18} {key}  "
                "kept because a strongly consistent check found other rows on this profile partition",
                file=out,
            )
            return 1
        _delete_single_row(d, table, label, key_doc, catalog_rows)
        print(f"  deleted row  {label:<18} {key}", file=out)
        return 0
    except _CatalogClaimDenied as exc:
        _report_catalog_claim_denied(label, key, 18, exc, blocked_catalog, denied_catalog, out)
        return 1
    except (BotoCoreError, ClientError, ValueError) as exc:
        if label == "unit-campaigns" and key_doc.get("pk", "").startswith("PROFILE#"):
            failed_profile_pks.add(key_doc["pk"])
        print(f"  FAILED row   {label:<18} {key}  {type(exc).__name__}", file=out)
        return 1


def _execute_sweep_plan(
    d: Any, plan: list[tuple[str, str, dict[str, str], str]], out: TextIO
) -> tuple[int, list[str], list[str]]:
    plan.sort(key=lambda entry: entry[0] == "unit-campaigns" and entry[2].get("sk") == "COMMITMENT_GUARD")
    failures = 0
    blocked_catalog: list[str] = []
    denied_catalog: list[str] = []
    catalog_rows: dict[str, list[str]] = {}
    failed_profile_pks: set[str] = set()
    for label, key, key_doc, _reason in plan:
        failures += _try_delete_sweep_row(
            d, label, key, key_doc, catalog_rows, failed_profile_pks, blocked_catalog, denied_catalog, out
        )
    return failures, blocked_catalog, denied_catalog


def _re_scan_sweep_rows(d: Any, tokens: dict[str, set[str]], wanted: set[str], blocked: list[str], out: TextIO) -> int:
    failures = 0
    for label, (table, _key_names, _owner_attr) in SWEEP_TABLES.items():
        if any(line.startswith(f"BLOCKED {table}") for line in blocked):
            continue
        try:
            still = _scan_lane_rows(d, label, table, tokens, wanted)
        except (BotoCoreError, ClientError) as exc:
            failures += 1
            print(f"  FAILED scan  {table}  {type(exc).__name__}", file=out)
            continue
        for key_vals, decision, reason in still:
            if decision == "delete":
                failures += 1
                print(f"  LEFT   {label:<18} {_mask_secret('/'.join(key_vals.values()))}  [{reason}]", file=out)
    return failures


def _report_sweep_summary(
    kept: list[str],
    unknown: list[str],
    history: list[str],
    blocked: list[str],
    denied: list[str],
    blocked_catalog: list[str],
    denied_catalog: list[str],
    out: TextIO,
) -> None:
    if kept:
        print(
            f"  {len(kept)} row(s) a rule reviewed and left: another tenant's row on a lane partition, "
            "which this sweep was never meant to take",
            file=out,
        )
    if unknown:
        print(
            f"  {len(unknown)} row(s) a lane token names are UNRESOLVED: no reviewed rule describes that shape, "
            "or the row cannot be attributed either way.  Nothing deleted them and the sweep cannot say they are "
            "this lane's, so it fails closed",
            file=out,
        )
    if history:
        print(
            f"  {len(history)} row(s) of this lane's own append-only history are retained on purpose and are "
            "NOT cleaned: that residual is the owner's to accept, not this command's",
            file=out,
        )
    if blocked:
        print(
            f"  {len(blocked)} table(s) could not be read by this identity ({'; '.join(denied)}): their "
            "lane rows are neither removed nor proven absent, and the permission named there is what to ask for",
            file=out,
        )
    if blocked_catalog:
        print(
            f"  catalog claim release was denied ({'; '.join(denied_catalog)}): the Unit Campaign metadata row(s) "
            "above were kept as residue, and the permission named there is what to ask for",
            file=out,
        )


def sweep_lane_rows(d: Any, subs: Iterable[str], tokens: dict[str, set[str]], out: TextIO) -> int:
    wanted = {s for s in subs if s}
    if not wanted:
        print("sweep: no fixture subs to attribute rows to; nothing deleted", file=out)
        return 1
    named = sum(len(values) for values in tokens.values())
    if not named:
        print(
            "sweep: refusing to run without a typed --lane <kind>=<value> token; an unbounded "
            "sweep would reach another run's rows",
            file=out,
        )
        return 1

    plan, kept, unknown, history, blocked, denied, scanned = _collect_sweep_plan(d, tokens, wanted)
    _print_sweep_plan(named, scanned, blocked, plan, unknown, history, kept, out)
    failures, blocked_catalog, denied_catalog = _execute_sweep_plan(d, plan, out)
    failures += _re_scan_sweep_rows(d, tokens, wanted, blocked, out)
    _report_sweep_summary(kept, unknown, history, blocked, denied, blocked_catalog, denied_catalog, out)
    if failures or blocked or unknown or history:
        return 1
    print(
        f"  swept {len(plan)} row(s); a re-scan finds no row these rules call this lane's",
        file=out,
    )
    return 0


def _extract_lane_tokens(argv: list[str]) -> tuple[str, ...]:
    return tuple(v for i, v in enumerate(argv) if i > 1 and argv[i - 1] == "--lane" and v)


def _run_sweep_cli(argv: list[str], cognito: Any, out: TextIO) -> int:
    tokens, problems = parse_lane_tokens(_extract_lane_tokens(argv))
    for problem in problems:
        print(f"sweep: refused — {problem}", file=out)
    if problems:
        return 2
    if not any(tokens.values()):
        print(
            "sweep: pass at least one --lane <kind>=<value> token "
            f"({', '.join(sorted(TOKEN_SHAPES))}); an unbounded sweep would reach another run's rows",
            file=out,
        )
        return 2
    if "--yes" not in argv:
        print("sweep: refusing to delete without --yes (this sweep is not interactive)", file=out)
        return 2
    _present, subs = _present_fixture_users(pool_users(cognito))
    return sweep_lane_rows(ddb(), subs, tokens, out)


def main(argv: list[str], out: TextIO = sys.stdout) -> int:
    action = argv[1] if len(argv) > 1 else "status"
    if action not in {"status", "up", "down", "sweep"}:
        print(USAGE, file=out)
        return 2
    cognito = cip()
    if action == "status":
        render_status(cognito, out)
        return 0
    if action == "sweep":
        return _run_sweep_cli(argv, cognito, out)
    if action == "up":
        values = apply_up(cognito, out)
        sign_in_proof(cognito, values, out)
        render_status(cognito, out)
        return 0
    return apply_down(cognito, ddb(), "--yes" in argv, out)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
