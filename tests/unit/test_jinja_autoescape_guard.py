import ast
import re
from decimal import Decimal
from pathlib import Path

import pytest
from jinja2 import UndefinedError

from src.utils import jinja as jinja_utils

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
TEMPLATES_DIR = SRC_DIR / "templates"
JINJA_UTILS_PATH = SRC_DIR / "utils" / "jinja.py"
MARKUP_ALLOWLIST = frozenset({SRC_DIR / "utils" / "mui_icons.py"})
UNSAFE_TEMPLATE_RE = re.compile(r"\|\s*safe\b|\{%[-+]?\s*autoescape\b", re.IGNORECASE)
_JINJA_CONSTRUCTORS = frozenset({"Environment", "Template"})
_FORBIDDEN_JINJA_IMPORTS = frozenset({"Environment", "Template"})
_MARKUP_MODULES = frozenset({"markupsafe", "jinja2"})


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _is_autoescape_false(node: ast.Call) -> bool:
    return any(
        kw.arg == "autoescape" and isinstance(kw.value, ast.Constant) and kw.value.value is False
        for kw in node.keywords
    )


def _find_node_violations(node: ast.AST, path: Path) -> list[str]:
    violations: list[str] = []
    if isinstance(node, ast.Call):
        name = _call_name(node)
        if _is_autoescape_false(node):
            violations.append(f"{path} disables Jinja2 autoescape")
        if name == "Markup" and path not in MARKUP_ALLOWLIST:
            violations.append(f"{path} calls Markup() outside allowlist")
        if name in _JINJA_CONSTRUCTORS and path != JINJA_UTILS_PATH:
            violations.append(f"{path} constructs {name}() outside src/utils/jinja.py")
    elif isinstance(node, ast.ImportFrom):
        top_module = (node.module or "").split(".")[0]
        if top_module in _MARKUP_MODULES:
            if path not in MARKUP_ALLOWLIST and any(alias.name == "Markup" for alias in node.names):
                violations.append(f"{path} imports Markup outside allowlist")
            if top_module == "jinja2" and path != JINJA_UTILS_PATH:
                for alias in node.names:
                    if alias.name in _FORBIDDEN_JINJA_IMPORTS:
                        violations.append(f"{path} imports {alias.name} outside src/utils/jinja.py")
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "__html__":
        if path not in MARKUP_ALLOWLIST:
            violations.append(f"{path} defines __html__ outside allowlist")
    return violations


def find_jinja_violations(source: str, path: Path) -> list[str]:
    tree = ast.parse(source, filename=str(path))
    violations: list[str] = []
    for node in ast.walk(tree):
        violations.extend(_find_node_violations(node, path))
    return violations


def test_no_autoescape_false_or_unlisted_markup_in_src() -> None:
    py_files = sorted(SRC_DIR.rglob("*.py"))
    assert py_files
    for path in py_files:
        violations = find_jinja_violations(path.read_text(encoding="utf-8"), path)
        assert not violations, "\n".join(violations)


@pytest.mark.parametrize(
    ("source", "expected_fragment"),
    [
        ("from jinja2 import Environment\nEnvironment(autoescape=False)\n", "disables Jinja2 autoescape"),
        ("import jinja2\njinja2.Environment()\n", "constructs Environment()"),
        ("Template('{{ x }}')\n", "constructs Template()"),
        ("Markup('<b>hi</b>')\n", "calls Markup()"),
        ("markupsafe.Markup('<b>hi</b>')\n", "calls Markup()"),
        ("from markupsafe import Markup as M\n", "imports Markup"),
        ("from jinja2 import Markup\n", "imports Markup"),
        ("from jinja2 import Environment as Env\n", "imports Environment"),
        ("from jinja2.environment import Environment\n", "imports Environment"),
        ("from jinja2.environment import Template\n", "imports Template"),
        ("from markupsafe._speedups import Markup\n", "imports Markup"),
        ("from jinja2 import Template\n", "imports Template"),
        ("from jinja2 import Template as Tpl\n", "imports Template"),
        ("class SafeBox:\n    def __html__(self) -> str:\n        return '<x>'\n", "defines __html__"),
        ("class SafeBox:\n    async def __html__(self) -> str:\n        return '<x>'\n", "defines __html__"),
    ],
)
def test_ast_guard_catches_synthetic_violations(source: str, expected_fragment: str) -> None:
    fake_path = SRC_DIR / "handlers" / "synthetic.py"
    violations = find_jinja_violations(source, fake_path)
    assert any(expected_fragment in msg for msg in violations), violations


def test_templates_forbid_safe_filter_and_autoescape_false() -> None:
    assert TEMPLATES_DIR.is_dir()
    for path in sorted(TEMPLATES_DIR.rglob("*")):
        if path.is_file() and path.name != ".gitkeep":
            content = path.read_text(encoding="utf-8")
            assert not UNSAFE_TEMPLATE_RE.search(content), f"{path} contains unsafe template directive"


@pytest.mark.parametrize(
    "content",
    [
        "{{ value | safe }}",
        "{{ value|safe }}",
        "{% autoescape false %}{{ x }}{% endautoescape %}",
        "{%- autoescape true -%}{{ x }}{%- endautoescape -%}",
    ],
)
def test_template_regex_catches_unsafe_directives(content: str) -> None:
    assert UNSAFE_TEMPLATE_RE.search(content)


def test_environment_escapes_xss_and_registers_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    template = tmp_path / "sample.html"
    template.write_text(
        "<div data-cents='{{ cents | format_cents }}' data-dec='{{ cents | format_cents_decimal }}'>"
        "{{ user_text }}{{ icon('Add') }}"
        "</div>",
        encoding="utf-8",
    )
    env = jinja_utils.build_environment(tmp_path)
    assert env.auto_reload is True
    assert jinja_utils.build_environment().auto_reload is False
    rendered = env.get_template("sample.html").render(cents=3000, user_text="<script>alert(1)</script>")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert "<script>" not in rendered
    assert "data-cents='$30.00'" in rendered
    assert "data-dec='30.00'" in rendered
    assert "<svg " in rendered

    pos_decimal = env.get_template("sample.html").render(cents=Decimal("2500"), user_text="ok")
    assert "data-cents='$25.00'" in pos_decimal
    assert "data-dec='25.00'" in pos_decimal

    neg_decimal = env.get_template("sample.html").render(cents=Decimal("-105"), user_text="ok")
    assert "data-cents='-$1.05'" in neg_decimal
    assert "data-dec='-1.05'" in neg_decimal

    monkeypatch.setattr(jinja_utils, "_default_env", env)
    assert "&lt;b&gt;" in jinja_utils.render_template("sample.html", cents=0, user_text="<b>")

    missing_tpl = tmp_path / "missing.html"
    missing_tpl.write_text("{{ absent }}", encoding="utf-8")
    with pytest.raises(UndefinedError):
        jinja_utils.render_template("missing.html")
