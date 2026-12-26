import ast
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
PYPROJECT = REPO_ROOT / "pyproject.toml"
EXPECTED_PYTHON_FLOOR = (3, 14)


def _multi_type_except_count(path: Path) -> int:
    tree = ast.parse(path.read_text())
    return sum(1 for node in ast.walk(tree) if isinstance(node, ast.ExceptHandler) and isinstance(node.type, ast.Tuple))


def test_src_still_uses_multi_type_except_handlers() -> None:
    assert SRC_ROOT.is_dir(), f"expected source tree at {SRC_ROOT}"

    total = sum(_multi_type_except_count(path) for path in sorted(SRC_ROOT.rglob("*.py")))
    assert total >= 1, "no multi-type except handlers under src/; guard would be vacuous"


def test_src_is_in_ruff_formats_canonical_spelling() -> None:
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not installed in this environment")

    result = subprocess.run(
        [ruff, "format", "--check", "src/"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, (
        "src/ is not in the spelling `ruff format` produces at the pinned target "
        "version. Multi-type except clauses must be left unparenthesized: the "
        "formatter strips parentheses around them.\n" + result.stdout + result.stderr
    )


def test_ruff_target_version_matches_the_python_floor() -> None:
    config = tomllib.loads(PYPROJECT.read_text())

    requires_python = config["project"]["requires-python"]
    floor = tuple(int(part) for part in requires_python.lstrip(">=").split("."))
    assert floor == EXPECTED_PYTHON_FLOOR, f"unexpected Python floor: {requires_python}"

    target_version = config["tool"]["ruff"]["target-version"]
    assert target_version == f"py{EXPECTED_PYTHON_FLOOR[0]}{EXPECTED_PYTHON_FLOOR[1]}", (
        f"ruff target-version is {target_version!r} but requires-python is {requires_python!r}; "
        "they must agree or the formatter's output for multi-type except clauses changes"
    )
