"""Redis-backed Yahoo Finance snapshots for the dashboard index cards."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.data_client.yfinance.data_source import YFinanceDataSource
from src.utils.cache.redis_cache import RedisCacheClient, get_cache_client

logger = logging.getLogger(__name__)

CACHE_KEY = "dashboard:market-indices:v1"
CACHE_TTL_SECONDS = 180
REFRESH_INTERVAL_SECONDS = 60
SPARKLINE_REFRESH_INTERVAL_SECONDS = 5 * 60
LOCK_TTL_MS = 55 * 1000


@dataclass(frozen=True)
class DashboardIndex:
  """Dashboard-facing index metadata kept separate from provider payloads."""

  symbol: str
  name: str
  timezone_name: str


DASHBOARD_INDICES: tuple[DashboardIndex, ...] = (
  DashboardIndex("^GSPC", "标普 500", "America/New_York"),
  DashboardIndex("^IXIC", "纳斯达克综合", "America/New_York"),
  DashboardIndex("^N225", "日经 225", "Asia/Tokyo"),
  DashboardIndex("^KS11", "韩国综合指数（KOSPI）", "Asia/Seoul"),
  # Yahoo does not publish a direct KRX Semiconductor index symbol. This ETF
  # tracks that index and provides a stable Yahoo Finance quote instead.
  DashboardIndex("091160.KS", "韩国半导体（KRX）", "Asia/Seoul"),
)


class DashboardIndexCacheService:
  """Refresh one shared dashboard payload so browsers never call Yahoo directly."""

  _instance: DashboardIndexCacheService | None = None

  @classmethod
  def get_instance(cls) -> DashboardIndexCacheService:
    if cls._instance is None:
      cls._instance = cls()
    return cls._instance

  def __init__(
    self,
    source: YFinanceDataSource | None = None,
    cache: RedisCacheClient | None = None,
  ) -> None:
    self._source = source or YFinanceDataSource()
    self._cache = cache or get_cache_client()
    self._task: asyncio.Task[None] | None = None
    self._shutdown_event = asyncio.Event()

  async def start(self) -> None:
    """Start cache warming without delaying API availability on upstream timeouts."""
    self._shutdown_event.clear()
    self._task = asyncio.create_task(self._warm_then_refresh(), name="dashboard_index_cache")

  async def stop(self) -> None:
    """Stop the refresh loop without deleting the last useful cache value."""
    self._shutdown_event.set()
    if self._task and not self._task.done():
      self._task.cancel()
      try:
        await self._task
      except asyncio.CancelledError:
        pass

  async def get_cached(self) -> dict[str, Any] | None:
    """Return the dashboard payload exactly as stored in Redis."""
    payload = await self._cache.get(CACHE_KEY)
    return payload if isinstance(payload, dict) else None

  async def refresh(self) -> bool:
    """Fetch five quotes once; a Redis lock prevents duplicate provider calls."""
    token = uuid4().hex
    acquired = await self._cache.acquire_lock("dashboard:market-indices:refresh", token, LOCK_TTL_MS)
    if acquired is False:
      return False
    try:
      cached = await self.get_cached()
      symbols = [item.symbol for item in DASHBOARD_INDICES]
      rows = await self._source.get_snapshots(symbols, asset_type="indices")
      by_symbol = {str(row.get("symbol")): row for row in rows if row.get("symbol")}
      sparklines, refreshed_sparklines = await self._load_sparklines(cached)
      indices = [
        self._serialize(item, by_symbol.get(item.symbol), sparklines.get(item.symbol, []))
        for item in DASHBOARD_INDICES
      ]
      await self._cache.set(
        CACHE_KEY,
        {
          "indices": indices,
          "updated_at": datetime.now(timezone.utc).isoformat(),
          "sparklines_updated_at": (
            datetime.now(timezone.utc).isoformat() if refreshed_sparklines
            else cached.get("sparklines_updated_at") if cached else None
          ),
        },
        ttl=CACHE_TTL_SECONDS,
      )
      return True
    except Exception:
      logger.exception("dashboard_index_cache.refresh_failed")
      return False
    finally:
      if acquired:
        await self._cache.release_lock("dashboard:market-indices:refresh", token)

  async def _load_sparklines(
    self, cached: dict[str, Any] | None,
  ) -> tuple[dict[str, list[dict[str, Any]]], bool]:
    if self._sparklines_are_fresh(cached):
      return self._cached_sparklines(cached), False
    since = (datetime.now(timezone.utc) - timedelta(days=3)).date().isoformat()
    rows = await asyncio.gather(
      *(self._source.get_intraday(item.symbol, "5min", from_date=since, is_index=True)
        for item in DASHBOARD_INDICES),
      return_exceptions=True,
    )
    sparklines = {
      item.symbol: self._sparkline(item, result if isinstance(result, list) else [])
      for item, result in zip(DASHBOARD_INDICES, rows)
    }
    return sparklines, True

  @staticmethod
  def _sparklines_are_fresh(cached: dict[str, Any] | None) -> bool:
    refreshed_at = cached.get("sparklines_updated_at") if cached else None
    if not isinstance(refreshed_at, str):
      return False
    try:
      timestamp = datetime.fromisoformat(refreshed_at)
    except ValueError:
      return False
    return datetime.now(timezone.utc) - timestamp.astimezone(timezone.utc) < timedelta(
      seconds=SPARKLINE_REFRESH_INTERVAL_SECONDS,
    )

  @staticmethod
  def _cached_sparklines(cached: dict[str, Any] | None) -> dict[str, list[dict[str, Any]]]:
    rows = cached.get("indices", []) if cached else []
    return {
      str(row.get("symbol")): row.get("sparkline", [])
      for row in rows
      if isinstance(row, dict) and isinstance(row.get("sparkline"), list)
    }

  @staticmethod
  def _sparkline(item: DashboardIndex, bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    zone = ZoneInfo(item.timezone_name)
    points = [
      (datetime.fromtimestamp(int(bar["time"]) / 1000, zone), float(bar["close"]))
      for bar in bars
      if isinstance(bar.get("time"), (int, float))
      and isinstance(bar.get("close"), (int, float))
      and math.isfinite(float(bar["close"]))
    ]
    if not points:
      return []
    latest_date = max(timestamp.date() for timestamp, _ in points)
    return [
      {"time": timestamp.strftime("%H:%M"), "val": round(value, 4)}
      for timestamp, value in points if timestamp.date() == latest_date
    ]

  async def _refresh_loop(self) -> None:
    while not self._shutdown_event.is_set():
      try:
        await asyncio.wait_for(
          self._shutdown_event.wait(), timeout=REFRESH_INTERVAL_SECONDS,
        )
        return
      except asyncio.TimeoutError:
        await self.refresh()

  async def _warm_then_refresh(self) -> None:
    await self.refresh()
    await self._refresh_loop()

  @staticmethod
  def _serialize(
    item: DashboardIndex,
    quote: dict[str, Any] | None,
    sparkline: list[dict[str, Any]],
  ) -> dict[str, Any]:
    return {
      "symbol": item.symbol,
      "name": item.name,
      "price": quote.get("price") if quote else None,
      "change": quote.get("change") if quote else None,
      "change_percent": quote.get("change_percent") if quote else None,
      "previous_close": quote.get("previous_close") if quote else None,
      "sparkline": sparkline,
    }
