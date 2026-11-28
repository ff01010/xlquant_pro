"""Persistence boundary for immutable stock-selection snapshots."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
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
from src.server.services.stock_selection_event_study import (
  EventOutcome,
  HORIZONS,
  OutcomeBar,
  PositionValuation,
  settle_outcomes,
)
from src.server.services.stock_selection_position_lifecycle import (
  PositionOutcomeDecision,
  SignalOutcomeSet,
  select_position_outcomes,
)
from src.server.services.trend_strength_strategy import (
  StockHistory,
  TrendBar,
  TrendEvaluation,
  TrendStrengthStrategy,
)


@dataclass
class _OutcomeSignalState:
  run_id: str
  stock_code: str
  signal_date: date
  signal_status: str
  outcomes: dict[int, EventOutcome] = field(default_factory=dict)


class StockSelectionRepository:
  """Keep database access separate from deterministic strategy logic."""

  def __init__(self) -> None:
    self._kwargs = {
      "host": ASHARE_DB_HOST,
      "port": ASHARE_DB_PORT,
      "dbname": ASHARE_DB_NAME,
      "user": ASHARE_DB_USER,
      "password": ASHARE_DB_PASSWORD,
      "row_factory": dict_row,
    }

  async def load_histories(self, trade_date: date) -> list[StockHistory]:
    rows = await self._fetchall(_HISTORY_SQL, (trade_date,))
    grouped: dict[str, list[TrendBar]] = {}
    metadata: dict[str, dict[str, Any]] = {}
    for row in rows:
      code = str(row["stock_code"])
      metadata[code] = row
      if row["trade_date"] is not None:
        grouped.setdefault(code, []).append(TrendBar(
          row["trade_date"], row["open"], row["high"], row["low"], row["close"],
          row["pre_close"], row["volume"], row["amount"], bool(row["is_suspended"]),
          tuple(str(status) for status in row["risk_warning_statuses"] or ()),
        ))
    return [StockHistory(code, row["stock_name"], row["board"], row["industry"], tuple(grouped.get(code, []))) for code, row in metadata.items()]

  async def load_hs300(self, trade_date: date) -> tuple[TrendBar, ...]:
    rows = await self._fetchall(_HS300_SQL, (trade_date,))
    return tuple(TrendBar(row["trade_date"], row["open"], row["high"], row["low"], row["close"], row["pre_close"], row["volume"], row["amount"], False) for row in reversed(rows))

  async def completed_run(self, trade_date: date) -> str | None:
    rows = await self._fetchall("SELECT run_id FROM model.stock_selection_run WHERE strategy_key='trend_strength' AND strategy_version=%s AND trade_date=%s AND status='completed'", (TrendStrengthStrategy.version, trade_date))
    return str(rows[0]["run_id"]) if rows else None

  async def completed_runs_for_version(
    self, strategy_version: str, as_of: date,
  ) -> list[dict[str, Any]]:
    return await self._fetchall(
      """SELECT DISTINCT ON (trade_date) run_id,trade_date
      FROM model.stock_selection_run
      WHERE strategy_key='trend_strength' AND strategy_version=%s
        AND status='completed' AND trade_date<=%s
      ORDER BY trade_date,completed_at DESC NULLS LAST,started_at DESC,run_id DESC""",
      (strategy_version, as_of),
    )

  async def watch_replay_required(
    self, strategy_version: str, as_of: date,
  ) -> bool:
    rows = await self._fetchall(
      _WATCH_REPLAY_REQUIRED_SQL,
      (
        strategy_version, as_of, strategy_version,
        strategy_version, strategy_version,
      ),
    )
    return bool(rows[0]["required"])

  async def daily_review_runs_needing_sync(
    self, strategy_version: str, as_of: date,
  ) -> list[dict[str, Any]]:
    return await self._fetchall(
      _DAILY_REVIEW_RUNS_NEEDING_SYNC_SQL,
      (strategy_version, as_of),
    )

  async def snapshot_dates_missing_current(self, as_of: date) -> list[date]:
    rows = await self._fetchall(
      """WITH version_bound AS (
        SELECT strategy_version,MIN(trade_date) AS first_trade_date
        FROM model.stock_selection_run
        WHERE strategy_key='trend_strength' AND status='completed'
          AND strategy_version<>%s
          AND trade_date<=%s
        GROUP BY strategy_version
      ), source_bound AS (
        SELECT MAX(first_trade_date) AS first_trade_date FROM version_bound
      ), rebuild_bound AS (
        SELECT COALESCE((
          SELECT calendar.trade_date
          FROM market.dim_trade_calendar AS calendar
          JOIN source_bound ON calendar.trade_date<=source_bound.first_trade_date
          WHERE calendar.is_open
          ORDER BY calendar.trade_date DESC OFFSET 20 LIMIT 1
        ),source_bound.first_trade_date) AS first_trade_date
        FROM source_bound
      )
      SELECT calendar.trade_date
      FROM market.dim_trade_calendar AS calendar
      CROSS JOIN rebuild_bound
      WHERE calendar.is_open
        AND calendar.trade_date BETWEEN rebuild_bound.first_trade_date AND %s
        AND NOT EXISTS (
          SELECT 1 FROM model.stock_selection_run AS current
          WHERE current.strategy_key='trend_strength'
            AND current.strategy_version=%s
            AND current.trade_date=calendar.trade_date
            AND current.status='completed'
        )
      ORDER BY calendar.trade_date""",
      (TrendStrengthStrategy.version, as_of, as_of, TrendStrengthStrategy.version),
    )
    return [row["trade_date"] for row in rows]

  async def revalidate_simulated_entries(self, strategy_version: str) -> dict[str, int]:
    rows = await self._write(
      """WITH validation_source AS (
        SELECT entry.entry_id,
          entry.trigger_date AS validation_date,
          entry.entry_rule LIKE 'breakout_retest%%' AS is_retest,
          CASE
            WHEN entry.entry_rule LIKE 'pullback%%' THEN 'PULLBACK'
            WHEN entry.entry_rule LIKE 'breakout%%' THEN 'BREAKOUT'
            ELSE NULL END AS required_signal
        FROM model.stock_selection_simulated_entry AS entry
      ), validation AS (
        SELECT source.entry_id,NOT source.is_retest AND EXISTS (
          SELECT 1
          FROM model.stock_selection_run AS run
          JOIN model.stock_selection_result AS result ON result.run_id=run.run_id
          JOIN model.stock_selection_event_outcome AS outcome
            ON outcome.run_id=run.run_id AND outcome.stock_code=result.stock_code
            AND outcome.horizon_days=20 AND outcome.status<>'suppressed'
          WHERE run.strategy_key='trend_strength'
            AND run.strategy_version=%s
            AND run.status='completed'
            AND run.run_id=entry.source_run_id
            AND run.trade_date=source.validation_date
            AND result.stock_code=entry.stock_code
            AND result.candidate
            AND (source.required_signal IS NULL OR result.signal_status=source.required_signal)
        ) AS is_valid
        FROM validation_source AS source
        JOIN model.stock_selection_simulated_entry AS entry USING (entry_id)
      )
      UPDATE model.stock_selection_simulated_entry AS entry
      SET strategy_valid=validation.is_valid,
        strategy_validation_reason=CASE WHEN validation.is_valid THEN NULL
          ELSE %s END,
        strategy_validated_version=%s,
        strategy_validated_at=CURRENT_TIMESTAMP
      FROM validation WHERE validation.entry_id=entry.entry_id
      RETURNING entry.strategy_valid""",
      (strategy_version, f"{strategy_version}_platform_rule_excluded", strategy_version),
    )
    return {
      "total": len(rows),
      "valid": sum(bool(row["strategy_valid"]) for row in rows),
      "excluded": sum(not bool(row["strategy_valid"]) for row in rows),
    }

  async def invalid_active_watches(self, strategy_version: str) -> list[dict[str, Any]]:
    return await self._fetchall(
      """SELECT watch.*
      FROM model.stock_selection_watch AS watch
      WHERE NOT EXISTS (
        SELECT 1
        FROM model.stock_selection_run AS run
        JOIN model.stock_selection_result AS result ON result.run_id=run.run_id
        WHERE run.strategy_key='trend_strength'
          AND run.strategy_version=%s
          AND run.status='completed'
          AND run.trade_date=watch.source_date
          AND result.stock_code=watch.stock_code
          AND result.candidate
      )""",
      (strategy_version,),
    )

  async def st_sync_health(self, trade_date: date) -> dict[str, Any]:
    rows = await self._fetchall(_ST_SYNC_HEALTH_SQL, (trade_date,))
    return rows[0]

  async def daily_price_health(self, trade_date: date) -> dict[str, Any]:
    rows = await self._fetchall(_DAILY_PRICE_HEALTH_SQL, (trade_date,))
    return rows[0]

  async def create_run(self, trade_date: date, health: dict[str, Any], parameters: dict[str, Any]) -> str:
    serialized_health = json.loads(json.dumps(health, default=str))
    serialized_parameters = json.loads(json.dumps(parameters, default=str))
    rows = await self._write("""INSERT INTO model.stock_selection_run (strategy_key,strategy_version,trade_date,attempt_no,status,input_health,parameters)
      SELECT 'trend_strength',%s,%s,COALESCE(MAX(attempt_no),0)+1,'running',%s,%s FROM model.stock_selection_run
      WHERE strategy_key='trend_strength' AND strategy_version=%s AND trade_date=%s RETURNING run_id""", (TrendStrengthStrategy.version, trade_date, Json(serialized_health), Json(serialized_parameters), TrendStrengthStrategy.version, trade_date))
    return str(rows[0]["run_id"])

  async def persist(self, run_id: str, evaluations: list[TrendEvaluation]) -> None:
    rows = [(run_id, item.stock_code, item.eligible, item.candidate, Json(list(item.exclusion_reasons)), item.signal_status, item.total_score, item.rank, Json(item.score_breakdown), Json(item.metrics), Json(item.industry_snapshot), item.risk_level, Json(list(item.risk_flags))) for item in evaluations]
    await self._write_many("""INSERT INTO model.stock_selection_result (run_id,stock_code,eligible,candidate,exclusion_reasons,signal_status,total_score,rank,score_breakdown,metrics,industry_snapshot,risk_level,risk_flags)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", rows)

  async def complete(self, run_id: str, evaluations: list[TrendEvaluation]) -> None:
    eligible = sum(item.eligible for item in evaluations)
    candidates = sum(item.candidate for item in evaluations)
    await self._write("UPDATE model.stock_selection_run SET status='completed',completed_at=CURRENT_TIMESTAMP,universe_count=%s,eligible_count=%s,candidate_count=%s WHERE run_id=%s", (len(evaluations), eligible, candidates, run_id))

  async def fail(self, run_id: str, error: Exception) -> None:
    await self._write(
      """UPDATE model.stock_selection_run
      SET status='failed',completed_at=CURRENT_TIMESTAMP,failure_reason=%s
      WHERE run_id=%s AND status='running'""",
      (str(error)[:2000], run_id),
    )

  async def latest(self) -> dict[str, Any] | None:
    rows = await self._fetchall(
      """SELECT * FROM model.stock_selection_run
      WHERE strategy_key='trend_strength' AND status='completed'
      ORDER BY trade_date DESC,completed_at DESC NULLS LAST,started_at DESC,run_id DESC
      LIMIT 1""",
      (),
    )
    return rows[0] if rows else None

  async def snapshot(self, trade_date: date | None) -> dict[str, Any] | None:
    if trade_date is None:
      return await self.latest()
    rows = await self._fetchall(
      """SELECT * FROM model.stock_selection_run
        WHERE strategy_key='trend_strength' AND status='completed' AND trade_date=%s
        ORDER BY completed_at DESC NULLS LAST,started_at DESC,run_id DESC LIMIT 1""",
      (trade_date,),
    )
    return rows[0] if rows else None

  async def snapshots(self, limit: int) -> list[dict[str, Any]]:
    return await self._fetchall(
      """SELECT DISTINCT ON (trade_date)
        run_id,trade_date,completed_at,universe_count,eligible_count,candidate_count
        FROM model.stock_selection_run
        WHERE strategy_key='trend_strength' AND status='completed'
        ORDER BY trade_date DESC,completed_at DESC NULLS LAST,started_at DESC,run_id DESC
        LIMIT %s""",
      (limit,),
    )

  async def results(self, run_id: str, candidate_only: bool, limit: int) -> list[dict[str, Any]]:
    return await self._fetchall("""SELECT r.*,s.stock_name,s.industry FROM model.stock_selection_result r JOIN market.dim_stock s ON s.stock_code=r.stock_code WHERE r.run_id=%s AND (%s=false OR r.candidate) ORDER BY r.rank NULLS LAST,r.stock_code LIMIT %s""", (run_id, candidate_only, limit))

  async def watch_candidates(self, run_id: str) -> list[dict[str, Any]]:
    return await self._fetchall(
      """SELECT stock_code,signal_status,total_score,metrics
      FROM model.stock_selection_result
      WHERE run_id=%s AND candidate
      ORDER BY rank""",
      (run_id,),
    )

  async def active_watches(self) -> list[dict[str, Any]]:
    return await self._fetchall(_ACTIVE_WATCHES_SQL, ())

  async def active_watch(self, watch_id: str) -> dict[str, Any] | None:
    rows = await self._fetchall(_ACTIVE_WATCH_SQL, (watch_id,))
    return rows[0] if rows else None

  async def watch_history(self, stock_code: str, limit: int) -> list[dict[str, Any]]:
    return await self._fetchall(_WATCH_HISTORY_SQL, (stock_code, limit))

  async def watch_bars(self, stock_code: str, trade_date: date) -> list[dict[str, Any]]:
    return await self._fetchall(_WATCH_BARS_SQL, (stock_code, trade_date))

  async def trade_day_offset(self, start_date: date, offset: int) -> date:
    rows = await self._fetchall(_TRADE_DAY_OFFSET_SQL, (start_date, offset))
    if not rows:
      raise RuntimeError(f"Cannot resolve trade-day offset for {start_date}")
    return rows[0]["trade_date"]

  async def trade_day_age(self, start_date: date, trade_date: date) -> int:
    rows = await self._fetchall(_TRADE_DAY_AGE_SQL, (start_date, trade_date))
    return int(rows[0]["age_days"])

  async def record_watch_observation(
    self,
    watch: dict[str, Any],
    trade_date: date,
    state: str,
    is_candidate: bool,
    signal_status: str | None,
    observation: dict[str, Any],
  ) -> None:
    age_days = await self.trade_day_age(watch["source_date"], trade_date)
    await self._write(
      """INSERT INTO model.stock_selection_watch_observation (
        watch_id,stock_code,trade_date,state,age_days,is_candidate,signal_status,observation
      ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT (watch_id,trade_date) DO UPDATE SET
        state=EXCLUDED.state,age_days=EXCLUDED.age_days,is_candidate=EXCLUDED.is_candidate,
        signal_status=EXCLUDED.signal_status,observation=EXCLUDED.observation""",
      (
        watch["watch_id"], watch["stock_code"], trade_date, state, age_days,
        is_candidate, signal_status, _json(observation),
      ),
    )

  async def create_watch(
    self,
    stock_code: str,
    source_run_id: str,
    source_date: date,
    state: str,
    expire_date: date,
    snapshot: dict[str, Any],
  ) -> None:
    breakout_level = _breakout_level(state, snapshot)
    await self._write(
      """INSERT INTO model.stock_selection_watch (
        stock_code,source_run_id,source_date,state,state_date,last_candidate_date,
        breakout_date,breakout_level,expire_date,latest_snapshot
      ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
      (
        stock_code, source_run_id, source_date, state, source_date, source_date,
        source_date if state == "BREAKOUT" else None, breakout_level,
        expire_date, _json(snapshot),
      ),
    )

  async def touch_watch(
    self, watch_id: str, run_id: str, trade_date: date, snapshot: dict[str, Any]
  ) -> None:
    await self._write(
      """UPDATE model.stock_selection_watch
      SET last_candidate_date=%s,latest_snapshot=%s,updated_at=CURRENT_TIMESTAMP
      WHERE watch_id=%s""",
      (trade_date, _json({**snapshot, "last_candidate_run_id": run_id}), watch_id),
    )

  async def refresh_watch(self, watch_id: str, snapshot: dict[str, Any]) -> None:
    await self._write(
      """UPDATE model.stock_selection_watch
      SET latest_snapshot=%s,updated_at=CURRENT_TIMESTAMP WHERE watch_id=%s""",
      (_json(snapshot), watch_id),
    )

  async def transition_watch_breakout(
    self,
    watch_id: str,
    trade_date: date,
    breakout_level: float,
    expire_date: date,
    snapshot: dict[str, Any],
  ) -> None:
    await self._write(
      """UPDATE model.stock_selection_watch
      SET state='BREAKOUT',state_date=%s,breakout_date=%s,breakout_level=%s,
        expire_date=%s,latest_snapshot=%s,updated_at=CURRENT_TIMESTAMP
      WHERE watch_id=%s AND state='WAIT'""",
      (trade_date, trade_date, breakout_level, expire_date, _json(snapshot), watch_id),
    )

  async def close_watch(
    self,
    watch: dict[str, Any],
    end_date: date,
    end_reason: str,
    end_detail: str | None,
    ended_by: str,
    final_snapshot: dict[str, Any] | None = None,
  ) -> None:
    snapshot = final_snapshot or watch["latest_snapshot"]
    await self._write(
      """WITH moved AS (
        DELETE FROM model.stock_selection_watch WHERE watch_id=%s RETURNING *
      ) INSERT INTO model.stock_selection_watch_history (
        watch_id,stock_code,source_run_id,source_date,breakout_date,breakout_level,
        end_date,end_reason,end_detail,final_snapshot,ended_by
      ) SELECT watch_id,stock_code,source_run_id,source_date,breakout_date,breakout_level,
        %s,%s,%s,%s,%s FROM moved
      ON CONFLICT (watch_id) DO NOTHING""",
      (watch["watch_id"], end_date, end_reason, end_detail, _json(snapshot), ended_by),
    )

  async def settle_event_outcomes(self, as_of: date) -> int:
    decisions, existing_statuses = await self._event_outcome_decisions(as_of)
    changed = 0
    for decision in decisions:
      key = (
        decision.signal.run_id,
        decision.signal.stock_code,
        decision.outcome.horizon_days,
      )
      if existing_statuses.get(key) not in {None, "pending"}:
        continue
      await self._upsert_event_outcome(
        decision.signal.run_id,
        decision.signal.stock_code,
        decision.signal.signal_date,
        decision.outcome,
      )
      changed += 1
    return changed

  async def rebuild_event_outcomes(self, as_of: date) -> dict[str, int]:
    decisions, _ = await self._event_outcome_decisions(as_of)
    values = [_event_outcome_values(decision) for decision in decisions]
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.transaction():
        async with connection.cursor() as cursor:
          await cursor.execute(
            """DELETE FROM model.stock_selection_event_outcome
            WHERE run_id IN (SELECT run_id FROM model.stock_selection_run
              WHERE strategy_key='trend_strength')"""
          )
          await cursor.executemany(_EVENT_OUTCOME_REBUILD_INSERT_SQL, values)
    return {
      "total": len(decisions),
      "completed": sum(item.outcome.status == "completed" for item in decisions),
      "pending": sum(item.outcome.status == "pending" for item in decisions),
      "skipped": sum(item.outcome.status == "skipped" for item in decisions),
      "suppressed": sum(item.outcome.status == "suppressed" for item in decisions),
    }

  async def _event_outcome_decisions(
    self,
    as_of: date,
  ) -> tuple[
    tuple[PositionOutcomeDecision, ...],
    dict[tuple[str, str, int], str],
  ]:
    rows = await self._fetchall(_OUTCOME_SIGNAL_EVENTS_SQL, (as_of,))
    states = _group_outcome_signal_rows(rows)
    signals: list[SignalOutcomeSet] = []
    existing_statuses: dict[tuple[str, str, int], str] = {}
    for state in states:
      calculated = await self._calculate_missing_outcomes(state, as_of)
      outcomes = tuple(
        state.outcomes.get(horizon, calculated[horizon])
        if state.outcomes.get(horizon, calculated[horizon]).status != "pending"
        else calculated[horizon]
        for horizon in HORIZONS
      )
      signals.append(SignalOutcomeSet(
        state.run_id, state.stock_code, state.signal_date, state.signal_status, outcomes,
      ))
      for horizon, outcome in state.outcomes.items():
        existing_statuses[(state.run_id, state.stock_code, horizon)] = outcome.status
    return select_position_outcomes(signals), existing_statuses

  async def _calculate_missing_outcomes(
    self,
    state: _OutcomeSignalState,
    as_of: date,
  ) -> dict[int, EventOutcome]:
    if all(
      horizon in state.outcomes and state.outcomes[horizon].status != "pending"
      for horizon in HORIZONS
    ):
      return state.outcomes
    stock_bars = await self._event_bars(
      _STOCK_EVENT_BARS_SQL,
      (state.stock_code, state.signal_date, as_of),
    )
    benchmark_bars = await self._event_bars(
      _INDEX_EVENT_BARS_SQL,
      (state.signal_date, as_of),
    )
    return {outcome.horizon_days: outcome for outcome in settle_outcomes(
      stock_bars,
      benchmark_bars,
    )}

  async def event_study_summary(self) -> list[dict[str, Any]]:
    return await self._fetchall(_EVENT_STUDY_SUMMARY_SQL, ())

  async def event_outcome_history(
    self,
    horizon_days: int,
    limit: int,
    offset: int,
  ) -> tuple[list[dict[str, Any]], int]:
    rows = await self._fetchall(
      _EVENT_OUTCOME_HISTORY_SQL,
      (horizon_days, limit, offset),
    )
    total = int(rows[0]["total_count"]) if rows else 0
    for row in rows:
      row.pop("total_count", None)
    return rows, total

  async def research_status(self) -> dict[str, Any]:
    latest_run = await self.latest()
    outcomes: list[dict[str, Any]] = []
    if latest_run is not None:
      outcomes = await self._fetchall(_OUTCOME_STATUS_SQL, ())
    runs = await self._fetchall(_LATEST_STAGE_B_RUNS_SQL, ())
    platform = next((row for row in runs if row["study_key"] == "trend_strength_parameter_platform"), None)
    parameter = None if platform is None else await self._fetchall(_PARAMETER_STATUS_SQL, (platform["research_run_id"],))
    return {
      "正式信号": {
        "信号日": None if latest_run is None else latest_run["trade_date"],
        "结算进度": outcomes,
      },
      "阶段B研究": runs,
      "参数平台": {
        "研究运行": platform,
        "候选阈值": parameter or [],
        "升级门槛": "至少 4/5 个未见测试窗口为正；仅供人工复核，不自动修改策略参数。",
      },
    }

  async def latest_factor_study(self, study_key: str | None = None) -> dict[str, Any] | None:
    runs = await self._fetchall(
      """SELECT * FROM model.stock_selection_research_run
      WHERE status='completed' AND (%s::text IS NULL OR study_key=%s::text)
      ORDER BY completed_at DESC LIMIT 1""",
      (study_key, study_key),
    )
    if not runs:
      return None
    run = runs[0]
    run["results"] = await self._fetchall(
      """SELECT factor_key,bucket_label,horizon_days,sample_count,
        average_stock_return,median_stock_return,stock_win_rate,
        average_excess_return,median_excess_return,excess_win_rate,
        average_mfe,average_mae,worst_decile_excess_return,
        pending_count,skipped_count
      FROM model.stock_selection_factor_result
      WHERE research_run_id=%s
      ORDER BY horizon_days,factor_key,bucket_label""",
      (run["research_run_id"],),
    )
    run["rank_ic"] = await self._fetchall(
      """SELECT horizon_days,sample_days,average_daily_sample,average_rank_ic,
        median_rank_ic,positive_rank_ic_rate
      FROM model.stock_selection_rank_ic_summary
      WHERE research_run_id=%s
      ORDER BY horizon_days""",
      (run["research_run_id"],),
    )
    return run

  async def daily_review(self, source_run_id: str) -> dict[str, Any] | None:
    rows = await self._fetchall(
      "SELECT * FROM model.stock_selection_daily_review WHERE source_run_id=%s",
      (source_run_id,),
    )
    return rows[0] if rows else None

  async def create_daily_review(self, source_run_id: str, trade_date: date) -> dict[str, Any]:
    review = await self.daily_review(source_run_id)
    if review is not None:
      return review
    existing = await self._fetchall(
      "SELECT * FROM model.stock_selection_daily_review WHERE trade_date=%s",
      (trade_date,),
    )
    if existing:
      review = existing[0]
      if str(review["source_run_id"]) == source_run_id:
        return review
      rows = await self._write(
        """WITH target AS (
          SELECT * FROM model.stock_selection_daily_review WHERE review_id=%s
        ), deleted_variants AS (
          DELETE FROM model.stock_selection_parameter_variant_signal AS signal
          USING target WHERE signal.research_run_id=target.research_run_id
        ), deleted_features AS (
          DELETE FROM model.stock_selection_research_feature_snapshot AS feature
          USING target WHERE feature.research_run_id=target.research_run_id
        ), reset_research AS (
          UPDATE model.stock_selection_research_run AS research
          SET status='running',completed_at=NULL,failure_reason=NULL,
            methodology=jsonb_set(research.methodology,'{source_run_id}',to_jsonb(%s::text),true)
          FROM target WHERE research.research_run_id=target.research_run_id
        )
        UPDATE model.stock_selection_daily_review AS review
        SET source_run_id=%s,status='running',summary='{}'::jsonb,
          failure_reason=NULL,completed_at=NULL
        FROM target WHERE review.review_id=target.review_id RETURNING review.*""",
        (review["review_id"], source_run_id, source_run_id),
      )
      return rows[0]
    rows = await self._write(
      """WITH research AS (
        INSERT INTO model.stock_selection_research_run
          (study_key,study_version,status,observation_start,observation_end,methodology,limitations)
        VALUES ('trend_strength_daily_shadow','v1.1-shadow','running',%s,%s,%s,%s)
        RETURNING research_run_id
      ) INSERT INTO model.stock_selection_daily_review
        (source_run_id,research_run_id,trade_date,status)
      SELECT %s,research_run_id,%s,'running' FROM research RETURNING *""",
      (
        trade_date, trade_date,
        _json({"source_run_id": source_run_id, "data_stage": "daily_shadow"}),
        _json(["每日影子运行不构成正式参数校准。"]),
        source_run_id, trade_date,
      ),
    )
    return rows[0]

  async def snapshot_review_features(self, review: dict[str, Any]) -> list[dict[str, Any]]:
    await self._write(
      """INSERT INTO model.stock_selection_research_feature_snapshot
        (research_run_id,stock_code,trade_date,base_eligible,baseline_candidate,signal_status,
         total_score,risk_level,metrics,exclusion_reasons)
      SELECT %s,result.stock_code,%s,result.eligible,result.candidate,result.signal_status,
        result.total_score,result.risk_level,result.metrics,result.exclusion_reasons
      FROM model.stock_selection_result AS result WHERE result.run_id=%s
      ON CONFLICT (research_run_id,stock_code,trade_date) DO NOTHING""",
      (review["research_run_id"], review["trade_date"], review["source_run_id"]),
    )
    return await self._fetchall(
      """SELECT * FROM model.stock_selection_research_feature_snapshot
      WHERE research_run_id=%s AND trade_date=%s""",
      (review["research_run_id"], review["trade_date"]),
    )

  async def persist_variant_signals(
    self, research_run_id: str, rows: list[tuple[str, str, date, bool, str | None, list[str]]]
  ) -> None:
    values = [
      (research_run_id, variant, code, trade_date, candidate, status, Json(reasons))
      for variant, code, trade_date, candidate, status, reasons in rows
    ]
    await self._write_many(
      """INSERT INTO model.stock_selection_parameter_variant_signal
        (research_run_id,variant_key,stock_code,trade_date,candidate,signal_status,exclusion_reasons)
      VALUES (%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT (research_run_id,variant_key,stock_code,trade_date) DO NOTHING""",
      values,
    )

  async def create_simulated_entries(
    self,
    rows: list[tuple[str, str, str, date, date, str, str, dict[str, Any]]],
  ) -> None:
    values = [
      (
        code, code, basis, _json(context), _json(context), run_id, code, rule,
        trigger, planned, basis, status, _json(context),
      )
      for run_id, code, rule, trigger, planned, basis, status, context in rows
    ]
    await self._write_many(
      """WITH locked AS (
        SELECT pg_advisory_xact_lock(hashtext(%s))
      ), active AS (
        SELECT entry.entry_id FROM model.stock_selection_simulated_entry AS entry
        CROSS JOIN locked
        LEFT JOIN model.stock_selection_simulated_outcome AS outcome
          ON outcome.entry_id=entry.entry_id AND outcome.horizon_days=20
        WHERE entry.stock_code=%s AND entry.status IN ('triggered','entered')
          AND entry.entry_price_basis=%s
          AND entry.strategy_valid
          AND COALESCE(outcome.status,'pending')='pending'
        ORDER BY COALESCE(entry.entry_date,entry.planned_entry_date),entry.created_at
        LIMIT 1
      ), merged AS (
        UPDATE model.stock_selection_simulated_entry AS entry SET source_context=jsonb_set(
          entry.source_context,'{signal_events}',
          CASE WHEN COALESCE(entry.source_context->'signal_events','[]'::jsonb)
              @> COALESCE(%s::jsonb->'signal_events','[]'::jsonb)
            THEN COALESCE(entry.source_context->'signal_events','[]'::jsonb)
            ELSE COALESCE(entry.source_context->'signal_events','[]'::jsonb)
              || COALESCE(%s::jsonb->'signal_events','[]'::jsonb) END,
          true
        ) FROM active WHERE entry.entry_id=active.entry_id RETURNING entry.entry_id
      ) INSERT INTO model.stock_selection_simulated_entry
        (source_run_id,stock_code,entry_rule,trigger_date,planned_entry_date,
         entry_price_basis,status,source_context)
      SELECT %s,%s,%s,%s,%s,%s,%s,%s FROM locked
      WHERE NOT EXISTS (SELECT 1 FROM merged)
      ON CONFLICT (source_run_id,stock_code,entry_rule) DO NOTHING""",
      values,
    )

  async def next_trade_day(self, trade_date: date) -> date | None:
    rows = await self._fetchall(
      "SELECT trade_date FROM market.dim_trade_calendar WHERE is_open AND trade_date>%s ORDER BY trade_date LIMIT 1",
      (trade_date,),
    )
    return None if not rows else rows[0]["trade_date"]

  async def simulation_entries_due(self, as_of: date) -> list[dict[str, Any]]:
    return await self._fetchall(_SIMULATION_ENTRIES_DUE_SQL, (as_of,))

  async def mark_simulation_entry(
    self,
    entry_id: str,
    status: str,
    reason: str | None,
    entry_date: date | None = None,
    entry_price: float | None = None,
    execution_context: dict[str, str] | None = None,
  ) -> None:
    await self._write(
      """UPDATE model.stock_selection_simulated_entry
      SET status=%s,unavailable_reason=%s,entry_date=%s,entry_price=%s,
        source_context=source_context || %s::jsonb,
        entered_at=CASE WHEN %s='entered' THEN CURRENT_TIMESTAMP ELSE entered_at END
      WHERE entry_id=%s""",
      (
        status, reason, entry_date, entry_price, Json(execution_context or {}),
        status, entry_id,
      ),
    )

  async def pending_simulation_entries(self, as_of: date) -> list[dict[str, Any]]:
    return await self._fetchall(
      """SELECT entry.* FROM model.stock_selection_simulated_entry AS entry
      LEFT JOIN model.stock_selection_simulated_outcome AS outcome ON outcome.entry_id=entry.entry_id
      WHERE entry.status='entered' AND entry.entry_price_basis='same_close'
        AND entry.strategy_valid
        AND entry.entry_date<=%s
      GROUP BY entry.entry_id
      HAVING BOOL_OR(outcome.status='pending')
        OR COUNT(outcome.entry_id) FILTER (WHERE outcome.horizon_days IN (3,5,10,20))<4""",
      (as_of,),
    )

  async def active_simulation_entries(self, as_of: date) -> list[dict[str, Any]]:
    return await self._fetchall(
      """SELECT DISTINCT ON (entry.stock_code) entry.*
      FROM model.stock_selection_simulated_entry AS entry
      LEFT JOIN model.stock_selection_simulated_outcome AS outcome
        ON outcome.entry_id=entry.entry_id AND outcome.horizon_days=20
      WHERE entry.status='entered' AND entry.entry_price_basis='same_close'
        AND entry.strategy_valid
        AND entry.entry_date<=%s
        AND COALESCE(outcome.status,'pending')='pending'
      ORDER BY entry.stock_code,entry.entry_date,entry.entry_id""",
      (as_of,),
    )

  async def simulation_entries_needing_exit_policy(
    self,
    as_of: date,
    policy_version: str,
    strategy_version: str,
  ) -> list[dict[str, Any]]:
    return await self._fetchall(
      """SELECT entry.*
      FROM model.stock_selection_simulated_entry AS entry
      JOIN model.stock_selection_run AS run ON run.run_id=entry.source_run_id
      WHERE entry.status='entered'
        AND entry.entry_rule='breakout_same_close'
        AND entry.entry_price_basis='same_close'
        AND entry.strategy_valid
        AND entry.entry_date<=%s
        AND entry.exit_policy_version IS DISTINCT FROM %s
        AND run.strategy_key='trend_strength'
        AND run.strategy_version=%s
      ORDER BY entry.entry_date,entry.entry_id""",
      (as_of, policy_version, strategy_version),
    )

  async def mark_simulation_exit_policy(
    self, entry_id: str, policy_version: str,
  ) -> None:
    await self._write(
      """UPDATE model.stock_selection_simulated_entry
      SET exit_policy_version=%s,exit_policy_applied_at=CURRENT_TIMESTAMP
      WHERE entry_id=%s""",
      (policy_version, entry_id),
    )

  async def delete_simulation_daily_returns_after(
    self, entry_id: str, exit_date: date,
  ) -> None:
    await self._write(
      """DELETE FROM model.stock_selection_simulated_daily_return
      WHERE entry_id=%s AND valuation_date>%s""",
      (entry_id, exit_date),
    )

  async def simulation_bars(self, stock_code: str, entry_date: date, as_of: date) -> tuple[tuple[OutcomeBar, ...], tuple[OutcomeBar, ...]]:
    stock = await self._event_bars(_SIMULATION_STOCK_BARS_SQL, (stock_code, entry_date, as_of))
    index = await self._event_bars(_SIMULATION_INDEX_BARS_SQL, (entry_date, as_of))
    return stock, index

  async def upsert_simulation_outcome(
    self,
    entry_id: str,
    outcome: EventOutcome,
    net_return: float | None,
    replace: bool = False,
  ) -> None:
    await self._write(
      """INSERT INTO model.stock_selection_simulated_outcome
        (entry_id,horizon_days,exit_date,exit_price,gross_return,net_return,benchmark_return,
         excess_return,mfe,mae,max_holding_drawdown,status,exit_reason,
         unavailable_reason,settled_at)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
        CASE WHEN %s='pending' THEN NULL ELSE CURRENT_TIMESTAMP END)
      ON CONFLICT (entry_id,horizon_days) DO UPDATE SET
        exit_date=EXCLUDED.exit_date,exit_price=EXCLUDED.exit_price,gross_return=EXCLUDED.gross_return,
        net_return=EXCLUDED.net_return,benchmark_return=EXCLUDED.benchmark_return,
        excess_return=EXCLUDED.excess_return,mfe=EXCLUDED.mfe,mae=EXCLUDED.mae,
        max_holding_drawdown=EXCLUDED.max_holding_drawdown,
        status=EXCLUDED.status,exit_reason=EXCLUDED.exit_reason,
        unavailable_reason=EXCLUDED.unavailable_reason,settled_at=EXCLUDED.settled_at
      WHERE model.stock_selection_simulated_outcome.status='pending' OR %s""",
      (entry_id, outcome.horizon_days, outcome.exit_date, outcome.exit_price, outcome.stock_return,
       net_return, outcome.benchmark_return,
       None if net_return is None or outcome.benchmark_return is None else net_return - outcome.benchmark_return,
      outcome.mfe, outcome.mae, outcome.max_holding_drawdown, outcome.status,
      outcome.exit_reason, outcome.unavailable_reason, outcome.status, replace),
    )

  async def upsert_simulation_daily_return(
    self,
    entry_id: str,
    valuation: PositionValuation,
    net_return: float | None,
    excess_return: float | None,
  ) -> None:
    await self._write(
      """INSERT INTO model.stock_selection_simulated_daily_return
        (entry_id,valuation_date,holding_days,close_price,gross_return,net_return,
         benchmark_return,excess_return,mfe,mae,max_holding_drawdown,status,unavailable_reason)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT (entry_id,valuation_date) DO UPDATE SET
        holding_days=EXCLUDED.holding_days,close_price=EXCLUDED.close_price,
        gross_return=EXCLUDED.gross_return,net_return=EXCLUDED.net_return,
        benchmark_return=EXCLUDED.benchmark_return,excess_return=EXCLUDED.excess_return,
        mfe=EXCLUDED.mfe,mae=EXCLUDED.mae,max_holding_drawdown=EXCLUDED.max_holding_drawdown,
        status=EXCLUDED.status,unavailable_reason=EXCLUDED.unavailable_reason,
        updated_at=CURRENT_TIMESTAMP""",
      (
        entry_id, valuation.valuation_date, valuation.holding_days, valuation.close_price,
        valuation.gross_return, net_return, valuation.benchmark_return, excess_return,
        valuation.mfe, valuation.mae, valuation.max_holding_drawdown,
        valuation.status, valuation.unavailable_reason,
      ),
    )

  async def complete_daily_review(self, review_id: str) -> None:
    rows = await self._fetchall(_DAILY_REVIEW_SUMMARY_SQL, (review_id,))
    summary = rows[0] if rows else {}
    await self._write(
      """UPDATE model.stock_selection_daily_review SET status='completed',summary=%s,
        completed_at=CURRENT_TIMESTAMP WHERE review_id=%s""",
      (_json(summary), review_id),
    )

  async def daily_review_summaries(self, limit: int) -> list[dict[str, Any]]:
    return await self._fetchall(
      """SELECT review.trade_date,review.status,run.strategy_version,run.candidate_count,
        jsonb_build_object(
          'candidate_count',run.candidate_count,
          'simulated_entry_count',COALESCE(live.simulated_entry_count,0),
          'entered_count',COALESCE(live.entered_count,0),
          'pending_entry_count',COALESCE(live.pending_entry_count,0),
          'skipped_entry_count',COALESCE(live.skipped_entry_count,0),
          'settled_count',COALESCE(live.settled_count,0),
          'pending_outcome_count',COALESCE(live.pending_outcome_count,0)
        ) AS summary
      FROM model.stock_selection_daily_review AS review
      JOIN LATERAL (
        SELECT candidate.* FROM model.stock_selection_run AS candidate
        WHERE candidate.strategy_key='trend_strength'
          AND candidate.trade_date=review.trade_date
          AND candidate.status='completed'
        ORDER BY candidate.completed_at DESC NULLS LAST,
          candidate.started_at DESC,candidate.run_id DESC
        LIMIT 1
      ) AS run ON true
      LEFT JOIN LATERAL (
        SELECT COUNT(*) AS simulated_entry_count,
          COUNT(*) FILTER (WHERE entry.status='entered') AS entered_count,
          COUNT(*) FILTER (WHERE entry.status='triggered') AS pending_entry_count,
          COUNT(*) FILTER (WHERE entry.status='skipped') AS skipped_entry_count,
          COUNT(outcome.entry_id) FILTER (WHERE outcome.status='completed') AS settled_count,
          COUNT(outcome.entry_id) FILTER (WHERE outcome.status='pending') AS pending_outcome_count
        FROM model.stock_selection_simulated_entry AS entry
        LEFT JOIN model.stock_selection_simulated_outcome AS outcome ON outcome.entry_id=entry.entry_id
        WHERE entry.source_run_id=review.source_run_id
          AND entry.entry_price_basis='same_close'
          AND entry.strategy_valid
      ) AS live ON true
      ORDER BY review.trade_date DESC LIMIT %s""",
      (limit,),
    )

  async def simulation_daily_performance(self) -> dict[str, Any]:
    rows = await self._fetchall(_SIMULATION_DAILY_PERFORMANCE_SQL, ())
    return rows[0] if rows else {}

  async def simulated_entry_summary(self, horizon_days: int) -> list[dict[str, Any]]:
    return await self._fetchall(_SIMULATED_ENTRY_SUMMARY_SQL, (horizon_days,))

  async def simulated_entries(
    self, trade_date: date | None, limit: int, horizon_days: int
  ) -> list[dict[str, Any]]:
    return await self._fetchall(
      """SELECT entry.*,stock.stock_name,stock.industry,outcome.horizon_days,outcome.exit_date AS outcome_exit_date,outcome.net_return,
        outcome.excess_return,outcome.mfe,outcome.mae,outcome.exit_reason,
        outcome.status AS outcome_status,
        ARRAY[]::text[] AS risk_warning_statuses,
        daily.valuation_date AS current_return_date,daily.holding_days,
        daily.close_price AS current_close_price,daily.net_return AS current_net_return,
        daily.excess_return AS current_excess_return,daily.status AS current_return_status,
        daily.unavailable_reason AS current_return_unavailable_reason,
        COALESCE(history.daily_returns,'[]'::jsonb) AS daily_returns
      FROM model.stock_selection_simulated_entry AS entry
      JOIN market.dim_stock AS stock ON stock.stock_code=entry.stock_code
      LEFT JOIN model.stock_selection_simulated_outcome AS outcome ON outcome.entry_id=entry.entry_id
        AND outcome.horizon_days=%s
      LEFT JOIN LATERAL (
        SELECT * FROM model.stock_selection_simulated_daily_return AS item
        WHERE item.entry_id=entry.entry_id ORDER BY item.valuation_date DESC LIMIT 1
      ) AS daily ON true
      LEFT JOIN LATERAL (
        SELECT jsonb_agg(jsonb_build_object(
          'valuation_date',item.valuation_date,
          'holding_days',item.holding_days,
          'close_price',item.close_price,
          'net_return',item.net_return,
          'excess_return',item.excess_return,
          'status',item.status,
          'unavailable_reason',item.unavailable_reason
        ) ORDER BY item.valuation_date) AS daily_returns
        FROM model.stock_selection_simulated_daily_return AS item
        WHERE item.entry_id=entry.entry_id
      ) AS history ON true
      WHERE entry.entry_price_basis='same_close'
        AND entry.strategy_valid
        AND (%s::date IS NULL OR entry.trigger_date=%s::date)
        AND outcome.status IS DISTINCT FROM 'completed'
      ORDER BY entry.trigger_date DESC,entry.entry_rule,entry.stock_code LIMIT %s""",
      (horizon_days, trade_date, trade_date, limit),
    )

  async def counterfactual_assessments(self, horizon_days: int) -> list[dict[str, Any]]:
    return await self._fetchall(
      """WITH latest AS (
        SELECT research_run_id,observation_start,observation_end,completed_at
        FROM model.stock_selection_research_run
        WHERE study_key='trend_strength_counterfactual_features' AND status='completed'
        ORDER BY completed_at DESC LIMIT 1
      ) SELECT assessment.*,latest.observation_start,latest.observation_end,latest.completed_at
      FROM model.stock_selection_counterfactual_assessment AS assessment
      JOIN latest USING (research_run_id) WHERE assessment.horizon_days=%s
      ORDER BY CASE assessment.assessment_status
        WHEN '建议人工复核' THEN 1 WHEN '证据不足' THEN 2 WHEN '未通过' THEN 3 ELSE 4 END,
        assessment.positive_window_count DESC,assessment.variant_key""",
      (horizon_days,),
    )

  async def short_position_results(self, horizon_days: int) -> list[dict[str, Any]]:
    return await self._fetchall(
      """WITH latest AS (
        SELECT research_run_id,observation_start,observation_end,completed_at
        FROM model.stock_selection_research_run WHERE study_key='trend_strength_short_position'
          AND status='completed' ORDER BY completed_at DESC LIMIT 1
      ), window_rows AS (
        SELECT result.*,latest.observation_start,latest.observation_end,latest.completed_at
        FROM model.stock_selection_short_position_window_result AS result
        JOIN latest USING (research_run_id) WHERE result.horizon_days=%s
      ) SELECT factor_key,bucket_label,SUM(completed_count)::INTEGER AS completed_count,
        SUM(average_net_return * completed_count) / NULLIF(SUM(completed_count),0) AS average_net_return,
        SUM(net_win_rate * completed_count) / NULLIF(SUM(completed_count),0) AS net_win_rate,
        SUM(average_excess_return * completed_count) / NULLIF(SUM(completed_count),0) AS average_excess_return,
        SUM(average_mfe * completed_count) / NULLIF(SUM(completed_count),0) AS average_mfe,
        SUM(average_mae * completed_count) / NULLIF(SUM(completed_count),0) AS average_mae,
        MIN(observation_start) AS observation_start,MAX(observation_end) AS observation_end,
        MAX(completed_at) AS completed_at
      FROM window_rows GROUP BY factor_key,bucket_label
      ORDER BY factor_key,bucket_label""",
      (horizon_days,),
    )

  async def entry_parameter_assessments(self, horizon_days: int) -> list[dict[str, Any]]:
    return await self._fetchall(
      """WITH latest AS (
        SELECT research_run_id,observation_start,observation_end,completed_at
        FROM model.stock_selection_research_run WHERE study_key='trend_strength_entry_parameter'
          AND status='completed' ORDER BY completed_at DESC LIMIT 1
      ) SELECT assessment.*,latest.observation_start,latest.observation_end,latest.completed_at,
        COALESCE(summary.eligible_count,0) AS eligible_count,COALESCE(summary.triggered_count,0) AS triggered_count,
        COALESCE(summary.untriggered_count,0) AS untriggered_count
      FROM model.stock_selection_entry_parameter_assessment AS assessment
      JOIN latest USING (research_run_id)
      LEFT JOIN (
        SELECT research_run_id,entry_variant_key,horizon_days,SUM(eligible_count) AS eligible_count,
          SUM(triggered_count) AS triggered_count,SUM(untriggered_count) AS untriggered_count
        FROM model.stock_selection_entry_parameter_window_result GROUP BY research_run_id,entry_variant_key,horizon_days
      ) AS summary ON summary.research_run_id=assessment.research_run_id
        AND summary.entry_variant_key=assessment.entry_variant_key AND summary.horizon_days=assessment.horizon_days
      WHERE assessment.horizon_days=%s
      ORDER BY CASE assessment.assessment_status WHEN '建议人工复核' THEN 1 WHEN '证据不足' THEN 2
        WHEN '未通过' THEN 3 ELSE 4 END,assessment.entry_variant_key""",
      (horizon_days,),
    )

  async def _event_bars(self, query: str, params: tuple[Any, ...]) -> tuple[OutcomeBar, ...]:
    rows = await self._fetchall(query, params)
    return tuple(OutcomeBar(row["trade_date"], row["open"], row["high"], row["low"], row["close"], bool(row.get("is_suspended", False))) for row in rows)

  async def _upsert_event_outcome(self, run_id: str, stock_code: str, signal_date: date, outcome: EventOutcome) -> None:
    await self._write("""INSERT INTO model.stock_selection_event_outcome (run_id,stock_code,horizon_days,signal_date,entry_date,exit_date,entry_price,exit_price,stock_return,benchmark_return,excess_return,mfe,mae,status,unavailable_reason,settled_at)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s='pending' THEN NULL ELSE CURRENT_TIMESTAMP END)
      ON CONFLICT (run_id,stock_code,horizon_days) DO UPDATE SET entry_date=EXCLUDED.entry_date,exit_date=EXCLUDED.exit_date,entry_price=EXCLUDED.entry_price,exit_price=EXCLUDED.exit_price,stock_return=EXCLUDED.stock_return,benchmark_return=EXCLUDED.benchmark_return,excess_return=EXCLUDED.excess_return,mfe=EXCLUDED.mfe,mae=EXCLUDED.mae,status=EXCLUDED.status,unavailable_reason=EXCLUDED.unavailable_reason,settled_at=EXCLUDED.settled_at WHERE model.stock_selection_event_outcome.status='pending'""", (run_id, stock_code, outcome.horizon_days, signal_date, outcome.entry_date, outcome.exit_date, outcome.entry_price, outcome.exit_price, outcome.stock_return, outcome.benchmark_return, outcome.excess_return, outcome.mfe, outcome.mae, outcome.status, outcome.unavailable_reason, outcome.status))

  async def _fetchall(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())

  async def _write(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        rows = list(await cursor.fetchall()) if cursor.description else []
      await connection.commit()
      return rows

  async def _write_many(self, query: str, rows: list[tuple[Any, ...]]) -> None:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.executemany(query, rows)
      await connection.commit()


def _group_outcome_signal_rows(
  rows: list[dict[str, Any]],
) -> list[_OutcomeSignalState]:
  grouped: dict[tuple[str, str, date], _OutcomeSignalState] = {}
  for row in rows:
    key = (str(row["run_id"]), str(row["stock_code"]), row["trade_date"])
    state = grouped.setdefault(key, _OutcomeSignalState(
      run_id=key[0],
      stock_code=key[1],
      signal_date=key[2],
      signal_status=str(row["signal_status"]),
    ))
    if row["outcome_horizon_days"] is not None:
      outcome = _stored_event_outcome(row)
      state.outcomes[outcome.horizon_days] = outcome
  return list(grouped.values())


def _stored_event_outcome(row: dict[str, Any]) -> EventOutcome:
  return EventOutcome(
    horizon_days=int(row["outcome_horizon_days"]),
    status=str(row["outcome_status"]),
    entry_date=row["outcome_entry_date"],
    exit_date=row["outcome_exit_date"],
    entry_price=row["outcome_entry_price"],
    exit_price=row["outcome_exit_price"],
    stock_return=row["outcome_stock_return"],
    benchmark_return=row["outcome_benchmark_return"],
    excess_return=row["outcome_excess_return"],
    mfe=row["outcome_mfe"],
    mae=row["outcome_mae"],
    unavailable_reason=row["outcome_unavailable_reason"],
  )


def _event_outcome_values(
  decision: PositionOutcomeDecision,
) -> tuple[Any, ...]:
  outcome = decision.outcome
  signal = decision.signal
  return (
    signal.run_id,
    signal.stock_code,
    outcome.horizon_days,
    signal.signal_date,
    outcome.entry_date,
    outcome.exit_date,
    outcome.entry_price,
    outcome.exit_price,
    outcome.stock_return,
    outcome.benchmark_return,
    outcome.excess_return,
    outcome.mfe,
    outcome.mae,
    outcome.status,
    outcome.unavailable_reason,
    outcome.status,
  )


def _json(value: dict[str, Any]) -> Json:
  return Json(json.loads(json.dumps(value, default=str)))


def _breakout_level(state: str, snapshot: dict[str, Any]) -> float | None:
  if state != "BREAKOUT":
    return None
  value = snapshot.get("platform_upper_high")
  if value is None:
    raise ValueError("BREAKOUT watch requires platform_upper_high")
  return float(value)


_HISTORY_SQL = """WITH requested AS (
  SELECT %s::date AS trade_date
), st_coverage AS (
  SELECT COALESCE(MAX(trade_date),DATE '1900-01-01') AS max_trade_date
  FROM market.stock_st_daily WHERE data_source='qmt'
), eligible_stock AS (
  SELECT stock.*
  FROM market.dim_stock AS stock
  CROSS JOIN requested
  WHERE stock.is_active
    AND (
      NOT EXISTS (
        SELECT 1 FROM market.stock_instrument_period AS known
        WHERE known.stock_code = stock.stock_code
      )
      OR EXISTS (
        SELECT 1 FROM market.stock_instrument_period AS period
        WHERE period.stock_code = stock.stock_code
          AND period.listing_date <= requested.trade_date
          AND (period.delist_date IS NULL OR period.delist_date > requested.trade_date)
      )
    )
), risk_status AS MATERIALIZED (
  SELECT stock.stock_code,
    CASE
      WHEN st_daily.stock_code IS NOT NULL THEN st_daily.statuses
      WHEN requested.trade_date>st_coverage.max_trade_date
        AND stock.stock_name LIKE '*ST%%' THEN ARRAY['*ST']::text[]
      WHEN requested.trade_date>st_coverage.max_trade_date
        AND stock.stock_name LIKE 'ST%%' THEN ARRAY['ST']::text[]
      WHEN requested.trade_date>st_coverage.max_trade_date THEN ARRAY[]::text[]
      ELSE COALESCE(st_period.statuses,ARRAY[]::text[])
    END AS statuses
  FROM eligible_stock AS stock
  CROSS JOIN requested
  CROSS JOIN st_coverage
  LEFT JOIN market.stock_st_daily AS st_daily ON st_daily.stock_code=stock.stock_code
    AND st_daily.trade_date=requested.trade_date AND st_daily.data_source='qmt'
  LEFT JOIN LATERAL (
    SELECT ARRAY[period.status]::text[] AS statuses
    FROM market.stock_st_period AS period
    WHERE st_daily.stock_code IS NULL
      AND requested.trade_date<=st_coverage.max_trade_date
      AND period.stock_code=stock.stock_code
      AND period.data_source='qmt' AND period.start_date<=requested.trade_date
      AND (period.end_date IS NULL OR requested.trade_date<=period.end_date)
    ORDER BY period.start_date DESC LIMIT 1
  ) AS st_period ON true
), ranked AS (
  SELECT stock.stock_code,stock.stock_name,stock.board,stock.industry,
    price.trade_date,price.open,price.high,price.low,price.close,price.pre_close,
    price.volume,price.amount,
    (COALESCE(price.is_suspended,false)
      OR (price.open=0 AND price.high=0 AND price.low=0 AND price.volume=0
        AND price.amount=0 AND price.close=price.pre_close AND price.pre_close>0)
      OR (price.open=0 AND price.high=0 AND price.low=0 AND price.close=0
        AND price.volume=0 AND price.amount=0)) AS is_suspended,
    ROW_NUMBER() OVER (
      PARTITION BY stock.stock_code ORDER BY price.trade_date DESC
    ) AS row_no
  FROM eligible_stock AS stock
  CROSS JOIN requested
  LEFT JOIN market.raw_daily_price AS price
    ON price.stock_code=stock.stock_code AND price.trade_date<=requested.trade_date
)
SELECT ranked.*,risk_status.statuses AS risk_warning_statuses
FROM ranked
JOIN risk_status USING (stock_code)
WHERE row_no<=300 OR row_no IS NULL
ORDER BY ranked.stock_code,trade_date"""
_ACTIVE_WATCHES_SQL = """SELECT watch.*,stock.stock_name,stock.industry
  FROM model.stock_selection_watch AS watch
  JOIN market.dim_stock AS stock ON stock.stock_code=watch.stock_code
  ORDER BY watch.expire_date,watch.stock_code"""
_ACTIVE_WATCH_SQL = """SELECT watch.*,stock.stock_name,stock.industry
  FROM model.stock_selection_watch AS watch
  JOIN market.dim_stock AS stock ON stock.stock_code=watch.stock_code
  WHERE watch.watch_id=%s"""
_WATCH_HISTORY_SQL = """SELECT history.*,stock.stock_name,stock.industry
  FROM model.stock_selection_watch_history AS history
  JOIN market.dim_stock AS stock ON stock.stock_code=history.stock_code
  WHERE history.stock_code=%s ORDER BY history.end_date DESC LIMIT %s"""
_WATCH_BARS_SQL = """WITH st_coverage AS (
  SELECT COALESCE(MAX(trade_date),DATE '1900-01-01') AS max_trade_date
  FROM market.stock_st_daily WHERE data_source='qmt'
), recent AS (
  SELECT price.trade_date,price.open,price.high,price.low,price.close,price.pre_close,price.volume,price.amount,
    (COALESCE(price.is_suspended,false) OR (
      price.open=0 AND price.high=0 AND price.low=0
      AND price.volume=0 AND price.amount=0
      AND price.close=price.pre_close AND price.pre_close>0
    ) OR (price.open=0 AND price.high=0 AND price.low=0
      AND price.close=0 AND price.volume=0 AND price.amount=0
    )) AS is_suspended,
    CASE
      WHEN st_daily.stock_code IS NOT NULL THEN st_daily.statuses
      WHEN price.trade_date>st_coverage.max_trade_date
        AND stock.stock_name LIKE '*ST%%' THEN ARRAY['*ST']::text[]
      WHEN price.trade_date>st_coverage.max_trade_date
        AND stock.stock_name LIKE 'ST%%' THEN ARRAY['ST']::text[]
      WHEN price.trade_date>st_coverage.max_trade_date THEN ARRAY[]::text[]
      ELSE COALESCE(st_period.statuses,ARRAY[]::text[])
    END AS risk_warning_statuses,
    EXISTS (
      SELECT 1 FROM market.stock_instrument_period AS instrument
      WHERE instrument.stock_code=price.stock_code
        AND instrument.listing_date<=price.trade_date
        AND (instrument.delist_date IS NULL OR price.trade_date<instrument.delist_date)
        AND (instrument.suspension_date IS NULL OR price.trade_date<instrument.suspension_date)
    ) AS is_tradeable
  FROM market.raw_daily_price AS price
  JOIN market.dim_stock AS stock ON stock.stock_code=price.stock_code
  CROSS JOIN st_coverage
  LEFT JOIN market.stock_st_daily AS st_daily ON st_daily.stock_code=price.stock_code
    AND st_daily.trade_date=price.trade_date AND st_daily.data_source='qmt'
  LEFT JOIN LATERAL (
    SELECT ARRAY[period.status]::text[] AS statuses
    FROM market.stock_st_period AS period
    WHERE st_daily.stock_code IS NULL
      AND price.trade_date<=st_coverage.max_trade_date
      AND period.stock_code=price.stock_code
      AND period.data_source='qmt' AND period.start_date<=price.trade_date
      AND (period.end_date IS NULL OR price.trade_date<=period.end_date)
    ORDER BY period.start_date DESC LIMIT 1
  ) AS st_period ON true
  WHERE price.stock_code=%s AND price.trade_date<=%s
  ORDER BY price.trade_date DESC LIMIT 141
) SELECT * FROM recent ORDER BY trade_date"""
_TRADE_DAY_OFFSET_SQL = """SELECT trade_date FROM market.dim_trade_calendar
  WHERE is_open AND trade_date>=%s ORDER BY trade_date OFFSET %s LIMIT 1"""
_TRADE_DAY_AGE_SQL = """SELECT COUNT(*)::smallint AS age_days
  FROM market.dim_trade_calendar
  WHERE is_open AND trade_date>=%s AND trade_date<=%s"""
_WATCH_REPLAY_REQUIRED_SQL = """WITH canonical_run AS (
  SELECT DISTINCT ON (trade_date) run_id,trade_date
  FROM model.stock_selection_run
  WHERE strategy_key='trend_strength' AND strategy_version=%s
    AND status='completed' AND trade_date<=%s
  ORDER BY trade_date,completed_at DESC NULLS LAST,started_at DESC,run_id DESC
), candidate AS (
  SELECT run.run_id,run.trade_date,result.stock_code
  FROM canonical_run AS run
  JOIN model.stock_selection_result AS result USING (run_id)
  WHERE result.candidate
)
SELECT EXISTS (
  SELECT 1 FROM model.stock_selection_watch AS watch
  JOIN model.stock_selection_run AS source ON source.run_id=watch.source_run_id
  WHERE source.strategy_version<>%s
) OR EXISTS (
  SELECT 1 FROM candidate
  WHERE NOT EXISTS (
    SELECT 1 FROM model.stock_selection_watch AS watch
    JOIN model.stock_selection_run AS source ON source.run_id=watch.source_run_id
    WHERE watch.stock_code=candidate.stock_code
      AND source.strategy_version=%s
      AND watch.source_date<=candidate.trade_date
  ) AND NOT EXISTS (
    SELECT 1 FROM model.stock_selection_watch_history AS history
    JOIN model.stock_selection_run AS source ON source.run_id=history.source_run_id
    WHERE history.stock_code=candidate.stock_code
      AND source.strategy_version=%s
      AND history.source_date<=candidate.trade_date
      AND history.end_date>=candidate.trade_date
  )
) AS required"""
_DAILY_REVIEW_RUNS_NEEDING_SYNC_SQL = """WITH canonical_run AS (
  SELECT DISTINCT ON (trade_date) run_id,trade_date
  FROM model.stock_selection_run
  WHERE strategy_key='trend_strength' AND strategy_version=%s
    AND status='completed' AND trade_date<=%s
  ORDER BY trade_date,completed_at DESC NULLS LAST,started_at DESC,run_id DESC
)
SELECT run.run_id,run.trade_date
FROM canonical_run AS run
LEFT JOIN model.stock_selection_daily_review AS review
  ON review.trade_date=run.trade_date
WHERE review.source_run_id IS DISTINCT FROM run.run_id
  OR review.status IS DISTINCT FROM 'completed'
ORDER BY run.trade_date"""
_ST_SYNC_HEALTH_SQL = """WITH active AS (
  SELECT COUNT(*) AS count FROM market.dim_stock WHERE is_active
), required_sessions AS (
  SELECT MIN(trade_date) AS earliest_acceptable_date
  FROM (
    SELECT trade_date
    FROM market.dim_trade_calendar
    WHERE is_open AND trade_date <= %s
    ORDER BY trade_date DESC
    LIMIT 5
  ) AS sessions
), latest_audit AS (
  SELECT run_date, detail::jsonb AS detail
  FROM app.data_quality_log
  WHERE check_name='qmt_st_history_sync' AND status='pass'
  ORDER BY run_date DESC, created_at DESC
  LIMIT 1
), daily AS (
  SELECT MAX(trade_date) AS max_trade_date
  FROM market.stock_st_daily
  WHERE data_source='qmt'
)
SELECT COALESCE(
  (latest_audit.detail->>'queried_symbols')::integer >= active.count
  AND latest_audit.run_date >= required_sessions.earliest_acceptable_date,
  false
) AND COALESCE(
  daily.max_trade_date >= required_sessions.earliest_acceptable_date,
  false
) AS ready,
COALESCE((latest_audit.detail->>'queried_symbols')::integer, 0) AS queried_symbols,
COALESCE((latest_audit.detail->>'period_count')::integer, 0) AS period_count,
latest_audit.run_date AS last_success_date,
required_sessions.earliest_acceptable_date,
daily.max_trade_date
FROM active
CROSS JOIN required_sessions
LEFT JOIN latest_audit ON true
CROSS JOIN daily"""
_DAILY_PRICE_HEALTH_SQL = """WITH params AS (
  SELECT %s::date AS target_date
), expected AS (
  SELECT instrument.stock_code
  FROM market.stock_instrument_period AS instrument
  CROSS JOIN params
  WHERE instrument.listing_date<=params.target_date
    AND (instrument.delist_date IS NULL OR params.target_date<instrument.delist_date)
    AND (instrument.suspension_date IS NULL OR params.target_date<instrument.suspension_date)
), covered AS (
  SELECT COUNT(*) AS count FROM expected
  JOIN market.raw_daily_price AS price USING (stock_code)
  CROSS JOIN params WHERE price.trade_date=params.target_date
), invalid AS (
  SELECT COUNT(*) AS count
  FROM expected
  JOIN market.raw_daily_price AS price USING (stock_code)
  CROSS JOIN params WHERE price.trade_date=params.target_date AND (
    price.high<price.low OR price.open<0 OR price.high<0 OR price.low<0
    OR price.close<0 OR price.volume<0 OR price.amount<0
    OR (NOT (
        COALESCE(price.is_suspended,false)
        OR (
          price.open=0 AND price.high=0 AND price.low=0
          AND price.volume=0 AND price.amount=0
          AND price.close=price.pre_close AND price.pre_close>0
        )
        OR (price.open=0 AND price.high=0 AND price.low=0
          AND price.close=0 AND price.volume=0 AND price.amount=0
        )
      )
      AND (
      price.open<=0 OR price.high<=0 OR price.low<=0 OR price.close<=0
      OR price.volume<=0 OR price.amount<=0
    ))
  )
)
SELECT (SELECT COUNT(*) FROM expected) AS active_stock_count,covered.count AS covered_stock_count,
  invalid.count AS invalid_price_count,
  (covered.count=(SELECT COUNT(*) FROM expected) AND invalid.count=0) AS ready
FROM covered CROSS JOIN invalid"""
_HS300_SQL = """SELECT trade_date,open,high,low,close,pre_close,volume,amount FROM market.raw_daily_index WHERE index_code='000300.SH' AND trade_date<=%s ORDER BY trade_date DESC LIMIT 61"""
_OUTCOME_SIGNAL_EVENTS_SQL = """WITH canonical_run AS (
  SELECT DISTINCT ON (trade_date) run_id
  FROM model.stock_selection_run
  WHERE strategy_key='trend_strength' AND status='completed'
  ORDER BY trade_date,completed_at DESC NULLS LAST,started_at DESC,run_id DESC
)
SELECT run.run_id,run.trade_date,result.stock_code,result.signal_status,
  outcome.horizon_days AS outcome_horizon_days,
  outcome.entry_date AS outcome_entry_date,
  outcome.exit_date AS outcome_exit_date,
  outcome.entry_price AS outcome_entry_price,
  outcome.exit_price AS outcome_exit_price,
  outcome.stock_return AS outcome_stock_return,
  outcome.benchmark_return AS outcome_benchmark_return,
  outcome.excess_return AS outcome_excess_return,
  outcome.mfe AS outcome_mfe,outcome.mae AS outcome_mae,
  outcome.status AS outcome_status,
  outcome.unavailable_reason AS outcome_unavailable_reason
FROM canonical_run
JOIN model.stock_selection_run AS run ON run.run_id=canonical_run.run_id
JOIN model.stock_selection_result AS result
  ON result.run_id=run.run_id AND result.candidate
LEFT JOIN model.stock_selection_event_outcome AS outcome
  ON outcome.run_id=run.run_id AND outcome.stock_code=result.stock_code
WHERE run.trade_date<=%s AND result.signal_status='BREAKOUT'
ORDER BY run.trade_date,result.stock_code,outcome.horizon_days"""
_STOCK_EVENT_BARS_SQL = """SELECT trade_date,open,high,low,close,(COALESCE(is_suspended,false) OR (
    open=0 AND high=0 AND low=0 AND volume=0 AND amount=0 AND close=pre_close AND pre_close>0
  ) OR (open=0 AND high=0 AND low=0 AND close=0 AND volume=0 AND amount=0)) AS is_suspended
  FROM market.raw_daily_price WHERE stock_code=%s AND trade_date>%s AND trade_date<=%s ORDER BY trade_date"""
_INDEX_EVENT_BARS_SQL = """SELECT trade_date,open,high,low,close,false AS is_suspended
  FROM market.raw_daily_index WHERE index_code='000300.SH' AND trade_date>%s AND trade_date<=%s ORDER BY trade_date"""
_SIMULATION_ENTRIES_DUE_SQL = """WITH st_coverage AS (
  SELECT COALESCE(MAX(trade_date),DATE '1900-01-01') AS max_trade_date
  FROM market.stock_st_daily WHERE data_source='qmt'
) SELECT entry.*,price.open,price.high,price.low,price.close,price.pre_close,
  price.volume,price.amount,board.board,
  ('ST'=ANY(risk.statuses)) AS is_st,
  risk.statuses AS risk_warning_statuses,
  (COALESCE(price.is_suspended,false) OR (price.open=0 AND price.high=0 AND price.low=0
    AND price.volume=0 AND price.amount=0 AND price.close=price.pre_close AND price.pre_close>0)) AS is_suspended
  FROM model.stock_selection_simulated_entry AS entry
  JOIN market.dim_stock AS stock ON stock.stock_code=entry.stock_code
  CROSS JOIN st_coverage
  LEFT JOIN market.raw_daily_price AS price ON price.stock_code=entry.stock_code
    AND price.trade_date=entry.planned_entry_date
  LEFT JOIN market.stock_board_period AS board ON board.stock_code=entry.stock_code
    AND board.effective_start<=entry.planned_entry_date
    AND (board.effective_end IS NULL OR board.effective_end>entry.planned_entry_date)
  LEFT JOIN market.stock_st_daily AS st_daily ON st_daily.stock_code=entry.stock_code
    AND st_daily.trade_date=entry.planned_entry_date AND st_daily.data_source='qmt'
  LEFT JOIN LATERAL (
    SELECT ARRAY[period.status]::text[] AS statuses
    FROM market.stock_st_period AS period
    WHERE st_daily.stock_code IS NULL
      AND entry.planned_entry_date<=st_coverage.max_trade_date
      AND period.stock_code=entry.stock_code
      AND period.data_source='qmt' AND period.start_date<=entry.planned_entry_date
      AND (period.end_date IS NULL OR entry.planned_entry_date<=period.end_date)
    ORDER BY period.start_date DESC LIMIT 1
  ) AS st_period ON true
  LEFT JOIN LATERAL (
    SELECT CASE
      WHEN st_daily.stock_code IS NOT NULL THEN st_daily.statuses
      WHEN entry.planned_entry_date>st_coverage.max_trade_date
        AND stock.stock_name LIKE '*ST%%' THEN ARRAY['*ST']::text[]
      WHEN entry.planned_entry_date>st_coverage.max_trade_date
        AND stock.stock_name LIKE 'ST%%' THEN ARRAY['ST']::text[]
      WHEN entry.planned_entry_date>st_coverage.max_trade_date THEN ARRAY[]::text[]
      ELSE COALESCE(st_period.statuses,ARRAY[]::text[])
    END AS statuses
  ) AS risk ON true
  WHERE entry.status='triggered' AND entry.entry_price_basis='same_close'
    AND entry.strategy_valid
    AND entry.planned_entry_date<=%s
  ORDER BY entry.planned_entry_date,entry.entry_id"""
_SIMULATION_STOCK_BARS_SQL = """SELECT trade_date,open,high,low,close,
  (COALESCE(is_suspended,false) OR (open=0 AND high=0 AND low=0 AND volume=0
    AND amount=0 AND close=pre_close AND pre_close>0)) AS is_suspended
  FROM market.raw_daily_price WHERE stock_code=%s AND trade_date>=%s AND trade_date<=%s ORDER BY trade_date"""
_SIMULATION_INDEX_BARS_SQL = """SELECT trade_date,open,high,low,close,false AS is_suspended
  FROM market.raw_daily_index WHERE index_code='000300.SH' AND trade_date>=%s AND trade_date<=%s ORDER BY trade_date"""
_DAILY_REVIEW_SUMMARY_SQL = """WITH review AS (
  SELECT * FROM model.stock_selection_daily_review WHERE review_id=%s
), entries AS (
  SELECT entry.* FROM model.stock_selection_simulated_entry AS entry JOIN review
    ON entry.source_run_id=review.source_run_id
  WHERE entry.entry_price_basis='same_close' AND entry.strategy_valid
), outcomes AS (
  SELECT outcome.* FROM model.stock_selection_simulated_outcome AS outcome JOIN entries
    ON outcome.entry_id=entries.entry_id
)
SELECT (SELECT candidate_count FROM model.stock_selection_run JOIN review
          ON run_id=review.source_run_id) AS candidate_count,
  (SELECT COUNT(*) FROM entries) AS simulated_entry_count,
  (SELECT COUNT(*) FROM entries WHERE status='entered') AS entered_count,
  (SELECT COUNT(*) FROM entries WHERE status='triggered') AS pending_entry_count,
  (SELECT COUNT(*) FROM entries WHERE status='skipped') AS skipped_entry_count,
  (SELECT COUNT(*) FROM outcomes WHERE status='completed') AS settled_count,
  (SELECT COUNT(*) FROM outcomes WHERE status='pending') AS pending_outcome_count"""
_SIMULATED_ENTRY_SUMMARY_SQL = """SELECT entry.entry_rule,
  COUNT(*) FILTER (WHERE entry.status='triggered') AS triggered_count,
  COUNT(*) FILTER (WHERE entry.status='entered') AS entered_count,
  COUNT(*) FILTER (WHERE entry.status='skipped') AS skipped_count,
  COUNT(outcome.entry_id) FILTER (WHERE outcome.status='completed') AS settled_count,
  AVG(outcome.net_return) FILTER (WHERE outcome.status='completed') AS average_net_return,
  PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY outcome.net_return)
    FILTER (WHERE outcome.status='completed') AS median_net_return,
  AVG((outcome.net_return>0)::int) FILTER (WHERE outcome.status='completed') AS win_rate,
  AVG(outcome.excess_return) FILTER (WHERE outcome.status='completed') AS average_excess_return,
  AVG(outcome.mae) FILTER (WHERE outcome.status='completed') AS average_mae
FROM model.stock_selection_simulated_entry AS entry
LEFT JOIN model.stock_selection_simulated_outcome AS outcome ON outcome.entry_id=entry.entry_id
  AND outcome.horizon_days=%s
WHERE entry.entry_price_basis='same_close' AND entry.strategy_valid
GROUP BY entry.entry_rule ORDER BY entry.entry_rule"""
_SIMULATION_DAILY_PERFORMANCE_SQL = """WITH report_date AS (
  SELECT MAX(valuation_date) AS valuation_date
  FROM model.stock_selection_simulated_daily_return
), active_entry AS (
  SELECT DISTINCT ON (entry.stock_code) entry.stock_code,entry.entry_id
  FROM model.stock_selection_simulated_entry AS entry
  LEFT JOIN model.stock_selection_simulated_outcome AS outcome
    ON outcome.entry_id=entry.entry_id AND outcome.horizon_days=20
  WHERE entry.status='entered' AND entry.entry_price_basis='same_close'
    AND entry.strategy_valid
    AND COALESCE(outcome.status,'pending')='pending'
  ORDER BY entry.stock_code,entry.entry_date,entry.entry_id
), ranked_return AS (
  SELECT active.stock_code,daily.*,
    ROW_NUMBER() OVER (PARTITION BY active.entry_id ORDER BY daily.valuation_date DESC) AS recency
  FROM active_entry AS active
  JOIN model.stock_selection_simulated_daily_return AS daily ON daily.entry_id=active.entry_id
  JOIN report_date ON daily.valuation_date<=report_date.valuation_date
), current_return AS (
  SELECT * FROM ranked_return WHERE recency=1
), previous_return AS (
  SELECT * FROM ranked_return WHERE recency=2
), active_summary AS (
  SELECT COUNT(*) AS active_position_count,
    COUNT(current.entry_id) FILTER (WHERE current.status='available') AS available_position_count,
    AVG(current.net_return) FILTER (WHERE current.status='available') AS current_portfolio_net_return,
    AVG(CASE
      WHEN current.status<>'available' THEN NULL
      WHEN previous.status='available' AND 1+previous.net_return<>0
        THEN (1+current.net_return)/(1+previous.net_return)-1
      WHEN current.holding_days=1 THEN current.net_return
      ELSE NULL END) AS today_portfolio_return,
    COUNT(*) FILTER (WHERE current.status='available' AND current.net_return>0) AS positive_position_count,
    COUNT(*) FILTER (WHERE current.status='available' AND current.net_return<0) AS negative_position_count,
    COUNT(*) FILTER (WHERE current.status='available' AND current.net_return=0) AS flat_position_count
  FROM active_entry AS active
  LEFT JOIN current_return AS current ON current.entry_id=active.entry_id
  LEFT JOIN previous_return AS previous ON previous.entry_id=active.entry_id
), exited_position AS (
  SELECT DISTINCT ON (entry.stock_code,outcome.exit_date)
    entry.stock_code,outcome.net_return
  FROM model.stock_selection_simulated_outcome AS outcome
  JOIN model.stock_selection_simulated_entry AS entry ON entry.entry_id=outcome.entry_id
  JOIN report_date ON outcome.exit_date=report_date.valuation_date
  WHERE outcome.horizon_days=20 AND outcome.status='completed'
    AND entry.entry_price_basis='same_close' AND entry.strategy_valid
  ORDER BY entry.stock_code,outcome.exit_date,entry.entry_date,entry.entry_id
), exit_summary AS (
  SELECT COUNT(*) AS exited_position_count,
    AVG(net_return) AS exited_average_net_return FROM exited_position
)
SELECT report_date.valuation_date,active_summary.*,exit_summary.*
FROM report_date CROSS JOIN active_summary CROSS JOIN exit_summary"""
_EVENT_OUTCOME_REBUILD_INSERT_SQL = """INSERT INTO model.stock_selection_event_outcome
  (run_id,stock_code,horizon_days,signal_date,entry_date,exit_date,entry_price,
   exit_price,stock_return,benchmark_return,excess_return,mfe,mae,status,
   unavailable_reason,settled_at)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
  CASE WHEN %s='pending' THEN NULL ELSE CURRENT_TIMESTAMP END)"""
_EVENT_STUDY_SUMMARY_SQL = """SELECT outcome.horizon_days,COALESCE(result.signal_status,'NONE') AS signal_status,
  COALESCE(result.risk_level,'NORMAL') AS risk_level,
  CASE WHEN result.total_score >= 90 THEN '90分及以上' WHEN result.total_score >= 80 THEN '80至89.9分'
    WHEN result.total_score >= 70 THEN '70至79.9分' ELSE '70分以下' END AS score_band,
  COUNT(*) AS sample_count,
  AVG(outcome.excess_return) AS average_excess_return,percentile_cont(0.5) WITHIN GROUP (ORDER BY outcome.excess_return) AS median_excess_return,
  AVG(outcome.mfe) AS average_mfe,AVG(outcome.mae) AS average_mae,
  AVG((outcome.excess_return > 0)::int)::numeric AS excess_win_rate
  FROM model.stock_selection_event_outcome outcome
  JOIN model.stock_selection_result result ON result.run_id=outcome.run_id AND result.stock_code=outcome.stock_code
  WHERE outcome.status='completed' AND result.signal_status='BREAKOUT'
  GROUP BY outcome.horizon_days,result.signal_status,result.risk_level,score_band
  ORDER BY outcome.horizon_days,score_band,signal_status,risk_level"""
_EVENT_OUTCOME_HISTORY_SQL = """SELECT entry.stock_code,stock.stock_name,
  COALESCE(result.industry_snapshot->>'industry',stock.industry) AS industry,
  entry.trigger_date AS signal_date,
  COALESCE(result.signal_status,'BREAKOUT') AS signal_status,
  COALESCE(result.risk_level,'NORMAL') AS risk_level,result.total_score,
  entry.entry_date,outcome.exit_date,entry.entry_price,outcome.exit_price,
  outcome.net_return AS stock_return,outcome.benchmark_return,
  outcome.excess_return,outcome.mfe,outcome.mae,outcome.exit_reason,
  entry.source_context->>'entry_fill_mode' AS entry_fill_mode,
  COUNT(*) OVER() AS total_count
FROM model.stock_selection_simulated_entry AS entry
JOIN model.stock_selection_simulated_outcome AS outcome
  ON outcome.entry_id=entry.entry_id
JOIN model.stock_selection_result AS result
  ON result.run_id=entry.source_run_id AND result.stock_code=entry.stock_code
JOIN market.dim_stock AS stock ON stock.stock_code=entry.stock_code
WHERE outcome.status='completed' AND outcome.horizon_days=%s
  AND entry.status='entered'
  AND entry.entry_rule='breakout_same_close'
  AND entry.entry_price_basis='same_close'
  AND entry.strategy_valid
  AND result.signal_status='BREAKOUT'
ORDER BY outcome.net_return DESC NULLS LAST,entry.trigger_date DESC,entry.stock_code
LIMIT %s OFFSET %s"""
_OUTCOME_STATUS_SQL = """WITH horizons AS (
  SELECT * FROM (VALUES (3::smallint),(5::smallint),(10::smallint),(20::smallint)) AS value(horizon_days)
), entries AS (
  SELECT entry.*
  FROM model.stock_selection_simulated_entry AS entry
  WHERE entry.status='entered'
    AND entry.entry_rule='breakout_same_close'
    AND entry.entry_price_basis='same_close'
    AND entry.strategy_valid
), status_count AS (
  SELECT horizons.horizon_days,
    COUNT(*) FILTER (WHERE outcome.status='completed') AS completed_count,
    COUNT(*) FILTER (WHERE COALESCE(outcome.status,'pending')='pending') AS pending_count,
    COUNT(*) FILTER (WHERE outcome.status='skipped') AS skipped_count,
    SUM(GREATEST(
      jsonb_array_length(COALESCE(entries.source_context->'signal_events','[]'::jsonb)) - 1,
      0
    )) AS suppressed_count
  FROM entries
  CROSS JOIN horizons
  LEFT JOIN model.stock_selection_simulated_outcome AS outcome
    ON outcome.entry_id=entries.entry_id
    AND outcome.horizon_days=horizons.horizon_days
  GROUP BY horizons.horizon_days
)
SELECT horizons.horizon_days,
  COALESCE(status_count.completed_count,0) AS completed_count,
  COALESCE(status_count.pending_count,0) AS pending_count,
  COALESCE(status_count.skipped_count,0) AS skipped_count,
  COALESCE(status_count.suppressed_count,0) AS suppressed_count
FROM horizons
LEFT JOIN status_count USING (horizon_days)
ORDER BY horizons.horizon_days"""
_LATEST_STAGE_B_RUNS_SQL = """SELECT DISTINCT ON (study_key)
  research_run_id,study_key,study_version,observation_start,observation_end,completed_at
  FROM model.stock_selection_research_run
  WHERE status='completed' AND study_key IN (
    'trend_strength_signal_point_in_time',
    'trend_strength_score_point_in_time',
    'trend_strength_walk_forward',
    'trend_strength_parameter_platform'
  )
  ORDER BY study_key,completed_at DESC"""
_PARAMETER_STATUS_SQL = """WITH thresholds AS (
  SELECT factor_key,threshold,
    COUNT(*) FILTER (WHERE average_excess_return>0) AS positive_test_windows,
    COUNT(*) AS test_window_count,SUM(sample_count) AS sample_count,
    AVG(average_excess_return) AS average_excess_return
  FROM model.stock_selection_parameter_platform_result
  WHERE research_run_id=%s
  GROUP BY factor_key,threshold
)
SELECT * FROM thresholds
ORDER BY positive_test_windows DESC,average_excess_return DESC NULLS LAST,sample_count DESC
LIMIT 5"""
