"""Synchronize QMT historical ST intervals into the A-share warehouse."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime
from typing import Any


_OPEN_ENDED_DATE = "20380119"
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
            SELECT stock.stock_code
            FROM market.dim_stock AS stock
            WHERE stock.is_active
               OR EXISTS (
                 SELECT 1 FROM market.stock_lifecycle_period AS lifecycle
                 JOIN market.raw_daily_price AS price ON price.stock_code=lifecycle.stock_code
                 WHERE lifecycle.stock_code=stock.stock_code
                   AND lifecycle.data_source LIKE 'akshare_%'
               )
            ORDER BY stock.stock_code
            """
        )
        print(json.dumps([row[0] for row in cursor.fetchall()]))
'''
_PERSIST_PERIODS_CODE = '''
import json
import os
import sys
from datetime import date

import psycopg

payload = json.load(sys.stdin)
periods = payload["periods"]
run_date = date.fromisoformat(payload["run_date"])
with psycopg.connect(
    host=os.environ["ASHARE_DB_HOST"],
    port=os.environ["ASHARE_DB_PORT"],
    dbname=os.environ["ASHARE_DB_NAME"],
    user=os.environ["ASHARE_DB_USER"],
    password=os.environ["ASHARE_DB_PASSWORD"],
) as connection:
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM market.stock_st_period WHERE data_source = 'qmt'")
        cursor.execute("DELETE FROM market.stock_st_daily WHERE data_source = 'qmt'")
        cursor.executemany(
            """
            INSERT INTO market.stock_st_period (
              stock_code, status, start_date, end_date, is_open_ended, data_source
            ) VALUES (%s, %s, %s, %s, %s, 'qmt')
            """,
            periods,
        )
        cursor.execute(
            """
            INSERT INTO market.stock_st_daily (stock_code, trade_date, statuses, data_source)
            SELECT
              period.stock_code,
              calendar.trade_date,
              array_agg(DISTINCT period.status ORDER BY period.status),
              'qmt'
            FROM market.stock_st_period AS period
            JOIN market.dim_trade_calendar AS calendar
              ON calendar.is_open
             AND calendar.trade_date >= period.start_date
             AND calendar.trade_date <= COALESCE(period.end_date, CURRENT_DATE)
            WHERE period.data_source = 'qmt'
            GROUP BY period.stock_code, calendar.trade_date
            """
        )
        daily_count = cursor.rowcount
        detail = json.dumps(
            {**payload["detail"], "daily_count": daily_count},
            ensure_ascii=False,
            sort_keys=True,
        )
        cursor.execute(
            """
            INSERT INTO app.data_quality_log (run_date, check_name, status, detail)
            VALUES (%s, 'qmt_st_history_sync', 'pass', %s)
            """,
            (run_date, detail),
        )
print(json.dumps({"period_count": len(periods), "daily_count": daily_count}))
'''


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--backend-container", default="xlquant_pro-backend-1")
  parser.add_argument("--qmt-host", default="127.0.0.1")
  parser.add_argument("--qmt-port", type=int, default=58611)
  parser.add_argument("--refresh", action="store_true")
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


def _active_symbols(container: str) -> list[str]:
  return list(json.loads(_docker_python(container, _LOAD_SYMBOLS_CODE)))


def _as_date(value: str) -> str:
  return datetime.strptime(value, "%Y%m%d").date().isoformat()


def _normalize_periods(stock_code: str, data: dict[str, Any]) -> list[tuple[str, str, str, str | None, bool]]:
  periods: list[tuple[str, str, str, str | None, bool]] = []
  for status, ranges in data.items():
    for start_date, end_date in ranges:
      start = _as_date(str(start_date))
      is_open_ended = str(end_date) == _OPEN_ENDED_DATE
      end = None if is_open_ended else _as_date(str(end_date))
      if end is not None and end < start:
        raise ValueError(f"Invalid QMT ST interval for {stock_code}: {start_date} to {end_date}")
      periods.append((stock_code, str(status), start, end, is_open_ended))
  return periods


def _qmt_periods(symbols: list[str], host: str, port: int, refresh: bool) -> list[tuple[str, str, str, str | None, bool]]:
  from xtquant import xtdata

  xtdata.connect(host, port, False)
  if refresh:
    xtdata.download_his_st_data()
  periods: list[tuple[str, str, str, str | None, bool]] = []
  failures: list[str] = []
  for symbol in symbols:
    try:
      periods.extend(_normalize_periods(symbol, xtdata.get_his_st_data(symbol)))
    except Exception as error:
      failures.append(f"{symbol}: {type(error).__name__}: {error}")
  if failures:
    raise RuntimeError(f"QMT ST query failed for {len(failures)} symbols: {failures[:10]}")
  return periods


def main(argv: Sequence[str] | None = None) -> int:
  args = _parse_args(list(argv) if argv is not None else sys.argv[1:])
  symbols = _active_symbols(args.backend_container)
  periods = _qmt_periods(symbols, args.qmt_host, args.qmt_port, args.refresh)
  detail = {
    "data_source": "qmt",
    "queried_symbols": len(symbols),
    "period_count": len(periods),
    "open_ended_count": sum(period[4] for period in periods),
    "qmt_cache_refreshed": args.refresh,
  }
  result = _docker_python(
    args.backend_container,
    _PERSIST_PERIODS_CODE,
    {"periods": periods, "run_date": datetime.now().date().isoformat(), "detail": detail},
  )
  print(json.dumps({**detail, **json.loads(result)}, ensure_ascii=False))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
