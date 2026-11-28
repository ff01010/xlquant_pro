from unittest.mock import AsyncMock

import pytest

from src.server.services.dashboard_index_cache_service import (
  CACHE_KEY,
  DASHBOARD_INDICES,
  DashboardIndexCacheService,
)


class SnapshotSource:
  async def get_snapshots(self, symbols: list[str], asset_type: str) -> list[dict]:
    assert symbols == [item.symbol for item in DASHBOARD_INDICES]
    assert asset_type == "indices"
    return [
      {
        "symbol": "^GSPC",
        "price": 6000.0,
        "change": 10.0,
        "change_percent": 0.17,
        "previous_close": 5990.0,
      }
    ]

  async def get_intraday(
    self,
    symbol: str,
    interval: str,
    from_date: str,
    is_index: bool,
  ) -> list[dict]:
    assert symbol in [item.symbol for item in DASHBOARD_INDICES]
    assert interval == "5min"
    assert from_date
    assert is_index is True
    return [
      {"time": 1785430800000, "close": 5990.0},
      {"time": 1785431100000, "close": 6000.0},
    ]


class Cache:
  def __init__(self) -> None:
    self.payload: dict | None = None

  async def acquire_lock(self, key: str, token: str, ttl_ms: int) -> bool:
    return True

  async def release_lock(self, key: str, token: str) -> None:
    return None

  async def get(self, key: str) -> dict | None:
    assert key == CACHE_KEY
    return self.payload

  async def set(self, key: str, value: dict, ttl: int) -> bool:
    assert key == CACHE_KEY
    self.payload = value
    return True


@pytest.mark.asyncio
async def test_refresh_writes_all_dashboard_cards_to_redis() -> None:
  cache = Cache()
  service = DashboardIndexCacheService(source=SnapshotSource(), cache=cache)

  refreshed = await service.refresh()

  assert refreshed is True
  assert cache.payload is not None
  assert [row["symbol"] for row in cache.payload["indices"]] == [
    item.symbol for item in DASHBOARD_INDICES
  ]
  assert cache.payload["indices"][0]["price"] == 6000.0
  assert cache.payload["indices"][1]["price"] is None
  assert cache.payload["indices"][0]["sparkline"][-1]["val"] == 6000.0


@pytest.mark.asyncio
async def test_get_cached_returns_payload_without_provider_request() -> None:
  cache = Cache()
  cache.payload = {"indices": [], "updated_at": "2026-08-03T00:00:00+00:00"}
  source = SnapshotSource()
  service = DashboardIndexCacheService(source=source, cache=cache)
  service._source.get_snapshots = AsyncMock(wraps=source.get_snapshots)

  payload = await service.get_cached()

  assert payload == cache.payload
  service._source.get_snapshots.assert_not_awaited()
