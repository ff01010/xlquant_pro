"""Incrementally supplement local research-pool daily bars from AkShare."""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)
from src.data_client.akshare.data_source import AkshareDataSource
from src.server.services.ashare_research_service import DEFAULT_RESEARCH_POOL_NAME

logger = logging.getLogger(__name__)
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


class ResearchPoolSyncError(RuntimeError):
  """Raised when one or more pool symbols could not be supplemented."""

  def __init__(self, message: str, result: dict[str, Any]) -> None:
    super().__init__(message)
    self.result = result


class ResearchPoolDailySyncService:
  """Write only newly available AkShare daily bars for the active research pool."""

  def __init__(self, pool_name: str = DEFAULT_RESEARCH_POOL_NAME) -> None:
    self._pool_name = pool_name
    self._read_connect_kwargs = {
      "host": ASHARE_DB_HOST,
      "port": ASHARE_DB_PORT,
      "dbname": ASHARE_DB_NAME,
      "user": ASHARE_DB_USER,
      "password": ASHARE_DB_PASSWORD,
      "options": "-c default_transaction_read_only=on",
      "row_factory": dict_row,
    }
    self._write_connect_kwargs = {
      key: value for key, value in self._read_connect_kwargs.items() if key != "options"
    }
    self._source = AkshareDataSource()

  async def sync(self) -> dict[str, Any]:
    """Fetch missing bars up to the latest known open trading day."""
    target_date = await self._latest_open_date()
    stocks = await self._active_pool_stocks()
    result: dict[str, Any] = {
      "task": "ashare_research_pool_daily_sync",
      "pool_name": self._pool_name,
      "target_trade_date": target_date.isoformat() if target_date else None,
      "stock_count": len(stocks),
      "updated_stocks": 0,
      "inserted_bars": 0,
      "skipped_stocks": 0,
      "warnings": [],
      "errors": [],
      "stocks": [],
    }
    if target_date is None:
      result["warnings"].append("本地交易日历没有可用交易日，未发起数据抓取")
      return result

    for stock_code in stocks:
      await self._sync_stock(stock_code, target_date, result)

    if result["errors"]:
      raise ResearchPoolSyncError("研究池日线补充存在失败标的", result)
    return result

  async def _sync_stock(
    self,
    stock_code: str,
    target_date: date,
    result: dict[str, Any],
  ) -> None:
    latest_date, latest_close = await self._latest_bar(stock_code)
    if latest_date and latest_date >= target_date:
      result["skipped_stocks"] += 1
      result["stocks"].append({"symbol": stock_code, "status": "up_to_date"})
      return

    start_date = (latest_date + timedelta(days=1)) if latest_date else target_date
    try:
      bars = await self._fetch_daily_with_retry(stock_code, start_date, target_date)
      records = self._records(stock_code, bars, latest_close, target_date)
      if not records:
        result["warnings"].append(f"{stock_code} 未返回 {start_date} 至 {target_date} 的日线")
        result["stocks"].append({"symbol": stock_code, "status": "no_data"})
        return
      await self._upsert_records(records)
    except Exception as error:
      logger.exception("Research-pool daily sync failed | symbol=%s", stock_code)
      result["errors"].append({"symbol": stock_code, "error": str(error)[:300]})
      result["stocks"].append({"symbol": stock_code, "status": "failed"})
      return

    result["updated_stocks"] += 1
    result["inserted_bars"] += len(records)
    result["stocks"].append({"symbol": stock_code, "status": "updated", "bars": len(records)})

  async def _fetch_daily_with_retry(
    self,
    stock_code: str,
    start_date: date,
    target_date: date,
  ) -> list[dict[str, Any]]:
    """Retry transient Eastmoney disconnects without treating them as data gaps."""
    for attempt in range(3):
      try:
        return await self._source.get_daily(
          stock_code,
          from_date=start_date.isoformat(),
          to_date=target_date.isoformat(),
        )
      except Exception:
        if attempt == 2:
          raise
        await asyncio.sleep(2 * (attempt + 1))
    return []

  async def _active_pool_stocks(self) -> list[str]:
    rows = await self._fetchall(
      """
      SELECT DISTINCT stock_code
      FROM market.stock_pool
      WHERE pool_name = %s
        AND (start_date IS NULL OR start_date <= current_date)
        AND (end_date IS NULL OR end_date >= current_date)
      ORDER BY stock_code
      """,
      (self._pool_name,),
    )
    return [str(row["stock_code"]) for row in rows]

  async def _latest_open_date(self) -> date | None:
    now = datetime.now(_SHANGHAI_TZ)
    if now.weekday() < 5 and now.time().hour >= 15:
      return now.date()
    rows = await self._fetchall(
      """
      SELECT max(trade_date) AS trade_date
      FROM market.dim_trade_calendar
      WHERE is_open = true AND trade_date <= current_date
      """,
      (),
    )
    return rows[0]["trade_date"] if rows else None

  async def _latest_bar(self, stock_code: str) -> tuple[date | None, float | None]:
    rows = await self._fetchall(
      """
      SELECT trade_date, close
      FROM market.raw_daily_price
      WHERE stock_code = %s
      ORDER BY trade_date DESC
      LIMIT 1
      """,
      (stock_code,),
    )
    if not rows:
      return None, None
    return rows[0]["trade_date"], self._number(rows[0]["close"])

  def _records(
    self,
    stock_code: str,
    bars: list[dict[str, Any]],
    latest_close: float | None,
    target_date: date,
  ) -> list[tuple[Any, ...]]:
    previous_close = latest_close
    records: list[tuple[Any, ...]] = []
    for bar in bars:
      trade_date = datetime.fromtimestamp(bar["time"] / 1000, _SHANGHAI_TZ).date()
      if trade_date > target_date:
        continue
      close = self._number(bar.get("close"))
      change_amount = close - previous_close if close is not None and previous_close is not None else None
      pct_change = (change_amount / previous_close * 100) if change_amount is not None and previous_close else None
      records.append((
        stock_code,
        trade_date,
        self._number(bar.get("open")),
        self._number(bar.get("high")),
        self._number(bar.get("low")),
        close,
        previous_close,
        change_amount,
        pct_change,
        self._number(bar.get("volume")),
        self._number(bar.get("amount")),
        "akshare",
      ))
      previous_close = close if close is not None else previous_close
    return records

  async def _fetchall(
    self,
    query: str,
    params: tuple[Any, ...],
  ) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._read_connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())

  async def _upsert_records(self, records: list[tuple[Any, ...]]) -> None:
    async with await AsyncConnection.connect(**self._write_connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.executemany(
          """
          INSERT INTO market.raw_daily_price (
            stock_code, trade_date, open, high, low, close, pre_close,
            change_amount, pct_chg, volume, amount, data_source
          ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
          ON CONFLICT (stock_code, trade_date) DO UPDATE SET
            open = EXCLUDED.open,
            high = EXCLUDED.high,
            low = EXCLUDED.low,
            close = EXCLUDED.close,
            pre_close = EXCLUDED.pre_close,
            change_amount = EXCLUDED.change_amount,
            pct_chg = EXCLUDED.pct_chg,
            volume = EXCLUDED.volume,
            amount = EXCLUDED.amount,
            data_source = EXCLUDED.data_source,
            updated_at = CURRENT_TIMESTAMP
          """,
          records,
        )
      await connection.commit()

  @staticmethod
  def _number(value: Any) -> float | None:
    return float(value) if value is not None else None
