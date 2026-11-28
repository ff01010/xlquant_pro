"""Persistence for immutable historical four-class prediction batches."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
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


def _connect_kwargs() -> dict[str, object]:
  return {
    "host": ASHARE_DB_HOST,
    "port": ASHARE_DB_PORT,
    "dbname": ASHARE_DB_NAME,
    "user": ASHARE_DB_USER,
    "password": ASHARE_DB_PASSWORD,
    "row_factory": dict_row,
  }


def _json_safe(value: Any) -> Any:
  """Snapshots must preserve facts without leaking psycopg runtime types."""

  if isinstance(value, date):
    return value.isoformat()
  if isinstance(value, Decimal):
    return float(value)
  if isinstance(value, dict):
    return {key: _json_safe(item) for key, item in value.items()}
  if isinstance(value, list):
    return [_json_safe(item) for item in value]
  return value


async def create_run(user_id: str, payload: dict[str, Any], stocks: list[dict[str, Any]]) -> dict[str, Any]:
  """Create the immutable run and expand one task for every valid trading day."""

  query = """
    INSERT INTO model.historical_direction_label_runs
      (user_id, run_name, start_date, end_date, universe_snapshot, model_version, prompt_version, status)
    VALUES (%(user_id)s, %(run_name)s, %(start_date)s, %(end_date)s, %(stocks)s,
      %(model_version)s, %(prompt_version)s, 'pending')
    RETURNING run_id, run_name, start_date, end_date, universe_snapshot, model_version, prompt_version, status, created_at
  """
  values = {**payload, "user_id": user_id, "stocks": Json(stocks)}
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, values)
      run = dict(await cur.fetchone())
      await cur.execute(_EXPAND_LABELS_SQL, {"run_id": run["run_id"], **payload})
  return run


async def resolve_stocks(symbols: list[str]) -> list[dict[str, Any]]:
  query = """
    SELECT stock_code, stock_name, exchange
    FROM market.v_research_stock_universe
    WHERE upper(stock_code) = ANY(%s)
    ORDER BY stock_code
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (symbols,))
      return [dict(row) for row in await cur.fetchall()]


async def list_runs(user_id: str, limit: int = 30) -> list[dict[str, Any]]:
  query = """
    SELECT run.*, COUNT(label.label_id) AS total_count,
      COUNT(label.label_id) FILTER (WHERE label.status = 'completed') AS completed_count,
      COUNT(label.label_id) FILTER (WHERE label.status = 'failed') AS failed_count,
      COUNT(label.label_id) FILTER (WHERE label.status = 'unresolved') AS unresolved_count
    FROM model.historical_direction_label_runs AS run
    LEFT JOIN model.historical_direction_labels AS label ON label.run_id = run.run_id
    WHERE run.user_id = %s
    GROUP BY run.run_id ORDER BY run.created_at DESC LIMIT %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (user_id, limit))
      return [dict(row) for row in await cur.fetchall()]


async def get_run(user_id: str, run_id: str) -> dict[str, Any] | None:
  rows = await list_runs_by_id(user_id, run_id)
  return rows[0] if rows else None


async def list_runs_by_id(user_id: str, run_id: str) -> list[dict[str, Any]]:
  query = """
    SELECT run.*, COUNT(label.label_id) AS total_count,
      COUNT(label.label_id) FILTER (WHERE label.status = 'completed') AS completed_count,
      COUNT(label.label_id) FILTER (WHERE label.status = 'failed') AS failed_count,
      COUNT(label.label_id) FILTER (WHERE label.status = 'unresolved') AS unresolved_count
    FROM model.historical_direction_label_runs AS run
    LEFT JOIN model.historical_direction_labels AS label ON label.run_id = run.run_id
    WHERE run.user_id = %s AND run.run_id = %s GROUP BY run.run_id
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (user_id, run_id))
      return [dict(row) for row in await cur.fetchall()]


async def list_labels(user_id: str, run_id: str, limit: int = 300) -> list[dict[str, Any]]:
  query = """
    SELECT label.*, attribution.status AS attribution_status,
      attribution.primary_category AS attribution_primary_category
    FROM model.historical_direction_labels AS label
    JOIN model.historical_direction_label_runs AS run ON run.run_id = label.run_id
    LEFT JOIN model.historical_direction_label_attributions AS attribution
      ON attribution.label_id = label.label_id
    WHERE run.user_id = %s AND label.run_id = %s
    ORDER BY label.prediction_date DESC, label.symbol ASC LIMIT %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (user_id, run_id, limit))
      return [dict(row) for row in await cur.fetchall()]


async def list_pending_labels(run_id: str, limit: int) -> list[dict[str, Any]]:
  query = """
    SELECT label.*, run.user_id, run.model_version, run.prompt_version
    FROM model.historical_direction_labels AS label
    JOIN model.historical_direction_label_runs AS run ON run.run_id = label.run_id
    WHERE label.run_id = %s AND label.status = 'pending' AND run.status = 'running'
      AND (label.next_retry_at IS NULL OR label.next_retry_at <= now())
    ORDER BY label.prediction_date, label.symbol LIMIT %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (run_id, limit))
      return [dict(row) for row in await cur.fetchall()]


async def claim_label(label_id: str) -> bool:
  query = """
    UPDATE model.historical_direction_labels AS label SET status = 'running', updated_at = now()
    WHERE label.label_id = %s AND label.status = 'pending'
      AND (label.next_retry_at IS NULL OR label.next_retry_at <= now())
      AND EXISTS (
        SELECT 1 FROM model.historical_direction_label_runs AS run
        WHERE run.run_id = label.run_id AND run.status = 'running'
      )
    RETURNING label.label_id
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (label_id,))
      return await cur.fetchone() is not None


async def get_input_snapshot(symbol: str, prediction_date: date) -> dict[str, Any]:
  query = """
    SELECT trade_date, open, high, low, close, volume, pct_chg
    FROM market.raw_daily_price WHERE stock_code = %s AND trade_date <= %s
    ORDER BY trade_date DESC LIMIT 60
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (symbol, prediction_date))
      bars = [dict(row) for row in await cur.fetchall()]
  return {
    "symbol": symbol,
    "data_cutoff": f"{prediction_date.isoformat()}T16:30:00+08:00",
    "daily_bars": _json_safe(list(reversed(bars))),
    "data_warnings": ["历史新闻与外围指数快照尚未进入标签输入，模型不得将缺失信息视为中性。"],
  }


async def save_prediction(label_id: str, snapshot: dict[str, Any], prediction: dict[str, Any]) -> None:
  query = """
    UPDATE model.historical_direction_labels SET input_snapshot = %s, predicted_regime = %s,
      predicted_direction = %s, predicted_label = %s, confidence = %s, evidence = %s,
      status = 'completed', next_retry_at = NULL, updated_at = now()
    WHERE label_id = %s AND status = 'running' AND EXISTS (
      SELECT 1 FROM model.historical_direction_label_runs AS run
      WHERE run.run_id = model.historical_direction_labels.run_id AND run.status = 'running'
    )
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (Json(snapshot), prediction["regime"], prediction["direction"], prediction["label"], prediction["confidence"], Json(prediction["evidence"]), label_id))


async def save_failure(label_id: str, reason: str) -> None:
  query = """
    UPDATE model.historical_direction_labels SET status = 'failed', retry_count = retry_count + 1,
      unresolved_reason = %s, next_retry_at = NULL, updated_at = now()
    WHERE label_id = %s AND status = 'running' AND EXISTS (
      SELECT 1 FROM model.historical_direction_label_runs AS run
      WHERE run.run_id = model.historical_direction_labels.run_id AND run.status = 'running'
    )
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (reason[:500], label_id))


async def schedule_timeout_retry(
  label_id: str,
  reason: str,
  delay_seconds: int,
  max_retries: int,
) -> dict[str, Any] | None:
  """Requeue one timed-out label when it still has automatic retries left."""

  query = """
    UPDATE model.historical_direction_labels AS label
    SET status = 'pending', retry_count = retry_count + 1,
      unresolved_reason = %s,
      next_retry_at = now() + (%s * interval '1 second'),
      updated_at = now()
    WHERE label.label_id = %s AND label.status = 'running'
      AND label.retry_count < %s
      AND EXISTS (
        SELECT 1 FROM model.historical_direction_label_runs AS run
        WHERE run.run_id = label.run_id AND run.status = 'running'
      )
    RETURNING retry_count, next_retry_at
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (reason[:500], delay_seconds, label_id, max_retries))
      row = await cur.fetchone()
      return dict(row) if row is not None else None


async def get_next_retry_at(run_id: str) -> datetime | None:
  """Return the earliest delayed retry that keeps a batch active."""

  query = """
    SELECT min(label.next_retry_at) AS next_retry_at
    FROM model.historical_direction_labels AS label
    JOIN model.historical_direction_label_runs AS run ON run.run_id = label.run_id
    WHERE label.run_id = %s AND label.status = 'pending' AND run.status = 'running'
      AND label.next_retry_at > now()
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (run_id,))
      row = await cur.fetchone()
      return row["next_retry_at"] if row and row["next_retry_at"] else None


async def list_labels_for_settlement(run_id: str) -> list[dict[str, Any]]:
  query = """
    SELECT label.label_id, label.symbol, label.target_date, label.predicted_label
    FROM model.historical_direction_labels AS label
    WHERE label.run_id = %s AND label.status = 'completed'
    ORDER BY label.target_date, label.symbol
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (run_id,))
      return [dict(row) for row in await cur.fetchall()]


async def get_settlement_bars(symbol: str, target_date: date, limit: int = 60) -> list[dict[str, Any]]:
  query = """
    SELECT trade_date, open, high, low, close
    FROM market.raw_daily_price
    WHERE stock_code = %s AND trade_date <= %s
    ORDER BY trade_date DESC LIMIT %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (symbol, target_date, limit))
      return [dict(row) for row in reversed(await cur.fetchall())]


async def save_settlement(
  label_id: str,
  actual_open: Decimal | None,
  actual_close: Decimal | None,
  actual_direction: str | None,
  actual_regime: str | None,
  actual_label: str | None,
  predicted_label: str | None,
  unresolved_reason: str | None,
) -> None:
  query = """
    WITH settled AS (
      UPDATE model.historical_direction_labels AS label
      SET actual_open = %s, actual_close = %s, actual_direction = %s, actual_regime = %s,
        actual_label = %s, is_correct = CASE
          WHEN %s::VARCHAR IS NULL OR %s::VARCHAR IS NULL THEN NULL ELSE %s::VARCHAR = %s::VARCHAR END,
        direction_correct = CASE
          WHEN %s::VARCHAR IS NULL OR %s::VARCHAR IS NULL THEN NULL ELSE label.predicted_direction = %s::VARCHAR END,
        regime_correct = CASE
          WHEN %s::VARCHAR IS NULL OR %s::VARCHAR IS NULL THEN NULL ELSE label.predicted_regime = %s::VARCHAR END,
        unresolved_reason = %s, updated_at = now()
      WHERE label.label_id = %s
        AND EXISTS (
          SELECT 1 FROM model.historical_direction_label_runs AS run
          WHERE run.run_id = label.run_id AND run.status = 'running'
        )
      RETURNING label.label_id, label.run_id, label.actual_label, label.is_correct
    )
    INSERT INTO model.historical_direction_label_attributions (
      label_id, run_id, status, analysis_snapshot
    )
    SELECT label_id, run_id, 'pending', '{}'::jsonb
    FROM settled
    WHERE actual_label IS NOT NULL AND is_correct = false
    ON CONFLICT (label_id) DO NOTHING
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(
        query,
        (
          actual_open, actual_close, actual_direction, actual_regime, actual_label,
          predicted_label, actual_label, predicted_label, actual_label,
          actual_direction, actual_direction, actual_direction,
          actual_regime, actual_regime, actual_regime,
          unresolved_reason, label_id,
        ),
      )


async def complete_run(run_id: str) -> None:
  query = """UPDATE model.historical_direction_label_runs SET status = 'completed', updated_at = now()
    WHERE run_id = %s AND status != 'cancelled'"""
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (run_id,))


async def is_run_active(run_id: str) -> bool:
  query = "SELECT 1 FROM model.historical_direction_label_runs WHERE run_id = %s AND status = 'running'"
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (run_id,))
      return await cur.fetchone() is not None


async def mark_running(run_id: str) -> None:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(
        "UPDATE model.historical_direction_label_runs SET status = 'running', updated_at = now() "
        "WHERE run_id = %s AND status != 'cancelled'",
        (run_id,),
      )


async def retry_failed(run_id: str) -> None:
  query = """UPDATE model.historical_direction_labels
    SET status = 'pending', retry_count = 0, unresolved_reason = NULL,
      next_retry_at = NULL, updated_at = now()
    WHERE run_id = %s AND status IN ('failed', 'running')"""
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (run_id,))


async def recover_active_runs() -> list[str]:
  """Resume persisted work after a backend restart interrupted background tasks."""

  recover_query = """
    UPDATE model.historical_direction_labels AS label
    SET status = 'pending', next_retry_at = NULL, updated_at = now()
    FROM model.historical_direction_label_runs AS run
    WHERE label.run_id = run.run_id AND run.status = 'running'
      AND label.status = 'running'
  """
  run_query = """
    SELECT run_id FROM model.historical_direction_label_runs
    WHERE status = 'running' AND EXISTS (
      SELECT 1 FROM model.historical_direction_labels AS label
      WHERE label.run_id = model.historical_direction_label_runs.run_id
        AND label.status = 'pending'
    )
    ORDER BY created_at
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(recover_query)
      await cur.execute(run_query)
      return [str(row["run_id"]) for row in await cur.fetchall()]


async def cancel_run(user_id: str, run_id: str) -> bool:
  """Cancel a run and prevent unclaimed labels from entering model generation."""

  update_run = """
    UPDATE model.historical_direction_label_runs
    SET status = 'cancelled', updated_at = now()
    WHERE run_id = %s AND user_id = %s AND status IN ('pending', 'running')
    RETURNING run_id
  """
  update_labels = """
    UPDATE model.historical_direction_labels
    SET status = 'unresolved', unresolved_reason = '用户取消批次', updated_at = now()
    WHERE run_id = %s AND status IN ('pending', 'running')
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(update_run, (run_id, user_id))
      if await cur.fetchone() is None:
        return False
      await cur.execute(update_labels, (run_id,))
  return True


async def backfill_attributions(user_id: str, run_id: str) -> int:
  """Create durable attribution work for every settled miss in one completed run."""

  query = """
    INSERT INTO model.historical_direction_label_attributions (
      label_id, run_id, status, analysis_snapshot
    )
    SELECT label.label_id, label.run_id, 'pending', '{}'::jsonb
    FROM model.historical_direction_labels AS label
    JOIN model.historical_direction_label_runs AS run ON run.run_id = label.run_id
    WHERE run.user_id = %s AND label.run_id = %s AND run.status = 'completed'
      AND label.status = 'completed' AND label.actual_label IS NOT NULL
      AND label.is_correct = false
    ON CONFLICT (label_id) DO NOTHING
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (user_id, run_id))
      return cur.rowcount


async def retry_attributions(user_id: str, run_id: str) -> int:
  """Requeue only terminal non-success attribution records in a completed run."""

  query = """
    UPDATE model.historical_direction_label_attributions AS attribution
    SET status = 'pending', error_reason = NULL, started_at = NULL, updated_at = now()
    FROM model.historical_direction_label_runs AS run
    WHERE attribution.run_id = run.run_id
      AND run.user_id = %s AND attribution.run_id = %s AND run.status = 'completed'
      AND attribution.status IN ('failed', 'unresolved')
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (user_id, run_id))
      return cur.rowcount


async def requeue_stale_attributions(stale_after_seconds: int) -> int:
  """Recover work interrupted by a process restart without touching completed facts."""

  query = """
    UPDATE model.historical_direction_label_attributions
    SET status = 'pending', started_at = NULL,
      error_reason = '归因任务超时后已自动恢复待处理', updated_at = now()
    WHERE status = 'running'
      AND updated_at < now() - make_interval(secs => %s)
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (stale_after_seconds,))
      return cur.rowcount


async def claim_pending_attributions(
  limit: int,
  run_id: str | None = None,
) -> list[str]:
  """Atomically claim pending work so concurrent workers cannot duplicate an LLM call."""

  query = """
    WITH candidates AS (
      SELECT attribution.attribution_id
      FROM model.historical_direction_label_attributions AS attribution
      JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
      WHERE attribution.status = 'pending' AND run.status = 'completed'
        AND (%s::UUID IS NULL OR attribution.run_id = %s::UUID)
      ORDER BY attribution.created_at ASC
      FOR UPDATE OF attribution SKIP LOCKED
      LIMIT %s
    )
    UPDATE model.historical_direction_label_attributions AS attribution
    SET status = 'running', started_at = now(), updated_at = now()
    FROM candidates
    WHERE attribution.attribution_id = candidates.attribution_id
    RETURNING attribution.attribution_id
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (run_id, run_id, limit))
      return [str(row["attribution_id"]) for row in await cur.fetchall()]


async def get_attribution_context(attribution_id: str) -> dict[str, Any] | None:
  """Read frozen prediction facts plus target-day OHLC needed for deterministic analysis."""

  query = """
    SELECT attribution.attribution_id, attribution.label_id, attribution.run_id,
      label.symbol, label.prediction_date, label.target_date,
      label.predicted_regime, label.predicted_direction, label.predicted_label,
      label.actual_regime, label.actual_direction, label.actual_label,
      label.is_correct, label.direction_correct, label.regime_correct,
      label.evidence AS prediction_evidence, label.input_snapshot,
      target.open AS target_open, target.high AS target_high, target.low AS target_low,
      target.close AS target_close, target.pre_close AS target_previous_close,
      run.user_id, run.model_version, run.prompt_version
    FROM model.historical_direction_label_attributions AS attribution
    JOIN model.historical_direction_labels AS label ON label.label_id = attribution.label_id
    JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
    LEFT JOIN market.raw_daily_price AS target
      ON target.stock_code = label.symbol AND target.trade_date = label.target_date
    WHERE attribution.attribution_id = %s AND attribution.status = 'running'
      AND run.status = 'completed'
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (attribution_id,))
      row = await cur.fetchone()
  return dict(row) if row else None


async def get_pre_target_bars(symbol: str, target_date: date, limit: int = 20) -> list[dict[str, Any]]:
  query = """
    SELECT trade_date, open, high, low, close, pre_close
    FROM market.raw_daily_price
    WHERE stock_code = %s AND trade_date < %s
    ORDER BY trade_date DESC LIMIT %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (symbol, target_date, limit))
      return _json_safe([dict(row) for row in await cur.fetchall()])


async def complete_attribution(
  attribution_id: str,
  analysis_snapshot: dict[str, Any],
  analysis: dict[str, Any],
) -> bool:
  query = """
    UPDATE model.historical_direction_label_attributions
    SET status = %s, primary_category = %s, secondary_categories = %s,
      summary = %s, evidence = %s, recommended_action = %s, confidence = %s,
      analysis_snapshot = %s, model_version = %s, prompt_version = %s,
      error_reason = NULL, completed_at = now(), updated_at = now()
    WHERE attribution_id = %s AND status = 'running'
    RETURNING attribution_id
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(
        query,
        (
          "unresolved" if analysis["primary_category"] == "NO_CLEAR_CAUSE" else "completed",
          analysis["primary_category"], Json(analysis["secondary_categories"]),
          analysis["summary"], Json(analysis["evidence"]), analysis["recommended_action"],
          analysis["confidence"], Json(analysis_snapshot), analysis_snapshot["model_version"],
          analysis_snapshot["prompt_version"], attribution_id,
        ),
      )
      return await cur.fetchone() is not None


async def fail_attribution(attribution_id: str, reason: str) -> bool:
  query = """
    UPDATE model.historical_direction_label_attributions
    SET status = 'failed', retry_count = retry_count + 1, error_reason = %s,
      updated_at = now()
    WHERE attribution_id = %s AND status = 'running'
    RETURNING attribution_id
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.execute(query, (reason[:500], attribution_id))
      return await cur.fetchone() is not None


async def list_attributions(user_id: str, run_id: str, limit: int = 500) -> list[dict[str, Any]]:
  query = """
    SELECT attribution.*, label.symbol, label.prediction_date, label.target_date,
      label.predicted_label, label.actual_label, label.direction_correct, label.regime_correct
    FROM model.historical_direction_label_attributions AS attribution
    JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
    JOIN model.historical_direction_labels AS label ON label.label_id = attribution.label_id
    WHERE run.user_id = %s AND attribution.run_id = %s
    ORDER BY label.target_date DESC, label.symbol ASC LIMIT %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (user_id, run_id, limit))
      return [_json_safe(dict(row)) for row in await cur.fetchall()]


async def get_attribution(user_id: str, label_id: str) -> dict[str, Any] | None:
  query = """
    SELECT attribution.*, label.symbol, label.prediction_date, label.target_date,
      label.predicted_label, label.actual_label, label.direction_correct, label.regime_correct
    FROM model.historical_direction_label_attributions AS attribution
    JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
    JOIN model.historical_direction_labels AS label ON label.label_id = attribution.label_id
    WHERE run.user_id = %s AND attribution.label_id = %s
  """
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (user_id, label_id))
      row = await cur.fetchone()
  return _json_safe(dict(row)) if row else None


async def attribution_summary(user_id: str, run_id: str | None = None) -> dict[str, Any]:
  filters = "run.user_id = %s AND (%s::UUID IS NULL OR attribution.run_id = %s::UUID)"
  summary_query = f"""
    SELECT
      COUNT(*) AS total_count,
      COUNT(*) FILTER (WHERE attribution.status = 'completed') AS completed_count,
      COUNT(*) FILTER (WHERE attribution.status = 'pending') AS pending_count,
      COUNT(*) FILTER (WHERE attribution.status = 'running') AS running_count,
      COUNT(*) FILTER (WHERE attribution.status = 'failed') AS failed_count,
      COUNT(*) FILTER (WHERE attribution.status = 'unresolved') AS unresolved_count
    FROM model.historical_direction_label_attributions AS attribution
    JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
    WHERE {filters}
  """
  category_query = f"""
    SELECT attribution.primary_category AS category, COUNT(*) AS count
    FROM model.historical_direction_label_attributions AS attribution
    JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
    WHERE {filters} AND attribution.status = 'completed'
    GROUP BY attribution.primary_category ORDER BY count DESC, category ASC
  """
  parameters = (user_id, run_id, run_id)
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(summary_query, parameters)
      summary = _json_safe(dict(await cur.fetchone()))
      await cur.execute(category_query, parameters)
      categories = _json_safe([dict(row) for row in await cur.fetchall()])
  return {**summary, "categories": categories}


async def attribution_dashboard(user_id: str) -> dict[str, Any]:
  """Aggregate only persisted historical-label attribution facts for the dashboard."""

  base_filter = "run.user_id = %s"
  queries = {
    "summary": f"""
      SELECT COUNT(*) AS total_count,
        COUNT(*) FILTER (WHERE attribution.status = 'completed') AS completed_count,
        COUNT(*) FILTER (WHERE attribution.status IN ('pending', 'running')) AS pending_count,
        COUNT(*) FILTER (WHERE attribution.status = 'failed') AS failed_count,
        COUNT(*) FILTER (WHERE attribution.status = 'unresolved') AS unresolved_count
      FROM model.historical_direction_label_attributions AS attribution
      JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
      WHERE {base_filter}
    """,
    "categories": f"""
      SELECT attribution.primary_category AS category, COUNT(*) AS count
      FROM model.historical_direction_label_attributions AS attribution
      JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
      WHERE {base_filter} AND attribution.status = 'completed'
      GROUP BY attribution.primary_category ORDER BY count DESC, category ASC
    """,
    "symbols": f"""
      SELECT label.symbol, COUNT(*) AS count
      FROM model.historical_direction_label_attributions AS attribution
      JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
      JOIN model.historical_direction_labels AS label ON label.label_id = attribution.label_id
      WHERE {base_filter} AND attribution.status = 'completed'
      GROUP BY label.symbol ORDER BY count DESC, label.symbol ASC LIMIT 10
    """,
    "months": f"""
      SELECT to_char(date_trunc('month', label.target_date), 'YYYY-MM') AS month, COUNT(*) AS count
      FROM model.historical_direction_label_attributions AS attribution
      JOIN model.historical_direction_label_runs AS run ON run.run_id = attribution.run_id
      JOIN model.historical_direction_labels AS label ON label.label_id = attribution.label_id
      WHERE {base_filter} AND attribution.status = 'completed'
      GROUP BY date_trunc('month', label.target_date) ORDER BY month DESC LIMIT 12
    """,
  }
  result: dict[str, Any] = {}
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      for key, query in queries.items():
        await cur.execute(query, (user_id,))
        rows = [dict(row) for row in await cur.fetchall()]
        result[key] = _json_safe(rows[0]) if key == "summary" and rows else _json_safe(rows)
  return {**result.get("summary", {}), "categories": result.get("categories", []),
          "symbols": result.get("symbols", []), "months": result.get("months", [])}


_EXPAND_LABELS_SQL = """
  INSERT INTO model.historical_direction_labels (run_id, symbol, prediction_date, target_date, status)
  SELECT %(run_id)s, stock.stock_code, calendar.trade_date, target.trade_date, 'pending'
  FROM unnest(%(symbols)s::text[]) AS stock(stock_code)
  CROSS JOIN market.dim_trade_calendar AS calendar
  JOIN LATERAL (
    SELECT trade_date FROM market.dim_trade_calendar
    WHERE is_open AND trade_date > calendar.trade_date ORDER BY trade_date LIMIT 1
  ) AS target ON true
  WHERE calendar.is_open AND calendar.trade_date BETWEEN %(start_date)s AND %(end_date)s
  ON CONFLICT (run_id, symbol, prediction_date) DO NOTHING
"""
