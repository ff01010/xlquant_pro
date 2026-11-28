import asyncio

from src.server.app import ashare_research


def test_forecast_settlements_forwards_filters_and_returns_page(monkeypatch) -> None:
  calls: list[tuple[object, ...]] = []

  async def settlements(
    self: object,
    user_id: str,
    symbol: str | None,
    result: str | None,
    run_slot: str | None,
    limit: int,
    offset: int,
  ) -> dict[str, object]:
    calls.append((user_id, symbol, result, run_slot, limit, offset))
    return {
      "items": [{
        "evaluation_id": "a2c5f4fb-d34e-4c89-8e1d-353ac89e1a11",
        "symbol": "688981.SH",
        "forecasted_at": "2026-08-19T12:00:00+08:00",
        "target_date": "2026-08-20",
        "run_slot": "MIDDAY",
        "predicted_label": "bull",
        "actual_label": "bear",
        "is_correct": False,
        "status": "settled",
        "attribution_status": "pending",
        "attribution_primary_category": None,
      }],
      "total_count": 1,
    }

  monkeypatch.setattr(ashare_research.ForecastEvaluationService, "settlements", settlements)

  response = asyncio.run(ashare_research.get_forecast_settlements(
    "user-1", "688981.SH", "miss", "MIDDAY", 30, 0,
  ))

  assert calls == [("user-1", "688981.SH", "miss", "MIDDAY", 30, 0)]
  assert response.total_count == 1
  assert response.items[0].is_correct is False
  assert response.items[0].attribution_status == "pending"
