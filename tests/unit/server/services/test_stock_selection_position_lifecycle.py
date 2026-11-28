from datetime import date

from src.server.services.stock_selection_event_study import EventOutcome
from src.server.services.stock_selection_position_lifecycle import (
  SignalOutcomeSet,
  select_position_outcomes,
)


def test_wait_signal_never_creates_a_position_outcome() -> None:
  event = _event("run-1", date(2026, 9, 21), "WAIT", _completed(5, date(2026, 9, 29)))

  assert select_position_outcomes([event]) == ()


def test_first_actionable_signal_suppresses_all_signals_until_after_exit() -> None:
  events = [
    _event("run-1", date(2026, 9, 21), "BREAKOUT", _completed(5, date(2026, 9, 29))),
    _event("run-2", date(2026, 9, 22), "PULLBACK", _completed(5, date(2026, 9, 30))),
    _event("run-3", date(2026, 9, 29), "BREAKOUT", _completed(5, date(2026, 10, 8))),
    _event("run-4", date(2026, 9, 30), "PULLBACK", _completed(5, date(2026, 10, 9))),
  ]

  decisions = select_position_outcomes(events)

  assert [(item.signal.signal_date, item.outcome.status) for item in decisions] == [
    (date(2026, 9, 21), "completed"),
    (date(2026, 9, 22), "suppressed"),
    (date(2026, 9, 29), "suppressed"),
    (date(2026, 9, 30), "completed"),
  ]


def test_each_horizon_has_an_independent_position_lifecycle() -> None:
  events = [
    _event(
      "run-1",
      date(2026, 9, 1),
      "PULLBACK",
      _completed(5, date(2026, 9, 8)),
      _completed(20, date(2026, 9, 29)),
    ),
    _event(
      "run-2",
      date(2026, 9, 9),
      "BREAKOUT",
      _completed(5, date(2026, 9, 16)),
      _completed(20, date(2026, 10, 15)),
    ),
  ]

  decisions = select_position_outcomes(events)

  assert [
    (item.signal.signal_date, item.outcome.horizon_days, item.outcome.status)
    for item in decisions
  ] == [
    (date(2026, 9, 1), 5, "completed"),
    (date(2026, 9, 1), 20, "completed"),
    (date(2026, 9, 9), 5, "completed"),
    (date(2026, 9, 9), 20, "suppressed"),
  ]


def test_untradable_entry_does_not_lock_the_next_signal() -> None:
  events = [
    _event("run-1", date(2026, 9, 1), "BREAKOUT", _skipped_entry(5)),
    _event("run-2", date(2026, 9, 2), "PULLBACK", _completed(5, date(2026, 9, 9))),
  ]

  decisions = select_position_outcomes(events)

  assert [item.outcome.status for item in decisions] == ["skipped", "completed"]


def _event(
  run_id: str,
  signal_date: date,
  signal_status: str,
  *outcomes: EventOutcome,
) -> SignalOutcomeSet:
  return SignalOutcomeSet(
    run_id=run_id,
    stock_code="000001.SZ",
    signal_date=signal_date,
    signal_status=signal_status,
    outcomes=outcomes,
  )


def _completed(horizon_days: int, exit_date: date) -> EventOutcome:
  return EventOutcome(
    horizon_days=horizon_days,
    status="completed",
    entry_date=date(2026, 9, 2),
    exit_date=exit_date,
    entry_price=10.0,
    exit_price=11.0,
    stock_return=0.1,
    benchmark_return=0.02,
    excess_return=0.08,
    mfe=0.12,
    mae=-0.03,
  )


def _skipped_entry(horizon_days: int) -> EventOutcome:
  return EventOutcome(
    horizon_days=horizon_days,
    status="skipped",
    unavailable_reason="next_day_not_tradable",
  )
