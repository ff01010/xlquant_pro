from unittest.mock import AsyncMock

import pytest

from src.server.handlers import automation_handler


@pytest.mark.asyncio
async def test_create_automation_marks_midday_pool_instruction(monkeypatch: pytest.MonkeyPatch) -> None:
  create = AsyncMock(return_value={"automation_id": "automation-1"})
  monkeypatch.setattr(automation_handler.auto_db, "create_automation", create)
  monkeypatch.setattr(
    automation_handler.AutomationScheduler,
    "calculate_first_run",
    staticmethod(lambda _cron, _timezone: "2026-08-05T11:35:00+08:00"),
  )
  data = {
    "name": "午间预测",
    "trigger_type": "cron",
    "cron_expression": "35 11 * * 1-5",
    "timezone": "Asia/Shanghai",
    "instruction": "根据上午行情预测研究池所有标的下午走势",
    "agent_mode": "flash",
  }

  await automation_handler.create_automation("user-1", data)

  assert create.await_args.kwargs["metadata"] == {"forecast_profile": "midday_pool"}
