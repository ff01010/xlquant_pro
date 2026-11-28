"""Run point-in-time research for the triple-volume holding setup."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import date
from itertools import groupby
import json
from typing import Any, Iterable, Iterator
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)

_ENTRY_COST = 0.0008
_EXIT_COST = 0.0013
_HORIZONS = (5, 10, 20)
_PATH_DAYS = 32


@dataclass(frozen=True)
class ResearchVariant:
  key: str
  base_entries: tuple[tuple[int, float], ...] = ((2, 0.25), (3, 0.25))
  sideways_entry_days: tuple[int, ...] = ()
  right_side_volume_ratio: float | None = None
  right_side_max_age: int | None = None


@dataclass(frozen=True)
class ResearchBar:
  position: int
  trade_date: date
  open: float
  high: float
  low: float
  close: float
  pre_close: float
  volume: float
  factor: float | None
  suspended: bool
  is_st: bool
  tradeable: bool
  board: str | None

  def adjusted(self, field: str) -> float:
    return float(getattr(self, field)) * float(self.factor or 0)


@dataclass(frozen=True)
class PlannedEntry:
  position: int
  weight: float
  reason: str
  price_field: str = "open"


@dataclass(frozen=True)
class FilledEntry:
  position: int
  trade_date: date
  weight: float
  price: float
  reason: str


@dataclass(frozen=True)
class ResearchOutcome:
  variant_key: str
  stock_code: str
  signal_date: date
  horizon_days: int
  entry_legs: tuple[FilledEntry, ...]
  invested_ratio: float
  exit_date: date | None
  exit_reason: str | None
  strategy_return: float | None
  benchmark_return: float | None
  excess_return: float | None
  mfe: float | None
  mae: float | None
  status: str
  unavailable_reason: str | None


VARIANTS = (
  ResearchVariant("entry_t1_50", base_entries=((1, 0.5),)),
  ResearchVariant("entry_t1_25_t2_25", base_entries=((1, 0.25), (2, 0.25))),
  ResearchVariant("entry_t1_25_t3_25", base_entries=((1, 0.25), (3, 0.25))),
  ResearchVariant("entry_t2_50", base_entries=((2, 0.5),)),
  ResearchVariant("base_t2_t3_50"),
  ResearchVariant("entry_t3_50", base_entries=((3, 0.5),)),
  ResearchVariant("sideways_t4_t5_100", sideways_entry_days=(4, 5)),
  ResearchVariant("right_side_prev_100_d5", right_side_volume_ratio=1.0, right_side_max_age=5),
  ResearchVariant("right_side_prev_120_d5", right_side_volume_ratio=1.2, right_side_max_age=5),
  ResearchVariant("right_side_prev_150_d5", right_side_volume_ratio=1.5, right_side_max_age=5),
  ResearchVariant("right_side_prev_100_d7", right_side_volume_ratio=1.0, right_side_max_age=7),
)


def _connect() -> Connection:
  return Connection.connect(
    host=ASHARE_DB_HOST,
    port=ASHARE_DB_PORT,
    dbname=ASHARE_DB_NAME,
    user=ASHARE_DB_USER,
    password=ASHARE_DB_PASSWORD,
    row_factory=dict_row,
  )


def _parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser()
  parser.add_argument("--start-date", type=date.fromisoformat, default=date(2021, 1, 12))
  parser.add_argument("--end-date", type=date.fromisoformat)
  parser.add_argument("--max-signals", type=int)
  return parser.parse_args()


def _latest_date(connection: Connection) -> date:
  with connection.cursor() as cursor:
    cursor.execute("SELECT MAX(trade_date) AS trade_date FROM market.raw_daily_price")
    row = cursor.fetchone()
  if row is None or row["trade_date"] is None:
    raise RuntimeError("A-share daily history is empty")
  return row["trade_date"]


def _create_run(
  connection: Connection,
  start_date: date,
  end_date: date,
) -> UUID:
  parameters = {
    "signal": {"volume_ratio": 3.0, "positive_close": True, "support": "signal_low"},
    "universe": {"excluded_boards": ["创业板", "科创板", "北交所"]},
    "t1_rejection": "bearish_candle_and_volume_greater_than_signal_day",
    "entry_horizon_anchor": "last_planned_entry",
    "variants": [asdict(variant) for variant in VARIANTS],
    "horizons": list(_HORIZONS),
    "costs": {"entry": _ENTRY_COST, "exit": _EXIT_COST},
    "execution": {
      "T+1": "close",
      "later_scheduled_entries": "open",
      "conditional_entries": "next_open_after_known_condition",
    },
  }
  with connection.cursor() as cursor:
    cursor.execute(
      """INSERT INTO model.triple_volume_research_run (
        strategy_version,status,observation_start,observation_end,parameters
      ) VALUES ('v6-t1-green-candle-filter','running',%s,%s,%s::jsonb) RETURNING research_run_id""",
      (start_date, end_date, json.dumps(parameters, ensure_ascii=False)),
    )
    row = cursor.fetchone()
  connection.commit()
  if row is None:
    raise RuntimeError("Failed to create triple-volume research run")
  return row["research_run_id"]


def _load_benchmark(connection: Connection) -> dict[date, tuple[float, float]]:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT trade_date,open,close FROM market.raw_daily_index
      WHERE index_code='000300.SH' AND open>0 AND close>0 ORDER BY trade_date"""
    )
    return {
      row["trade_date"]: (float(row["open"]), float(row["close"]))
      for row in cursor.fetchall()
    }


def _stream_signal_paths(
  connection: Connection,
  start_date: date,
  end_date: date,
  max_signals: int | None,
) -> Iterator[tuple[str, date, list[dict[str, Any]]]]:
  limit = max_signals if max_signals is not None else 2_147_483_647
  with connection.cursor(name="triple_volume_signal_paths") as cursor:
    cursor.execute(_SIGNAL_PATH_SQL, (start_date, end_date, limit, _PATH_DAYS))
    for key, rows in groupby(
      cursor,
      key=lambda row: (str(row["stock_code"]), row["signal_date"]),
    ):
      stock_code, signal_date = key
      yield stock_code, signal_date, list(rows)


def _bars(rows: list[dict[str, Any]]) -> list[ResearchBar]:
  return [
    ResearchBar(
      position=int(row["path_position"]),
      trade_date=row["trade_date"],
      open=float(row["open"] or 0),
      high=float(row["high"] or 0),
      low=float(row["low"] or 0),
      close=float(row["close"] or 0),
      pre_close=float(row["pre_close"] or 0),
      volume=float(row["volume"] or 0),
      factor=float(row["cumulative_dr"]) if row["cumulative_dr"] is not None else None,
      suspended=bool(row["is_suspended"]),
      is_st=bool(row["is_st"]),
      tradeable=bool(row["is_tradeable"]),
      board=row["board"],
    )
    for row in rows
  ]


def _planned_entries(
  variant: ResearchVariant,
  bars: list[ResearchBar],
) -> list[PlannedEntry]:
  entries = [
    PlannedEntry(
      position,
      weight,
      f"T+{position}",
      "close" if position == 1 else "open",
    )
    for position, weight in variant.base_entries
  ]
  if len(bars) < 4 or bars[0].factor is None:
    return entries
  support = bars[0].adjusted("low")
  signal_high = bars[0].adjusted("high")
  for position in variant.sideways_entry_days:
    if _still_sideways(bars, position, support, signal_high):
      entries.append(PlannedEntry(position, 0.25, f"T+{position}_sideways"))
  right_side = _right_side_entry(variant, bars)
  if right_side is not None:
    entries.append(right_side)
  return sorted(entries, key=lambda item: item.position)


def _still_sideways(
  bars: list[ResearchBar],
  entry_position: int,
  support: float,
  signal_high: float,
) -> bool:
  known = bars[1:entry_position]
  return bool(known) and all(
    bar.factor is not None
    and (bar.suspended or bar.adjusted("low") >= support)
    and (bar.suspended or bar.adjusted("close") <= signal_high)
    for bar in known
  )


def _right_side_entry(
  variant: ResearchVariant,
  bars: list[ResearchBar],
) -> PlannedEntry | None:
  ratio = variant.right_side_volume_ratio
  max_age = variant.right_side_max_age
  if ratio is None or max_age is None:
    return None
  upper = min(max_age, len(bars) - 2)
  for position in range(2, upper + 1):
    current = bars[position]
    previous = bars[position - 1]
    if current.factor is None or any(bar.factor is None for bar in bars[:position]):
      continue
    prior_high = max(bar.adjusted("high") for bar in bars[:position])
    if (
      current.tradeable
      and not current.suspended
      and not current.is_st
      and current.adjusted("close") > prior_high
      and previous.volume > 0
      and current.volume >= previous.volume * ratio
    ):
      return PlannedEntry(position + 1, 0.5, f"right_side_T+{position}")
  return None


def _simulate(
  variant: ResearchVariant,
  stock_code: str,
  signal_date: date,
  bars: list[ResearchBar],
  horizon: int,
  benchmark: dict[date, tuple[float, float]],
) -> ResearchOutcome:
  entries = _planned_entries(variant, bars)
  if (
    len(bars) > 1
    and min(entry.position for entry in entries) >= 2
    and _is_t1_bearish_expansion(bars[0], bars[1])
  ):
    return _empty_outcome(
      variant,
      stock_code,
      signal_date,
      horizon,
      "skipped",
      "t1_bearish_expansion",
    )
  exit_position = max(entry.position for entry in entries) + horizon
  if len(bars) <= exit_position:
    return _empty_outcome(variant, stock_code, signal_date, horizon, "pending", "future_horizon_unavailable")
  if bars[0].factor is None:
    return _empty_outcome(variant, stock_code, signal_date, horizon, "skipped", "signal_adjustment_missing")
  support = bars[0].adjusted("low")
  filled: list[FilledEntry] = []
  planned_by_position = {entry.position: entry for entry in entries}
  for position in range(1, exit_position + 1):
    bar = bars[position]
    if bar.factor is None:
      return _empty_outcome(variant, stock_code, signal_date, horizon, "skipped", "path_adjustment_missing")
    forced = _forced_exit(bars, position, support, bool(filled))
    if forced is not None:
      exit_bar, exit_price, reason = forced
      if not filled:
        return _empty_outcome(variant, stock_code, signal_date, horizon, "skipped", reason)
      return _completed_outcome(variant, stock_code, signal_date, horizon, filled, exit_bar, exit_price, reason, bars, benchmark)
    if not filled and not bar.suspended and bar.adjusted("low") < support:
      return _empty_outcome(
        variant, stock_code, signal_date, horizon, "skipped",
        "signal_low_broken_before_entry",
      )
    planned = planned_by_position.get(position)
    if planned is not None and _can_buy(bar, planned.price_field):
      filled.append(FilledEntry(
        position,
        bar.trade_date,
        planned.weight,
        bar.adjusted(planned.price_field),
        planned.reason,
      ))
    if filled and not bar.suspended and bar.adjusted("low") < support:
      exit_bar = _next_sellable(bars, position)
      if exit_bar is None:
        return _empty_outcome(variant, stock_code, signal_date, horizon, "pending", "stop_exit_unavailable")
      exit_price = support if exit_bar.position == position else exit_bar.adjusted("open")
      return _completed_outcome(variant, stock_code, signal_date, horizon, filled, exit_bar, exit_price, "signal_low_stop", bars, benchmark)
  if not filled:
    return _empty_outcome(variant, stock_code, signal_date, horizon, "skipped", "all_entries_unavailable")
  exit_bar = _next_sellable(bars, exit_position)
  if exit_bar is None:
    return _empty_outcome(variant, stock_code, signal_date, horizon, "pending", "fixed_exit_unavailable")
  return _completed_outcome(
    variant, stock_code, signal_date, horizon, filled, exit_bar,
    exit_bar.adjusted("close"), f"fixed_{horizon}d", bars, benchmark,
  )


def _is_t1_bearish_expansion(signal: ResearchBar, t1: ResearchBar) -> bool:
  return (
    not t1.suspended
    and t1.close < t1.open
    and t1.volume > signal.volume
  )


def _forced_exit(
  bars: list[ResearchBar],
  position: int,
  support: float,
  has_position: bool,
) -> tuple[ResearchBar, float, str] | None:
  bar = bars[position]
  if bar.suspended:
    return None
  invalid = bar.is_st or not bar.tradeable
  gap_below_support = bar.adjusted("open") < support
  if not invalid and not gap_below_support:
    return None
  if not has_position:
    return bar, 0.0, "invalid_before_entry"
  exit_bar = _next_sellable(bars, position)
  if exit_bar is None:
    return None
  reason = "point_in_time_ineligible" if invalid else "signal_low_gap"
  return exit_bar, exit_bar.adjusted("open"), reason


def _can_buy(bar: ResearchBar, price_field: str = "open") -> bool:
  return (
    bar.factor is not None
    and bar.tradeable
    and not bar.suspended
    and not bar.is_st
    and float(getattr(bar, price_field)) > 0
    and not _one_price_limit(bar, "up")
  )


def _can_sell(bar: ResearchBar) -> bool:
  return (
    bar.factor is not None
    and bar.tradeable
    and not bar.suspended
    and bar.open > 0
    and not _one_price_limit(bar, "down")
  )


def _one_price_limit(bar: ResearchBar, direction: str) -> bool:
  if bar.pre_close <= 0 or not (bar.open == bar.high == bar.low == bar.close):
    return False
  limit = 0.30 if bar.board == "北交所" else 0.20 if bar.board in {"创业板", "科创板"} else 0.10
  change = round(bar.close / bar.pre_close - 1, 4)
  return change >= limit if direction == "up" else change <= -limit


def _next_sellable(bars: list[ResearchBar], position: int) -> ResearchBar | None:
  for bar in bars[position:]:
    if _can_sell(bar):
      return bar
  return None


def _completed_outcome(
  variant: ResearchVariant,
  stock_code: str,
  signal_date: date,
  horizon: int,
  entries: list[FilledEntry],
  exit_bar: ResearchBar,
  exit_price: float,
  exit_reason: str,
  bars: list[ResearchBar],
  benchmark: dict[date, tuple[float, float]],
) -> ResearchOutcome:
  invested = sum(entry.weight for entry in entries)
  strategy_return = sum(
    entry.weight * (exit_price * (1 - _EXIT_COST) / (entry.price * (1 + _ENTRY_COST)) - 1)
    for entry in entries
  )
  first_entry = min(entries, key=lambda item: item.position)
  benchmark_return = _benchmark_return(benchmark, first_entry.trade_date, exit_bar.trade_date)
  mfe, mae = _excursions(entries, bars, exit_bar.position)
  return ResearchOutcome(
    variant.key, stock_code, signal_date, horizon, tuple(entries), invested,
    exit_bar.trade_date, exit_reason, strategy_return, benchmark_return,
    strategy_return - benchmark_return if benchmark_return is not None else None,
    mfe, mae, "completed", None,
  )


def _benchmark_return(
  benchmark: dict[date, tuple[float, float]],
  entry_date: date,
  exit_date: date,
) -> float | None:
  entry = benchmark.get(entry_date)
  exit_row = benchmark.get(exit_date)
  if entry is None or exit_row is None or entry[0] <= 0:
    return None
  return exit_row[1] / entry[0] - 1


def _excursions(
  entries: list[FilledEntry],
  bars: list[ResearchBar],
  exit_position: int,
) -> tuple[float, float]:
  highs: list[float] = []
  lows: list[float] = []
  for position in range(min(entry.position for entry in entries), exit_position + 1):
    bar = bars[position]
    if bar.factor is None or bar.suspended:
      continue
    active = [entry for entry in entries if entry.position <= position]
    highs.append(sum(entry.weight * (bar.adjusted("high") / entry.price - 1) for entry in active))
    lows.append(sum(entry.weight * (bar.adjusted("low") / entry.price - 1) for entry in active))
  return (max(highs, default=0.0), min(lows, default=0.0))


def _empty_outcome(
  variant: ResearchVariant,
  stock_code: str,
  signal_date: date,
  horizon: int,
  status: str,
  reason: str,
) -> ResearchOutcome:
  return ResearchOutcome(
    variant.key, stock_code, signal_date, horizon, (), 0.0, None, None,
    None, None, None, None, None, status, reason,
  )


def _outcomes(
  stock_code: str,
  signal_date: date,
  rows: list[dict[str, Any]],
  benchmark: dict[date, tuple[float, float]],
) -> Iterable[ResearchOutcome]:
  bars = _bars(rows)
  for variant in VARIANTS:
    for horizon in _HORIZONS:
      yield _simulate(variant, stock_code, signal_date, bars, horizon, benchmark)


def _persist_outcomes(
  connection: Connection,
  run_id: UUID,
  outcomes: list[ResearchOutcome],
) -> None:
  if not outcomes:
    return
  columns = "research_run_id,variant_key,stock_code,signal_date,horizon_days,entry_legs,invested_ratio,exit_date,exit_reason,strategy_return,benchmark_return,excess_return,mfe,mae,status,unavailable_reason"
  with connection.cursor() as cursor:
    with cursor.copy(f"COPY model.triple_volume_research_outcome ({columns}) FROM STDIN") as copy:
      for outcome in outcomes:
        legs = [
          {
            "trade_date": entry.trade_date.isoformat(),
            "weight": entry.weight,
            "price": entry.price,
            "reason": entry.reason,
          }
          for entry in outcome.entry_legs
        ]
        copy.write_row((
          run_id, outcome.variant_key, outcome.stock_code, outcome.signal_date,
          outcome.horizon_days, json.dumps(legs, ensure_ascii=False), outcome.invested_ratio,
          outcome.exit_date, outcome.exit_reason, outcome.strategy_return,
          outcome.benchmark_return, outcome.excess_return, outcome.mfe, outcome.mae,
          outcome.status, outcome.unavailable_reason,
        ))
  connection.commit()


def _aggregate(connection: Connection, run_id: UUID, signal_count: int) -> list[dict[str, Any]]:
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.triple_volume_research_summary WHERE research_run_id=%s", (run_id,))
    cursor.execute(_AGGREGATE_SQL, (run_id, run_id))
    cursor.execute(
      """SELECT variant_key,horizon_days,signal_count,completed_count,
        average_invested_ratio,average_return,win_rate,average_excess_return,
        average_mfe,average_mae
      FROM model.triple_volume_research_summary
      WHERE research_run_id=%s AND window_key='ALL'
      ORDER BY horizon_days,variant_key""",
      (run_id,),
    )
    summary = list(cursor.fetchall())
    cursor.execute(
      """UPDATE model.triple_volume_research_run
      SET status='completed',completed_at=CURRENT_TIMESTAMP,summary=%s::jsonb
      WHERE research_run_id=%s""",
      (json.dumps({"signal_count": signal_count}, ensure_ascii=False), run_id),
    )
  connection.commit()
  return summary


def _mark_failed(connection: Connection, run_id: UUID, error: Exception) -> None:
  connection.rollback()
  with connection.cursor() as cursor:
    cursor.execute(
      """UPDATE model.triple_volume_research_run
      SET status='failed',completed_at=CURRENT_TIMESTAMP,failure_reason=%s
      WHERE research_run_id=%s""",
      (str(error)[:2000], run_id),
    )
  connection.commit()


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
    print(json.dumps({"run_id": str(run_id), "signals": signal_count, "summary": summary}, default=str, ensure_ascii=False))
  except Exception as error:
    _mark_failed(write_connection, run_id, error)
    raise
  finally:
    read_connection.close()
    write_connection.close()


_SIGNAL_PATH_SQL = """WITH ordered AS (
  SELECT price.*,
    LAG(price.trade_date) OVER (PARTITION BY price.stock_code ORDER BY price.trade_date) AS previous_trade_date,
    LAG(price.volume) OVER (PARTITION BY price.stock_code ORDER BY price.trade_date) AS previous_volume,
    (COALESCE(price.is_suspended,false)
      OR (price.open=0 AND price.high=0 AND price.low=0 AND price.volume=0
        AND price.amount=0 AND price.close=price.pre_close AND price.pre_close>0)
      OR (price.open=0 AND price.high=0 AND price.low=0 AND price.close=0
        AND price.volume=0 AND price.amount=0)) AS suspended
  FROM market.raw_daily_price AS price
), signals AS (
  SELECT ordered.*
  FROM ordered
  WHERE ordered.trade_date BETWEEN %s AND %s
    AND NOT (
      ordered.stock_code LIKE '%%.BJ'
      OR ordered.stock_code LIKE '300%%.SZ'
      OR ordered.stock_code LIKE '301%%.SZ'
      OR ordered.stock_code LIKE '688%%.SH'
      OR ordered.stock_code LIKE '689%%.SH'
    )
    AND NOT ordered.suspended
    AND ordered.open>0 AND ordered.high>=ordered.low AND ordered.low>0
    AND ordered.close>ordered.pre_close AND ordered.pre_close>0
    AND ordered.previous_volume>0
    AND ordered.volume>=ordered.previous_volume*3
    AND NOT EXISTS (
      SELECT 1 FROM market.stock_st_daily AS st
      WHERE st.stock_code=ordered.stock_code AND st.trade_date=ordered.trade_date
        AND st.data_source='qmt'
    )
    AND EXISTS (
      SELECT 1 FROM market.stock_instrument_period AS instrument
      WHERE instrument.stock_code=ordered.stock_code
        AND instrument.listing_date<=ordered.trade_date
        AND (instrument.delist_date IS NULL OR ordered.trade_date<instrument.delist_date)
        AND (instrument.suspension_date IS NULL OR ordered.trade_date<instrument.suspension_date)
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

_AGGREGATE_SQL = """WITH source AS (
  SELECT outcome.*,
    EXTRACT(YEAR FROM signal_date)::integer::text AS year_key
  FROM model.triple_volume_research_outcome AS outcome
  WHERE research_run_id=%s
), windows AS (
  SELECT *, 'ALL'::text AS window_key FROM source
  UNION ALL
  SELECT *, year_key AS window_key FROM source
)
INSERT INTO model.triple_volume_research_summary (
  research_run_id,variant_key,horizon_days,window_key,signal_count,completed_count,
  average_invested_ratio,average_return,win_rate,average_benchmark_return,
  average_excess_return,average_mfe,average_mae
)
SELECT %s,variant_key,horizon_days,window_key,COUNT(*),
  COUNT(*) FILTER (WHERE status='completed'),
  AVG(invested_ratio) FILTER (WHERE status='completed'),
  AVG(strategy_return) FILTER (WHERE status='completed'),
  AVG((strategy_return>0)::integer) FILTER (WHERE status='completed'),
  AVG(benchmark_return) FILTER (WHERE status='completed'),
  AVG(excess_return) FILTER (WHERE status='completed'),
  AVG(mfe) FILTER (WHERE status='completed'),
  AVG(mae) FILTER (WHERE status='completed')
FROM windows
GROUP BY variant_key,horizon_days,window_key"""


if __name__ == "__main__":
  main()
