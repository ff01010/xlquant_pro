import asyncio
from datetime import datetime, timezone

from src.server.app import ashare_research


def _run(status: str) -> dict[str, object]:
  return {
    "run_id": "fdf3a50a-f986-40e6-8574-f64993b2cc7e",
    "run_name": "取消验证",
    "start_date": "2026-07-15",
    "end_date": "2026-07-20",
    "universe_snapshot": [{"stock_code": "688981.SH"}],
    "model_version": "default",
    "prompt_version": "historical-label-v1",
    "status": status,
    "total_count": 4,
    "completed_count": 1,
    "failed_count": 0,
    "unresolved_count": 3,
    "created_at": datetime.now(timezone.utc),
  }


def test_cancel_historical_label_run_returns_cancelled_batch(monkeypatch) -> None:
  calls: list[tuple[str, str]] = []

  async def get_run(user_id: str, run_id: str) -> dict[str, object]:
    calls.append((user_id, run_id))
    return _run("cancelled" if len(calls) > 1 else "running")

  async def cancel_run(user_id: str, run_id: str) -> bool:
    calls.append((user_id, run_id))
    return True

  monkeypatch.setattr(ashare_research.historical_labels, "get_run", get_run)
  monkeypatch.setattr(ashare_research.historical_labels, "cancel_run", cancel_run)

  response = asyncio.run(ashare_research.cancel_historical_label_run("run-1", "user-1"))

  assert response.status == "cancelled"
  assert response.symbols == ["688981.SH"]
  assert calls == [("user-1", "run-1"), ("user-1", "run-1"), ("user-1", "run-1")]
