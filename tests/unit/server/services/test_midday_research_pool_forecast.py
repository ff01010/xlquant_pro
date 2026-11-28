import json
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import requests

from src.server.database.forecast_midday_snapshots import MiddaySnapshot, MorningBar
from src.server.models.ashare_research import (
  AgentForecastConclusion,
  AgentForecastEvidence,
  AgentForecastResearchView,
  ForecastMarketContext,
  ForecastMarketIndex,
  ForecastOutputQuality,
  ForecastProductionStatus,
)
from src.server.services import forecast_intraday_source, midday_research_pool_forecast as midday
from src.server.services.llm_service import LLMService


def _market_context() -> ForecastMarketContext:
  index = ForecastMarketIndex(
    code="000001.SH",
    name="上证综指",
    trade_date="2026-08-05",
    captured_at="2026-08-05T11:30:00+08:00",
    close=3873.559,
    previous_close=3822.285,
    pct_chg=1.34,
    data_source="qmt",
  )
  return ForecastMarketContext(target_date="2026-08-05", ashare_indices=[index])


def _conclusion() -> AgentForecastConclusion:
  return AgentForecastConclusion(
    as_of="2026-08-05T11:30:00+08:00",
    data_cutoff="2026-08-05T11:30:00+08:00",
    forecast_scope="今日午后走势",
    research_view=AgentForecastResearchView(
      bull=0.5,
      range=0.3,
      bear=0.2,
      regime="bull",
      confidence="medium",
      conflict=False,
      mode="aligned_bull",
    ),
    quality=ForecastOutputQuality(coverage=1.0, fresh=True),
    production_status=ForecastProductionStatus(ready=False, reason="午间自动化预测"),
    evidence=[
      AgentForecastEvidence(
        title="行情与技术结构",
        conclusion="偏强",
        detail="本地特征支持偏强判断。",
      ),
    ],
  )


@pytest.mark.asyncio
async def test_midday_only_completes_stocks_with_cutoff_prices(monkeypatch: pytest.MonkeyPatch) -> None:
  cutoff = datetime.fromisoformat("2026-08-05T11:30:00+08:00")
  snapshot = MiddaySnapshot(
    symbol="688981.SH", cutoff_at=cutoff, data_source="sina_minute",
    morning_bar=MorningBar(
      first_bar_at=cutoff.replace(hour=9, minute=31), open=125, high=127, low=124,
      close=126.19, bar_count=120,
    ),
  )
  research = SimpleNamespace(
    current_open_date=AsyncMock(return_value="2026-08-05"),
    get_pool=AsyncMock(return_value={
      "pool_name": "mvp_kcb",
      "items": [{"stock": {"symbol": "688981.SH"}}, {"stock": {"symbol": "688001.SH"}}],
    }),
    get_research=AsyncMock(return_value={
      "price": {"as_of_date": "2026-08-04", "close": 125},
      "quality": {"fresh": True}, "features": {"ma5": 124},
    }),
  )
  monkeypatch.setattr(midday, "AshareResearchService", lambda: research)
  monkeypatch.setattr(midday, "get_previous_open_date", AsyncMock(return_value=date(2026, 8, 4)))
  monkeypatch.setattr(midday.ForecastIntradaySource, "collect", AsyncMock(return_value={"688981.SH": snapshot}))
  monkeypatch.setattr(midday.ForecastMarketContextService, "read", AsyncMock(return_value=_market_context()))
  monkeypatch.setattr(midday, "active_prompt_policy", AsyncMock(return_value=None))
  complete = AsyncMock(return_value=_conclusion())
  monkeypatch.setattr(LLMService, "complete", complete)
  save = AsyncMock(return_value={"assessment_id": "assessment-1"})
  monkeypatch.setattr(midday, "save_assessment", save)

  result = await midday.MiddayResearchPoolForecastService().run(
    user_id="user-1", request_model=None, is_byok=False,
  )

  assert result["completed"] == 1
  assert result["unavailable"] == 1
  assert result["assessment_ids"] == ["assessment-1"]
  research.get_pool.assert_awaited_once_with(include_forecast_availability=False)
  saved_by_symbol = {call.kwargs["symbol"]: call.kwargs for call in save.await_args_list}
  saved = saved_by_symbol["688981.SH"]
  assert saved["source_task_id"] is None
  assert saved["source_snapshot"] is None
  assert saved["run_slot"] == "MIDDAY"
  assert saved["reference_price"] == 126.19
  assert saved_by_symbol["688001.SH"]["conclusion"] is None
  assert "11:30" in saved_by_symbol["688001.SH"]["error_reason"]
  assert saved["conclusion"]["research_view"]["regime"] == "bull"
  assert saved["conclusion"]["market_context"]["ashare_indices"][0]["code"] == "000001.SH"
  assert saved["conclusion"]["evidence"][0]["title"] == "市场指数环境"
  prompt = json.loads(complete.await_args.kwargs["user_prompt"])
  assert prompt["morning_market"]["morning_bar"]["close"] == 126.19


@pytest.mark.asyncio
async def test_run_postclose_on_non_trading_day_forecasts_next_open_date(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  # 周六（非交易日）触发 POSTCLOSE：市场环境取最近交易日（周五），
  # 目标日取下一交易日（周一），不再被 current_open_date 误拦为 skipped。
  research = SimpleNamespace(
    _expected_latest_date=AsyncMock(return_value=date(2026, 8, 7)),
    _next_open_date=AsyncMock(return_value="2026-08-10"),
    get_research=AsyncMock(return_value={"price": {"as_of_date": "2026-08-07", "close": 123}}),
    get_pool=AsyncMock(return_value={
      "pool_name": "mvp_kcb",
      "items": [{"stock": {"symbol": "688981.SH"}}],
    }),
  )
  monkeypatch.setattr(midday, "AshareResearchService", lambda: research)
  market_context = _market_context()
  context_service = SimpleNamespace(read=AsyncMock(return_value=market_context))
  monkeypatch.setattr(midday, "ForecastMarketContextService", lambda: context_service)
  monkeypatch.setattr(midday, "active_prompt_policy", AsyncMock(return_value=None))
  monkeypatch.setattr(LLMService, "complete", AsyncMock(return_value=_conclusion()))
  save = AsyncMock(return_value={"assessment_id": "assessment-1"})
  monkeypatch.setattr(midday, "save_assessment", save)
  intraday = AsyncMock()
  monkeypatch.setattr(midday.ForecastIntradaySource, "collect", intraday)

  result = await midday.MiddayResearchPoolForecastService().run(
    user_id="user-1", request_model=None, is_byok=False, run_slot="POSTCLOSE",
  )

  # 正常返回结构（无 status 字段），不被 skipped 拦截
  assert result["completed"] == 1
  assert result["target_date"] == "2026-08-10"
  context_service.read.assert_awaited_once_with("2026-08-07")
  assert save.await_args.kwargs["data_cutoff"] == "2026-08-07T15:00:00+08:00"
  assert save.await_args.kwargs["reference_price"] == 123
  intraday.assert_not_awaited()


def test_agent_conclusion_normalizes_legacy_free_text_labels() -> None:
  conclusion = AgentForecastConclusion.model_validate({
    "as_of": "2026-08-05T11:30:00+08:00",
    "data_cutoff": "2026-08-05T11:30:00+08:00",
    "forecast_scope": "今日午后走势",
    "research_view": {
      "bull": 0.3,
      "range": 0.2,
      "bear": 0.5,
      "regime": "下跌趋势中的反弹修复",
      "confidence": "中",
      "conflict": False,
      "mode": "technical",
    },
    "quality": {"coverage": 1.0, "fresh": True},
    "production_status": {"ready": False, "reason": "午间自动化预测"},
  })

  view = conclusion.research_view
  assert view.regime == "bear"
  assert view.confidence == "medium"
  assert view.mode == "aligned_bear"


def test_postclose_reference_requires_same_day_local_daily_bar() -> None:
  service = midday.MiddayResearchPoolForecastService()
  local_research = {"price": {"as_of_date": "2026-08-05", "close": 126.19}}

  reference = service._local_reference(
    "POSTCLOSE", "2026-08-05T15:00:00+08:00", local_research,
  )

  assert reference == (date(2026, 8, 5), 126.19, "local_daily_close")
  assert service._local_reference(
    "POSTCLOSE", "2026-08-06T15:00:00+08:00", local_research,
  ) is None


@pytest.mark.asyncio
async def test_failed_sina_request_uses_eastmoney_and_ignores_afternoon(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  cutoff = datetime.fromisoformat("2026-08-05T11:30:00+08:00")
  stored: dict[str, MiddaySnapshot] = {}

  def get(url: str, *, params: dict[str, str], timeout: tuple[int, int]) -> requests.Response:
    response = requests.Response()
    response.url = url
    if "sina" in url:
      response.status_code = 500
      return response
    response.status_code = 200
    response._content = json.dumps({"data": {"code": "688981", "trends": [
      "2026-08-05 09:31,120,121,122,119,0,0,0",
      "2026-08-05 11:30,124,125,126,123,0,0,0",
      "2026-08-05 13:01,128,130,131,127,0,0,0",
    ]}}).encode()
    return response

  async def load_snapshots(at: datetime, symbols: list[str]) -> dict[str, MiddaySnapshot]:
    return {symbol: row for symbol, row in stored.items() if symbol in symbols and row.cutoff_at == at}

  async def save_snapshots(snapshots: list[MiddaySnapshot]) -> None:
    stored.update({row.symbol: row for row in snapshots})

  monkeypatch.setattr(requests, "get", get)
  monkeypatch.setattr(forecast_intraday_source, "load_snapshots", load_snapshots)
  monkeypatch.setattr(forecast_intraday_source, "save_snapshots", save_snapshots)

  result = await forecast_intraday_source.ForecastIntradaySource().collect(cutoff, ["688981.SH"])

  assert result["688981.SH"].data_source == "eastmoney_minute"
  assert result["688981.SH"].morning_bar.close == 125
  assert result["688981.SH"].morning_bar.high == 126
