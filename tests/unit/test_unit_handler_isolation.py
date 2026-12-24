from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import pytest

from src.handlers import show_and_sell_finalization_reads, show_and_sell_we_owe, unit_common
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_sale_models as sm
from src.utils.errors import AppError

HANDLERS_DIR = Path(__file__).resolve().parents[2] / "src" / "handlers"

UNIT_DOMAIN_HANDLERS = (
    "unit_operations",
    "unit_campaign_operations",
    "inventory_operations",
    "show_and_sell_operations",
    "participant_data",
)

FORBIDDEN_PARTICIPANT_IMPORTS = {
    "inventory_operations",
    "unit_campaign_operations",
    "unit_operations",
    "show_and_sell_operations",
    "show_and_sell_allocations",
    "show_and_sell_events",
    "show_and_sell_finalization",
    "show_and_sell_finalization_reads",
    "show_and_sell_reopening",
    "show_and_sell_sales",
    "show_and_sell_slots",
    "show_and_sell_we_owe",
}


EXPECTED_PARTICIPANT_CLOSURE = {
    "participant_data",
    "unit_common",
    "show_and_sell_preview",
    "show_and_sell_common",
}


def _handler_imports(path: Path) -> List[tuple[str, List[str]]]:
    tree = ast.parse(path.read_text())
    found: List[tuple[str, List[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
            if node.level == 1:
                if node.module is None:
                    found.append(("handlers", names))
                else:
                    found.append((node.module, names))
            elif node.module in {"handlers", "src.handlers"}:
                found.append(("handlers", names))
            elif node.module and node.module.startswith("src.handlers."):
                found.append((node.module.removeprefix("src.handlers."), names))
            elif node.module and node.module.startswith("handlers."):
                found.append((node.module.removeprefix("handlers."), names))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("src.handlers."):
                    found.append(("handlers", [alias.name.removeprefix("src.handlers.")]))
                elif alias.name.startswith("handlers."):
                    found.append(("handlers", [alias.name.removeprefix("handlers.")]))
    return found


def _transitive_handler_modules(root: str) -> Set[str]:
    visited: Set[str] = set()
    stack = [root]
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        path = HANDLERS_DIR / f"{current}.py"
        if not path.exists():
            continue
        for module_name, imported_names in _handler_imports(path):
            targets = imported_names if module_name == "handlers" else [module_name]
            for target in targets:
                if (HANDLERS_DIR / f"{target}.py").exists() and target not in visited:
                    stack.append(target)
    return visited


def test_participant_data_has_no_transitive_write_handler_imports() -> None:
    closure = _transitive_handler_modules("participant_data")
    assert EXPECTED_PARTICIPANT_CLOSURE <= closure, sorted(EXPECTED_PARTICIPANT_CLOSURE - closure)
    assert not (closure & FORBIDDEN_PARTICIPANT_IMPORTS), sorted(closure & FORBIDDEN_PARTICIPANT_IMPORTS)


def test_no_lateral_private_imports_from_sibling_handlers() -> None:
    checked = [
        "unit_common.py",
        "unit_operations.py",
        "unit_campaign_operations.py",
        "inventory_operations.py",
        "participant_data.py",
        *sorted(p.name for p in HANDLERS_DIR.glob("show_and_sell_*.py")),
    ]
    violations: List[str] = []
    for filename in checked:
        for module_name, imported_names in _handler_imports(HANDLERS_DIR / filename):
            private = [name for name in imported_names if name.startswith("_")]
            if private:
                violations.append(f"{filename}: from {module_name} import {private}")
    assert violations == []


def test_no_private_attribute_access_on_unit_common() -> None:
    checked = [
        "unit_operations.py",
        "unit_campaign_operations.py",
        "inventory_operations.py",
        "participant_data.py",
        *sorted(p.name for p in HANDLERS_DIR.glob("show_and_sell_*.py")),
    ]
    violations: List[str] = []
    for filename in checked:
        tree = ast.parse((HANDLERS_DIR / filename).read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in {"_uc", "unit_common"}
                and node.attr.startswith("_")
            ):
                violations.append(f"{filename}:{node.lineno}: {node.value.id}.{node.attr}")
    assert violations == []


def test_unit_handlers_do_not_triplicate_large_type_checking_import_lists() -> None:
    offenders: List[str] = []
    for name in (*UNIT_DOMAIN_HANDLERS, *(p.stem for p in sorted(HANDLERS_DIR.glob("show_and_sell_*.py")))):
        tree = ast.parse((HANDLERS_DIR / f"{name}.py").read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                for stmt in ast.walk(ast.Module(body=node.body, type_ignores=[])):
                    if isinstance(stmt, ast.ImportFrom) and len(stmt.names) > 3:
                        offenders.append(f"{name}.py:{stmt.lineno} imports {len(stmt.names)} names in TYPE_CHECKING")
    assert offenders == []


def test_show_and_sell_operations_is_a_thin_router() -> None:
    router_lines = (HANDLERS_DIR / "show_and_sell_operations.py").read_text().splitlines()
    assert len(router_lines) < 250


def test_shared_cross_handler_helpers_are_public_on_unit_common() -> None:
    for symbol in (
        "SHOW_AND_SELL_ID_ARGUMENT",
        "campaign_admin_guard",
        "custody_payload",
        "expected_version",
        "fingerprint",
        "idempotency_key",
        "inventory_marker",
        "number",
        "once",
        "optional_argument",
        "page_argument",
        "position_payload",
        "position_sections",
        "query_argument",
        "read_expected_version",
        "replay",
        "require_input",
        "require_unit_admin_or_not_found",
        "resource_id",
        "scout_campaign_read_scope",
        "show_and_sell_marker",
    ):
        assert hasattr(unit_common, symbol), symbol


@pytest.mark.parametrize(
    "module_name,entry_point",
    [
        ("src.handlers.unit_operations", "handle_unit_operation"),
        ("src.handlers.unit_campaign_operations", "handle_unit_campaign_operation"),
        ("src.handlers.inventory_operations", "handle_inventory_operation"),
        ("src.handlers.show_and_sell_operations", "handle_show_and_sell_operation"),
        ("src.handlers.participant_data", "handle_participant_data"),
    ],
)
def test_unit_handler_fallback_imports_reload_cleanly(module_name: str, entry_point: str) -> None:
    saved: Dict[str, object] = {}
    for key in list(sys.modules):
        if key in {"utils", "handlers"} or key.startswith(("utils.", "handlers.")):
            saved[key] = sys.modules.pop(key)
    try:
        reloaded = importlib.reload(importlib.import_module(module_name))
        assert callable(getattr(reloaded, entry_point))
    finally:
        sys.modules.update(saved)
        importlib.reload(importlib.import_module(module_name))


def test_credit_allocations_cursor_scope_rejects_hash_boundary_collision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        show_and_sell_finalization_reads,
        "_credit_admin_guard",
        lambda _event, _caller: {"unitCampaignId": "UC#1"},
    )
    monkeypatch.setattr(
        fm,
        "unit_campaign_credit_rows_page",
        lambda *_a, **_kw: (
            [
                {
                    "pk": "PK#1",
                    "sk": "SK#1",
                    fm.STATUS_ATTRIBUTE: fm.ALLOCATION_STATUS_APPROVED,
                    "campaignId": "CAMPAIGN#A#PROFILE",
                    "profileId": "PROFILE#B",
                }
            ],
            True,
        ),
    )
    monkeypatch.setattr(fm, "finalization_credit_payload", lambda row, ver: {**row, "versionNumber": ver})
    monkeypatch.setattr(show_and_sell_finalization_reads, "_credit_version_number", lambda _row, _cache: 1)

    first = show_and_sell_finalization_reads.unit_campaign_credit_allocations(
        {
            "arguments": {
                "unitCampaignId": "UC#1",
                "campaignId": "CAMPAIGN#A#PROFILE",
                "profileId": "PROFILE#B",
                "page": {"limit": 1},
            }
        },
        "caller-1",
    )
    cursor = first["pageInfo"]["endCursor"]
    assert cursor
    monkeypatch.setattr(
        fm,
        "unit_campaign_credit_rows_page",
        lambda *_a, **_kw: (
            [
                {
                    "pk": "PK#1",
                    "sk": "SK#1",
                    fm.STATUS_ATTRIBUTE: fm.ALLOCATION_STATUS_APPROVED,
                    "campaignId": "CAMPAIGN#A",
                    "profileId": "PROFILE#PROFILE#B",
                }
            ],
            True,
        ),
    )
    with pytest.raises(AppError, match="different request"):
        show_and_sell_finalization_reads.unit_campaign_credit_allocations(
            {
                "arguments": {
                    "unitCampaignId": "UC#1",
                    "campaignId": "CAMPAIGN#A",
                    "profileId": "PROFILE#PROFILE#B",
                    "page": {"cursor": cursor},
                }
            },
            "caller-1",
        )


def test_credit_version_number_cache_is_keyed_by_event_and_finalization(monkeypatch: pytest.MonkeyPatch) -> None:
    versions = {("EVENT#1", "FIN#same"): 2, ("EVENT#2", "FIN#same"): 5}
    monkeypatch.setattr(
        show_and_sell_finalization_reads,
        "_finalization_version_number",
        lambda event_id, fin_id: versions[(event_id, fin_id)],
    )
    cache: Dict[Tuple[str, str], int] = {}
    row_one: Dict[str, Any] = {
        fm.SHOW_AND_SELL_ID_ATTRIBUTE: "EVENT#1",
        fm.FINALIZATION_ID_ATTRIBUTE: "FIN#same",
    }
    row_two: Dict[str, Any] = {
        fm.SHOW_AND_SELL_ID_ATTRIBUTE: "EVENT#2",
        fm.FINALIZATION_ID_ATTRIBUTE: "FIN#same",
    }
    assert show_and_sell_finalization_reads._credit_version_number(row_one, cache) == 2
    assert show_and_sell_finalization_reads._credit_version_number(row_two, cache) == 5


def test_we_owe_obligations_long_buyer_filters_produce_valid_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    long_name = "A" * 200
    monkeypatch.setattr(
        show_and_sell_we_owe,
        "campaign_admin_guard",
        lambda _event, _caller, _arg: {"unitCampaignId": "UC#1"},
    )
    rows = [
        {sm.WE_OWE_ID_ATTRIBUTE: "WO#2", sm.BUYER_NAME_ATTRIBUTE: long_name, "id": "1"},
        {sm.WE_OWE_ID_ATTRIBUTE: "WO#1", sm.BUYER_NAME_ATTRIBUTE: long_name, "id": "2"},
    ]
    monkeypatch.setattr(sm, "campaign_we_owe_rows", lambda *_a, **_kw: rows)
    monkeypatch.setattr(sm, "we_owe_payload", lambda row: row)

    first = show_and_sell_we_owe.we_owe_obligations(
        {
            "arguments": {
                "unitCampaignId": "UC#1",
                "buyerName": long_name,
                "buyerNamePrefix": long_name,
                "page": {"limit": 1},
            }
        },
        "caller-1",
    )
    cursor = first["pageInfo"]["endCursor"]
    assert cursor and len(cursor) <= 512
    second = show_and_sell_we_owe.we_owe_obligations(
        {
            "arguments": {
                "unitCampaignId": "UC#1",
                "buyerName": long_name,
                "buyerNamePrefix": long_name,
                "page": {"limit": 1, "cursor": cursor},
            }
        },
        "caller-1",
    )
    assert second["items"] == [rows[1]]
    assert second["pageInfo"]["hasNextPage"] is False
