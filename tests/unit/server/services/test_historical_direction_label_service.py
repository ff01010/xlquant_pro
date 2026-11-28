import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from src.server.services import historical_direction_label_service as label_service


def test_cancelled_run_does_not_settle_or_complete(monkeypatch) -> None:
  calls: list[str] = []

  async def mark_running(run_id: str) -> None:
    calls.append(f"mark:{run_id}")

  async def is_run_active(run_id: str) -> bool:
    calls.append(f"active:{run_id}")
    return False

  async def list_pending_labels(run_id: str, limit: int) -> list[dict[str, object]]:
    raise AssertionError("已取消批次不应继续领取标签")

  async def complete_run(run_id: str) -> None:
    raise AssertionError("已取消批次不应被标记完成")

  monkeypatch.setattr(label_service.repository, "mark_running", mark_running)
  monkeypatch.setattr(label_service.repository, "is_run_active", is_run_active)
  monkeypatch.setattr(label_service.repository, "list_pending_labels", list_pending_labels)
  monkeypatch.setattr(label_service.repository, "complete_run", complete_run)

  asyncio.run(label_service.HistoricalDirectionLabelService().run("run-1"))

  assert calls == ["mark:run-1", "active:run-1", "active:run-1"]


@pytest.mark.asyncio
async def test_timeout_requeues_label_before_retry_limit(monkeypatch) -> None:
  service = label_service.HistoricalDirectionLabelService()
  scheduled: list[tuple[str, int, int]] = []

  monkeypatch.setattr(label_service.repository, "claim_label", AsyncMock(return_value=True))
  monkeypatch.setattr(
    label_service.repository,
    "get_input_snapshot",
    AsyncMock(return_value={"symbol": "600584.SH"}),
  )
  monkeypatch.setattr(
    label_service.repository,
    "schedule_timeout_retry",
    AsyncMock(side_effect=lambda label_id, _reason, delay, maximum: scheduled.append((label_id, delay, maximum)) or {
      "retry_count": 1,
      "next_retry_at": datetime.now(timezone.utc),
    }),
  )
  monkeypatch.setattr(label_service.repository, "save_failure", AsyncMock())
  monkeypatch.setattr(service, "_predict", AsyncMock(side_effect=TimeoutError()))

  await service._process({
    "label_id": "label-1",
    "symbol": "600584.SH",
    "prediction_date": "2026-08-21",
    "model_version": "default",
    "user_id": "user-1",
    "retry_count": 0,
  })

  assert scheduled == [("label-1", 15, 2)]
  label_service.repository.save_failure.assert_not_awaited()


@pytest.mark.asyncio
async def test_timeout_is_final_only_after_retry_limit(monkeypatch) -> None:
  service = label_service.HistoricalDirectionLabelService()
  save_failure = AsyncMock()

  monkeypatch.setattr(label_service.repository, "claim_label", AsyncMock(return_value=True))
  monkeypatch.setattr(
    label_service.repository,
    "get_input_snapshot",
    AsyncMock(return_value={"symbol": "600584.SH"}),
  )
  monkeypatch.setattr(label_service.repository, "schedule_timeout_retry", AsyncMock())
  monkeypatch.setattr(label_service.repository, "save_failure", save_failure)
  monkeypatch.setattr(service, "_predict", AsyncMock(side_effect=TimeoutError()))

  await service._process({
    "label_id": "label-1",
    "symbol": "600584.SH",
    "prediction_date": "2026-08-21",
    "model_version": "default",
    "user_id": "user-1",
    "retry_count": 2,
  })

  label_service.repository.schedule_timeout_retry.assert_not_awaited()
  save_failure.assert_awaited_once()
  assert "已达到 3 次尝试上限" in save_failure.await_args.args[1]


@pytest.mark.asyncio
async def test_run_waits_for_delayed_retry_before_completing(monkeypatch) -> None:
  service = label_service.HistoricalDirectionLabelService()
  waits: list[datetime] = []
  next_retry_at = datetime.now(timezone.utc)

  monkeypatch.setattr(label_service.repository, "mark_running", AsyncMock())
  monkeypatch.setattr(label_service.repository, "is_run_active", AsyncMock(return_value=True))
  monkeypatch.setattr(label_service.repository, "list_pending_labels", AsyncMock(return_value=[]))
  monkeypatch.setattr(
    label_service.repository,
    "get_next_retry_at",
    AsyncMock(side_effect=[next_retry_at, None]),
  )
  monkeypatch.setattr(service, "_wait_for_retry", AsyncMock(side_effect=waits.append))
  monkeypatch.setattr(service, "settle", AsyncMock())
  monkeypatch.setattr(label_service.repository, "complete_run", AsyncMock())
  monkeypatch.setattr(
    label_service.HistoricalDirectionLabelAttributionService,
    "run_until_idle",
    AsyncMock(),
  )

  await service.run("run-1")

  assert waits == [next_retry_at]
  label_service.repository.complete_run.assert_awaited_once_with("run-1")
