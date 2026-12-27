import math

import pytest

from src.utils.memory_cache import MemoryTTLCache, catalog_cache


class TestMemoryTTLCache:
    def test_hit_miss_and_expiry(self) -> None:
        now = 10.0
        cache: MemoryTTLCache[str] = MemoryTTLCache(max_entries=3, ttl_seconds=5.0, clock=lambda: now)
        assert cache.get("missing") is None
        cache.set("a", "alpha")
        assert len(cache) == 1
        assert cache.get("a") == "alpha"
        now = 15.0
        assert cache.get("a") is None
        assert len(cache) == 0

    def test_update_moves_to_end_and_evicts_oldest(self) -> None:
        cache: MemoryTTLCache[int] = MemoryTTLCache(max_entries=2, ttl_seconds=60.0, clock=lambda: 0.0)
        cache.set("a", 1)
        cache.set("b", 2)
        cache.set("a", 10)
        cache.set("c", 3)
        assert cache.get("b") is None
        assert cache.get("a") == 10
        assert cache.get("c") == 3
        assert len(cache) == 2

    def test_invalidate_and_clear(self) -> None:
        cache: MemoryTTLCache[int] = MemoryTTLCache(max_entries=4, ttl_seconds=60.0, clock=lambda: 0.0)
        cache.set("a", 1)
        cache.set("b", 2)
        cache.invalidate("a")
        cache.invalidate("missing")
        assert cache.get("a") is None
        assert cache.get("b") == 2
        cache.clear()
        assert len(cache) == 0

    def test_catalog_cache_singleton(self) -> None:
        assert isinstance(catalog_cache, MemoryTTLCache)

    def test_deep_copies_on_set_and_get(self) -> None:
        cache: MemoryTTLCache[dict[str, list[int]]] = MemoryTTLCache(max_entries=4, ttl_seconds=60.0)
        source = {"items": [1, 2]}
        cache.set("k", source)
        source["items"].append(3)
        first = cache.get("k")
        assert first == {"items": [1, 2]}
        assert first is not None
        first["items"].append(4)
        assert cache.get("k") == {"items": [1, 2]}

    @pytest.mark.parametrize("bad_max", [0, -1, True, False, 1.5, "1"])
    def test_invalid_max_entries_raises(self, bad_max: object) -> None:
        with pytest.raises(ValueError, match="max_entries"):
            MemoryTTLCache(max_entries=bad_max)  # type: ignore[arg-type]

    @pytest.mark.parametrize("bad_ttl", [0, -1.0, True, False, math.inf, -math.inf, math.nan, "5"])
    def test_invalid_ttl_seconds_raises(self, bad_ttl: object) -> None:
        with pytest.raises(ValueError, match="ttl_seconds"):
            MemoryTTLCache(ttl_seconds=bad_ttl)  # type: ignore[arg-type]
