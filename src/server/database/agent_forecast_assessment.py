"""Persistence for project-agent forecast conclusions."""

from __future__ import annotations

from datetime import date
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Json

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)


DAILY_DIRECTION_SCHEMA_VERSION = "daily_direction_v1"


def _connect_kwargs() -> dict[str, object]:
  return {
    "host": ASHARE_DB_HOST,
    "port": ASHARE_DB_PORT,
    "dbname": ASHARE_DB_NAME,
    "user": ASHARE_DB_USER,
    "password": ASHARE_DB_PASSWORD,
    "row_factory": dict_row,
  }


async def save_assessment(
  *,
  user_id: str,
  symbol: str,
  target_date: str,
  run_slot: str,
  source_task_id: str | None,
  data_cutoff: str | None,
  source_snapshot: dict[str, Any] | None,
  conclusion: dict[str, Any] | None,
  status: str,
  error_reason: str | None,
  reference_date: date | None = None,
  reference_price: float | None = None,
  reference_source: str | None = None,
  label_schema_version: str = DAILY_DIRECTION_SCHEMA_VERSION,
) -> dict[str, Any]:
  """Persist one immutable source task result, replacing only its retry projection."""
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(
        f"""
        INSERT INTO model.agent_trend_forecast_assessments (
          user_id, symbol, target_date, run_slot, source_task_id, data_cutoff,
          source_snapshot, conclusion, status, error_reason, reference_date,
          reference_price, reference_source, label_schema_version
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (user_id, source_task_id) WHERE source_task_id IS NOT NULL
        DO UPDATE SET
          data_cutoff = EXCLUDED.data_cutoff,
          source_snapshot = EXCLUDED.source_snapshot,
          conclusion = EXCLUDED.conclusion,
          status = EXCLUDED.status,
          error_reason = EXCLUDED.error_reason,
          reference_date = EXCLUDED.reference_date,
          reference_price = EXCLUDED.reference_price,
          reference_source = EXCLUDED.reference_source,
          label_schema_version = EXCLUDED.label_schema_version,
          created_at = now()
        RETURNING *
        """,
        (
          user_id,
          symbol,
          target_date,
          run_slot,
          source_task_id,
          data_cutoff,
          Json(source_snapshot) if source_snapshot else None,
          Json(conclusion) if conclusion else None,
          status,
          error_reason,
          reference_date,
          reference_price,
          reference_source,
          label_schema_version,
        ),
      )
      row = await cur.fetchone()
  return dict(row) if row else {}


async def get_latest_assessment(
  user_id: str, symbol: str, run_slot: str, target_date: date | None = None,
) -> dict[str, Any] | None:
  """Read one slot's newest result, optionally for an exact forecast date."""
  date_filter = "AND target_date = %s" if target_date else ""
  params: tuple[Any, ...] = (user_id, symbol, run_slot, target_date) if target_date else (user_id, symbol, run_slot)
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(
        f"""
        SELECT *
        FROM model.agent_trend_forecast_assessments
        WHERE user_id = %s AND upper(symbol) = upper(%s) AND run_slot = %s
        {date_filter}
        ORDER BY created_at DESC
        LIMIT 1
        """,
        params,
      )
      row = await cur.fetchone()
  return dict(row) if row else None


async def get_latest_assessments(
  user_id: str,
  symbols: list[str],
  run_slot: str,
  target_date: date | str | None = None,
  *,
  assessment_ids: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
  """Read one slot's newest result per stock, optionally for an exact date."""
  if not symbols or assessment_ids == []:
    return {}
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(
        """
        SELECT DISTINCT ON (upper(symbol)) *
        FROM model.agent_trend_forecast_assessments
        WHERE user_id = %s
          AND run_slot = %s
          AND upper(symbol) = ANY(%s)
          AND (%s::date IS NULL OR target_date = %s::date)
          AND (%s::uuid[] IS NULL OR assessment_id = ANY(%s::uuid[]))
        ORDER BY upper(symbol), created_at DESC
        """,
        (
          user_id, run_slot, [symbol.upper() for symbol in symbols],
          target_date, target_date, assessment_ids, assessment_ids,
        ),
      )
      rows = await cur.fetchall()
  return {str(row["symbol"]).upper(): dict(row) for row in rows}


async def list_forecast_dates(user_id: str, limit: int = 30) -> list[dict[str, Any]]:
  """List persisted forecast dates and the slots available on each date."""
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(
        """
        SELECT target_date, array_agg(DISTINCT run_slot ORDER BY run_slot) AS run_slots
        FROM model.agent_trend_forecast_assessments
        WHERE user_id = %s
        GROUP BY target_date
        ORDER BY target_date DESC
        LIMIT %s
        """,
        (user_id, limit),
      )
      rows = await cur.fetchall()
  return [dict(row) for row in rows]
