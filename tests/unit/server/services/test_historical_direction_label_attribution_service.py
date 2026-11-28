import asyncio
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.server.services import historical_direction_label_attribution_service as attribution_service


def _context() -> dict[str, object]:
  return {
    "attribution_id": "attribution-1",
    "label_id": "label-1",
    "run_id": "run-1",
    "user_id": "user-1",
    "symbol": "600000.SH",
    "prediction_date": date(2026, 8, 10),
    "target_date": date(2026, 8, 11),
    "predicted_regime": "TREND",
    "predicted_direction": "UP",
    "predicted_label": "TREND_UP",
    "actual_regime": "RANGE",
    "actual_direction": "DOWN",
    "actual_label": "RANGE_DOWN",
    "direction_correct": False,
    "regime_correct": False,
    "prediction_evidence": ["均线向上", "量能不足"],
    "input_snapshot": {"data_warnings": ["新闻未冻结"]},
    "target_open": Decimal("11"),
    "target_high": Decimal("12"),
    "target_low": Decimal("10.5"),
    "target_close": Decimal("10.6"),
    "target_previous_close": Decimal("10"),
    "model_version": "default",
    "prompt_version": "historical-label-v1",
  }


def test_analysis_snapshot_uses_daily_facts_without_claiming_intraday_path() -> None:
  snapshot = attribution_service.HistoricalDirectionLabelAttributionService._analysis_snapshot(
    _context(),
    [
      {"high": Decimal("10.4"), "low": Decimal("9.6"), "pre_close": Decimal("10")},
      {"high": Decimal("10.3"), "low": Decimal("9.7"), "pre_close": Decimal("10")},
    ],
  )

  facts = snapshot["deterministic_facts"]
  assert facts["opening_gap_percent"] == pytest.approx(0.1)
  assert facts["daily_range_percent"] == pytest.approx(0.15)
  assert facts["volatility_ratio"] is not None
  assert facts["intraday_path_available"] is False
  assert snapshot["data_coverage"]["news_snapshot_available"] is False


def test_attribution_rejects_duplicate_primary_category() -> None:
  with pytest.raises(ValidationError):
    attribution_service.HistoricalAttributionOutput(
      primary_category="OPENING_GAP",
      secondary_categories=["OPENING_GAP"],
      summary="开盘跳空已使原预测前提不再成立。",
      evidence=["目标日开盘价高于前收。"],
      recommended_action="ABSTAIN",
      confidence="medium",
    )


def test_intraday_reversal_is_removed_without_minute_path() -> None:
  snapshot = attribution_service.HistoricalDirectionLabelAttributionService._analysis_snapshot(
    _context(), [],
  )
  analysis = attribution_service.HistoricalAttributionOutput(
    primary_category="OPENING_GAP",
    secondary_categories=["INTRADAY_REVERSAL"],
    summary="日线形态显示低开后收回，但无法证明盘中路径。",
    evidence=["分钟行情未被历史标签冻结。"],
    recommended_action="ADD_DATA",
    confidence="low",
  )

  sanitized = attribution_service.HistoricalDirectionLabelAttributionService._remove_unavailable_categories(
    analysis, snapshot,
  )

  assert sanitized.primary_category == "OPENING_GAP"
  assert sanitized.secondary_categories == []


def test_run_once_marks_no_clear_cause_as_unresolved(monkeypatch) -> None:
  saved: list[dict[str, object]] = []

  async def requeue_stale(stale_after_seconds: int) -> int:
    return 0

  async def claim(limit: int, run_id: str | None = None) -> list[str]:
    return ["attribution-1"]

  async def get_context(attribution_id: str) -> dict[str, object]:
    return _context()

  async def get_bars(symbol: str, target_date: date, limit: int = 20) -> list[dict[str, object]]:
    return []

  async def complete(attribution_id: str, snapshot: dict[str, object], analysis: dict[str, object]) -> bool:
    saved.append(analysis)
    return True

  async def attribute(
    self: attribution_service.HistoricalDirectionLabelAttributionService,
    user_id: str,
    snapshot: dict[str, object],
  ) -> attribution_service.HistoricalAttributionOutput:
    return attribution_service.HistoricalAttributionOutput(
      primary_category="NO_CLEAR_CAUSE",
      summary="冻结事实不足以支持更具体且可靠的错误归因。",
      evidence=["新闻、外围市场和分钟行情快照均不可用。"],
      recommended_action="NO_ACTION",
      confidence="low",
    )

  monkeypatch.setattr(attribution_service.repository, "requeue_stale_attributions", requeue_stale)
  monkeypatch.setattr(attribution_service.repository, "claim_pending_attributions", claim)
  monkeypatch.setattr(attribution_service.repository, "get_attribution_context", get_context)
  monkeypatch.setattr(attribution_service.repository, "get_pre_target_bars", get_bars)
  monkeypatch.setattr(attribution_service.repository, "complete_attribution", complete)
  monkeypatch.setattr(attribution_service.HistoricalDirectionLabelAttributionService, "_attribute", attribute)

  result = asyncio.run(
    attribution_service.HistoricalDirectionLabelAttributionService().run_once(run_id="run-1")
  )

  assert result == {"completed": 0, "failed": 0, "unresolved": 1, "recovered": 0, "claimed": 1}
  assert saved[0]["primary_category"] == "NO_CLEAR_CAUSE"


def test_run_until_idle_drains_all_batches_without_raising_concurrency(monkeypatch) -> None:
  batches = [
    {"completed": 2, "failed": 0, "unresolved": 0, "recovered": 0, "claimed": 2},
    {"completed": 1, "failed": 1, "unresolved": 0, "recovered": 0, "claimed": 2},
    {"completed": 0, "failed": 0, "unresolved": 0, "recovered": 0, "claimed": 0},
  ]

  async def run_once(
    self: attribution_service.HistoricalDirectionLabelAttributionService,
    limit: int = 8,
    run_id: str | None = None,
  ) -> dict[str, int]:
    assert run_id == "run-1"
    return batches.pop(0)

  monkeypatch.setattr(attribution_service.HistoricalDirectionLabelAttributionService, "run_once", run_once)

  result = asyncio.run(
    attribution_service.HistoricalDirectionLabelAttributionService().run_until_idle("run-1")
  )

  assert result == {"completed": 3, "failed": 1, "unresolved": 0, "recovered": 0, "claimed": 4}
