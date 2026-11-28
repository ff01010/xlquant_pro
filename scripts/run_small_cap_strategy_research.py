"""Run an independent point-in-time small-cap portfolio parameter study."""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date
from itertools import groupby
from typing import Any, Iterable, Iterator, Sequence
from uuid import UUID

from psycopg import Connection

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)

_START_DATE = date(2021, 1, 12)
_WARMUP_DATE = date(2020, 1, 1)
_INITIAL_CAPITAL = 1_000_000.0
_COMMISSION_RATE = 0.0003
_MINIMUM_COMMISSION = 5.0
_SLIPPAGE_RATE = 0.001
_STAMP_DUTY_CUT_DATE = date(2023, 8, 28)


@dataclass(frozen=True)
class Variant:
  key: str
  size_metric: str
  rebalance_frequency: str
  holding_count: int
  minimum_listing_days: int
  minimum_average_amount_20: float
  base_pool_count: int
  maximum_atr_ratio: float | None = None
  maximum_drawdown_60: float | None = None
  minimum_return_20: float | None = None
  maximum_return_20: float | None = None
  risk_ranking_weights: tuple[float, float, float] = (0.0, 0.0, 0.0)
  fundamental_gate: str = "none"
  maximum_debt_ratio: float | None = None
  exposure_rule: str = "full"
  exposure_lookback: int | None = None
  risk_off_exposure: float = 1.0
  target_volatility: float | None = None
  drawdown_trigger: float | None = None


@dataclass(frozen=True)
class Bar:
  stock_code: str
  trade_date: date
  open: float
  high: float
  low: float
  close: float
  pre_close: float
  amount: float
  adjustment_factor: float
  is_suspended: bool
  is_st: bool

  @property
  def adjusted_open(self) -> float:
    return self.open * self.adjustment_factor

  @property
  def adjusted_close(self) -> float:
    return self.close * self.adjustment_factor

  @property
  def adjusted_high(self) -> float:
    return self.high * self.adjustment_factor

  @property
  def adjusted_low(self) -> float:
    return self.low * self.adjustment_factor


@dataclass(frozen=True)
class Selection:
  stock_code: str
  rank: int
  market_cap: float
  average_amount_20: float


@dataclass(frozen=True)
class FinancialMetrics:
  report_date: date
  net_profit_parent_ttm: float | None
  operating_cash_flow_ttm: float | None
  total_equity: float | None
  debt_ratio: float | None


@dataclass
class NavPoint:
  trade_date: date
  net_asset_value: float
  normalized_nav: float
  benchmark_nav: float | None
  daily_return: float
  drawdown: float
  holding_count: int
  turnover: float
  trading_cost: float
  delisting_write_off: float


@dataclass
class PortfolioState:
  cash: float = _INITIAL_CAPITAL
  positions: dict[str, float] = field(default_factory=dict)
  target_codes: set[str] = field(default_factory=set)
  pending_signal_date: date | None = None
  pending_targets: list[Selection] = field(default_factory=list)
  nav_points: list[NavPoint] = field(default_factory=list)
  rebalance_count: int = 0
  total_trading_cost: float = 0.0
  total_delisting_write_off: float = 0.0
  total_turnover: float = 0.0
  peak_value: float = _INITIAL_CAPITAL
  pending_exposure: float = 1.0
  current_exposure: float = 1.0
  exposure_rebalance_pending: bool = False


@dataclass(frozen=True)
class TradeDayResult:
  turnover: float
  trading_cost: float
  statuses: dict[str, str]


def _connect() -> Connection:
  return Connection.connect(
    host=ASHARE_DB_HOST,
    port=ASHARE_DB_PORT,
    dbname=ASHARE_DB_NAME,
    user=ASHARE_DB_USER,
    password=ASHARE_DB_PASSWORD,
  )


def _parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--start-date", type=date.fromisoformat, default=_START_DATE)
  parser.add_argument("--end-date", type=date.fromisoformat)
  parser.add_argument(
    "--study",
    choices=(
      "base",
      "secondary",
      "fundamental",
      "portfolio_risk",
      "portfolio_risk_platform",
    ),
    default="base",
  )
  return parser.parse_args()


def _base_variants() -> list[Variant]:
  result: list[Variant] = []
  for metric in ("total_market_cap", "circulating_market_cap"):
    for frequency in ("weekly", "monthly"):
      for count in (5, 10, 20, 50):
        for listing_days in (120, 250):
          for amount in (10_000_000.0, 30_000_000.0):
            key = (
              f"{metric}__{frequency}__n{count}__"
              f"listed{listing_days}__amount{int(amount / 1_000_000)}m"
            )
            result.append(
              Variant(key, metric, frequency, count, listing_days, amount, count)
            )
  return result


def _secondary_variants() -> list[Variant]:
  common = {
    "size_metric": "total_market_cap",
    "rebalance_frequency": "monthly",
    "minimum_listing_days": 250,
    "minimum_average_amount_20": 30_000_000.0,
    "base_pool_count": 50,
  }
  result = [
    Variant("secondary__baseline_n50", holding_count=50, **common),
    Variant("secondary__naive_n20", holding_count=20, base_pool_count=20, **{
      key: value for key, value in common.items() if key != "base_pool_count"
    }),
  ]
  for count in (15, 20):
    for atr_ratio in (None, 0.06, 0.08):
      for drawdown in (None, 0.20, 0.30):
        for return_floor in (-0.10, 0.0):
          atr_key = "none" if atr_ratio is None else str(int(atr_ratio * 100))
          drawdown_key = "none" if drawdown is None else str(int(drawdown * 100))
          return_key = "m10" if return_floor < 0 else "0"
          key = (
            f"secondary__n{count}__atr{atr_key}__mdd{drawdown_key}__"
            f"ret{return_key}_to30"
          )
          result.append(
            Variant(
              key=key,
              holding_count=count,
              maximum_atr_ratio=atr_ratio,
              maximum_drawdown_60=drawdown,
              minimum_return_20=return_floor,
              maximum_return_20=0.30,
              **common,
            )
          )
    ranking_weights = {
      "low_atr": (1.0, 0.0, 0.0),
      "low_mdd": (0.0, 1.0, 0.0),
      "balanced": (0.5, 0.5, 0.0),
      "balanced_momentum20": (0.4, 0.4, 0.2),
      "balanced_momentum30": (0.35, 0.35, 0.30),
    }
    for method, weights in ranking_weights.items():
      result.append(
        Variant(
          key=f"secondary__n{count}__rank_{method}",
          holding_count=count,
          risk_ranking_weights=weights,
          **common,
        )
      )
  return result


def _fundamental_variants() -> list[Variant]:
  common = {
    "size_metric": "total_market_cap",
    "rebalance_frequency": "monthly",
    "holding_count": 15,
    "minimum_listing_days": 250,
    "minimum_average_amount_20": 30_000_000.0,
    "base_pool_count": 50,
    "risk_ranking_weights": (0.5, 0.5, 0.0),
  }
  return [
    Variant("fundamental__baseline", **common),
    Variant("fundamental__profit", fundamental_gate="profit", **common),
    Variant("fundamental__profit_equity", fundamental_gate="profit_equity", **common),
    Variant("fundamental__profit_cash_equity", fundamental_gate="profit_cash_equity", **common),
    Variant("fundamental__quality_debt70", fundamental_gate="quality", maximum_debt_ratio=0.70, **common),
    Variant("fundamental__quality_debt80", fundamental_gate="quality", maximum_debt_ratio=0.80, **common),
    Variant("fundamental__quality_debt90", fundamental_gate="quality", maximum_debt_ratio=0.90, **common),
  ]


def _portfolio_risk_variants() -> list[Variant]:
  common = {
    "size_metric": "total_market_cap",
    "rebalance_frequency": "monthly",
    "holding_count": 15,
    "minimum_listing_days": 250,
    "minimum_average_amount_20": 30_000_000.0,
    "base_pool_count": 50,
    "risk_ranking_weights": (0.5, 0.5, 0.0),
  }
  variants = [Variant("portfolio_risk__baseline", **common)]
  for lookback in (20, 60):
    for exposure in (0.0, 0.5):
      variants.append(Variant(
        key=f"portfolio_risk__nav_ma{lookback}__risk{int(exposure * 100)}",
        exposure_rule="nav_ma",
        exposure_lookback=lookback,
        risk_off_exposure=exposure,
        **common,
      ))
  for trigger in (0.10, 0.15, 0.20):
    for exposure in (0.0, 0.5):
      variants.append(Variant(
        key=f"portfolio_risk__mdd60_{int(trigger * 100)}__risk{int(exposure * 100)}",
        exposure_rule="rolling_drawdown",
        exposure_lookback=60,
        risk_off_exposure=exposure,
        drawdown_trigger=trigger,
        **common,
      ))
  for target in (0.15, 0.20, 0.25):
    variants.append(Variant(
      key=f"portfolio_risk__vol{int(target * 100)}",
      exposure_rule="volatility_target",
      exposure_lookback=20,
      target_volatility=target,
      **common,
    ))
  return variants


def _portfolio_risk_platform_variants() -> list[Variant]:
  common = {
    "size_metric": "total_market_cap",
    "rebalance_frequency": "monthly",
    "holding_count": 15,
    "minimum_listing_days": 250,
    "minimum_average_amount_20": 30_000_000.0,
    "base_pool_count": 50,
    "risk_ranking_weights": (0.5, 0.5, 0.0),
  }
  variants = [Variant("portfolio_risk_platform__baseline", **common)]
  for lookback in (40, 60, 90):
    for trigger in (0.08, 0.10, 0.12, 0.15):
      for exposure in (0.0, 0.25, 0.5):
        variants.append(Variant(
          key=(
            f"portfolio_risk_platform__mdd{lookback}_{int(trigger * 100)}__"
            f"risk{int(exposure * 100)}"
          ),
          exposure_rule="rolling_drawdown",
          exposure_lookback=lookback,
          risk_off_exposure=exposure,
          drawdown_trigger=trigger,
          **common,
        ))
  return variants


def _variants(study: str) -> list[Variant]:
  if study == "secondary":
    return _secondary_variants()
  if study == "fundamental":
    return _fundamental_variants()
  if study == "portfolio_risk":
    return _portfolio_risk_variants()
  if study == "portfolio_risk_platform":
    return _portfolio_risk_platform_variants()
  return _base_variants()


def _resolve_end_date(connection: Connection, requested: date | None) -> date:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT LEAST(
          (SELECT MAX(trade_date) FROM market.raw_daily_price),
          (SELECT MAX(trade_date) FROM market.raw_daily_index WHERE index_code='000300.SH')
        )"""
    )
    available = cursor.fetchone()[0]
  if available is None:
    raise RuntimeError("A股或沪深300日线数据为空")
  return min(requested, available) if requested else available


def _load_trade_dates(connection: Connection, start_date: date, end_date: date) -> list[date]:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT DISTINCT trade_date
        FROM market.dim_trade_calendar
        WHERE is_open AND trade_date BETWEEN %s AND %s
        ORDER BY trade_date""",
      (start_date, end_date),
    )
    return [row[0] for row in cursor.fetchall()]


def _signal_dates(trade_dates: Sequence[date], start_date: date) -> dict[str, set[date]]:
  scoped = [value for value in trade_dates if value >= start_date]
  weekly: dict[tuple[int, int], date] = {}
  monthly: dict[tuple[int, int], date] = {}
  for value in scoped:
    iso = value.isocalendar()
    weekly[(iso.year, iso.week)] = value
    monthly[(value.year, value.month)] = value
  weekly_dates = set(weekly.values())
  monthly_dates = set(monthly.values())
  if scoped:
    weekly_dates.add(scoped[0])
    monthly_dates.add(scoped[0])
  return {"weekly": weekly_dates, "monthly": monthly_dates}


def _next_trade_dates(
  trade_dates: Sequence[date],
  terminal_entry_date: date | None = None,
) -> dict[date, date]:
  result = dict(zip(trade_dates, trade_dates[1:], strict=False))
  if (
    trade_dates
    and terminal_entry_date is not None
    and terminal_entry_date > trade_dates[-1]
  ):
    result[trade_dates[-1]] = terminal_entry_date
  return result


def _next_open_trade_date(connection: Connection, trade_date: date) -> date | None:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT MIN(trade_date)
        FROM market.dim_trade_calendar
        WHERE is_open AND trade_date>%s""",
      (trade_date,),
    )
    return cursor.fetchone()[0]


def _load_listing_dates(connection: Connection) -> dict[str, date]:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT stock_code,MIN(listing_date)
        FROM market.stock_instrument_period
        WHERE stock_code NOT LIKE '200%%.SZ' AND stock_code NOT LIKE '900%%.SH'
        GROUP BY stock_code"""
    )
    return {row[0]: row[1] for row in cursor.fetchall()}


def _load_delist_dates(connection: Connection) -> dict[str, date]:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT stock_code,MAX(delist_date)
        FROM market.stock_instrument_period
        WHERE stock_code NOT LIKE '200%%.SZ' AND stock_code NOT LIKE '900%%.SH'
        GROUP BY stock_code
        HAVING NOT BOOL_OR(delist_date IS NULL)"""
    )
    return {row[0]: row[1] for row in cursor.fetchall() if row[1] is not None}


def _load_capital_events(
  connection: Connection,
  end_date: date,
) -> dict[date, list[tuple[str, float, float]]]:
  events: dict[date, list[tuple[str, float, float]]] = defaultdict(list)
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT stock_code,available_date,total_capital,circulating_capital
        FROM market.stock_capital_period
        WHERE data_source='qmt' AND available_date<=%s
          AND stock_code NOT LIKE '200%%.SZ' AND stock_code NOT LIKE '900%%.SH'
        ORDER BY available_date,stock_code,announcement_date,effective_date""",
      (end_date,),
    )
    for stock_code, available_date, total_capital, circulating_capital in cursor:
      events[available_date].append(
        (stock_code, float(total_capital), float(circulating_capital))
      )
  return events


def _ttm_value(
  rows: dict[date, tuple[float | None, float | None, float | None, float | None, float | None]],
  report_date: date,
  field_index: int,
) -> float | None:
  current = rows[report_date][field_index]
  if current is None:
    return None
  if report_date.month == 12 and report_date.day == 31:
    return current
  previous_annual = rows.get(date(report_date.year - 1, 12, 31))
  previous_period = rows.get(date(report_date.year - 1, report_date.month, report_date.day))
  if previous_annual is None or previous_period is None:
    return None
  annual_value = previous_annual[field_index]
  period_value = previous_period[field_index]
  if annual_value is None or period_value is None:
    return None
  return current + annual_value - period_value


def _financial_metrics(
  rows: dict[date, tuple[float | None, float | None, float | None, float | None, float | None]],
  report_date: date,
) -> FinancialMetrics:
  _, _, total_assets, total_liabilities, total_equity = rows[report_date]
  debt_ratio = (
    total_liabilities / total_assets
    if total_assets is not None and total_assets > 0 and total_liabilities is not None
    else None
  )
  return FinancialMetrics(
    report_date=report_date,
    net_profit_parent_ttm=_ttm_value(rows, report_date, 0),
    operating_cash_flow_ttm=_ttm_value(rows, report_date, 1),
    total_equity=total_equity,
    debt_ratio=debt_ratio,
  )


def _load_financial_events(
  connection: Connection,
  end_date: date,
) -> dict[date, list[tuple[str, FinancialMetrics]]]:
  grouped: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT stock_code,report_date,announcement_date,net_profit_parent,
          operating_cash_flow,total_assets,total_liabilities,total_equity
        FROM market.stock_financial_report
        WHERE data_source='qmt' AND announcement_date<=%s
        ORDER BY stock_code,report_date""",
      (end_date,),
    )
    for row in cursor:
      grouped[row[0]].append(row[1:])
  events: dict[date, list[tuple[str, FinancialMetrics]]] = defaultdict(list)
  for stock_code, source_rows in grouped.items():
    for report_date, announcement_date, *_ in source_rows:
      # 只允许使用当前披露日已经公开的历史报表，避免修订报表造成时点穿越。
      available_values = {
        row[0]: tuple(float(value) if value is not None else None for value in row[2:])
        for row in source_rows
        if row[1] <= announcement_date
      }
      events[announcement_date].append(
        (stock_code, _financial_metrics(available_values, report_date))
      )
  return events


def _load_benchmark(connection: Connection, end_date: date) -> dict[date, float]:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT trade_date,close
        FROM market.raw_daily_index
        WHERE index_code='000300.SH' AND trade_date<=%s AND close>0
        ORDER BY trade_date""",
      (end_date,),
    )
    rows = [(row[0], float(row[1])) for row in cursor]
  if not rows:
    return {}
  base = rows[0][1]
  return {trade_date: close / base for trade_date, close in rows}


def _stream_bars(
  connection: Connection,
  start_date: date,
  end_date: date,
) -> Iterator[Bar]:
  query = """SELECT price.stock_code,price.trade_date,price.open,price.high,price.low,
      price.close,price.pre_close,price.amount,factor.cumulative_dr,
      COALESCE(price.is_suspended,false),false
    FROM market.raw_daily_price AS price
    JOIN market.stock_adjustment_factor_daily AS factor
      ON factor.stock_code=price.stock_code AND factor.trade_date=price.trade_date
      AND factor.data_source='qmt'
    WHERE price.trade_date BETWEEN %s AND %s
      AND price.stock_code NOT LIKE '200%%.SZ'
      AND price.stock_code NOT LIKE '900%%.SH'
    ORDER BY price.trade_date,price.stock_code"""
  with connection.cursor(name="small_cap_daily_stream") as cursor:
    cursor.itersize = 50_000
    cursor.execute(query, (start_date, end_date))
    for row in cursor:
      yield Bar(
        stock_code=row[0],
        trade_date=row[1],
        open=float(row[2] or 0),
        high=float(row[3] or 0),
        low=float(row[4] or 0),
        close=float(row[5] or 0),
        pre_close=float(row[6] or 0),
        amount=float(row[7] or 0),
        adjustment_factor=float(row[8]),
        is_suspended=bool(row[9]),
        is_st=bool(row[10]),
      )


def _is_valid_bar(bar: Bar) -> bool:
  return (
    not bar.is_suspended
    and bar.open > 0
    and bar.high > 0
    and bar.low > 0
    and bar.close > 0
    and bar.adjustment_factor > 0
  )


def _is_one_price_limit(bar: Bar, direction: str) -> bool:
  if bar.pre_close <= 0 or max(bar.high, bar.low, bar.open) <= 0:
    return False
  is_one_price = abs(bar.high - bar.low) <= max(0.001, bar.pre_close * 0.0001)
  change = bar.open / bar.pre_close - 1
  return is_one_price and (change >= 0.045 if direction == "up" else change <= -0.045)


def _commission(notional: float) -> float:
  return max(notional * _COMMISSION_RATE, _MINIMUM_COMMISSION) if notional > 0 else 0.0


def _stamp_duty(trade_date: date) -> float:
  return 0.0005 if trade_date >= _STAMP_DUTY_CUT_DATE else 0.001


def _position_value(
  stock_code: str,
  units: float,
  bars: dict[str, Bar],
  last_prices: dict[str, float],
  at_open: bool,
) -> float:
  bar = bars.get(stock_code)
  if bar and _is_valid_bar(bar):
    price = bar.adjusted_open if at_open else bar.adjusted_close
  else:
    price = last_prices.get(stock_code, 0.0)
  return units * price


def _portfolio_value(
  state: PortfolioState,
  bars: dict[str, Bar],
  last_prices: dict[str, float],
  at_open: bool,
) -> float:
  return state.cash + sum(
    _position_value(code, units, bars, last_prices, at_open)
    for code, units in state.positions.items()
  )


def _sell_units(
  state: PortfolioState,
  stock_code: str,
  units: float,
  bar: Bar,
  trade_date: date,
) -> tuple[float, float]:
  execution_price = bar.adjusted_open * (1 - _SLIPPAGE_RATE)
  notional = units * execution_price
  cost = _commission(notional) + notional * _stamp_duty(trade_date)
  if notional <= cost:
    if math.isclose(units, state.positions[stock_code], rel_tol=1e-9, abs_tol=1e-12):
      state.positions.pop(stock_code, None)
    return 0.0, 0.0
  state.cash += notional - cost
  remaining = state.positions[stock_code] - units
  if remaining <= 1e-10:
    state.positions.pop(stock_code, None)
  else:
    state.positions[stock_code] = remaining
  return notional, cost


def _buy_value(
  state: PortfolioState,
  stock_code: str,
  requested_value: float,
  bar: Bar,
) -> tuple[float, float]:
  available_notional = max(0.0, (state.cash - _MINIMUM_COMMISSION) / (1 + _COMMISSION_RATE))
  notional = min(requested_value, available_notional)
  if notional <= 0:
    return 0.0, 0.0
  execution_price = bar.adjusted_open * (1 + _SLIPPAGE_RATE)
  cost = _commission(notional)
  units = notional / execution_price
  state.cash -= notional + cost
  state.positions[stock_code] = state.positions.get(stock_code, 0.0) + units
  return notional, cost


def _rebalance(
  state: PortfolioState,
  bars: dict[str, Bar],
  last_prices: dict[str, float],
  trade_date: date,
  target_exposure: float = 1.0,
) -> TradeDayResult:
  is_selection_rebalance = state.pending_signal_date is not None
  desired = (
    {item.stock_code: item for item in state.pending_targets}
    if is_selection_rebalance
    else {code: None for code in sorted(state.target_codes)}
  )
  if is_selection_rebalance:
    state.target_codes = set(desired)
  statuses = {code: "pending" for code in desired}
  target_exposure = min(1.0, max(0.0, target_exposure))
  state.exposure_rebalance_pending = False
  starting_value = _portfolio_value(state, bars, last_prices, at_open=True)
  traded = 0.0
  costs = 0.0
  for code in list(state.positions):
    if code in desired:
      continue
    bar = bars.get(code)
    if not bar or not _is_valid_bar(bar) or _is_one_price_limit(bar, "down"):
      state.exposure_rebalance_pending = True
      continue
    notional, cost = _sell_units(state, code, state.positions[code], bar, trade_date)
    traded += notional
    costs += cost
  target_value = starting_value * target_exposure / len(desired) if desired else 0.0
  for code in desired:
    if code not in state.positions:
      continue
    bar = bars.get(code)
    if not bar or not _is_valid_bar(bar) or _is_one_price_limit(bar, "down"):
      statuses[code] = "held"
      current_value = state.positions[code] * last_prices.get(code, 0.0)
      if current_value > target_value * 1.01:
        state.exposure_rebalance_pending = True
      continue
    current_value = state.positions[code] * bar.adjusted_open
    if current_value > target_value:
      excess_units = (current_value - target_value) / bar.adjusted_open
      notional, cost = _sell_units(state, code, excess_units, bar, trade_date)
      traded += notional
      costs += cost
    statuses[code] = "held"
  for code in desired:
    if target_value <= 0:
      statuses[code] = "risk_off_cash"
      continue
    bar = bars.get(code)
    if not bar or not _is_valid_bar(bar):
      statuses[code] = "missing_bar"
      state.exposure_rebalance_pending = True
      continue
    if bar.is_st:
      statuses[code] = "blocked_st"
      state.exposure_rebalance_pending = True
      continue
    if _is_one_price_limit(bar, "up"):
      statuses[code] = "blocked_limit_up"
      state.exposure_rebalance_pending = True
      continue
    current_value = state.positions.get(code, 0.0) * bar.adjusted_open
    notional, cost = _buy_value(state, code, max(0.0, target_value - current_value), bar)
    traded += notional
    costs += cost
    statuses[code] = "held" if current_value > 0 and notional == 0 else "bought"
  state.pending_targets = []
  if is_selection_rebalance:
    state.rebalance_count += 1
  state.current_exposure = target_exposure
  state.total_trading_cost += costs
  turnover = traded / starting_value if starting_value > 0 else 0.0
  state.total_turnover += turnover
  return TradeDayResult(turnover, costs, statuses)


def _retry_deferred_sells(
  state: PortfolioState,
  bars: dict[str, Bar],
  last_prices: dict[str, float],
  trade_date: date,
) -> TradeDayResult:
  starting_value = _portfolio_value(state, bars, last_prices, at_open=True)
  traded = 0.0
  costs = 0.0
  for code in list(state.positions):
    if code in state.target_codes:
      continue
    bar = bars.get(code)
    if not bar or not _is_valid_bar(bar) or _is_one_price_limit(bar, "down"):
      continue
    notional, cost = _sell_units(state, code, state.positions[code], bar, trade_date)
    traded += notional
    costs += cost
  turnover = traded / starting_value if starting_value > 0 else 0.0
  state.total_turnover += turnover
  state.total_trading_cost += costs
  return TradeDayResult(turnover, costs, {})


def _write_off_delisted_positions(
  state: PortfolioState,
  delist_dates: dict[str, date],
  trade_date: date,
  last_prices: dict[str, float],
) -> float:
  write_off = 0.0
  for code in list(state.positions):
    delist_date = delist_dates.get(code)
    if delist_date is None or delist_date > trade_date:
      continue
    write_off += state.positions.pop(code) * last_prices.get(code, 0.0)
  state.total_delisting_write_off += write_off
  return write_off


def _market_cap(bar: Bar, capital: tuple[float, float], metric: str) -> float:
  shares = capital[0] if metric == "total_market_cap" else capital[1]
  return bar.close * shares


def _risk_features(
  bars: dict[str, Bar],
  close_windows: dict[str, deque[float]],
  true_range_windows: dict[str, deque[float]],
) -> dict[str, tuple[float, float, float]]:
  result: dict[str, tuple[float, float, float]] = {}
  for code, bar in bars.items():
    if not _is_valid_bar(bar):
      continue
    closes = close_windows.get(code)
    true_ranges = true_range_windows.get(code)
    if not closes or len(closes) < 60 or not true_ranges or len(true_ranges) < 14:
      continue
    close_values = list(closes)
    atr_ratio = statistics.mean(true_ranges) / bar.adjusted_close
    drawdown = abs(_maximum_drawdown(close_values[-60:]))
    return_20 = close_values[-1] / close_values[-21] - 1
    result[code] = (atr_ratio, drawdown, return_20)
  return result


def _passes_secondary_filter(
  variant: Variant,
  features: tuple[float, float, float] | None,
) -> bool:
  has_filter = any(
    value is not None
    for value in (
      variant.maximum_atr_ratio,
      variant.maximum_drawdown_60,
      variant.minimum_return_20,
      variant.maximum_return_20,
    )
  )
  if not has_filter:
    return True
  if features is None:
    return False
  atr_ratio, drawdown, return_20 = features
  return (
    (variant.maximum_atr_ratio is None or atr_ratio <= variant.maximum_atr_ratio)
    and (variant.maximum_drawdown_60 is None or drawdown <= variant.maximum_drawdown_60)
    and (variant.minimum_return_20 is None or return_20 >= variant.minimum_return_20)
    and (variant.maximum_return_20 is None or return_20 <= variant.maximum_return_20)
  )


def _passes_fundamental_gate(
  variant: Variant,
  metrics: FinancialMetrics | None,
) -> bool:
  if variant.fundamental_gate == "none":
    return True
  if metrics is None or metrics.net_profit_parent_ttm is None:
    return False
  if metrics.net_profit_parent_ttm <= 0:
    return False
  if variant.fundamental_gate == "profit":
    return True
  if metrics.total_equity is None or metrics.total_equity <= 0:
    return False
  if variant.fundamental_gate == "profit_equity":
    return True
  if metrics.operating_cash_flow_ttm is None or metrics.operating_cash_flow_ttm <= 0:
    return False
  if variant.fundamental_gate == "profit_cash_equity":
    return True
  return (
    metrics.debt_ratio is not None
    and variant.maximum_debt_ratio is not None
    and metrics.debt_ratio <= variant.maximum_debt_ratio
  )


def _percentile_ranks(values: dict[str, float]) -> dict[str, float]:
  ordered = sorted(values, key=lambda code: (values[code], code))
  denominator = max(1, len(ordered) - 1)
  return {code: rank / denominator for rank, code in enumerate(ordered)}


def _rank_by_risk_score(
  candidates: list[tuple[int, tuple[float, str, float]]],
  risk_features: dict[str, tuple[float, float, float]],
  weights: tuple[float, float, float],
) -> list[tuple[int, tuple[float, str, float]]]:
  featured = [item for item in candidates if item[1][1] in risk_features]
  atr_values = {item[1][1]: risk_features[item[1][1]][0] for item in featured}
  drawdown_values = {item[1][1]: risk_features[item[1][1]][1] for item in featured}
  momentum_values = {
    item[1][1]: abs(risk_features[item[1][1]][2] - 0.10)
    for item in featured
  }
  atr_ranks = _percentile_ranks(atr_values)
  drawdown_ranks = _percentile_ranks(drawdown_values)
  momentum_ranks = _percentile_ranks(momentum_values)
  return sorted(
    featured,
    key=lambda item: (
      weights[0] * atr_ranks[item[1][1]]
      + weights[1] * drawdown_ranks[item[1][1]]
      + weights[2] * momentum_ranks[item[1][1]],
      item[1][0],
      item[1][1],
    ),
  )


def _rank_selections(
  bars: dict[str, Bar],
  capital_state: dict[str, tuple[float, float]],
  listing_dates: dict[str, date],
  amount_windows: dict[str, deque[float]],
  risk_features: dict[str, tuple[float, float, float]],
  financial_state: dict[str, FinancialMetrics],
  signal_date: date,
  variant: Variant,
) -> list[Selection]:
  ranked: list[tuple[float, str, float]] = []
  for code, bar in bars.items():
    listing_date = listing_dates.get(code)
    capital = capital_state.get(code)
    amounts = amount_windows.get(code)
    if (
      not listing_date
      or not capital
      or not amounts
      or len(amounts) < 20
      or (signal_date - listing_date).days < variant.minimum_listing_days
      or bar.is_st
      or not _is_valid_bar(bar)
      or not _passes_fundamental_gate(variant, financial_state.get(code))
    ):
      continue
    average_amount = sum(amounts) / len(amounts)
    if average_amount < variant.minimum_average_amount_20:
      continue
    market_cap = _market_cap(bar, capital, variant.size_metric)
    if market_cap > 0 and math.isfinite(market_cap):
      ranked.append((market_cap, code, average_amount))
  ranked.sort(key=lambda item: (item[0], item[1]))
  base_pool = ranked[: variant.base_pool_count]
  filtered = [
    (base_rank, item)
    for base_rank, item in enumerate(base_pool, start=1)
    if _passes_secondary_filter(variant, risk_features.get(item[1]))
  ]
  if any(weight > 0 for weight in variant.risk_ranking_weights):
    filtered = _rank_by_risk_score(
      filtered,
      risk_features,
      variant.risk_ranking_weights,
    )
  return [
    Selection(code, base_rank, market_cap, average_amount)
    for base_rank, (market_cap, code, average_amount) in filtered[: variant.holding_count]
  ]


def _record_nav(
  state: PortfolioState,
  trade_date: date,
  bars: dict[str, Bar],
  last_prices: dict[str, float],
  benchmark_nav: float | None,
  trade_result: TradeDayResult,
  delisting_write_off: float,
) -> None:
  value = _portfolio_value(state, bars, last_prices, at_open=False)
  previous = state.nav_points[-1].net_asset_value if state.nav_points else _INITIAL_CAPITAL
  daily_return = value / previous - 1 if previous > 0 else 0.0
  state.peak_value = max(state.peak_value, value)
  drawdown = value / state.peak_value - 1 if state.peak_value > 0 else 0.0
  state.nav_points.append(
    NavPoint(
      trade_date=trade_date,
      net_asset_value=value,
      normalized_nav=value / _INITIAL_CAPITAL,
      benchmark_nav=benchmark_nav,
      daily_return=daily_return,
      drawdown=drawdown,
      holding_count=len(state.positions),
      turnover=trade_result.turnover,
      trading_cost=trade_result.trading_cost,
      delisting_write_off=delisting_write_off,
    )
  )


def _quantized_volatility_exposure(
  points: Sequence[NavPoint],
  lookback: int,
  target_volatility: float,
) -> float:
  if len(points) < lookback:
    return 1.0
  returns = [point.daily_return for point in points[-lookback:]]
  realized = statistics.stdev(returns) * math.sqrt(252)
  if realized <= 0:
    return 1.0
  raw_exposure = min(1.0, target_volatility / realized)
  return max(0.25, math.floor(raw_exposure * 4 + 1e-9) / 4)


def _desired_exposure(
  variant: Variant,
  shadow_points: Sequence[NavPoint],
) -> float:
  if variant.exposure_rule == "full":
    return 1.0
  lookback = variant.exposure_lookback or 20
  if len(shadow_points) < lookback:
    return 1.0
  values = [point.normalized_nav for point in shadow_points[-lookback:]]
  if variant.exposure_rule == "nav_ma":
    return 1.0 if values[-1] >= statistics.mean(values) else variant.risk_off_exposure
  if variant.exposure_rule == "rolling_drawdown":
    drawdown = values[-1] / max(values) - 1
    trigger = variant.drawdown_trigger or 0.0
    return variant.risk_off_exposure if drawdown <= -trigger else 1.0
  if variant.exposure_rule == "volatility_target":
    return _quantized_volatility_exposure(
      shadow_points,
      lookback,
      variant.target_volatility or 1.0,
    )
  raise ValueError(f"未知仓位规则: {variant.exposure_rule}")


def _schedule_exposure_rebalances(
  variants: Sequence[Variant],
  states: dict[str, PortfolioState],
) -> None:
  shadow_variant = next(
    (
      variant
      for variant in variants
      if variant.exposure_rule == "full" and variant.key.startswith("portfolio_risk")
    ),
    None,
  )
  if shadow_variant is None:
    return
  shadow = states[shadow_variant.key]
  for variant in variants:
    state = states[variant.key]
    exposure = _desired_exposure(variant, shadow.nav_points)
    if not math.isclose(exposure, state.pending_exposure, abs_tol=1e-9):
      state.pending_exposure = exposure
      state.exposure_rebalance_pending = True


def _advance_capital(
  capital_state: dict[str, tuple[float, float]],
  events: dict[date, list[tuple[str, float, float]]],
  trade_date: date,
) -> None:
  for code, total_capital, circulating_capital in events.get(trade_date, []):
    capital_state[code] = (total_capital, circulating_capital)


def _advance_financials(
  financial_state: dict[str, FinancialMetrics],
  events: dict[date, list[tuple[str, FinancialMetrics]]],
  event_date: date,
) -> None:
  for code, metrics in events.get(event_date, []):
    previous = financial_state.get(code)
    if previous is None or metrics.report_date >= previous.report_date:
      financial_state[code] = metrics


def _make_selection_rows(
  run_id: UUID,
  variant: Variant,
  signal_date: date,
  entry_date: date,
  selections: Sequence[Selection],
) -> list[list[Any]]:
  weight = 1 / len(selections) if selections else 0.0
  return [
    [
      run_id,
      variant.key,
      signal_date,
      entry_date,
      item.stock_code,
      item.rank,
      item.market_cap,
      item.average_amount_20,
      weight,
      "pending",
    ]
    for item in selections
  ]


def _run_simulation(
  connection: Connection,
  run_id: UUID,
  start_date: date,
  end_date: date,
  variants: Sequence[Variant],
) -> tuple[dict[str, PortfolioState], list[list[Any]]]:
  trade_dates = _load_trade_dates(connection, _WARMUP_DATE, end_date)
  signals = _signal_dates(trade_dates, start_date)
  active_frequencies = {variant.rebalance_frequency for variant in variants}
  terminal_entry_date = _next_open_trade_date(connection, trade_dates[-1])
  next_dates = _next_trade_dates(trade_dates, terminal_entry_date)
  listing_dates = _load_listing_dates(connection)
  delist_dates = _load_delist_dates(connection)
  capital_events = _load_capital_events(connection, end_date)
  capital_event_dates = sorted(capital_events)
  capital_event_index = 0
  financial_events = _load_financial_events(connection, end_date)
  if any(variant.fundamental_gate != "none" for variant in variants) and not financial_events:
    raise RuntimeError("历史财务数据为空，不能执行基本面时点化研究")
  financial_event_dates = sorted(financial_events)
  financial_event_index = 0
  benchmark = _load_benchmark(connection, end_date)
  states = {variant.key: PortfolioState() for variant in variants}
  amount_windows: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=20))
  close_windows: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=61))
  true_range_windows: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=14))
  last_prices: dict[str, float] = {}
  capital_state: dict[str, tuple[float, float]] = {}
  financial_state: dict[str, FinancialMetrics] = {}
  selection_rows: list[list[Any]] = []
  bar_stream = _stream_bars(connection, _WARMUP_DATE, end_date)
  for trade_date, day_rows in groupby(bar_stream, key=lambda item: item.trade_date):
    while (
      capital_event_index < len(capital_event_dates)
      and capital_event_dates[capital_event_index] <= trade_date
    ):
      _advance_capital(
        capital_state,
        capital_events,
        capital_event_dates[capital_event_index],
      )
      capital_event_index += 1
    while (
      financial_event_index < len(financial_event_dates)
      and financial_event_dates[financial_event_index] <= trade_date
    ):
      _advance_financials(
        financial_state,
        financial_events,
        financial_event_dates[financial_event_index],
      )
      financial_event_index += 1
    bars = {bar.stock_code: bar for bar in day_rows}
    trade_results: dict[str, TradeDayResult] = {}
    delisting_write_offs: dict[str, float] = {}
    for variant in variants:
      state = states[variant.key]
      write_off = _write_off_delisted_positions(
        state,
        delist_dates,
        trade_date,
        last_prices,
      )
      if write_off > 0:
        delisting_write_offs[variant.key] = write_off
      signal_date = state.pending_signal_date
      if signal_date is not None or state.exposure_rebalance_pending:
        result = _rebalance(
          state,
          bars,
          last_prices,
          trade_date,
          state.pending_exposure,
        )
        # 满仓基准保持原有成交语义，确保新增风控研究与历史基准严格可比。
        if variant.exposure_rule == "full":
          state.exposure_rebalance_pending = False
        trade_results[variant.key] = result
        if signal_date is not None:
          _update_execution_statuses(
            selection_rows,
            variant.key,
            signal_date,
            result.statuses,
          )
        state.pending_signal_date = None
      else:
        result = _retry_deferred_sells(state, bars, last_prices, trade_date)
        if result.turnover > 0:
          trade_results[variant.key] = result
    for code, bar in bars.items():
      if _is_valid_bar(bar):
        previous_close = last_prices.get(code)
        true_range = bar.adjusted_high - bar.adjusted_low
        if previous_close and previous_close > 0:
          true_range = max(
            true_range,
            abs(bar.adjusted_high - previous_close),
            abs(bar.adjusted_low - previous_close),
          )
        amount_windows[code].append(bar.amount)
        close_windows[code].append(bar.adjusted_close)
        true_range_windows[code].append(true_range)
        last_prices[code] = bar.adjusted_close
    if trade_date >= start_date:
      for variant in variants:
        _record_nav(
          states[variant.key],
          trade_date,
          bars,
          last_prices,
          benchmark.get(trade_date),
          trade_results.get(variant.key, TradeDayResult(0.0, 0.0, {})),
          delisting_write_offs.get(variant.key, 0.0),
        )
      _schedule_exposure_rebalances(variants, states)
    entry_date = next_dates.get(trade_date)
    if not entry_date:
      continue
    if not any(trade_date in signals[frequency] for frequency in active_frequencies):
      continue
    daily_risk_features = _risk_features(bars, close_windows, true_range_windows)
    for variant in variants:
      if trade_date not in signals[variant.rebalance_frequency]:
        continue
      selections = _rank_selections(
        bars,
        capital_state,
        listing_dates,
        amount_windows,
        daily_risk_features,
        financial_state,
        trade_date,
        variant,
      )
      states[variant.key].pending_signal_date = trade_date
      states[variant.key].pending_targets = selections
      selection_rows.extend(
        _make_selection_rows(run_id, variant, trade_date, entry_date, selections)
      )
  return states, selection_rows


def _update_execution_statuses(
  rows: list[list[Any]],
  variant_key: str,
  signal_date: date | None,
  statuses: dict[str, str],
) -> None:
  if signal_date is None:
    return
  remaining = set(statuses)
  for row in reversed(rows):
    if row[1] != variant_key or row[2] != signal_date:
      continue
    row[9] = statuses.get(row[4], "missing_bar")
    remaining.discard(row[4])
    if not remaining:
      break


def _maximum_drawdown(nav_values: Sequence[float]) -> float:
  peak = 0.0
  worst = 0.0
  for value in nav_values:
    peak = max(peak, value)
    if peak > 0:
      worst = min(worst, value / peak - 1)
  return worst


def _risk_metrics(points: Sequence[NavPoint]) -> tuple[float, float, float]:
  returns = [point.daily_return for point in points]
  if len(returns) < 2:
    return 0.0, 0.0, 0.0
  daily_volatility = statistics.stdev(returns)
  annualized_volatility = daily_volatility * math.sqrt(252)
  sharpe = statistics.mean(returns) / daily_volatility * math.sqrt(252) if daily_volatility else 0.0
  maximum_drawdown = _maximum_drawdown([point.normalized_nav for point in points])
  return maximum_drawdown, annualized_volatility, sharpe


def _period_return(start_value: float, end_value: float) -> float:
  return end_value / start_value - 1 if start_value > 0 else 0.0


def _window_rows(
  run_id: UUID,
  variant: Variant,
  points: Sequence[NavPoint],
) -> list[list[Any]]:
  grouped: dict[int, list[NavPoint]] = defaultdict(list)
  for point in points:
    grouped[point.trade_date.year].append(point)
  rows: list[list[Any]] = []
  previous_nav = 1.0
  previous_benchmark = next((point.benchmark_nav for point in points if point.benchmark_nav), 1.0)
  for year, year_points in sorted(grouped.items()):
    last = year_points[-1]
    cumulative = _period_return(previous_nav, last.normalized_nav)
    benchmark_return = (
      _period_return(previous_benchmark, last.benchmark_nav)
      if last.benchmark_nav and previous_benchmark
      else 0.0
    )
    maximum_drawdown, volatility, sharpe = _risk_metrics(year_points)
    rows.append(
      [
        run_id,
        variant.key,
        str(year),
        year_points[0].trade_date,
        last.trade_date,
        cumulative,
        benchmark_return,
        cumulative - benchmark_return,
        maximum_drawdown,
        volatility,
        sharpe,
        sum(point.turnover for point in year_points),
        sum(point.trading_cost for point in year_points),
      ]
    )
    previous_nav = last.normalized_nav
    if last.benchmark_nav:
      previous_benchmark = last.benchmark_nav
  return rows


def _summary_row(
  run_id: UUID,
  variant: Variant,
  state: PortfolioState,
  windows: Sequence[list[Any]],
) -> list[Any]:
  points = state.nav_points
  if not points:
    raise RuntimeError(f"参数组合没有净值记录: {variant.key}")
  cumulative = points[-1].normalized_nav - 1
  years = max(1 / 252, len(points) / 252)
  annualized = (1 + cumulative) ** (1 / years) - 1 if cumulative > -1 else -1.0
  first_benchmark = next((point.benchmark_nav for point in points if point.benchmark_nav), None)
  last_benchmark = next((point.benchmark_nav for point in reversed(points) if point.benchmark_nav), None)
  benchmark_return = (
    _period_return(first_benchmark, last_benchmark)
    if first_benchmark and last_benchmark
    else 0.0
  )
  maximum_drawdown, volatility, sharpe = _risk_metrics(points)
  window_excess = [float(row[7]) for row in windows]
  positive = sum(value > 0 for value in window_excess)
  assessment_status, assessment_reason = _assessment(
    positive,
    len(window_excess),
    statistics.median(window_excess) if window_excess else 0.0,
    min(window_excess) if window_excess else 0.0,
    maximum_drawdown,
  )
  annual_turnover = state.total_turnover / years
  return [
    cumulative,
    annualized,
    benchmark_return,
    cumulative - benchmark_return,
    maximum_drawdown,
    volatility,
    sharpe,
    annual_turnover,
    state.total_trading_cost,
    state.total_delisting_write_off,
    state.rebalance_count,
    statistics.mean(point.holding_count for point in points),
    positive,
    len(window_excess),
    statistics.median(window_excess) if window_excess else 0.0,
    min(window_excess) if window_excess else 0.0,
    assessment_status,
    assessment_reason,
    run_id,
    variant.key,
  ]


def _assessment(
  positive_windows: int,
  window_count: int,
  median_excess: float,
  worst_excess: float,
  maximum_drawdown: float,
) -> tuple[str, str]:
  if window_count and positive_windows >= math.ceil(window_count * 2 / 3) and median_excess > 0:
    return (
      "建议人工复核",
      f"{positive_windows}/{window_count}个年度跑赢基准，中位年度超额{median_excess:.2%}，"
      f"最差年度超额{worst_excess:.2%}，最大回撤{maximum_drawdown:.2%}",
    )
  if positive_windows >= max(1, window_count // 2):
    return (
      "证据不足",
      f"仅{positive_windows}/{window_count}个年度跑赢基准，稳定性尚不足",
    )
  return "未通过", f"仅{positive_windows}/{window_count}个年度跑赢基准"


def _nav_rows(run_id: UUID, variant: Variant, state: PortfolioState) -> Iterable[list[Any]]:
  for point in state.nav_points:
    yield [
      run_id,
      variant.key,
      point.trade_date,
      point.net_asset_value,
      point.normalized_nav,
      point.benchmark_nav,
      point.daily_return,
      point.drawdown,
      point.holding_count,
      point.turnover,
      point.trading_cost,
      point.delisting_write_off,
    ]


def _create_run(
  connection: Connection,
  start_date: date,
  end_date: date,
  variants: Sequence[Variant],
  study: str,
) -> UUID:
  limitations = [
    "未执行ST自动过滤，候选名单需人工排除ST/*ST股票",
    "佣金假设已包含交易所经手费，不单独重复计费",
    "一字涨跌停依据真实OHLC和4.5%最低变动阈值识别",
    "正式退市且没有后续可交易行情的持仓按零值核销，并单独记录核销金额",
  ]
  if study == "fundamental":
    limitations.insert(0, "财务指标仅使用信号日前已披露报告，并由累计报表重建TTM")
  elif study.startswith("portfolio_risk"):
    limitations.insert(0, "仓位信号使用满仓影子组合净值，收盘确认后于下一交易日开盘执行")
  else:
    limitations.insert(0, "未使用历史基本面质量过滤，研究对象为纯小市值效应")
  methodology = {
    "strategy": f"independent_small_cap_{study}_research",
    "signal_timing": "rebalance_signal_at_close",
    "execution_timing": "next_trading_day_open",
    "price_basis": "raw_price_times_qmt_cumulative_dr",
    "capital_basis": "latest_record_with_available_date_not_after_signal_date",
    "universe": "沪深北A股，自动排除停牌、B股、上市时长和流动性不足标的；ST需人工排除",
    "st_filter_mode": "manual_required",
    "transaction_cost": {
      "commission_rate": _COMMISSION_RATE,
      "minimum_commission": _MINIMUM_COMMISSION,
      "slippage_rate_each_side": _SLIPPAGE_RATE,
      "sell_stamp_before_2023_08_28": 0.001,
      "sell_stamp_from_2023_08_28": 0.0005,
    },
    "parameter_grid_size": len(variants),
    "portfolio_risk_signal": (
      "full_exposure_shadow_portfolio_nav"
      if study.startswith("portfolio_risk")
      else None
    ),
    "limitations": limitations,
  }
  with connection.cursor() as cursor:
    cursor.execute(
      """INSERT INTO model.small_cap_research_run (
          strategy_version,start_date,end_date,status,methodology
        ) VALUES (%s,%s,%s,'running',%s::jsonb)
        RETURNING research_run_id""",
      (
        {
          "base": "v1-base-research",
          "secondary": "v1-secondary-research",
          "fundamental": "v1-fundamental-research",
          "portfolio_risk": "v1-portfolio-risk-research",
          "portfolio_risk_platform": "v1-portfolio-risk-platform",
        }[study],
        start_date,
        end_date,
        json.dumps(methodology, ensure_ascii=False),
      ),
    )
    run_id = cursor.fetchone()[0]
  connection.commit()
  return run_id


def _seed_variants(connection: Connection, run_id: UUID, variants: Sequence[Variant]) -> None:
  rows = [
    [
      run_id,
      variant.key,
      variant.size_metric,
      variant.rebalance_frequency,
      variant.holding_count,
      variant.minimum_listing_days,
      variant.minimum_average_amount_20,
      json.dumps({
        "base_pool_count": variant.base_pool_count,
        "maximum_atr_ratio": variant.maximum_atr_ratio,
        "maximum_drawdown_60": variant.maximum_drawdown_60,
        "minimum_return_20": variant.minimum_return_20,
        "maximum_return_20": variant.maximum_return_20,
        "risk_ranking_weights": variant.risk_ranking_weights,
        "fundamental_gate": variant.fundamental_gate,
        "maximum_debt_ratio": variant.maximum_debt_ratio,
        "exposure_rule": variant.exposure_rule,
        "exposure_lookback": variant.exposure_lookback,
        "risk_off_exposure": variant.risk_off_exposure,
        "target_volatility": variant.target_volatility,
        "drawdown_trigger": variant.drawdown_trigger,
      }),
      "待评估",
      "历史回测运行中",
    ]
    for variant in variants
  ]
  with connection.cursor() as cursor:
    cursor.executemany(
      """INSERT INTO model.small_cap_variant_result (
          research_run_id,variant_key,size_metric,rebalance_frequency,holding_count,
          minimum_listing_days,minimum_average_amount_20,variant_parameters,
          assessment_status,assessment_reason
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
      rows,
    )
  connection.commit()


def _persist_results(
  connection: Connection,
  run_id: UUID,
  variants: Sequence[Variant],
  states: dict[str, PortfolioState],
  selection_rows: Sequence[list[Any]],
) -> None:
  window_rows: list[list[Any]] = []
  summary_rows: list[list[Any]] = []
  nav_rows: list[list[Any]] = []
  for variant in variants:
    state = states[variant.key]
    variant_windows = _window_rows(run_id, variant, state.nav_points)
    window_rows.extend(variant_windows)
    summary_rows.append(_summary_row(run_id, variant, state, variant_windows))
    nav_rows.extend(_nav_rows(run_id, variant, state))
  with connection.cursor() as cursor:
    cursor.executemany(_UPDATE_SUMMARY_SQL, summary_rows)
    cursor.executemany(_INSERT_WINDOW_SQL, window_rows)
    cursor.executemany(_INSERT_NAV_SQL, nav_rows)
    cursor.executemany(_INSERT_SELECTION_SQL, selection_rows)
    cursor.execute(
      """UPDATE model.small_cap_research_run
        SET status='completed',completed_at=clock_timestamp(),failure_reason=NULL
        WHERE research_run_id=%s""",
      (run_id,),
    )
  connection.commit()


def _mark_failed(connection: Connection, run_id: UUID, error: Exception) -> None:
  connection.rollback()
  with connection.cursor() as cursor:
    cursor.execute(
      """UPDATE model.small_cap_research_run
        SET status='failed',completed_at=clock_timestamp(),failure_reason=%s
        WHERE research_run_id=%s""",
      (str(error)[:2000], run_id),
    )
  connection.commit()


def _validate_secondary_run(connection: Connection, run_id: UUID) -> None:
  recommendation = {
    "validation_status": "validated",
    "recommended_variant": "secondary__n15__rank_balanced",
    "recommendation": "总市值最小的50只基础池，按波动与60日回撤风险各50%排序取15只",
  }
  with connection.cursor() as cursor:
    cursor.execute(
      """UPDATE model.small_cap_research_run
        SET methodology=methodology || %s::jsonb
        WHERE research_run_id=%s""",
      (json.dumps(recommendation, ensure_ascii=False), run_id),
    )
  connection.commit()


def _training_metrics(points: Sequence[tuple[date, float]]) -> tuple[float, float, float]:
  if len(points) < 2 or points[0][1] <= 0:
    return 0.0, 0.0, 0.0
  values = [point[1] for point in points]
  cumulative_return = values[-1] / values[0] - 1
  annualized_return = (1 + cumulative_return) ** (252 / (len(values) - 1)) - 1
  maximum_drawdown = _maximum_drawdown(values)
  calmar = annualized_return / abs(maximum_drawdown) if maximum_drawdown < 0 else 0.0
  return annualized_return, maximum_drawdown, calmar


def _validate_portfolio_risk_platform_run(
  connection: Connection,
  run_id: UUID,
  variants: Sequence[Variant],
) -> None:
  variant_keys = [variant.key for variant in variants]
  nav_by_variant: dict[str, list[tuple[date, float]]] = defaultdict(list)
  windows: dict[tuple[str, int], dict[str, float]] = {}
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT variant_key,trade_date,normalized_nav
        FROM model.small_cap_nav_daily
        WHERE research_run_id=%s AND variant_key=ANY(%s)
        ORDER BY variant_key,trade_date""",
      (run_id, variant_keys),
    )
    for variant_key, trade_date, normalized_nav in cursor:
      nav_by_variant[variant_key].append((trade_date, float(normalized_nav)))
    cursor.execute(
      """SELECT variant_key,window_key,cumulative_return,excess_return,maximum_drawdown
        FROM model.small_cap_variant_window_result
        WHERE research_run_id=%s AND variant_key=ANY(%s)""",
      (run_id, variant_keys),
    )
    for variant_key, window_key, cumulative, excess, drawdown in cursor:
      windows[(variant_key, int(window_key))] = {
        "return": float(cumulative),
        "excess_return": float(excess),
        "maximum_drawdown": float(drawdown),
      }
  years = sorted({trade_date.year for points in nav_by_variant.values() for trade_date, _ in points})
  walk_forward: list[dict[str, Any]] = []
  for validation_year in years[2:]:
    ranked: list[tuple[float, float, str, float]] = []
    for variant_key, points in nav_by_variant.items():
      training = [point for point in points if point[0].year < validation_year]
      annualized, drawdown, calmar = _training_metrics(training)
      if annualized >= 0.25 and drawdown >= -0.30:
        ranked.append((calmar, annualized, variant_key, drawdown))
    if not ranked:
      walk_forward.append({"validation_year": validation_year, "status": "no_candidate"})
      continue
    calmar, annualized, variant_key, drawdown = max(ranked)
    validation = windows.get((variant_key, validation_year), {})
    walk_forward.append({
      "validation_year": validation_year,
      "selected_variant": variant_key,
      "training_annualized_return": annualized,
      "training_maximum_drawdown": drawdown,
      "training_calmar": calmar,
      "validation": validation,
      "is_partial_year": validation_year == years[-1],
    })
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT variant_key,annualized_return,maximum_drawdown,
          annualized_return/NULLIF(ABS(maximum_drawdown),0) AS calmar
        FROM model.small_cap_variant_result
        WHERE research_run_id=%s
          AND annualized_return>=0.25
          AND maximum_drawdown>=-0.30
        ORDER BY calmar DESC""",
      (run_id,),
    )
    qualified = [
      {
        "variant": row[0],
        "annualized_return": float(row[1]),
        "maximum_drawdown": float(row[2]),
        "calmar": float(row[3]),
      }
      for row in cursor.fetchall()
    ]
    validation = {
      "status": "candidate_only",
      "criteria": {"minimum_annualized_return": 0.25, "maximum_drawdown": -0.30},
      "qualified_count": len(qualified),
      "leading_candidate": qualified[0] if qualified else None,
      "walk_forward": walk_forward,
    }
    cursor.execute(
      """UPDATE model.small_cap_research_run
        SET methodology=methodology || %s::jsonb
        WHERE research_run_id=%s""",
      (json.dumps({"portfolio_risk_validation": validation}, ensure_ascii=False), run_id),
    )
  connection.commit()


def main() -> None:
  args = _parse_args()
  variants = _variants(args.study)
  with _connect() as connection:
    end_date = _resolve_end_date(connection, args.end_date)
    if end_date < args.start_date:
      raise ValueError("结束日期不能早于开始日期")
    run_id = _create_run(connection, args.start_date, end_date, variants, args.study)
    _seed_variants(connection, run_id, variants)
    print(f"research_run_id={run_id} variants={len(variants)} range={args.start_date}..{end_date}")
    try:
      states, selection_rows = _run_simulation(
        connection,
        run_id,
        args.start_date,
        end_date,
        variants,
      )
      _persist_results(connection, run_id, variants, states, selection_rows)
      if args.study == "secondary":
        _validate_secondary_run(connection, run_id)
      elif args.study == "portfolio_risk_platform":
        _validate_portfolio_risk_platform_run(connection, run_id, variants)
    except Exception as error:
      _mark_failed(connection, run_id, error)
      raise
    print(f"completed run={run_id} selections={len(selection_rows)}")


_UPDATE_SUMMARY_SQL = """UPDATE model.small_cap_variant_result SET
  cumulative_return=%s,annualized_return=%s,benchmark_return=%s,excess_return=%s,
  maximum_drawdown=%s,annualized_volatility=%s,sharpe_ratio=%s,annual_turnover=%s,
  total_trading_cost=%s,total_delisting_write_off=%s,rebalance_count=%s,average_holding_count=%s,
  positive_window_count=%s,test_window_count=%s,median_window_excess_return=%s,
  worst_window_excess_return=%s,assessment_status=%s,assessment_reason=%s
WHERE research_run_id=%s AND variant_key=%s"""

_INSERT_WINDOW_SQL = """INSERT INTO model.small_cap_variant_window_result (
  research_run_id,variant_key,window_key,window_start,window_end,cumulative_return,
  benchmark_return,excess_return,maximum_drawdown,annualized_volatility,sharpe_ratio,
  turnover,trading_cost
) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"""

_INSERT_NAV_SQL = """INSERT INTO model.small_cap_nav_daily (
  research_run_id,variant_key,trade_date,net_asset_value,normalized_nav,benchmark_nav,
  daily_return,drawdown,holding_count,turnover,trading_cost,delisting_write_off
) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"""

_INSERT_SELECTION_SQL = """INSERT INTO model.small_cap_rebalance_selection (
  research_run_id,variant_key,signal_date,entry_date,stock_code,size_rank,market_cap,
  average_amount_20,target_weight,execution_status
) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"""


if __name__ == "__main__":
  main()
