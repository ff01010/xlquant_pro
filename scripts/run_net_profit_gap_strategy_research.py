"""Run point-in-time parameter research for the net-profit-gap strategy."""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any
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
_INITIAL_CAPITAL = 1_000_000.0
_COMMISSION_RATE = 0.0003
_MINIMUM_COMMISSION = 5.0
_SLIPPAGE_RATE = 0.001
_STAMP_DUTY_CUT_DATE = date(2023, 8, 28)
_HORIZONS = (5, 10, 20, 40, 60, 120)


@dataclass(frozen=True, slots=True)
class EventObservation:
  event_id: UUID
  stock_code: str
  report_date: date
  announcement_date: date
  event_type: str
  growth: float
  industry: str | None
  reaction_date: date
  opening_gap: float
  bullish_close: bool


@dataclass(frozen=True, slots=True)
class Bar:
  trade_date: date
  open: float
  high: float
  low: float
  close: float
  pre_close: float
  factor: float
  suspended: bool
  st: bool

  @property
  def adjusted_open(self) -> float:
    return self.open * self.factor

  @property
  def adjusted_close(self) -> float:
    return self.close * self.factor

  @property
  def adjusted_high(self) -> float:
    return self.high * self.factor

  @property
  def adjusted_low(self) -> float:
    return self.low * self.factor


@dataclass(frozen=True, slots=True)
class EntryCandidate:
  observation: EventObservation
  entry_method: str
  entry_date: date | None
  entry_price: float | None
  status: str


@dataclass(frozen=True, slots=True)
class PortfolioVariant:
  key: str
  profit_growth: float = 0.20
  opening_gap: float = 0.03
  bullish_close: bool = True
  industry_scope: str = "all"
  entry_method: str = "next_open"
  maximum_holding_days: int = 180
  take_profit: float | None = 1.20
  stop_loss: float = 0.20
  maximum_positions: int = 5
  ranking_method: str = "composite"


@dataclass(slots=True)
class Position:
  candidate: EntryCandidate
  shares: float
  entry_price: float
  entry_cost: float
  pending_exit_reason: str | None = None
  last_price: float = 0.0


@dataclass(frozen=True, slots=True)
class Trade:
  event_id: UUID
  stock_code: str
  entry_date: date
  entry_price: float
  exit_date: date
  exit_price: float
  holding_days: int
  gross_return: float
  net_return: float
  exit_reason: str
  trading_cost: float


@dataclass(frozen=True, slots=True)
class NavPoint:
  trade_date: date
  normalized_nav: float
  benchmark_nav: float | None
  daily_return: float
  drawdown: float
  holding_count: int
  cash_ratio: float


@dataclass(slots=True)
class SimulationResult:
  variant: PortfolioVariant
  signals: list[EntryCandidate]
  trades: list[Trade]
  nav: list[NavPoint]
  total_trading_cost: float
  statuses: dict[UUID, str] = field(default_factory=dict)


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
  return parser.parse_args()


def _latest_complete_date(connection: Connection) -> date:
  with connection.cursor() as cursor:
    cursor.execute("""
      SELECT MAX(run_date)
      FROM app.data_quality_log
      WHERE check_name='ashare_daily_completeness' AND status='pass'
    """)
    row = cursor.fetchone()
    if row and row[0]:
      return row[0]
    cursor.execute("SELECT MAX(trade_date) FROM market.raw_daily_price")
    resolved = cursor.fetchone()[0]
  if resolved is None:
    raise RuntimeError("No A-share daily prices are available")
  return resolved


def _load_trade_dates(connection: Connection, start: date, end: date) -> list[date]:
  with connection.cursor() as cursor:
    cursor.execute("""SELECT trade_date FROM market.dim_trade_calendar
      WHERE is_open AND trade_date BETWEEN %s AND %s ORDER BY trade_date""", (start, end))
    return [row[0] for row in cursor]


def _load_observations(
  connection: Connection,
  start: date,
  end: date,
) -> list[EventObservation]:
  query = """
    WITH deduplicated AS (
      SELECT event.*,
        row_number() OVER (
          PARTITION BY event.stock_code,event.announcement_date
          ORDER BY CASE event.event_type
            WHEN 'report' THEN 1 WHEN 'express' THEN 2 ELSE 3 END,
            event.net_profit_growth_yoy DESC NULLS LAST,event.event_id
        ) AS event_rank
      FROM market.stock_earnings_event AS event
      WHERE event.net_profit_growth_yoy>=0.10 AND event.announcement_date<%s
    ), prepared AS (
      SELECT event.*,
        (SELECT MIN(trade_date) FROM market.dim_trade_calendar
          WHERE is_open AND trade_date>event.announcement_date) AS reaction_date
      FROM deduplicated AS event
      WHERE event.event_rank=1
    )
    SELECT event.event_id,event.stock_code,event.report_date,event.announcement_date,
      event.event_type,event.net_profit_growth_yoy,
      COALESCE(industry.industry_name,event.source_industry),event.reaction_date,
      price.open/NULLIF(price.pre_close,0)-1,price.close>price.open
    FROM prepared AS event
    JOIN market.raw_daily_price AS price
      ON price.stock_code=event.stock_code AND price.trade_date=event.reaction_date
    JOIN market.stock_adjustment_factor_daily AS factor
      ON factor.stock_code=price.stock_code AND factor.trade_date=price.trade_date
      AND factor.data_source='qmt'
    JOIN market.stock_lifecycle_period AS lifecycle
      ON lifecycle.stock_code=event.stock_code
      AND lifecycle.listing_date<=event.reaction_date-INTERVAL '120 days'
      AND (lifecycle.delist_date IS NULL OR lifecycle.delist_date>=event.reaction_date)
    LEFT JOIN LATERAL (
      SELECT period.industry_name
      FROM market.stock_industry_period AS period
      WHERE period.stock_code=event.stock_code
        AND period.effective_start<=event.announcement_date
        AND (period.effective_end IS NULL OR period.effective_end>event.announcement_date)
      ORDER BY period.effective_start DESC LIMIT 1
    ) AS industry ON true
    WHERE event.reaction_date BETWEEN %s AND %s
      AND price.open>0 AND price.pre_close>0 AND price.close>0
      AND price.open/price.pre_close-1>=0.01
      AND COALESCE(price.is_suspended,false)=false
    ORDER BY event.reaction_date,event.stock_code,event.event_id
  """
  with connection.cursor() as cursor:
    cursor.execute(query, (end, start, end))
    return [
      EventObservation(
        event_id=row[0],
        stock_code=row[1],
        report_date=row[2],
        announcement_date=row[3],
        event_type=row[4],
        growth=float(row[5]),
        industry=row[6],
        reaction_date=row[7],
        opening_gap=float(row[8]),
        bullish_close=bool(row[9]),
      )
      for row in cursor
    ]


def _load_bars(
  connection: Connection,
  stock_codes: Sequence[str],
  trade_dates: Sequence[date],
) -> dict[str, list[Bar | None]]:
  date_indexes = {trade_date: index for index, trade_date in enumerate(trade_dates)}
  result = {stock_code: [None] * len(trade_dates) for stock_code in stock_codes}
  query = """SELECT price.stock_code,price.trade_date,price.open,price.high,price.low,
      price.close,price.pre_close,factor.cumulative_dr,
      COALESCE(price.is_suspended,false),false
    FROM market.raw_daily_price AS price
    JOIN market.stock_adjustment_factor_daily AS factor
      ON factor.stock_code=price.stock_code AND factor.trade_date=price.trade_date
      AND factor.data_source='qmt'
    WHERE price.stock_code=ANY(%s) AND price.trade_date BETWEEN %s AND %s
    ORDER BY price.stock_code,price.trade_date"""
  with connection.cursor(name="net_profit_gap_bar_stream") as cursor:
    cursor.itersize = 50_000
    cursor.execute(query, (list(stock_codes), trade_dates[0], trade_dates[-1]))
    for row in cursor:
      index = date_indexes.get(row[1])
      if index is None:
        continue
      result[row[0]][index] = Bar(
        trade_date=row[1],
        open=float(row[2] or 0),
        high=float(row[3] or 0),
        low=float(row[4] or 0),
        close=float(row[5] or 0),
        pre_close=float(row[6] or 0),
        factor=float(row[7] or 0),
        suspended=bool(row[8]),
        st=bool(row[9]),
      )
  return result


def _load_benchmark(
  connection: Connection,
  trade_dates: Sequence[date],
) -> dict[date, float]:
  with connection.cursor() as cursor:
    cursor.execute("""SELECT trade_date,close FROM market.raw_daily_index
      WHERE index_code='000300.SH' AND trade_date BETWEEN %s AND %s AND close>0
      ORDER BY trade_date""", (trade_dates[0], trade_dates[-1]))
    rows = [(row[0], float(row[1])) for row in cursor]
  if not rows:
    return {}
  base = rows[0][1]
  return {trade_date: close / base for trade_date, close in rows}


def _load_delist_dates(
  connection: Connection,
  stock_codes: Sequence[str],
) -> dict[str, date]:
  with connection.cursor() as cursor:
    cursor.execute("""SELECT stock_code,delist_date FROM market.stock_lifecycle_period
      WHERE stock_code=ANY(%s) AND delist_date IS NOT NULL""", (list(stock_codes),))
    return {row[0]: row[1] for row in cursor}


def _target_industry(industry: str | None) -> bool:
  if not industry:
    return False
  keywords = (
    "食品", "饮料", "家电", "商贸", "零售", "纺织", "服装", "农林牧渔",
    "美容", "医药", "医疗", "中药", "电子", "通信",
  )
  return any(keyword in industry for keyword in keywords)


def _is_one_price_limit_up(bar: Bar) -> bool:
  if bar.pre_close <= 0:
    return False
  one_price = abs(bar.high - bar.low) <= max(0.001, bar.pre_close * 0.0001)
  return one_price and bar.open / bar.pre_close - 1 >= 0.045


def _valid_entry_bar(bar: Bar | None) -> str:
  if bar is None:
    return "missing_bar"
  if bar.suspended or min(bar.open, bar.high, bar.low, bar.close, bar.factor) <= 0:
    return "suspended"
  if bar.st:
    return "blocked_st"
  if _is_one_price_limit_up(bar):
    return "blocked_limit_up"
  return "candidate"


def _entry_candidate(
  observation: EventObservation,
  method: str,
  bars: dict[str, list[Bar | None]],
  date_indexes: dict[date, int],
  trade_dates: Sequence[date],
) -> EntryCandidate:
  reaction_index = date_indexes[observation.reaction_date]
  stock_bars = bars[observation.stock_code]
  reaction_bar = stock_bars[reaction_index]
  if reaction_bar is None:
    return EntryCandidate(observation, method, None, None, "missing_bar")
  if method in {"next_open", "next_close"}:
    entry_index = reaction_index + 1
    if entry_index >= len(trade_dates):
      return EntryCandidate(observation, method, None, None, "missing_bar")
    entry_bar = stock_bars[entry_index]
    status = _valid_entry_bar(entry_bar)
    if status != "candidate" or entry_bar is None:
      return EntryCandidate(observation, method, trade_dates[entry_index], None, status)
    price = entry_bar.adjusted_open if method == "next_open" else entry_bar.adjusted_close
    return EntryCandidate(observation, method, entry_bar.trade_date, price, status)
  for entry_index in range(reaction_index + 1, min(reaction_index + 4, len(trade_dates))):
    entry_bar = stock_bars[entry_index]
    status = _valid_entry_bar(entry_bar)
    if status != "candidate" or entry_bar is None:
      continue
    if entry_bar.low <= reaction_bar.close:
      price = reaction_bar.close * entry_bar.factor
      return EntryCandidate(observation, method, entry_bar.trade_date, price, status)
  return EntryCandidate(observation, method, None, None, "missing_bar")


def _signal_variants() -> list[dict[str, Any]]:
  return [
    {
      "key": f"signal__g{growth}__gap{gap}__bull{int(bullish)}__{scope}",
      "growth": growth / 100.0,
      "gap": gap / 100.0,
      "bullish": bullish,
      "scope": scope,
    }
    for growth in (10, 20, 30, 50)
    for gap in (1, 2, 3, 4, 5)
    for bullish in (False, True)
    for scope in ("all", "four_industries")
  ]


def _portfolio_variants() -> list[PortfolioVariant]:
  variants = [PortfolioVariant("article_baseline")]
  variants.extend(
    PortfolioVariant(
      f"exit__hold{holding}__tp{take_key}__sl{stop}",
      maximum_holding_days=holding,
      take_profit=take_profit,
      stop_loss=stop / 100.0,
    )
    for holding in (90, 180, 270)
    for take_key, take_profit in (("none", None), ("60", 0.60), ("90", 0.90), ("120", 1.20))
    for stop in (10, 15, 20, 25)
  )
  variants.extend(
    PortfolioVariant(f"entry__{method}", entry_method=method)
    for method in ("next_open", "next_close", "pullback_3d")
  )
  variants.extend(
    PortfolioVariant(
      f"portfolio__n{positions}__rank_{ranking}",
      maximum_positions=positions,
      ranking_method=ranking,
    )
    for positions in (3, 5, 10)
    for ranking in ("growth", "gap", "composite")
  )
  unique: dict[str, PortfolioVariant] = {}
  for variant in variants:
    unique.setdefault(variant.key, variant)
  return list(unique.values())


def _article_observations(observations: Iterable[EventObservation]) -> list[EventObservation]:
  return [
    observation
    for observation in observations
    if observation.growth >= 0.20
    and observation.opening_gap >= 0.03
    and observation.bullish_close
  ]


def _variant_observations(
  observations: Iterable[EventObservation],
  variant: PortfolioVariant,
) -> list[EventObservation]:
  return [
    observation
    for observation in observations
    if observation.growth >= variant.profit_growth
    and observation.opening_gap >= variant.opening_gap
    and (not variant.bullish_close or observation.bullish_close)
    and (variant.industry_scope == "all" or _target_industry(observation.industry))
  ]


def _number_stats(values: Sequence[float]) -> dict[str, float | int | None]:
  if not values:
    return {"count": 0, "mean": None, "median": None, "win_rate": None}
  return {
    "count": len(values),
    "mean": statistics.fmean(values),
    "median": statistics.median(values),
    "win_rate": sum(value > 0 for value in values) / len(values),
  }


def _bar_at_or_before(stock_bars: Sequence[Bar | None], index: int) -> Bar | None:
  for current in range(index, max(-1, index - 10), -1):
    if stock_bars[current] is not None:
      return stock_bars[current]
  return None


def _event_outcomes(
  candidates: Sequence[EntryCandidate],
  bars: dict[str, list[Bar | None]],
  date_indexes: dict[date, int],
  benchmark: dict[date, float],
  trade_dates: Sequence[date],
) -> dict[str, Any]:
  horizons: dict[str, Any] = {}
  for horizon in _HORIZONS:
    returns: list[float] = []
    excess_returns: list[float] = []
    mfe: list[float] = []
    mae: list[float] = []
    by_year: dict[int, list[float]] = defaultdict(list)
    for candidate in candidates:
      if candidate.status != "candidate" or candidate.entry_date is None or candidate.entry_price is None:
        continue
      entry_index = date_indexes[candidate.entry_date]
      target_index = entry_index + horizon
      if target_index >= len(trade_dates):
        continue
      stock_bars = bars[candidate.observation.stock_code]
      target = _bar_at_or_before(stock_bars, target_index)
      if target is None:
        continue
      value = target.adjusted_close / candidate.entry_price - 1
      returns.append(value)
      by_year[candidate.entry_date.year].append(value)
      path = [bar for bar in stock_bars[entry_index:target_index + 1] if bar is not None]
      if path:
        mfe.append(max(bar.adjusted_high for bar in path) / candidate.entry_price - 1)
        mae.append(min(bar.adjusted_low for bar in path) / candidate.entry_price - 1)
      entry_benchmark = benchmark.get(candidate.entry_date)
      target_benchmark = benchmark.get(trade_dates[target_index])
      if entry_benchmark and target_benchmark:
        excess_returns.append(value - (target_benchmark / entry_benchmark - 1))
    horizons[str(horizon)] = {
      **_number_stats(returns),
      "excess": _number_stats(excess_returns),
      "mfe": _number_stats(mfe),
      "mae": _number_stats(mae),
      "years": {str(year): _number_stats(values) for year, values in sorted(by_year.items())},
    }
  return horizons


def _rank_value(candidate: EntryCandidate, method: str) -> tuple[float, float, str]:
  observation = candidate.observation
  if method == "growth":
    return (-observation.growth, -observation.opening_gap, observation.stock_code)
  if method == "gap":
    return (-observation.opening_gap, -observation.growth, observation.stock_code)
  composite = observation.growth + observation.opening_gap * 4
  return (-composite, -observation.growth, observation.stock_code)


def _commission(value: float) -> float:
  return max(_MINIMUM_COMMISSION, value * _COMMISSION_RATE)


def _stamp_duty(trade_date: date, value: float) -> float:
  rate = 0.0005 if trade_date >= _STAMP_DUTY_CUT_DATE else 0.001
  return value * rate


def _portfolio_value(cash: float, positions: dict[str, Position]) -> float:
  return cash + sum(position.shares * position.last_price for position in positions.values())


def _close_position(
  position: Position,
  trade_date: date,
  exit_price: float,
  reason: str,
) -> tuple[Trade, float, float]:
  gross_value = position.shares * exit_price
  cost = _commission(gross_value) + _stamp_duty(trade_date, gross_value)
  proceeds = max(0.0, gross_value - cost)
  basis = position.shares * position.entry_price + position.entry_cost
  gross_return = exit_price / position.entry_price - 1 if position.entry_price else -1.0
  net_return = proceeds / basis - 1 if basis else -1.0
  candidate = position.candidate
  trade = Trade(
    event_id=candidate.observation.event_id,
    stock_code=candidate.observation.stock_code,
    entry_date=candidate.entry_date or trade_date,
    entry_price=position.entry_price,
    exit_date=trade_date,
    exit_price=exit_price,
    holding_days=(trade_date - (candidate.entry_date or trade_date)).days,
    gross_return=gross_return,
    net_return=net_return,
    exit_reason=reason,
    trading_cost=position.entry_cost + cost,
  )
  return trade, proceeds, cost


def _execute_pending_exits(
  trade_date: date,
  positions: dict[str, Position],
  bars: dict[str, list[Bar | None]],
  date_index: int,
) -> tuple[list[Trade], float, float]:
  trades: list[Trade] = []
  proceeds = costs = 0.0
  for stock_code, position in list(positions.items()):
    reason = position.pending_exit_reason
    if reason is None:
      continue
    bar = bars[stock_code][date_index]
    if bar is None or bar.suspended or bar.open <= 0 or bar.factor <= 0:
      continue
    trade, cash_value, cost = _close_position(
      position,
      trade_date,
      bar.adjusted_open * (1 - _SLIPPAGE_RATE),
      reason,
    )
    trades.append(trade)
    proceeds += cash_value
    costs += cost
    del positions[stock_code]
  return trades, proceeds, costs


def _execute_delistings(
  trade_date: date,
  positions: dict[str, Position],
  delist_dates: dict[str, date],
) -> list[Trade]:
  trades: list[Trade] = []
  for stock_code, position in list(positions.items()):
    if delist_dates.get(stock_code) != trade_date:
      continue
    trade, _, _ = _close_position(position, trade_date, 0.0, "delisted")
    trades.append(trade)
    del positions[stock_code]
  return trades


def _execute_entries(
  candidates: Sequence[EntryCandidate],
  variant: PortfolioVariant,
  positions: dict[str, Position],
  cash: float,
  nav: float,
  statuses: dict[UUID, str],
) -> tuple[float, float]:
  costs = 0.0
  ordered = sorted(candidates, key=lambda item: _rank_value(item, variant.ranking_method))
  for candidate in ordered:
    event_id = candidate.observation.event_id
    stock_code = candidate.observation.stock_code
    if candidate.status != "candidate" or candidate.entry_price is None:
      statuses[event_id] = candidate.status
      continue
    if stock_code in positions or len(positions) >= variant.maximum_positions:
      statuses[event_id] = "capacity_full"
      continue
    budget = min(cash, nav / variant.maximum_positions)
    estimated_cost = _commission(budget)
    execution_price = candidate.entry_price * (1 + _SLIPPAGE_RATE)
    investable = max(0.0, budget - estimated_cost)
    shares = investable / execution_price if execution_price > 0 else 0.0
    gross_value = shares * execution_price
    cost = _commission(gross_value)
    if shares <= 0 or gross_value + cost > cash + 0.01:
      statuses[event_id] = "capacity_full"
      continue
    cash -= gross_value + cost
    costs += cost
    positions[stock_code] = Position(
      candidate=candidate,
      shares=shares,
      entry_price=execution_price,
      entry_cost=cost,
      last_price=execution_price,
    )
    statuses[event_id] = "bought"
  return cash, costs


def _mark_positions(
  positions: dict[str, Position],
  bars: dict[str, list[Bar | None]],
  date_index: int,
) -> None:
  for stock_code, position in positions.items():
    bar = bars[stock_code][date_index]
    if bar is not None and bar.close > 0 and bar.factor > 0:
      position.last_price = bar.adjusted_close


def _schedule_exits(positions: dict[str, Position], trade_date: date, variant: PortfolioVariant) -> None:
  for position in positions.values():
    if position.pending_exit_reason is not None:
      continue
    current_return = position.last_price / position.entry_price - 1
    entry_date = position.candidate.entry_date or trade_date
    if current_return <= -variant.stop_loss:
      position.pending_exit_reason = "stop_loss"
    elif variant.take_profit is not None and current_return >= variant.take_profit:
      position.pending_exit_reason = "take_profit"
    elif (trade_date - entry_date).days >= variant.maximum_holding_days:
      position.pending_exit_reason = "max_holding"


def _liquidate_end(
  trade_date: date,
  positions: dict[str, Position],
) -> tuple[list[Trade], float, float]:
  trades: list[Trade] = []
  proceeds = costs = 0.0
  for stock_code, position in list(positions.items()):
    trade, cash_value, cost = _close_position(
      position,
      trade_date,
      position.last_price * (1 - _SLIPPAGE_RATE),
      "backtest_end",
    )
    trades.append(trade)
    proceeds += cash_value
    costs += cost
    del positions[stock_code]
  return trades, proceeds, costs


def _simulate(
  variant: PortfolioVariant,
  signals: Sequence[EventObservation],
  bars: dict[str, list[Bar | None]],
  trade_dates: Sequence[date],
  benchmark: dict[date, float],
  delist_dates: dict[str, date],
) -> SimulationResult:
  date_indexes = {trade_date: index for index, trade_date in enumerate(trade_dates)}
  candidates = [
    _entry_candidate(signal, variant.entry_method, bars, date_indexes, trade_dates)
    for signal in signals
  ]
  candidates_by_date: dict[date, list[EntryCandidate]] = defaultdict(list)
  statuses = {candidate.observation.event_id: candidate.status for candidate in candidates}
  for candidate in candidates:
    if candidate.entry_date is not None:
      candidates_by_date[candidate.entry_date].append(candidate)
  cash = _INITIAL_CAPITAL
  peak = previous_nav = _INITIAL_CAPITAL
  positions: dict[str, Position] = {}
  trades: list[Trade] = []
  nav_points: list[NavPoint] = []
  total_cost = 0.0
  benchmark_base = benchmark.get(trade_dates[0])
  for date_index, trade_date in enumerate(trade_dates):
    delisted = _execute_delistings(trade_date, positions, delist_dates)
    trades.extend(delisted)
    exit_trades, proceeds, exit_cost = _execute_pending_exits(
      trade_date, positions, bars, date_index,
    )
    trades.extend(exit_trades)
    cash += proceeds
    total_cost += exit_cost
    nav_before_entries = _portfolio_value(cash, positions)
    cash, entry_cost = _execute_entries(
      candidates_by_date.get(trade_date, []),
      variant,
      positions,
      cash,
      nav_before_entries,
      statuses,
    )
    total_cost += entry_cost
    _mark_positions(positions, bars, date_index)
    nav = _portfolio_value(cash, positions)
    peak = max(peak, nav)
    benchmark_value = benchmark.get(trade_date)
    nav_points.append(NavPoint(
      trade_date=trade_date,
      normalized_nav=nav / _INITIAL_CAPITAL,
      benchmark_nav=(benchmark_value / benchmark_base if benchmark_value and benchmark_base else None),
      daily_return=nav / previous_nav - 1 if previous_nav else 0.0,
      drawdown=nav / peak - 1 if peak else 0.0,
      holding_count=len(positions),
      cash_ratio=cash / nav if nav else 1.0,
    ))
    previous_nav = nav
    _schedule_exits(positions, trade_date, variant)
  if positions:
    final_trades, proceeds, final_cost = _liquidate_end(trade_dates[-1], positions)
    trades.extend(final_trades)
    cash += proceeds
    total_cost += final_cost
    last = nav_points[-1]
    peak = max(peak, cash)
    nav_points[-1] = NavPoint(
      trade_date=last.trade_date,
      normalized_nav=cash / _INITIAL_CAPITAL,
      benchmark_nav=last.benchmark_nav,
      daily_return=cash / previous_nav - 1 if previous_nav else 0.0,
      drawdown=cash / peak - 1 if peak else 0.0,
      holding_count=0,
      cash_ratio=1.0,
    )
  return SimulationResult(variant, candidates, trades, nav_points, total_cost, statuses)


def _portfolio_metrics(result: SimulationResult) -> dict[str, Any]:
  nav = result.nav
  if not nav:
    return {}
  cumulative = nav[-1].normalized_nav - 1
  years = max((nav[-1].trade_date - nav[0].trade_date).days / 365.25, 1 / 365.25)
  annualized = (1 + cumulative) ** (1 / years) - 1 if cumulative > -1 else -1.0
  daily_returns = [point.daily_return for point in nav[1:]]
  volatility = statistics.stdev(daily_returns) * math.sqrt(252) if len(daily_returns) > 1 else 0.0
  mean_daily = statistics.fmean(daily_returns) if daily_returns else 0.0
  sharpe = mean_daily / statistics.stdev(daily_returns) * math.sqrt(252) if len(daily_returns) > 1 and statistics.stdev(daily_returns) > 0 else 0.0
  benchmark_return = nav[-1].benchmark_nav - 1 if nav[-1].benchmark_nav is not None else None
  trade_returns = [trade.net_return for trade in result.trades]
  return {
    "signal_count": len(result.signals),
    "trade_count": len(result.trades),
    "win_rate": sum(value > 0 for value in trade_returns) / len(trade_returns) if trade_returns else None,
    "average_trade_return": statistics.fmean(trade_returns) if trade_returns else None,
    "median_trade_return": statistics.median(trade_returns) if trade_returns else None,
    "cumulative_return": cumulative,
    "annualized_return": annualized,
    "benchmark_return": benchmark_return,
    "excess_return": cumulative - benchmark_return if benchmark_return is not None else None,
    "maximum_drawdown": min(point.drawdown for point in nav),
    "annualized_volatility": volatility,
    "sharpe_ratio": sharpe,
    "average_holding_days": statistics.fmean(trade.holding_days for trade in result.trades) if result.trades else None,
    "total_trading_cost": result.total_trading_cost,
  }


def _window_metrics(result: SimulationResult) -> list[dict[str, Any]]:
  windows: list[dict[str, Any]] = []
  for year in sorted({point.trade_date.year for point in result.nav}):
    points = [point for point in result.nav if point.trade_date.year == year]
    if len(points) < 2:
      continue
    base = points[0].normalized_nav
    cumulative = points[-1].normalized_nav / base - 1 if base else None
    benchmark = None
    if points[0].benchmark_nav and points[-1].benchmark_nav:
      benchmark = points[-1].benchmark_nav / points[0].benchmark_nav - 1
    peak = points[0].normalized_nav
    maximum_drawdown = 0.0
    returns: list[float] = []
    for previous, current in zip(points, points[1:]):
      peak = max(peak, current.normalized_nav)
      maximum_drawdown = min(maximum_drawdown, current.normalized_nav / peak - 1)
      returns.append(current.normalized_nav / previous.normalized_nav - 1)
    deviation = statistics.stdev(returns) if len(returns) > 1 else 0.0
    sharpe = statistics.fmean(returns) / deviation * math.sqrt(252) if deviation > 0 else 0.0
    year_trades = [trade for trade in result.trades if trade.entry_date.year == year]
    windows.append({
      "window_key": str(year),
      "start": points[0].trade_date,
      "end": points[-1].trade_date,
      "signal_count": sum(candidate.entry_date is not None and candidate.entry_date.year == year for candidate in result.signals),
      "trade_count": len(year_trades),
      "win_rate": sum(trade.net_return > 0 for trade in year_trades) / len(year_trades) if year_trades else None,
      "cumulative_return": cumulative,
      "benchmark_return": benchmark,
      "excess_return": cumulative - benchmark if cumulative is not None and benchmark is not None else None,
      "maximum_drawdown": maximum_drawdown,
      "sharpe_ratio": sharpe,
    })
  return windows


def _assessment(
  trade_count: int,
  windows: Sequence[dict[str, Any]],
) -> tuple[str, str, int, int]:
  tested = [window for window in windows if window["trade_count"] >= 5]
  positive = sum((window["excess_return"] or 0) > 0 for window in tested)
  if trade_count < 30 or len(tested) < 3:
    return "证据不足", "有效交易或年度窗口不足，暂不推荐参数。", positive, len(tested)
  if positive / len(tested) >= 0.60:
    return "建议人工复核", "多数年度窗口取得正超额，需结合回撤和参数平台人工复核。", positive, len(tested)
  return "未通过", "年度正超额比例不足60%，历史表现不够稳定。", positive, len(tested)


def _signal_research_rows(
  observations: Sequence[EventObservation],
  bars: dict[str, list[Bar | None]],
  trade_dates: Sequence[date],
  benchmark: dict[date, float],
) -> list[dict[str, Any]]:
  date_indexes = {trade_date: index for index, trade_date in enumerate(trade_dates)}
  candidate_by_event = {
    observation.event_id: _entry_candidate(
      observation, "next_open", bars, date_indexes, trade_dates,
    )
    for observation in observations
  }
  rows: list[dict[str, Any]] = []
  for parameters in _signal_variants():
    selected = [
      candidate_by_event[observation.event_id]
      for observation in observations
      if observation.growth >= parameters["growth"]
      and observation.opening_gap >= parameters["gap"]
      and (not parameters["bullish"] or observation.bullish_close)
      and (parameters["scope"] == "all" or _target_industry(observation.industry))
    ]
    outcomes = _event_outcomes(selected, bars, date_indexes, benchmark, trade_dates)
    horizon = outcomes["20"]
    years = horizon["years"]
    positive_years = sum((value["median"] or 0) > 0 for value in years.values())
    test_years = sum(value["count"] >= 10 for value in years.values())
    sample_count = int(horizon["count"])
    if sample_count < 100 or test_years < 3:
      status = "证据不足"
      reason = "20日有效样本或年度窗口不足。"
    elif positive_years / max(1, len(years)) >= 0.60 and (horizon["median"] or 0) > 0:
      status = "建议人工复核"
      reason = "20日中位收益为正且多数年度为正，进入稳定平台复核。"
    else:
      status = "未通过"
      reason = "20日中位收益或跨年度稳定性未达到要求。"
    rows.append({
      "variant_key": parameters["key"],
      "parameters": {**parameters, "study_group": "signal", "entry_method": "next_open"},
      "signal_count": len(selected),
      "trade_count": sample_count,
      "win_rate": horizon["win_rate"],
      "average_trade_return": horizon["mean"],
      "median_trade_return": horizon["median"],
      "positive_window_count": positive_years,
      "test_window_count": test_years,
      "event_outcomes": outcomes,
      "assessment_status": status,
      "assessment_reason": reason,
    })
  return rows


def _portfolio_result_rows(
  simulations: Sequence[SimulationResult],
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
  rows: list[dict[str, Any]] = []
  windows_by_key: dict[str, list[dict[str, Any]]] = {}
  for simulation in simulations:
    metrics = _portfolio_metrics(simulation)
    windows = _window_metrics(simulation)
    windows_by_key[simulation.variant.key] = windows
    status, reason, positive, tested = _assessment(metrics["trade_count"], windows)
    rows.append({
      "variant_key": simulation.variant.key,
      "parameters": {
        "study_group": simulation.variant.key.split("__", 1)[0],
        "profit_growth": simulation.variant.profit_growth,
        "opening_gap": simulation.variant.opening_gap,
        "bullish_close": simulation.variant.bullish_close,
        "industry_scope": simulation.variant.industry_scope,
        "entry_method": simulation.variant.entry_method,
        "maximum_holding_days": simulation.variant.maximum_holding_days,
        "take_profit": simulation.variant.take_profit,
        "stop_loss": simulation.variant.stop_loss,
        "maximum_positions": simulation.variant.maximum_positions,
        "ranking_method": simulation.variant.ranking_method,
      },
      **metrics,
      "positive_window_count": positive,
      "test_window_count": tested,
      "event_outcomes": {},
      "assessment_status": status,
      "assessment_reason": reason,
    })
  return rows, windows_by_key


def _portfolio_score(row: dict[str, Any]) -> tuple[float, float, float]:
  tested = max(1, int(row["test_window_count"]))
  stability = int(row["positive_window_count"]) / tested
  sharpe = float(row.get("sharpe_ratio") or 0)
  annualized = float(row.get("annualized_return") or -1)
  drawdown = abs(float(row.get("maximum_drawdown") or -1))
  calmar = annualized / drawdown if drawdown > 0 else 0.0
  return stability + sharpe * 0.50 + calmar * 0.25, -drawdown, annualized


def _signal_score(row: dict[str, Any]) -> tuple[float, float, int]:
  horizon = row["event_outcomes"]["20"]
  excess_median = float(horizon["excess"]["median"] or -1)
  median = float(horizon["median"] or -1)
  return excess_median, median, int(horizon["count"])


def _combined_finalists(
  signal_rows: Sequence[dict[str, Any]],
  component_rows: Sequence[dict[str, Any]],
) -> list[PortfolioVariant]:
  stable_signals = [row for row in signal_rows if row["assessment_status"] == "建议人工复核"]
  signal_finalists = sorted(stable_signals or list(signal_rows), key=_signal_score, reverse=True)[:3]
  exit_finalists = sorted(
    [row for row in component_rows if row["variant_key"].startswith("exit__")],
    key=_portfolio_score,
    reverse=True,
  )[:3]
  entry_finalists = sorted(
    [row for row in component_rows if row["variant_key"].startswith("entry__")],
    key=_portfolio_score,
    reverse=True,
  )[:3]
  portfolio_finalists = sorted(
    [row for row in component_rows if row["variant_key"].startswith("portfolio__")],
    key=_portfolio_score,
    reverse=True,
  )[:3]
  variants: dict[str, PortfolioVariant] = {}
  for signal in signal_finalists:
    signal_parameters = signal["parameters"]
    for exit_row in exit_finalists:
      exit_parameters = exit_row["parameters"]
      for entry_row in entry_finalists:
        entry_parameters = entry_row["parameters"]
        for portfolio_row in portfolio_finalists:
          portfolio_parameters = portfolio_row["parameters"]
          key = (
            f"final__g{int(signal_parameters['growth'] * 100)}_"
            f"gap{int(signal_parameters['gap'] * 100)}_"
            f"bull{int(signal_parameters['bullish'])}_{signal_parameters['scope']}__"
            f"{entry_parameters['entry_method']}__"
            f"h{exit_parameters['maximum_holding_days']}_"
            f"tp{int(exit_parameters['take_profit'] * 100) if exit_parameters['take_profit'] is not None else 'none'}_"
            f"sl{int(exit_parameters['stop_loss'] * 100)}__"
            f"n{portfolio_parameters['maximum_positions']}_"
            f"{portfolio_parameters['ranking_method']}"
          )
          variants[key] = PortfolioVariant(
            key=key,
            profit_growth=float(signal_parameters["growth"]),
            opening_gap=float(signal_parameters["gap"]),
            bullish_close=bool(signal_parameters["bullish"]),
            industry_scope=str(signal_parameters["scope"]),
            entry_method=str(entry_parameters["entry_method"]),
            maximum_holding_days=int(exit_parameters["maximum_holding_days"]),
            take_profit=exit_parameters["take_profit"],
            stop_loss=float(exit_parameters["stop_loss"]),
            maximum_positions=int(portfolio_parameters["maximum_positions"]),
            ranking_method=str(portfolio_parameters["ranking_method"]),
          )
  return list(variants.values())


def _recommend_portfolio(rows: Sequence[dict[str, Any]]) -> str:
  finalists = [row for row in rows if row["variant_key"].startswith("final__")]
  eligible = [row for row in finalists if row["assessment_status"] == "建议人工复核"]
  risk_controlled = [
    row for row in eligible
    if float(row.get("maximum_drawdown") or -1) >= -0.35
  ]
  candidates = risk_controlled or eligible or finalists or list(rows)
  return max(candidates, key=_portfolio_score)["variant_key"]


def _create_run(connection: Connection, start: date, end: date) -> UUID:
  methodology = {
    "strategy": "net_profit_gap",
    "data_sources": {
      "formal_reports": "qmt",
      "forecasts_and_express_reports": "akshare",
      "prices_and_trading_status": "qmt_without_st",
    },
    "st_filter_mode": "manual_required",
    "announcement_boundary": "first_trade_date_strictly_after_announcement_date",
    "backtest_start": start.isoformat(),
    "article_baseline": {
      "profit_growth": 0.20,
      "opening_gap": 0.03,
      "bullish_close": True,
      "entry_method": "next_open",
      "maximum_holding_days": 180,
      "take_profit": 1.20,
      "stop_loss": 0.20,
      "maximum_positions": 5,
    },
    "validation_status": "parameter_research",
    "recommendation_maximum_drawdown": -0.35,
  }
  with connection.cursor() as cursor:
    cursor.execute("""INSERT INTO model.net_profit_gap_research_run (
        strategy_version,start_date,end_date,status,methodology
      ) VALUES ('v1-parameter-research',%s,%s,'running',%s::jsonb)
      RETURNING research_run_id""", (start, end, json.dumps(methodology, ensure_ascii=False)))
    return cursor.fetchone()[0]


def _insert_variant_rows(
  connection: Connection,
  run_id: UUID,
  rows: Sequence[dict[str, Any]],
) -> None:
  query = """INSERT INTO model.net_profit_gap_variant_result (
      research_run_id,variant_key,variant_parameters,signal_count,trade_count,
      win_rate,average_trade_return,median_trade_return,cumulative_return,
      annualized_return,benchmark_return,excess_return,maximum_drawdown,
      annualized_volatility,sharpe_ratio,average_holding_days,total_trading_cost,
      positive_window_count,test_window_count,event_outcomes,
      assessment_status,assessment_reason
    ) VALUES (
      %s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s
    )"""
  values = [(
    run_id,
    row["variant_key"],
    json.dumps(row["parameters"], ensure_ascii=False),
    row["signal_count"],
    row["trade_count"],
    row.get("win_rate"),
    row.get("average_trade_return"),
    row.get("median_trade_return"),
    row.get("cumulative_return"),
    row.get("annualized_return"),
    row.get("benchmark_return"),
    row.get("excess_return"),
    row.get("maximum_drawdown"),
    row.get("annualized_volatility"),
    row.get("sharpe_ratio"),
    row.get("average_holding_days"),
    row.get("total_trading_cost", 0),
    row["positive_window_count"],
    row["test_window_count"],
    json.dumps(row["event_outcomes"], ensure_ascii=False),
    row["assessment_status"],
    row["assessment_reason"],
  ) for row in rows]
  with connection.cursor() as cursor:
    cursor.executemany(query, values)


def _insert_windows(
  connection: Connection,
  run_id: UUID,
  windows_by_key: dict[str, list[dict[str, Any]]],
) -> None:
  values = [
    (
      run_id, key, window["window_key"], window["start"], window["end"],
      window["signal_count"], window["trade_count"], window["win_rate"],
      window["cumulative_return"], window["benchmark_return"], window["excess_return"],
      window["maximum_drawdown"], window["sharpe_ratio"],
    )
    for key, windows in windows_by_key.items()
    for window in windows
  ]
  with connection.cursor() as cursor:
    cursor.executemany("""INSERT INTO model.net_profit_gap_variant_window_result (
        research_run_id,variant_key,window_key,window_start,window_end,signal_count,
        trade_count,win_rate,cumulative_return,benchmark_return,excess_return,
        maximum_drawdown,sharpe_ratio
      ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", values)


def _signal_ranks(simulation: SimulationResult) -> dict[UUID, int]:
  grouped: dict[date, list[EntryCandidate]] = defaultdict(list)
  for candidate in simulation.signals:
    grouped[candidate.observation.reaction_date].append(candidate)
  ranks: dict[UUID, int] = {}
  for candidates in grouped.values():
    ordered = sorted(candidates, key=lambda item: _rank_value(item, simulation.variant.ranking_method))
    for rank, candidate in enumerate(ordered, 1):
      ranks[candidate.observation.event_id] = rank
  return ranks


def _insert_simulation_details(
  connection: Connection,
  run_id: UUID,
  simulations: Sequence[SimulationResult],
  selected_keys: set[str],
) -> None:
  selected = [simulation for simulation in simulations if simulation.variant.key in selected_keys]
  signal_values: list[tuple[Any, ...]] = []
  trade_values: list[tuple[Any, ...]] = []
  nav_values: list[tuple[Any, ...]] = []
  for simulation in selected:
    key = simulation.variant.key
    ranks = _signal_ranks(simulation)
    for candidate in simulation.signals:
      observation = candidate.observation
      signal_values.append((
        run_id, key, observation.event_id, observation.stock_code,
        observation.announcement_date, observation.reaction_date,
        candidate.entry_date, observation.event_type, observation.growth,
        observation.opening_gap, observation.bullish_close,
        ranks.get(observation.event_id), simulation.statuses.get(observation.event_id, candidate.status),
      ))
    trade_values.extend((
      run_id, key, trade.event_id, trade.stock_code, trade.entry_date,
      trade.entry_price, trade.exit_date, trade.exit_price, trade.holding_days,
      trade.gross_return, trade.net_return, trade.exit_reason, trade.trading_cost,
    ) for trade in simulation.trades)
    nav_values.extend((
      run_id, key, point.trade_date, point.normalized_nav, point.benchmark_nav,
      point.daily_return, point.drawdown, point.holding_count, point.cash_ratio,
    ) for point in simulation.nav)
  with connection.cursor() as cursor:
    cursor.executemany("""INSERT INTO model.net_profit_gap_signal (
        research_run_id,variant_key,event_id,stock_code,announcement_date,reaction_date,
        planned_entry_date,event_type,net_profit_growth_yoy,opening_gap,bullish_close,
        rank,execution_status
      ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", signal_values)
    cursor.executemany("""INSERT INTO model.net_profit_gap_trade (
        research_run_id,variant_key,event_id,stock_code,entry_date,entry_price,
        exit_date,exit_price,holding_days,gross_return,net_return,exit_reason,trading_cost
      ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", trade_values)
    cursor.executemany("""INSERT INTO model.net_profit_gap_nav_daily (
        research_run_id,variant_key,trade_date,normalized_nav,benchmark_nav,
        daily_return,drawdown,holding_count,cash_ratio
      ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", nav_values)


def _complete_run(connection: Connection, run_id: UUID, recommended: str) -> None:
  with connection.cursor() as cursor:
    cursor.execute("""UPDATE model.net_profit_gap_research_run
      SET status='completed',recommended_variant=%s,completed_at=CURRENT_TIMESTAMP,
        methodology=methodology || jsonb_build_object('recommended_variant',%s::text)
      WHERE research_run_id=%s""", (recommended, recommended, run_id))


def _fail_run(connection: Connection, run_id: UUID, error: Exception) -> None:
  with connection.cursor() as cursor:
    cursor.execute("""UPDATE model.net_profit_gap_research_run
      SET status='failed',failure_reason=%s,completed_at=CURRENT_TIMESTAMP
      WHERE research_run_id=%s""", (f"{type(error).__name__}: {error}", run_id))


def main() -> None:
  args = _parse_args()
  with _connect() as connection:
    end_date = args.end_date or _latest_complete_date(connection)
    trade_dates = _load_trade_dates(connection, args.start_date, end_date)
    if not trade_dates:
      raise RuntimeError("No open trade dates in requested research window")
    run_id = _create_run(connection, args.start_date, end_date)
    connection.commit()
    try:
      observations = _load_observations(connection, args.start_date, end_date)
      stock_codes = sorted({observation.stock_code for observation in observations})
      print(json.dumps({"stage": "observations", "count": len(observations), "stocks": len(stock_codes)}))
      bars = _load_bars(connection, stock_codes, trade_dates)
      benchmark = _load_benchmark(connection, trade_dates)
      delist_dates = _load_delist_dates(connection, stock_codes)
      signal_rows = _signal_research_rows(observations, bars, trade_dates, benchmark)
      print(json.dumps({"stage": "signal_research", "variants": len(signal_rows)}))
      article_signals = _article_observations(observations)
      simulations: list[SimulationResult] = []
      component_variants = _portfolio_variants()
      for index, variant in enumerate(component_variants, 1):
        simulations.append(_simulate(
          variant, article_signals, bars, trade_dates, benchmark, delist_dates,
        ))
        print(json.dumps({
          "stage": "portfolio_research",
          "completed": index,
          "total": len(component_variants),
          "variant": variant.key,
        }), flush=True)
      component_rows, _ = _portfolio_result_rows(simulations)
      finalists = _combined_finalists(signal_rows, component_rows)
      for index, variant in enumerate(finalists, 1):
        variant_signals = _variant_observations(observations, variant)
        simulations.append(_simulate(
          variant, variant_signals, bars, trade_dates, benchmark, delist_dates,
        ))
        print(json.dumps({
          "stage": "combined_finalists",
          "completed": index,
          "total": len(finalists),
          "variant": variant.key,
        }), flush=True)
      portfolio_rows, windows_by_key = _portfolio_result_rows(simulations)
      recommended = _recommend_portfolio(portfolio_rows)
      _insert_variant_rows(connection, run_id, [*signal_rows, *portfolio_rows])
      _insert_windows(connection, run_id, windows_by_key)
      _insert_simulation_details(connection, run_id, simulations, {"article_baseline", recommended})
      _complete_run(connection, run_id, recommended)
      connection.commit()
      print(json.dumps({
        "status": "completed",
        "research_run_id": str(run_id),
        "end_date": end_date.isoformat(),
        "observations": len(observations),
        "signal_variants": len(signal_rows),
        "portfolio_variants": len(portfolio_rows),
        "combined_finalists": len(finalists),
        "recommended_variant": recommended,
      }, ensure_ascii=False))
    except Exception as error:
      connection.rollback()
      _fail_run(connection, run_id, error)
      connection.commit()
      raise


if __name__ == "__main__":
  main()
