"""Unit tests for deterministic forecast direction settlement."""

from src.server.services.forecast_evaluation_service import (
    ForecastEvaluationService,
    direction_label,
    dynamic_threshold,
)


def test_dynamic_threshold_scales_with_volatility_and_bounds_outliers():
    assert dynamic_threshold(None) == 0.005
    assert dynamic_threshold(0.002) == 0.002
    assert dynamic_threshold(0.04) == 0.02
    assert dynamic_threshold(1.0) == 0.08


def test_direction_label_has_a_neutral_band():
    threshold = 0.01

    assert direction_label(0.0101, threshold) == 'bull'
    assert direction_label(-0.0101, threshold) == 'bear'
    assert direction_label(0.01, threshold) == 'range'
    assert direction_label(-0.01, threshold) == 'range'


def test_prediction_label_rejects_unrecognized_agent_output():
    assert ForecastEvaluationService._predicted_label({'research_view': {'regime': 'bull'}}) == 'bull'
    assert ForecastEvaluationService._predicted_label({'research_view': {'regime': '上涨'}}) is None
    assert ForecastEvaluationService._predicted_label(None) is None
