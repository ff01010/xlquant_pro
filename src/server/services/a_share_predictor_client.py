"""HTTP adapter for the remote A-share predictor service."""

from __future__ import annotations

from typing import Any

import httpx

from src.config.env import (
  PREDICTOR_API_BASE_URL,
  PREDICTOR_API_ENABLED,
  PREDICTOR_API_TIMEOUT_SECONDS,
  PREDICTOR_SERVICE_TOKEN,
)
from src.server.models.ashare_research import TrendForecastSnapshot


class PredictorServiceError(Exception):
  """A safe, user-facing failure from the remote prediction service."""

  def __init__(self, status_code: int, detail: str) -> None:
    super().__init__(detail)
    self.status_code = status_code
    self.detail = detail


class ASharePredictorClient:
  """Call only the prediction endpoints exposed to LangAlpha."""

  def __init__(self) -> None:
    if not PREDICTOR_API_ENABLED:
      raise PredictorServiceError(503, "趋势预测服务尚未配置")
    self._base_url = PREDICTOR_API_BASE_URL
    self._headers = {"X-Service-Token": PREDICTOR_SERVICE_TOKEN}
    self._timeout = httpx.Timeout(PREDICTOR_API_TIMEOUT_SECONDS, connect=5.0)

  async def create_prediction(
    self,
    symbol: str,
    target_date: str,
    idempotency_key: str,
    run_slot: str | None = None,
    context_markets: list[str] | None = None,
  ) -> dict[str, Any]:
    payload: dict[str, Any] = {
      "predict_date": target_date,
      "stock_codes": [symbol],
      "force_refresh_sentiment": False,
    }
    if run_slot is not None:
      payload["run_slot"] = run_slot
    if context_markets is not None:
      payload["context_markets"] = context_markets
    return await self._request(
      "POST",
      "/api/v1/predictions",
      headers={"Idempotency-Key": idempotency_key},
      json=payload,
    )

  async def get_task(self, task_id: str) -> dict[str, Any]:
    return await self._request("GET", f"/api/v1/tasks/{task_id}")

  async def get_latest_snapshot(
    self, symbol: str, run_slot: str | None = None,
  ) -> TrendForecastSnapshot | None:
    try:
      payload = await self._request(
        "GET",
        f"/api/v1/forecast-snapshots/{symbol}/latest",
        params={"run_slot": run_slot} if run_slot else None,
      )
    except PredictorServiceError as error:
      if error.status_code == 404:
        return None
      raise
    return TrendForecastSnapshot.model_validate(payload)

  async def get_snapshot_availability(
    self, symbols: list[str], run_slot: str | None = None,
  ) -> dict[str, bool]:
    if not symbols:
      return {}
    payload = await self._request(
      "GET",
      "/api/v1/forecast-snapshots",
      params={
        "stock_codes": ",".join(symbols),
        **({"run_slot": run_slot} if run_slot else {}),
      },
    )
    items = payload.get("items", [])
    return {
      str(item["symbol"]).upper(): bool(item.get("available"))
      for item in items
      if isinstance(item, dict) and item.get("symbol")
    }

  async def get_ledger(
    self, symbol: str, limit: int, run_slot: str | None = None,
  ) -> dict[str, Any]:
    return await self._request(
      "GET",
      f"/api/v1/forecast-ledgers/{symbol}",
      params={"limit": limit, **({"run_slot": run_slot} if run_slot else {})},
    )

  async def _request(
    self,
    method: str,
    path: str,
    **kwargs: Any,
  ) -> dict[str, Any]:
    headers = {**self._headers, **kwargs.pop("headers", {})}
    try:
      async with httpx.AsyncClient(timeout=self._timeout) as client:
        response = await client.request(
          method,
          f"{self._base_url}{path}",
          headers=headers,
          **kwargs,
        )
    except httpx.TimeoutException as error:
      raise PredictorServiceError(504, "趋势预测服务响应超时") from error
    except httpx.RequestError as error:
      raise PredictorServiceError(503, "趋势预测服务暂不可达") from error

    payload = _response_payload(response)
    if response.is_success:
      if not isinstance(payload, dict):
        raise PredictorServiceError(502, "趋势预测服务返回格式无效")
      return payload
    raise PredictorServiceError(response.status_code, _error_detail(payload, response.status_code))


def _response_payload(response: httpx.Response) -> Any:
  try:
    return response.json()
  except ValueError:
    return None


def _error_detail(payload: Any, status_code: int) -> str:
  if status_code in {400, 404, 409, 422, 429} and isinstance(payload, dict):
    error = payload.get("error")
    if isinstance(error, dict) and isinstance(error.get("message"), str):
      return error["message"]
    if isinstance(payload.get("detail"), str):
      return payload["detail"]
  messages = {
    401: "趋势预测服务认证失败",
    404: "未找到对应预测记录",
    409: "预测任务尚未完成或状态冲突",
    422: "预测请求参数或数据质量不满足要求",
    429: "趋势预测服务任务繁忙",
    503: "趋势预测服务暂不可用",
  }
  return messages.get(status_code, "趋势预测服务请求失败")
