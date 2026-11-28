"""Synchronize point-in-time QMT share-capital history into the A-share warehouse."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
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
              GROUP BY instrument.stock_code
            )
            SELECT period.stock_code,period.listing_date,period.delist_date,
              status.requested_start,status.requested_end,status.status
            FROM periods AS period
            LEFT JOIN market.stock_capital_sync_status AS status
              ON status.stock_code=period.stock_code
            WHERE period.listing_date<=%(end_date)s
              AND (period.delist_date IS NULL OR period.delist_date>=%(start_date)s)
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
        completed = [row for row in payload["statuses"] if row[3] == "completed"]
        if completed:
            cursor.executemany(
                """
                DELETE FROM market.stock_capital_period
                WHERE stock_code=%s AND data_source='qmt'
                """,
                [(row[0],) for row in completed],
            )
        if payload["records"]:
            cursor.executemany(
                """
                INSERT INTO market.stock_capital_period (
                  stock_code,effective_date,announcement_date,total_capital,
                  circulating_capital,free_float_capital,
                  restricted_circulating_capital,data_source
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,'qmt')
                ON CONFLICT (
                  stock_code,effective_date,announcement_date,data_source
                ) DO UPDATE SET
                  total_capital=EXCLUDED.total_capital,
                  circulating_capital=EXCLUDED.circulating_capital,
                  free_float_capital=EXCLUDED.free_float_capital,
                  restricted_circulating_capital=
                    EXCLUDED.restricted_circulating_capital,
                  synced_at=CURRENT_TIMESTAMP
                """,
                payload["records"],
            )
        cursor.executemany(
            """
            INSERT INTO market.stock_capital_sync_status (
              stock_code,requested_start,requested_end,status,record_count,
              attempt_count,failure_reason
            ) VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (stock_code) DO UPDATE SET
              requested_start=EXCLUDED.requested_start,
              requested_end=EXCLUDED.requested_end,
              status=EXCLUDED.status,
              record_count=EXCLUDED.record_count,
              attempt_count=EXCLUDED.attempt_count,
              failure_reason=EXCLUDED.failure_reason,
              synced_at=CURRENT_TIMESTAMP
            """,
            payload["statuses"],
        )
print(json.dumps({"persisted_records": len(payload["records"])}))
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
            VALUES (%s,'qmt_stock_capital_sync',%s,%s)
            """,
            (
              date.fromisoformat(detail["run_date"]),
              "pass" if detail["failed_symbols"] == 0 else "fail",
              json.dumps(detail, ensure_ascii=False, sort_keys=True),
            ),
        )
'''


@dataclass(frozen=True)
class CapitalTarget:
  stock_code: str
  start_date: date
  end_date: date


@dataclass(frozen=True)
class SyncResult:
  target: CapitalTarget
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
  parser.add_argument(
    "--history-start-date", type=date.fromisoformat, default=date(1990, 1, 1)
  )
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


def _load_targets(args: argparse.Namespace) -> tuple[list[CapitalTarget], int]:
  rows = json.loads(_docker_python(
    args.backend_container,
    _LOAD_TARGETS_CODE,
    {"start_date": args.start_date, "end_date": args.end_date},
  ))
  targets: list[CapitalTarget] = []
  skipped = 0
  for code, listing, delist, synced_start, synced_end, status in rows:
    start = args.history_start_date
    end = min(args.end_date, date.fromisoformat(delist) if delist else args.end_date)
    complete = (
      status == "completed" and synced_start and synced_end
      and date.fromisoformat(synced_start) <= start
      and date.fromisoformat(synced_end) >= end
    )
    if complete and not args.refresh:
      skipped += 1
    else:
      targets.append(CapitalTarget(str(code), start, end))
  return targets[:args.limit] if args.limit else targets, skipped


def _as_iso_date(value: Any) -> str:
  text = str(value).strip().replace("-", "")
  if text.endswith(".0"):
    text = text[:-2]
  return datetime.strptime(text, "%Y%m%d").date().isoformat()


def _number(value: Any) -> float | None:
  if value is None:
    return None
  number = float(value)
  return None if math.isnan(number) else number


def _records(stock_code: str, frame: Any, target: CapitalTarget) -> tuple[tuple[Any, ...], ...]:
  if frame is None or frame.empty:
    return ()
  records: list[tuple[Any, ...]] = []
  for row in frame.to_dict("records"):
    announcement = _as_iso_date(row["m_anntime"])
    if not target.start_date <= date.fromisoformat(announcement) <= target.end_date:
      continue
    records.append((
      stock_code,
      _as_iso_date(row["m_timetag"]),
      announcement,
      _number(row["total_capital"]),
      _number(row["circulating_capital"]),
      _number(row["free_float_capital"]),
      _number(row.get("restrict_circulating_capital")),
    ))
  return tuple(records)


def _download(
  xtdata: Any,
  targets: list[CapitalTarget],
  max_attempts: int,
  retry_seconds: float,
) -> tuple[bool, int, str | None]:
  error: Exception | None = None
  for attempt in range(1, max_attempts + 1):
    try:
      xtdata.download_financial_data2(
        [target.stock_code for target in targets],
        ["Capital"],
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
  targets: list[CapitalTarget],
  status: str,
  attempts: int,
  failure_reason: str | None,
) -> list[SyncResult]:
  data = xtdata.get_financial_data(
    [target.stock_code for target in targets],
    ["Capital"],
    min(target.start_date for target in targets).strftime("%Y%m%d"),
    max(target.end_date for target in targets).strftime("%Y%m%d"),
    "announce_time",
  )
  results: list[SyncResult] = []
  for target in targets:
    frame = data.get(target.stock_code, {}).get("Capital")
    records = _records(target.stock_code, frame, target)
    reason = failure_reason
    current_status = status
    if current_status == "completed" and not records:
      current_status = "failed"
      reason = "QMT returned no capital records for requested interval"
    results.append(SyncResult(target, current_status, records, attempts, reason))
  return results


def _sync_batch(xtdata: Any, targets: list[CapitalTarget], args: argparse.Namespace) -> list[SyncResult]:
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
  statuses = [(
    result.target.stock_code,
    result.target.start_date,
    result.target.end_date,
    result.status,
    len(result.records),
    result.attempts,
    result.failure_reason,
  ) for result in results]
  response = json.loads(_docker_python(
    container, _PERSIST_BATCH_CODE, {"records": records, "statuses": statuses}
  ))
  return int(response["persisted_records"])


def _batches(targets: list[CapitalTarget], size: int) -> list[list[CapitalTarget]]:
  grouped: dict[date, list[CapitalTarget]] = defaultdict(list)
  for target in targets:
    grouped[target.end_date].append(target)
  return [
    group[index:index + size]
    for _, group in sorted(grouped.items())
    for index in range(0, len(group), size)
  ]


def main(argv: Sequence[str] | None = None) -> int:
  args = _parse_args(list(argv) if argv is not None else sys.argv[1:])
  if (
    args.history_start_date > args.start_date
    or args.start_date > args.end_date
    or args.batch_size < 1
    or args.max_attempts < 1
  ):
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
    "history_start_date": args.history_start_date.isoformat(),
    "end_date": args.end_date.isoformat(),
    "target_symbols": len(targets),
    "skipped_symbols": skipped,
    "completed_symbols": totals["completed"],
    "failed_symbols": totals["failed"],
    "persisted_records": totals["records"],
    "data_source": "qmt",
  }
  _docker_python(args.backend_container, _PERSIST_AUDIT_CODE, detail)
  print(json.dumps(detail, ensure_ascii=False), flush=True)
  return 0 if totals["failed"] == 0 else 1


if __name__ == "__main__":
  raise SystemExit(main())
