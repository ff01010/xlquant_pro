"""Audit whether point-in-time data is sufficient for Stage B research."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from psycopg import Connection

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)


def _connect() -> Connection:
  return Connection.connect(
    host=ASHARE_DB_HOST,
    port=ASHARE_DB_PORT,
    dbname=ASHARE_DB_NAME,
    user=ASHARE_DB_USER,
    password=ASHARE_DB_PASSWORD,
  )


def _load_metrics(connection: Connection) -> dict[str, Any]:
  with connection.cursor() as cursor:
    cursor.execute(_METRICS_SQL)
    columns = [item.name for item in cursor.description]
    return dict(zip(columns, cursor.fetchone(), strict=True))


def _blocking_reasons(metrics: dict[str, Any]) -> list[str]:
  required_zero = (
    "lifecycle_missing_rows",
    "listing_violation_rows",
    "delist_violation_rows",
    "suspension_violation_rows",
    "factor_missing_rows",
    "invalid_factor_rows",
    "board_period_missing_rows",
    "active_board_missing",
    "historical_board_missing",
  )
  reasons = [key for key in required_zero if metrics[key] != 0]
  if not metrics["has_board_period"]:
    reasons.append("historical_board_period_unavailable")
  if not metrics["has_industry_period"]:
    reasons.append("historical_industry_period_unavailable")
  if not metrics["has_instrument_period"]:
    reasons.append("code_reuse_identity_unavailable")
  if metrics["instrument_period_missing_rows"]:
    reasons.append("instrument_period_missing_rows")
  if metrics["instrument_period_overlap_count"]:
    reasons.append("instrument_period_overlap_count")
  return reasons


def _accepted_warnings(metrics: dict[str, Any]) -> list[str]:
  warnings = []
  if not metrics["st_sync_ready"]:
    warnings.append("st_filter_manual_required")
  if metrics["industry_period_missing_rows"]:
    warnings.append("industry_period_partial_accepted")
  return warnings


def _persist(
  connection: Connection,
  metrics: dict[str, Any],
  reasons: list[str],
  warnings: list[str],
) -> None:
  status = "pass" if not reasons else "blocked"
  detail = json.dumps({
    "stage": "B",
    "metrics": metrics,
    "blocking_reasons": reasons,
    "accepted_warnings": warnings,
  }, ensure_ascii=False)
  with connection.cursor() as cursor:
    cursor.execute(
      """INSERT INTO app.data_quality_log (run_date,check_name,status,detail)
        VALUES (%s,'stock_selection_stage_b_readiness',%s,%s)""",
      (date.today(), status, detail),
    )
  connection.commit()
  print(json.dumps({
    "status": status,
    "metrics": metrics,
    "blocking_reasons": reasons,
    "accepted_warnings": warnings,
  }, ensure_ascii=False))


def main() -> None:
  connection = _connect()
  try:
    metrics = _load_metrics(connection)
    _persist(connection, metrics, _blocking_reasons(metrics), _accepted_warnings(metrics))
  finally:
    connection.close()


_METRICS_SQL = """
WITH price_audit AS (
  SELECT COUNT(*) AS price_rows,
    COUNT(*) FILTER (WHERE instrument.stock_code IS NULL) AS lifecycle_missing_rows,
    COUNT(*) FILTER (WHERE instrument.stock_code IS NULL) AS instrument_period_missing_rows,
    COUNT(*) FILTER (WHERE price.trade_date<instrument.listing_date) AS listing_violation_rows,
    COUNT(*) FILTER (WHERE instrument.delist_date IS NOT NULL AND price.trade_date>=instrument.delist_date) AS delist_violation_rows,
    COUNT(*) FILTER (WHERE instrument.suspension_date IS NOT NULL AND price.trade_date>=instrument.suspension_date) AS suspension_violation_rows,
    COUNT(*) FILTER (WHERE factor.stock_code IS NULL) AS factor_missing_rows,
    COUNT(*) FILTER (WHERE factor.cumulative_dr<=0) AS invalid_factor_rows,
    COUNT(*) FILTER (WHERE board.stock_code IS NULL) AS board_period_missing_rows,
    COUNT(*) FILTER (
      WHERE price.trade_date >= DATE '2021-08-02'
        AND price.stock_code NOT LIKE '200%%.SZ'
        AND price.stock_code NOT LIKE '900%%.SH'
        AND industry.stock_code IS NULL
    ) AS industry_period_missing_rows,
    COUNT(*) FILTER (WHERE price.stock_code LIKE '200%%.SZ' OR price.stock_code LIKE '900%%.SH') AS b_share_price_rows
  FROM market.raw_daily_price price
  LEFT JOIN market.stock_instrument_period instrument
    ON instrument.stock_code=price.stock_code AND price.trade_date>=instrument.listing_date
    AND (instrument.delist_date IS NULL OR price.trade_date<instrument.delist_date)
    AND (instrument.suspension_date IS NULL OR price.trade_date<instrument.suspension_date)
  LEFT JOIN market.stock_adjustment_factor_daily factor
    ON factor.stock_code=price.stock_code AND factor.trade_date=price.trade_date AND factor.data_source='qmt'
  LEFT JOIN market.stock_board_period board
    ON board.stock_code=price.stock_code AND board.effective_start<=price.trade_date
    AND (board.effective_end IS NULL OR board.effective_end>price.trade_date)
  LEFT JOIN market.stock_industry_period industry
    ON industry.stock_code=price.stock_code AND industry.industry_standard='SW1'
    AND industry.data_source='qmt_history' AND industry.effective_start<=price.trade_date
    AND (industry.effective_end IS NULL OR industry.effective_end>price.trade_date)
), master_audit AS (
  SELECT COUNT(*) FILTER (WHERE is_active AND (board IS NULL OR btrim(board)='')) AS active_board_missing,
    COUNT(*) FILTER (WHERE NOT is_active AND (board IS NULL OR btrim(board)='')) AS historical_board_missing,
    COUNT(*) FILTER (WHERE NOT is_active AND (industry IS NULL OR btrim(industry)='')) AS historical_industry_master_missing
  FROM market.dim_stock
), instrument_audit AS (
  SELECT COUNT(*) AS instrument_period_overlap_count
  FROM (
    SELECT listing_date, COALESCE(delist_date, suspension_date) AS end_date,
      lead(listing_date) OVER (PARTITION BY stock_code ORDER BY listing_date) AS next_listing_date
    FROM market.stock_instrument_period
  ) AS ordered
  WHERE next_listing_date IS NOT NULL
    AND (end_date IS NULL OR end_date>next_listing_date)
), support AS (
  SELECT EXISTS(SELECT 1 FROM app.data_quality_log WHERE check_name='qmt_st_history_sync' AND status='pass') AS st_sync_ready,
    to_regclass('market.stock_board_period') IS NOT NULL AS has_board_period,
    to_regclass('market.stock_industry_period') IS NOT NULL AS has_industry_period,
    to_regclass('market.stock_instrument_period') IS NOT NULL AS has_instrument_period
)
SELECT price_audit.*,master_audit.*,instrument_audit.*,support.* FROM price_audit CROSS JOIN master_audit CROSS JOIN instrument_audit CROSS JOIN support
"""


if __name__ == "__main__":
  main()
