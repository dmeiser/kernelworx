from __future__ import annotations

import fnmatch
import json
from pathlib import Path

import hcl2

REPO_ROOT = Path(__file__).resolve().parents[2]
CLOUDFRONT_MAIN_TF = REPO_ROOT / "tofu" / "application" / "modules" / "cloudfront" / "main.tf"
FRONTEND_PUBLIC = REPO_ROOT / "frontend" / "public"


def _load_auth_path_patterns() -> list[str]:
    with CLOUDFRONT_MAIN_TF.open() as f:
        doc = hcl2.load(f)
    locals_block = doc["locals"]
    if isinstance(locals_block, list):
        locals_block = locals_block[0]
    patterns = locals_block["auth_path_patterns"]
    return [json.loads(p) if isinstance(p, str) and p.startswith('"') else p for p in patterns]


def _public_url_paths() -> list[str]:
    paths = []
    for entry in sorted(FRONTEND_PUBLIC.rglob("*")):
        rel = entry.relative_to(FRONTEND_PUBLIC).as_posix()
        paths.append(f"/{rel}")
    return paths


def test_auth_path_patterns_local_exists() -> None:
    patterns = _load_auth_path_patterns()
    assert patterns, "local.auth_path_patterns must not be empty"


def test_no_frontend_public_path_matches_an_auth_pattern() -> None:
    patterns = _load_auth_path_patterns()
    shadowed = [p for p in _public_url_paths() if any(fnmatch.fnmatchcase(p, pat) for pat in patterns)]
    assert not shadowed, (
        f"frontend/public paths shadowed by the CloudFront auth behaviors {patterns}: {shadowed}. "
        "They would be proxied to the Cognito origin and 404 (the /logo.svg incident, #689) - "
        "rename them off the wildcard."
    )


def test_renamed_brand_assets_are_off_the_wildcard() -> None:
    patterns = _load_auth_path_patterns()
    for name in ("kernelworx-logo.svg", "kernelworx-logo-rotating.svg"):
        path = f"/{name}"
        assert (FRONTEND_PUBLIC / name).is_file(), f"{path} must exist in frontend/public"
        assert not any(fnmatch.fnmatchcase(path, pat) for pat in patterns)
    assert not (FRONTEND_PUBLIC / "logo.svg").exists()
    assert not (FRONTEND_PUBLIC / "logo-rotating.svg").exists()
