from src.server.app.ashare_research import _exportable_historical_label_rows


def test_historical_label_export_excludes_internal_fields() -> None:
  fields = ["symbol", "predicted_label", "actual_label"]
  rows = [{
    "symbol": "688981.SH",
    "predicted_label": "TREND_UP",
    "actual_label": "RANGE_UP",
    "label_id": "internal-id",
    "input_snapshot": {"daily_bars": []},
  }]

  assert _exportable_historical_label_rows(rows, fields) == [{
    "symbol": "688981.SH",
    "predicted_label": "TREND_UP",
    "actual_label": "RANGE_UP",
  }]
