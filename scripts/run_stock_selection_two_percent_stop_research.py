"""Compare a D1-only 2% stop with the current fixed holding horizons."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

import pandas as pd
from psycopg import Connection

from scripts.run_stock_selection_signal_research import _connect


_STRATEGY_VERSION = "v1.13"
_STOP_LOSS = 0.02


@dataclass(frozen=True)
class CompletedOutcome:
  entry_id: str
  stock_code: str
  stock_name: str
  entry_date: date
  entry_price: float
  entry_cost_rate: float
  exit_cost_rate: float
  horizon_days: int
  baseline_exit_date: date
  baseline_net_return: float


@dataclass(frozen=True)
class DailyBar:
  trade_date: date
  open: float
  high: float
  low: float
  close: float
  is_suspended: bool


@dataclass(frozen=True)
class StopComparison:
  entry_id: str
  stock_code: str
  stock_name: str
  entry_date: date
  horizon_days: int
  baseline_exit_date: date
  baseline_net_return: float
  stop_exit_date: date
  stop_exit_price: float | None
  stop_net_return: float
  return_delta: float
  holding_days: int
  exit_reason: str


def evaluate_stop(
  outcome: CompletedOutcome,
  calendar: list[date],
  bars: dict[date, DailyBar],
  stop_loss: float = _STOP_LOSS,
) -> StopComparison:
  entry_position = calendar.index(outcome.entry_date)
  stop_level = outcome.entry_price * (1 - stop_loss)
  d1_date = calendar[entry_position + 1]
  d1_bar = bars.get(d1_date)
  if d1_bar is not None and not d1_bar.is_suspended:
    if d1_bar.open <= stop_level:
      return _stopped(outcome, d1_date, d1_bar.open, 1, "d1_gap_stop")
    if d1_bar.low <= stop_level:
      return _stopped(outcome, d1_date, stop_level, 1, "d1_touch_stop")
  return StopComparison(
    entry_id=outcome.entry_id,
    stock_code=outcome.stock_code,
    stock_name=outcome.stock_name,
    entry_date=outcome.entry_date,
    horizon_days=outcome.horizon_days,
    baseline_exit_date=outcome.baseline_exit_date,
    baseline_net_return=outcome.baseline_net_return,
    stop_exit_date=outcome.baseline_exit_date,
    stop_exit_price=None,
    stop_net_return=outcome.baseline_net_return,
    return_delta=0.0,
    holding_days=outcome.horizon_days,
    exit_reason="fixed_horizon",
  )


def _stopped(
  outcome: CompletedOutcome,
  exit_date: date,
  exit_price: float,
  holding_days: int,
  exit_reason: str,
) -> StopComparison:
  net_return = (
    exit_price * (1 - outcome.exit_cost_rate)
    / (outcome.entry_price * (1 + outcome.entry_cost_rate))
    - 1
  )
  return StopComparison(
    entry_id=outcome.entry_id,
    stock_code=outcome.stock_code,
    stock_name=outcome.stock_name,
    entry_date=outcome.entry_date,
    horizon_days=outcome.horizon_days,
    baseline_exit_date=outcome.baseline_exit_date,
    baseline_net_return=outcome.baseline_net_return,
    stop_exit_date=exit_date,
    stop_exit_price=exit_price,
    stop_net_return=net_return,
    return_delta=net_return - outcome.baseline_net_return,
    holding_days=holding_days,
    exit_reason=exit_reason,
  )


def summarize(comparisons: list[StopComparison]) -> list[dict[str, float | int]]:
  frame = pd.DataFrame([asdict(item) for item in comparisons])
  summaries: list[dict[str, float | int]] = []
  for horizon, group in frame.groupby("horizon_days", sort=True):
    stopped = group["exit_reason"] != "fixed_horizon"
    tail_count = max(1, math.ceil(len(group) * 0.10))
    summaries.append({
      "horizon_days": int(horizon),
      "sample_count": len(group),
      "stop_count": int(stopped.sum()),
      "stop_rate": float(stopped.mean()),
      "improved_count": int((group["return_delta"] > 0).sum()),
      "hurt_count": int((group["return_delta"] < 0).sum()),
      "unchanged_count": int((group["return_delta"] == 0).sum()),
      "baseline_mean_net_return": float(group["baseline_net_return"].mean()),
      "stop_mean_net_return": float(group["stop_net_return"].mean()),
      "mean_return_delta": float(group["return_delta"].mean()),
      "baseline_median_net_return": float(group["baseline_net_return"].median()),
      "stop_median_net_return": float(group["stop_net_return"].median()),
      "baseline_win_rate": float((group["baseline_net_return"] > 0).mean()),
      "stop_win_rate": float((group["stop_net_return"] > 0).mean()),
      "baseline_worst_return": float(group["baseline_net_return"].min()),
      "stop_worst_return": float(group["stop_net_return"].min()),
      "baseline_worst_decile_mean": float(
        group.nsmallest(tail_count, "baseline_net_return")["baseline_net_return"].mean()
      ),
      "stop_worst_decile_mean": float(
        group.nsmallest(tail_count, "stop_net_return")["stop_net_return"].mean()
      ),
      "average_holding_days": float(group["holding_days"].mean()),
    })
  return summaries


def _load_outcomes(connection: Connection[Any]) -> list[CompletedOutcome]:
  frame = pd.read_sql_query(_OUTCOME_SQL, connection, params=(_STRATEGY_VERSION,))
  return [
    CompletedOutcome(
      entry_id=str(row.entry_id),
      stock_code=str(row.stock_code),
      stock_name=str(row.stock_name),
      entry_date=row.entry_date,
      entry_price=float(row.entry_price),
      entry_cost_rate=float(row.entry_cost_rate),
      exit_cost_rate=float(row.exit_cost_rate),
      horizon_days=int(row.horizon_days),
      baseline_exit_date=row.baseline_exit_date,
      baseline_net_return=float(row.baseline_net_return),
    )
    for row in frame.itertuples(index=False)
  ]


def _load_calendar(
  connection: Connection[Any], start_date: date, end_date: date,
) -> list[date]:
  frame = pd.read_sql_query(
    """SELECT trade_date FROM market.raw_daily_index
    WHERE index_code='000300.SH' AND trade_date BETWEEN %s AND %s
    ORDER BY trade_date""",
    connection,
    params=(start_date, end_date),
  )
  return list(pd.to_datetime(frame["trade_date"]).dt.date)


def _load_bars(
  connection: Connection[Any],
  codes: list[str],
  start_date: date,
  end_date: date,
) -> dict[str, dict[date, DailyBar]]:
  frame = pd.read_sql_query(
    _BAR_SQL,
    connection,
    params=(codes, start_date, end_date),
  )
  result: dict[str, dict[date, DailyBar]] = {}
  for row in frame.itertuples(index=False):
    bar = DailyBar(
      trade_date=row.trade_date,
      open=float(row.open),
      high=float(row.high),
      low=float(row.low),
      close=float(row.close),
      is_suspended=bool(row.is_suspended),
    )
    result.setdefault(str(row.stock_code), {})[bar.trade_date] = bar
  return result


def run_database_backtest(connection: Connection[Any]) -> dict[str, object]:
  outcomes = _load_outcomes(connection)
  if not outcomes:
    raise RuntimeError("没有可用于2%止损回测的已结算 v1.13 突破入场")
  start_date = min(item.entry_date for item in outcomes)
  end_date = max(item.baseline_exit_date for item in outcomes)
  codes = sorted({item.stock_code for item in outcomes})
  calendar = _load_calendar(connection, start_date, end_date)
  bars_by_code = _load_bars(connection, codes, start_date, end_date)
  comparisons = [
    evaluate_stop(item, calendar, bars_by_code.get(item.stock_code, {}))
    for item in outcomes
  ]
  return {
    "strategy_version": _STRATEGY_VERSION,
    "stop_loss": _STOP_LOSS,
    "stop_window": "D1_only",
    "entry_basis": "breakout_same_close",
    "sample_entry_count": len({item.entry_id for item in outcomes}),
    "sample_start": str(start_date),
    "sample_end": str(end_date),
    "summary": summarize(comparisons),
    "trades": [_serialize(item) for item in comparisons],
    "limitations": [
      "止损只检查突破入场后的首个交易日，D2及以后不再执行2%止损。",
      "日线无法还原D1盘中成交顺序；触及止损价时假设可按止损价成交。",
      "D1跳空低于止损价按开盘价成交，未模拟跌停封单导致的无法卖出。",
      "样本仅包含当前 v1.13 已结算突破入场，不用于自动修改正式策略。",
    ],
  }


def _serialize(item: StopComparison) -> dict[str, object]:
  value = asdict(item)
  for key in ("entry_date", "baseline_exit_date", "stop_exit_date"):
    value[key] = str(value[key])
  return value


def main() -> None:
  connection = _connect()
  try:
    print(json.dumps(run_database_backtest(connection), ensure_ascii=False, indent=2))
  finally:
    connection.close()


_OUTCOME_SQL = """SELECT entry.entry_id,entry.stock_code,stock.stock_name,
  entry.entry_date,entry.entry_price,entry.entry_cost_rate,entry.exit_cost_rate,
  outcome.horizon_days,outcome.exit_date AS baseline_exit_date,
  outcome.net_return AS baseline_net_return
FROM model.stock_selection_simulated_entry AS entry
JOIN model.stock_selection_simulated_outcome AS outcome ON outcome.entry_id=entry.entry_id
JOIN market.dim_stock AS stock ON stock.stock_code=entry.stock_code
WHERE entry.entry_rule='breakout_same_close'
  AND entry.entry_price_basis='same_close'
  AND entry.status='entered'
  AND entry.strategy_valid
  AND entry.strategy_validated_version=%s
  AND outcome.status='completed'
  AND outcome.horizon_days IN (3,5,10,20)
ORDER BY entry.entry_date,entry.stock_code,outcome.horizon_days"""


_BAR_SQL = """SELECT stock_code,trade_date,open,high,low,close,
  COALESCE(is_suspended,false) AS is_suspended
FROM market.raw_daily_price
WHERE stock_code=ANY(%s) AND trade_date BETWEEN %s AND %s
ORDER BY stock_code,trade_date"""


if __name__ == "__main__":
  main()
