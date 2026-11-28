"""Deterministic three-slot forecast settlement from local daily prices."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Literal

from src.server.database.forecast_quality import (
  create_pending_attribution,
  get_close,
  get_previous_open_date,
  get_volatility,
  latest_open_date,
  list_evaluation_candidates,
  list_performance,
  list_settlements,
  save_evaluation,
)
from src.server.database.agent_forecast_assessment import DAILY_DIRECTION_SCHEMA_VERSION
from src.server.models.ashare_research import ForecastRunSlot

logger = logging.getLogger(__name__)
Direction = Literal["bull", "range", "bear"]


def dynamic_threshold(volatility: float | None) -> float:
  """Scale the neutral band to observed volatility while bounding outliers."""

  if volatility is None:
    return 0.005
  return min(0.08, max(0.002, volatility * 0.5))


def direction_label(realized_return: float, threshold: float) -> Direction:
  if realized_return > threshold:
    return "bull"
  if realized_return < -threshold:
    return "bear"
  return "range"


class ForecastEvaluationService:
  """Settle only facts whose target close is available in the local warehouse."""

  async def run_once(self) -> dict[str, int]:
    latest_date = await latest_open_date()
    if latest_date is None:
      return {"settled": 0, "pending": 0, "unresolved": 0}
    totals = {"settled": 0, "pending": 0, "unresolved": 0}
    for candidate in await list_evaluation_candidates():
      status = await self._evaluate(candidate, latest_date)
      totals[status] += 1
    return totals

  async def dashboard(self, user_id: str) -> dict[str, Any]:
    """Return only persisted settlement facts for the quality dashboard."""

    slots = []
    for row in await list_performance(user_id, DAILY_DIRECTION_SCHEMA_VERSION):
      settled = int(row["settled_count"])
      correct = int(row["correct_count"])
      slots.append({
        "run_slot": row["run_slot"],
        "settled_count": settled,
        "correct_count": correct,
        "win_rate": correct / settled if settled else None,
        "pending_count": int(row["pending_count"]),
        "unresolved_count": int(row["unresolved_count"]),
        "actual_bull_count": int(row["actual_bull_count"]),
        "actual_range_count": int(row["actual_range_count"]),
        "actual_bear_count": int(row["actual_bear_count"]),
      })
    total = sum(item["settled_count"] for item in slots)
    correct = sum(item["correct_count"] for item in slots)
    return {
      "settled_count": total,
      "correct_count": correct,
      "win_rate": correct / total if total else None,
      "label_schema_version": DAILY_DIRECTION_SCHEMA_VERSION,
      "slots": slots,
    }

  async def settlements(
    self,
    user_id: str,
    symbol: str | None,
    result: str | None,
    run_slot: ForecastRunSlot | None,
    limit: int,
    offset: int,
  ) -> dict[str, Any]:
    """Expose the individual persisted facts used by the dashboard."""

    rows, total_count = await list_settlements(
      user_id,
      symbol.strip().upper() if symbol else None,
      result,
      run_slot,
      limit,
      offset,
    )
    return {
      "items": [{**row, "evaluation_id": str(row["evaluation_id"])} for row in rows],
      "total_count": total_count,
    }

  async def _evaluate(self, candidate: dict[str, Any], latest_date: date) -> str:
    predicted_label = self._predicted_label(candidate.get("conclusion"))
    if predicted_label is None:
      await self._save_unresolved(candidate, "预测结论缺少三分类方向标签")
      return "unresolved"
    target_date = candidate["target_date"]
    if target_date > latest_date:
      await self._save_pending(candidate, predicted_label)
      return "pending"
    reference = await self._reference(candidate)
    if reference is None:
      await self._save_unresolved(candidate, "缺失预测时刻的参考价格")
      return "unresolved"
    reference_date, reference_price = reference
    settled_price = await get_close(candidate["symbol"], target_date)
    if settled_price is None:
      await self._save_unresolved(candidate, "缺失目标交易日收盘价")
      return "unresolved"
    volatility = await get_volatility(candidate["symbol"], reference_date)
    threshold = dynamic_threshold(volatility)
    realized_return = settled_price / reference_price - 1
    actual_label = direction_label(realized_return, threshold)
    evaluation = await save_evaluation({
      **self._base_payload(candidate, predicted_label),
      "reference_date": reference_date,
      "reference_price": reference_price,
      "settled_date": target_date,
      "settled_price": settled_price,
      "realized_return": realized_return,
      "volatility": volatility,
      "threshold": threshold,
      "actual_label": actual_label,
      "is_correct": predicted_label == actual_label,
      "status": "settled",
      "unresolved_reason": None,
    })
    if not evaluation["is_correct"]:
      await create_pending_attribution(evaluation)
    return "settled"

  async def _reference(self, candidate: dict[str, Any]) -> tuple[date, float] | None:
    saved_date = candidate.get("reference_date")
    saved_price = candidate.get("reference_price")
    if saved_date is not None and saved_price is not None:
      return saved_date, float(saved_price)
    if candidate["run_slot"] == "MIDDAY":
      return None
    reference_date = await get_previous_open_date(candidate["target_date"])
    if reference_date is None:
      return None
    reference_price = await get_close(candidate["symbol"], reference_date)
    if reference_price is None:
      return None
    return reference_date, reference_price

  async def _save_pending(self, candidate: dict[str, Any], predicted_label: Direction) -> None:
    await save_evaluation({
      **self._base_payload(candidate, predicted_label),
      "reference_date": candidate.get("reference_date"),
      "reference_price": candidate.get("reference_price"),
      "settled_date": None,
      "settled_price": None,
      "realized_return": None,
      "volatility": None,
      "threshold": None,
      "actual_label": None,
      "is_correct": None,
      "status": "pending",
      "unresolved_reason": None,
    })

  async def _save_unresolved(self, candidate: dict[str, Any], reason: str) -> None:
    predicted_label = self._predicted_label(candidate.get("conclusion")) or "range"
    await save_evaluation({
      **self._base_payload(candidate, predicted_label),
      "reference_date": candidate.get("reference_date"),
      "reference_price": candidate.get("reference_price"),
      "settled_date": None,
      "settled_price": None,
      "realized_return": None,
      "volatility": None,
      "threshold": None,
      "actual_label": None,
      "is_correct": None,
      "status": "unresolved",
      "unresolved_reason": reason,
    })

  @staticmethod
  def _predicted_label(conclusion: Any) -> Direction | None:
    view = conclusion.get("research_view") if isinstance(conclusion, dict) else None
    label = view.get("regime") if isinstance(view, dict) else None
    return label if label in {"bull", "range", "bear"} else None

  @staticmethod
  def _base_payload(candidate: dict[str, Any], predicted_label: Direction) -> dict[str, Any]:
    return {
      "assessment_id": candidate["assessment_id"],
      "user_id": candidate["user_id"],
      "symbol": candidate["symbol"],
      "target_date": candidate["target_date"],
      "run_slot": candidate["run_slot"],
      "predicted_label": predicted_label,
      "label_schema_version": candidate.get("label_schema_version") or DAILY_DIRECTION_SCHEMA_VERSION,
    }
