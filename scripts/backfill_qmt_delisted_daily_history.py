"""Backfill raw daily bars for delisted A shares still inside local history range."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any


_LOAD_CODE = """
import json
import os
import psycopg

with psycopg.connect(host=os.environ['ASHARE_DB_HOST'], port=os.environ['ASHARE_DB_PORT'], dbname=os.environ['ASHARE_DB_NAME'], user=os.environ['ASHARE_DB_USER'], password=os.environ['ASHARE_DB_PASSWORD']) as connection:
  with connection.cursor() as cursor:
    cursor.execute('''
      WITH bounds AS (SELECT MIN(trade_date) AS first_date FROM market.raw_daily_price)
      SELECT lifecycle.stock_code, GREATEST(lifecycle.listing_date, bounds.first_date) AS start_date,
        lifecycle.delist_date - 1 AS end_date
      FROM market.stock_lifecycle_period lifecycle CROSS JOIN bounds
      LEFT JOIN market.raw_daily_price price ON price.stock_code=lifecycle.stock_code
      WHERE lifecycle.data_source LIKE 'akshare_%' AND lifecycle.lifecycle_status='delisted'
        AND lifecycle.delist_date > bounds.first_date
      GROUP BY lifecycle.stock_code,lifecycle.listing_date,lifecycle.delist_date,bounds.first_date
      HAVING COUNT(price.trade_date)=0
      ORDER BY lifecycle.delist_date,lifecycle.stock_code
    ''')
    print(json.dumps([(row[0], row[1].isoformat(), row[2].isoformat()) for row in cursor.fetchall()]))
"""
_PERSIST_CODE = """
import json
import os
import sys
from datetime import date
import psycopg

payload = json.load(sys.stdin)
with psycopg.connect(host=os.environ['ASHARE_DB_HOST'], port=os.environ['ASHARE_DB_PORT'], dbname=os.environ['ASHARE_DB_NAME'], user=os.environ['ASHARE_DB_USER'], password=os.environ['ASHARE_DB_PASSWORD']) as connection:
  with connection.cursor() as cursor:
    cursor.executemany('''
      INSERT INTO market.raw_daily_price
        (stock_code,trade_date,open,high,low,close,pre_close,change_amount,pct_chg,volume,amount,adj_factor,is_suspended,data_source)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,false,'qmt_delisted_history')
      ON CONFLICT (stock_code,trade_date) DO NOTHING
    ''', payload['rows'])
    inserted = cursor.rowcount
    cursor.execute("INSERT INTO app.data_quality_log (run_date,check_name,status,detail) VALUES (%s,'qmt_delisted_daily_backfill','pass',%s)", (date.fromisoformat(payload['run_date']), json.dumps({**payload['detail'], 'inserted_rows': inserted}, sort_keys=True)))
  connection.commit()
print(json.dumps({'inserted_rows': inserted}))
"""


def _args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--batch-size", type=int, default=10)
  parser.add_argument("--batch-index", type=int, default=0)
  parser.add_argument("--backend-container", default="xlquant_pro-backend-1")
  parser.add_argument("--qmt-host", default="127.0.0.1")
  parser.add_argument("--qmt-port", type=int, default=58611)
  return parser.parse_args(argv)


def _docker(container: str, code: str, payload: dict[str, Any] | None = None) -> str:
  result = subprocess.run(["docker", "exec", "-i", container, "/app/.venv/bin/python", "-c", code], input=json.dumps(payload) if payload else None, text=True, capture_output=True, check=False)
  if result.returncode:
    raise RuntimeError(result.stderr.strip() or result.stdout.strip())
  return result.stdout.strip()


def _rows(target: tuple[str, str, str], host: str, port: int) -> list[tuple[Any, ...]]:
  from xtquant import xtdata

  code, start, end = target
  xtdata.download_history_data(code, "1d", start.replace("-", ""), end.replace("-", ""))
  frame = xtdata.get_market_data_ex(
    field_list=["time", "open", "high", "low", "close", "volume", "amount"],
    stock_list=[code],
    period="1d",
    start_time=start.replace("-", ""),
    end_time=end.replace("-", ""),
    dividend_type="none",
    fill_data=False,
  ).get(code)
  if frame is None or frame.empty:
    raise RuntimeError(f"QMT returned no daily bars for {code}")
  rows: list[tuple[Any, ...]] = []
  previous: float | None = None
  for trade_date, item in frame.iterrows():
    values = [float(item[field]) for field in ("open", "high", "low", "close", "volume", "amount")]
    if not all(math.isfinite(value) and value >= 0 for value in values) or values[1] < values[2] or values[3] <= 0:
      raise RuntimeError(f"Invalid QMT OHLCV for {code} on {trade_date}")
    close = values[3]
    change = None if previous is None else close - previous
    pct = None if previous in (None, 0) else change / previous * 100
    rows.append((code, str(trade_date)[:8], *values[:4], previous, change, pct, values[4], values[5]))
    previous = close
  return rows


def main(argv: Sequence[str] | None = None) -> int:
  args = _args(list(argv) if argv is not None else sys.argv[1:])
  targets = list(json.loads(_docker(args.backend_container, _LOAD_CODE)))
  start = args.batch_index * args.batch_size
  batch = [tuple(item) for item in targets[start:start + args.batch_size]]
  if not batch:
    print(json.dumps({"status": "completed", "remaining_symbols": 0}))
    return 0
  from xtquant import xtdata

  xtdata.connect(args.qmt_host, args.qmt_port, False)
  rows = [row for target in batch for row in _rows(target, args.qmt_host, args.qmt_port)]
  result = _docker(args.backend_container, _PERSIST_CODE, {
    "rows": rows,
    "run_date": date.today().isoformat(),
    "detail": {"data_source": "qmt", "batch_index": args.batch_index, "symbol_count": len(batch), "symbols": [target[0] for target in batch], "row_count": len(rows)},
  })
  print(json.dumps({"batch_index": args.batch_index, "symbol_count": len(batch), "row_count": len(rows), **json.loads(result)}))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
