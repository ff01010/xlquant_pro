"""Load immutable A-share and overseas index context for project forecasts."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)
from src.server.database.forecast_midday_snapshots import MiddaySnapshot
from src.server.models.ashare_research import ForecastMarketContext, ForecastMarketIndex

ASHARE_INDICES = {
  "000001.SH": "上证综指",
  "399001.SZ": "深证成指",
  "399006.SZ": "创业板指",
  "000300.SH": "沪深 300",
  "000688.SH": "科创 50",
}
_OVERSEAS_INDICES = {
  "SOXX": "费城半导体 ETF（SOXX）",
  "^KS11": "韩国 KOSPI",
  "^N225": "日经 225",
}


class ForecastMarketContextService:
  """Read one frozen market context without changing local market data."""

  def __init__(self) -> None:
    self._connect_kwargs = {
      "host": ASHARE_DB_HOST,
      "port": ASHARE_DB_PORT,
      "dbname": ASHARE_DB_NAME,
      "user": ASHARE_DB_USER,
      "password": ASHARE_DB_PASSWORD,
      "row_factory": dict_row,
    }

  async def read(
    self,
    target_date: str,
    *,
    ashare_date: date | None = None,
    cutoff_at: datetime | None = None,
    midday_snapshots: dict[str, MiddaySnapshot] | None = None,
  ) -> ForecastMarketContext:
    """Return the index inputs shared by all symbols in one prediction run."""

    target = date.fromisoformat(target_date)
    ashare_rows, overseas_rows = await asyncio.gather(
      self._fetch_ashare(ashare_date or target),
      self._fetch_overseas(target, cutoff_at),
    )
    ashare = [self._ashare_item(row) for row in ashare_rows]
    if midday_snapshots is not None:
      prior_close = {item.code: item.close for item in ashare}
      ashare = [
        self._midday_item(midday_snapshots[code], prior_close.get(code))
        for code in ASHARE_INDICES if code in midday_snapshots
      ]
    overseas = [self._overseas_item(row) for row in overseas_rows]
    available = {item.code for item in [*ashare, *overseas]}
    expected = {**ASHARE_INDICES, **_OVERSEAS_INDICES}
    return ForecastMarketContext(
      target_date=target_date,
      ashare_indices=ashare,
      overseas_indices=overseas,
      missing_indices=[expected[code] for code in expected if code not in available],
    )

  async def _fetch_ashare(self, target_date: date) -> list[dict[str, Any]]:
    query = """
      SELECT index_code, trade_date, close, pre_close, change_amount, pct_chg,
             volume, updated_at, data_source
      FROM market.raw_daily_index
      WHERE trade_date = %s AND index_code = ANY(%s)
      ORDER BY index_code
    """
    return await self._fetchall(query, (target_date, list(ASHARE_INDICES)))

  async def _fetch_overseas(
    self, target_date: date, cutoff_at: datetime | None,
  ) -> list[dict[str, Any]]:
    query = """
      SELECT DISTINCT ON (index_code)
        index_code, scheduled_at, captured_at, price, previous_close,
        change_amount, pct_chg, volume, data_source
      FROM market.raw_index_snapshot
      WHERE index_code = ANY(%s) AND status = 'success'
        AND (scheduled_at AT TIME ZONE 'Asia/Shanghai')::date <= %s
        AND (%s::timestamptz IS NULL OR (scheduled_at <= %s AND captured_at <= %s))
      ORDER BY index_code, scheduled_at DESC, captured_at DESC
    """
    return await self._fetchall(query, (list(_OVERSEAS_INDICES), target_date, cutoff_at, cutoff_at, cutoff_at))

  async def _fetchall(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())

  def _ashare_item(self, row: dict[str, Any]) -> ForecastMarketIndex:
    return ForecastMarketIndex(
      code=row["index_code"],
      name=ASHARE_INDICES[row["index_code"]],
      trade_date=row["trade_date"].isoformat(),
      captured_at=row["updated_at"].isoformat(),
      close=_number(row["close"]),
      previous_close=_number(row["pre_close"]),
      change_amount=_number(row["change_amount"]),
      pct_chg=_number(row["pct_chg"]),
      volume=_number(row["volume"]),
      data_source=row["data_source"],
    )

  def _midday_item(self, snapshot: MiddaySnapshot, previous_close: float | None) -> ForecastMarketIndex:
    close = snapshot.morning_bar.close
    change = close - previous_close if previous_close and previous_close > 0 else None
    return ForecastMarketIndex(
      code=snapshot.symbol,
      name=ASHARE_INDICES[snapshot.symbol],
      trade_date=snapshot.cutoff_at.date().isoformat(),
      captured_at=snapshot.cutoff_at.isoformat(),
      open=snapshot.morning_bar.open,
      high=snapshot.morning_bar.high,
      low=snapshot.morning_bar.low,
      morning_price_basis=snapshot.morning_bar.price_basis,
      close=close,
      previous_close=previous_close,
      change_amount=change,
      pct_chg=change / previous_close * 100 if change is not None and previous_close else None,
      data_source=snapshot.data_source,
    )

  def _overseas_item(self, row: dict[str, Any]) -> ForecastMarketIndex:
    return ForecastMarketIndex(
      code=row["index_code"],
      name=_OVERSEAS_INDICES[row["index_code"]],
      trade_date=row["scheduled_at"].astimezone().date().isoformat(),
      captured_at=row["captured_at"].isoformat(),
      close=_number(row["price"]),
      previous_close=_number(row["previous_close"]),
      change_amount=_number(row["change_amount"]),
      pct_chg=_number(row["pct_chg"]),
      volume=_number(row["volume"]),
      data_source=row["data_source"],
    )


def _number(value: object) -> float | None:
  return float(value) if value is not None else None
