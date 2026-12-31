from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.utils import jinja as jinja_utils


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, ""),
        ("", ""),
        ("UNIT#6f0c2a44", "6f0c2a44"),
        ("UC#0b1d2e3f", "0b1d2e3f"),
        ("EVENT#evt-1", "evt-1"),
        ("CAMPAIGN#camp-1", "camp-1"),
        ("PROFILE#prof-1", "prof-1"),
        ("CATALOG#cat-1", "cat-1"),
        ("ACCOUNT#acct-1", "acct-1"),
        ("WE_OWE#we-1", "we-1"),
        ("PM#pm-1", "pm-1"),
        ("bare-uuid", "bare-uuid"),
        ("ORDER#camp-1#suffix-9", "suffix-9"),
        ("ORDER#legacy-only", "legacy-only"),
        (12345, "12345"),
    ],
)
def test_url_id_filter_values(value: Any, expected: str) -> None:
    result = jinja_utils.url_id(value)
    assert result == expected
    assert "#" not in result


def test_url_id_filter_registered_on_environment(tmp_path: Path) -> None:
    (tmp_path / "ids.html").write_text(
        "{{ unit_id | url_id }}|{{ order_id | url_id }}|{{ none_val | url_id }}|{{ plain | url_id }}",
        encoding="utf-8",
    )
    env = jinja_utils.build_environment(tmp_path)
    assert env.filters["url_id"] is jinja_utils.url_id
    rendered = env.get_template("ids.html").render(
        unit_id="UNIT#abc-123",
        order_id="ORDER#camp#ord-9",
        none_val=None,
        plain="plain-id",
    )
    assert rendered == "abc-123|ord-9||plain-id"


def test_render_template_default_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "clean.html").write_text("{{ value | url_id }}", encoding="utf-8")
    monkeypatch.setattr(jinja_utils, "_default_env", jinja_utils.build_environment(tmp_path))
    assert jinja_utils.render_template("clean.html", value="UC#uc-42") == "uc-42"


@pytest.mark.parametrize(
    ("name", "year", "expected"),
    [
        ("Fall 2026 Pack 3149", 2026, "Fall 2026 Pack 3149"),
        ("Fall 2026", 2026, "Fall 2026"),
        ("Fall Popcorn", 2026, "Fall Popcorn 2026"),
        ("Fall Popcorn", None, "Fall Popcorn"),
        ("Fall Popcorn", "", "Fall Popcorn"),
        ("", 2026, "2026"),
    ],
)
def test_campaign_title_global_deduplicates_year(name: Any, year: Any, expected: str) -> None:
    assert jinja_utils.campaign_title(name, year) == expected
