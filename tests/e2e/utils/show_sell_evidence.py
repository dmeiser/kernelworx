from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

__all__ = ["bare_account_id", "redact_and_scan", "redact_zip"]

# Same-length placeholder preserves NDJSON byte offsets in Playwright traces.
REDACTION = "REDACTED" * 2


def bare_account_id(account_id: str) -> str:
    return account_id.removeprefix("ACCOUNT#")


def redact_zip(path: Path, needles: list[tuple[bytes, bytes]], password_bytes: list[bytes]) -> int:
    with zipfile.ZipFile(path) as reader:
        members = [(info, reader.read(info.filename)) for info in reader.infolist()]

    replacements = 0
    rewritten: list[tuple[Any, bytes]] = []
    for info, blob in members:
        for password in password_bytes:
            assert password not in blob, f"a password appears in {path.name}:{info.filename}"
        for needle, placeholder in needles:
            replacements += blob.count(needle)
            blob = blob.replace(needle, placeholder)
        rewritten.append((info, blob))

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as writer:
        for info, blob in rewritten:
            writer.writestr(info, blob)
    return replacements


def redact_and_scan(evidence_dir: Path, passwords: list[str], codes: list[str]) -> int:
    needles = [(code.encode("utf-8"), REDACTION.encode("utf-8")) for code in codes if code]
    password_bytes = [password.encode("utf-8") for password in passwords if password]
    redactions = 0

    for path in sorted(evidence_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix == ".zip":
            redactions += redact_zip(path, needles, password_bytes)
            continue
        blob = path.read_bytes()
        for password in password_bytes:
            assert password not in blob, f"a password appears in {path.name}"
        for needle, placeholder in needles:
            redactions += blob.count(needle)
            blob = blob.replace(needle, placeholder)
        path.write_bytes(blob)
    return redactions
