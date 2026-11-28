"""Synchronize point-in-time QMT financial statements into the A-share warehouse."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any


_TABLES = ("Balance", "Income", "CashFlow")


@dataclass(frozen=True)
class SyncResult:
  stock_code: str
  records: tuple[tuple[Any, ...], ...]
  status: str
  attempts: int
  failure_reason: str | None = None


def _parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser()
  parser.add_argument("--qmt-host", default="127.0.0.1")
  parser.add_argument("--qmt-port", type=int, default=58611)
  parser.add_argument("--backend-container", default="xlquant_pro-backend-1")
  parser.add_argument("--start-date", type=date.fromisoformat, default=date(2019, 1, 1))
  parser.add_argument("--end-date", type=date.fromisoformat, default=date.today())
  parser.add_argument("--batch-size", type=int, default=50)
  parser.add_argument("--limit", type=int)
  parser.add_argument("--max-attempts", type=int, default=3)
  parser.add_argument("--retry-seconds", type=float, default=2.0)
  return parser.parse_args()


def _docker_python(container: str, code: str, payload: Any) -> str:
  completed = subprocess.run(
    ["docker", "exec", "-i", container, "/app/.venv/bin/python", "-c", code],
    input=json.dumps(payload, ensure_ascii=False),
    text=True,
    capture_output=True,
    check=False,
  )
  if completed.returncode != 0:
    raise RuntimeError(completed.stderr.strip() or completed.stdout.strip())
  return completed.stdout.strip()


def _load_targets(args: argparse.Namespace) -> list[str]:
  code = r'''
import json, os, sys, psycopg
request = json.load(sys.stdin)
with psycopg.connect(host=os.environ["ASHARE_DB_HOST"], port=os.environ["ASHARE_DB_PORT"],
  dbname=os.environ["ASHARE_DB_NAME"], user=os.environ["ASHARE_DB_USER"],
  password=os.environ["ASHARE_DB_PASSWORD"]) as connection:
  with connection.cursor() as cursor:
    cursor.execute("""
      SELECT stock_code FROM market.dim_stock
      WHERE stock_code NOT LIKE '200%%.SZ' AND stock_code NOT LIKE '900%%.SH'
      ORDER BY stock_code
    """)
    rows = [row[0] for row in cursor.fetchall()]
print(json.dumps(rows[:request["limit"]] if request["limit"] else rows))
'''
  return json.loads(_docker_python(args.backend_container, code, {"limit": args.limit}))


def _iso_date(value: Any) -> str:
  text = str(value).strip().replace("-", "")
  if text.endswith(".0"):
    text = text[:-2]
  return datetime.strptime(text, "%Y%m%d").date().isoformat()


def _number(value: Any) -> float | None:
  if value is None:
    return None
  try:
    result = float(value)
  except (TypeError, ValueError):
    return None
  return None if math.isnan(result) or math.isinf(result) else result


def _first_number(*values: Any) -> float | None:
  for value in values:
    result = _number(value)
    if result is not None:
      return result
  return None


def _latest_rows(frame: Any) -> dict[str, dict[str, Any]]:
  if frame is None or frame.empty:
    return {}
  result: dict[str, dict[str, Any]] = {}
  for row in frame.to_dict("records"):
    try:
      report_date = _iso_date(row.get("m_timetag"))
      announcement_date = _iso_date(row.get("m_anntime"))
    except (TypeError, ValueError):
      continue
    previous = result.get(report_date)
    if previous is None or announcement_date >= previous["announcement_date"]:
      result[report_date] = {**row, "announcement_date": announcement_date}
  return result


def _records(stock_code: str, tables: dict[str, Any]) -> tuple[tuple[Any, ...], ...]:
  balance = _latest_rows(tables.get("Balance"))
  income = _latest_rows(tables.get("Income"))
  cash_flow = _latest_rows(tables.get("CashFlow"))
  report_dates = sorted(set(balance) | set(income) | set(cash_flow))
  records: list[tuple[Any, ...]] = []
  for report_date in report_dates:
    rows = [rows[report_date] for rows in (balance, income, cash_flow) if report_date in rows]
    announcement_date = max(row["announcement_date"] for row in rows)
    balance_row = balance.get(report_date, {})
    income_row = income.get(report_date, {})
    cash_row = cash_flow.get(report_date, {})
    records.append((
      stock_code,
      report_date,
      announcement_date,
      _first_number(income_row.get("revenue_inc"), income_row.get("revenue")),
      _first_number(income_row.get("net_profit_excl_min_int_inc"), income_row.get("net_profit_incl_min_int_inc")),
      _first_number(cash_row.get("net_cash_flows_oper_act"), cash_row.get("im_net_cash_flows_oper_act")),
      _number(balance_row.get("tot_assets")),
      _number(balance_row.get("tot_liab")),
      _first_number(balance_row.get("total_equity"), balance_row.get("tot_shrhldr_eqy_excl_min_int")),
    ))
  return tuple(records)


def _download(xtdata: Any, stocks: list[str], args: argparse.Namespace) -> tuple[int, str | None]:
  error: Exception | None = None
  for attempt in range(1, args.max_attempts + 1):
    try:
      xtdata.download_financial_data2(
        stocks,
        list(_TABLES),
        args.start_date.strftime("%Y%m%d"),
        args.end_date.strftime("%Y%m%d"),
      )
      return attempt, None
    except Exception as current_error:
      error = current_error
      if attempt < args.max_attempts:
        time.sleep(args.retry_seconds)
  return args.max_attempts, f"{type(error).__name__}: {error}" if error else "unknown QMT error"


def _read(xtdata: Any, stocks: list[str], args: argparse.Namespace) -> dict[str, Any]:
  return xtdata.get_financial_data(
    stocks,
    list(_TABLES),
    args.start_date.strftime("%Y%m%d"),
    args.end_date.strftime("%Y%m%d"),
    "announce_time",
  )


def _sync_batch(xtdata: Any, stocks: list[str], args: argparse.Namespace) -> list[SyncResult]:
  attempts, error = _download(xtdata, stocks, args)
  if error and len(stocks) > 1:
    return [result for stock in stocks for result in _sync_batch(xtdata, [stock], args)]
  data = _read(xtdata, stocks, args) if error is None else {}
  results: list[SyncResult] = []
  for stock_code in stocks:
    records = _records(stock_code, data.get(stock_code, {}))
    status = "completed" if records else "failed"
    reason = error or (None if records else "QMT returned no financial records")
    results.append(SyncResult(stock_code, records, status, attempts, reason))
  return results


def _persist(container: str, results: list[SyncResult], args: argparse.Namespace) -> dict[str, Any]:
  code = r'''
import json, os, sys, psycopg
payload = json.load(sys.stdin)
with psycopg.connect(host=os.environ["ASHARE_DB_HOST"], port=os.environ["ASHARE_DB_PORT"],
  dbname=os.environ["ASHARE_DB_NAME"], user=os.environ["ASHARE_DB_USER"],
  password=os.environ["ASHARE_DB_PASSWORD"]) as connection:
  with connection.cursor() as cursor:
    completed = [row[0] for row in payload["statuses"] if row[3] == "completed"]
    if completed:
      cursor.execute("DELETE FROM market.stock_financial_report WHERE data_source='qmt' AND stock_code=ANY(%s)", (completed,))
    if payload["records"]:
      cursor.executemany("""
        INSERT INTO market.stock_financial_report (
          stock_code,report_date,announcement_date,revenue,net_profit_parent,
          operating_cash_flow,total_assets,total_liabilities,total_equity,data_source
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'qmt')
        ON CONFLICT (stock_code,report_date,data_source) DO UPDATE SET
          announcement_date=EXCLUDED.announcement_date,revenue=EXCLUDED.revenue,
          net_profit_parent=EXCLUDED.net_profit_parent,operating_cash_flow=EXCLUDED.operating_cash_flow,
          total_assets=EXCLUDED.total_assets,total_liabilities=EXCLUDED.total_liabilities,
          total_equity=EXCLUDED.total_equity,synced_at=CURRENT_TIMESTAMP
      """, payload["records"])
    cursor.executemany("""
      INSERT INTO market.stock_financial_sync_status (
        stock_code,requested_start,requested_end,status,record_count,attempt_count,failure_reason
      ) VALUES (%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT (stock_code) DO UPDATE SET requested_start=EXCLUDED.requested_start,
        requested_end=EXCLUDED.requested_end,status=EXCLUDED.status,
        record_count=EXCLUDED.record_count,attempt_count=EXCLUDED.attempt_count,
        failure_reason=EXCLUDED.failure_reason,synced_at=CURRENT_TIMESTAMP
    """, payload["statuses"])
print(json.dumps({"records": len(payload["records"]), "stocks": len(payload["statuses"])}))
'''
  records = [record for result in results for record in result.records]
  statuses = [(
    result.stock_code,
    args.start_date.isoformat(),
    args.end_date.isoformat(),
    result.status,
    len(result.records),
    result.attempts,
    result.failure_reason,
  ) for result in results]
  return json.loads(_docker_python(container, code, {"records": records, "statuses": statuses}))


def main() -> None:
  args = _parse_args()
  from xtquant import xtdata

  if not xtdata.connect(args.qmt_host, args.qmt_port, False):
    raise RuntimeError(f"QMT is unavailable at {args.qmt_host}:{args.qmt_port}")
  stocks = _load_targets(args)
  completed = failed = records = 0
  for offset in range(0, len(stocks), args.batch_size):
    batch = stocks[offset:offset + args.batch_size]
    results = _sync_batch(xtdata, batch, args)
    persisted = _persist(args.backend_container, results, args)
    completed += sum(result.status == "completed" for result in results)
    failed += sum(result.status == "failed" for result in results)
    records += persisted["records"]
    print(json.dumps({
      "processed": min(offset + len(batch), len(stocks)),
      "total": len(stocks),
      "completed": completed,
      "failed": failed,
      "records": records,
    }, ensure_ascii=False))


if __name__ == "__main__":
  main()
