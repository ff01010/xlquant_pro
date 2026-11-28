"""Rebuild current simulated positions from confirmed same-close signals."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import date
import json
from typing import Any
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Json

from scripts.run_stock_selection_signal_research import _connect
from src.server.services.stock_selection_event_study import (
  EventOutcome,
  OutcomeBar,
  current_position_valuation,
  settle_outcomes,
)
from src.server.services.stock_selection_review_service import (
  _entry_rejection,
  _net_return,
  _valuation_net_return,
)


_RULES = {
  "BREAKOUT": "breakout_same_close",
  "PULLBACK": "pullback_same_close",
  "RETEST": "breakout_retest_same_close",
}


@dataclass(frozen=True)
class ReplaySignal:
  source_run_id: UUID
  stock_code: str
  trigger_date: date
  signal_status: str
  total_score: float | None = None
  breakout_date: date | None = None


@dataclass
class ReplayPosition:
  entry_id: UUID
  signal: ReplaySignal
  rule: str
  status: str
  unavailable_reason: str | None
  entry_price: float | None
  active_through: date | None
  signal_events: list[dict[str, object]] = field(default_factory=list)


def _load_signals(connection: Connection[Any]) -> list[ReplaySignal]:
  with connection.cursor(row_factory=dict_row) as cursor:
    cursor.execute(
      """SELECT review.source_run_id,feature.stock_code,feature.trade_date AS trigger_date,
        feature.signal_status,feature.total_score::float8 AS total_score,
        NULL::date AS breakout_date
      FROM model.stock_selection_daily_review AS review
      JOIN model.stock_selection_research_feature_snapshot AS feature
        ON feature.research_run_id=review.research_run_id
      WHERE feature.baseline_candidate
        AND feature.signal_status IN ('BREAKOUT','PULLBACK')"""
    )
    rows = list(cursor.fetchall())
    cursor.execute(
      """SELECT DISTINCT ON (entry.stock_code,(event->>'trigger_date')::date)
        run.run_id AS source_run_id,entry.stock_code,
        (event->>'trigger_date')::date AS trigger_date,'RETEST' AS signal_status,
        NULL::numeric AS total_score,(event->>'breakout_date')::date AS breakout_date
      FROM model.stock_selection_simulated_entry AS entry
      CROSS JOIN LATERAL jsonb_array_elements(
        COALESCE(entry.source_context->'signal_events','[]'::jsonb)
      ) AS event
      JOIN LATERAL (
        SELECT candidate.run_id FROM model.stock_selection_run AS candidate
        WHERE candidate.trade_date=(event->>'trigger_date')::date
          AND candidate.status='completed'
        ORDER BY candidate.attempt_no DESC LIMIT 1
      ) AS run ON true
      WHERE entry.entry_price_basis='next_open'
        AND event->>'signal_status'='RETEST'
      ORDER BY entry.stock_code,(event->>'trigger_date')::date,entry.created_at"""
    )
    rows.extend(cursor.fetchall())
  return sorted(
    (ReplaySignal(**row) for row in rows),
    key=lambda item: (
      item.trigger_date,
      item.stock_code,
      {"BREAKOUT": 1, "PULLBACK": 2, "RETEST": 3}[item.signal_status],
    ),
  )


def _trade_calendar(connection: Connection[Any], start: date) -> list[date]:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT trade_date FROM market.dim_trade_calendar
      WHERE is_open AND trade_date>=%s ORDER BY trade_date""",
      (start,),
    )
    return [row[0] for row in cursor.fetchall()]


def _entry_fact(
  connection: Connection[Any], signal: ReplaySignal
) -> dict[str, Any]:
  with connection.cursor(row_factory=dict_row) as cursor:
    cursor.execute(
      """SELECT price.open,price.high,price.low,price.close,price.pre_close,
        price.volume,price.amount,board.board,(st.stock_code IS NOT NULL) AS is_st,
        COALESCE(st.statuses,ARRAY[]::text[]) AS risk_warning_statuses,
        (COALESCE(price.is_suspended,false) OR (
          price.open=0 AND price.high=0 AND price.low=0 AND price.volume=0
          AND price.amount=0 AND price.close=price.pre_close AND price.pre_close>0
        )) AS is_suspended,%s::date AS planned_entry_date
      FROM market.raw_daily_price AS price
      LEFT JOIN market.stock_board_period AS board
        ON board.stock_code=price.stock_code
        AND board.effective_start<=price.trade_date
        AND (board.effective_end IS NULL OR board.effective_end>price.trade_date)
      LEFT JOIN market.stock_st_daily AS st ON st.stock_code=price.stock_code
        AND st.trade_date=price.trade_date AND st.data_source='qmt'
      WHERE price.stock_code=%s AND price.trade_date=%s""",
      (signal.trigger_date, signal.stock_code, signal.trigger_date),
    )
    row = cursor.fetchone()
  if row is None:
    return {
      "planned_entry_date": signal.trigger_date,
      "entry_price_basis": "same_close",
      "close": None,
      "is_suspended": False,
      "volume": None,
      "pre_close": None,
    }
  row["entry_price_basis"] = "same_close"
  return row


def _event(signal: ReplaySignal) -> dict[str, object]:
  event: dict[str, object] = {
    "trigger_date": str(signal.trigger_date),
    "entry_rules": [_RULES[signal.signal_status]],
    "signal_status": signal.signal_status,
  }
  if signal.total_score is not None:
    event["total_score"] = signal.total_score
  if signal.breakout_date is not None:
    event["breakout_date"] = str(signal.breakout_date)
  return event


def _active_through(
  signal_date: date, calendar: list[date], positions: dict[date, int]
) -> date | None:
  position = positions.get(signal_date)
  if position is None or position + 20 >= len(calendar):
    return None
  return calendar[position + 20]


def _build_positions(
  connection: Connection[Any], signals: list[ReplaySignal]
) -> list[ReplayPosition]:
  if not signals:
    return []
  calendar = _trade_calendar(connection, signals[0].trigger_date)
  calendar_positions = {trade_date: index for index, trade_date in enumerate(calendar)}
  active: dict[str, ReplayPosition] = {}
  positions: list[ReplayPosition] = []
  for signal in signals:
    current = active.get(signal.stock_code)
    if current is not None and (
      current.active_through is None or signal.trigger_date <= current.active_through
    ):
      event = _event(signal)
      if event not in current.signal_events:
        current.signal_events.append(event)
      continue
    fact = _entry_fact(connection, signal)
    reason = _entry_rejection(fact)
    position = ReplayPosition(
      entry_id=uuid4(),
      signal=signal,
      rule=_RULES[signal.signal_status],
      status="skipped" if reason else "entered",
      unavailable_reason=reason,
      entry_price=None if reason else float(fact["close"]),
      active_through=(
        None if reason else _active_through(
          signal.trigger_date, calendar, calendar_positions
        )
      ),
      signal_events=[_event(signal)],
    )
    positions.append(position)
    if reason is None:
      active[signal.stock_code] = position
  return positions


def _bars(
  connection: Connection[Any], table: str, code_field: str, code: str,
  start: date, end: date,
) -> tuple[OutcomeBar, ...]:
  suspended = (
    "false" if table == "market.raw_daily_index"
    else "COALESCE(is_suspended,false)"
  )
  query = f"""SELECT trade_date,open,high,low,close,
    {suspended} AS is_suspended FROM {table}
    WHERE {code_field}=%s AND trade_date>=%s AND trade_date<=%s
    ORDER BY trade_date"""
  with connection.cursor() as cursor:
    cursor.execute(query, (code, start, end))
    return tuple(OutcomeBar(*row) for row in cursor.fetchall())


def _position_rows(
  connection: Connection[Any], position: ReplayPosition, as_of: date
) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
  if position.status != "entered" or position.entry_price is None:
    return [], []
  stock = _bars(
    connection, "market.raw_daily_price", "stock_code",
    position.signal.stock_code, position.signal.trigger_date, as_of,
  )
  benchmark = _bars(
    connection, "market.raw_daily_index", "index_code",
    "000300.SH", position.signal.trigger_date, as_of,
  )
  daily_rows = _daily_rows(position, stock, benchmark)
  outcomes = settle_outcomes(
    stock, benchmark, position.entry_price, "same_close"
  )
  return daily_rows, [_outcome_row(position, outcome) for outcome in outcomes]


def _daily_rows(
  position: ReplayPosition,
  stock: tuple[OutcomeBar, ...],
  benchmark: tuple[OutcomeBar, ...],
) -> list[tuple[object, ...]]:
  rows = []
  for index in range(1, min(len(benchmark), 21)):
    valuation = current_position_valuation(
      stock, benchmark[:index + 1], benchmark[index].trade_date,
      position.entry_price, "same_close",
    )
    net = _valuation_net_return(valuation, float(position.entry_price), .0008, .0013)
    excess = (
      None if net is None or valuation.benchmark_return is None
      else net - valuation.benchmark_return
    )
    rows.append((
      position.entry_id, valuation.valuation_date, valuation.holding_days,
      valuation.close_price, valuation.gross_return, net,
      valuation.benchmark_return, excess, valuation.mfe, valuation.mae,
      valuation.max_holding_drawdown, valuation.status,
      valuation.unavailable_reason,
    ))
  return rows


def _outcome_row(
  position: ReplayPosition, outcome: EventOutcome
) -> tuple[object, ...]:
  net = _net_return(outcome, .0008, .0013)
  return (
    position.entry_id, outcome.horizon_days, outcome.exit_date,
    outcome.exit_price, outcome.stock_return, net, outcome.benchmark_return,
    None if net is None or outcome.benchmark_return is None
    else net - outcome.benchmark_return,
    outcome.mfe, outcome.mae, outcome.max_holding_drawdown, outcome.status,
    outcome.unavailable_reason, outcome.status,
  )


def _persist(
  connection: Connection[Any], positions: list[ReplayPosition], as_of: date
) -> dict[str, int]:
  daily_rows: list[tuple[object, ...]] = []
  outcome_rows: list[tuple[object, ...]] = []
  for position in positions:
    daily, outcomes = _position_rows(connection, position, as_of)
    daily_rows.extend(daily)
    outcome_rows.extend(outcomes)
  with connection.cursor() as cursor:
    cursor.executemany(_ENTRY_INSERT_SQL, [_entry_row(item) for item in positions])
    cursor.executemany(_DAILY_INSERT_SQL, daily_rows)
    cursor.executemany(_OUTCOME_INSERT_SQL, outcome_rows)
  return {
    "position_count": len(positions),
    "entered_count": sum(item.status == "entered" for item in positions),
    "skipped_count": sum(item.status == "skipped" for item in positions),
    "daily_return_count": len(daily_rows),
    "outcome_count": len(outcome_rows),
  }


def _entry_row(position: ReplayPosition) -> tuple[object, ...]:
  context = {
    "signal_status": position.signal.signal_status,
    "total_score": position.signal.total_score,
    "entry_rules": [position.rule],
    "signal_events": position.signal_events,
  }
  return (
    position.entry_id, position.signal.source_run_id,
    position.signal.stock_code, position.rule, position.signal.trigger_date,
    position.signal.trigger_date,
    position.signal.trigger_date if position.status == "entered" else None,
    position.entry_price, "same_close", position.status,
    position.unavailable_reason, Json(context), position.status,
  )


def rebuild(connection: Connection[Any], apply: bool) -> dict[str, object]:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT COUNT(*) FROM model.stock_selection_simulated_entry
      WHERE entry_price_basis='same_close'"""
    )
    existing_count = cursor.fetchone()[0]
    cursor.execute("SELECT MAX(trade_date) FROM model.stock_selection_daily_review")
    as_of = cursor.fetchone()[0]
  if existing_count:
    raise RuntimeError(f"已存在 {existing_count} 条同收盘口径记录，停止重复重建")
  if as_of is None:
    raise RuntimeError("没有可重建的每日复盘")
  signals = _load_signals(connection)
  positions = _build_positions(connection, signals)
  preview: dict[str, object] = {
    "as_of": str(as_of),
    "signal_count": len(signals),
    "signal_counts": {
      key: sum(signal.signal_status == key for signal in signals)
      for key in _RULES
    },
    "position_count": len(positions),
    "entered_count": sum(item.status == "entered" for item in positions),
    "skipped_count": sum(item.status == "skipped" for item in positions),
    "entry_rule_counts": {
      rule: sum(position.rule == rule for position in positions)
      for rule in _RULES.values()
    },
    "applied": apply,
  }
  if not apply:
    connection.rollback()
    return preview
  try:
    preview.update(_persist(connection, positions, as_of))
    connection.commit()
  except Exception:
    connection.rollback()
    raise
  return preview


_ENTRY_INSERT_SQL = """INSERT INTO model.stock_selection_simulated_entry
  (entry_id,source_run_id,stock_code,entry_rule,trigger_date,planned_entry_date,
   entry_date,entry_price,entry_price_basis,status,unavailable_reason,
   source_context,entered_at)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
  CASE WHEN %s='entered' THEN CURRENT_TIMESTAMP END)"""

_DAILY_INSERT_SQL = """INSERT INTO model.stock_selection_simulated_daily_return
  (entry_id,valuation_date,holding_days,close_price,gross_return,net_return,
   benchmark_return,excess_return,mfe,mae,max_holding_drawdown,status,
   unavailable_reason)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"""

_OUTCOME_INSERT_SQL = """INSERT INTO model.stock_selection_simulated_outcome
  (entry_id,horizon_days,exit_date,exit_price,gross_return,net_return,
   benchmark_return,excess_return,mfe,mae,max_holding_drawdown,status,
   unavailable_reason,settled_at)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
  CASE WHEN %s='pending' THEN NULL ELSE CURRENT_TIMESTAMP END)"""


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--apply", action="store_true")
  args = parser.parse_args()
  connection = _connect()
  try:
    print(json.dumps(rebuild(connection, args.apply), ensure_ascii=False, indent=2))
  finally:
    connection.close()


if __name__ == "__main__":
  main()
