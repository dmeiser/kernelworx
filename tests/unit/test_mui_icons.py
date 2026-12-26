from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from markupsafe import Markup

from src.utils import mui_icons

_ICONS_JSON = Path("src/utils/mui_icons.json")


@pytest.fixture(autouse=True)
def _reset_icon_cache() -> Any:
    mui_icons._load_icons.cache_clear()
    yield
    mui_icons._load_icons.cache_clear()


class TestManifestIntegrity:
    def test_contains_all_54_icons_with_valid_svg_markup(self) -> None:
        raw = json.loads(_ICONS_JSON.read_text(encoding="utf-8"))
        assert isinstance(raw, dict)
        assert len(raw) == 54
        assert list(raw.keys()) == sorted(raw.keys(), key=str.casefold)
        for name, entry in raw.items():
            assert isinstance(name, str) and name
            assert entry["viewBox"] == "0 0 24 24"
            assert isinstance(entry["inner"], str) and entry["inner"].strip()
            assert "<path" in entry["inner"] or "<circle" in entry["inner"] or "<rect" in entry["inner"]

    def test_available_icons_matches_manifest_keys(self) -> None:
        raw = json.loads(_ICONS_JSON.read_text(encoding="utf-8"))
        assert mui_icons.available_icons() == frozenset(raw.keys())
        assert len(mui_icons.available_icons()) == 54


class TestIconRendering:
    def test_default_render_is_markup_and_aria_hidden(self) -> None:
        rendered = mui_icons.icon("Add")
        assert isinstance(rendered, Markup)
        text = str(rendered)
        assert text.startswith("<svg ")
        assert text.endswith("</svg>")
        assert 'viewBox="0 0 24 24"' in text
        assert 'width="24"' in text
        assert 'height="24"' in text
        assert 'aria-hidden="true"' in text
        assert "aria-label=" not in text
        assert "class=" not in text
        assert "<path" in text

    def test_custom_size_and_class_name(self) -> None:
        rendered = str(mui_icons.icon("Search", size=16, class_name="kw-icon kw-icon-sm"))
        assert 'width="16"' in rendered
        assert 'height="16"' in rendered
        assert 'class="kw-icon kw-icon-sm"' in rendered

    def test_aria_hidden_false_without_label_omits_aria_attrs(self) -> None:
        rendered = str(mui_icons.icon("Menu", aria_hidden=False))
        assert "aria-hidden=" not in rendered
        assert "aria-label=" not in rendered
        assert 'role="img"' not in rendered

    def test_aria_hidden_false_with_label(self) -> None:
        rendered = str(mui_icons.icon("Close", aria_hidden=False, aria_label="Close dialog"))
        assert 'role="img"' in rendered
        assert 'aria-label="Close dialog"' in rendered
        assert "aria-hidden=" not in rendered

    def test_aria_label_overrides_default_aria_hidden(self) -> None:
        rendered = str(mui_icons.icon("Warning", aria_label="Warning icon"))
        assert 'role="img"' in rendered
        assert 'aria-label="Warning icon"' in rendered
        assert "aria-hidden=" not in rendered

    def test_escapes_xss_in_class_name_and_aria_label(self) -> None:
        payload = '"><script>alert(1)</script>'
        rendered = str(mui_icons.icon("Info", class_name=payload, aria_hidden=False, aria_label=payload))
        assert "<script>" not in rendered
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
        assert 'class="&#34;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"' in rendered
        assert 'aria-label="&#34;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"' in rendered

    def test_unknown_icon_raises_key_error(self) -> None:
        with pytest.raises(KeyError, match="DoesNotExist"):
            mui_icons.icon("DoesNotExist")

    @pytest.mark.parametrize("bad_size", [0, -1, -24, True, False, 1.5, "24"])
    def test_invalid_size_raises_value_error(self, bad_size: Any) -> None:
        with pytest.raises(ValueError, match="positive integer"):
            mui_icons.icon("Add", size=bad_size)


class TestManifestValidation:
    def test_non_object_manifest_raises_value_error(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        bad = tmp_path / "mui_icons.json"
        bad.write_text("[]", encoding="utf-8")
        monkeypatch.setattr(mui_icons, "_ICONS_PATH", bad)
        with pytest.raises(ValueError, match="JSON object"):
            mui_icons.available_icons()

    def test_non_dict_entry_raises_value_error(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        bad = tmp_path / "mui_icons.json"
        bad.write_text(json.dumps({"Add": "not-a-dict"}), encoding="utf-8")
        monkeypatch.setattr(mui_icons, "_ICONS_PATH", bad)
        with pytest.raises(ValueError, match="Invalid icon entry"):
            mui_icons.available_icons()

    @pytest.mark.parametrize(
        "payload",
        [
            {"": {"viewBox": "0 0 24 24", "inner": "<path/>"}},
            {"Add": {"viewBox": "", "inner": "<path/>"}},
            {"Add": {"viewBox": "0 0 24 24", "inner": ""}},
            {"Add": {"viewBox": 123, "inner": "<path/>"}},
        ],
    )
    def test_invalid_entry_fields_raise_value_error(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        payload: dict[str, Any],
    ) -> None:
        bad = tmp_path / "mui_icons.json"
        bad.write_text(json.dumps(payload), encoding="utf-8")
        monkeypatch.setattr(mui_icons, "_ICONS_PATH", bad)
        with pytest.raises(ValueError, match="non-empty string"):
            mui_icons.available_icons()
