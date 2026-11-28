"""Lifecycle service for cross-day stock-selection watch records."""

from __future__ import annotations

from datetime import date
from statistics import fmean
from typing import Any

from src.server.services.stock_selection_repository import StockSelectionRepository
from src.server.services.trend_strength_strategy import (
  TrendBar,
  breakout_evidence,
  is_valid_breakout,
)

_RESEARCH_WINDOW_DAYS = 15


class StockSelectionWatchService:
  """Keep active setups independent from the latest daily candidate snapshot."""

  def __init__(self, repository: StockSelectionRepository | None = None) -> None:
    self._repository = repository or StockSelectionRepository()

  async def sync(self, run_id: str, trade_date: date) -> dict[str, int]:
    candidates = await self._repository.watch_candidates(run_id)
    candidates_by_code = {str(row["stock_code"]): row for row in candidates}
    active_by_code = {
      str(row["stock_code"]): row
      for row in await self._repository.active_watches()
    }
    created, transitioned = await self._upsert_candidates(
      candidates, active_by_code, run_id, trade_date
    )
    updated, closed = await self._refresh_active(trade_date, candidates_by_code)
    return {
      "created": created,
      "breakouts": transitioned,
      "updated": updated,
      "closed": closed,
    }

  async def mark_entry(self, watch_id: str, note: str | None) -> dict[str, Any] | None:
    watch = await self._repository.active_watch(watch_id)
    if watch is None:
      return None
    await self._repository.close_watch(
      watch, date.today(), "ENTRY", note, "manual"
    )
    return watch

  async def _upsert_candidates(
    self,
    candidates: list[dict[str, Any]],
    active_by_code: dict[str, dict[str, Any]],
    run_id: str,
    trade_date: date,
  ) -> tuple[int, int]:
    created = 0
    transitioned = 0
    for candidate in candidates:
      stock_code = str(candidate["stock_code"])
      state = _candidate_state(str(candidate["signal_status"]))
      snapshot = _candidate_snapshot(candidate)
      if state == "BREAKOUT" and snapshot.get("platform_upper_high") is None:
        snapshot.update(_market_snapshot(
          await self._repository.watch_bars(stock_code, trade_date)
        ))
      watch = active_by_code.get(stock_code)
      if watch is None:
        await self._repository.create_watch(
          stock_code, run_id, trade_date, state,
          await self._expiry(trade_date, _RESEARCH_WINDOW_DAYS), snapshot,
        )
        created += 1
      elif watch["state"] == "WAIT" and state == "BREAKOUT":
        await self._transition_breakout(watch, trade_date, snapshot)
        transitioned += 1
      else:
        await self._repository.touch_watch(watch["watch_id"], run_id, trade_date, snapshot)
    return created, transitioned

  async def _refresh_active(
    self,
    trade_date: date,
    candidates_by_code: dict[str, dict[str, Any]],
  ) -> tuple[int, int]:
    updated = 0
    closed = 0
    for watch in await self._repository.active_watches():
      bars = await self._repository.watch_bars(str(watch["stock_code"]), trade_date)
      candidate = candidates_by_code.get(str(watch["stock_code"]))
      snapshot = _observation_snapshot(bars, candidate) if bars else {}
      is_candidate = candidate is not None
      signal_status = None if candidate is None else str(candidate["signal_status"])
      reason = _hard_failure_reason(bars, trade_date)
      if reason is not None:
        await self._repository.record_watch_observation(
          watch, trade_date, str(watch["state"]), is_candidate, signal_status, snapshot,
        )
        await self._repository.close_watch(
          watch, trade_date, "FAILED", reason, "system", snapshot,
        )
        closed += 1
        continue
      if watch["state"] == "WAIT" and _is_breakout(bars):
        await self._transition_breakout(watch, trade_date, snapshot)
        await self._repository.record_watch_observation(
          watch, trade_date, "BREAKOUT", is_candidate, signal_status, snapshot,
        )
        updated += 1
        continue
      if trade_date >= watch["expire_date"]:
        await self._repository.record_watch_observation(
          watch, trade_date, str(watch["state"]), is_candidate, signal_status, snapshot,
        )
        await self._repository.close_watch(
          watch, trade_date, "EXPIRED", "研究窗口结束，生命周期参数尚未校准", "system", snapshot,
        )
        closed += 1
        continue
      await self._repository.record_watch_observation(
        watch, trade_date, str(watch["state"]), is_candidate, signal_status, snapshot,
      )
      await self._repository.refresh_watch(watch["watch_id"], snapshot)
      updated += 1
    return updated, closed

  async def _transition_breakout(
    self, watch: dict[str, Any], trade_date: date, snapshot: dict[str, Any]
  ) -> None:
    await self._repository.transition_watch_breakout(
      watch["watch_id"], trade_date,
      float(snapshot["platform_upper_high"]),
      await self._expiry(trade_date, _RESEARCH_WINDOW_DAYS),
      snapshot,
    )

  async def _expiry(self, start_date: date, days: int) -> date:
    return await self._repository.trade_day_offset(start_date, days - 1)


def _candidate_state(signal_status: str) -> str:
  return "BREAKOUT" if signal_status == "BREAKOUT" else "WAIT"


def _candidate_snapshot(candidate: dict[str, Any]) -> dict[str, Any]:
  metrics = candidate.get("metrics") or {}
  total_score = candidate.get("total_score")
  snapshot = {
    "signal_status": candidate["signal_status"],
    "total_score": None if total_score is None else float(total_score),
  }
  snapshot.update(metrics)
  return snapshot


def _hard_failure_reason(bars: list[dict[str, Any]], trade_date: date) -> str | None:
  if not bars or bars[-1]["trade_date"] != trade_date:
    return "日线缺失"
  latest = bars[-1]
  if latest["is_suspended"]:
    return "停牌"
  if "ST" in set(latest.get("risk_warning_statuses") or ()):
    return "ST"
  if _is_zero_suspension_bar(latest):
    return "停牌"
  if not latest["is_tradeable"]:
    return "证券生命周期失效"
  return None


def _is_zero_suspension_bar(bar: dict[str, Any]) -> bool:
  return all(
    float(bar[field] or 0) == 0
    for field in ("open", "high", "low", "close", "volume", "amount")
  )


def _is_breakout(bars: list[dict[str, Any]]) -> bool:
  return is_valid_breakout(_trend_bars(bars))


def _market_snapshot(bars: list[dict[str, Any]]) -> dict[str, Any]:
  latest = bars[-1]
  previous = bars[-61:-1]
  high60_prev = max(float(bar["high"]) for bar in previous)
  average_volume = fmean(float(bar["volume"]) for bar in previous[-20:])
  snapshot = {
    "trade_date": str(latest["trade_date"]),
    "close": float(latest["close"]),
    "high": float(latest["high"]),
    "low": float(latest["low"]),
    "volume": float(latest["volume"]),
    "high60_prev": high60_prev,
    "breakout_volume_ratio": float(latest["volume"]) / average_volume if average_volume else None,
  }
  snapshot.update(breakout_evidence(_trend_bars(bars)))
  return snapshot


def _trend_bars(bars: list[dict[str, Any]]) -> tuple[TrendBar, ...]:
  return tuple(
    TrendBar(
      trade_date=bar["trade_date"],
      open=bar["open"],
      high=bar["high"],
      low=bar["low"],
      close=bar["close"],
      pre_close=bar["pre_close"],
      volume=bar["volume"],
      amount=bar["amount"],
      is_suspended=bool(bar["is_suspended"]),
      risk_warning_statuses=tuple(bar.get("risk_warning_statuses") or ()),
    )
    for bar in bars
  )


def _observation_snapshot(
  bars: list[dict[str, Any]], candidate: dict[str, Any] | None,
) -> dict[str, Any]:
  snapshot = _market_snapshot(bars)
  valid = [bar for bar in bars if not bar["is_suspended"] and float(bar["close"] or 0) > 0]
  snapshot.update(_short_cycle_metrics(valid))
  if candidate is not None:
    snapshot["candidate_metrics"] = candidate.get("metrics") or {}
    snapshot["candidate_total_score"] = float(candidate["total_score"])
    snapshot["candidate_signal_status"] = candidate["signal_status"]
  return snapshot


def _short_cycle_metrics(bars: list[dict[str, Any]]) -> dict[str, float | None]:
  if not bars:
    return {}
  closes = [float(bar["close"]) for bar in bars]
  highs = [float(bar["high"]) for bar in bars]
  volumes = [float(bar["volume"] or 0) for bar in bars]
  metrics: dict[str, float | None] = {}
  for period in (5, 10, 20, 60, 120):
    if len(closes) >= period:
      metrics[f"ma{period}"] = fmean(closes[-period:])
  for days in (5, 10, 20):
    if len(closes) > days:
      metrics[f"return{days}"] = closes[-1] / closes[-days - 1] - 1
    if len(highs) >= days:
      metrics[f"distance_to_high{days}"] = closes[-1] / max(highs[-days:])
  for days in (3, 5, 10):
    slope = _ma20_slope(closes, days)
    if slope is not None:
      metrics[f"ma20_slope_{days}d"] = slope
  if len(volumes) >= 10:
    metrics["volume_ratio_5d"] = _ratio(fmean(volumes[-5:]), fmean(volumes[-10:-5]))
  if len(bars) >= 15:
    metrics["atr14_ratio"] = _atr14_ratio(bars[-15:])
  return metrics


def _ma20_slope(closes: list[float], days: int) -> float | None:
  if len(closes) < 20 + days:
    return None
  previous = fmean(closes[-20 - days:-days])
  return None if previous == 0 else fmean(closes[-20:]) / previous - 1


def _ratio(value: float, base: float) -> float | None:
  return None if base == 0 else value / base


def _atr14_ratio(bars: list[dict[str, Any]]) -> float | None:
  ranges = [
    max(
      float(current["high"]) - float(current["low"]),
      abs(float(current["high"]) - float(previous["close"])),
      abs(float(current["low"]) - float(previous["close"])),
    )
    for previous, current in zip(bars[:-1], bars[1:], strict=True)
  ]
  close = float(bars[-1]["close"])
  return None if close == 0 else fmean(ranges) / close
