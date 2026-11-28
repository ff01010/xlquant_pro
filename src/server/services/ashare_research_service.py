"""Read-only query service for the A-share trend research page."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)
from src.server.database.agent_forecast_assessment import get_latest_assessments
from src.server.models.ashare_research import ForecastRunSlot, TrendForecastSnapshot
from src.server.services.a_share_predictor_client import (
  ASharePredictorClient,
  PredictorServiceError,
)

DEFAULT_RESEARCH_POOL_NAME = "mvp_kcb"


def _number(value: Any) -> float | None:
  return float(value) if value is not None else None


def _date_string(value: date | None) -> str | None:
  return value.isoformat() if value is not None else None


def _code(symbol: str) -> str:
  code = symbol.strip().upper().split(".", maxsplit=1)[0]
  if len(code) != 6 or not code.isdigit():
    raise ValueError("股票代码必须是六位 A 股代码或带交易所后缀的代码")
  return code


def _exchange(value: str | None) -> str:
  normalized = (value or "").upper()
  if normalized in {"SH", "SSE", "XSHG"}:
    return "SH"
  if normalized in {"BJ", "BSE", "XBSE"}:
    return "BJ"
  return "SZ"


def _stock_payload(row: dict[str, Any]) -> dict[str, Any]:
  raw_symbol = str(row["stock_code"]).upper()
  exchange = _exchange(row.get("exchange"))
  code = raw_symbol.split(".", maxsplit=1)[0]
  return {
    "symbol": raw_symbol if "." in raw_symbol else f"{code}.{exchange}",
    "code": code,
    "name": row.get("stock_name") or raw_symbol,
    "exchange": exchange,
    "board": row.get("board"),
    "industry": row.get("industry"),
  }


class AshareResearchService:
  """Read local research tables without writing to ``ashare_agent``."""

  def __init__(self) -> None:
    self._connect_kwargs = {
      "host": ASHARE_DB_HOST,
      "port": ASHARE_DB_PORT,
      "dbname": ASHARE_DB_NAME,
      "user": ASHARE_DB_USER,
      "password": ASHARE_DB_PASSWORD,
      "options": "-c default_transaction_read_only=on",
      "row_factory": dict_row,
    }
    self._write_connect_kwargs = {
      key: value for key, value in self._connect_kwargs.items() if key != "options"
    }

  async def _fetchall(
    self, query: str, params: tuple[Any, ...],
  ) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())

  async def _execute_write(
    self, query: str, params: tuple[Any, ...],
  ) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._write_connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        rows = list(await cursor.fetchall()) if cursor.description else []
      await connection.commit()
      return rows

  async def search_stocks(self, query: str, limit: int) -> list[dict[str, Any]]:
    keyword = query.strip()
    pattern = f"%{keyword}%"
    rows = await self._fetchall(
      """
      SELECT stock_code, stock_name, exchange, board, industry
      FROM market.v_research_stock_universe
      WHERE stock_code ILIKE %s OR stock_name ILIKE %s
      ORDER BY
        CASE WHEN stock_code ILIKE %s THEN 0 ELSE 1 END,
        stock_code ASC
      LIMIT %s
      """,
      (pattern, pattern, f"{keyword}%", limit),
    )
    return [_stock_payload(row) for row in rows]

  async def get_research(
    self,
    symbol: str,
    history_limit: int = 120,
    include_forecast_snapshot: bool = True,
    as_of_date: date | None = None,
  ) -> dict[str, Any] | None:
    code = _code(symbol)
    summary_rows = await self._fetchall(_SUMMARY_SQL, (code, as_of_date, code, as_of_date, as_of_date, code))
    if not summary_rows or summary_rows[0]["trade_date"] is None:
      return None
    row = summary_rows[0]
    history = await self._history(code, history_limit, as_of_date)
    expected_date = as_of_date or await self._expected_latest_date()
    snapshot = None
    if include_forecast_snapshot:
      try:
        snapshot = await self.get_forecast_snapshot(symbol)
      except PredictorServiceError:
        snapshot = None
    return self._build_research(row, history, expected_date, None, snapshot)

  async def get_pool(
    self,
    pool_name: str = DEFAULT_RESEARCH_POOL_NAME,
    include_forecast_availability: bool = True,
  ) -> dict[str, Any]:
    resolved_name, items = await self._load_pool_items(pool_name)
    symbols = [item["stock"]["symbol"] for item in items]
    availability: dict[str, bool] = {}
    if include_forecast_availability:
      try:
        availability = await ASharePredictorClient().get_snapshot_availability(symbols)
      except Exception:
        availability = {}
    for item in items:
      item["forecast_available"] = availability.get(item["stock"]["symbol"], False)
    return {
      "pool_name": resolved_name,
      "items": items,
      "generated_at": datetime.now().astimezone().isoformat(),
    }

  async def get_pool_forecasts(
    self,
    pool_name: str = DEFAULT_RESEARCH_POOL_NAME,
    run_slot: ForecastRunSlot | None = None,
  ) -> dict[str, Any]:
    """Return existing upstream forecast snapshots for every active pool stock."""
    resolved_name, items = await self._load_pool_items(pool_name)
    snapshots = await self._read_pool_snapshots(items, run_slot)
    return {
      "pool_name": resolved_name,
      "items": snapshots,
      "generated_at": datetime.now().astimezone().isoformat(),
    }

  async def get_project_pool_forecasts(
    self,
    user_id: str,
    pool_name: str = DEFAULT_RESEARCH_POOL_NAME,
    run_slot: ForecastRunSlot = "MIDDAY",
    target_date: date | None = None,
  ) -> dict[str, Any]:
    """Pair every pool stock with its latest persisted project-agent forecast."""
    resolved_name, items = await self._load_pool_items(pool_name)
    symbols = [item["stock"]["symbol"] for item in items]
    assessments = await get_latest_assessments(user_id, symbols, run_slot, target_date)
    forecasts = [
      self._project_pool_forecast_item(item, assessments.get(item["stock"]["symbol"].upper()))
      for item in items
    ]
    return {
      "pool_name": resolved_name,
      "items": forecasts,
      "generated_at": datetime.now().astimezone().isoformat(),
    }

  async def get_ledger(
    self, symbol: str, limit: int = 60, run_slot: ForecastRunSlot | None = None,
  ) -> dict[str, Any]:
    """Project persisted prediction runs into date-ordered ledger entries."""
    code = _code(symbol)
    stock_rows = await self._fetchall(
      """
      SELECT stock_code, stock_name, exchange, board, industry
      FROM market.v_research_stock_universe
      WHERE split_part(stock_code, '.', 1) = %s
      LIMIT 1
      """,
      (code,),
    )
    if not stock_rows:
      raise ValueError("未找到该股票的本地日线数据")
    payload = await ASharePredictorClient().get_ledger(
      _stock_payload(stock_rows[0])["symbol"], limit, run_slot,
    )
    return {
      "symbol": payload.get("symbol") or _stock_payload(stock_rows[0])["symbol"],
      "items": [self._remote_ledger_entry(item) for item in payload.get("items", [])],
    }

  async def get_forecast_snapshot(
    self, symbol: str, run_slot: ForecastRunSlot | None = None,
  ) -> TrendForecastSnapshot | None:
    """Return the latest upstream forecast payload without deriving new values."""
    _code(symbol)
    return await ASharePredictorClient().get_latest_snapshot(symbol.strip().upper(), run_slot)

  async def resolve_forecast_symbol(self, query: str) -> str:
    """Resolve an active research-pool code or Chinese stock name to one symbol."""
    normalized = query.strip()
    if not normalized:
      raise ValueError("请提供股票代码或名称")
    try:
      code = _code(normalized)
    except ValueError:
      code = None
    rows = await self._fetchall(
      """
      SELECT stock.stock_code, stock.stock_name
      FROM market.stock_pool AS pool
      JOIN market.v_research_stock_universe AS stock ON stock.stock_code = pool.stock_code
      WHERE pool.pool_name = %s
        AND (pool.end_date IS NULL OR pool.end_date >= current_date)
        AND (
          stock.stock_code = upper(%s)
          OR (%s::text IS NOT NULL AND split_part(stock.stock_code, '.', 1) = %s::text)
          OR stock.stock_name = %s
        )
      LIMIT 2
      """,
      (DEFAULT_RESEARCH_POOL_NAME, normalized, code, code, normalized),
    )
    if not rows:
      raise ValueError("未在当前本地研究池中找到该股票")
    if len(rows) > 1:
      raise ValueError("股票名称存在歧义，请使用六位代码或带交易所后缀的代码")
    return str(rows[0]["stock_code"])

  async def create_forecast_run(
    self,
    symbol: str,
    target_date: str | None,
    idempotency_key: str | None,
    run_slot: ForecastRunSlot | None = None,
    context_markets: list[str] | None = None,
  ) -> dict[str, Any]:
    """Submit one active research-pool stock to the remote predictor."""
    code = _code(symbol)
    rows = await self._fetchall(
      """
      SELECT stock_code
      FROM market.stock_pool
      WHERE pool_name = %s
        AND split_part(stock_code, '.', 1) = %s
        AND (end_date IS NULL OR end_date >= current_date)
      LIMIT 1
      """,
      (DEFAULT_RESEARCH_POOL_NAME, code),
    )
    if not rows:
      raise ValueError("该股票不在当前本地研究池中")
    resolved_target_date = target_date or await self._next_open_date()
    slot_prefix = f"{run_slot}:" if run_slot else ""
    result = await ASharePredictorClient().create_prediction(
      rows[0]["stock_code"],
      resolved_target_date,
      idempotency_key or f"langalpha-forecast:{slot_prefix}{rows[0]['stock_code']}:{resolved_target_date}",
      run_slot,
      context_markets,
    )
    return {
      "task_id": result["task_id"],
      "status": result["status"],
      "symbol": rows[0]["stock_code"],
      "target_date": result.get("predict_date") or resolved_target_date,
      "run_slot": result.get("run_slot") or run_slot,
    }

  async def get_forecast_run(self, task_id: str) -> dict[str, Any]:
    """Return the remote task state without exposing the remote base URL."""
    return await ASharePredictorClient().get_task(task_id)

  async def _load_pool_items(
    self, pool_name: str,
  ) -> tuple[str | None, list[dict[str, Any]]]:
    expected_date = await self._expected_latest_date()
    rows = await self._fetchall(_POOL_SQL, (pool_name, pool_name))
    return (
      pool_name or (rows[0]["pool_name"] if rows else None),
      [self._pool_item(row, expected_date) for row in rows],
    )

  async def _read_pool_snapshots(
    self, items: list[dict[str, Any]], run_slot: ForecastRunSlot | None,
  ) -> list[dict[str, Any]]:
    if not items:
      return []
    try:
      predictor = ASharePredictorClient()
    except PredictorServiceError as error:
      return [self._unavailable_forecast_item(item, error.detail) for item in items]

    semaphore = asyncio.Semaphore(5)

    async def read_snapshot(symbol: str) -> TrendForecastSnapshot | None:
      async with semaphore:
        return await predictor.get_latest_snapshot(symbol, run_slot)

    results = await asyncio.gather(
      *(read_snapshot(item["stock"]["symbol"]) for item in items),
      return_exceptions=True,
    )
    return [
      self._pool_forecast_item(item, result)
      for item, result in zip(items, results, strict=True)
    ]

  def _pool_forecast_item(
    self, item: dict[str, Any], result: TrendForecastSnapshot | Exception | None,
  ) -> dict[str, Any]:
    if isinstance(result, TrendForecastSnapshot):
      return {
        **item,
        "forecast_available": True,
        "forecast_state": "available",
        "forecast_detail": "已读取上游预测快照。",
        "snapshot": result.model_dump(mode="json"),
      }
    if result is None:
      return {
        **item,
        "forecast_available": False,
        "forecast_state": "missing",
        "forecast_detail": "预测模块尚未写入快照。",
        "snapshot": None,
      }
    detail = result.detail if isinstance(result, PredictorServiceError) else "预测快照暂不可用。"
    return self._unavailable_forecast_item(item, detail)

  def _project_pool_forecast_item(
    self,
    item: dict[str, Any],
    assessment: dict[str, Any] | None,
  ) -> dict[str, Any]:
    if assessment is None:
      return {
        **item,
        "forecast_state": "missing",
        "forecast_detail": "项目 Agent 尚未生成午间预测。",
        "snapshot": None,
        "agent_forecast": None,
        "forecast_target_date": None,
      }
    conclusion = assessment.get("conclusion") if assessment["status"] == "completed" else None
    if conclusion:
      return {
        **item,
        "forecast_available": True,
        "forecast_state": "available",
        "forecast_detail": "已读取项目 Agent 午间预测。",
        "snapshot": None,
        "agent_forecast": conclusion,
        "forecast_target_date": assessment["target_date"],
      }
    return {
      **item,
      "forecast_state": "unavailable",
      "forecast_detail": assessment.get("error_reason") or "项目 Agent 预测暂不可用。",
      "snapshot": None,
      "agent_forecast": None,
      "forecast_target_date": assessment["target_date"],
    }

  def _unavailable_forecast_item(
    self, item: dict[str, Any], detail: str,
  ) -> dict[str, Any]:
    return {
      **item,
      "forecast_available": False,
      "forecast_state": "unavailable",
      "forecast_detail": detail,
      "snapshot": None,
    }

  async def add_pool_item(self, symbol: str, note: str | None = None) -> dict[str, Any]:
    code = _code(symbol)
    rows = await self._fetchall(
      """
      SELECT stock_code
      FROM market.v_research_stock_universe
      WHERE split_part(stock_code, '.', 1) = %s
      LIMIT 1
      """,
      (code,),
    )
    if not rows:
      raise ValueError("该股票尚无本地日线，不能加入研究池")
    stock_code = rows[0]["stock_code"]
    updated = await self._execute_write(
      """
      UPDATE market.stock_pool
      SET end_date = NULL,
          pool_role = 'target',
          note = COALESCE(%s, note)
      WHERE pool_name = %s AND stock_code = %s
      RETURNING stock_code
      """,
      (note, DEFAULT_RESEARCH_POOL_NAME, stock_code),
    )
    if not updated:
      await self._execute_write(
        """
        INSERT INTO market.stock_pool (pool_name, stock_code, pool_role, note)
        VALUES (%s, %s, 'target', %s)
        """,
        (DEFAULT_RESEARCH_POOL_NAME, stock_code, note),
      )
    return await self.get_pool()

  async def remove_pool_item(self, symbol: str) -> dict[str, Any]:
    code = _code(symbol)
    rows = await self._execute_write(
      """
      UPDATE market.stock_pool
      SET end_date = current_date - 1
      WHERE pool_name = %s
        AND split_part(stock_code, '.', 1) = %s
        AND (end_date IS NULL OR end_date >= current_date)
      RETURNING stock_code
      """,
      (DEFAULT_RESEARCH_POOL_NAME, code),
    )
    if not rows:
      raise ValueError("该股票不在当前研究池中")
    return await self.get_pool()

  async def _history(self, code: str, limit: int, as_of_date: date | None) -> list[dict[str, Any]]:
    rows = await self._fetchall(
      """
      SELECT trade_date, open, high, low, close, volume
      FROM market.raw_daily_price
      WHERE split_part(stock_code, '.', 1) = %s
        AND trade_date <= COALESCE(%s::date, 'infinity'::date)
      ORDER BY trade_date DESC
      LIMIT %s
      """,
      (code, as_of_date, limit),
    )
    return [
      {
        "date": _date_string(row["trade_date"]),
        "open": _number(row["open"]),
        "high": _number(row["high"]),
        "low": _number(row["low"]),
        "close": _number(row["close"]),
        "volume": _number(row["volume"]),
      }
      for row in reversed(rows)
    ]

  async def _expected_latest_date(self) -> date | None:
    rows = await self._fetchall(
      """
      SELECT max(trade_date) AS trade_date
      FROM market.dim_trade_calendar
      WHERE is_open = true AND trade_date <= current_date
      """,
      (),
    )
    return rows[0]["trade_date"] if rows else None

  async def _next_open_date(self) -> str:
    rows = await self._fetchall(
      """
      SELECT trade_date
      FROM market.dim_trade_calendar
      WHERE is_open = true AND trade_date > current_date
      ORDER BY trade_date ASC
      LIMIT 1
      """,
      (),
    )
    if not rows or rows[0]["trade_date"] is None:
      raise ValueError("未找到下一个 A 股交易日")
    return _date_string(rows[0]["trade_date"]) or ""

  async def current_open_date(self) -> str:
    """Return today's trading date only when the A-share calendar marks it open."""
    rows = await self._fetchall(
      """
      SELECT trade_date
      FROM market.dim_trade_calendar
      WHERE trade_date = current_date AND is_open = true
      LIMIT 1
      """,
      (),
    )
    if not rows or rows[0]["trade_date"] is None:
      raise ValueError("今天不是 A 股交易日，午间预测未提交")
    return _date_string(rows[0]["trade_date"]) or ""

  async def _prediction(self, code: str) -> dict[str, Any] | None:
    rows = await self._fetchall(
      """
      SELECT trade_date, pred_label, confidence, reason
      FROM model.prediction_daily
      WHERE split_part(stock_code, '.', 1) = %s
      ORDER BY trade_date DESC, created_at DESC
      LIMIT 1
      """,
      (code,),
    )
    return rows[0] if rows else None

  def _build_research(
    self,
    row: dict[str, Any],
    history: list[dict[str, Any]],
    expected_date: date | None,
    prediction: dict[str, Any] | None,
    snapshot: TrendForecastSnapshot | None,
  ) -> dict[str, Any]:
    latest_date = row["trade_date"]
    coverage = min(1.0, len(history) / 60) if history else 0.0
    missing_items: list[str] = []
    warnings: list[str] = []
    if row["feature_trade_date"] is None:
      missing_items.append("本地特征尚未生成")
    if prediction is None and snapshot is None:
      missing_items.append("预测模型尚未产出")
    if expected_date and latest_date < expected_date:
      warnings.append("行情日线尚未更新至最近交易日")
    if row.get("is_suspended"):
      warnings.append("该标的最近交易日处于停牌状态")
    feature_values = {
      key: _number(row.get(key))
      for key in ("ma5", "ma10", "ma20", "ret_5d", "volume_ratio_5d", "atr14")
    }
    features = feature_values if row["feature_trade_date"] is not None else None
    forecast = self._forecast_payload(prediction, snapshot)
    return {
      "stock": _stock_payload(row),
      "price": {
        "as_of_date": _date_string(latest_date),
        "close": _number(row["close"]),
        "change_percent": _number(row["pct_chg"]),
        "previous_close": _number(row["pre_close"]),
        "volume": _number(row["volume"]),
        "is_suspended": bool(row["is_suspended"]),
      },
      "history": history,
      "quality": {
        "fresh": latest_date == expected_date,
        "coverage": coverage,
        "expected_latest_date": _date_string(expected_date),
        "missing_items": missing_items,
        "warnings": warnings,
      },
      "features": features,
      "forecast": forecast,
      "strategies": self._strategy_payload(features),
      "conflict": self._conflict_payload(),
    }

  def _pool_item(self, row: dict[str, Any], expected_date: date | None) -> dict[str, Any]:
    latest_date = row.get("trade_date")
    return {
      "stock": _stock_payload(row),
      "as_of_date": _date_string(latest_date),
      "close": _number(row.get("close")),
      "change_percent": _number(row.get("pct_chg")),
      "fresh": bool(latest_date and latest_date == expected_date),
      "forecast_available": bool(row.get("prediction_date")),
    }

  def _forecast_payload(
    self,
    prediction: dict[str, Any] | None,
    snapshot: TrendForecastSnapshot | None,
  ) -> dict[str, Any]:
    if snapshot is not None:
      return {
        "available": True,
        "as_of_date": snapshot.as_of,
        "label": snapshot.research_view.regime,
        "confidence": None,
        "reason": "来自上游趋势预测快照。",
      }
    if prediction is None:
      return {
        "available": False,
        "reason": "本地预测任务尚未产出结果，页面不会展示模拟概率。",
      }
    return {
      "available": True,
      "as_of_date": _date_string(prediction["trade_date"]),
      "label": prediction["pred_label"],
      "confidence": _number(prediction["confidence"]),
      "reason": prediction["reason"] or "来自本地预测任务。",
    }

  def _remote_ledger_entry(self, row: dict[str, Any]) -> dict[str, Any]:
    forecast = row.get("forecast") if isinstance(row.get("forecast"), dict) else {}
    view = forecast.get("research_view") if isinstance(forecast.get("research_view"), dict) else {}
    versions = forecast.get("model_versions") if isinstance(forecast.get("model_versions"), dict) else {}
    settlement = row.get("settlement") if isinstance(row.get("settlement"), dict) else None
    realized_return = settlement.get("realized_return") if settlement else None
    return {
      "id": str(row.get("prediction_id") or row.get("task_id") or row.get("target_date")),
      "target_date": row.get("target_date"),
      "prediction": {
        "created_at": row.get("as_of") or forecast.get("as_of"),
        "label": view.get("regime"),
        "confidence": None,
        "model_version": versions.get("logistic_6f") or versions.get("analog"),
        "feature_version": None,
        "event_hash": str(row.get("prediction_id") or row.get("task_id") or "—"),
      },
      "settlement": (
        {
          "settled_at": settlement.get("settled_at"),
          "actual_label": settlement.get("realized_label"),
          "return_percent": float(realized_return) * 100,
        }
        if settlement and realized_return is not None
        else None
      ),
    }

  def _strategy_payload(self, features: dict[str, float | None] | None) -> list[dict[str, str]]:
    logistic_state = "input_ready" if features is not None else "waiting"
    logistic_detail = (
      "本地六因子特征已生成，等待逻辑回归推理任务。"
      if features is not None
      else "六因子特征尚未生成。"
    )
    return [
      {
        "key": "wavelet",
        "name": "小波趋势模型",
        "target": "方向评分",
        "state": "waiting",
        "detail": "等待小波趋势模型任务产出方向评分。",
      },
      {
        "key": "analogue",
        "name": "历史相似日模型",
        "target": "涨平跌概率",
        "state": "waiting",
        "detail": "等待历史相似日检索与概率计算任务。",
      },
      {
        "key": "logistic6f",
        "name": "逻辑回归六因子",
        "target": "次日开收方向",
        "state": logistic_state,
        "detail": logistic_detail,
      },
    ]

  def _conflict_payload(self) -> dict[str, Any]:
    return {
      "available": False,
      "reason": "三策略尚未同时产出真实结论，暂不计算模型冲突。",
    }


_SUMMARY_SQL = """
SELECT
  stock.stock_code, stock.stock_name, stock.exchange, stock.board, stock.industry,
  price.trade_date, price.close, price.pre_close, price.pct_chg, price.volume,
  price.is_suspended,
  feature.trade_date AS feature_trade_date, feature.ma5, feature.ma10, feature.ma20,
  feature.ret_5d, feature.volume_ratio_5d, feature.atr14
FROM market.v_research_stock_universe AS stock
LEFT JOIN LATERAL (
  SELECT trade_date, close, pre_close, pct_chg, volume, is_suspended
  FROM market.raw_daily_price
  WHERE split_part(stock_code, '.', 1) = %s
    AND trade_date <= COALESCE(%s::date, 'infinity'::date)
  ORDER BY trade_date DESC
  LIMIT 1
) AS price ON true
LEFT JOIN LATERAL (
  SELECT trade_date, ma5, ma10, ma20, ret_5d, volume_ratio_5d, atr14
  FROM model.feature_daily
  WHERE split_part(stock_code, '.', 1) = %s
    AND (%s::date IS NULL OR trade_date = %s::date)
  ORDER BY trade_date DESC
  LIMIT 1
) AS feature ON true
WHERE split_part(stock.stock_code, '.', 1) = %s
LIMIT 1
"""

_POOL_SQL = """
SELECT
  pool.pool_name, stock.stock_code, stock.stock_name, stock.exchange, stock.board, stock.industry,
  price.trade_date, price.close, price.pct_chg, prediction.trade_date AS prediction_date
FROM market.stock_pool AS pool
JOIN market.v_research_stock_universe AS stock ON stock.stock_code = pool.stock_code
LEFT JOIN LATERAL (
  SELECT trade_date, close, pct_chg
  FROM market.raw_daily_price
  WHERE stock_code = pool.stock_code
  ORDER BY trade_date DESC
  LIMIT 1
) AS price ON true
LEFT JOIN LATERAL (
  SELECT trade_date
  FROM model.prediction_daily
  WHERE stock_code = pool.stock_code
  ORDER BY trade_date DESC, created_at DESC
  LIMIT 1
) AS prediction ON true
WHERE (%s::text IS NULL OR pool.pool_name = %s)
  AND (pool.end_date IS NULL OR pool.end_date >= current_date)
ORDER BY pool.pool_name, pool.stock_code
"""

_LEDGER_SQL = """
WITH ranked_prediction AS (
  SELECT
    prediction.*,
    row_number() OVER (
      PARTITION BY prediction.trade_date
      ORDER BY prediction.created_at DESC NULLS LAST, prediction.run_id DESC
    ) AS run_rank
  FROM model.prediction_daily AS prediction
  WHERE split_part(prediction.stock_code, '.', 1) = %s
)
SELECT
  prediction.run_id, prediction.trade_date, prediction.pred_label, prediction.confidence,
  prediction.model_version, prediction.feature_version, prediction.created_at,
  target.trade_date AS target_date, base.close AS base_close,
  settled.trade_date AS settled_date, settled.close AS settled_close
FROM ranked_prediction AS prediction
LEFT JOIN LATERAL (
  SELECT calendar.trade_date
  FROM market.dim_trade_calendar AS calendar
  WHERE calendar.is_open = true AND calendar.trade_date > prediction.trade_date
  ORDER BY calendar.trade_date ASC
  LIMIT 1
) AS target ON true
LEFT JOIN market.raw_daily_price AS base
  ON base.stock_code = prediction.stock_code AND base.trade_date = prediction.trade_date
LEFT JOIN market.raw_daily_price AS settled
  ON settled.stock_code = prediction.stock_code AND settled.trade_date = target.trade_date
WHERE prediction.run_rank = 1
ORDER BY prediction.trade_date DESC
LIMIT %s
"""
