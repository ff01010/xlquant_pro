from datetime import date

import pytest

from scripts.run_small_cap_strategy_research import (
  Bar,
  FinancialMetrics,
  NavPoint,
  PortfolioState,
  Variant,
  _desired_exposure,
  _next_trade_dates,
  _passes_fundamental_gate,
  _passes_secondary_filter,
  _rebalance,
  _schedule_exposure_rebalances,
  _training_metrics,
)


def test_terminal_signal_uses_next_open_date_outside_research_window() -> None:
  trade_dates = [date(2026, 9, 29), date(2026, 9, 30)]

  assert _next_trade_dates(trade_dates, date(2026, 10, 8)) == {
    date(2026, 9, 29): date(2026, 9, 30),
    date(2026, 9, 30): date(2026, 10, 8),
  }


def _variant(**overrides: object) -> Variant:
  parameters = {
    "key": "test",
    "size_metric": "total_market_cap",
    "rebalance_frequency": "monthly",
    "holding_count": 15,
    "minimum_listing_days": 250,
    "minimum_average_amount_20": 30_000_000.0,
    "base_pool_count": 50,
  }
  parameters.update(overrides)
  return Variant(**parameters)


def test_secondary_filter_without_thresholds_keeps_candidates() -> None:
  assert _passes_secondary_filter(_variant(), None) is True


def test_fundamental_gates_apply_in_declared_order() -> None:
  metrics = FinancialMetrics(
    report_date=date(2025, 12, 31),
    net_profit_parent_ttm=10.0,
    operating_cash_flow_ttm=8.0,
    total_equity=20.0,
    debt_ratio=0.75,
  )

  assert _passes_fundamental_gate(_variant(fundamental_gate="profit"), metrics)
  assert _passes_fundamental_gate(
    _variant(fundamental_gate="profit_equity"), metrics
  )
  assert _passes_fundamental_gate(
    _variant(fundamental_gate="profit_cash_equity"), metrics
  )
  assert not _passes_fundamental_gate(
    _variant(fundamental_gate="quality", maximum_debt_ratio=0.70), metrics
  )
  assert _passes_fundamental_gate(
    _variant(fundamental_gate="quality", maximum_debt_ratio=0.80), metrics
  )


def _nav_point(index: int, value: float, daily_return: float = 0.0) -> NavPoint:
  return NavPoint(
    trade_date=date(2025, 1, index + 1),
    net_asset_value=value * 1_000_000,
    normalized_nav=value,
    benchmark_nav=None,
    daily_return=daily_return,
    drawdown=0.0,
    holding_count=15,
    turnover=0.0,
    trading_cost=0.0,
    delisting_write_off=0.0,
  )


def test_portfolio_risk_signal_uses_shadow_nav_close() -> None:
  points = [_nav_point(index, 1.0 + index * 0.01) for index in range(19)]
  points.append(_nav_point(19, 0.90))

  ma_variant = _variant(
    exposure_rule="nav_ma",
    exposure_lookback=20,
    risk_off_exposure=0.5,
  )
  drawdown_variant = _variant(
    exposure_rule="rolling_drawdown",
    exposure_lookback=20,
    risk_off_exposure=0.0,
    drawdown_trigger=0.10,
  )

  assert _desired_exposure(ma_variant, points) == 0.5
  assert _desired_exposure(drawdown_variant, points) == 0.0


def test_zero_exposure_rebalance_sells_existing_position() -> None:
  bar = Bar(
    stock_code="000001.SZ",
    trade_date=date(2025, 2, 3),
    open=10.0,
    high=10.2,
    low=9.8,
    close=10.0,
    pre_close=10.0,
    amount=100_000_000.0,
    adjustment_factor=1.0,
    is_suspended=False,
    is_st=False,
  )
  state = PortfolioState(
    cash=0.0,
    positions={bar.stock_code: 10_000.0},
    target_codes={bar.stock_code},
  )

  result = _rebalance(
    state,
    {bar.stock_code: bar},
    {bar.stock_code: bar.close},
    bar.trade_date,
    target_exposure=0.0,
  )

  assert state.positions == {}
  assert state.current_exposure == 0.0
  assert result.turnover > 0


def test_platform_study_uses_its_full_exposure_variant_as_shadow() -> None:
  baseline = _variant(key="portfolio_risk_platform__baseline")
  risk_variant = _variant(
    key="portfolio_risk_platform__mdd40_10__risk0",
    exposure_rule="rolling_drawdown",
    exposure_lookback=20,
    risk_off_exposure=0.0,
    drawdown_trigger=0.10,
  )
  points = [_nav_point(index, 1.0 + index * 0.01) for index in range(19)]
  points.append(_nav_point(19, 0.90))
  states = {
    baseline.key: PortfolioState(nav_points=points),
    risk_variant.key: PortfolioState(),
  }

  _schedule_exposure_rebalances((baseline, risk_variant), states)

  assert states[risk_variant.key].pending_exposure == 0.0
  assert states[risk_variant.key].exposure_rebalance_pending is True


def test_training_metrics_include_cross_period_drawdown() -> None:
  points = [
    (date(2021, 1, 4), 1.0),
    (date(2021, 1, 5), 1.2),
    (date(2022, 1, 4), 0.96),
    (date(2022, 12, 30), 1.3),
  ]

  annualized_return, maximum_drawdown, calmar = _training_metrics(points)

  assert annualized_return > 0
  assert maximum_drawdown == pytest.approx(-0.2)
  assert calmar > 0
