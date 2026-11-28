"""Read-only adapter for externally produced trend-forecast snapshots."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from src.server.models.ashare_research import TrendForecastSnapshot

Fetcher = Callable[[str, tuple[Any, ...]], Awaitable[list[dict[str, Any]]]]

_SNAPSHOT_RELATION = "model.trend_forecast_snapshot"


class TrendForecastSnapshotRepository:
  """Read the stable forecast payload without knowing how it was calculated.

  The producer owns ``model.trend_forecast_snapshot``.  It must provide
  ``symbol``, ``as_of``, ``created_at`` and a JSONB ``payload`` that matches
  ``TrendForecastSnapshot``.  The relation is optional until that module ships.
  """

  def __init__(self, fetchall: Fetcher) -> None:
    self._fetchall = fetchall

  async def get_latest(self, symbol: str) -> TrendForecastSnapshot | None:
    if not await self._relation_exists():
      return None
    rows = await self._fetchall(
      """
      SELECT payload
      FROM model.trend_forecast_snapshot
      WHERE split_part(symbol, '.', 1) = split_part(%s, '.', 1)
      ORDER BY as_of DESC, created_at DESC
      LIMIT 1
      """,
      (symbol,),
    )
    if not rows:
      return None
    return TrendForecastSnapshot.model_validate(rows[0]["payload"])

  async def get_available_codes(self, symbols: list[str]) -> set[str] | None:
    """Return known forecast codes, or ``None`` while the producer is absent."""
    if not symbols or not await self._relation_exists():
      return None
    rows = await self._fetchall(
      """
      SELECT DISTINCT split_part(symbol, '.', 1) AS stock_code
      FROM model.trend_forecast_snapshot
      WHERE split_part(symbol, '.', 1) = ANY(%s)
      """,
      (symbols,),
    )
    return {str(row["stock_code"]) for row in rows}

  async def _relation_exists(self) -> bool:
    rows = await self._fetchall(
      "SELECT to_regclass(%s) AS relation_name",
      (_SNAPSHOT_RELATION,),
    )
    return bool(rows and rows[0].get("relation_name"))
