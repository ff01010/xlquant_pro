"""Read the validated independent small-cap research result."""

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


class SmallCapRepository:
  def __init__(self) -> None:
    self._kwargs = {
      "host": ASHARE_DB_HOST,
      "port": ASHARE_DB_PORT,
      "dbname": ASHARE_DB_NAME,
      "user": ASHARE_DB_USER,
      "password": ASHARE_DB_PASSWORD,
      "row_factory": dict_row,
    }

  async def latest_validated_run(self) -> dict[str, Any] | None:
    rows = await self._fetchall(_LATEST_RUN_SQL, ())
    return rows[0] if rows else None

  async def variant_results(
    self,
    run_id: str,
    variant_keys: list[str],
  ) -> list[dict[str, Any]]:
    return await self._fetchall(
      _VARIANT_RESULTS_SQL,
      (run_id, variant_keys),
    )

  async def window_results(
    self,
    run_id: str,
    variant_key: str,
  ) -> list[dict[str, Any]]:
    return await self._fetchall(_WINDOW_RESULTS_SQL, (run_id, variant_key))

  async def nav(
    self,
    run_id: str,
    variant_key: str,
  ) -> list[dict[str, Any]]:
    return await self._fetchall(_NAV_SQL, (run_id, variant_key))

  async def snapshots(
    self,
    run_id: str,
    variant_key: str,
    limit: int,
  ) -> list[dict[str, Any]]:
    return await self._fetchall(_SNAPSHOTS_SQL, (run_id, variant_key, limit))

  async def selections(
    self,
    run_id: str,
    variant_key: str,
    signal_date: date | None,
  ) -> tuple[date | None, list[dict[str, Any]]]:
    resolved_date = signal_date or await self._latest_signal_date(run_id, variant_key)
    if resolved_date is None:
      return None, []
    rows = await self._fetchall(
      _SELECTIONS_SQL,
      (run_id, variant_key, resolved_date),
    )
    return resolved_date, rows

  async def _latest_signal_date(self, run_id: str, variant_key: str) -> date | None:
    rows = await self._fetchall(_LATEST_SIGNAL_DATE_SQL, (run_id, variant_key))
    return rows[0]["signal_date"] if rows else None

  async def _fetchall(
    self,
    query: str,
    params: tuple[Any, ...],
  ) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())


_LATEST_RUN_SQL = """SELECT research_run_id,strategy_version,start_date,end_date,
  completed_at,methodology,methodology->>'recommended_variant' AS recommended_variant
FROM model.small_cap_research_run
WHERE status='completed'
  AND strategy_version='v1-secondary-research'
  AND methodology->>'validation_status'='validated'
ORDER BY completed_at DESC LIMIT 1"""

_VARIANT_RESULTS_SQL = """SELECT variant_key,size_metric,rebalance_frequency,
  holding_count,minimum_listing_days,minimum_average_amount_20,variant_parameters,
  cumulative_return,annualized_return,benchmark_return,excess_return,maximum_drawdown,
  annualized_volatility,sharpe_ratio,annual_turnover,total_trading_cost,
  total_delisting_write_off,rebalance_count,average_holding_count,
  positive_window_count,test_window_count,median_window_excess_return,
  worst_window_excess_return,assessment_status,assessment_reason
FROM model.small_cap_variant_result
WHERE research_run_id=%s AND variant_key=ANY(%s)
ORDER BY CASE variant_key
  WHEN 'secondary__n15__rank_balanced' THEN 0
  WHEN 'secondary__baseline_n50' THEN 1
  WHEN 'secondary__naive_n20' THEN 2
  ELSE 3 END"""

_WINDOW_RESULTS_SQL = """SELECT window_key,window_start,window_end,cumulative_return,
  benchmark_return,excess_return,maximum_drawdown,annualized_volatility,sharpe_ratio,
  turnover,trading_cost
FROM model.small_cap_variant_window_result
WHERE research_run_id=%s AND variant_key=%s
ORDER BY window_start"""

_NAV_SQL = """SELECT trade_date,normalized_nav,benchmark_nav,daily_return,drawdown,
  holding_count,turnover,trading_cost,delisting_write_off
FROM model.small_cap_nav_daily
WHERE research_run_id=%s AND variant_key=%s
ORDER BY trade_date"""

_SNAPSHOTS_SQL = """SELECT signal_date,MAX(entry_date) AS entry_date,COUNT(*) AS selected_count,
  COUNT(*) FILTER (WHERE execution_status='bought') AS bought_count,
  COUNT(*) FILTER (WHERE execution_status='held') AS held_count,
  COUNT(*) FILTER (WHERE execution_status='blocked_limit_up') AS blocked_limit_up_count,
  COUNT(*) FILTER (WHERE execution_status='missing_bar') AS missing_bar_count
FROM model.small_cap_rebalance_selection
WHERE research_run_id=%s AND variant_key=%s
GROUP BY signal_date
ORDER BY signal_date DESC LIMIT %s"""

_LATEST_SIGNAL_DATE_SQL = """SELECT MAX(signal_date) AS signal_date
FROM model.small_cap_rebalance_selection
WHERE research_run_id=%s AND variant_key=%s"""

_SELECTIONS_SQL = """SELECT selection.stock_code,stock.stock_name,stock.industry,
  selection.signal_date,selection.entry_date,selection.size_rank,selection.market_cap,
  selection.average_amount_20,selection.target_weight,selection.execution_status
FROM model.small_cap_rebalance_selection AS selection
JOIN market.dim_stock AS stock ON stock.stock_code=selection.stock_code
WHERE selection.research_run_id=%s AND selection.variant_key=%s
  AND selection.signal_date=%s
ORDER BY selection.size_rank"""
