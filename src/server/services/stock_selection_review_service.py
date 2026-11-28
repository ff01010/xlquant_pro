"""Daily shadow entries and review evidence for trend-selection research."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from src.server.services.stock_selection_event_study import (
  D1_STOP_LOSS,
  D1_STOP_POLICY_VERSION,
  EventOutcome,
  PositionValuation,
  current_position_valuation,
  evaluate_d1_stop,
  settle_outcomes,
)
from src.server.services.stock_selection_repository import StockSelectionRepository
from src.server.services.trend_strength_strategy import TrendStrengthStrategy


_VARIANTS = {
  "v1_1_baseline": {},
  "rs60_70": {"rs_percentile": 0.70},
  "rs60_85": {"rs_percentile": 0.85},
  "rs60_90": {"rs_percentile": 0.90},
  "drawdown60_15": {"max_drawdown60": 0.15},
  "drawdown60_25": {"max_drawdown60": 0.25},
  "atr_5": {"atr_ratio": 0.05},
  "atr_6": {"atr_ratio": 0.06},
  "atr_10": {"atr_ratio": 0.10},
  "breakout_volume_125": {"breakout_volume_ratio": 1.25},
  "breakout_volume_175": {"breakout_volume_ratio": 1.75},
  "breakout_volume_200": {"breakout_volume_ratio": 2.00},
}

_MAIN_BOARD_RISK_WARNING_LIMIT_CHANGE = date(2026, 7, 6)
_PRICE_TICK = Decimal("0.01")


class StockSelectionReviewService:
  """Persist daily research facts without changing the formal V1.1 result."""

  def __init__(self, repository: StockSelectionRepository | None = None) -> None:
    self._repository = repository or StockSelectionRepository()

  async def sync(
    self, source_run_id: str, trade_date: date,
  ) -> dict[str, int]:
    review = await self._repository.create_daily_review(source_run_id, trade_date)
    features = await self._repository.snapshot_review_features(review)
    variants = _variant_rows(features)
    await self._repository.persist_variant_signals(str(review["research_run_id"]), variants)
    entries = await self._entry_rows(source_run_id, trade_date, features)
    await self._repository.create_simulated_entries(entries)
    entered = await self._enter_due(trade_date)
    settled = await self.reconcile_d1_stops(trade_date)
    settled += await self.settle_due(trade_date)
    daily_returns = await self._refresh_daily_returns(trade_date)
    await self._repository.complete_daily_review(str(review["review_id"]))
    return {
      "features": len(features),
      "variants": len(variants),
      "signals": len(entries),
      "entered": entered,
      "daily_returns": daily_returns,
      "settled": settled,
    }

  async def _entry_rows(
    self, source_run_id: str, trade_date: date, features: list[dict[str, Any]]
  ) -> list[tuple[str, str, str, date, date, str, str, dict[str, Any]]]:
    rows = []
    for feature in features:
      if not feature["baseline_candidate"]:
        continue
      if feature["signal_status"] != "BREAKOUT":
        continue
      rule = "breakout_same_close"
      event = {
        "trigger_date": str(trade_date),
        "entry_rules": [rule],
        "signal_status": feature["signal_status"],
        "total_score": feature["total_score"],
      }
      context = {
        "signal_status": feature["signal_status"],
        "total_score": feature["total_score"],
        "entry_rules": [rule],
        "signal_events": [event],
      }
      rows.append((
        source_run_id, feature["stock_code"], rule,
        trade_date, trade_date, "same_close", "triggered", context,
      ))
    return rows

  async def _enter_due(self, as_of: date) -> int:
    entered = 0
    for entry in await self._repository.simulation_entries_due(as_of):
      reason = _entry_rejection(entry)
      if reason is not None:
        await self._repository.mark_simulation_entry(str(entry["entry_id"]), "skipped", reason)
        continue
      await self._repository.mark_simulation_entry(
        str(entry["entry_id"]), "entered", None, entry["planned_entry_date"],
        _entry_price(entry), _entry_execution_context(entry),
      )
      entered += 1
    return entered

  async def settle_due(self, as_of: date) -> int:
    settled = 0
    for entry in await self._repository.pending_simulation_entries(as_of):
      stock, benchmark = await self._repository.simulation_bars(entry["stock_code"], entry["entry_date"], as_of)
      for outcome in settle_outcomes(
        stock,
        benchmark,
        entry_price=float(entry["entry_price"]),
        entry_price_basis=str(entry.get("entry_price_basis") or "next_open"),
        d1_stop_loss=(
          D1_STOP_LOSS
          if entry.get("entry_rule") == "breakout_same_close"
          else None
        ),
      ):
        net_return = _net_return(outcome, float(entry["entry_cost_rate"]), float(entry["exit_cost_rate"]))
        await self._repository.upsert_simulation_outcome(str(entry["entry_id"]), outcome, net_return)
        settled += int(outcome.status == "completed")
    return settled

  async def reconcile_d1_stops(self, as_of: date) -> int:
    settled = 0
    entries = await self._repository.simulation_entries_needing_exit_policy(
      as_of,
      D1_STOP_POLICY_VERSION,
      TrendStrengthStrategy.version,
    )
    for entry in entries:
      stock, benchmark = await self._repository.simulation_bars(
        entry["stock_code"], entry["entry_date"], as_of,
      )
      decision = evaluate_d1_stop(
        stock,
        benchmark,
        float(entry["entry_price"]),
      )
      if decision.status == "pending":
        continue
      if decision.status == "stopped":
        outcomes = settle_outcomes(
          stock,
          benchmark,
          entry_price=float(entry["entry_price"]),
          entry_price_basis="same_close",
          d1_stop_loss=D1_STOP_LOSS,
        )
        for outcome in outcomes:
          net_return = _net_return(
            outcome,
            float(entry["entry_cost_rate"]),
            float(entry["exit_cost_rate"]),
          )
          await self._repository.upsert_simulation_outcome(
            str(entry["entry_id"]), outcome, net_return, replace=True,
          )
          settled += int(outcome.status == "completed")
        await self._persist_d1_stop_return(entry, outcomes[0])
      await self._repository.mark_simulation_exit_policy(
        str(entry["entry_id"]), D1_STOP_POLICY_VERSION,
      )
    return settled

  async def _persist_d1_stop_return(
    self, entry: dict[str, Any], outcome: EventOutcome,
  ) -> None:
    if outcome.exit_date is None or outcome.exit_price is None:
      return
    valuation = PositionValuation(
      valuation_date=outcome.exit_date,
      status="available",
      holding_days=1,
      close_price=outcome.exit_price,
      gross_return=outcome.stock_return,
      benchmark_return=outcome.benchmark_return,
      mfe=outcome.mfe,
      mae=outcome.mae,
      max_holding_drawdown=outcome.max_holding_drawdown,
    )
    net_return = _valuation_net_return(
      valuation,
      float(entry["entry_price"]),
      float(entry["entry_cost_rate"]),
      float(entry["exit_cost_rate"]),
    )
    excess_return = (
      None if net_return is None or outcome.benchmark_return is None
      else net_return - outcome.benchmark_return
    )
    entry_id = str(entry["entry_id"])
    await self._repository.delete_simulation_daily_returns_after(
      entry_id, outcome.exit_date,
    )
    await self._repository.upsert_simulation_daily_return(
      entry_id, valuation, net_return, excess_return,
    )

  async def _refresh_daily_returns(self, as_of: date) -> int:
    refreshed = 0
    for entry in await self._repository.active_simulation_entries(as_of):
      stock, benchmark = await self._repository.simulation_bars(
        entry["stock_code"], entry["entry_date"], as_of
      )
      latest_available = False
      basis = str(entry.get("entry_price_basis") or "next_open")
      start_index = 1 if basis == "same_close" else 0
      end_index = 21 if basis == "same_close" else 20
      for index in range(start_index, min(len(benchmark), end_index)):
        benchmark_bar = benchmark[index]
        valuation_date = benchmark_bar.trade_date
        valuation = current_position_valuation(
          stock,
          benchmark[:index + 1],
          valuation_date,
          float(entry["entry_price"]),
          basis,
        )
        net_return = _valuation_net_return(
          valuation,
          float(entry["entry_price"]),
          float(entry["entry_cost_rate"]),
          float(entry["exit_cost_rate"]),
        )
        excess_return = (
          None if net_return is None or valuation.benchmark_return is None
          else net_return - valuation.benchmark_return
        )
        await self._repository.upsert_simulation_daily_return(
          str(entry["entry_id"]), valuation, net_return, excess_return
        )
        latest_available = valuation.status == "available"
      refreshed += int(latest_available)
    return refreshed


def _variant_rows(features: list[dict[str, Any]]) -> list[tuple[str, str, date, bool, str | None, list[str]]]:
  rows = []
  for feature in features:
    for key, overrides in _VARIANTS.items():
      candidate, reasons = _variant_candidate(feature, overrides)
      status = _variant_signal_status(feature, overrides) if candidate else None
      rows.append((key, feature["stock_code"], feature["trade_date"], candidate, status, reasons))
  return rows


def _variant_candidate(feature: dict[str, Any], overrides: dict[str, float]) -> tuple[bool, list[str]]:
  if not feature["base_eligible"]:
    return False, ["基础过滤未通过"]
  metrics = feature["metrics"] or {}
  checks = {
    "RS60分位": metrics.get("rs_percentile", 0) >= overrides.get("rs_percentile", 0.80),
    "60日最大回撤": metrics.get("max_drawdown60", 1) < overrides.get("max_drawdown60", 0.20),
    "ATR": metrics.get("atr_ratio", 1) < overrides.get("atr_ratio", 0.08),
    "缩量平台来源": _variant_platform_valid(feature),
  }
  reasons = [name for name, passed in checks.items() if not passed]
  return not reasons, reasons


def _variant_signal_status(feature: dict[str, Any], overrides: dict[str, float]) -> str:
  metrics = feature["metrics"] or {}
  threshold = max(overrides.get("breakout_volume_ratio", 1.50), 1.50)
  is_breakout = (
    bool(metrics.get("breakout_platform_valid"))
    and metrics.get("platform_breakout_volume_ratio", 0) >= threshold
  )
  if is_breakout:
    return "BREAKOUT"
  return "WAIT"


def _variant_platform_valid(feature: dict[str, Any]) -> bool:
  metrics = feature["metrics"] or {}
  if metrics.get("breakout_close_confirmed"):
    return bool(metrics.get("breakout_platform_valid"))
  if metrics.get("platform_ready") is not None:
    return bool(metrics.get("platform_ready"))
  platform_is_current = str(metrics.get("platform_end_date")) == str(feature["trade_date"])
  return bool(platform_is_current and metrics.get("platform_shrink_mode"))


def _entry_rejection(entry: dict[str, Any]) -> str | None:
  price_field = _entry_price_field(entry)
  if entry[price_field] is None or float(entry[price_field] or 0) <= 0:
    return "收盘价缺失" if price_field == "close" else "开盘价缺失"
  if "ST" in set(entry.get("risk_warning_statuses") or ()):
    return "ST"
  if entry["is_suspended"]:
    return "停牌"
  if float(entry["volume"] or 0) <= 0:
    return "成交量缺失"
  pre_close = float(entry["pre_close"] or 0)
  if pre_close <= 0:
    return None
  upper_limit = _upper_price_limit(entry)
  if Decimal(str(entry[price_field])) < upper_limit:
    return None
  return None if _is_limit_up_close_simulation(entry) else "涨停不可成交"


def _entry_price(entry: dict[str, Any]) -> float:
  return float(entry[_entry_price_field(entry)])


def _entry_execution_context(entry: dict[str, Any]) -> dict[str, str] | None:
  if not _is_limit_up_close_simulation(entry):
    return None
  return {"entry_fill_mode": "limit_up_close_simulation"}


def _is_limit_up_close_simulation(entry: dict[str, Any]) -> bool:
  if entry.get("entry_rule") != "breakout_same_close":
    return False
  if entry.get("entry_price_basis") != "same_close":
    return False
  close = entry.get("close")
  pre_close = float(entry.get("pre_close") or 0)
  if close is None or pre_close <= 0:
    return False
  return Decimal(str(close)) >= _upper_price_limit(entry)


def _entry_price_field(entry: dict[str, Any]) -> str:
  return "close" if entry.get("entry_price_basis") == "same_close" else "open"


def _upper_price_limit(entry: dict[str, Any]) -> Decimal:
  pre_close = Decimal(str(entry["pre_close"]))
  rate = _price_limit_rate(entry)
  return (pre_close * (Decimal("1") + rate)).quantize(_PRICE_TICK, rounding=ROUND_HALF_UP)


def _price_limit_rate(entry: dict[str, Any]) -> Decimal:
  board = entry.get("board")
  if board == "北交所":
    return Decimal("0.30")
  if board in {"创业板", "科创板"}:
    return Decimal("0.20")
  statuses = set(entry.get("risk_warning_statuses") or [])
  planned_entry_date = entry.get("planned_entry_date")
  if statuses and isinstance(planned_entry_date, date) and planned_entry_date < _MAIN_BOARD_RISK_WARNING_LIMIT_CHANGE:
    return Decimal("0.05")
  return Decimal("0.10")


def _net_return(outcome: EventOutcome, entry_cost: float, exit_cost: float) -> float | None:
  if outcome.status != "completed" or outcome.entry_price is None or outcome.exit_price is None:
    return None
  return (outcome.exit_price * (1 - exit_cost)) / (outcome.entry_price * (1 + entry_cost)) - 1


def _valuation_net_return(
  valuation: PositionValuation,
  entry_price: float,
  entry_cost: float,
  exit_cost: float,
) -> float | None:
  if valuation.status != "available" or valuation.close_price is None:
    return None
  return (valuation.close_price * (1 - exit_cost)) / (entry_price * (1 + entry_cost)) - 1
