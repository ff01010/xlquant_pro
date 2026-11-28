"""Persistence queries for forecast settlement and quality reporting."""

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
from src.server.database.agent_forecast_assessment import DAILY_DIRECTION_SCHEMA_VERSION


def _connect_kwargs() -> dict[str, object]:
  return {
    "host": ASHARE_DB_HOST,
    "port": ASHARE_DB_PORT,
    "dbname": ASHARE_DB_NAME,
    "user": ASHARE_DB_USER,
    "password": ASHARE_DB_PASSWORD,
    "row_factory": dict_row,
  }


async def list_evaluation_candidates() -> list[dict[str, Any]]:
  """Return completed forecasts that have not reached a terminal settlement."""

  query = """
    SELECT assessment.assessment_id, assessment.user_id, assessment.symbol,
      assessment.target_date, assessment.run_slot, assessment.label_schema_version,
      assessment.reference_price,
      assessment.reference_date, assessment.reference_source, assessment.conclusion,
      evaluation.status AS evaluation_status
    FROM model.agent_trend_forecast_assessments AS assessment
    LEFT JOIN model.forecast_evaluations AS evaluation
      ON evaluation.assessment_id = assessment.assessment_id
    WHERE assessment.status = 'completed'
      AND (evaluation.status IS NULL OR evaluation.status = 'pending')
    ORDER BY assessment.target_date ASC, assessment.created_at ASC
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query)
      return [dict(row) for row in await cur.fetchall()]


async def get_previous_open_date(target_date: date) -> date | None:
  query = """
    SELECT trade_date FROM market.dim_trade_calendar
    WHERE is_open AND trade_date < %s
    ORDER BY trade_date DESC LIMIT 1
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (target_date,))
      row = await cur.fetchone()
  return row["trade_date"] if row else None


async def get_close(symbol: str, trade_date: date) -> float | None:
  query = """
    SELECT close FROM market.raw_daily_price
    WHERE stock_code = %s AND trade_date = %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (symbol, trade_date))
      row = await cur.fetchone()
  return float(row["close"]) if row and row["close"] is not None else None


async def latest_open_date() -> date | None:
  query = """
    SELECT MAX(trade_date) AS trade_date FROM market.raw_daily_price
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query)
      row = await cur.fetchone()
  return row["trade_date"] if row else None


async def get_volatility(symbol: str, reference_date: date) -> float | None:
  query = """
    SELECT stddev_samp(close / NULLIF(pre_close, 0) - 1) AS volatility
    FROM (
      SELECT close, pre_close
      FROM market.raw_daily_price
      WHERE stock_code = %s AND trade_date <= %s
        AND close IS NOT NULL AND pre_close IS NOT NULL
      ORDER BY trade_date DESC LIMIT 20
    ) AS returns
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (symbol, reference_date))
      row = await cur.fetchone()
  return float(row["volatility"]) if row and row["volatility"] is not None else None


async def save_evaluation(payload: dict[str, Any]) -> dict[str, Any]:
  query = """
    INSERT INTO model.forecast_evaluations (
      assessment_id, user_id, symbol, target_date, run_slot, predicted_label,
      reference_date, reference_price, settled_date, settled_price,
      realized_return, volatility, threshold, actual_label, is_correct,
      status, unresolved_reason
    ) VALUES (
      %(assessment_id)s, %(user_id)s, %(symbol)s, %(target_date)s, %(run_slot)s,
      %(predicted_label)s, %(reference_date)s, %(reference_price)s,
      %(settled_date)s, %(settled_price)s, %(realized_return)s, %(volatility)s,
      %(threshold)s, %(actual_label)s, %(is_correct)s, %(status)s,
      %(unresolved_reason)s
    ) ON CONFLICT (assessment_id) DO UPDATE SET
      reference_date = EXCLUDED.reference_date,
      reference_price = EXCLUDED.reference_price,
      settled_date = EXCLUDED.settled_date,
      settled_price = EXCLUDED.settled_price,
      realized_return = EXCLUDED.realized_return,
      volatility = EXCLUDED.volatility,
      threshold = EXCLUDED.threshold,
      actual_label = EXCLUDED.actual_label,
      is_correct = EXCLUDED.is_correct,
      status = EXCLUDED.status,
      unresolved_reason = EXCLUDED.unresolved_reason,
      evaluated_at = now()
    RETURNING *
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, payload)
      row = await cur.fetchone()
  return dict(row) if row else {}


async def list_performance(
  user_id: str,
  label_schema_version: str = DAILY_DIRECTION_SCHEMA_VERSION,
) -> list[dict[str, Any]]:
  query = """
    SELECT run_slot,
      COUNT(*) FILTER (WHERE status = 'settled') AS settled_count,
      COUNT(*) FILTER (WHERE status = 'settled' AND is_correct) AS correct_count,
      COUNT(*) FILTER (WHERE status = 'pending') AS pending_count,
      COUNT(*) FILTER (WHERE status = 'unresolved') AS unresolved_count,
      COUNT(*) FILTER (WHERE status = 'settled' AND actual_label = 'bull') AS actual_bull_count,
      COUNT(*) FILTER (WHERE status = 'settled' AND actual_label = 'range') AS actual_range_count,
      COUNT(*) FILTER (WHERE status = 'settled' AND actual_label = 'bear') AS actual_bear_count
    FROM model.forecast_evaluations
    WHERE user_id = %s AND label_schema_version = %s
    GROUP BY run_slot ORDER BY run_slot
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (user_id, label_schema_version))
      return [dict(row) for row in await cur.fetchall()]


async def list_settlements(
  user_id: str,
  symbol: str | None,
  result: str | None,
  run_slot: str | None,
  limit: int,
  offset: int,
  label_schema_version: str = DAILY_DIRECTION_SCHEMA_VERSION,
) -> tuple[list[dict[str, Any]], int]:
  """Return the persisted rows behind the live quality scorecard."""

  clauses = ["evaluation.user_id = %s", "evaluation.label_schema_version = %s"]
  params: list[object] = [user_id, label_schema_version]
  if symbol:
    clauses.append("UPPER(evaluation.symbol) = UPPER(%s)")
    params.append(symbol)
  if run_slot:
    clauses.append("evaluation.run_slot = %s")
    params.append(run_slot)
  result_clauses = {
    "hit": "evaluation.status = 'settled' AND evaluation.is_correct IS TRUE",
    "miss": "evaluation.status = 'settled' AND evaluation.is_correct IS FALSE",
    "pending": "evaluation.status = 'pending'",
    "unresolved": "evaluation.status = 'unresolved'",
  }
  if result in result_clauses:
    clauses.append(result_clauses[result])
  where_clause = " AND ".join(clauses)
  query = f"""
    SELECT evaluation.evaluation_id, evaluation.symbol, assessment.created_at AS forecasted_at,
      evaluation.target_date,
      evaluation.run_slot, evaluation.predicted_label, evaluation.actual_label,
      evaluation.is_correct, evaluation.status, evaluation.unresolved_reason,
      attribution.status AS attribution_status,
      attribution.analysis->>'primary_category' AS attribution_primary_category
    FROM model.forecast_evaluations AS evaluation
    JOIN model.agent_trend_forecast_assessments AS assessment
      ON assessment.assessment_id = evaluation.assessment_id
    LEFT JOIN model.forecast_failure_attributions AS attribution
      ON attribution.evaluation_id = evaluation.evaluation_id
    WHERE {where_clause}
    ORDER BY evaluation.target_date DESC, evaluation.run_slot ASC, evaluation.symbol ASC
    LIMIT %s OFFSET %s
  """
  count_query = f"""
    SELECT COUNT(*) AS total_count
    FROM model.forecast_evaluations AS evaluation
    WHERE {where_clause}
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(count_query, params)
      total_row = await cur.fetchone()
      await cur.execute(query, [*params, limit, offset])
      rows = [dict(row) for row in await cur.fetchall()]
  return rows, int(total_row["total_count"] if total_row else 0)


async def save_reference(
  assessment_id: str,
  reference_date: date,
  reference_price: float,
  reference_source: str,
) -> None:
  query = """
    UPDATE model.agent_trend_forecast_assessments
    SET reference_date = %s, reference_price = %s, reference_source = %s
    WHERE assessment_id = %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (reference_date, reference_price, reference_source, assessment_id))


async def create_pending_attribution(evaluation: dict[str, Any]) -> None:
  query = """
    INSERT INTO model.forecast_failure_attributions (
      evaluation_id, user_id, symbol, run_slot, target_date, label_schema_version, status
    ) VALUES (%s, %s, %s, %s, %s, %s, 'pending')
    ON CONFLICT (evaluation_id) DO NOTHING
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(
        query,
        (
          evaluation["evaluation_id"], evaluation["user_id"], evaluation["symbol"],
          evaluation["run_slot"], evaluation["target_date"], evaluation["label_schema_version"],
        ),
      )


async def list_pending_attributions(limit: int = 8) -> list[dict[str, Any]]:
  query = """
    SELECT attribution.attribution_id, evaluation.evaluation_id, evaluation.user_id,
      evaluation.symbol, evaluation.target_date, evaluation.run_slot,
      evaluation.predicted_label, evaluation.actual_label, evaluation.realized_return,
      evaluation.threshold, evaluation.volatility, evaluation.label_schema_version,
      assessment.conclusion
    FROM model.forecast_failure_attributions AS attribution
    JOIN model.forecast_evaluations AS evaluation ON evaluation.evaluation_id = attribution.evaluation_id
    JOIN model.agent_trend_forecast_assessments AS assessment ON assessment.assessment_id = evaluation.assessment_id
    WHERE attribution.status IN ('pending', 'unavailable')
    ORDER BY attribution.created_at ASC LIMIT %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (limit,))
      return [dict(row) for row in await cur.fetchall()]


async def save_attribution(
  attribution_id: str,
  status: str,
  analysis: dict[str, Any] | None,
  error_reason: str | None,
) -> None:
  query = """
    UPDATE model.forecast_failure_attributions
    SET status = %s, analysis = %s, prompt_version = 'v1',
      error_reason = %s, updated_at = now()
    WHERE attribution_id = %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (status, Json(analysis) if analysis else None, error_reason, attribution_id))


async def attribution_dashboard(
  user_id: str,
  label_schema_version: str = DAILY_DIRECTION_SCHEMA_VERSION,
) -> dict[str, Any]:
  """Aggregate persisted misses only; never infer attribution at read time."""

  base_filter = "attribution.user_id = %s AND attribution.label_schema_version = %s"
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(
        f"""
        SELECT
          COUNT(*) AS total_count,
          COUNT(*) FILTER (WHERE attribution.status = 'completed') AS completed_count,
          COUNT(*) FILTER (WHERE attribution.status = 'pending') AS pending_count,
          COUNT(*) FILTER (WHERE attribution.status = 'unavailable') AS unavailable_count
        FROM model.forecast_failure_attributions AS attribution
        WHERE {base_filter}
        """,
        (user_id, label_schema_version),
      )
      summary = dict(await cur.fetchone() or {})
      await cur.execute(
        f"""
        SELECT COALESCE(attribution.analysis->>'primary_category', 'unknown') AS category,
          COUNT(*) AS count
        FROM model.forecast_failure_attributions AS attribution
        WHERE {base_filter} AND attribution.status = 'completed'
        GROUP BY category ORDER BY count DESC, category ASC
        """,
        (user_id, label_schema_version),
      )
      categories = [dict(row) for row in await cur.fetchall()]
      await cur.execute(
        f"""
        SELECT attribution.run_slot AS key, COUNT(*) AS count
        FROM model.forecast_failure_attributions AS attribution
        WHERE {base_filter}
        GROUP BY attribution.run_slot ORDER BY attribution.run_slot
        """,
        (user_id, label_schema_version),
      )
      slots = [dict(row) for row in await cur.fetchall()]
      await cur.execute(
        f"""
        SELECT attribution.symbol AS key, COUNT(*) AS count
        FROM model.forecast_failure_attributions AS attribution
        WHERE {base_filter}
        GROUP BY attribution.symbol ORDER BY count DESC, attribution.symbol ASC LIMIT 6
        """,
        (user_id, label_schema_version),
      )
      symbols = [dict(row) for row in await cur.fetchall()]
  return {
    "label_schema_version": label_schema_version,
    "total_count": int(summary.get("total_count") or 0),
    "completed_count": int(summary.get("completed_count") or 0),
    "pending_count": int(summary.get("pending_count") or 0),
    "unavailable_count": int(summary.get("unavailable_count") or 0),
    "categories": categories,
    "slots": slots,
    "symbols": symbols,
  }


async def active_prompt_policy(
  run_slot: str,
  label_schema_version: str = DAILY_DIRECTION_SCHEMA_VERSION,
) -> dict[str, Any] | None:
  """Expose only policies that completed future rolling-window validation."""

  query = """
    SELECT policy FROM model.forecast_prompt_policies
    WHERE run_slot = %s AND label_schema_version = %s AND status = 'active'
      AND policy->>'validation_status' = 'validated'
    ORDER BY created_at DESC LIMIT 1
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (run_slot, label_schema_version))
      row = await cur.fetchone()
  return dict(row["policy"]) if row and isinstance(row["policy"], dict) else None


async def completed_adjustments(
  run_slot: str,
  limit: int = 12,
  label_schema_version: str = DAILY_DIRECTION_SCHEMA_VERSION,
) -> list[str]:
  query = """
    SELECT jsonb_array_elements_text(analysis->'prompt_adjustments') AS adjustment
    FROM model.forecast_failure_attributions
    WHERE run_slot = %s AND label_schema_version = %s AND status = 'completed'
      AND jsonb_typeof(analysis->'prompt_adjustments') = 'array'
    ORDER BY updated_at DESC LIMIT %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (run_slot, label_schema_version, limit))
      rows = await cur.fetchall()
  return [str(row["adjustment"]) for row in rows if row["adjustment"]]


async def replace_prompt_policy(
  run_slot: str,
  policy: dict[str, Any],
  source_count: int,
  label_schema_version: str = DAILY_DIRECTION_SCHEMA_VERSION,
) -> None:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(
        "UPDATE model.forecast_prompt_policies SET status = 'superseded' WHERE run_slot = %s AND label_schema_version = %s AND status = 'active'",
        (run_slot, label_schema_version),
      )
      await cur.execute(
        "INSERT INTO model.forecast_prompt_policies (run_slot, label_schema_version, status, policy, source_evaluation_count) VALUES (%s, %s, 'active', %s, %s)",
        (run_slot, label_schema_version, Json(policy), source_count),
      )
