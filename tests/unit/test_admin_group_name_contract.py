from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

ADMIN_GROUP = "ADMIN"

SITES = [
    (
        "tofu/application/appsync/js-resolvers/get_catalog_for_delete_fn.js",
        r"const isAdmin = groups\.includes\('([^']+)'\)",
        "deleteCatalog resolver (JS)",
    ),
    (
        "src/utils/auth.py",
        r'return "([^"]+)" in groups',
        "is_admin() (Python)",
    ),
    (
        "src/handlers/admin_user_operations.py",
        r'"isAdmin": "([^"]+)" in groups',
        "admin list-users (Python)",
    ),
    (
        "frontend/src/contexts/AuthContext.tsx",
        r"return groups\.includes\('([^']+)'\)",
        "AuthContext (frontend)",
    ),
    (
        "frontend/src/lib/amrTripwire.ts",
        r"return list\.includes\('([^']+)'\)",
        "amrTripwire (frontend)",
    ),
]


def _admin_literal(relpath: str, pattern: str) -> str:
    source = (REPO_ROOT / relpath).read_text(encoding="utf-8")
    matches = re.findall(pattern, source)
    assert matches, f"no admin group check matching {pattern!r} in {relpath}"
    assert len(matches) == 1, f"expected one admin group check in {relpath}, found {matches}"
    return matches[0]


def _admin_expression(relpath: str, pattern: str) -> str:
    source = (REPO_ROOT / relpath).read_text(encoding="utf-8")
    found = re.findall(pattern, source)
    assert found, f"no admin group check matching {pattern!r} in {relpath}"
    expression = re.search(pattern, source).group(0)
    return expression


@pytest.mark.parametrize(("relpath", "pattern", "label"), SITES, ids=[site[2] for site in SITES])
def test_admin_group_name_is_uppercase_admin(relpath: str, pattern: str, label: str) -> None:
    literal = _admin_literal(relpath, pattern)
    assert literal == ADMIN_GROUP, (
        f"{label} ({relpath}) checks the Cognito group {literal!r}, "
        f"but the admin group name is {ADMIN_GROUP!r}. The group is created "
        f"out-of-band, so the five call sites must agree byte-for-byte (#504)."
    )


@pytest.mark.parametrize(("relpath", "pattern", "label"), SITES, ids=[site[2] for site in SITES])
def test_no_site_accepts_a_lowercase_admin_spelling(relpath: str, pattern: str, label: str) -> None:
    expression = _admin_expression(relpath, pattern)
    lowercase_in_expression = re.findall(r"['\"]admin['\"]", expression)
    assert not lowercase_in_expression, (
        f"{label} ({relpath}) admin check {expression!r} still accepts a "
        f"lowercase 'admin' spelling; only the uppercase {ADMIN_GROUP!r} "
        f"group grants admin (#504)."
    )
