#!/usr/bin/env python3

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field

COMMENT_ONLY_LABEL = "comment-only"
CLAIM_LINE = re.compile(r"^[ \t]*Claim:[ \t]*\S", re.IGNORECASE | re.MULTILINE)
HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")

LINE_COMMENT_PREFIXES: dict[str, tuple[str, ...]] = {
    ".bash": ("#",),
    ".graphql": ("#",),
    ".py": ("#",),
    ".pyi": ("#",),
    ".sh": ("#",),
    ".tf": ("#",),
    ".tfvars": ("#",),
    ".toml": ("#",),
    ".vtl": ("##",),
    ".yml": ("#",),
    ".yaml": ("#",),
}
PYTHON_SUFFIXES = frozenset({".py", ".pyi"})
TRIPLE_QUOTES = ('"""', "'''")
JS_SUFFIXES = frozenset({".cjs", ".js", ".jsx", ".mjs", ".ts", ".tsx"})
MARKUP_SUFFIXES = frozenset({".htm", ".html", ".vue", ".xml"})
PROSE_SUFFIXES = frozenset({".markdown", ".md", ".rst", ".txt"})

RULE = """\
The rule (ADR-0001, docs/adr/0001-minimal-comments-why-only.md):
    Comments, docstrings, and JSDoc must never explain what code does. Keep a
    comment only for genuinely weird constraints, bug workarounds, or ticket
    exceptions.

The test to apply: delete the comment. Does the next reader now do something
wrong? No -> delete it. Yes -> keep it, and make it say what goes wrong."""


def _suffix(path: str) -> str:
    name = path.rsplit("/", 1)[-1].lower()
    return "" if "." not in name else name[name.rindex(".") :]


def _single_line_docstring(stripped: str) -> bool:
    for delim in TRIPLE_QUOTES:
        if stripped.startswith(delim):
            end = stripped.find(delim, len(delim))
            if end == -1:
                return False
            rest = stripped[end + len(delim) :].strip()
            return rest == "" or rest.startswith("#")
    return False


def line_is_comment_or_prose(path: str, text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    suffix = _suffix(path)
    if suffix in PROSE_SUFFIXES:
        return True
    if suffix in PYTHON_SUFFIXES:
        return stripped.startswith("#") or _single_line_docstring(stripped)
    if suffix in JS_SUFFIXES:
        return stripped.startswith(("//", "/*", "*")) or stripped.endswith("*/")
    if suffix in MARKUP_SUFFIXES:
        return stripped.startswith("<!--") and stripped.endswith("-->")
    prefixes = LINE_COMMENT_PREFIXES.get(suffix)
    if prefixes is not None:
        return stripped.startswith(prefixes)
    return False


class _PyDocstringTracker:
    def __init__(self) -> None:
        self._delim: str | None = None

    def is_docstring(self, text: str) -> bool:
        stripped = text.strip()
        if self._delim is not None:
            end = stripped.rfind(self._delim)
            if end == -1:
                return True
            rest = stripped[end + len(self._delim) :].strip()
            self._delim = None
            return rest == "" or rest.startswith("#")
        for delim in TRIPLE_QUOTES:
            if stripped.startswith(delim):
                end = stripped.find(delim, len(delim))
                if end == -1:
                    self._delim = delim
                    return True
                rest = stripped[end + len(delim) :].strip()
                return rest == "" or rest.startswith("#")
        return False


def _docstring_lines(source: str) -> set[int]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    lines: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.body:
            continue
        first = node.body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
            and first.end_lineno is not None
        ):
            lines.update(range(first.lineno, first.end_lineno + 1))
    return lines


def _non_comment_lines(path: str, entries: list[tuple[int, str]], source: str | None) -> int:
    is_python = _suffix(path) in PYTHON_SUFFIXES
    doc_lines = _docstring_lines(source) if is_python and source is not None else None
    tracker = _PyDocstringTracker() if is_python and doc_lines is None else None
    count = 0
    for lineno, text in entries:
        if doc_lines is not None:
            in_doc = lineno in doc_lines
        elif tracker is not None:
            in_doc = tracker.is_docstring(text)
        else:
            in_doc = False
        if not in_doc and not line_is_comment_or_prose(path, text):
            count += 1
    return count


@dataclass
class _Section:
    path: str = ""
    structural: bool = False
    removed: list[tuple[int, str]] = field(default_factory=list)
    added: list[tuple[int, str]] = field(default_factory=list)


@dataclass
class Verdict:
    ok: bool
    message: str


def _unquote(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] == '"':
        inner = token[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return token


def _strip_side(path: str) -> str:
    return path[2:] if path[:2] in ("a/", "b/") else path


def _b_side(diff_header: str) -> str:
    rest = diff_header[len("diff --git ") :]
    marker = rest.find(" b/")
    return rest[marker + 3 :] if marker != -1 else ""


def assess(
    diff_text: str,
    *,
    labels: list[str],
    body: str,
    base_file: Callable[[str], str | None] | None = None,
    head_file: Callable[[str], str | None] | None = None,
) -> Verdict:
    sections: list[_Section] = []
    current: _Section | None = None
    old_lineno = 0
    new_lineno = 0
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            current = _Section(path=_b_side(raw))
            sections.append(current)
            old_lineno = 0
            new_lineno = 0
            continue
        if current is None:
            continue
        if raw.startswith("@@"):
            match = HUNK_HEADER.match(raw)
            if match is not None:
                old_lineno, new_lineno = int(match.group(1)), int(match.group(2))
            continue
        if raw.startswith(
            (
                "rename from ",
                "rename to ",
                "copy from ",
                "copy to ",
                "old mode ",
                "new mode ",
                "Binary files ",
            )
        ):
            current.structural = True
            continue
        if raw.startswith("+++ "):
            side = raw[4:]
            if side != "/dev/null":
                current.path = _strip_side(_unquote(side))
            continue
        if raw.startswith("--- "):
            side = raw[4:]
            if current.path == "" and side != "/dev/null":
                current.path = _strip_side(_unquote(side))
            continue
        if raw.startswith("+"):
            current.added.append((new_lineno, raw[1:]))
            new_lineno += 1
        elif raw.startswith("-"):
            current.removed.append((old_lineno, raw[1:]))
            old_lineno += 1
        elif raw.startswith(" "):
            old_lineno += 1
            new_lineno += 1

    if not sections:
        return Verdict(True, "comment-only check: the diff touches no files; nothing to judge.")

    for section in sections:
        if section.structural:
            return Verdict(
                True,
                f"comment-only check: not comment-only — {section.path or '(renamed path)'} "
                "is a rename, mode change, or binary change.",
            )
        content_lines = _non_comment_lines(
            section.path, section.removed, base_file(section.path) if base_file is not None else None
        ) + _non_comment_lines(
            section.path, section.added, head_file(section.path) if head_file is not None else None
        )
        if content_lines:
            return Verdict(
                True,
                f"comment-only check: not comment-only — {section.path} changes "
                f"{content_lines} non-comment line(s).",
            )

    if COMMENT_ONLY_LABEL in labels and CLAIM_LINE.search(body):
        return Verdict(
            True,
            "comment-only check: comment-only diff, accepted — the `comment-only` label is "
            "present and the description states the wrong reader-facing claim being corrected.",
        )

    listed = "\n".join(
        f"    {section.path or '(unknown path)'}  {len(section.removed) + len(section.added)} changed line(s)"
        for section in sections
    )
    missing = []
    if COMMENT_ONLY_LABEL not in labels:
        missing.append(f"add the `{COMMENT_ONLY_LABEL}` label")
    if not CLAIM_LINE.search(body):
        missing.append(
            "add a description line starting with `Claim:` naming the wrong reader-facing claim corrected here"
        )
    return Verdict(
        False,
        "comment-only diff: every added and removed line in this pull request is a comment, "
        "a blank line, or docs prose.\n\n"
        f"{RULE}\n\n"
        f"Changed files (no code line survives stripping comments):\n{listed}\n\n"
        "To pass: " + "; and ".join(missing) + ".",
    )


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def _git_file_at(rev: str, path: str) -> str | None:
    result = subprocess.run(["git", "show", f"{rev}:{path}"], check=False, capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else None


def main() -> int:
    base = os.environ.get("PR_BASE_SHA", "").strip()
    head = os.environ.get("PR_HEAD_SHA", "").strip()
    if not base or not head:
        print("comment-only check: PR_BASE_SHA and PR_HEAD_SHA must name the pull request commits.", file=sys.stderr)
        return 2
    try:
        merge_base = _git("merge-base", base, head).strip()
        diff_text = _git("diff", "-U0", merge_base, head)
    except subprocess.CalledProcessError as failure:
        detail = (failure.stderr or "").strip()
        print(
            f"comment-only check: git {failure.cmd[1] if len(failure.cmd) > 1 else ''} failed: {detail}",
            file=sys.stderr,
        )
        return 2

    labels = [item.strip() for item in os.environ.get("PR_LABELS", "").split(",") if item.strip()]
    verdict = assess(
        diff_text,
        labels=labels,
        body=os.environ.get("PR_BODY", ""),
        base_file=lambda path: _git_file_at(merge_base, path),
        head_file=lambda path: _git_file_at(head, path),
    )
    if verdict.ok:
        print(verdict.message)
        return 0
    print(verdict.message)
    print(
        "::error::comment-only diff rejected. See ADR-0001 (docs/adr/0001-minimal-comments-why-only.md) and the message above.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
