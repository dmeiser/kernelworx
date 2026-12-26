from __future__ import annotations

import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = REPO_ROOT / "pyproject.toml"


def test_ruff_enables_ruf100() -> None:
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    extend_select = config["tool"]["ruff"]["lint"]["extend-select"]
    assert "RUF100" in extend_select, "RUF100 must be enabled to reject unused noqa directives"


def test_no_unused_noqa_directives_across_python_trees() -> None:
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not installed in this environment")

    result = subprocess.run(
        [ruff, "check", "--extend-select", "RUF100", "src/", "tests/", "scripts/"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
