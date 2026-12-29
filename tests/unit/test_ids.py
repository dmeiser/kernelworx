"""Tests for src/utils/ids.py - ID normalization utilities."""

from src.utils.ids import (
    MAX_SAFE_ID_LENGTH,
    build_unit_campaign_key,
    ensure_account_id,
    ensure_campaign_id,
    ensure_catalog_id,
    ensure_finalization_id,
    ensure_order_id,
    ensure_prefix,
    ensure_product_id,
    ensure_profile_id,
    ensure_sale_id,
    ensure_show_and_sell_id,
    ensure_slot_id,
    ensure_unit_campaign_id,
    ensure_unit_id,
    ensure_we_owe_id,
    has_control_chars,
    is_safe_id_part,
    strip_prefix,
    unit_grant_sk,
)


class TestEnsurePrefix:
    """Tests for the ensure_prefix function."""

    def test_adds_prefix_when_missing(self) -> None:
        """Test that prefix is added when not present."""
        result = ensure_prefix("PROFILE", "abc-123")
        assert result == "PROFILE#abc-123"

    def test_preserves_existing_prefix(self) -> None:
        """Test that existing prefix is not duplicated."""
        result = ensure_prefix("PROFILE", "PROFILE#abc-123")
        assert result == "PROFILE#abc-123"

    def test_returns_none_for_none_input(self) -> None:
        """Test that None input returns None."""
        result = ensure_prefix("PROFILE", None)
        assert result is None

    def test_returns_none_for_empty_string(self) -> None:
        """Test that empty string returns None."""
        result = ensure_prefix("PROFILE", "")
        assert result is None

    def test_handles_different_prefixes(self) -> None:
        """Test that different prefixes work correctly."""
        assert ensure_prefix("CAMPAIGN", "xyz") == "CAMPAIGN#xyz"
        assert ensure_prefix("ORDER", "123") == "ORDER#123"
        assert ensure_prefix("ACCOUNT", "user-1") == "ACCOUNT#user-1"

    def test_case_sensitive_prefix_check(self) -> None:
        """Test that prefix check is case-sensitive."""
        # Lowercase prefix should not match uppercase
        result = ensure_prefix("PROFILE", "profile#abc-123")
        assert result == "PROFILE#profile#abc-123"

    def test_prefix_with_special_characters(self) -> None:
        """Test ID with special characters."""
        result = ensure_prefix("PROFILE", "abc-def_123.456")
        assert result == "PROFILE#abc-def_123.456"

    def test_prefix_only_hash(self) -> None:
        """Test that an ID that starts with hash but wrong prefix gets prefixed."""
        result = ensure_prefix("PROFILE", "OTHER#abc")
        assert result == "PROFILE#OTHER#abc"


class TestStripPrefix:
    """Tests for the strip_prefix function."""

    def test_strips_prefix(self) -> None:
        """Test that prefix is stripped correctly."""
        result = strip_prefix("PROFILE#abc-123")
        assert result == "abc-123"

    def test_handles_no_prefix(self) -> None:
        """Test that ID without prefix is returned as-is."""
        result = strip_prefix("abc-123")
        assert result == "abc-123"

    def test_returns_empty_for_none(self) -> None:
        """Test that None returns empty string."""
        result = strip_prefix(None)
        assert result == ""

    def test_returns_empty_for_empty_string(self) -> None:
        """Test that empty string returns empty string."""
        result = strip_prefix("")
        assert result == ""

    def test_strips_various_prefixes(self) -> None:
        """Test stripping different prefixes."""
        assert strip_prefix("CAMPAIGN#campaign-id") == "campaign-id"
        assert strip_prefix("ORDER#order-id") == "order-id"
        assert strip_prefix("ACCOUNT#account-id") == "account-id"

    def test_handles_multiple_hashes(self) -> None:
        """Test that only first hash is used as delimiter."""
        result = strip_prefix("PROFILE#abc#def#123")
        assert result == "abc#def#123"

    def test_handles_hash_only(self) -> None:
        """Test ID that is just a hash."""
        result = strip_prefix("#")
        assert result == ""

    def test_handles_hash_at_start(self) -> None:
        """Test ID that starts with hash (no prefix)."""
        result = strip_prefix("#abc-123")
        assert result == "abc-123"


class TestEnsureProfileId:
    """Tests for ensure_profile_id helper."""

    def test_adds_profile_prefix(self) -> None:
        """Test adding PROFILE# prefix."""
        result = ensure_profile_id("abc-123")
        assert result == "PROFILE#abc-123"

    def test_preserves_profile_prefix(self) -> None:
        """Test preserving existing PROFILE# prefix."""
        result = ensure_profile_id("PROFILE#abc-123")
        assert result == "PROFILE#abc-123"

    def test_returns_none_for_none(self) -> None:
        """Test None input returns None."""
        assert ensure_profile_id(None) is None


class TestEnsureCampaignId:
    """Tests for ensure_campaign_id helper."""

    def test_adds_campaign_prefix(self) -> None:
        """Test adding CAMPAIGN# prefix."""
        result = ensure_campaign_id("campaign-001")
        assert result == "CAMPAIGN#campaign-001"

    def test_preserves_campaign_prefix(self) -> None:
        """Test preserving existing CAMPAIGN# prefix."""
        result = ensure_campaign_id("CAMPAIGN#campaign-001")
        assert result == "CAMPAIGN#campaign-001"

    def test_returns_none_for_none(self) -> None:
        """Test None input returns None."""
        assert ensure_campaign_id(None) is None


class TestEnsureCatalogId:
    """Tests for ensure_catalog_id helper."""

    def test_adds_catalog_prefix(self) -> None:
        """Test adding CATALOG# prefix."""
        result = ensure_catalog_id("default")
        assert result == "CATALOG#default"

    def test_preserves_catalog_prefix(self) -> None:
        """Test preserving existing CATALOG# prefix."""
        result = ensure_catalog_id("CATALOG#default")
        assert result == "CATALOG#default"

    def test_returns_none_for_none(self) -> None:
        """Test None input returns None."""
        assert ensure_catalog_id(None) is None


class TestEnsureAccountId:
    """Tests for ensure_account_id helper."""

    def test_adds_account_prefix(self) -> None:
        """Test adding ACCOUNT# prefix."""
        result = ensure_account_id("user-abc-123")
        assert result == "ACCOUNT#user-abc-123"

    def test_preserves_account_prefix(self) -> None:
        """Test preserving existing ACCOUNT# prefix."""
        result = ensure_account_id("ACCOUNT#user-abc-123")
        assert result == "ACCOUNT#user-abc-123"

    def test_returns_none_for_none(self) -> None:
        """Test None input returns None."""
        assert ensure_account_id(None) is None


class TestBuildUnitCampaignKey:
    """Tests for the shared unitCampaignKey builder (#575).

    The key format is the partition-key contract for the unitCampaignKey-index
    GSI; these tests guard the single definition both unit-query handlers
    must share.
    """

    def test_builds_hash_separated_key(self) -> None:
        """Test the key layout matches the unitCampaignKey-index contract."""
        result = build_unit_campaign_key("Pack", 158, "Springfield", "IL", "Fall", 2024)
        assert result == "Pack#158#Springfield#IL#Fall#2024"

    def test_builds_key_for_troop_unit(self) -> None:
        """Test key construction for a different unit type."""
        result = build_unit_campaign_key("Troop", 42, "Austin", "TX", "Spring", 2025)
        assert result == "Troop#42#Austin#TX#Spring#2025"

    def test_numeric_fields_are_stringified_in_order(self) -> None:
        """Test unit number and campaign year are interpolated positionally."""
        result = build_unit_campaign_key("Crew", 7, "Town", "CA", "Winter", 1999)
        assert result.split("#") == ["Crew", "7", "Town", "CA", "Winter", "1999"]


class TestAdditionalEntityPrefixHelpers:
    def test_entity_prefix_helpers(self) -> None:
        cases = [
            (ensure_order_id, "ORDER"),
            (ensure_unit_id, "UNIT"),
            (ensure_unit_campaign_id, "UC"),
            (ensure_show_and_sell_id, "EVENT"),
            (ensure_we_owe_id, "WE_OWE"),
            (ensure_product_id, "PRODUCT"),
            (ensure_sale_id, "SALE"),
            (ensure_slot_id, "SLOT"),
            (ensure_finalization_id, "FINAL"),
        ]
        for helper, prefix in cases:
            assert helper("abc-123") == f"{prefix}#abc-123"
            assert helper(f"{prefix}#abc-123") == f"{prefix}#abc-123"
            assert helper(None) is None
            assert helper("") is None

    def test_unit_grant_sk(self) -> None:
        assert unit_grant_sk("user-1") == "GRANT#ACCOUNT#user-1"
        assert unit_grant_sk("ACCOUNT#user-1") == "GRANT#ACCOUNT#user-1"
        assert unit_grant_sk("GRANT#user-1") == "GRANT#ACCOUNT#user-1"
        assert unit_grant_sk("GRANT#ACCOUNT#user-1") == "GRANT#ACCOUNT#user-1"
        assert unit_grant_sk("GRANT#") is None
        assert unit_grant_sk(None) is None
        assert unit_grant_sk("") is None

    def test_safe_id_part_and_control_char_helpers(self) -> None:
        assert MAX_SAFE_ID_LENGTH == 128
        assert has_control_chars("abc\x00-def") is True
        assert has_control_chars("abc\x1f-def") is True
        assert has_control_chars("abc\x7f-def") is True
        assert has_control_chars("abc-123_XYZ.9") is False
        assert has_control_chars("caf\u00e9") is False

        assert is_safe_id_part("a") is True
        assert is_safe_id_part("x" * MAX_SAFE_ID_LENGTH) is True
        assert is_safe_id_part("slot-1_ok.2") is True
        assert is_safe_id_part("") is False
        assert is_safe_id_part("   ") is False
        assert is_safe_id_part(" lead") is False
        assert is_safe_id_part("trail ") is False
        assert is_safe_id_part("x" * (MAX_SAFE_ID_LENGTH + 1)) is False
        assert is_safe_id_part("a#b") is False
        assert is_safe_id_part("a/b") is False
        assert is_safe_id_part("a\\b") is False
        assert is_safe_id_part("a\nb") is False
        assert is_safe_id_part("a\x7fb") is False
