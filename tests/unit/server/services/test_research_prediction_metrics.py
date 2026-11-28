from datetime import datetime, timezone

from src.server.services.research_prediction_metrics import build_prediction_quality, calculate_prediction_metrics


def test_calculates_multiclass_accuracy_precision_recall_and_f1() -> None:
  metrics = calculate_prediction_metrics(
    "dataset-1",
    ["up", "down", "range"],
    [
      {"predicted_label_id": "up", "actual_label_id": "up"},
      {"predicted_label_id": "up", "actual_label_id": "down"},
      {"predicted_label_id": "down", "actual_label_id": "down"},
    ],
  )

  assert metrics["evaluated_count"] == 3
  assert metrics["accuracy"] == 2 / 3
  assert metrics["macro_f1"] == 2 / 3
  assert metrics["weighted_f1"] == 2 / 3
  assert metrics["labels"] == [
    {"label_id": "up", "support": 1, "predicted_count": 2, "true_positive": 1, "precision": 0.5, "recall": 1.0, "f1": 2 / 3},
    {"label_id": "down", "support": 2, "predicted_count": 1, "true_positive": 1, "precision": 1.0, "recall": 0.5, "f1": 2 / 3},
    {"label_id": "range", "support": 0, "predicted_count": 0, "true_positive": 0, "precision": None, "recall": None, "f1": None},
  ]
  assert metrics["confusion_matrix"] == [
    {"actual_label_id": "up", "counts": {"up": 1, "down": 0, "range": 0}},
    {"actual_label_id": "down", "counts": {"up": 1, "down": 1, "range": 0}},
    {"actual_label_id": "range", "counts": {"up": 0, "down": 0, "range": 0}},
  ]


def test_empty_evaluation_has_no_aggregate_metrics() -> None:
  metrics = calculate_prediction_metrics("dataset-1", ["up", "down"], [])

  assert metrics["evaluated_count"] == 0
  assert metrics["accuracy"] is None
  assert metrics["macro_f1"] is None
  assert metrics["weighted_f1"] is None
  assert metrics["confusion_matrix"] == [
    {"actual_label_id": "up", "counts": {"up": 0, "down": 0}},
    {"actual_label_id": "down", "counts": {"up": 0, "down": 0}},
  ]


def test_builds_prediction_status_counts_records_and_monthly_trend() -> None:
  records = [
    {
      "signal_id": "00000000-0000-0000-0000-000000000001",
      "instrument": "600519.SH",
      "signal_time": datetime(2026, 1, 10, tzinfo=timezone.utc),
      "available_at": datetime(2026, 1, 10, tzinfo=timezone.utc),
      "effective_at": datetime(2026, 1, 11, tzinfo=timezone.utc),
      "predicted_label_id": "up",
      "actual_label_id": "up",
      "quality_status": "predicted",
      "evaluation_status": "settled",
      "is_correct": True,
      "unresolved_reason": None,
    },
    {
      "signal_id": "00000000-0000-0000-0000-000000000002",
      "instrument": "600519.SH",
      "signal_time": datetime(2026, 2, 10, tzinfo=timezone.utc),
      "available_at": datetime(2026, 2, 10, tzinfo=timezone.utc),
      "effective_at": datetime(2026, 2, 11, tzinfo=timezone.utc),
      "predicted_label_id": "down",
      "actual_label_id": None,
      "quality_status": "predicted",
      "evaluation_status": "pending",
      "is_correct": None,
      "unresolved_reason": None,
    },
    {
      "signal_id": "00000000-0000-0000-0000-000000000003",
      "instrument": "600519.SH",
      "signal_time": datetime(2026, 2, 12, tzinfo=timezone.utc),
      "available_at": datetime(2026, 2, 12, tzinfo=timezone.utc),
      "effective_at": datetime(2026, 2, 13, tzinfo=timezone.utc),
      "predicted_label_id": None,
      "actual_label_id": None,
      "quality_status": "missing_feature",
      "evaluation_status": "unresolved",
      "is_correct": None,
      "unresolved_reason": "缺少必填因子",
    },
  ]

  quality = build_prediction_quality("dataset-1", ["up", "down"], records)

  assert quality["total_count"] == 3
  assert quality["predicted_count"] == 2
  assert quality["evaluated_count"] == 1
  assert quality["pending_count"] == 1
  assert quality["unresolved_count"] == 1
  assert quality["trend"] == [
    {"period": "2026-01", "evaluated_count": 1, "accuracy": 1.0, "macro_f1": 1.0},
  ]
  assert quality["records"] == records
