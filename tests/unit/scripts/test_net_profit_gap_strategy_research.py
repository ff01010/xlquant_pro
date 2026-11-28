from datetime import date
from uuid import UUID

from scripts.run_net_profit_gap_strategy_research import (
  Bar,
  EventObservation,
  _entry_candidate,
  _is_one_price_limit_up,
  _recommend_portfolio,
  _target_industry,
)
from scripts.sync_net_profit_gap_events import _clean_text, _report_periods


def _observation() -> EventObservation:
  return EventObservation(
    event_id=UUID("00000000-0000-0000-0000-000000000001"),
    stock_code="000001.SZ",
    report_date=date(2025, 12, 31),
    announcement_date=date(2026, 3, 30),
    event_type="report",
    growth=0.30,
    industry="电子",
    reaction_date=date(2026, 3, 31),
    opening_gap=0.04,
    bullish_close=True,
  )


def _bar(trade_date: date, open_price: float = 10.0) -> Bar:
  return Bar(
    trade_date=trade_date,
    open=open_price,
    high=open_price + 0.5,
    low=open_price - 0.5,
    close=open_price + 0.2,
    pre_close=9.8,
    factor=1.0,
    suspended=False,
    st=False,
  )


def test_report_periods_include_quarter_boundaries_only() -> None:
  assert _report_periods(date(2024, 12, 31), date(2025, 9, 30)) == [
    date(2024, 12, 31),
    date(2025, 3, 31),
    date(2025, 6, 30),
    date(2025, 9, 30),
  ]


def test_source_text_removes_database_control_characters() -> None:
  assert _clean_text("净利润\x00增长") == "净利润增长"


def test_next_open_entry_is_after_reaction_close() -> None:
  trade_dates = [date(2026, 3, 31), date(2026, 4, 1)]
  bars = {"000001.SZ": [_bar(trade_dates[0]), _bar(trade_dates[1], 10.5)]}

  candidate = _entry_candidate(
    _observation(),
    "next_open",
    bars,
    {trade_date: index for index, trade_date in enumerate(trade_dates)},
    trade_dates,
  )

  assert candidate.entry_date == date(2026, 4, 1)
  assert candidate.entry_price == 10.5
  assert candidate.status == "candidate"


def test_one_price_limit_up_is_not_tradable() -> None:
  bar = Bar(
    trade_date=date(2026, 4, 1),
    open=11.0,
    high=11.0,
    low=11.0,
    close=11.0,
    pre_close=10.0,
    factor=1.0,
    suspended=False,
    st=False,
  )
  assert _is_one_price_limit_up(bar)


def test_four_industry_scope_uses_declared_business_groups() -> None:
  assert _target_industry("电子元件")
  assert _target_industry("中药")
  assert not _target_industry("煤炭开采")
  assert not _target_industry(None)


def test_recommendation_applies_maximum_drawdown_guardrail() -> None:
  high_return_high_risk = {
    "variant_key": "final__high_risk",
    "assessment_status": "建议人工复核",
    "positive_window_count": 6,
    "test_window_count": 6,
    "annualized_return": 0.50,
    "maximum_drawdown": -0.50,
    "sharpe_ratio": 1.20,
  }
  balanced = {
    "variant_key": "final__balanced",
    "assessment_status": "建议人工复核",
    "positive_window_count": 5,
    "test_window_count": 6,
    "annualized_return": 0.20,
    "maximum_drawdown": -0.25,
    "sharpe_ratio": 0.80,
  }

  assert _recommend_portfolio([high_return_high_risk, balanced]) == "final__balanced"
