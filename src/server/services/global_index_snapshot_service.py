"""Scheduled global-index snapshots persisted in the local market database."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)
from src.data_client.yfinance.data_source import YFinanceDataSource
from src.utils.cache.redis_cache import RedisCacheClient, get_cache_client

logger = logging.getLogger(__name__)

SHANGHAI = ZoneInfo("Asia/Shanghai")
LATEST_CACHE_TTL_SECONDS = 48 * 60 * 60
MAX_ATTEMPTS = 2


@dataclass(frozen=True)
class SnapshotJob:
  """One small, rate-limited scheduled provider request."""

  name: str
  scheduled_time: time
  market_phase: str
  symbols: tuple[str, ...]
  asset_type: str


SCHEDULED_JOBS: tuple[SnapshotJob, ...] = (
  SnapshotJob("us_close", time(4, 0), "after_us_close", ("SOXX",), "stocks"),
  SnapshotJob("asia_open", time(8, 30), "asia_open", ("^N225", "^KS11"), "indices"),
  SnapshotJob("hk_pre_open", time(9, 15), "pre_open", ("^HSI", "^HSTECH"), "indices"),
)


class GlobalIndexSnapshotService:
  """Collect and preserve scheduled global-index quotes without replacing history."""

  _instance: GlobalIndexSnapshotService | None = None

  @classmethod
  def get_instance(cls) -> GlobalIndexSnapshotService:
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
    self._connect_kwargs = {
      "host": ASHARE_DB_HOST,
      "port": ASHARE_DB_PORT,
      "dbname": ASHARE_DB_NAME,
      "user": ASHARE_DB_USER,
      "password": ASHARE_DB_PASSWORD,
      "row_factory": dict_row,
    }

  async def start(self) -> None:
    """Create the append-only store and start the Shanghai-time scheduler."""
    await self.ensure_schema()
    self._shutdown_event.clear()
    self._task = asyncio.create_task(self._schedule_loop(), name="global_index_snapshots")
    next_job = self._next_job(datetime.now(SHANGHAI))
    logger.info(
      "[GLOBAL_INDEX] started; next job=%s at %s Shanghai time",
      next_job[1].name,
      next_job[0].isoformat(),
    )

  async def stop(self) -> None:
    """Stop the scheduler without cancelling an in-flight database commit."""
    self._shutdown_event.set()
    if self._task and not self._task.done():
      self._task.cancel()
      try:
        await self._task
      except asyncio.CancelledError:
        pass
    logger.info("[GLOBAL_INDEX] stopped")

  async def ensure_schema(self) -> None:
    """Provision the only extra table needed for immutable timed snapshots."""
    statements = (
      """
      CREATE TABLE IF NOT EXISTS market.raw_index_snapshot (
        snapshot_id uuid PRIMARY KEY,
        index_code text NOT NULL,
        scheduled_at timestamptz NOT NULL,
        captured_at timestamptz NOT NULL,
        as_of timestamptz,
        market_phase text NOT NULL,
        price numeric,
        previous_close numeric,
        change_amount numeric,
        pct_chg numeric,
        open numeric,
        high numeric,
        low numeric,
        volume numeric,
        data_source text NOT NULL,
        status text NOT NULL CHECK (status IN ('success', 'failed')),
        error_message text,
        raw_payload jsonb,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (index_code, scheduled_at)
      )
      """,
      """
      CREATE INDEX IF NOT EXISTS idx_raw_index_snapshot_lookup
      ON market.raw_index_snapshot (index_code, captured_at DESC)
      """,
    )
    async with await AsyncConnection.connect(**self._connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        for statement in statements:
          await cursor.execute(statement)
      await connection.commit()

  async def collect_job(self, job: SnapshotJob, scheduled_at: datetime) -> int:
    """Fetch one scheduled batch, append outcomes, and cache successful quotes."""
    token = uuid4().hex
    lock_key = f"global-index-snapshot-lock:{job.name}:{scheduled_at.date().isoformat()}"
    acquired = await self._cache.acquire_lock(lock_key, token, 15 * 60 * 1000)
    if acquired is False:
      logger.info("[GLOBAL_INDEX] skipped duplicate job=%s", job.name)
      return 0
    try:
      quotes, failures = await self._fetch_with_retry(job.symbols, job.asset_type)
      captured_at = datetime.now(SHANGHAI)
      written = 0
      for symbol in job.symbols:
        quote = quotes.get(symbol)
        error = failures.get(symbol)
        inserted = await self._append_snapshot(
          symbol=symbol,
          scheduled_at=scheduled_at,
          captured_at=captured_at,
          market_phase=job.market_phase,
          quote=quote,
          error=error,
        )
        written += int(inserted)
        if quote is not None:
          await self._cache_latest(symbol, job.market_phase, captured_at, quote)
      logger.info("[GLOBAL_INDEX] job=%s appended=%d", job.name, written)
      return written
    finally:
      if acquired:
        await self._cache.release_lock(lock_key, token)

  async def _fetch_with_retry(
    self, symbols: tuple[str, ...],
    asset_type: str,
  ) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    pending = list(symbols)
    quotes: dict[str, dict[str, Any]] = {}
    failures: dict[str, str] = {}
    for attempt in range(MAX_ATTEMPTS):
      try:
        rows = await self._source.get_snapshots(pending, asset_type=asset_type)
      except Exception as error:
        rows = []
        message = f"Yahoo Finance request failed: {type(error).__name__}"
        failures.update({symbol: message for symbol in pending})
      else:
        received = {str(row.get("symbol")): row for row in rows if row.get("symbol")}
        for symbol in pending:
          if symbol in received:
            quotes[symbol] = received[symbol]
            failures.pop(symbol, None)
          else:
            failures[symbol] = "Yahoo Finance returned no valid quote"
      pending = [symbol for symbol in pending if symbol not in quotes]
      if not pending or attempt == MAX_ATTEMPTS - 1:
        break
      await asyncio.sleep(2 ** attempt)
    return quotes, failures

  async def _append_snapshot(
    self,
    *,
    symbol: str,
    scheduled_at: datetime,
    captured_at: datetime,
    market_phase: str,
    quote: dict[str, Any] | None,
    error: str | None,
  ) -> bool:
    status = "success" if quote is not None else "failed"
    query = """
      INSERT INTO market.raw_index_snapshot (
        snapshot_id, index_code, scheduled_at, captured_at, as_of, market_phase,
        price, previous_close, change_amount, pct_chg, open, high, low, volume,
        data_source, status, error_message, raw_payload
      ) VALUES (
        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
        'yfinance', %s, %s, %s
      ) ON CONFLICT (index_code, scheduled_at) DO NOTHING
      RETURNING snapshot_id
    """
    params = (
      uuid4(), symbol, scheduled_at, captured_at, None, market_phase,
      _number(quote, "price"), _number(quote, "previous_close"),
      _number(quote, "change"), _number(quote, "change_percent"),
      _number(quote, "open"), _number(quote, "high"), _number(quote, "low"),
      _number(quote, "volume"), status, error, Jsonb(quote or {}),
    )
    async with await AsyncConnection.connect(**self._connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        inserted = await cursor.fetchone()
      await connection.commit()
    return inserted is not None

  async def _cache_latest(
    self,
    symbol: str,
    market_phase: str,
    captured_at: datetime,
    quote: dict[str, Any],
  ) -> None:
    await self._cache.set(
      f"global-index:latest:{symbol}",
      {
        "index_code": symbol,
        "market_phase": market_phase,
        "captured_at": captured_at.isoformat(),
        "data_source": "yfinance",
        "quote": quote,
      },
      ttl=LATEST_CACHE_TTL_SECONDS,
    )

  async def _schedule_loop(self) -> None:
    while not self._shutdown_event.is_set():
      run_at, job = self._next_job(datetime.now(SHANGHAI))
      stopped = await self._sleep_until_or_stop(run_at)
      if stopped:
        return
      try:
        await self.collect_job(job, run_at)
      except Exception:
        logger.exception("[GLOBAL_INDEX] job failed: %s", job.name)

  async def _sleep_until_or_stop(self, target: datetime) -> bool:
    wait_seconds = max((target - datetime.now(SHANGHAI)).total_seconds(), 0)
    try:
      await asyncio.wait_for(self._shutdown_event.wait(), timeout=wait_seconds)
      return True
    except asyncio.TimeoutError:
      return False

  def _next_job(self, now: datetime) -> tuple[datetime, SnapshotJob]:
    for offset in range(8):
      candidate = now.date() + timedelta(days=offset)
      if candidate.weekday() >= 5:
        continue
      for job in SCHEDULED_JOBS:
        run_at = datetime.combine(candidate, job.scheduled_time, tzinfo=SHANGHAI)
        if run_at > now:
          return run_at, job
    raise RuntimeError("Unable to calculate the next global-index snapshot job")


def _number(quote: dict[str, Any] | None, field: str) -> float | None:
  value = quote.get(field) if quote else None
  return float(value) if value is not None else None
