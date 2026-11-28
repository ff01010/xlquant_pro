"""Synchronize raw QMT daily history for the point-in-time A-share universe."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any


_LOAD_TARGETS_CODE = r'''
import json
import os
import sys

import psycopg

request = json.load(sys.stdin)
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
            WITH periods AS (
              SELECT instrument.stock_code,
                MIN(instrument.listing_date) AS listing_date,
                CASE WHEN BOOL_OR(instrument.delist_date IS NULL) THEN NULL
                  ELSE MAX(instrument.delist_date) END AS delist_date
              FROM market.stock_instrument_period AS instrument
              WHERE instrument.stock_code LIKE '%%.BJ'
                OR instrument.stock_code !~ '^(200|900)'
              GROUP BY instrument.stock_code
            )
            SELECT period.stock_code,period.listing_date,period.delist_date,
              status.requested_start,status.requested_end,status.status
            FROM periods AS period
            LEFT JOIN market.stock_daily_history_sync_status AS status
              ON status.stock_code=period.stock_code
            WHERE period.listing_date<=%(end_date)s
              AND (period.delist_date IS NULL OR period.delist_date>%(start_date)s)
            ORDER BY period.stock_code
            """,
            request,
        )
        print(json.dumps(cursor.fetchall(), default=str))
'''

_PERSIST_BATCH_CODE = r'''
import json
import os
import sys

import psycopg

payload = json.load(sys.stdin)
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
            CREATE TEMP TABLE qmt_daily_stage (
              stock_code TEXT,trade_date DATE,open NUMERIC,high NUMERIC,
              low NUMERIC,close NUMERIC,pre_close NUMERIC,
              change_amount NUMERIC,pct_chg NUMERIC,volume NUMERIC,
              amount NUMERIC,is_suspended BOOLEAN,data_source TEXT
            ) ON COMMIT DROP
            """
        )
        if payload["rows"]:
            with cursor.copy(
                "COPY qmt_daily_stage FROM STDIN"
            ) as copy:
                for row in payload["rows"]:
                    copy.write_row(row)
            cursor.execute(
                """
                INSERT INTO market.raw_daily_price (
                  stock_code,trade_date,open,high,low,close,pre_close,
                  change_amount,pct_chg,volume,amount,is_suspended,data_source
                )
                SELECT stock_code,trade_date,open,high,low,close,pre_close,
                  change_amount,pct_chg,volume,amount,is_suspended,data_source
                FROM qmt_daily_stage
                ON CONFLICT (stock_code,trade_date) DO UPDATE SET
                  open=EXCLUDED.open,
                  high=EXCLUDED.high,
                  low=EXCLUDED.low,
                  close=EXCLUDED.close,
                  pre_close=EXCLUDED.pre_close,
                  change_amount=EXCLUDED.change_amount,
                  pct_chg=EXCLUDED.pct_chg,
                  volume=EXCLUDED.volume,
                  amount=EXCLUDED.amount,
                  is_suspended=EXCLUDED.is_suspended,
                  data_source=EXCLUDED.data_source,
                  updated_at=CURRENT_TIMESTAMP
                """
            )
        cursor.executemany(
            """
            INSERT INTO market.stock_daily_history_sync_status (
              stock_code,requested_start,requested_end,status,record_count,
              first_trade_date,last_trade_date,attempt_count,failure_reason
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (stock_code) DO UPDATE SET
              requested_start=EXCLUDED.requested_start,
              requested_end=EXCLUDED.requested_end,
              status=EXCLUDED.status,
              record_count=EXCLUDED.record_count,
              first_trade_date=EXCLUDED.first_trade_date,
              last_trade_date=EXCLUDED.last_trade_date,
              attempt_count=EXCLUDED.attempt_count,
              failure_reason=EXCLUDED.failure_reason,
              synced_at=CURRENT_TIMESTAMP
            """,
            payload["statuses"],
        )
print(json.dumps({"persisted_records": len(payload["rows"])}))
'''

_PERSIST_AUDIT_CODE = r'''
import json
import os
import sys
from datetime import date

import psycopg

detail = json.load(sys.stdin)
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
            INSERT INTO app.data_quality_log (run_date,check_name,status,detail)
            VALUES (%s,'qmt_stock_daily_history_sync',%s,%s)
            """,
            (
              date.fromisoformat(detail["run_date"]),
              "pass" if detail["failed_symbols"] == 0 else "fail",
              json.dumps(detail, ensure_ascii=False, sort_keys=True),
            ),
        )
'''


@dataclass(frozen=True)
class DailyTarget:
  stock_code: str
  start_date: date
  end_date: date


@dataclass(frozen=True)
class SyncResult:
  target: DailyTarget
  status: str
  records: tuple[tuple[Any, ...], ...]
  attempts: int
  failure_reason: str | None = None


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--backend-container", default="xlquant_pro-backend-1")
  parser.add_argument("--qmt-host", default="127.0.0.1")
  parser.add_argument("--qmt-port", type=int, default=58611)
  parser.add_argument("--start-date", type=date.fromisoformat, default=date(2020, 1, 1))
  parser.add_argument("--end-date", type=date.fromisoformat, default=date.today())
  parser.add_argument("--batch-size", type=int, default=20)
  parser.add_argument("--max-attempts", type=int, default=3)
  parser.add_argument("--retry-seconds", type=float, default=2.0)
  parser.add_argument("--limit", type=int)
  parser.add_argument("--refresh", action="store_true")
  return parser.parse_args(argv)


def _docker_python(container: str, code: str, payload: Any) -> str:
  completed = subprocess.run(
    ["docker", "exec", "-i", container, "/app/.venv/bin/python", "-c", code],
    input=json.dumps(payload, ensure_ascii=False, default=str),
    text=True,
    capture_output=True,
    check=False,
  )
  if completed.returncode != 0:
    detail = completed.stderr.strip() or completed.stdout.strip()
    raise RuntimeError(f"Warehouse operation failed: {detail}")
  return completed.stdout.strip()


def _load_targets(args: argparse.Namespace) -> tuple[list[DailyTarget], int]:
  rows = json.loads(_docker_python(
    args.backend_container,
    _LOAD_TARGETS_CODE,
    {"start_date": args.start_date, "end_date": args.end_date},
  ))
  targets: list[DailyTarget] = []
  skipped = 0
  for code, listing, delist, synced_start, synced_end, status in rows:
    start = max(args.start_date, date.fromisoformat(listing))
    last_listed = date.fromisoformat(delist) - timedelta(days=1) if delist else args.end_date
    end = min(args.end_date, last_listed)
    complete = (
      status == "completed" and synced_start and synced_end
      and date.fromisoformat(synced_start) <= start
      and date.fromisoformat(synced_end) >= end
    )
    if complete and not args.refresh:
      skipped += 1
    else:
      targets.append(DailyTarget(str(code), start, end))
  return targets[:args.limit] if args.limit else targets, skipped


def _as_date(value: Any) -> date:
  text = str(value).strip().replace("-", "")[:8]
  return datetime.strptime(text, "%Y%m%d").date()


def _number(value: Any) -> float:
  number = float(value)
  if not math.isfinite(number):
    raise ValueError(f"Non-finite QMT daily value: {value}")
  return number


def _records(
  stock_code: str,
  frame: Any,
  target: DailyTarget,
) -> tuple[tuple[Any, ...], ...]:
  if frame is None or frame.empty:
    return ()
  records: list[tuple[Any, ...]] = []
  for trade_day, item in frame.iterrows():
    trade_date = _as_date(trade_day)
    if not target.start_date <= trade_date <= target.end_date:
      continue
    open_price = _number(item["open"])
    high = _number(item["high"])
    low = _number(item["low"])
    close = _number(item["close"])
    pre_close = _number(item["preClose"])
    volume = _number(item["volume"]) * 100
    amount = _number(item["amount"])
    suspended = bool(int(item["suspendFlag"]))
    values = (open_price, high, low, close, pre_close, volume, amount)
    if any(value < 0 for value in values) or high < low:
      raise ValueError(f"Invalid QMT daily bar for {stock_code} on {trade_date}")
    if not suspended and min(open_price, high, low, close) <= 0:
      raise ValueError(f"Non-positive tradable bar for {stock_code} on {trade_date}")
    change = close - pre_close if pre_close > 0 else None
    pct_chg = change / pre_close * 100 if change is not None else None
    records.append((
      stock_code,
      trade_date.isoformat(),
      open_price,
      high,
      low,
      close,
      pre_close,
      change,
      pct_chg,
      volume,
      amount,
      suspended,
      "qmt_history",
    ))
  return tuple(records)


def _download(
  xtdata: Any,
  targets: list[DailyTarget],
  max_attempts: int,
  retry_seconds: float,
) -> tuple[bool, int, str | None]:
  error: Exception | None = None
  for attempt in range(1, max_attempts + 1):
    try:
      xtdata.download_history_data2(
        [target.stock_code for target in targets],
        "1d",
        min(target.start_date for target in targets).strftime("%Y%m%d"),
        max(target.end_date for target in targets).strftime("%Y%m%d"),
      )
      return True, attempt, None
    except Exception as current_error:
      error = current_error
      if attempt < max_attempts:
        time.sleep(retry_seconds)
  reason = f"{type(error).__name__}: {error}" if error else "unknown QMT error"
  return False, max_attempts, reason


def _read_results(
  xtdata: Any,
  targets: list[DailyTarget],
  status: str,
  attempts: int,
  failure_reason: str | None,
) -> list[SyncResult]:
  data = xtdata.get_market_data_ex(
    field_list=[
      "time", "open", "high", "low", "close", "preClose",
      "volume", "amount", "suspendFlag",
    ],
    stock_list=[target.stock_code for target in targets],
    period="1d",
    start_time=min(target.start_date for target in targets).strftime("%Y%m%d"),
    end_time=max(target.end_date for target in targets).strftime("%Y%m%d"),
    dividend_type="none",
    fill_data=False,
  )
  results: list[SyncResult] = []
  for target in targets:
    try:
      records = _records(target.stock_code, data.get(target.stock_code), target)
      current_status = status
      reason = failure_reason
      if current_status == "completed" and not records:
        current_status = "failed"
        reason = "QMT returned no daily bars for requested interval"
      results.append(SyncResult(target, current_status, records, attempts, reason))
    except (KeyError, TypeError, ValueError) as error:
      results.append(SyncResult(target, "failed", (), attempts, str(error)))
  return results


def _sync_batch(
  xtdata: Any,
  targets: list[DailyTarget],
  args: argparse.Namespace,
) -> list[SyncResult]:
  success, attempts, reason = _download(
    xtdata, targets, args.max_attempts, args.retry_seconds
  )
  if success or len(targets) == 1:
    return _read_results(
      xtdata, targets, "completed" if success else "failed", attempts, reason
    )
  results: list[SyncResult] = []
  for target in targets:
    success, attempts, reason = _download(
      xtdata, [target], args.max_attempts, args.retry_seconds
    )
    results.extend(_read_results(
      xtdata, [target], "completed" if success else "failed", attempts, reason
    ))
  return results


def _persist_batch(container: str, results: list[SyncResult]) -> int:
  records = [record for result in results for record in result.records]
  statuses = []
  for result in results:
    trade_dates = [record[1] for record in result.records]
    statuses.append((
      result.target.stock_code,
      result.target.start_date,
      result.target.end_date,
      result.status,
      len(result.records),
      min(trade_dates) if trade_dates else None,
      max(trade_dates) if trade_dates else None,
      result.attempts,
      result.failure_reason,
    ))
  response = json.loads(_docker_python(
    container, _PERSIST_BATCH_CODE, {"rows": records, "statuses": statuses}
  ))
  return int(response["persisted_records"])


def _batches(targets: list[DailyTarget], size: int) -> list[list[DailyTarget]]:
  return [targets[index:index + size] for index in range(0, len(targets), size)]


def main(argv: Sequence[str] | None = None) -> int:
  args = _parse_args(list(argv) if argv is not None else sys.argv[1:])
  if args.start_date > args.end_date or args.batch_size < 1 or args.max_attempts < 1:
    raise ValueError("Invalid date range, batch size, or maximum attempts")
  from xtquant import xtdata

  xtdata.enable_hello = False
  if not xtdata.connect(args.qmt_host, args.qmt_port, False):
    raise RuntimeError(f"QMT is unavailable at {args.qmt_host}:{args.qmt_port}")
  targets, skipped = _load_targets(args)
  totals = {"completed": 0, "failed": 0, "records": 0}
  batches = _batches(targets, args.batch_size)
  for index, batch in enumerate(batches, start=1):
    results = _sync_batch(xtdata, batch, args)
    totals["records"] += _persist_batch(args.backend_container, results)
    for result in results:
      totals[result.status] += 1
    print(json.dumps({
      "batch": index,
      "batch_count": len(batches),
      "completed_symbols": totals["completed"],
      "failed_symbols": totals["failed"],
      "persisted_records": totals["records"],
    }, ensure_ascii=False), flush=True)
  detail = {
    "run_date": date.today().isoformat(),
    "start_date": args.start_date.isoformat(),
    "end_date": args.end_date.isoformat(),
    "target_symbols": len(targets),
    "skipped_symbols": skipped,
    "completed_symbols": totals["completed"],
    "failed_symbols": totals["failed"],
    "persisted_records": totals["records"],
    "data_source": "qmt_history",
    "volume_unit": "shares",
  }
  _docker_python(args.backend_container, _PERSIST_AUDIT_CODE, detail)
  print(json.dumps(detail, ensure_ascii=False), flush=True)
  return 0 if totals["failed"] == 0 else 1


if __name__ == "__main__":
  raise SystemExit(main())
