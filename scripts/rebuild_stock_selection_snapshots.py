"""Rebuild missing immutable snapshots for the current trend strategy version."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date
from typing import Any

from src.server.services.stock_selection_repository import StockSelectionRepository
from src.server.services.trend_strength_strategy import TrendStrengthStrategy


def _arguments() -> argparse.Namespace:
  parser = argparse.ArgumentParser()
  parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
  return parser.parse_args()


async def _rebuild_date(
  repository: StockSelectionRepository,
  strategy: TrendStrengthStrategy,
  trade_date: date,
) -> dict[str, Any]:
  completed_run_id = await repository.completed_run(trade_date)
  if completed_run_id is not None:
    return {
      "trade_date": str(trade_date),
      "run_id": completed_run_id,
      "skipped_existing": True,
    }
  price_health = await repository.daily_price_health(trade_date)
  if not _historical_price_ready(price_health):
    raise RuntimeError(f"Daily price data is incomplete for {trade_date}: {price_health}")
  st_health = await repository.st_sync_health(trade_date)
  histories = await repository.load_histories(trade_date)
  hs300 = await repository.load_hs300(trade_date)
  evaluations = strategy.evaluate(histories, hs300)
  run_id = await repository.create_run(
    trade_date,
    {
      "historical_rebuild": True,
      "historical_partial_coverage": not price_health["ready"],
      "daily_price": price_health,
      "st_history": st_health,
    },
    {
      "strategy_version": strategy.version,
      "st_filter_mode": "plain_st_only",
      "st_status_source": "qmt_history" if st_health["ready"] else "dim_stock_name_fallback",
    },
  )
  try:
    await repository.persist(run_id, evaluations)
    await repository.complete(run_id, evaluations)
  except Exception as error:
    await repository.fail(run_id, error)
    raise
  return {
    "trade_date": str(trade_date),
    "run_id": run_id,
    "candidate_count": sum(item.candidate for item in evaluations),
    "st_history_ready": bool(st_health["ready"]),
  }


def _historical_price_ready(health: dict[str, Any]) -> bool:
  if health["ready"]:
    return True
  active = int(health["active_stock_count"])
  covered = int(health["covered_stock_count"])
  invalid = int(health["invalid_price_count"])
  return active > 0 and invalid == 0 and covered / active >= 0.995


async def _rebuild(as_of: date) -> None:
  repository = StockSelectionRepository()
  strategy = TrendStrengthStrategy()
  dates = await repository.snapshot_dates_missing_current(as_of)
  for trade_date in dates:
    print(json.dumps(await _rebuild_date(repository, strategy, trade_date), ensure_ascii=False), flush=True)
  outcomes = await repository.rebuild_event_outcomes(as_of)
  entries = await repository.revalidate_simulated_entries(strategy.version)
  invalid_watches = await repository.invalid_active_watches(strategy.version)
  for watch in invalid_watches:
    await repository.close_watch(
      watch,
      as_of,
      "FAILED",
      f"{strategy.version}平台规则重验排除",
      "system_strategy_revalidation",
    )
  print(json.dumps({
    "as_of": str(as_of),
    "snapshots": len(dates),
    "outcomes": outcomes,
    "simulated_entries": entries,
    "closed_watches": len(invalid_watches),
  }, ensure_ascii=False))


def main() -> None:
  if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
  asyncio.run(_rebuild(_arguments().as_of))


if __name__ == "__main__":
  main()
