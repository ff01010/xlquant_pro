import asyncio
from typing import Any

from src.server.services.stock_selection_repository import StockSelectionRepository


def test_latest_orders_same_day_runs_by_completion_time() -> None:
  queries: list[str] = []
  repository = StockSelectionRepository()

  async def fetchall(query: str, params: tuple[object, ...]) -> list[dict[str, str]]:
    queries.append(" ".join(query.split()))
    assert params == ()
    return [{"strategy_version": "v1.12"}]

  repository._fetchall = fetchall  # type: ignore[method-assign]

  result = asyncio.run(repository.latest())

  assert result == {"strategy_version": "v1.12"}
  assert "ORDER BY trade_date DESC,completed_at DESC NULLS LAST" in queries[0]
  assert "strategy_version DESC" not in queries[0]


def test_entry_revalidation_requires_the_current_source_run() -> None:
  queries: list[str] = []
  repository = StockSelectionRepository()

  async def write(
    query: str, params: tuple[object, ...],
  ) -> list[dict[str, Any]]:
    queries.append(" ".join(query.split()))
    assert params == ("v1.13", "v1.13_platform_rule_excluded", "v1.13")
    return []

  repository._write = write  # type: ignore[method-assign]

  result = asyncio.run(repository.revalidate_simulated_entries("v1.13"))

  assert result == {"total": 0, "valid": 0, "excluded": 0}
  assert "run.run_id=entry.source_run_id" in queries[0]
