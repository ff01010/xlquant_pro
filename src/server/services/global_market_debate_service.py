"""Read immutable global snapshots and archive role-based market debates."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)
from src.server.models.global_market import (
  GlobalMarketAdjudication,
  GlobalMarketRoleView,
)

logger = logging.getLogger(__name__)

_INDEX_NAMES = {
  "SOXX": "费城半导体 ETF（SOXX）",
  "^N225": "日经 225",
  "^KS11": "韩国 KOSPI",
  "^HSI": "恒生指数",
  "^HSTECH": "恒生科技指数",
}


class GlobalMarketDebateService:
  """Create auditable role debates from local, immutable market snapshots."""

  def __init__(self, llm_service: Any | None = None) -> None:
    self._llm_service = llm_service
    self._connect_kwargs = {
      "host": ASHARE_DB_HOST,
      "port": ASHARE_DB_PORT,
      "dbname": ASHARE_DB_NAME,
      "user": ASHARE_DB_USER,
      "password": ASHARE_DB_PASSWORD,
      "row_factory": dict_row,
    }

  async def ensure_schema(self) -> None:
    """Create the append-only debate archive in the local market database."""
    statement = """
      CREATE TABLE IF NOT EXISTS market.global_market_debate (
        debate_id uuid PRIMARY KEY,
        analysis_date date NOT NULL,
        snapshot_hash text NOT NULL,
        status text NOT NULL CHECK (status IN ('generating', 'completed', 'failed')),
        snapshot_payload jsonb NOT NULL,
        opportunity_view jsonb,
        risk_view jsonb,
        adjudication jsonb,
        error_message text,
        created_at timestamptz NOT NULL DEFAULT now(),
        completed_at timestamptz
      )
    """
    index = """
      CREATE INDEX IF NOT EXISTS idx_global_market_debate_lookup
      ON market.global_market_debate (analysis_date DESC, created_at DESC)
    """
    async with await AsyncConnection.connect(**self._connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(statement)
        await cursor.execute(index)
      await connection.commit()

  async def read_snapshot_set(self, analysis_date: date | None = None) -> dict[str, Any]:
    """Return one Shanghai business-date snapshot set without silently using stale rows."""
    target_date = analysis_date or await self._latest_snapshot_date()
    if target_date is None:
      return {"analysis_date": None, "items": [], "missing": list(_INDEX_NAMES)}
    rows = await self._fetch_snapshot_rows(target_date)
    items = [self._snapshot_item(row) for row in rows if row["status"] == "success"]
    present = {item["index_code"] for item in items}
    return {
      "analysis_date": target_date.isoformat(),
      "items": items,
      "missing": [code for code in _INDEX_NAMES if code not in present],
    }

  async def run_debate(
    self,
    user_id: str | None,
    analysis_date: date | None = None,
  ) -> dict[str, Any]:
    """Run independent opportunity/risk roles, judge them, and append the report."""
    snapshot_set = await self.read_snapshot_set(analysis_date)
    if not snapshot_set["items"]:
      return {"status": "no_data", "snapshot_set": snapshot_set}
    snapshot_hash = _snapshot_hash(snapshot_set)
    existing = await self._find_completed(snapshot_set["analysis_date"], snapshot_hash)
    if existing:
      return {"status": "completed", "reused": True, **existing}
    debate_id = uuid4()
    await self._create_debate(debate_id, snapshot_set, snapshot_hash)
    try:
      opportunity, risk = await self._run_independent_roles(snapshot_set, user_id)
      adjudication = await self._run_adjudicator(snapshot_set, opportunity, risk, user_id)
      result = {
        "debate_id": str(debate_id),
        "analysis_date": snapshot_set["analysis_date"],
        "snapshot_set": snapshot_set,
        "opportunity_view": opportunity.model_dump(mode="json"),
        "risk_view": risk.model_dump(mode="json"),
        "adjudication": adjudication.model_dump(mode="json"),
      }
      await self._complete_debate(debate_id, result)
      return {"status": "completed", "reused": False, **result}
    except Exception as error:
      logger.exception("[GLOBAL_MARKET] role debate failed")
      await self._fail_debate(debate_id, f"{type(error).__name__}: {error}")
      return {
        "status": "failed",
        "debate_id": str(debate_id),
        "analysis_date": snapshot_set["analysis_date"],
        "snapshot_set": snapshot_set,
      }

  async def _latest_snapshot_date(self) -> date | None:
    query = """
      SELECT max((scheduled_at AT TIME ZONE 'Asia/Shanghai')::date) AS analysis_date
      FROM market.raw_index_snapshot
      WHERE status = 'success'
    """
    rows = await self._fetchall(query, ())
    return rows[0]["analysis_date"] if rows else None

  async def _fetch_snapshot_rows(self, analysis_date: date) -> list[dict[str, Any]]:
    query = """
      SELECT DISTINCT ON (index_code)
        snapshot_id, index_code, scheduled_at, captured_at, as_of, market_phase,
        price, previous_close, change_amount, pct_chg, data_source, status, error_message
      FROM market.raw_index_snapshot
      WHERE (scheduled_at AT TIME ZONE 'Asia/Shanghai')::date = %s
      ORDER BY index_code, scheduled_at DESC, captured_at DESC
    """
    return await self._fetchall(query, (analysis_date,))

  async def _run_independent_roles(
    self,
    snapshot_set: dict[str, Any],
    user_id: str | None,
  ) -> tuple[GlobalMarketRoleView, GlobalMarketRoleView]:
    llm = self._get_llm_service()
    data = _snapshot_context(snapshot_set)
    opportunity_prompt = _role_prompt("机会分析 Agent", "寻找有利于下一交易日风险偏好的证据", data)
    risk_prompt = _role_prompt("风险分析 Agent", "优先寻找下行风险、时区错位和数据不足", data)
    results = await asyncio.gather(
      llm.complete(
        user_id=user_id,
        system_prompt="你是独立的全球市场机会分析 Agent。只依据提供的快照作答。",
        user_prompt=opportunity_prompt,
        response_schema=GlobalMarketRoleView,
      ),
      llm.complete(
        user_id=user_id,
        system_prompt="你是独立的全球市场风险分析 Agent。只依据提供的快照作答。",
        user_prompt=risk_prompt,
        response_schema=GlobalMarketRoleView,
      ),
    )
    return results[0], results[1]

  async def _run_adjudicator(
    self,
    snapshot_set: dict[str, Any],
    opportunity: GlobalMarketRoleView,
    risk: GlobalMarketRoleView,
    user_id: str | None,
  ) -> GlobalMarketAdjudication:
    llm = self._get_llm_service()
    prompt = (
      f"快照：\n{_snapshot_context(snapshot_set)}\n\n"
      f"机会 Agent：{opportunity.model_dump_json()}\n"
      f"风险 Agent：{risk.model_dump_json()}\n\n"
      "比较两者共识和分歧，给出审慎裁决。不得添加未提供的价格、新闻或技术指标。"
    )
    return await llm.complete(
      user_id=user_id,
      system_prompt="你是市场裁决 Agent，负责比较两份独立结论而非简单投票。",
      user_prompt=prompt,
      response_schema=GlobalMarketAdjudication,
    )

  def _get_llm_service(self) -> Any:
    if self._llm_service is not None:
      return self._llm_service
    from src.server.app import setup
    from src.server.services.llm_service import LLMService

    if setup.llm_service is None:
      raise RuntimeError("LLM service is not initialized")
    return LLMService(agent_config=setup.agent_config, logger=logger)

  async def _find_completed(self, analysis_date: str, snapshot_hash: str) -> dict[str, Any] | None:
    query = """
      SELECT debate_id, analysis_date, snapshot_payload, opportunity_view, risk_view, adjudication
      FROM market.global_market_debate
      WHERE analysis_date = %s AND snapshot_hash = %s AND status = 'completed'
      ORDER BY completed_at DESC
      LIMIT 1
    """
    rows = await self._fetchall(query, (date.fromisoformat(analysis_date), snapshot_hash))
    if not rows:
      return None
    row = rows[0]
    return {
      "debate_id": str(row["debate_id"]),
      "analysis_date": row["analysis_date"].isoformat(),
      "snapshot_set": row["snapshot_payload"],
      "opportunity_view": row["opportunity_view"],
      "risk_view": row["risk_view"],
      "adjudication": row["adjudication"],
    }

  async def _create_debate(
    self,
    debate_id: UUID,
    snapshot_set: dict[str, Any],
    snapshot_hash: str,
  ) -> None:
    query = """
      INSERT INTO market.global_market_debate (
        debate_id, analysis_date, snapshot_hash, status, snapshot_payload
      ) VALUES (%s, %s, %s, 'generating', %s)
    """
    await self._execute(query, (
      debate_id,
      date.fromisoformat(snapshot_set["analysis_date"]),
      snapshot_hash,
      Jsonb(snapshot_set),
    ))

  async def _complete_debate(self, debate_id: UUID, result: dict[str, Any]) -> None:
    query = """
      UPDATE market.global_market_debate
      SET status = 'completed', opportunity_view = %s, risk_view = %s,
          adjudication = %s, completed_at = now()
      WHERE debate_id = %s
    """
    await self._execute(query, (
      Jsonb(result["opportunity_view"]),
      Jsonb(result["risk_view"]),
      Jsonb(result["adjudication"]),
      debate_id,
    ))

  async def _fail_debate(self, debate_id: UUID, error: str) -> None:
    await self._execute(
      "UPDATE market.global_market_debate SET status = 'failed', error_message = %s WHERE debate_id = %s",
      (error[:1000], debate_id),
    )

  async def _fetchall(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())

  async def _execute(self, query: str, params: tuple[Any, ...]) -> None:
    async with await AsyncConnection.connect(**self._connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
      await connection.commit()

  def _snapshot_item(self, row: dict[str, Any]) -> dict[str, Any]:
    return {
      "snapshot_id": str(row["snapshot_id"]),
      "index_code": row["index_code"],
      "name": _INDEX_NAMES.get(row["index_code"], row["index_code"]),
      "scheduled_at": row["scheduled_at"].isoformat(),
      "captured_at": row["captured_at"].isoformat(),
      "as_of": row["as_of"].isoformat() if row["as_of"] else None,
      "market_phase": row["market_phase"],
      "price": _float(row["price"]),
      "previous_close": _float(row["previous_close"]),
      "change_amount": _float(row["change_amount"]),
      "pct_chg": _float(row["pct_chg"]),
      "data_source": row["data_source"],
    }


def _float(value: Any) -> float | None:
  return float(value) if value is not None else None


def _snapshot_hash(snapshot_set: dict[str, Any]) -> str:
  encoded = json.dumps(snapshot_set, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
  return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _snapshot_context(snapshot_set: dict[str, Any]) -> str:
  rows = [f"分析日期：{snapshot_set['analysis_date']}"]
  for item in snapshot_set["items"]:
    rows.append(
      f"{item['name']}（{item['index_code']}）：价格 {item['price']}；"
      f"涨跌幅 {item['pct_chg']}%；采集于 {item['captured_at']}；阶段 {item['market_phase']}。"
    )
  if snapshot_set["missing"]:
    rows.append(f"缺失：{', '.join(snapshot_set['missing'])}。")
  return "\n".join(rows)


def _role_prompt(role: str, focus: str, data: str) -> str:
  return (
    f"你是{role}。{focus}。\n\n"
    f"可用快照：\n{data}\n\n"
    "结论只针对市场环境参考，不得把缺失数据当作中性或正负信号。"
  )
