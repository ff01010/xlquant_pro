"""Read validated net-profit-gap strategy research results."""

from __future__ import annotations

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


class NetProfitGapRepository:
  def __init__(self) -> None:
    self._kwargs = {
      "host": ASHARE_DB_HOST,
      "port": ASHARE_DB_PORT,
      "dbname": ASHARE_DB_NAME,
      "user": ASHARE_DB_USER,
      "password": ASHARE_DB_PASSWORD,
      "row_factory": dict_row,
    }

  async def latest_run(self) -> dict[str, Any] | None:
    rows = await self._fetchall(_LATEST_RUN_SQL, ())
    return rows[0] if rows else None

  async def overview_variants(self, run_id: str, recommended: str) -> list[dict[str, Any]]:
    return await self._fetchall(
      _OVERVIEW_VARIANTS_SQL,
      (run_id, recommended, run_id, recommended),
    )

  async def variants(
    self,
    run_id: str,
    group: str,
    limit: int,
  ) -> list[dict[str, Any]]:
    prefix = "signal__%" if group == "signal" else f"{group}__%"
    return await self._fetchall(_VARIANTS_SQL, (run_id, prefix, limit))

  async def windows(self, run_id: str, variant_key: str) -> list[dict[str, Any]]:
    return await self._fetchall(_WINDOWS_SQL, (run_id, variant_key))

  async def nav(self, run_id: str, variant_key: str) -> list[dict[str, Any]]:
    return await self._fetchall(_NAV_SQL, (run_id, variant_key))

  async def signals(
    self,
    run_id: str,
    variant_key: str,
    reaction_date: date | None,
    limit: int,
  ) -> tuple[date | None, list[dict[str, Any]]]:
    resolved_date = reaction_date or await self._latest_signal_date(run_id, variant_key)
    if resolved_date is None:
      return None, []
    rows = await self._fetchall(_SIGNALS_SQL, (run_id, variant_key, resolved_date, limit))
    return resolved_date, rows

  async def trades(
    self,
    run_id: str,
    variant_key: str,
    limit: int,
  ) -> list[dict[str, Any]]:
    return await self._fetchall(_TRADES_SQL, (run_id, variant_key, limit))

  async def coverage(self) -> list[dict[str, Any]]:
    return await self._fetchall(_COVERAGE_SQL, ())

  async def snapshots(self, limit: int) -> list[dict[str, Any]]:
    return await self._fetchall(_SNAPSHOTS_SQL, (limit,))

  async def _latest_signal_date(self, run_id: str, variant_key: str) -> date | None:
    rows = await self._fetchall(_LATEST_SIGNAL_DATE_SQL, (run_id, variant_key))
    return rows[0]["reaction_date"] if rows else None

  async def _fetchall(
    self,
    query: str,
    params: tuple[Any, ...],
  ) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())


_LATEST_RUN_SQL = """SELECT research_run_id,strategy_version,start_date,end_date,status,
  methodology,recommended_variant,completed_at
FROM model.net_profit_gap_research_run
WHERE status='completed' AND recommended_variant IS NOT NULL
ORDER BY completed_at DESC LIMIT 1"""

_OVERVIEW_VARIANTS_SQL = """SELECT variant_key,variant_parameters,signal_count,trade_count,
  win_rate,average_trade_return,median_trade_return,cumulative_return,annualized_return,
  benchmark_return,excess_return,maximum_drawdown,annualized_volatility,sharpe_ratio,
  average_holding_days,total_trading_cost,positive_window_count,test_window_count,
  event_outcomes,assessment_status,assessment_reason
FROM model.net_profit_gap_variant_result
WHERE research_run_id=%s AND (
  variant_key=%s OR variant_key='article_baseline' OR
  variant_key IN (
    SELECT DISTINCT ON (split_part(variant_key,'__',1)) variant_key
    FROM model.net_profit_gap_variant_result
    WHERE research_run_id=%s AND variant_key NOT LIKE 'signal%%'
    ORDER BY split_part(variant_key,'__',1),sharpe_ratio DESC NULLS LAST
  )
)
ORDER BY CASE WHEN variant_key=%s THEN 0 WHEN variant_key='article_baseline' THEN 1 ELSE 2 END,
  sharpe_ratio DESC NULLS LAST"""

_VARIANTS_SQL = """SELECT variant_key,variant_parameters,signal_count,trade_count,
  win_rate,average_trade_return,median_trade_return,cumulative_return,annualized_return,
  benchmark_return,excess_return,maximum_drawdown,annualized_volatility,sharpe_ratio,
  average_holding_days,total_trading_cost,positive_window_count,test_window_count,
  event_outcomes,assessment_status,assessment_reason
FROM model.net_profit_gap_variant_result
WHERE research_run_id=%s AND variant_key LIKE %s
ORDER BY CASE WHEN variant_key LIKE 'signal%%'
  THEN (event_outcomes->'20'->'excess'->>'median')::numeric
  ELSE sharpe_ratio END DESC NULLS LAST
LIMIT %s"""

_WINDOWS_SQL = """SELECT window_key,window_start,window_end,signal_count,trade_count,
  win_rate,cumulative_return,benchmark_return,excess_return,maximum_drawdown,sharpe_ratio
FROM model.net_profit_gap_variant_window_result
WHERE research_run_id=%s AND variant_key=%s ORDER BY window_start"""

_NAV_SQL = """SELECT trade_date,normalized_nav,benchmark_nav,daily_return,drawdown,
  holding_count,cash_ratio FROM model.net_profit_gap_nav_daily
WHERE research_run_id=%s AND variant_key=%s ORDER BY trade_date"""

_LATEST_SIGNAL_DATE_SQL = """SELECT MAX(reaction_date) AS reaction_date
FROM model.net_profit_gap_signal WHERE research_run_id=%s AND variant_key=%s"""

_SIGNALS_SQL = """SELECT signal.stock_code,stock.stock_name,stock.industry,
  event.report_date,signal.announcement_date,signal.reaction_date,signal.planned_entry_date,
  signal.event_type,event.data_source,signal.net_profit_growth_yoy,signal.opening_gap,
  signal.bullish_close,signal.rank,signal.execution_status,event.forecast_type,event.event_summary
FROM model.net_profit_gap_signal AS signal
JOIN market.stock_earnings_event AS event ON event.event_id=signal.event_id
JOIN market.dim_stock AS stock ON stock.stock_code=signal.stock_code
WHERE signal.research_run_id=%s AND signal.variant_key=%s AND signal.reaction_date=%s
ORDER BY signal.rank NULLS LAST,signal.stock_code LIMIT %s"""

_TRADES_SQL = """SELECT trade.stock_code,stock.stock_name,trade.entry_date,trade.entry_price,
  trade.exit_date,trade.exit_price,trade.holding_days,trade.gross_return,trade.net_return,
  trade.exit_reason,trade.trading_cost,event.event_type,event.report_date,event.announcement_date
FROM model.net_profit_gap_trade AS trade
JOIN market.stock_earnings_event AS event ON event.event_id=trade.event_id
JOIN market.dim_stock AS stock ON stock.stock_code=trade.stock_code
WHERE trade.research_run_id=%s AND trade.variant_key=%s
ORDER BY trade.exit_date DESC,trade.stock_code LIMIT %s"""

_COVERAGE_SQL = """SELECT event_type,data_source,COUNT(*) AS record_count,
  COUNT(DISTINCT stock_code) AS stock_count,MIN(announcement_date) AS first_announcement_date,
  MAX(announcement_date) AS last_announcement_date
FROM market.stock_earnings_event GROUP BY event_type,data_source ORDER BY event_type"""

_SNAPSHOTS_SQL = """WITH latest_per_date AS (
  SELECT DISTINCT ON (end_date) research_run_id,end_date,recommended_variant,completed_at
  FROM model.net_profit_gap_research_run
  WHERE status='completed' AND recommended_variant IS NOT NULL
  ORDER BY end_date,completed_at DESC
)
SELECT run.end_date AS reaction_date,run.completed_at,COUNT(signal.event_id) AS signal_count,
  COUNT(signal.event_id) FILTER (WHERE signal.execution_status='bought') AS bought_count
FROM latest_per_date AS run
LEFT JOIN model.net_profit_gap_signal AS signal
  ON signal.research_run_id=run.research_run_id
  AND signal.variant_key=run.recommended_variant
  AND signal.reaction_date=run.end_date
GROUP BY run.end_date,run.completed_at
ORDER BY run.end_date DESC LIMIT %s"""
