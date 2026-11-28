"""Calculate multiclass prediction metrics without external dependencies."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any


def calculate_prediction_metrics(
  prediction_dataset_id: str,
  label_ids: list[str],
  records: list[dict[str, Any]],
) -> dict[str, Any]:
  evaluated_count = len(records)
  correct_count = sum(record["predicted_label_id"] == record["actual_label_id"] for record in records)
  label_metrics = _calculate_label_metrics(label_ids, records)
  return {
    "prediction_dataset_id": prediction_dataset_id,
    "evaluated_count": evaluated_count,
    "accuracy": _ratio(correct_count, evaluated_count),
    "macro_precision": _mean(metric["precision"] for metric in label_metrics),
    "macro_recall": _mean(metric["recall"] for metric in label_metrics),
    "macro_f1": _mean(metric["f1"] for metric in label_metrics),
    "weighted_f1": _weighted_f1(label_metrics),
    "labels": label_metrics,
    "confusion_matrix": _confusion_matrix(label_ids, records),
  }


def build_prediction_quality(
  prediction_dataset_id: str,
  label_ids: list[str],
  records: list[dict[str, Any]],
) -> dict[str, Any]:
  settled = [record for record in records if record["evaluation_status"] == "settled"]
  metrics = calculate_prediction_metrics(prediction_dataset_id, label_ids, settled)
  predicted_count = sum(record["quality_status"] == "predicted" for record in records)
  metrics.update({
    "total_count": len(records),
    "predicted_count": predicted_count,
    "pending_count": sum(record["evaluation_status"] == "pending" for record in records),
    "unresolved_count": sum(record["evaluation_status"] == "unresolved" for record in records),
    "trend": _monthly_trend(prediction_dataset_id, label_ids, settled),
    "records": records,
  })
  return metrics


def _calculate_label_metrics(label_ids: list[str], records: list[dict[str, Any]]) -> list[dict[str, Any]]:
  actual_counts = Counter(str(record["actual_label_id"]) for record in records)
  predicted_counts = Counter(str(record["predicted_label_id"]) for record in records)
  true_positives = Counter(
    str(record["actual_label_id"])
    for record in records
    if record["predicted_label_id"] == record["actual_label_id"]
  )
  return [_label_metric(label_id, actual_counts, predicted_counts, true_positives) for label_id in label_ids]


def _label_metric(
  label_id: str,
  actual_counts: Counter[str],
  predicted_counts: Counter[str],
  true_positives: Counter[str],
) -> dict[str, Any]:
  support = actual_counts[label_id]
  predicted_count = predicted_counts[label_id]
  true_positive = true_positives[label_id]
  precision = _ratio(true_positive, predicted_count)
  recall = _ratio(true_positive, support)
  f1 = None if support == 0 and predicted_count == 0 else _f1(true_positive, support, predicted_count)
  return {
    "label_id": label_id,
    "support": support,
    "predicted_count": predicted_count,
    "true_positive": true_positive,
    "precision": precision,
    "recall": recall,
    "f1": f1,
  }


def _ratio(numerator: int, denominator: int) -> float | None:
  return None if denominator == 0 else numerator / denominator


def _f1(true_positive: int, support: int, predicted_count: int) -> float:
  denominator = support + predicted_count
  return 0.0 if denominator == 0 else 2 * true_positive / denominator


def _mean(values: Any) -> float | None:
  calculated = [value for value in values if value is not None]
  return None if not calculated else sum(calculated) / len(calculated)


def _weighted_f1(label_metrics: list[dict[str, Any]]) -> float | None:
  support = sum(metric["support"] for metric in label_metrics)
  if support == 0:
    return None
  return sum((metric["f1"] or 0.0) * metric["support"] for metric in label_metrics) / support


def _confusion_matrix(label_ids: list[str], records: list[dict[str, Any]]) -> list[dict[str, Any]]:
  counts = Counter(
    (str(record["actual_label_id"]), str(record["predicted_label_id"]))
    for record in records
  )
  return [
    {
      "actual_label_id": actual_label_id,
      "counts": {predicted_label_id: counts[(actual_label_id, predicted_label_id)] for predicted_label_id in label_ids},
    }
    for actual_label_id in label_ids
  ]


def _monthly_trend(
  prediction_dataset_id: str,
  label_ids: list[str],
  records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
  periods: dict[str, list[dict[str, Any]]] = {}
  for record in records:
    signal_time = record.get("signal_time")
    if not isinstance(signal_time, datetime):
      continue
    periods.setdefault(signal_time.strftime("%Y-%m"), []).append(record)
  trend: list[dict[str, Any]] = []
  for period, period_records in periods.items():
    metrics = calculate_prediction_metrics(prediction_dataset_id, label_ids, period_records)
    trend.append({
      "period": period,
      "evaluated_count": metrics["evaluated_count"],
      "accuracy": metrics["accuracy"],
      "macro_f1": metrics["macro_f1"],
    })
  return trend
