from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from src.server.models.research_signals import PredictionRecordInput
from src.server.services.research_model_contract import execute_model_source, validate_model_source


VALID_SOURCE = """
INPUT_CONTRACT = {
  'timeframe': '1d',
  'features': {'close': {'source': 'market.close'}},
  'missingPolicy': 'skip_signal',
}

def predict(features):
  return 'UP' if abs(features['close']) > 0 else 'DOWN'
"""


def test_validate_model_source_extracts_literal_contract() -> None:
  contract, report, source_hash = validate_model_source(VALID_SOURCE)

  assert contract['timeframe'] == '1d'
  assert report['valid'] is True
  assert len(source_hash) == 64


def test_validate_model_source_rejects_imports() -> None:
  source = VALID_SOURCE.replace("INPUT_CONTRACT", "import os\n\nINPUT_CONTRACT", 1)

  with pytest.raises(ValueError, match='Import'):
    validate_model_source(source)


def test_validate_model_source_rejects_attribute_access() -> None:
  source = VALID_SOURCE.replace("abs(features['close'])", "features.get('close')")

  with pytest.raises(ValueError, match="调用"):
    validate_model_source(source)


def test_execute_model_source_only_exposes_numeric_features() -> None:
  assert execute_model_source(VALID_SOURCE, {"close": 1.0}) == "UP"

  with pytest.raises(ValueError, match="有限数值"):
    execute_model_source(VALID_SOURCE, {"close": float("nan")})


def test_prediction_record_requires_label_for_predicted_status() -> None:
  now = datetime.now(UTC)

  with pytest.raises(ValidationError, match='predicted_label_id'):
    PredictionRecordInput(
      instrument='000001.SZ',
      signal_time=now,
      available_at=now,
      effective_at=now + timedelta(seconds=1),
      sequence=1,
      quality_status='predicted',
    )


def test_prediction_record_keeps_microsecond_effective_time() -> None:
  now = datetime(2026, 9, 1, 9, 30, 5, 123456, tzinfo=UTC)
  record = PredictionRecordInput(
    instrument='000001.SZ',
    signal_time=now,
    available_at=now,
    effective_at=now + timedelta(microseconds=1),
    sequence=1,
    predicted_label_id='RANGE_UP',
    quality_status='predicted',
  )

  assert record.effective_at.microsecond == 123457
