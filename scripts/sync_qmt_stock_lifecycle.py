"""Synchronize current QMT listing and delisting dates into the warehouse."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime
from typing import Any


_OPEN_ENDED_DATE = "99999999"
_LOAD_SYMBOLS_CODE = """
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
            "SELECT stock_code FROM market.dim_stock WHERE is_active ORDER BY stock_code"
        )
        print(json.dumps([row[0] for row in cursor.fetchall()]))
"""
_PERSIST_CODE = '''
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
        cursor.execute("DELETE FROM market.stock_lifecycle_period WHERE data_source = 'qmt'")
        cursor.executemany(
            """
            INSERT INTO market.stock_lifecycle_period (
              stock_code, listing_date, delist_date, is_open_ended,
              universe_coverage, data_source
            ) VALUES (%s, %s, %s, %s, 'current_qmt_universe', 'qmt')
            """,
            periods,
        )
        cursor.execute("DELETE FROM market.stock_instrument_period WHERE data_source = 'qmt'")
        cursor.executemany(
            """
            INSERT INTO market.stock_instrument_period (
              instrument_id, stock_code, listing_date, delist_date, lifecycle_status,
              identity_source, universe_coverage, data_source
            ) VALUES (
              %s || '@' || replace(%s, '-', ''), %s, %s, %s, 'active',
              'stock_code_listing_date', 'current_qmt_universe', 'qmt'
            )
            """,
            [(code, listing_date, code, listing_date, delist_date) for code, listing_date, delist_date, _ in periods],
        )
        detail = json.dumps(payload["detail"], ensure_ascii=False, sort_keys=True)
        cursor.execute(
            """
            INSERT INTO app.data_quality_log (run_date, check_name, status, detail)
            VALUES (%s, 'qmt_stock_lifecycle_sync', 'pass', %s)
            """,
            (run_date, detail),
        )
print(json.dumps({"period_count": len(periods), "instrument_count": len(periods)}))
'''


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--backend-container", default="xlquant_pro-backend-1")
  parser.add_argument("--qmt-host", default="127.0.0.1")
  parser.add_argument("--qmt-port", type=int, default=58611)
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


def _as_date(value: Any) -> str:
  return datetime.strptime(str(value), "%Y%m%d").date().isoformat()


def _lifecycle_periods(symbols: list[str], host: str, port: int) -> list[tuple[str, str, str | None, bool]]:
  from xtquant import xtdata

  xtdata.connect(host, port, False)
  details = xtdata.get_instrument_detail_list(symbols, True)
  periods: list[tuple[str, str, str | None, bool]] = []
  failures: list[str] = []
  for symbol in symbols:
    detail = details.get(symbol)
    if not detail:
      failures.append(f"{symbol}: missing instrument detail")
      continue
    try:
      listing_date = _as_date(detail["OpenDate"])
      expire_date = str(detail.get("ExpireDate") or _OPEN_ENDED_DATE)
      is_open_ended = expire_date == _OPEN_ENDED_DATE
      delist_date = None if is_open_ended else _as_date(expire_date)
      periods.append((symbol, listing_date, delist_date, is_open_ended))
    except (KeyError, ValueError) as error:
      failures.append(f"{symbol}: {type(error).__name__}: {error}")
  if failures:
    raise RuntimeError(f"QMT lifecycle query failed for {len(failures)} symbols: {failures[:10]}")
  return periods


def main(argv: Sequence[str] | None = None) -> int:
  args = _parse_args(list(argv) if argv is not None else sys.argv[1:])
  symbols = list(json.loads(_docker_python(args.backend_container, _LOAD_SYMBOLS_CODE)))
  periods = _lifecycle_periods(symbols, args.qmt_host, args.qmt_port)
  detail = {
    "data_source": "qmt",
    "universe_coverage": "current_qmt_universe",
    "queried_symbols": len(symbols),
    "open_ended_count": sum(period[3] for period in periods),
  }
  result = _docker_python(
    args.backend_container,
    _PERSIST_CODE,
    {"periods": periods, "run_date": datetime.now().date().isoformat(), "detail": detail},
  )
  print(json.dumps({**detail, **json.loads(result)}, ensure_ascii=False))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
