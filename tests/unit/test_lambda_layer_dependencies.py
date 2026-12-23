import re
import subprocess
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = REPO_ROOT / "pyproject.toml"
UV_LOCK = REPO_ROOT / "uv.lock"
DEV_ONLY_PACKAGES = {"openpyxl", "et-xmlfile"}


def _normalize_name(requirement: str) -> str:
    match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
    assert match, f"cannot parse package name from requirement {requirement!r}"
    return re.sub(r"[-_.]+", "-", match.group(1)).lower()


def _requirement_names(lines: str) -> set[str]:
    names: set[str] = set()
    for raw in lines.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("-"):
            continue
        names.add(_normalize_name(stripped))
    return names


def test_pyproject_keeps_openpyxl_out_of_runtime_dependencies() -> None:
    config = tomllib.loads(PYPROJECT.read_text())
    runtime = {_normalize_name(dep) for dep in config["project"]["dependencies"]}
    dev = {_normalize_name(dep) for dep in config["dependency-groups"]["dev"]}

    assert not (runtime & DEV_ONLY_PACKAGES), (
        f"dev-only packages found in [project].dependencies: {sorted(runtime & DEV_ONLY_PACKAGES)}"
    )
    assert "openpyxl" in dev, "openpyxl must remain in [dependency-groups].dev for e2e report tests"


def test_uv_lock_keeps_openpyxl_out_of_runtime_dependencies() -> None:
    lock = tomllib.loads(UV_LOCK.read_text())
    matches = [pkg for pkg in lock["package"] if pkg.get("name") == "kernelworx"]
    assert len(matches) == 1, f"expected single kernelworx entry in uv.lock, got {len(matches)}"
    pkg = matches[0]

    runtime = {_normalize_name(dep["name"]) for dep in pkg.get("dependencies", [])}
    requires_dist = {_normalize_name(dep["name"]) for dep in pkg.get("metadata", {}).get("requires-dist", [])}
    dev = {_normalize_name(dep["name"]) for dep in pkg.get("dev-dependencies", {}).get("dev", [])}
    requires_dev = {
        _normalize_name(dep["name"]) for dep in pkg.get("metadata", {}).get("requires-dev", {}).get("dev", [])
    }

    assert not (runtime & DEV_ONLY_PACKAGES), (
        f"dev-only packages found in uv.lock kernelworx dependencies: {sorted(runtime & DEV_ONLY_PACKAGES)}"
    )
    assert not (requires_dist & DEV_ONLY_PACKAGES), (
        f"dev-only packages found in uv.lock kernelworx requires-dist: {sorted(requires_dist & DEV_ONLY_PACKAGES)}"
    )
    assert "openpyxl" in dev, "openpyxl must be listed in uv.lock kernelworx dev-dependencies.dev"
    assert "openpyxl" in requires_dev, "openpyxl must be listed in uv.lock kernelworx metadata.requires-dev.dev"


def test_uv_export_no_dev_excludes_openpyxl_from_lambda_layer() -> None:
    result = subprocess.run(
        ["uv", "export", "--no-dev", "--frozen", "--format", "requirements.txt", "--no-hashes"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    exported = _requirement_names(result.stdout)

    assert {"aioboto3", "boto3", "tzdata"} <= exported, (
        f"unexpected uv export --no-dev output; missing core runtime packages from {sorted(exported)}"
    )
    assert not (exported & DEV_ONLY_PACKAGES), (
        f"uv export --no-dev still bundles dev-only packages into the Lambda layer: {sorted(exported & DEV_ONLY_PACKAGES)}"
    )
