#!/usr/bin/env python3

from __future__ import annotations

import ast
import io
import os
import re
import subprocess
import sys
import tokenize
from collections.abc import Callable
from dataclasses import dataclass, field

COMMENT_ONLY_LABEL = "comment-only"
CLAIM_LINE = re.compile(r"^[ \t]*Claim:[ \t]*\S", re.IGNORECASE | re.MULTILINE)
HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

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
VTL_SUFFIXES = frozenset({".vtl"})
SOURCE_AWARE_SUFFIXES = PYTHON_SUFFIXES | VTL_SUFFIXES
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


def _is_blank_or_hash(text: str) -> bool:
    stripped = text.strip()
    return not stripped or stripped.startswith("#")


def _scan_vtl_step(line: str, pos: int, in_block: bool) -> tuple[bool, int, bool, bool]:
    if in_block:
        end = line.find("*#", pos)
        if end == -1:
            return False, len(line), True, True
        return False, end + 2, False, False
    hash_idx = line.find("##", pos)
    block_idx = line.find("#*", pos)
    if hash_idx != -1 and (block_idx == -1 or hash_idx < block_idx):
        return bool(line[pos:hash_idx].strip()), len(line), False, True
    if block_idx != -1:
        return bool(line[pos:block_idx].strip()), block_idx + 2, True, False
    return bool(line[pos:].strip()), len(line), False, True


def _scan_vtl_line(line: str, in_block: bool) -> tuple[bool, bool]:
    has_code = False
    pos = 0
    length = len(line)
    while pos < length:
        step_code, pos, in_block, done = _scan_vtl_step(line, pos, in_block)
        has_code = has_code or step_code
        if done:
            break
    return (not has_code), in_block


def _vtl_comment_only_lines(source: str) -> set[int]:
    comment_lines: set[int] = set()
    in_block = False
    for lineno, line in enumerate(source.split("\n"), start=1):
        is_comment, in_block = _scan_vtl_line(line, in_block)
        if is_comment:
            comment_lines.add(lineno)
    return comment_lines


def _generic_comment_line(suffix: str, stripped: str) -> bool:
    if suffix in JS_SUFFIXES:
        return stripped.startswith(("//", "/*", "*")) or stripped.endswith("*/")
    if suffix in MARKUP_SUFFIXES:
        return stripped.startswith("<!--") and stripped.endswith("-->")
    prefixes = LINE_COMMENT_PREFIXES.get(suffix)
    return stripped.startswith(prefixes) if prefixes is not None else False


def line_is_comment_or_prose(path: str, text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    suffix = _suffix(path)
    if suffix in PROSE_SUFFIXES:
        return True
    if suffix in PYTHON_SUFFIXES:
        return stripped.startswith("#") or _single_line_docstring(stripped)
    if suffix in VTL_SUFFIXES:
        is_comment, still_open = _scan_vtl_line(stripped, False)
        return is_comment and not still_open
    return _generic_comment_line(suffix, stripped)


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


_ByteSpan = tuple[int, int | None]


def _docstring_expr(node: ast.AST) -> ast.Expr | None:
    if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) or not node.body:
        return None
    first = node.body[0]
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
        and first.end_lineno is not None
        and first.end_col_offset is not None
    ):
        return first
    return None


def _record_docstring_span(spans: dict[int, list[_ByteSpan]], first: ast.Expr) -> None:
    assert first.end_lineno is not None
    if first.lineno == first.end_lineno:
        spans.setdefault(first.lineno, []).append((first.col_offset, first.end_col_offset))
        return
    spans.setdefault(first.lineno, []).append((first.col_offset, None))
    for middle in range(first.lineno + 1, first.end_lineno):
        spans.setdefault(middle, []).append((0, None))
    spans.setdefault(first.end_lineno, []).append((0, first.end_col_offset))


def _docstring_spans(source: str) -> dict[int, list[_ByteSpan]] | None:
    try:
        tree = ast.parse(source)
    except SyntaxError, ValueError:
        return None
    spans: dict[int, list[_ByteSpan]] = {}
    for node in ast.walk(tree):
        first = _docstring_expr(node)
        if first is not None:
            _record_docstring_span(spans, first)
    return spans


def _strip_byte_spans(text: str, spans: list[_ByteSpan]) -> str:
    raw = text.encode("utf-8")
    out = bytearray()
    pos = 0
    for start, end in sorted(spans):
        clamped_start = max(pos, min(start, len(raw)))
        clamped_end = len(raw) if end is None else max(clamped_start, min(end, len(raw)))
        out.extend(raw[pos:clamped_start])
        pos = clamped_end
    out.extend(raw[pos:])
    return out.decode("utf-8", errors="replace")


def _python_non_comment_with_spans(entries: list[tuple[int, str]], doc_spans: dict[int, list[_ByteSpan]]) -> int:
    count = 0
    for lineno, text in entries:
        line_spans = doc_spans.get(lineno)
        remainder = _strip_byte_spans(text, line_spans) if line_spans is not None else text
        if not _is_blank_or_hash(remainder):
            count += 1
    return count


def _python_non_comment_with_tracker(entries: list[tuple[int, str]]) -> int:
    tracker = _PyDocstringTracker()
    prev_lineno: int | None = None
    count = 0
    for lineno, text in entries:
        if prev_lineno is None or lineno != prev_lineno + 1:
            tracker = _PyDocstringTracker()
        prev_lineno = lineno
        if not tracker.is_docstring(text) and not _is_blank_or_hash(text):
            count += 1
    return count


def _python_non_comment_lines(entries: list[tuple[int, str]], source: str | None) -> int:
    doc_spans = _docstring_spans(source) if source is not None else None
    if doc_spans is not None:
        return _python_non_comment_with_spans(entries, doc_spans)
    return _python_non_comment_with_tracker(entries)


def _vtl_non_comment_lines(entries: list[tuple[int, str]], source: str | None) -> int:
    if source is not None:
        comment_lines = _vtl_comment_only_lines(source)
        return sum(1 for lineno, _ in entries if lineno not in comment_lines)

    in_block = False
    prev_lineno: int | None = None
    count = 0
    for lineno, text in entries:
        if prev_lineno is None or lineno != prev_lineno + 1:
            in_block = False
        prev_lineno = lineno
        is_comment, in_block = _scan_vtl_line(text, in_block)
        if not is_comment:
            count += 1
    return count


def _non_comment_lines(path: str, entries: list[tuple[int, str]], source: str | None) -> int:
    if not entries:
        return 0
    suffix = _suffix(path)
    if suffix in PYTHON_SUFFIXES:
        return _python_non_comment_lines(entries, source)
    if suffix in VTL_SUFFIXES:
        return _vtl_non_comment_lines(entries, source)
    return sum(1 for _, text in entries if not line_is_comment_or_prose(path, text))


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


_STRUCTURAL_DIFF_PREFIXES = (
    "rename from ",
    "rename to ",
    "copy from ",
    "copy to ",
    "old mode ",
    "new mode ",
    "Binary files ",
)


@dataclass
class _DiffCursor:
    current: _Section | None = None
    old_lineno: int = 0
    new_lineno: int = 0
    old_remaining: int = 0
    new_remaining: int = 0

    def reset_hunk(self) -> None:
        self.old_lineno = 0
        self.new_lineno = 0
        self.old_remaining = 0
        self.new_remaining = 0

    def in_hunk(self) -> bool:
        return self.current is not None and (self.old_remaining > 0 or self.new_remaining > 0)


def _apply_hunk_line(cursor: _DiffCursor, raw: str) -> None:
    assert cursor.current is not None
    if raw.startswith("+"):
        cursor.current.added.append((cursor.new_lineno, raw[1:]))
        cursor.new_lineno += 1
        cursor.new_remaining -= 1
    elif raw.startswith("-"):
        cursor.current.removed.append((cursor.old_lineno, raw[1:]))
        cursor.old_lineno += 1
        cursor.old_remaining -= 1
    elif raw.startswith(" "):
        cursor.old_lineno += 1
        cursor.new_lineno += 1
        cursor.old_remaining -= 1
        cursor.new_remaining -= 1


def _apply_hunk_header(cursor: _DiffCursor, raw: str) -> None:
    match = HUNK_HEADER.match(raw)
    if match is None:
        return
    cursor.old_lineno = int(match.group(1))
    cursor.old_remaining = int(match.group(2)) if match.group(2) is not None else 1
    cursor.new_lineno = int(match.group(3))
    cursor.new_remaining = int(match.group(4)) if match.group(4) is not None else 1


def _apply_header_line(cursor: _DiffCursor, raw: str) -> None:
    assert cursor.current is not None
    if raw.startswith("@@"):
        _apply_hunk_header(cursor, raw)
        return
    if raw.startswith(_STRUCTURAL_DIFF_PREFIXES):
        cursor.current.structural = True
        return
    if raw.startswith("+++ "):
        side = raw[4:]
        if side != "/dev/null":
            cursor.current.path = _strip_side(_unquote(side))
        return
    if raw.startswith("--- "):
        side = raw[4:]
        if cursor.current.path == "" and side != "/dev/null":
            cursor.current.path = _strip_side(_unquote(side))


def _parse_sections(diff_text: str) -> list[_Section]:
    sections: list[_Section] = []
    cursor = _DiffCursor()
    for raw in diff_text.split("\n"):
        if cursor.in_hunk():
            _apply_hunk_line(cursor, raw)
            continue
        if raw.startswith("diff --git "):
            cursor.current = _Section(path=_b_side(raw))
            sections.append(cursor.current)
            cursor.reset_hunk()
            continue
        if cursor.current is not None:
            _apply_header_line(cursor, raw)
    return sections


def _section_content_lines(
    section: _Section,
    base_file: Callable[[str], str | None] | None,
    head_file: Callable[[str], str | None] | None,
) -> int:
    needs_source = _suffix(section.path) in SOURCE_AWARE_SUFFIXES
    removed_source = base_file(section.path) if needs_source and section.removed and base_file is not None else None
    added_source = head_file(section.path) if needs_source and section.added and head_file is not None else None
    return _non_comment_lines(section.path, section.removed, removed_source) + _non_comment_lines(
        section.path, section.added, added_source
    )


def _first_non_comment_verdict(
    sections: list[_Section],
    base_file: Callable[[str], str | None] | None,
    head_file: Callable[[str], str | None] | None,
) -> Verdict | None:
    for section in sections:
        if section.structural:
            return Verdict(
                True,
                f"comment-only check: not comment-only — {section.path or '(renamed path)'} "
                "is a rename, mode change, or binary change.",
            )
        content_lines = _section_content_lines(section, base_file, head_file)
        if content_lines:
            return Verdict(
                True,
                f"comment-only check: not comment-only — {section.path} changes {content_lines} non-comment line(s).",
            )
    return None


def _rejection_message(sections: list[_Section], labels: list[str], body: str) -> str:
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
    return (
        "comment-only diff: every added and removed line in this pull request is a comment, "
        "a blank line, or docs prose.\n\n"
        f"{RULE}\n\n"
        f"Changed files (no code line survives stripping comments):\n{listed}\n\n"
        "To pass: " + "; and ".join(missing) + "."
    )


def assess(
    diff_text: str,
    *,
    labels: list[str],
    body: str,
    base_file: Callable[[str], str | None] | None = None,
    head_file: Callable[[str], str | None] | None = None,
) -> Verdict:
    sections = _parse_sections(diff_text)
    if not sections:
        return Verdict(True, "comment-only check: the diff touches no files; nothing to judge.")

    non_comment = _first_non_comment_verdict(sections, base_file, head_file)
    if non_comment is not None:
        return non_comment

    if COMMENT_ONLY_LABEL in labels and CLAIM_LINE.search(body):
        return Verdict(
            True,
            "comment-only check: comment-only diff, accepted — the `comment-only` label is "
            "present and the description states the wrong reader-facing claim being corrected.",
        )

    return Verdict(False, _rejection_message(sections, labels, body))


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def _decode_python_source(raw: bytes) -> str | None:
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
        return raw.decode(encoding)
    except SyntaxError, LookupError, UnicodeDecodeError:
        return None


def _git_file_at(rev: str, path: str) -> str | None:
    result = subprocess.run(["git", "show", f"{rev}:{path}"], check=False, capture_output=True)
    if result.returncode != 0:
        return None
    if _suffix(path) in PYTHON_SUFFIXES:
        return _decode_python_source(result.stdout)
    try:
        return result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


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
