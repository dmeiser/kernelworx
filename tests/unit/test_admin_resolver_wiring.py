from __future__ import annotations

from pathlib import Path

import hcl2

REPO_ROOT = Path(__file__).resolve().parents[2]
APPSYNC_MODULE = REPO_ROOT / "tofu" / "application" / "modules" / "appsync"
RESOLVER_FILES = [
    APPSYNC_MODULE / "resolvers_mutations.tf",
    APPSYNC_MODULE / "resolvers_queries.tf",
]
PASSTHROUGH_RESOLVER = "lambda_passthrough_resolver.js"

EXPECTED_ADMIN_FIELDS = {
    "adminResetUserPassword",
    "adminPurgeUserAccount",
    "adminDeleteUserOrders",
    "adminDeleteUserCampaigns",
    "adminDeleteUserShares",
    "adminDeleteUserProfiles",
    "createManagedCatalog",
    "adminDeleteShare",
    "adminUpdateCampaignSharedCode",
    "adminListUsers",
    "adminSearchUser",
    "adminGetUserProfiles",
    "adminGetUserCatalogs",
    "adminGetUserCampaigns",
    "adminGetUserSharedCampaigns",
    "adminGetProfileShares",
}


def _norm(value):
    if isinstance(value, str):
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        if value.startswith("${") and value.endswith("}"):
            value = value[2:-1]
    return value


def _all_resolvers():
    resolvers = []
    for path in RESOLVER_FILES:
        with path.open() as handle:
            parsed = hcl2.load(handle)
        for block in parsed["resource"]:
            for type_name, named in block.items():
                if _norm(type_name) != "aws_appsync_resolver":
                    continue
                for resolver_name, attrs in named.items():
                    resolvers.append((_norm(resolver_name), attrs))
    return resolvers


def _admin_resolvers():
    return [
        (name, attrs)
        for name, attrs in _all_resolvers()
        if _norm(attrs.get("data_source", "")) == "aws_appsync_datasource.admin_operations.name"
    ]


def test_admin_resolver_set_matches_expected_fields():
    admin_fields = {_norm(attrs["field"]) for _, attrs in _admin_resolvers()}
    assert admin_fields == EXPECTED_ADMIN_FIELDS


def test_every_admin_resolver_runs_passthrough_code_as_unit_resolver():
    admin = _admin_resolvers()
    assert len(admin) == len(EXPECTED_ADMIN_FIELDS)
    for name, attrs in admin:
        code = str(attrs.get("code", ""))
        assert PASSTHROUGH_RESOLVER in code, f"{name} missing passthrough code"
        runtimes = attrs.get("runtime") or []
        assert len(runtimes) == 1, f"{name} must declare exactly one runtime"
        assert _norm(runtimes[0].get("name", "")) == "APPSYNC_JS", f"{name} runtime"
        assert _norm(runtimes[0].get("runtime_version", "")) == "1.0.0", f"{name} runtime version"
        assert "kind" not in attrs, f"{name} must stay a UNIT resolver"


def test_passthrough_code_not_attached_to_other_datasources():
    offenders = []
    for name, attrs in _all_resolvers():
        if _norm(attrs.get("data_source", "")) == "aws_appsync_datasource.admin_operations.name":
            continue
        code = str(attrs.get("code", ""))
        if PASSTHROUGH_RESOLVER in code:
            offenders.append(name)
    assert offenders == [], (
        f"non-admin resolvers must not forward the admin-shaped payload; passthrough code found on: {offenders}"
    )
