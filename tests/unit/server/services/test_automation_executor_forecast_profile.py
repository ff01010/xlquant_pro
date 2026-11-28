from unittest.mock import AsyncMock

import pytest

from src.server.services import automation_executor
from src.server.services.midday_research_pool_forecast import MiddayResearchPoolForecastService


@pytest.mark.asyncio
async def test_executor_recognizes_existing_midday_instruction_without_metadata(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  run = AsyncMock(return_value={"completed": 1, "unavailable": 0})
  monkeypatch.setattr(MiddayResearchPoolForecastService, "run", run)
  monkeypatch.setattr(automation_executor, "is_byok_active", AsyncMock(return_value=False))
  monkeypatch.setattr(automation_executor, "has_any_oauth_token", AsyncMock(return_value=False))
  monkeypatch.setattr(automation_executor, "enforce_credit_limit", AsyncMock())
  monkeypatch.setattr(automation_executor.auto_db, "update_execution_status", AsyncMock())
  monkeypatch.setattr(automation_executor.auto_db, "reset_failure_count", AsyncMock())
  executor = automation_executor.AutomationExecutor()
  monkeypatch.setattr(executor, "_fire_webhook", AsyncMock(return_value=None))
  automation = {
    "automation_id": "automation-1",
    "user_id": "user-1",
    "agent_mode": "flash",
    "instruction": "根据上午行情预测研究池所有标的下午走势",
    "metadata": {},
    "llm_model": None,
    "trigger_type": "cron",
  }

  await executor.execute(automation, "execution-1")

  run.assert_awaited_once_with(user_id="user-1", request_model=None, is_byok=False, run_slot="MIDDAY")
