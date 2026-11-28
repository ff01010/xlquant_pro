"""First-entry position selection for fixed-horizon signal research."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Iterable

from src.server.services.stock_selection_event_study import EventOutcome


ACTIONABLE_SIGNAL_STATUSES = frozenset({"BREAKOUT", "PULLBACK"})


@dataclass(frozen=True)
class SignalOutcomeSet:
  run_id: str
  stock_code: str
  signal_date: date
  signal_status: str
  outcomes: tuple[EventOutcome, ...]


@dataclass(frozen=True)
class PositionOutcomeDecision:
  signal: SignalOutcomeSet
  outcome: EventOutcome


def select_position_outcomes(
  signals: Iterable[SignalOutcomeSet],
) -> tuple[PositionOutcomeDecision, ...]:
  """Keep the first actionable signal until that horizon has exited."""
  blocked_until: dict[tuple[str, int], date | None] = {}
  decisions: list[PositionOutcomeDecision] = []
  actionable = (
    signal for signal in signals
    if signal.signal_status in ACTIONABLE_SIGNAL_STATUSES
  )
  for signal in sorted(
    actionable,
    key=lambda item: (item.signal_date, item.stock_code, item.run_id),
  ):
    for outcome in sorted(signal.outcomes, key=lambda item: item.horizon_days):
      key = (signal.stock_code, outcome.horizon_days)
      if key in blocked_until and _is_blocked(signal.signal_date, blocked_until[key]):
        suppressed = replace(
          outcome,
          status="suppressed",
          entry_date=None,
          exit_date=None,
          entry_price=None,
          exit_price=None,
          stock_return=None,
          benchmark_return=None,
          excess_return=None,
          mfe=None,
          mae=None,
          max_holding_drawdown=None,
          unavailable_reason="position_active",
        )
        decisions.append(PositionOutcomeDecision(signal, suppressed))
        continue
      decisions.append(PositionOutcomeDecision(signal, outcome))
      if _opens_position(outcome):
        blocked_until[key] = outcome.exit_date
  return tuple(decisions)


def _is_blocked(signal_date: date, exit_date: date | None) -> bool:
  return exit_date is None or signal_date <= exit_date


def _opens_position(outcome: EventOutcome) -> bool:
  if outcome.status == "pending":
    return True
  return outcome.status in {"completed", "skipped"} and outcome.entry_date is not None
