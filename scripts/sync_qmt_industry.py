"""Synchronize Shenwan level-1 industries from a locally running QMT."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from typing import Any


_DATABASE_SYNC_CODE = """
import json
import os
import sys

import psycopg

payload = json.load(sys.stdin)
mapping = payload["mapping"]
minimum_coverage = payload["minimum_coverage"]
with psycopg.connect(
    host=os.environ[\"ASHARE_DB_HOST\"],
    port=os.environ[\"ASHARE_DB_PORT\"],
    dbname=os.environ[\"ASHARE_DB_NAME\"],
    user=os.environ[\"ASHARE_DB_USER\"],
    password=os.environ[\"ASHARE_DB_PASSWORD\"],
) as connection:
    with connection.cursor() as cursor:
        cursor.execute(
            \"\"\"
            WITH mapping AS (
              SELECT key AS stock_code
              FROM jsonb_each_text(%s::jsonb)
            )
            SELECT
              COUNT(*) AS active_count,
              COUNT(mapping.stock_code) AS mapped_count
            FROM market.dim_stock AS stock
            LEFT JOIN mapping ON mapping.stock_code = stock.stock_code
            WHERE stock.is_active
            \"\"\",
            (json.dumps(mapping, ensure_ascii=False),),
        )
        active_count, mapped_count = cursor.fetchone()
        coverage = mapped_count / active_count if active_count else 0.0
        if coverage < minimum_coverage:
            raise RuntimeError(
                f\"QMT mapping coverage {coverage:.2%} is below {minimum_coverage:.2%}\"
            )
        cursor.execute(
            \"\"\"
            WITH mapping AS (
              SELECT key AS stock_code, value AS industry
              FROM jsonb_each_text(%s::jsonb)
            )
            UPDATE market.dim_stock AS stock
            SET industry = mapping.industry,
                updated_at = CURRENT_TIMESTAMP
            FROM mapping
            WHERE stock.stock_code = mapping.stock_code
              AND stock.is_active
            \"\"\",
            (json.dumps(mapping, ensure_ascii=False),),
        )
        updated = cursor.rowcount
        cursor.execute(
            \"\"\"
            SELECT COUNT(*)
            FROM market.dim_stock
            WHERE is_active AND industry IS NOT NULL AND industry <> ''
            \"\"\"
        )
        industry_count = cursor.fetchone()[0]
print(json.dumps({
    \"updated\": updated,
    \"active_count\": active_count,
    \"mapped_count\": mapped_count,
    \"industry_count\": industry_count,
}))
"""


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument(
    "--backend-container",
    default="xlquant_pro-backend-1",
    help="Name of the running backend container with the A-share DB connection.",
  )
  parser.add_argument(
    "--minimum-coverage",
    type=float,
    default=0.98,
    help="Minimum active-stock mapping ratio required before committing.",
  )
  return parser.parse_args(argv)


def _shenwan_level1_mapping() -> dict[str, str]:
  from xtquant import xtdata

  sectors = [
    sector
    for sector in xtdata.get_sector_list()
    if sector.startswith("SW1") and not sector.endswith("\u52a0\u6743")
  ]
  mapping: dict[str, str] = {}
  for sector in sectors:
    industry = sector[3:]
    for stock_code in xtdata.get_stock_list_in_sector(sector):
      previous = mapping.get(stock_code)
      if previous is not None and previous != industry:
        raise RuntimeError(
          f"QMT returned conflicting industries for {stock_code}: {previous} / {industry}"
        )
      mapping[stock_code] = industry
  if len(sectors) < 25:
    raise RuntimeError(f"QMT Shenwan level-1 sector count is unexpectedly low: {len(sectors)}")
  return mapping


def _sync_database(
  container: str,
  mapping: dict[str, str],
  minimum_coverage: float,
) -> dict[str, Any]:
  command = [
    "docker",
    "exec",
    "-i",
    container,
    "/app/.venv/bin/python",
    "-c",
    _DATABASE_SYNC_CODE,
  ]
  completed = subprocess.run(
    command,
    input=json.dumps({
      "mapping": mapping,
      "minimum_coverage": minimum_coverage,
    }, ensure_ascii=True),
    text=True,
    capture_output=True,
    check=False,
  )
  if completed.returncode != 0:
    detail = completed.stderr.strip() or completed.stdout.strip()
    raise RuntimeError(f"Industry database synchronization failed: {detail}")
  return json.loads(completed.stdout)


def main(argv: Sequence[str] | None = None) -> int:
  args = _parse_args(list(argv) if argv is not None else sys.argv[1:])
  if not 0 < args.minimum_coverage <= 1:
    raise ValueError("minimum-coverage must be in (0, 1]")
  mapping = _shenwan_level1_mapping()
  result = _sync_database(args.backend_container, mapping, args.minimum_coverage)
  coverage = result["mapped_count"] / result["active_count"] if result["active_count"] else 0.0
  print(json.dumps({"mapping_count": len(mapping), "coverage": coverage, **result}))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
