from __future__ import annotations

import json
import re
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

__all__ = ["bare_account_id", "redact_and_scan", "redact_zip", "scan_zip"]

# Same-length placeholder preserves NDJSON byte offsets in Playwright traces.
REDACTION = "REDACTED" * 2
HEADER_REDACTION = b"REDACTED"

_SCREENCAST_FRAME_MEMBER = re.compile(
    r"(?:^|/)(?:page@[^/]+|(?:screencast|screenshots)/[^/]+)\.(?:jpe?g|png|webp)$",
    re.IGNORECASE,
)
_SCREENCAST_EVENT_TYPES = frozenset({"screencast-frame", "screenshot"})
_BINARY_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico", ".woff", ".woff2", ".ttf"})

_JSON_HEADER_NAME_VALUE = re.compile(
    rb'("name"\s*:\s*"(?:proxy-)?authorization"\s*,\s*"value"\s*:\s*")([^"]*)(")',
    re.IGNORECASE,
)
_JSON_HEADER_VALUE_NAME = re.compile(
    rb'("value"\s*:\s*")([^"]*)("\s*,\s*"name"\s*:\s*"(?:proxy-)?authorization")',
    re.IGNORECASE,
)
_JSON_HEADER_KV = re.compile(
    rb'("(?:proxy-)?authorization"\s*:\s*")([^"]*)(")',
    re.IGNORECASE,
)
_HTTP_HEADER_LINE = re.compile(
    rb'(?im)^((?:proxy-)?authorization\s*:\s*)([^\r\n]+)(?=\r?$)',
)
_ESCAPED_HTTP_HEADER = re.compile(
    rb'(?i)((?:\\r\\n|\\n|")((?:proxy-)?authorization\s*:\s*))([^\\"\r\n]+)',
)
_BEARER_TOKEN = re.compile(
    rb'(?i)\bbearer\s+([A-Za-z0-9._~+/=*-]+)',
)
_ALREADY_REDACTED = frozenset({b"", b"REDACTED", b"Bearer REDACTED", b"bearer REDACTED"})


def _pad_or_mask(target_len: int, base: bytes) -> bytes:
    if target_len >= len(base):
        return base + b" " * (target_len - len(base))
    return b"*" * target_len


def _is_redacted_token(token: bytes) -> bool:
    stripped = token.strip()
    if stripped in {b"", HEADER_REDACTION}:
        return True
    return stripped == b"*" * len(stripped)


def _is_redacted_header_value(raw: bytes) -> bool:
    stripped = raw.strip()
    if stripped in _ALREADY_REDACTED:
        return True
    if stripped.lower().startswith(b"bearer "):
        return _is_redacted_token(stripped[7:])
    return stripped == b"*" * len(stripped)


def _redact_header_value(raw: bytes) -> tuple[bytes, int]:
    if _is_redacted_header_value(raw):
        return raw, 0
    base = b"Bearer " + HEADER_REDACTION if raw.strip().lower().startswith(b"bearer ") else HEADER_REDACTION
    return _pad_or_mask(len(raw), base), 1


def _sanitize_headers(blob: bytes) -> tuple[bytes, int]:
    replacements = 0

    def _sub_pair(match: re.Match[bytes]) -> bytes:
        nonlocal replacements
        value, count = _redact_header_value(match.group(2))
        replacements += count
        return match.group(1) + value + match.group(3)

    def _sub_line(match: re.Match[bytes]) -> bytes:
        nonlocal replacements
        value, count = _redact_header_value(match.group(2))
        replacements += count
        return match.group(1) + value

    def _sub_escaped(match: re.Match[bytes]) -> bytes:
        nonlocal replacements
        value, count = _redact_header_value(match.group(3))
        replacements += count
        return match.group(1) + value

    def _sub_bearer(match: re.Match[bytes]) -> bytes:
        nonlocal replacements
        token = match.group(1)
        if _is_redacted_token(token):
            return match.group(0)
        replacements += 1
        prefix = match.group(0)[: len(match.group(0)) - len(token)]
        return prefix + _pad_or_mask(len(token), HEADER_REDACTION)

    blob = _JSON_HEADER_NAME_VALUE.sub(_sub_pair, blob)
    blob = _JSON_HEADER_VALUE_NAME.sub(_sub_pair, blob)
    blob = _JSON_HEADER_KV.sub(_sub_pair, blob)
    blob = _HTTP_HEADER_LINE.sub(_sub_line, blob)
    blob = _ESCAPED_HTTP_HEADER.sub(_sub_escaped, blob)
    blob = _BEARER_TOKEN.sub(_sub_bearer, blob)
    return blob, replacements


def _strip_screencast_events(blob: bytes) -> tuple[bytes, set[str], int]:
    removed_refs: set[str] = set()
    kept_lines: list[bytes] = []
    removed = 0
    for line in blob.splitlines(keepends=True):
        stripped = line.strip()
        if not stripped:
            kept_lines.append(line)
            continue
        try:
            event = json.loads(stripped)
        except (ValueError, UnicodeDecodeError):
            kept_lines.append(line)
            continue
        if isinstance(event, dict) and event.get("type") in _SCREENCAST_EVENT_TYPES:
            for field in ("sha1", "file"):
                ref = event.get(field)
                if isinstance(ref, str) and ref:
                    removed_refs.add(ref)
                    if not ref.startswith("resources/"):
                        removed_refs.add(f"resources/{ref}")
            removed += 1
            continue
        kept_lines.append(line)
    return b"".join(kept_lines), removed_refs, removed


def _is_binary_member(filename: str) -> bool:
    return Path(filename).suffix.lower() in _BINARY_SUFFIXES


def _find_unmasked_header(blob: bytes) -> str | None:
    for pattern, group_index, label in (
        (_JSON_HEADER_NAME_VALUE, 2, "authorization header"),
        (_JSON_HEADER_VALUE_NAME, 2, "authorization header"),
        (_JSON_HEADER_KV, 2, "authorization header"),
        (_HTTP_HEADER_LINE, 2, "authorization header"),
        (_ESCAPED_HTTP_HEADER, 3, "authorization header"),
    ):
        for match in pattern.finditer(blob):
            if not _is_redacted_header_value(match.group(group_index)):
                return label
    for match in _BEARER_TOKEN.finditer(blob):
        if not _is_redacted_token(match.group(1)):
            return "bearer token"
    return None


def scan_zip(path: Path, password_bytes: list[bytes], code_bytes: Sequence[bytes] = ()) -> None:
    with zipfile.ZipFile(path) as reader:
        for info in reader.infolist():
            if _SCREENCAST_FRAME_MEMBER.search(info.filename):
                raise AssertionError(f"a screencast frame appears in {path.name}:{info.filename}")
            blob = reader.read(info.filename)
            for password in password_bytes:
                assert password not in blob, f"a password appears in {path.name}:{info.filename}"
            if _is_binary_member(info.filename):
                for code in code_bytes:
                    assert code not in blob, f"a code appears in {path.name}:{info.filename}"
                continue
            if info.filename.endswith(".trace"):
                _, refs, removed = _strip_screencast_events(blob)
                if removed or refs:
                    raise AssertionError(f"a screencast-frame event appears in {path.name}:{info.filename}")
            finding = _find_unmasked_header(blob)
            if finding is not None:
                raise AssertionError(f"an unmasked {finding} appears in {path.name}:{info.filename}")


def bare_account_id(account_id: str) -> str:
    return account_id.removeprefix("ACCOUNT#")


def redact_zip(path: Path, needles: list[tuple[bytes, bytes]], password_bytes: list[bytes]) -> int:
    with zipfile.ZipFile(path) as reader:
        members = [(info, reader.read(info.filename)) for info in reader.infolist()]

    replacements = 0
    screencast_refs: set[str] = set()
    staged: list[tuple[Any, bytes]] = []
    for info, blob in members:
        for password in password_bytes:
            assert password not in blob, f"a password appears in {path.name}:{info.filename}"
        if info.filename.endswith(".trace"):
            blob, refs, removed = _strip_screencast_events(blob)
            screencast_refs.update(refs)
            replacements += removed
        if _is_binary_member(info.filename):
            for needle, _placeholder in needles:
                assert needle not in blob, f"a code appears in {path.name}:{info.filename}"
        else:
            blob, header_replacements = _sanitize_headers(blob)
            replacements += header_replacements
            for needle, placeholder in needles:
                replacements += blob.count(needle)
                blob = blob.replace(needle, placeholder)
        staged.append((info, blob))

    rewritten: list[tuple[Any, bytes]] = []
    for info, blob in staged:
        if info.filename in screencast_refs or _SCREENCAST_FRAME_MEMBER.search(info.filename):
            replacements += 1
            continue
        rewritten.append((info, blob))

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as writer:
        for info, blob in rewritten:
            writer.writestr(info, blob)
    scan_zip(path, password_bytes, [needle for needle, _placeholder in needles])
    return replacements


def redact_and_scan(evidence_dir: Path, passwords: list[str], codes: list[str]) -> int:
    needles = [(code.encode("utf-8"), REDACTION.encode("utf-8")) for code in codes if code]
    password_bytes = [password.encode("utf-8") for password in passwords if password]
    redactions = 0

    for path in sorted(evidence_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".zip":
            redactions += redact_zip(path, needles, password_bytes)
            continue
        blob = path.read_bytes()
        for password in password_bytes:
            assert password not in blob, f"a password appears in {path.name}"
        if _is_binary_member(path.name):
            for needle, _placeholder in needles:
                assert needle not in blob, f"a code appears in {path.name}"
        else:
            blob, header_replacements = _sanitize_headers(blob)
            redactions += header_replacements
            for needle, placeholder in needles:
                redactions += blob.count(needle)
                blob = blob.replace(needle, placeholder)
            finding = _find_unmasked_header(blob)
            if finding is not None:
                raise AssertionError(f"an unmasked {finding} appears in {path.name}")
        path.write_bytes(blob)
    return redactions
