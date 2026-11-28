"""Build point-in-time Shenwan level-1 industry periods from local QMT snapshots."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime
from typing import Any


_LOAD_CONTEXT_CODE = '''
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
            SELECT to_char(trade_date, 'YYYYMMDD')
            FROM market.dim_trade_calendar
            WHERE is_open
              AND trade_date BETWEEN %s::date AND %s::date
            ORDER BY trade_date
            """,
            (payload["start_date"], payload["end_date"]),
        )
        trade_dates = [row[0] for row in cursor.fetchall()]
        cursor.execute("SELECT stock_code FROM market.dim_stock ORDER BY stock_code")
        symbols = [row[0] for row in cursor.fetchall()]
print(json.dumps({"trade_dates": trade_dates, "symbols": symbols}))
'''

_PERSIST_PERIODS_CODE = '''
import json
import os
import sys
from datetime import date

import psycopg

payload = json.load(sys.stdin)
periods = payload["periods"]
with psycopg.connect(
    host=os.environ["ASHARE_DB_HOST"],
    port=os.environ["ASHARE_DB_PORT"],
    dbname=os.environ["ASHARE_DB_NAME"],
    user=os.environ["ASHARE_DB_USER"],
    password=os.environ["ASHARE_DB_PASSWORD"],
) as connection:
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM market.stock_industry_period "
            "WHERE industry_standard='SW1' AND data_source='qmt_history'"
        )
        with cursor.copy(
            """
            COPY market.stock_industry_period (
              stock_code, industry_standard, industry_code, industry_name,
              effective_start, effective_end, data_source
            ) FROM STDIN
            """
        ) as copy:
            for period in periods:
                copy.write_row((*period, "qmt_history"))
        cursor.execute(
            """
            WITH eligible AS (
              SELECT price.stock_code, price.trade_date
              FROM market.raw_daily_price AS price
              JOIN market.stock_lifecycle_period AS lifecycle
                ON lifecycle.stock_code = price.stock_code
               AND price.trade_date >= lifecycle.listing_date
               AND (lifecycle.delist_date IS NULL OR price.trade_date < lifecycle.delist_date)
               AND (lifecycle.suspension_date IS NULL OR price.trade_date < lifecycle.suspension_date)
              WHERE price.trade_date BETWEEN %s::date AND %s::date
                AND price.stock_code NOT LIKE '200%%.SZ'
                AND price.stock_code NOT LIKE '900%%.SH'
            ), missing AS (
              SELECT eligible.stock_code
              FROM eligible
              LEFT JOIN market.stock_industry_period AS industry
                ON industry.stock_code = eligible.stock_code
               AND industry.industry_standard = 'SW1'
               AND industry.data_source = 'qmt_history'
               AND industry.effective_start <= eligible.trade_date
               AND (industry.effective_end IS NULL OR industry.effective_end > eligible.trade_date)
              WHERE industry.stock_code IS NULL
            )
            SELECT
              (SELECT COUNT(*) FROM eligible),
              COUNT(*),
              COALESCE(array_agg(DISTINCT stock_code ORDER BY stock_code) FILTER (WHERE stock_code IS NOT NULL), '{}')
            FROM missing
            """,
            (payload["start_date"], payload["end_date"]),
        )
        eligible_rows, missing_rows, missing_symbols = cursor.fetchone()
        if missing_rows and not payload["allow_gaps"]:
            raise RuntimeError(
                f"QMT industry history is incomplete: {missing_rows} missing rows, "
                f"sample={missing_symbols[:20]}"
            )
        detail = json.dumps(
            {
                **payload["detail"],
                "eligible_price_rows": eligible_rows,
                "missing_price_rows": missing_rows,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        cursor.execute(
            """
            INSERT INTO app.data_quality_log (run_date, check_name, status, detail)
            VALUES (%s, 'qmt_stock_industry_history_sync', %s, %s)
            """,
            (date.today(), 'pass' if not missing_rows else 'warning', detail),
        )
print(json.dumps({"eligible_price_rows": eligible_rows, "missing_price_rows": missing_rows}))
'''


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--backend-container", default="xlquant_pro-backend-1")
  parser.add_argument("--qmt-host", default="127.0.0.1")
  parser.add_argument("--qmt-port", type=int, default=58611)
  parser.add_argument("--start-date", default="20210802")
  parser.add_argument("--end-date", default=datetime.now().strftime("%Y%m%d"))
  parser.add_argument("--dry-run", action="store_true")
  parser.add_argument(
    "--allow-gaps",
    action="store_true",
    help="Persist available QMT periods but retain missing rows as a Stage B blocking audit.",
  )
  return parser.parse_args(argv)


def _docker_python(container: str, code: str, payload: dict[str, Any]) -> str:
  command = ["docker", "exec", "-i", container, "/app/.venv/bin/python", "-c", code]
  completed = subprocess.run(
    command,
    # Docker stdin is decoded as UTF-8 in Linux, while the Windows host pipe uses
    # the active code page. ASCII escapes keep Chinese QMT labels lossless across it.
    input=json.dumps(payload, ensure_ascii=True),
    text=True,
    capture_output=True,
    check=False,
  )
  if completed.returncode != 0:
    detail = completed.stderr.strip() or completed.stdout.strip()
    raise RuntimeError(f"Warehouse operation failed: {detail}")
  return completed.stdout.strip()


def _load_context(container: str, start_date: str, end_date: str) -> tuple[list[str], set[str]]:
  result = json.loads(_docker_python(container, _LOAD_CONTEXT_CODE, {
    "start_date": _as_iso_date(start_date),
    "end_date": _as_iso_date(end_date),
  }))
  return list(result["trade_dates"]), set(result["symbols"])


def _as_iso_date(value: str) -> str:
  return datetime.strptime(value, "%Y%m%d").date().isoformat()


def _shenwan_sectors() -> list[str]:
  from xtquant import xtdata

  sectors = sorted(
    sector for sector in xtdata.get_sector_list()
    if sector.startswith("SW1") and not sector.endswith("加权")
  )
  if len(sectors) != 31:
    raise RuntimeError(f"Expected 31 QMT Shenwan level-1 sectors, got {len(sectors)}")
  return sectors


def _qmt_snapshot(sectors: list[str], trade_date: str, known_symbols: set[str]) -> tuple[dict[str, tuple[str, str]], int]:
  from xtquant import xtdata

  mapping: dict[str, tuple[str, str]] = {}
  unknown_symbols = 0
  for sector in sectors:
    symbols = xtdata.get_stock_list_in_sector(sector, trade_date)
    if not symbols:
      raise RuntimeError(f"QMT returned an empty {sector} snapshot on {trade_date}")
    industry_name = sector[3:]
    for stock_code in symbols:
      if stock_code not in known_symbols:
        unknown_symbols += 1
        continue
      previous = mapping.get(stock_code)
      assignment = (sector, industry_name)
      if previous is not None and previous != assignment:
        raise RuntimeError(f"QMT returned conflicting industries for {stock_code} on {trade_date}")
      mapping[stock_code] = assignment
  return mapping, unknown_symbols


def _build_periods(
  trade_dates: list[str],
  sectors: list[str],
  known_symbols: set[str],
) -> tuple[list[tuple[str, str, str, str, str, str | None]], int, int]:

  active: dict[str, tuple[str, str, str]] = {}
  periods: list[tuple[str, str, str, str, str | None]] = []
  unknown_symbols = 0
  for index, trade_date in enumerate(trade_dates, start=1):
    snapshot, unknown_count = _qmt_snapshot(sectors, trade_date, known_symbols)
    unknown_symbols += unknown_count
    for stock_code in set(active) - set(snapshot):
      code, name, start_date = active.pop(stock_code)
      periods.append((stock_code, "SW1", code, name, start_date, _as_iso_date(trade_date)))
    for stock_code, assignment in snapshot.items():
      previous = active.get(stock_code)
      if previous is not None and previous[:2] == assignment:
        continue
      if previous is not None:
        code, name, start_date = previous
        periods.append((stock_code, "SW1", code, name, start_date, _as_iso_date(trade_date)))
      active[stock_code] = (*assignment, _as_iso_date(trade_date))
    if index % 20 == 0 or index == len(trade_dates):
      print(json.dumps({"processed_trade_dates": index, "total_trade_dates": len(trade_dates), "date": trade_date}), flush=True)
  for stock_code, (code, name, start_date) in active.items():
    periods.append((stock_code, "SW1", code, name, start_date, None))
  return periods, unknown_symbols, len(active)


def main(argv: Sequence[str] | None = None) -> int:
  args = _parse_args(list(argv) if argv is not None else sys.argv[1:])
  if args.start_date < "20210802":
    raise ValueError("Historical QMT industry coverage starts at 20210802")
  trade_dates, known_symbols = _load_context(args.backend_container, args.start_date, args.end_date)
  if not trade_dates:
    raise RuntimeError("No open trading dates are available in the requested range")
  from xtquant import xtdata

  xtdata.connect(args.qmt_host, args.qmt_port, False)
  sectors = _shenwan_sectors()
  periods, unknown_symbols, open_period_count = _build_periods(trade_dates, sectors, known_symbols)
  detail = {
    "data_source": "qmt_history",
    "industry_standard": "SW1",
    "sector_count": len(sectors),
    "trade_date_count": len(trade_dates),
    "start_date": _as_iso_date(trade_dates[0]),
    "end_date": _as_iso_date(trade_dates[-1]),
    "period_count": len(periods),
    "open_period_count": open_period_count,
    "unknown_qmt_symbol_count": unknown_symbols,
  }
  if args.dry_run:
    print(json.dumps({"status": "dry_run", **detail}, ensure_ascii=False))
    return 0
  result = json.loads(_docker_python(args.backend_container, _PERSIST_PERIODS_CODE, {
    "periods": periods,
    "start_date": detail["start_date"],
    "end_date": detail["end_date"],
    "detail": detail,
    "allow_gaps": args.allow_gaps,
  }))
  status = "completed" if not result["missing_price_rows"] else "partial"
  print(json.dumps({"status": status, **detail, **result}, ensure_ascii=False))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
