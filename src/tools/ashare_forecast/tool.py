"""PTC tools for explicit A-share trend forecast requests and result reads."""

from __future__ import annotations

import asyncio
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from src.server.services.a_share_predictor_client import PredictorServiceError
from src.server.services.ashare_research_service import AshareResearchService
from src.server.models.ashare_research import TrendForecastSnapshot


_POLL_INTERVAL_SECONDS = 2
_POLL_ATTEMPTS = 6
_TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "CANCELLED", "CANCELED"}


@tool("run_trend_forecast", response_format="content_and_artifact")
async def run_trend_forecast(
  symbol: str,
  config: RunnableConfig,
  target_date: str | None = None,
  run_slot: str | None = None,
  context_markets: list[str] | None = None,
) -> tuple[str, dict[str, Any]]:
  """Create and read an explicit A-share trend forecast.

  Use only when the user explicitly asks to predict. It accepts an active research-pool
  stock's Chinese name, six-digit code, or exchange-suffixed A-share symbol. It waits
  briefly for 06Agent, then returns the persisted upstream result without inventing data.

  Args:
    symbol: A-share code such as 688981.SH or 688981.
    target_date: Optional target trading date in YYYY-MM-DD. Omit to use the next
      open A-share trading day unless ``run_slot`` is MIDDAY.
    run_slot: Use MIDDAY only for a request to predict today's afternoon from
      the morning market. It requires today's target date and uses the 11:30
      data cutoff enforced by 06Agent.
    context_markets: Optional frozen market context such as ["SOXX", "KOSPI"].
  """
  del config
  service = AshareResearchService()
  try:
    resolved_symbol = await service.resolve_forecast_symbol(symbol)
    result = await service.create_forecast_run(
      resolved_symbol,
      target_date,
      idempotency_key=None,
      run_slot=run_slot,
      context_markets=context_markets,
    )
    task = await _wait_for_task(service, result)
    snapshot = await _matching_snapshot(service, result)
  except ValueError as error:
    return str(error), {"status": "rejected", "symbol": symbol.upper()}
  except PredictorServiceError as error:
    return error.detail, {"status": "unavailable", "symbol": symbol.upper()}

  if snapshot:
    return _completed_content(snapshot, result["task_id"]), {
      "kind": "ashare_forecast_snapshot",
      "task": task,
      "snapshot": snapshot.model_dump(mode="json"),
    }
  return _pending_content(result, task), {"kind": "ashare_forecast_task", **result, "task": task}


@tool("run_research_pool_trend_forecasts", response_format="content_and_artifact")
async def run_research_pool_trend_forecasts(
  config: RunnableConfig,
  target_date: str | None = None,
  run_slot: str | None = None,
  context_markets: list[str] | None = None,
) -> tuple[str, dict[str, Any]]:
  """Run independent forecasts for every active research-pool stock.

  Use this when the user explicitly asks to forecast the current research pool,
  all pool stocks, or asks to read stocks from the pool before forecasting.
  For "根据上午行情预测研究池所有标的下午走势", use run_slot="MIDDAY",
  target_date=today, and context_markets=[]; 06Agent then applies its noon
  cutoff contract rather than the next-trading-day default.
  Each stock remains an independent 06Agent task; this tool only submits,
  waits briefly, and honestly summarizes their returned task states and snapshots.
  """
  del config
  service = AshareResearchService()
  try:
    pool = await service.get_pool()
  except Exception:
    return "当前研究池暂不可读取，无法提交批量趋势预测。", {"status": "unavailable"}

  symbols = [item["stock"]["symbol"] for item in pool["items"]]
  if not symbols:
    return "当前研究池为空，无法提交批量趋势预测。", {"status": "empty"}
  items = await _run_pool_forecasts(service, symbols, target_date, run_slot, context_markets)
  return _pool_forecast_content(items), {
    "kind": "ashare_forecast_pool",
    "pool_name": pool.get("pool_name"),
    "items": items,
  }


@tool("read_trend_forecast", response_format="content_and_artifact")
async def read_trend_forecast(
  symbol: str,
  config: RunnableConfig,
) -> tuple[str, dict[str, Any]]:
  """Read the latest 06Agent forecast only when the user asks to view a result."""
  del config
  service = AshareResearchService()
  try:
    resolved_symbol = await service.resolve_forecast_symbol(symbol)
    snapshot = await service.get_forecast_snapshot(resolved_symbol)
  except ValueError as error:
    return str(error), {"status": "rejected", "symbol": symbol.upper()}
  except PredictorServiceError as error:
    return error.detail, {"status": "unavailable", "symbol": symbol.upper()}
  if not snapshot:
    return "尚无 06Agent 已落库的预测快照，不能生成模拟结论。", {"status": "not_found", "symbol": resolved_symbol}
  return _completed_content(snapshot, None), {"kind": "ashare_forecast_snapshot", "snapshot": snapshot.model_dump(mode="json")}


async def _wait_for_task(service: AshareResearchService, result: dict[str, Any]) -> dict[str, Any]:
  task: dict[str, Any] = {"task_id": result["task_id"], "status": result["status"]}
  for _ in range(_POLL_ATTEMPTS):
    if str(task.get("status", "")).upper() in _TERMINAL_STATUSES:
      return task
    await asyncio.sleep(_POLL_INTERVAL_SECONDS)
    task = await service.get_forecast_run(result["task_id"])
  return task


async def _run_pool_forecasts(
  service: AshareResearchService,
  symbols: list[str],
  target_date: str | None,
  run_slot: str | None,
  context_markets: list[str] | None,
) -> list[dict[str, Any]]:
  semaphore = asyncio.Semaphore(2)

  async def submit(symbol: str) -> dict[str, Any] | Exception:
    async with semaphore:
      try:
        options: dict[str, Any] = {}
        if run_slot is not None:
          options["run_slot"] = run_slot
        if context_markets is not None:
          options["context_markets"] = context_markets
        return await service.create_forecast_run(
          symbol,
          target_date,
          None,
          **options,
        )
      except Exception as error:
        return error

  submissions = await asyncio.gather(*(submit(symbol) for symbol in symbols))
  return await asyncio.gather(
    *(
      _collect_pool_forecast(service, symbol, submission)
      for symbol, submission in zip(symbols, submissions, strict=True)
    )
  )


async def _collect_pool_forecast(
  service: AshareResearchService,
  symbol: str,
  submission: dict[str, Any] | Exception,
) -> dict[str, Any]:
  if isinstance(submission, Exception):
    detail = submission.detail if isinstance(submission, PredictorServiceError) else "无法提交预测任务。"
    return {"symbol": symbol, "status": "unavailable", "detail": detail, "snapshot": None}
  try:
    task = await _wait_for_task(service, submission)
    snapshot = await _matching_snapshot(service, submission)
  except PredictorServiceError as error:
    return {
      "symbol": submission["symbol"],
      "task_id": submission["task_id"],
      "target_date": submission["target_date"],
      "status": "unavailable",
      "detail": error.detail,
      "snapshot": None,
    }
  except Exception:
    return {
      "symbol": submission["symbol"],
      "task_id": submission["task_id"],
      "target_date": submission["target_date"],
      "status": "unavailable",
      "detail": "预测任务状态暂不可用。",
      "snapshot": None,
    }
  status = str(task.get("status", submission["status"])).upper()
  usable_snapshot = snapshot if status in {"SUCCEEDED", "PARTIAL_SUCCESS"} else None
  return {
    "symbol": submission["symbol"],
    "task_id": submission["task_id"],
    "target_date": submission["target_date"],
    "status": status,
    "detail": None if usable_snapshot else "任务尚未产生可用的匹配预测快照。",
    "snapshot": usable_snapshot.model_dump(mode="json") if usable_snapshot else None,
  }


async def _matching_snapshot(
  service: AshareResearchService,
  result: dict[str, Any],
) -> TrendForecastSnapshot | None:
  run_slot = result.get("run_slot")
  snapshot = (
    await service.get_forecast_snapshot(result["symbol"], run_slot)
    if run_slot is not None
    else await service.get_forecast_snapshot(result["symbol"])
  )
  if snapshot and snapshot.target_date == result["target_date"]:
    return snapshot
  return None


def _completed_content(snapshot: TrendForecastSnapshot, task_id: str | None) -> str:
  view = snapshot.research_view
  components = snapshot.components
  quality = snapshot.quality
  task_line = f"任务编号：{task_id}\n" if task_id else ""
  warnings = "、".join(quality.warnings) if quality.warnings else "无"
  return (
    f"06Agent 预测快照（非模型自行推断）\n{task_line}"
    f"标的：{snapshot.symbol}；目标日：{snapshot.target_date}\n"
    f"研究结论：{view.regime}；置信度：{view.confidence}；模式：{view.mode}\n"
    f"多头 {_percent(view.bull)}｜拉锯 {_percent(view.range)}｜空头 {_percent(view.bear)}\n"
    f"小波：{components.wavelet.label}（{components.wavelet.score:.3f}）；"
    f"相似日：涨 {_percent(components.analog.up)}、平 {_percent(components.analog.flat)}、跌 {_percent(components.analog.down)}；"
    f"六因子：涨 {_percent(components.logistic_6f.up)}、跌 {_percent(components.logistic_6f.down)}\n"
    f"数据质量：覆盖 {_percent(quality.coverage)}；{'新鲜' if quality.fresh else '待更新'}；告警：{warnings}\n"
    "请基于以上远程快照给出简明研究解读，并保持其中的概率与数据质量信息准确。"
  )


def _pending_content(result: dict[str, Any], task: dict[str, Any]) -> str:
  status = task.get("status", result["status"])
  return (
    f"已提交 06Agent 预测任务：{result['symbol']}，目标日 {result['target_date']}，"
    f"当前状态 {status}。任务尚未产生匹配快照，不生成模拟结论。"
  )


def _pool_forecast_content(items: list[dict[str, Any]]) -> str:
  completed = [item for item in items if item["snapshot"]]
  lines = [
    f"已提交研究池批量趋势预测：共 {len(items)} 只，已生成快照 {len(completed)} 只。",
  ]
  for item in items:
    snapshot = item["snapshot"]
    if not snapshot:
      lines.append(f"{item['symbol']}：状态 {item['status']}；{item['detail']}")
      continue
    view = snapshot["research_view"]
    lines.append(
      f"{item['symbol']}：目标日 {snapshot['target_date']}；{view['regime']}；"
      f"多头 {_percent(view['bull'])}｜拉锯 {_percent(view['range'])}｜空头 {_percent(view['bear'])}。"
    )
  lines.append("请将以上 06Agent 快照作为趋势参考，并基于其他证据给出汇总研究解读。")
  return "\n".join(lines)


def _percent(value: float) -> str:
  return f"{value * 100:.2f}%"
