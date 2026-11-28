"""PTC tools exposing global-index snapshots and archived role debates."""

from __future__ import annotations

from datetime import date
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from src.server.services.global_market_debate_service import GlobalMarketDebateService


@tool("read_global_market_snapshots", response_format="content_and_artifact")
async def read_global_market_snapshots(
  config: RunnableConfig,
  analysis_date: str | None = None,
) -> tuple[str, dict[str, Any]]:
  """Read locally archived SOXX, Nikkei, KOSPI, Hang Seng, and HSTECH snapshots.

  Use this before a global-market or A-share next-session analysis when global
  overnight context is relevant. ``analysis_date`` is optional YYYY-MM-DD and
  reads that exact Shanghai business date; it never substitutes stale data.
  """
  del config
  try:
    target_date = date.fromisoformat(analysis_date) if analysis_date else None
  except ValueError:
    return "日期必须为 YYYY-MM-DD。", {"status": "rejected"}
  payload = await GlobalMarketDebateService().read_snapshot_set(target_date)
  if not payload["items"]:
    return "尚无可用的全球指数快照，不能将其作为趋势依据。", {
      "status": "not_found",
      "snapshot_set": payload,
    }
  return _snapshot_content(payload), {"kind": "global_market_snapshots", **payload}


@tool("run_global_market_debate", response_format="content_and_artifact")
async def run_global_market_debate(
  config: RunnableConfig,
  analysis_date: str | None = None,
) -> tuple[str, dict[str, Any]]:
  """Compare independent opportunity and risk Agents, then archive a judge result.

  Use when the user explicitly asks for multi-Agent comparison, debate, or a
  global-market assessment for an A-share forecast. Inputs are only local
  snapshot records for one Shanghai business date; prior reports are never
  overwritten, and identical completed input is reused.
  """
  try:
    target_date = date.fromisoformat(analysis_date) if analysis_date else None
  except ValueError:
    return "日期必须为 YYYY-MM-DD。", {"status": "rejected"}
  user_id = (config.get("configurable") or {}).get("user_id")
  result = await GlobalMarketDebateService().run_debate(user_id, target_date)
  if result["status"] == "no_data":
    return "尚无可用全球指数快照，未启动多 Agent 对比。", result
  if result["status"] == "failed":
    return "多 Agent 对比未能完成，已按日期保留失败记录。", result
  return _debate_content(result), {"kind": "global_market_debate", **result}


def _snapshot_content(payload: dict[str, Any]) -> str:
  lines = [f"全球市场快照：{payload['analysis_date']}。"]
  for item in payload["items"]:
    lines.append(
      f"{item['name']}：价格 {item['price']}；涨跌幅 {item['pct_chg']}%；"
      f"采集 {item['captured_at']}。"
    )
  if payload["missing"]:
    lines.append(f"缺失代码：{', '.join(payload['missing'])}。")
  return "\n".join(lines)


def _debate_content(result: dict[str, Any]) -> str:
  adjudication = result["adjudication"]
  opportunity = result["opportunity_view"]
  risk = result["risk_view"]
  reuse = "复用已归档结果" if result["reused"] else "已新增归档结果"
  return (
    f"全球市场多 Agent 对比（{result['analysis_date']}，{reuse}）\n"
    f"机会 Agent：{opportunity['stance']}，置信度 {opportunity['confidence']:.2f}\n"
    f"风险 Agent：{risk['stance']}，置信度 {risk['confidence']:.2f}\n"
    f"裁决 Agent：{adjudication['stance']}，置信度 {adjudication['confidence']:.2f}\n"
    f"结论：{adjudication['summary']}\n"
    f"分歧：{'；'.join(adjudication['disagreements']) or '无明确分歧'}\n"
    f"数据缺口：{'；'.join(adjudication['data_gaps']) or '无'}"
  )
