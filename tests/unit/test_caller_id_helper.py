import ast
from pathlib import Path
from typing import List, Set

from src.handlers import list_catalogs_in_use
from src.utils.appsync_types import get_caller_id
from src.utils.errors import ErrorCode

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
ALLOWED = SRC_ROOT / "utils" / "appsync_types.py"


def _is_identity_source(node: ast.AST) -> bool:
    if isinstance(node, ast.Subscript):
        slice_node = node.slice
        return isinstance(slice_node, ast.Constant) and slice_node.value == "identity"
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
        return bool(node.args) and isinstance(node.args[0], ast.Constant) and node.args[0].value == "identity"
    return False


def _reads_sub_from_identity(tree: ast.Module) -> List[int]:
    hits: List[int] = []
    identity_names: Set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_identity_source(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    identity_names.add(target.id)

    def is_identity_expr(node: ast.AST) -> bool:
        return _is_identity_source(node) or (isinstance(node, ast.Name) and node.id in identity_names)

    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and is_identity_expr(node.value):
            slice_node = node.slice
            if isinstance(slice_node, ast.Constant) and slice_node.value == "sub":
                hits.append(node.lineno)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "sub"
        ):
            receiver = node.func.value
            if is_identity_expr(receiver) or (
                isinstance(receiver, ast.BoolOp) and any(is_identity_expr(value) for value in receiver.values)
            ):
                hits.append(node.lineno)

    return sorted(hits)


def test_no_handler_inlines_the_caller_id_read() -> None:
    offenders: List[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        if path == ALLOWED:
            continue
        tree = ast.parse(path.read_text())
        for lineno in _reads_sub_from_identity(tree):
            offenders.append(f"{path.relative_to(REPO_ROOT)}:{lineno}")

    assert offenders == [], "inline caller-ID extraction reintroduced; call get_caller_id() instead: " + ", ".join(
        offenders
    )


def test_list_catalogs_in_use_reports_unauthenticated_instead_of_key_error() -> None:
    result = list_catalogs_in_use.handler({"identity": None}, None)

    assert result["__isError"] is True
    assert result["errorCode"] == ErrorCode.UNAUTHORIZED


def test_get_caller_id_is_the_total_dialect() -> None:
    assert get_caller_id({"identity": {"sub": "user-1"}}) == "user-1"
    assert get_caller_id({"identity": None}) is None
    assert get_caller_id({"identity": {}}) is None
    assert get_caller_id({}) is None


def test_get_caller_id_tolerates_a_non_mapping_identity() -> None:
    for identity in ("not-a-dict", 42, 0, ["sub"], object()):
        assert get_caller_id({"identity": identity}) is None
