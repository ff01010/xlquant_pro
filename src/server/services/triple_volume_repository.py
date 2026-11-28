"""Read the latest valid triple-volume setups from point-in-time market data."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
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
from src.server.services.triple_volume_strategy import (
  TRIPLE_VOLUME_REQUIRED_HISTORY,
  TripleVolumeBar,
  TripleVolumeCandidate,
  build_candidate,
  is_triple_volume_signal,
)

_DISPLAY_TRADING_DAYS = 7
_HISTORY_TRADING_DAYS = _DISPLAY_TRADING_DAYS + TRIPLE_VOLUME_REQUIRED_HISTORY - 1


class TripleVolumeRepository:
  def __init__(self) -> None:
    self._kwargs = {
      "host": ASHARE_DB_HOST,
      "port": ASHARE_DB_PORT,
      "dbname": ASHARE_DB_NAME,
      "user": ASHARE_DB_USER,
      "password": ASHARE_DB_PASSWORD,
      "row_factory": dict_row,
    }

  async def recent_candidates(self) -> dict[str, Any]:
    dates = await self._trade_dates(_HISTORY_TRADING_DAYS)
    if len(dates) < _HISTORY_TRADING_DAYS:
      return {"as_of_date": None, "window_start": None, "trading_days": [], "candidates": []}
    rows = await self._fetchall(_RECENT_BARS_SQL, (dates[0], dates[-1]))
    candidates = _build_recent_candidates(rows, dates)
    display_dates = dates[-_DISPLAY_TRADING_DAYS:]
    return {
      "as_of_date": dates[-1],
      "window_start": display_dates[0],
      "trading_days": display_dates,
      "candidates": [_serialize(item) for item in candidates],
    }

  async def _trade_dates(self, limit: int) -> list[date]:
    rows = await self._fetchall(_RECENT_TRADE_DATES_SQL, (limit,))
    return [row["trade_date"] for row in reversed(rows)]

  async def _fetchall(
    self,
    query: str,
    params: tuple[Any, ...],
  ) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())


def _build_recent_candidates(
  rows: list[dict[str, Any]],
  dates: list[date],
) -> list[TripleVolumeCandidate]:
  by_stock: dict[str, list[dict[str, Any]]] = defaultdict(list)
  for row in rows:
    by_stock[str(row["stock_code"])].append(row)
  date_position = {trade_date: index for index, trade_date in enumerate(dates)}
  candidates: list[TripleVolumeCandidate] = []
  for stock_rows in by_stock.values():
    by_date = {row["trade_date"]: row for row in stock_rows}
    if any(trade_date not in by_date for trade_date in dates):
      continue
    bars = {trade_date: _bar(by_date[trade_date]) for trade_date in dates}
    for signal_date in reversed(dates[-_DISPLAY_TRADING_DAYS:]):
      signal_position = date_position[signal_date]
      if signal_position < TRIPLE_VOLUME_REQUIRED_HISTORY - 1:
        continue
      previous = bars[dates[signal_position - 1]]
      signal = bars[signal_date]
      history_start = signal_position - TRIPLE_VOLUME_REQUIRED_HISTORY + 1
      signal_history = tuple(
        bars[trade_date]
        for trade_date in dates[history_start:signal_position + 1]
      )
      if not is_triple_volume_signal(signal, previous, signal_history):
        continue
      path_dates = dates[signal_position:]
      path = tuple(bars[trade_date] for trade_date in path_dates)
      row = by_date[signal_date]
      candidate = build_candidate(
        str(row["stock_code"]),
        str(row["stock_name"]),
        row["industry"],
        previous,
        path,
        signal_history,
      )
      if candidate is not None:
        candidates.append(candidate)
        break
  return sorted(candidates, key=lambda item: (item.signal_date, item.volume_ratio), reverse=True)


def _bar(row: dict[str, Any]) -> TripleVolumeBar:
  return TripleVolumeBar(
    trade_date=row["trade_date"],
    open=float(row["open"] or 0),
    high=float(row["high"] or 0),
    low=float(row["low"] or 0),
    close=float(row["close"] or 0),
    pre_close=float(row["pre_close"] or 0),
    volume=float(row["volume"] or 0),
    adjustment_factor=float(row["cumulative_dr"] or 0),
    suspended=bool(row["is_suspended"]),
    is_st=bool(row["is_st"]),
    tradeable=bool(row["is_tradeable"]) and row["cumulative_dr"] is not None,
  )


def _serialize(candidate: TripleVolumeCandidate) -> dict[str, Any]:
  return {
    "stock_code": candidate.stock_code,
    "stock_name": candidate.stock_name,
    "industry": candidate.industry,
    "signal_date": candidate.signal_date,
    "previous_trade_date": candidate.previous_trade_date,
    "as_of_date": candidate.as_of_date,
    "trading_day_age": candidate.trading_day_age,
    "volume_ratio": round(candidate.volume_ratio, 4),
    "five_day_average_volume_ratio": round(candidate.five_day_average_volume_ratio, 4),
    "consolidation_range_ratio": round(candidate.consolidation_range_ratio, 6),
    "consolidation_slope_per_day": round(candidate.consolidation_slope_per_day, 6),
    "consolidation_atr_ratio": round(candidate.consolidation_atr_ratio, 6),
    "consolidation_volume_ratio_5_to_20": round(
      candidate.consolidation_volume_ratio_5_to_20,
      6,
    ),
    "signal_open": candidate.signal_open,
    "signal_high": candidate.signal_high,
    "signal_low": candidate.signal_low,
    "signal_close": candidate.signal_close,
    "signal_limit_up": candidate.signal_limit_up,
    "latest_close": candidate.latest_close,
    "support_distance": round(candidate.support_distance, 6),
    "signal_return": round(candidate.signal_return, 6),
    "phase": candidate.phase.value,
    "base_position_ratio": candidate.base_position_ratio,
    "reserve_position_ratio": candidate.reserve_position_ratio,
  }


_RECENT_TRADE_DATES_SQL = """SELECT trade_date
FROM market.dim_trade_calendar
WHERE is_open
  AND trade_date <= (SELECT MAX(trade_date) FROM market.raw_daily_price)
ORDER BY trade_date DESC
LIMIT %s"""

_RECENT_BARS_SQL = """SELECT
  price.stock_code,stock.stock_name,stock.industry,price.trade_date,
  price.open,price.high,price.low,price.close,price.pre_close,price.volume,
  factor.cumulative_dr,
  (COALESCE(price.is_suspended,false)
    OR (price.open=0 AND price.high=0 AND price.low=0 AND price.volume=0
      AND price.amount=0 AND price.close=price.pre_close AND price.pre_close>0)
    OR (price.open=0 AND price.high=0 AND price.low=0 AND price.close=0
      AND price.volume=0 AND price.amount=0)) AS is_suspended,
  (st.stock_code IS NOT NULL) AS is_st,
  EXISTS (
    SELECT 1 FROM market.stock_instrument_period AS instrument
    WHERE instrument.stock_code=price.stock_code
      AND instrument.listing_date<=price.trade_date
      AND (instrument.delist_date IS NULL OR price.trade_date<instrument.delist_date)
      AND (instrument.suspension_date IS NULL OR price.trade_date<instrument.suspension_date)
  ) AS is_tradeable
FROM market.raw_daily_price AS price
JOIN market.dim_stock AS stock ON stock.stock_code=price.stock_code
LEFT JOIN market.stock_st_daily AS st ON st.stock_code=price.stock_code
  AND st.trade_date=price.trade_date AND st.data_source='qmt'
LEFT JOIN market.stock_adjustment_factor_daily AS factor
  ON factor.stock_code=price.stock_code AND factor.trade_date=price.trade_date
WHERE price.trade_date>=%s AND price.trade_date<=%s
  AND NOT (
    price.stock_code LIKE '%%.BJ'
    OR price.stock_code LIKE '300%%.SZ'
    OR price.stock_code LIKE '301%%.SZ'
    OR price.stock_code LIKE '688%%.SH'
    OR price.stock_code LIKE '689%%.SH'
  )
ORDER BY price.stock_code,price.trade_date"""
