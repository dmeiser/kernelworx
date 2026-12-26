from pathlib import Path

import pytest
from radon.complexity import cc_visit

REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_GRADE_B_COMPLEXITY = 10


@pytest.mark.parametrize(
    ("rel_path", "func_name"),
    [
        ("scripts/qa_fixture.py", "sweep_lane_rows"),
        ("scripts/qa_fixture.py", "apply_down"),
        ("scripts/check_comment_only_diff.py", "assess"),
    ],
)
def test_refactored_script_functions_stay_within_grade_b_complexity(rel_path: str, func_name: str) -> None:
    source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    blocks = {block.name: block.complexity for block in cc_visit(source)}
    assert func_name in blocks, f"{func_name} not found in {rel_path}"
    assert blocks[func_name] <= MAX_GRADE_B_COMPLEXITY, (
        f"{rel_path}:{func_name} has CC={blocks[func_name]}, expected <= {MAX_GRADE_B_COMPLEXITY}"
    )
