"""Synchronize QMT corporate actions and daily time-point adjustment factors."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime
from typing import Any


_LOAD_SYMBOLS_CODE = '''
import json
import os

import psycopg

with psycopg.connect(
    host=os.environ["ASHARE_DB_HOST"],
    port=os.environ["ASHARE_DB_PORT"],
    dbname=os.environ["ASHARE_DB_NAME"],
    user=os.environ["ASHARE_DB_USER"],
    password=os.environ["ASHARE_DB_PASSWORD"],
) as connection:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT stock.stock_code, MIN(price.trade_date) AS first_trade_date
            FROM market.dim_stock AS stock
            JOIN market.raw_daily_price AS price ON price.stock_code = stock.stock_code
            WHERE stock.is_active
               OR EXISTS (
                 SELECT 1 FROM market.stock_lifecycle_period AS lifecycle
                 WHERE lifecycle.stock_code=stock.stock_code
                   AND lifecycle.data_source LIKE 'akshare_%'
               )
            GROUP BY stock.stock_code
            ORDER BY stock.stock_code
            """
        )
        print(json.dumps({
            row[0]: row[1].strftime("%Y%m%d")
            for row in cursor.fetchall()
        }))
'''
_PERSIST_FACTORS_CODE = '''
import json
import os
import sys
from datetime import date

import psycopg

payload = json.load(sys.stdin)
actions = payload["actions"]
run_date = date.fromisoformat(payload["run_date"])
with psycopg.connect(
    host=os.environ["ASHARE_DB_HOST"],
    port=os.environ["ASHARE_DB_PORT"],
    dbname=os.environ["ASHARE_DB_NAME"],
    user=os.environ["ASHARE_DB_USER"],
    password=os.environ["ASHARE_DB_PASSWORD"],
) as connection:
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM market.stock_adjustment_factor_daily WHERE data_source = 'qmt'")
        cursor.execute("DELETE FROM market.stock_corporate_action WHERE data_source = 'qmt'")
        cursor.executemany(
            """
            INSERT INTO market.stock_corporate_action (
              stock_code, ex_date, interest, stock_bonus, stock_gift,
              allot_num, allot_price, gugai, dr, data_source
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'qmt')
            """,
            actions,
        )
        cursor.execute(
            """
            WITH event_factor AS (
              SELECT stock_code, ex_date, EXP(SUM(LN(dr))) AS day_dr
              FROM market.stock_corporate_action
              WHERE data_source = 'qmt'
              GROUP BY stock_code, ex_date
            ), daily AS (
              SELECT
                price.stock_code,
                price.trade_date,
                COALESCE(
                  EXP(SUM(LN(event_factor.day_dr)) OVER (
                    PARTITION BY price.stock_code
                    ORDER BY price.trade_date
                    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                  )),
                  1
                ) AS cumulative_dr
              FROM market.raw_daily_price AS price
              LEFT JOIN event_factor
                ON event_factor.stock_code = price.stock_code
               AND event_factor.ex_date = price.trade_date
            )
            INSERT INTO market.stock_adjustment_factor_daily (
              stock_code, trade_date, cumulative_dr, data_source
            )
            SELECT stock_code, trade_date, cumulative_dr, 'qmt'
            FROM daily
            """
        )
        factor_rows = cursor.rowcount
        detail = json.dumps(
            {**payload["detail"], "factor_rows": factor_rows},
            ensure_ascii=False,
            sort_keys=True,
        )
        cursor.execute(
            """
            INSERT INTO app.data_quality_log (run_date, check_name, status, detail)
            VALUES (%s, 'qmt_adjustment_factor_sync', 'pass', %s)
            """,
            (run_date, detail),
        )
print(json.dumps({"action_count": len(actions), "factor_rows": factor_rows}))
'''


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--backend-container", default="xlquant_pro-backend-1")
  parser.add_argument("--qmt-host", default="127.0.0.1")
  parser.add_argument("--qmt-port", type=int, default=58611)
  parser.add_argument("--start-date", default="19900101")
  return parser.parse_args(argv)


def _docker_python(container: str, code: str, payload: dict[str, Any] | None = None) -> str:
  command = ["docker", "exec", "-i", container, "/app/.venv/bin/python", "-c", code]
  completed = subprocess.run(
    command,
    input=json.dumps(payload, ensure_ascii=False) if payload is not None else None,
    text=True,
    capture_output=True,
    check=False,
  )
  if completed.returncode != 0:
    detail = completed.stderr.strip() or completed.stdout.strip()
    raise RuntimeError(f"Warehouse operation failed: {detail}")
  return completed.stdout.strip()


def _active_symbols(container: str) -> dict[str, str]:
  return dict(json.loads(_docker_python(container, _LOAD_SYMBOLS_CODE)))


def _number(value: Any) -> float | None:
  return float(value) if value is not None else None


def _date(value: Any) -> str:
  return datetime.strptime(str(value)[:8], "%Y%m%d").date().isoformat()


def _actions(symbol: str, frame: Any) -> list[tuple[Any, ...]]:
  rows: list[tuple[Any, ...]] = []
  for ex_date, value in frame.to_dict(orient="index").items():
    dr = _number(value.get("dr"))
    if dr is None or dr <= 0:
      raise ValueError(f"QMT returned an invalid dr for {symbol} on {ex_date}")
    rows.append((
      symbol,
      _date(ex_date),
      _number(value.get("interest")),
      _number(value.get("stockBonus")),
      _number(value.get("stockGift")),
      _number(value.get("allotNum")),
      _number(value.get("allotPrice")),
      _number(value.get("gugai")),
      dr,
    ))
  return rows


def _qmt_actions(symbols: dict[str, str], host: str, port: int, start_date: str) -> list[tuple[Any, ...]]:
  from xtquant import xtdata

  xtdata.connect(host, port, False)
  actions: list[tuple[Any, ...]] = []
  failures: list[str] = []
  for symbol, first_trade_date in symbols.items():
    try:
      actions.extend(_actions(symbol, xtdata.get_divid_factors(symbol, max(start_date, first_trade_date))))
    except Exception as error:
      failures.append(f"{symbol}: {type(error).__name__}: {error}")
  if failures:
    raise RuntimeError(f"QMT corporate-action query failed for {len(failures)} symbols: {failures[:10]}")
  return actions


def main(argv: Sequence[str] | None = None) -> int:
  args = _parse_args(list(argv) if argv is not None else sys.argv[1:])
  symbols = _active_symbols(args.backend_container)
  actions = _qmt_actions(symbols, args.qmt_host, args.qmt_port, args.start_date)
  detail = {
    "data_source": "qmt",
    "queried_symbols": len(symbols),
    "action_count": len(actions),
    "start_date": args.start_date,
  }
  result = _docker_python(
    args.backend_container,
    _PERSIST_FACTORS_CODE,
    {"actions": actions, "run_date": datetime.now().date().isoformat(), "detail": detail},
  )
  print(json.dumps({**detail, **json.loads(result)}, ensure_ascii=False))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
