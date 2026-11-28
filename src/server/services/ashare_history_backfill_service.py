"""Controlled recovery of missing local A-share daily history."""

from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from typing import Any

from src.server.services.ashare_data_sync_service import AshareDataWriter, SinaDailySource

logger = logging.getLogger(__name__)

_LOOKBACK_DAYS = 500
_CONCURRENCY = 3


class AshareHistoryBackfillService:
  """Backfill only symbols below the minimum history requirement."""

  def __init__(self) -> None:
    self._source = SinaDailySource()
    self._writer = AshareDataWriter()

  async def run(
    self,
    minimum_days: int = 250,
    target_date: date | None = None,
    exchanges: tuple[str, ...] = ('SH', 'SZ', 'BJ'),
    max_symbols: int | None = None,
  ) -> dict[str, Any]:
    if minimum_days < 1:
      raise ValueError('minimum_days must be positive')
    if not exchanges or any(exchange not in {'SH', 'SZ', 'BJ'} for exchange in exchanges):
      raise ValueError('exchanges must contain only SH, SZ, or BJ')
    if max_symbols is not None and max_symbols < 1:
      raise ValueError('max_symbols must be positive')
    as_of = target_date or date.today()
    master_count = await self._writer.upsert_stock_masters(await self._source.stock_masters())
    symbols = await self._writer.stocks_below_history(minimum_days, exchanges, max_symbols)
    result: dict[str, Any] = {
      'target_date': as_of.isoformat(), 'minimum_days': minimum_days,
      'exchanges': list(exchanges), 'master_rows': master_count, 'target_count': len(symbols),
      'updated_symbols': 0, 'upserted_bars': 0, 'no_data': [], 'failures': [],
    }
    semaphore = asyncio.Semaphore(_CONCURRENCY)
    for chunk in _chunks(symbols, _CONCURRENCY * 4):
      outcomes = await asyncio.gather(*[
        self._backfill_symbol(symbol, as_of, semaphore) for symbol in chunk
      ])
      self._record_outcomes(result, outcomes)
    return result

  async def _backfill_symbol(
    self,
    symbol: str,
    target_date: date,
    semaphore: asyncio.Semaphore,
  ) -> tuple[str, int, str | None]:
    start_date = target_date - timedelta(days=_LOOKBACK_DAYS)
    try:
      async with semaphore:
        bars = await self._history_with_retry(symbol, start_date, target_date)
      if not bars:
        return symbol, 0, 'no_data'
      return symbol, await self._writer.upsert_stock_bars(bars), None
    except Exception as error:
      logger.exception('A-share history backfill failed | symbol=%s', symbol)
      return symbol, 0, type(error).__name__

  async def _history_with_retry(self, symbol: str, start_date: date, target_date: date) -> list[Any]:
    for attempt in range(3):
      try:
        return await self._source.history_bars(symbol, start_date, target_date)
      except Exception:
        if attempt == 2:
          raise
        await asyncio.sleep(2 * (attempt + 1))
    return []

  @staticmethod
  def _record_outcomes(result: dict[str, Any], outcomes: list[tuple[str, int, str | None]]) -> None:
    for symbol, count, error in outcomes:
      if error == 'no_data':
        result['no_data'].append(symbol)
      elif error is not None:
        result['failures'].append({'symbol': symbol, 'error': error})
      else:
        result['updated_symbols'] += 1
        result['upserted_bars'] += count


def _chunks(items: list[str], size: int) -> list[list[str]]:
  return [items[index:index + size] for index in range(0, len(items), size)]
