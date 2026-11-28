"""研究信号内部回测结果接口测试。"""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import pytest

from src.server.app import research_signal_internal
from src.server.models.research_signals import BacktestLinkUpsertRequest


def _request() -> BacktestLinkUpsertRequest:
    return BacktestLinkUpsertRequest.model_validate({
        "backtestInstanceId": "server",
        "backtestRunId": "00000000-0000-0000-0000-000000000101",
        "signalDatasetId": "00000000-0000-0000-0000-000000000201",
        "signalDatasetVersion": 2,
        "snapshotHash": "a" * 64,
        "status": "succeeded",
        "performanceSummary": {"totalReturn": 0.12},
    })


@pytest.mark.asyncio
async def test_upsert_backtest_link_preserves_instance_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    async def upsert(_self: Any, request: BacktestLinkUpsertRequest) -> dict[str, Any]:
        captured.update(request.model_dump())
        return {
            **request.model_dump(),
            "signal_dataset_name": "趋势信号 v2",
            "linked_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        }

    monkeypatch.setattr(research_signal_internal.ResearchSignalService, "upsert_backtest_link", upsert)

    response = await research_signal_internal.upsert_backtest_link(_request(), "backtest-service")

    assert captured["backtest_instance_id"] == "server"
    assert response.backtest_run_id == UUID("00000000-0000-0000-0000-000000000101")
    assert response.performance_summary["totalReturn"] == 0.12


def test_backtest_link_rejects_invalid_instance_id() -> None:
    payload = _request().model_dump(by_alias=True)
    payload["backtestInstanceId"] = "Server 1"

    with pytest.raises(ValueError):
        BacktestLinkUpsertRequest.model_validate(payload)
