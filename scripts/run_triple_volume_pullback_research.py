"""Research triple-volume three-line breakouts with a pullback entry."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from itertools import groupby
import json
from typing import Any, Iterator
from uuid import UUID

from psycopg import Connection

from scripts.run_triple_volume_research import (
  FilledEntry,
  ResearchBar,
  ResearchOutcome,
  _aggregate,
  _bars,
  _can_buy,
  _can_sell,
  _connect,
  _empty_outcome,
  _latest_date,
  _load_benchmark,
  _mark_failed,
  _persist_outcomes,
)

_ENTRY_COST = 0.0008
_EXIT_COST = 0.0013
_HORIZONS = (5, 10, 20)
_PATH_DAYS = 38
_POSITION_WEIGHT = 0.5


@dataclass(frozen=True)
class PullbackVariant:
  key: str
  max_wait_days: int
  shrink_ratio: float


VARIANTS = tuple(
  PullbackVariant(f"pullback_w{wait:02d}_v{int(ratio * 100):02d}", wait, ratio)
  for wait in (5, 10, 15)
  for ratio in (0.4, 0.5, 0.6)
)


def _parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser()
  parser.add_argument("--start-date", type=date.fromisoformat, default=date(2021, 1, 12))
  parser.add_argument("--end-date", type=date.fromisoformat)
  parser.add_argument("--max-signals", type=int)
  return parser.parse_args()


def _create_run(connection: Connection, start_date: date, end_date: date) -> UUID:
  parameters = {
    "universe": {"excluded_boards": ["创业板", "科创板", "北交所"]},
    "signal": {
      "volume": "current >= 3 * previous_trading_day_volume",
      "positive_day": "close > pre_close",
      "moving_averages": [5, 10, 20],
      "cross": "adjusted_close > max(MA5,MA10,MA20)",
    },
    "pullback": {
      "support": "signal_adjusted_close",
      "zone": [0.98, 1.02],
      "requires_positive_close": "close > pre_close",
      "entry": "B_day_adjusted_close",
      "position_weight": _POSITION_WEIGHT,
    },
    "variants": [asdict(variant) for variant in VARIANTS],
    "horizons": list(_HORIZONS),
    "costs": {"entry": _ENTRY_COST, "exit": _EXIT_COST},
    "stop": "daily_close_below_signal_close_then_next_sellable_open",
  }
  with connection.cursor() as cursor:
    cursor.execute(
      """INSERT INTO model.triple_volume_research_run (
        strategy_version,status,observation_start,observation_end,parameters
      ) VALUES ('v4-previous-day-volume-three-line-close-above','running',%s,%s,%s::jsonb)
      RETURNING research_run_id""",
      (start_date, end_date, json.dumps(parameters, ensure_ascii=False)),
    )
    row = cursor.fetchone()
  connection.commit()
  if row is None:
    raise RuntimeError("Failed to create triple-volume pullback research run")
  return row["research_run_id"]


def _stream_signal_paths(
  connection: Connection,
  start_date: date,
  end_date: date,
  max_signals: int | None,
) -> Iterator[tuple[str, date, list[dict[str, Any]]]]:
  limit = max_signals if max_signals is not None else 2_147_483_647
  history_start = start_date - timedelta(days=60)
  with connection.cursor(name="triple_volume_pullback_paths") as cursor:
    cursor.execute(
      _SIGNAL_PATH_SQL,
      (history_start, start_date, end_date, limit, _PATH_DAYS),
    )
    for key, rows in groupby(
      cursor,
      key=lambda row: (str(row["stock_code"]), row["signal_date"]),
    ):
      stock_code, signal_date = key
      yield stock_code, signal_date, list(rows)


def _find_entry(
  variant: PullbackVariant,
  bars: list[ResearchBar],
) -> tuple[int | None, str]:
  signal = bars[0]
  support = signal.adjusted("close")
  lower = support * 0.98
  upper = support * 1.02
  available_upper = min(variant.max_wait_days, len(bars) - 1)
  for position in range(1, available_upper + 1):
    bar = bars[position]
    if bar.factor is None:
      return None, "path_adjustment_missing"
    if bar.is_st or not bar.tradeable:
      return None, "point_in_time_ineligible_before_entry"
    if bar.suspended:
      continue
    if bar.adjusted("close") < support:
      return None, "signal_close_broken_before_entry"
    in_zone = lower <= bar.adjusted("low") <= upper
    contracted = 0 < bar.volume <= signal.volume * variant.shrink_ratio
    reclaimed = bar.adjusted("close") > support and bar.close > bar.pre_close
    if in_zone and contracted and reclaimed and _can_buy(bar, "close"):
      return position, "entry_found"
  if len(bars) <= variant.max_wait_days:
    return None, "entry_window_unavailable"
  return None, "no_valid_pullback_b_point"


def _next_sellable(bars: list[ResearchBar], position: int) -> ResearchBar | None:
  for bar in bars[position:]:
    if _can_sell(bar):
      return bar
  return None


def _simulate(
  variant: PullbackVariant,
  stock_code: str,
  signal_date: date,
  bars: list[ResearchBar],
  horizon: int,
  benchmark: dict[date, tuple[float, float]],
) -> ResearchOutcome:
  if not bars or bars[0].factor is None:
    return _empty_outcome(variant, stock_code, signal_date, horizon, "skipped", "signal_adjustment_missing")
  entry_position, entry_status = _find_entry(variant, bars)
  if entry_position is None:
    status = "pending" if entry_status == "entry_window_unavailable" else "skipped"
    return _empty_outcome(variant, stock_code, signal_date, horizon, status, entry_status)
  entry_bar = bars[entry_position]
  entry = FilledEntry(
    entry_position,
    entry_bar.trade_date,
    _POSITION_WEIGHT,
    entry_bar.adjusted("close"),
    "pullback_B_close",
  )
  target_position = entry_position + horizon
  return _walk_position(
    variant, stock_code, signal_date, bars, entry, target_position, horizon, benchmark,
  )


def _walk_position(
  variant: PullbackVariant,
  stock_code: str,
  signal_date: date,
  bars: list[ResearchBar],
  entry: FilledEntry,
  target_position: int,
  horizon: int,
  benchmark: dict[date, tuple[float, float]],
) -> ResearchOutcome:
  support = bars[0].adjusted("close")
  available_upper = min(target_position - 1, len(bars) - 1)
  for position in range(entry.position + 1, available_upper + 1):
    bar = bars[position]
    if bar.factor is None:
      return _empty_outcome(variant, stock_code, signal_date, horizon, "skipped", "path_adjustment_missing")
    if not bar.suspended and (bar.is_st or not bar.tradeable):
      return _exit_at_open(
        variant, stock_code, signal_date, bars, entry, position,
        horizon, benchmark, "point_in_time_ineligible",
      )
    if not bar.suspended and bar.adjusted("close") < support:
      return _exit_at_open(
        variant, stock_code, signal_date, bars, entry, position + 1,
        horizon, benchmark, "signal_close_stop",
      )
  if len(bars) <= target_position:
    return _empty_outcome(variant, stock_code, signal_date, horizon, "pending", "future_horizon_unavailable")
  exit_bar = _next_sellable(bars, target_position)
  if exit_bar is None:
    return _empty_outcome(variant, stock_code, signal_date, horizon, "pending", "fixed_exit_unavailable")
  return _completed_outcome(
    variant, stock_code, signal_date, bars, entry, exit_bar,
    exit_bar.adjusted("close"), "close", f"fixed_{horizon}d", horizon, benchmark,
  )


def _exit_at_open(
  variant: PullbackVariant,
  stock_code: str,
  signal_date: date,
  bars: list[ResearchBar],
  entry: FilledEntry,
  start_position: int,
  horizon: int,
  benchmark: dict[date, tuple[float, float]],
  reason: str,
) -> ResearchOutcome:
  exit_bar = _next_sellable(bars, start_position)
  if exit_bar is None:
    return _empty_outcome(variant, stock_code, signal_date, horizon, "pending", f"{reason}_exit_unavailable")
  return _completed_outcome(
    variant, stock_code, signal_date, bars, entry, exit_bar,
    exit_bar.adjusted("open"), "open", reason, horizon, benchmark,
  )


def _completed_outcome(
  variant: PullbackVariant,
  stock_code: str,
  signal_date: date,
  bars: list[ResearchBar],
  entry: FilledEntry,
  exit_bar: ResearchBar,
  exit_price: float,
  exit_field: str,
  exit_reason: str,
  horizon: int,
  benchmark: dict[date, tuple[float, float]],
) -> ResearchOutcome:
  strategy_return = entry.weight * (
    exit_price * (1 - _EXIT_COST) / (entry.price * (1 + _ENTRY_COST)) - 1
  )
  benchmark_return = _benchmark_return(
    benchmark, entry.trade_date, exit_bar.trade_date, exit_field,
  )
  mfe, mae = _excursions(entry, bars, exit_bar.position, exit_field == "close")
  return ResearchOutcome(
    variant.key, stock_code, signal_date, horizon, (entry,), entry.weight,
    exit_bar.trade_date, exit_reason, strategy_return, benchmark_return,
    strategy_return - benchmark_return if benchmark_return is not None else None,
    mfe, mae, "completed", None,
  )


def _benchmark_return(
  benchmark: dict[date, tuple[float, float]],
  entry_date: date,
  exit_date: date,
  exit_field: str,
) -> float | None:
  entry = benchmark.get(entry_date)
  exit_row = benchmark.get(exit_date)
  if entry is None or exit_row is None or entry[1] <= 0:
    return None
  exit_price = exit_row[1] if exit_field == "close" else exit_row[0]
  return exit_price / entry[1] - 1


def _excursions(
  entry: FilledEntry,
  bars: list[ResearchBar],
  exit_position: int,
  include_exit_bar: bool,
) -> tuple[float, float]:
  end = exit_position + 1 if include_exit_bar else exit_position
  highs = [0.0]
  lows = [0.0]
  for bar in bars[entry.position + 1:end]:
    if bar.factor is None or bar.suspended:
      continue
    highs.append(entry.weight * (bar.adjusted("high") / entry.price - 1))
    lows.append(entry.weight * (bar.adjusted("low") / entry.price - 1))
  return max(highs), min(lows)


def _outcomes(
  stock_code: str,
  signal_date: date,
  rows: list[dict[str, Any]],
  benchmark: dict[date, tuple[float, float]],
) -> Iterator[ResearchOutcome]:
  bars = _bars(rows)
  for variant in VARIANTS:
    for horizon in _HORIZONS:
      yield _simulate(variant, stock_code, signal_date, bars, horizon, benchmark)


def main() -> None:
  args = _parse_args()
  read_connection = _connect()
  write_connection = _connect()
  end_date = args.end_date or _latest_date(read_connection)
  run_id = _create_run(write_connection, args.start_date, end_date)
  signal_count = 0
  batch: list[ResearchOutcome] = []
  try:
    benchmark = _load_benchmark(read_connection)
    for stock_code, signal_date, rows in _stream_signal_paths(
      read_connection, args.start_date, end_date, args.max_signals,
    ):
      signal_count += 1
      batch.extend(_outcomes(stock_code, signal_date, rows, benchmark))
      if signal_count % 500 == 0:
        _persist_outcomes(write_connection, run_id, batch)
        batch.clear()
        print(json.dumps({"run_id": str(run_id), "signals_processed": signal_count}))
    _persist_outcomes(write_connection, run_id, batch)
    summary = _aggregate(write_connection, run_id, signal_count)
    print(json.dumps(
      {"run_id": str(run_id), "signals": signal_count, "summary": summary},
      default=str,
      ensure_ascii=False,
    ))
  except Exception as error:
    _mark_failed(write_connection, run_id, error)
    raise
  finally:
    read_connection.close()
    write_connection.close()


_SIGNAL_PATH_SQL = """WITH base AS (
  SELECT price.*,
    factor.cumulative_dr,
    (COALESCE(price.is_suspended,false)
      OR (price.open=0 AND price.high=0 AND price.low=0 AND price.volume=0
        AND price.amount=0 AND price.close=price.pre_close AND price.pre_close>0)
      OR (price.open=0 AND price.high=0 AND price.low=0 AND price.close=0
        AND price.volume=0 AND price.amount=0)) AS suspended
  FROM market.raw_daily_price AS price
  LEFT JOIN market.stock_adjustment_factor_daily AS factor
    ON factor.stock_code=price.stock_code AND factor.trade_date=price.trade_date
      AND factor.data_source='qmt'
  WHERE price.trade_date>=%s
), metrics AS (
  SELECT base.*,
    LAG(volume) OVER stock_history AS previous_volume,
    AVG(close*cumulative_dr) OVER stock_ma_5 AS ma5,
    AVG(close*cumulative_dr) OVER stock_ma_10 AS ma10,
    AVG(close*cumulative_dr) OVER stock_ma_20 AS ma20,
    COUNT(cumulative_dr) OVER stock_ma_20 AS adjusted_count_20
  FROM base
  WINDOW
    stock_history AS (PARTITION BY stock_code ORDER BY trade_date),
    stock_ma_5 AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 4 PRECEDING AND CURRENT ROW),
    stock_ma_10 AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 9 PRECEDING AND CURRENT ROW),
    stock_ma_20 AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW)
), signals AS (
  SELECT metrics.*
  FROM metrics
  WHERE trade_date BETWEEN %s AND %s
    AND NOT (
      stock_code LIKE '%%.BJ'
      OR stock_code LIKE '300%%.SZ'
      OR stock_code LIKE '301%%.SZ'
      OR stock_code LIKE '688%%.SH'
      OR stock_code LIKE '689%%.SH'
    )
    AND NOT suspended
    AND cumulative_dr IS NOT NULL
    AND adjusted_count_20=20
    AND previous_volume>0 AND volume>=previous_volume*3
    AND open>0 AND close>pre_close AND low>0
    AND close*cumulative_dr>GREATEST(ma5,ma10,ma20)
    AND NOT EXISTS (
      SELECT 1 FROM market.stock_st_daily AS st
      WHERE st.stock_code=metrics.stock_code AND st.trade_date=metrics.trade_date
        AND st.data_source='qmt'
    )
    AND EXISTS (
      SELECT 1 FROM market.stock_instrument_period AS instrument
      WHERE instrument.stock_code=metrics.stock_code
        AND instrument.listing_date<=metrics.trade_date
        AND (instrument.delist_date IS NULL OR metrics.trade_date<instrument.delist_date)
        AND (instrument.suspension_date IS NULL OR metrics.trade_date<instrument.suspension_date)
    )
), selected AS (
  SELECT * FROM signals ORDER BY trade_date,stock_code LIMIT %s
)
SELECT selected.stock_code,selected.trade_date AS signal_date,
  path.path_position,path.trade_date,path.open,path.high,path.low,path.close,
  path.pre_close,path.volume,path.is_suspended,path.is_st,path.is_tradeable,
  path.cumulative_dr,path.board
FROM selected
JOIN LATERAL (
  SELECT ROW_NUMBER() OVER (ORDER BY calendar.trade_date)-1 AS path_position,
    calendar.trade_date,price.open,price.high,price.low,price.close,price.pre_close,
    price.volume,
    (price.stock_code IS NULL OR COALESCE(price.is_suspended,false)
      OR (price.open=0 AND price.high=0 AND price.low=0 AND price.volume=0
        AND price.amount=0 AND price.close=price.pre_close AND price.pre_close>0)
      OR (price.open=0 AND price.high=0 AND price.low=0 AND price.close=0
        AND price.volume=0 AND price.amount=0)) AS is_suspended,
    (st.stock_code IS NOT NULL) AS is_st,
    EXISTS (
      SELECT 1 FROM market.stock_instrument_period AS instrument
      WHERE instrument.stock_code=selected.stock_code
        AND instrument.listing_date<=calendar.trade_date
        AND (instrument.delist_date IS NULL OR calendar.trade_date<instrument.delist_date)
        AND (instrument.suspension_date IS NULL OR calendar.trade_date<instrument.suspension_date)
    ) AS is_tradeable,
    factor.cumulative_dr,
    board.board
  FROM market.dim_trade_calendar AS calendar
  LEFT JOIN market.raw_daily_price AS price ON price.stock_code=selected.stock_code
    AND price.trade_date=calendar.trade_date
  LEFT JOIN market.stock_adjustment_factor_daily AS factor
    ON factor.stock_code=selected.stock_code AND factor.trade_date=calendar.trade_date
      AND factor.data_source='qmt'
  LEFT JOIN market.stock_st_daily AS st ON st.stock_code=selected.stock_code
    AND st.trade_date=calendar.trade_date AND st.data_source='qmt'
  LEFT JOIN market.stock_board_period AS board ON board.stock_code=selected.stock_code
    AND board.effective_start<=calendar.trade_date
    AND (board.effective_end IS NULL OR calendar.trade_date<board.effective_end)
  WHERE calendar.is_open AND calendar.trade_date>=selected.trade_date
  ORDER BY calendar.trade_date
  LIMIT %s
) AS path ON true
ORDER BY selected.stock_code,selected.trade_date,path.path_position"""


if __name__ == "__main__":
  main()
