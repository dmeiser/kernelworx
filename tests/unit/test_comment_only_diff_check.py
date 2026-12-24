from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check_comment_only_diff.py"

_spec = importlib.util.spec_from_file_location("check_comment_only_diff", SCRIPT)
assert _spec is not None and _spec.loader is not None
gate = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = gate  # the gate's @dataclass classes resolve annotations via sys.modules
_spec.loader.exec_module(gate)

RULE_FRAGMENT = "never explain what code does"

WHY_COMMENT = (
    "# Cognito rejects mixing legacy flow names with ALLOW_* names in one "
    "explicit_auth_flows list (UpdateUserPoolClient answers 'Auth flow name "
    "with prefix ALLOW cannot be used with legacy auth flow names'), so this "
    "list stays ALLOW_USER_AUTH."
)


def added(path: str, lines: list[str]) -> str:
    header = (
        f"diff --git a/{path} b/{path}\n"
        f"index 1111111..2222222 100644\n"
        f"--- a/{path}\n"
        f"+++ b/{path}\n"
        f"@@ -0,0 +1,{len(lines)} @@\n"
    )
    return header + "".join(f"+{line}\n" for line in lines)


def test_python_comment_line_is_not_content() -> None:
    assert gate.line_is_comment_or_prose("src/x.py", "    # return the list")


def test_python_code_line_with_trailing_comment_is_content() -> None:
    assert not gate.line_is_comment_or_prose("src/x.py", "    count += 1  # keeps the budget")


def test_js_line_comments_and_block_fragments_are_not_content() -> None:
    for line in ("// note", "/* note", " * note", " */"):
        assert gate.line_is_comment_or_prose("frontend/src/x.ts", line), line


def test_unknown_and_json_lines_are_content() -> None:
    assert not gate.line_is_comment_or_prose("data/config.json", '{"a": 1}')
    assert not gate.line_is_comment_or_prose("Makefile", "# notes kept conservative")


def test_vtl_double_hash_comments_are_comment_but_directives_are_code() -> None:
    assert gate.line_is_comment_or_prose("tofu/application/appsync/mapping-templates/x.vtl", "  ## explain the payload")
    for directive in ("#if($util.str.notEmpty($ctx.args.id))", "#set($item = {})", "#foreach($i in $list)", "#end"):
        assert not gate.line_is_comment_or_prose("tofu/application/appsync/mapping-templates/x.vtl", directive), (
            directive
        )

    comment_only = added("tofu/application/appsync/mapping-templates/x.vtl", ["## explain the payload"])
    verdict = gate.assess(comment_only, labels=[], body="explains payload")
    assert not verdict.ok
    assert RULE_FRAGMENT in verdict.message

    with_directive = added(
        "tofu/application/appsync/mapping-templates/x.vtl",
        ["## explain the payload", "#set($item = {})"],
    )
    assert gate.assess(with_directive, labels=[], body="wires payload").ok


def test_python_single_and_multiline_docstring_diffs_are_comment_only() -> None:
    assert gate.line_is_comment_or_prose("src/x.py", '    """Refuse the Campaign delete."""')
    assert gate.line_is_comment_or_prose("src/x.py", "    '''Refuse the Campaign delete.'''")

    single = added("src/handlers/campaign_operations.py", ['    """Refuse the Campaign delete."""'])
    assert not gate.assess(single, labels=[], body="adds docstring").ok

    multiline = added(
        "src/handlers/campaign_operations.py",
        [
            '    """Return verified memberships for this Campaign.',
            "",
            "    Re-reads candidates strongly so index lag never hides ACTIVE rows.",
            '    """',
        ],
    )
    assert not gate.assess(multiline, labels=[], body="adds docstring").ok

    replacement = (
        "diff --git a/src/x.py b/src/x.py\n"
        "--- a/src/x.py\n"
        "+++ b/src/x.py\n"
        "@@ -2,4 +2,3 @@\n"
        '-    """Old summary line.\n'
        "-\n"
        "-    Old detail.\n"
        '-    """\n'
        "+    '''New summary line.'''\n"
    )
    assert not gate.assess(replacement, labels=[], body="rewrites docstring").ok


def test_python_non_docstring_strings_and_code_lines_are_not_docstrings() -> None:
    assert not gate.line_is_comment_or_prose("src/x.py", '    label = """assigned string"""')
    assert not gate.line_is_comment_or_prose("src/x.py", '    """prefix""" + suffix')
    assert not gate.line_is_comment_or_prose("src/x.py", '    label = "plain string"')

    assigned_multiline = added(
        "src/x.py",
        ['    label = """first', "    second", '    """'],
    )
    assert gate.assess(assigned_multiline, labels=[], body="sets a string constant").ok

    code_plus_docstring = added("src/x.py", ['    """Docstring."""', "    value = 1"])
    assert gate.assess(code_plus_docstring, labels=[], body="adds value").ok


def test_markdown_lines_are_docs_prose() -> None:
    assert gate.line_is_comment_or_prose("docs/readme.md", "the flag is named --dry-run")


def test_restatement_only_diff_is_rejected_and_quotes_the_rule() -> None:
    diff = added("src/items.py", ["    # return the list"])
    verdict = gate.assess(diff, labels=[], body="adds a helpful comment")
    assert not verdict.ok
    assert RULE_FRAGMENT in verdict.message
    assert "delete the comment" in verdict.message
    assert "src/items.py" in verdict.message


def test_why_comment_only_diff_needs_label_and_claim_and_says_so() -> None:
    diff = added("src/x.py", [f"    {WHY_COMMENT}"])
    unlabelled = gate.assess(diff, labels=[], body="documents a constraint")
    assert not unlabelled.ok
    assert "comment-only" in unlabelled.message
    assert "Claim:" in unlabelled.message

    no_claim = gate.assess(diff, labels=["comment-only"], body="documents a constraint")
    assert not no_claim.ok
    assert "Claim:" in no_claim.message

    justified = gate.assess(
        diff,
        labels=["comment-only"],
        body=(
            "documents a constraint\n\n"
            "Claim: the runbook said any auth flow name works; Cognito rejects mixing "
            "legacy names with ALLOW_* names."
        ),
    )
    assert justified.ok
    assert "accepted" in justified.message


def test_missing_requirements_are_joined_with_and_never_or() -> None:
    diff = added("src/items.py", ["    # return the list"])
    verdict = gate.assess(diff, labels=[], body="")
    assert not verdict.ok
    assert "To pass: " in verdict.message
    assert "; and " in verdict.message, "both requirements are missing, so they must be joined with 'and'"
    assert "; or " not in verdict.message, "'or' tells the author either requirement alone passes"


def test_why_comment_with_a_code_line_passes_without_the_label() -> None:
    diff = added("src/x.py", [f"    {WHY_COMMENT}", '    explicit_auth_flows = ["ALLOW_USER_AUTH"]'])
    verdict = gate.assess(diff, labels=[], body="wires the flow")
    assert verdict.ok


def test_markdown_only_diff_is_comment_only() -> None:
    diff = added("docs/runbook.md", ["the flag is named --dry-run, not --dry run"])
    verdict = gate.assess(diff, labels=[], body="docs fix")
    assert not verdict.ok


def test_yaml_comment_only_diff_is_comment_only() -> None:
    diff = added(".github/workflows/x.yml", ["# this runs nightly"])
    verdict = gate.assess(diff, labels=[], body="explains the schedule")
    assert not verdict.ok


def test_rename_mode_and_binary_sections_are_not_comment_only() -> None:
    rename = "diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\nrename to new.py\n"
    assert gate.assess(rename, labels=[], body="rename").ok

    binary = "diff --git a/x.png b/x.png\nBinary files a/x.png and b/x.png differ\n"
    assert gate.assess(binary, labels=[], body="favicon").ok


def test_empty_diff_has_nothing_to_judge() -> None:
    assert gate.assess("", labels=[], body="").ok


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=gate-test", "-c", "user.email=gate-test@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@pytest.fixture
def scratch_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "items.py").write_text("def items() -> list[int]:\n    return []\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    return repo, _git(repo, "rev-parse", "HEAD")


def _run(repo: Path, base: str, head: str, *, labels: str = "", body: str = "") -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PR_BASE_SHA": base,
        "PR_HEAD_SHA": head,
        "PR_LABELS": labels,
        "PR_BODY": body,
    }
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )


def _commit_comment(repo: Path, message: str) -> str:
    (repo / "items.py").write_text(
        "def items() -> list[int]:\n    # return the list\n    return []\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def test_script_rejects_a_restatement_comment_pr_and_quotes_the_rule(scratch_repo: tuple[Path, str]) -> None:
    repo, base = scratch_repo
    head = _commit_comment(repo, "add a clarifying comment")
    result = _run(repo, base, head, body="clarifies the function")
    assert result.returncode == 1
    assert RULE_FRAGMENT in result.stdout
    assert "delete the comment" in result.stdout
    assert "::error::" in result.stderr


def test_script_accepts_a_justified_why_comment_pr(scratch_repo: tuple[Path, str]) -> None:
    repo, base = scratch_repo
    (repo / "items.py").write_text(
        "def items() -> list[int]:\n"
        "    # the empty list, not None: callers sum() the result, and the 2026-09 crash "
        "run 43759285075 was a None flowing into sum().\n"
        "    return []\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "record the constraint")
    head = _git(repo, "rev-parse", "HEAD")
    result = _run(
        repo,
        base,
        head,
        labels="no-release,comment-only",
        body="Claim: the crash note said the list could be None; it must stay an empty list.",
    )
    assert result.returncode == 0
    assert "accepted" in result.stdout


def test_script_accepts_a_code_pr_without_the_label(scratch_repo: tuple[Path, str]) -> None:
    repo, base = scratch_repo
    (repo / "items.py").write_text("def items() -> list[int]:\n    return [1]\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "ship a one")
    head = _git(repo, "rev-parse", "HEAD")
    result = _run(repo, base, head)
    assert result.returncode == 0
    assert "not comment-only" in result.stdout


def test_script_rejection_names_both_requirements_with_and(scratch_repo: tuple[Path, str]) -> None:
    repo, base = scratch_repo
    head = _commit_comment(repo, "add a clarifying comment")
    result = _run(repo, base, head, labels="", body="")
    assert result.returncode == 1
    assert "; and " in result.stdout
    assert "; or " not in result.stdout


def test_script_rejects_python_docstring_only_pr(scratch_repo: tuple[Path, str]) -> None:
    repo, base = scratch_repo
    (repo / "items.py").write_text(
        "def items() -> list[int]:\n"
        '    """Return the items currently held for this caller.\n'
        "\n"
        "    An empty list is returned when nothing is held.\n"
        '    """\n'
        "    return []\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "add function docstring")
    head = _git(repo, "rev-parse", "HEAD")
    result = _run(repo, base, head, body="documents the return value")
    assert result.returncode == 1, result.stdout
    assert RULE_FRAGMENT in result.stdout


def test_script_rejects_interior_edit_of_multiline_docstring(scratch_repo: tuple[Path, str]) -> None:
    repo, _ = scratch_repo
    (repo / "items.py").write_text(
        "def items() -> list[int]:\n"
        '    """Return the items currently held for this caller.\n'
        "\n"
        "    Original interior prose about an empty list.\n"
        '    """\n'
        "    return []\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "seed docstring")
    base = _git(repo, "rev-parse", "HEAD")

    (repo / "items.py").write_text(
        "def items() -> list[int]:\n"
        '    """Return the items currently held for this caller.\n'
        "\n"
        "    Rewritten interior prose about an empty list.\n"
        '    """\n'
        "    return []\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "rewrite docstring interior")
    head = _git(repo, "rev-parse", "HEAD")
    result = _run(repo, base, head, body="clarifies prose")
    assert result.returncode == 1, result.stdout


def test_script_rejects_vtl_comment_only_pr_and_accepts_directive_change(scratch_repo: tuple[Path, str]) -> None:
    repo, base = scratch_repo
    (repo / "request.vtl").write_text("#set($x = 1)\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "add vtl template")
    vtl_base = _git(repo, "rev-parse", "HEAD")

    (repo / "request.vtl").write_text("## compute the value\n#set($x = 1)\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "comment only vtl")
    head = _git(repo, "rev-parse", "HEAD")
    comment_only = _run(repo, vtl_base, head, body="adds vtl note")
    assert comment_only.returncode == 1, comment_only.stdout
    assert base != vtl_base

    (repo / "request.vtl").write_text("## compute the value\n#set($x = 2)\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "change vtl directive")
    directive_head = _git(repo, "rev-parse", "HEAD")
    with_code = _run(repo, head, directive_head, body="changes value")
    assert with_code.returncode == 0, with_code.stdout
    assert "not comment-only" in with_code.stdout


def test_script_accepts_non_docstring_string_literal_change(scratch_repo: tuple[Path, str]) -> None:
    repo, _ = scratch_repo
    (repo / "items.py").write_text(
        'TEXT = """first line\nold assigned line\n"""\n',
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "seed string constant")
    base = _git(repo, "rev-parse", "HEAD")

    (repo / "items.py").write_text(
        'TEXT = """first line\nnew assigned line\n"""\n',
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "change assigned string literal")
    head = _git(repo, "rev-parse", "HEAD")
    result = _run(repo, base, head, body="changes message text")
    assert result.returncode == 0, result.stdout
    assert "not comment-only" in result.stdout


def test_script_exits_two_without_pr_shas(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=tmp_path,
        env={k: v for k, v in os.environ.items() if k not in {"PR_BASE_SHA", "PR_HEAD_SHA"}},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2


def test_python_code_sharing_line_with_docstring_is_content() -> None:
    base = 'def f(): """doc"""; return 1\n'
    head = 'def f(): """doc"""; return 2\n'
    diff = (
        "diff --git a/src/x.py b/src/x.py\n"
        "--- a/src/x.py\n"
        "+++ b/src/x.py\n"
        "@@ -1 +1 @@\n"
        '-def f(): """doc"""; return 1\n'
        '+def f(): """doc"""; return 2\n'
    )
    verdict = gate.assess(
        diff,
        labels=[],
        body="updates return value",
        base_file=lambda _p: base,
        head_file=lambda _p: head,
    )
    assert verdict.ok

    utf8_base = 'def f(): """café"""; return 1\n'
    utf8_head = 'def f(): """café"""; return 2\n'
    utf8_diff = (
        "diff --git a/src/x.py b/src/x.py\n"
        "--- a/src/x.py\n"
        "+++ b/src/x.py\n"
        "@@ -1 +1 @@\n"
        '-def f(): """café"""; return 1\n'
        '+def f(): """café"""; return 2\n'
    )
    assert gate.assess(
        utf8_diff,
        labels=[],
        body="updates return value",
        base_file=lambda _p: utf8_base,
        head_file=lambda _p: utf8_head,
    ).ok


def test_ast_path_does_not_treat_triple_quoted_interior_string_as_docstring() -> None:
    base = "TEMPLATE = '''\n\"\"\"old\"\"\"\n'''\n"
    head = "TEMPLATE = '''\n\"\"\"new\"\"\"\n'''\n"
    diff = 'diff --git a/src/x.py b/src/x.py\n--- a/src/x.py\n+++ b/src/x.py\n@@ -2 +2 @@\n-"""old"""\n+"""new"""\n'
    verdict = gate.assess(
        diff,
        labels=[],
        body="changes template",
        base_file=lambda _p: base,
        head_file=lambda _p: head,
    )
    assert verdict.ok


def test_docstring_tracker_resets_across_disconnected_hunks_and_syntax_error() -> None:
    diff = (
        "diff --git a/src/x.py b/src/x.py\n"
        "--- a/src/x.py\n"
        "+++ b/src/x.py\n"
        "@@ -1,0 +1,1 @@\n"
        '+"""open docstring\n'
        "@@ -10,0 +11,1 @@\n"
        "+x = 1\n"
    )
    assert gate.assess(diff, labels=[], body="adds code").ok

    # SyntaxError in source must fall back to the tracker instead of disabling multiline detection.
    broken_head = 'def f(:\n    """Line one.\n\n    Line two.\n    """\n'
    broken_diff = (
        "diff --git a/src/x.py b/src/x.py\n"
        "--- a/src/x.py\n"
        "+++ b/src/x.py\n"
        "@@ -1,0 +2,4 @@\n"
        '+    """Line one.\n'
        "+\n"
        "+    Line two.\n"
        '+    """\n'
    )
    assert not gate.assess(broken_diff, labels=[], body="adds docstring", head_file=lambda _p: broken_head).ok


def test_diff_parser_ignores_in_hunk_dashes_and_non_lf_separators() -> None:
    base = '"""header\n-- note\n"""\nx = 1\n'
    head = '"""header\n"""\n'
    diff = (
        "diff --git a/src/x.py b/src/x.py\n"
        "--- a/src/x.py\n"
        "+++ b/src/x.py\n"
        "@@ -2,3 +2,1 @@\n"
        "--- note\n"
        '-"""\n'
        "-x = 1\n"
        '+"""\n'
    )
    assert gate.assess(diff, labels=[], body="removes code", base_file=lambda _p: base, head_file=lambda _p: head).ok

    # Form feed inside a docstring line must not split diff lines and shift line numbers.
    ff_base = '"""a\x0c- b\n"""\n'
    ff_head = '"""a\x0c- c\n"""\n'
    ff_diff = (
        'diff --git a/src/x.py b/src/x.py\n--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1 @@\n-"""a\x0c- b\n+"""a\x0c- c\n'
    )
    assert not gate.assess(
        ff_diff, labels=[], body="edits docstring", base_file=lambda _p: ff_base, head_file=lambda _p: ff_head
    ).ok


def test_assess_only_fetches_sources_for_changed_sides_of_python_and_vtl() -> None:
    calls: list[tuple[str, str]] = []
    diff = (
        added("docs/readme.md", ["updated docs"])
        + added("src/app.js", ["// note"])
        + added("src/mod.py", ["# note"])
        + added("src/query.vtl", ["## note"])
    )
    gate.assess(
        diff,
        labels=[],
        body="comments",
        base_file=lambda path: calls.append(("base", path)) or "",
        head_file=lambda path: calls.append(("head", path)) or "",
    )
    assert calls == [("head", "src/mod.py"), ("head", "src/query.vtl")]


def test_script_handles_latin1_python_file_with_pep263_header(scratch_repo: tuple[Path, str]) -> None:
    repo, _ = scratch_repo
    base_bytes = b"# -*- coding: latin-1 -*-\nLABEL = 'caf\xe9'\ndef f():\n    '''old'''\n    return LABEL\n"
    head_bytes = b"# -*- coding: latin-1 -*-\nLABEL = 'caf\xe9'\ndef f():\n    '''new'''\n    return LABEL\n"
    (repo / "latin1.py").write_bytes(base_bytes)
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "seed latin1 file")
    base = _git(repo, "rev-parse", "HEAD")

    (repo / "latin1.py").write_bytes(head_bytes)
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "edit ascii docstring in latin1 file")
    head = _git(repo, "rev-parse", "HEAD")

    result = _run(repo, base, head, body="edits docstring")
    assert result.returncode == 1, result.stderr + result.stdout
    assert RULE_FRAGMENT in result.stdout


def test_vtl_block_comments_are_comment_only_without_affecting_directives() -> None:
    assert gate.line_is_comment_or_prose("x.vtl", "#* Explain payload *#")
    assert gate.line_is_comment_or_prose("x.vtl", "#** Doc comment *#")
    assert gate.line_is_comment_or_prose("x.vtl", "##* line comment")
    assert not gate.line_is_comment_or_prose("x.vtl", "#* Explain *# #set($x = 1)")

    single_block = added("x.vtl", ["#* Explain payload *#"])
    assert not gate.assess(single_block, labels=[], body="adds block comment").ok

    # Interior edit of a multi-line block comment using full file context.
    base = "#*\nold line\n*#\n#set($x = 1)\n"
    head = "#*\nnew line\n*#\n#set($x = 1)\n"
    interior_diff = "diff --git a/x.vtl b/x.vtl\n--- a/x.vtl\n+++ b/x.vtl\n@@ -2 +2 @@\n-old line\n+new line\n"
    assert not gate.assess(
        interior_diff, labels=[], body="edits block comment", base_file=lambda _p: base, head_file=lambda _p: head
    ).ok

    # Disconnected hunk after an unclosed #* must not inherit in_block state.
    disconnected = (
        "diff --git a/x.vtl b/x.vtl\n--- a/x.vtl\n+++ b/x.vtl\n@@ -1,0 +1,1 @@\n+#*\n@@ -10,0 +11,1 @@\n+#set($x = 1)\n"
    )
    assert gate.assess(disconnected, labels=[], body="adds directive").ok

    # Line comment containing #* must not open a block comment.
    line_comment_source = "## not a block #* comment\n#set($x = 1)\n"
    directive_diff = "diff --git a/x.vtl b/x.vtl\n--- a/x.vtl\n+++ b/x.vtl\n@@ -2 +2 @@\n-#set($x = 0)\n+#set($x = 1)\n"
    assert gate.assess(
        directive_diff,
        labels=[],
        body="updates directive",
        base_file=lambda _p: "## not a block #* comment\n#set($x = 0)\n",
        head_file=lambda _p: line_comment_source,
    ).ok
