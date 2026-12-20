from src.utils.ids import (
    build_unit_campaign_key,
    ensure_account_id,
    ensure_campaign_id,
    ensure_catalog_id,
    ensure_prefix,
    ensure_profile_id,
    strip_prefix,
)


class TestEnsurePrefix:
    def test_adds_prefix_when_missing(self) -> None:
        result = ensure_prefix("PROFILE", "abc-123")
        assert result == "PROFILE#abc-123"

    def test_preserves_existing_prefix(self) -> None:
        result = ensure_prefix("PROFILE", "PROFILE#abc-123")
        assert result == "PROFILE#abc-123"

    def test_returns_none_for_none_input(self) -> None:
        result = ensure_prefix("PROFILE", None)
        assert result is None

    def test_returns_none_for_empty_string(self) -> None:
        result = ensure_prefix("PROFILE", "")
        assert result is None

    def test_handles_different_prefixes(self) -> None:
        assert ensure_prefix("CAMPAIGN", "xyz") == "CAMPAIGN#xyz"
        assert ensure_prefix("ORDER", "123") == "ORDER#123"
        assert ensure_prefix("ACCOUNT", "user-1") == "ACCOUNT#user-1"

    def test_case_sensitive_prefix_check(self) -> None:
        result = ensure_prefix("PROFILE", "profile#abc-123")
        assert result == "PROFILE#profile#abc-123"

    def test_prefix_with_special_characters(self) -> None:
        result = ensure_prefix("PROFILE", "abc-def_123.456")
        assert result == "PROFILE#abc-def_123.456"

    def test_prefix_only_hash(self) -> None:
        result = ensure_prefix("PROFILE", "OTHER#abc")
        assert result == "PROFILE#OTHER#abc"


class TestStripPrefix:
    def test_strips_prefix(self) -> None:
        result = strip_prefix("PROFILE#abc-123")
        assert result == "abc-123"

    def test_handles_no_prefix(self) -> None:
        result = strip_prefix("abc-123")
        assert result == "abc-123"

    def test_returns_empty_for_none(self) -> None:
        result = strip_prefix(None)
        assert result == ""

    def test_returns_empty_for_empty_string(self) -> None:
        result = strip_prefix("")
        assert result == ""

    def test_strips_various_prefixes(self) -> None:
        assert strip_prefix("CAMPAIGN#campaign-id") == "campaign-id"
        assert strip_prefix("ORDER#order-id") == "order-id"
        assert strip_prefix("ACCOUNT#account-id") == "account-id"

    def test_handles_multiple_hashes(self) -> None:
        result = strip_prefix("PROFILE#abc#def#123")
        assert result == "abc#def#123"

    def test_handles_hash_only(self) -> None:
        result = strip_prefix("#")
        assert result == ""

    def test_handles_hash_at_start(self) -> None:
        result = strip_prefix("#abc-123")
        assert result == "abc-123"


class TestEnsureProfileId:
    def test_adds_profile_prefix(self) -> None:
        result = ensure_profile_id("abc-123")
        assert result == "PROFILE#abc-123"

    def test_preserves_profile_prefix(self) -> None:
        result = ensure_profile_id("PROFILE#abc-123")
        assert result == "PROFILE#abc-123"

    def test_returns_none_for_none(self) -> None:
        assert ensure_profile_id(None) is None


class TestEnsureCampaignId:
    def test_adds_campaign_prefix(self) -> None:
        result = ensure_campaign_id("campaign-001")
        assert result == "CAMPAIGN#campaign-001"

    def test_preserves_campaign_prefix(self) -> None:
        result = ensure_campaign_id("CAMPAIGN#campaign-001")
        assert result == "CAMPAIGN#campaign-001"

    def test_returns_none_for_none(self) -> None:
        assert ensure_campaign_id(None) is None


class TestEnsureCatalogId:
    def test_adds_catalog_prefix(self) -> None:
        result = ensure_catalog_id("default")
        assert result == "CATALOG#default"

    def test_preserves_catalog_prefix(self) -> None:
        result = ensure_catalog_id("CATALOG#default")
        assert result == "CATALOG#default"

    def test_returns_none_for_none(self) -> None:
        assert ensure_catalog_id(None) is None


class TestEnsureAccountId:
    def test_adds_account_prefix(self) -> None:
        result = ensure_account_id("user-abc-123")
        assert result == "ACCOUNT#user-abc-123"

    def test_preserves_account_prefix(self) -> None:
        result = ensure_account_id("ACCOUNT#user-abc-123")
        assert result == "ACCOUNT#user-abc-123"

    def test_returns_none_for_none(self) -> None:
        assert ensure_account_id(None) is None


class TestBuildUnitCampaignKey:
    def test_builds_hash_separated_key(self) -> None:
        result = build_unit_campaign_key("Pack", 158, "Springfield", "IL", "Fall", 2024)
        assert result == "Pack#158#Springfield#IL#Fall#2024"

    def test_builds_key_for_troop_unit(self) -> None:
        result = build_unit_campaign_key("Troop", 42, "Austin", "TX", "Spring", 2025)
        assert result == "Troop#42#Austin#TX#Spring#2025"

    def test_numeric_fields_are_stringified_in_order(self) -> None:
        result = build_unit_campaign_key("Crew", 7, "Town", "CA", "Winter", 1999)
        assert result.split("#") == ["Crew", "7", "Town", "CA", "Winter", "1999"]
