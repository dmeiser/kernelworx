"""The authorized error-detail allowlist is mirrored in three places.

`src/utils/handlers.py` is the source of truth; the AppSync JS resolver helper
and the frontend subcode table must agree with it, or an authorized subcode is
silently dropped (and an oversized write is misclassified as a stale CONFLICT).
"""

import re
from pathlib import Path
from typing import Dict, FrozenSet, Set, Tuple

from src.utils.handlers import _AUTHORIZED_ERROR_DETAILS

REPO_ROOT = Path(__file__).resolve().parents[2]
JS_HELPER = REPO_ROOT / "tofu/application/appsync/js-resolvers/lib/error_details.js"
FRONTEND_API_UTILS = REPO_ROOT / "frontend/src/lib/api-utils.ts"

JsTable = Dict[Tuple[str, str], FrozenSet[str]]
TsPairs = Dict[str, FrozenSet[str]]


def _quoted_strings(block: str) -> FrozenSet[str]:
    return frozenset(re.findall(r"'([^']+)'", block))


def _js_table() -> JsTable:
    text = JS_HELPER.read_text(encoding="utf-8")
    table: JsTable = {}
    for code, block in re.findall(r"(\w+): \{(.*?)\n    \},", text, re.DOTALL):
        for subcode, keys in re.findall(r"(\w+): \[([^\]]*)\]", block):
            table[(code, subcode)] = _quoted_strings(f"[{keys}]")
    return table


def _ts_pairs() -> TsPairs:
    text = FRONTEND_API_UTILS.read_text(encoding="utf-8")
    block = re.search(r"AUTHORIZED_SUBCODES[^=]*=\s*\{(.*?)\n\};", text, re.DOTALL)
    assert block is not None, "AUTHORIZED_SUBCODES table not found in api-utils.ts"
    pairs: TsPairs = {}
    for code, values in re.findall(r"(\w+): \[([^\]]*)\]", block.group(1)):
        pairs[code] = _quoted_strings(f"[{values}]")
    return pairs


def test_js_error_details_mirror_matches_handlers_allowlist() -> None:
    expected = {pair: frozenset(keys) for pair, keys in _AUTHORIZED_ERROR_DETAILS.items()}
    assert _js_table() == expected


def test_frontend_subcode_pairs_match_handlers_allowlist() -> None:
    expected_pairs: Dict[str, Set[str]] = {}
    for code, subcode in _AUTHORIZED_ERROR_DETAILS:
        expected_pairs.setdefault(code, set()).add(subcode)
    expected = {code: frozenset(subcodes) for code, subcodes in expected_pairs.items()}
    assert _ts_pairs() == expected
