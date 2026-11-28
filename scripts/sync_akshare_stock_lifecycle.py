"""Synchronize SSE and SZSE termination or suspension listings through AKShare."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime
from typing import Any


_PERSIST_CODE = '''
import json
import os
import sys
from datetime import date

import psycopg

payload = json.load(sys.stdin)
periods = payload["periods"]
stocks = payload["stocks"]
run_date = date.fromisoformat(payload["run_date"])
with psycopg.connect(
    host=os.environ["ASHARE_DB_HOST"],
    port=os.environ["ASHARE_DB_PORT"],
    dbname=os.environ["ASHARE_DB_NAME"],
    user=os.environ["ASHARE_DB_USER"],
    password=os.environ["ASHARE_DB_PASSWORD"],
) as connection:
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO market.dim_stock (
              stock_code, stock_name, exchange, is_active, data_source
            ) VALUES (%s, %s, %s, false, %s)
            ON CONFLICT (stock_code) DO UPDATE SET
              stock_name=EXCLUDED.stock_name,
              exchange=EXCLUDED.exchange,
              updated_at=CURRENT_TIMESTAMP
            """,
            stocks,
        )
        cursor.execute(
            """
            SELECT stock_code
            FROM market.stock_lifecycle_period
            WHERE data_source='qmt' AND stock_code=ANY(%s)
            """,
            ([period[0] for period in periods],),
        )
        active_qmt_codes = {row[0] for row in cursor.fetchall()}
        cursor.execute("DELETE FROM market.stock_instrument_period WHERE data_source LIKE 'akshare_%'")
        cursor.executemany(
            """
            INSERT INTO market.stock_instrument_period (
              instrument_id, stock_code, listing_date, delist_date, suspension_date,
              lifecycle_status, identity_source, universe_coverage, data_source
            ) VALUES (
              %s || '@' || replace(%s, '-', ''), %s, %s, %s, %s,
              %s, 'stock_code_listing_date', 'exchange_delist_covered', %s
            )
            """,
            [
              (code, listing_date, code, listing_date, delist_date, suspension_date, status, data_source)
              for code, listing_date, delist_date, data_source, status, suspension_date, _ in periods
            ],
        )
        cursor.execute(
            """
            WITH ordered AS (
              SELECT stock_code, listing_date, delist_date, suspension_date,
                lead(listing_date) OVER (PARTITION BY stock_code ORDER BY listing_date) AS next_listing_date
              FROM market.stock_instrument_period
            )
            SELECT stock_code
            FROM ordered
            WHERE next_listing_date IS NOT NULL
              AND (COALESCE(delist_date, suspension_date) IS NULL
                OR COALESCE(delist_date, suspension_date) > next_listing_date)
            LIMIT 20
            """
        )
        overlaps = [row[0] for row in cursor.fetchall()]
        if overlaps:
            raise RuntimeError(f"Overlapping stock instrument periods: {overlaps}")
        cursor.execute("DELETE FROM market.stock_lifecycle_period WHERE data_source LIKE 'akshare_%'")
        cursor.executemany(
            """
            INSERT INTO market.stock_lifecycle_period (
              stock_code, listing_date, delist_date, is_open_ended,
              universe_coverage, data_source, lifecycle_status,
              suspension_date, source_event_field
            ) VALUES (%s, %s, %s, false, 'exchange_delist_covered', %s, %s, %s, %s)
            """,
            [period for period in periods if period[0] not in active_qmt_codes],
        )
        detail = json.dumps(payload["detail"], ensure_ascii=False, sort_keys=True)
        cursor.execute(
            """
            INSERT INTO app.data_quality_log (run_date, check_name, status, detail)
            VALUES (%s, 'akshare_stock_lifecycle_sync', 'pass', %s)
            """,
            (run_date, detail),
        )
print(json.dumps({"period_count": len(periods), "reused_code_count": len(active_qmt_codes)}))
'''


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--backend-container", default="xlquant_pro-backend-1")
  return parser.parse_args(argv)


def _docker_python(container: str, code: str, payload: dict[str, Any]) -> str:
  completed = subprocess.run(
    ["docker", "exec", "-i", container, "/app/.venv/bin/python", "-c", code],
    input=json.dumps(payload),
    text=True,
    capture_output=True,
    check=False,
  )
  if completed.returncode != 0:
    detail = completed.stderr.strip() or completed.stdout.strip()
    raise RuntimeError(f"Warehouse operation failed: {detail}")
  return completed.stdout.strip()


def _date(value: Any) -> str:
  parsed = datetime.strptime(str(value), "%Y-%m-%d").date()
  return parsed.isoformat()


def _safe_text(value: Any) -> str:
  return "".join(
    "�" if 0xD800 <= ord(character) <= 0xDFFF else character
    for character in str(value)
  )


def _column(frame: Any, name: str) -> Any:
  if name not in frame.columns:
    raise ValueError(f"AKShare response is missing column: {name}")
  return frame[name]


def _periods(
  frame: Any,
  exchange: str,
  status: str,
  event_column: str,
) -> tuple[list[tuple[Any, ...]], list[tuple[str, str, str, str]]]:
  if frame.empty:
    return [], []
  code_column = "公司代码" if exchange == "SH" else "证券代码"
  name_column = "公司简称" if exchange == "SH" else "证券简称"
  periods: list[tuple[Any, ...]] = []
  stocks: list[tuple[str, str, str, str]] = []
  for row in frame.to_dict(orient="records"):
    code = str(row[code_column]).zfill(6)
    stock_code = f"{code}.{exchange}"
    listing_date = _date(row["上市日期"])
    event_date = _date(row[event_column])
    delist_date = event_date if status == "delisted" else None
    suspension_date = event_date if status == "suspended" else None
    periods.append((
      stock_code, listing_date, delist_date,
      f"akshare_{exchange.lower()}", status, suspension_date, event_column,
    ))
    stocks.append((stock_code, _safe_text(row[name_column]), exchange, f"akshare_{exchange.lower()}"))
  return periods, stocks


def _deduplicate_periods(
  periods: list[tuple[Any, ...]],
  stocks: list[tuple[str, str, str, str]],
) -> tuple[list[tuple[Any, ...]], list[tuple[str, str, str, str]], int]:
  merged: dict[str, tuple[Any, ...]] = {}
  stock_by_code = {stock[0]: stock for stock in stocks}
  duplicate_codes: set[str] = set()
  for period in periods:
    code = str(period[0])
    existing = merged.get(code)
    if existing is None:
      merged[code] = period
      continue
    if existing[2:] != period[2:]:
      raise RuntimeError(f"Conflicting AKShare lifecycle records for {code}")
    duplicate_codes.add(code)
    if period[1] < existing[1]:
      merged[code] = period
  merged_periods = [merged[code] for code in sorted(merged)]
  merged_stocks = [stock_by_code[code] for code in sorted(merged)]
  return merged_periods, merged_stocks, len(duplicate_codes)


def _fetch_periods() -> tuple[list[tuple[Any, ...]], list[tuple[str, str, str, str]], dict[str, int]]:
  import akshare as ak

  sh = ak.stock_info_sh_delist("全部")
  sz_delisted = ak.stock_info_sz_delist("终止上市公司")
  sz_suspended = ak.stock_info_sz_delist("暂停上市公司")
  sh_periods, sh_stocks = _periods(sh, "SH", "delisted", "暂停上市日期")
  sz_periods, sz_stocks = _periods(sz_delisted, "SZ", "delisted", "终止上市日期")
  periods = [*sh_periods, *sz_periods]
  stocks = [*sh_stocks, *sz_stocks]
  if not sz_suspended.empty:
    suspended_periods, suspended_stocks = _periods(sz_suspended, "SZ", "suspended", "暂停上市日期")
    periods.extend(suspended_periods)
    stocks.extend(suspended_stocks)
  periods, stocks, duplicate_code_count = _deduplicate_periods(periods, stocks)
  return periods, stocks, {
    "sh_delisted_count": len(sh),
    "sz_delisted_count": len(sz_delisted),
    "sz_suspended_count": len(sz_suspended),
    "duplicate_code_count": duplicate_code_count,
  }


def main(argv: Sequence[str] | None = None) -> int:
  args = _parse_args(list(argv) if argv is not None else sys.argv[1:])
  periods, stocks, counts = _fetch_periods()
  detail = {
    "data_source": "akshare_exchange",
    "universe_coverage": "exchange_delist_covered",
    **counts,
  }
  result = _docker_python(
    args.backend_container,
    _PERSIST_CODE,
    {"periods": periods, "stocks": stocks, "run_date": datetime.now().date().isoformat(), "detail": detail},
  )
  print(json.dumps({**detail, **json.loads(result)}, ensure_ascii=False))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
