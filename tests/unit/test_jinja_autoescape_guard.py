import ast
import re
from pathlib import Path

import pytest
from jinja2 import UndefinedError

from src.utils import jinja as jinja_utils

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
TEMPLATES_DIR = SRC_DIR / "templates"
MARKUP_ALLOWLIST = frozenset({SRC_DIR / "utils" / "mui_icons.py"})
UNSAFE_TEMPLATE_RE = re.compile(r"\|\s*safe\b|\{%\s*autoescape\s+false\s*%\}", re.IGNORECASE)


def _is_markup_call(node: ast.Call) -> bool:
    if isinstance(node.func, ast.Name):
        return node.func.id == "Markup"
    return isinstance(node.func, ast.Attribute) and node.func.attr == "Markup"


def _is_autoescape_false(node: ast.Call) -> bool:
    return any(
        kw.arg == "autoescape" and isinstance(kw.value, ast.Constant) and kw.value.value is False
        for kw in node.keywords
    )


def test_no_autoescape_false_or_unlisted_markup_in_src() -> None:
    py_files = sorted(SRC_DIR.rglob("*.py"))
    assert py_files
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            assert not _is_autoescape_false(node), f"{path} disables Jinja2 autoescape"
            if _is_markup_call(node):
                assert path in MARKUP_ALLOWLIST, f"{path} calls Markup() outside allowlist"


def test_templates_forbid_safe_filter_and_autoescape_false() -> None:
    assert TEMPLATES_DIR.is_dir()
    for path in sorted(TEMPLATES_DIR.rglob("*")):
        if path.is_file() and path.name != ".gitkeep":
            content = path.read_text(encoding="utf-8")
            assert not UNSAFE_TEMPLATE_RE.search(content), f"{path} contains unsafe template directive"


def test_environment_escapes_xss_and_registers_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    template = tmp_path / "sample.html"
    template.write_text(
        "<div data-cents='{{ cents | format_cents }}' data-dec='{{ cents | format_cents_decimal }}'>"
        "{{ user_text }}{{ icon('Add') }}"
        "</div>",
        encoding="utf-8",
    )
    env = jinja_utils.build_environment(tmp_path)
    rendered = env.get_template("sample.html").render(cents=3000, user_text="<script>alert(1)</script>")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert "<script>" not in rendered
    assert "data-cents='$30.00'" in rendered
    assert "data-dec='30.00'" in rendered
    assert "<svg " in rendered

    monkeypatch.setattr(jinja_utils, "_default_env", env)
    assert "&lt;b&gt;" in jinja_utils.render_template("sample.html", cents=0, user_text="<b>")

    missing_tpl = tmp_path / "missing.html"
    missing_tpl.write_text("{{ absent }}", encoding="utf-8")
    with pytest.raises(UndefinedError):
        jinja_utils.render_template("missing.html")
