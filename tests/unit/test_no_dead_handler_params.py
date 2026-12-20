import ast
from pathlib import Path

HANDLERS_DIR = Path(__file__).resolve().parents[2] / "src" / "handlers"

_EXCLUDED_PARAMS = {"self", "cls", "context"}


def _parameter_names(func: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = func.args
    names = [arg.arg for group in ("posonlyargs", "args", "kwonlyargs") for arg in getattr(args, group)]
    if args.vararg is not None:
        names.append(args.vararg.arg)
    if args.kwarg is not None:
        names.append(args.kwarg.arg)
    return names


def _loaded_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}


def _dead_params(path: Path, source: str) -> list[str]:
    tree = ast.parse(source)
    findings = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        loaded = _loaded_names(node)
        for name in _parameter_names(node):
            if name not in _EXCLUDED_PARAMS and name not in loaded:
                findings.append(f"{path}:{node.lineno} in {node.name}(): '{name}'")
    return findings


def test_no_dead_params_in_handlers() -> None:
    dead = []
    for path in sorted(HANDLERS_DIR.glob("*.py")):
        dead.extend(_dead_params(path, path.read_text()))
    assert not dead, "Dead parameters found (declared but never read):\n" + "\n".join(dead)
