from types import SimpleNamespace

import pandas as pd

from scripts.run_stock_selection_counterfactual_features import (
  _metrics,
  _with_risk_levels,
)


def test_metrics_persists_extreme_momentum_risk_input() -> None:
  row = SimpleNamespace(
    **{key: 1.0 for key in (
      "close", "ma20", "ma60", "ma120", "slope20_5", "slope60_20",
      "slope120_20", "near60", "near120", "rs_percentile",
      "max_drawdown60", "atr_ratio", "amount20", "high60_prev",
      "breakout_volume_ratio", "pullback_volume_ratio", "high_close20",
      "max_return_10d_30d",
    )}
  )

  assert _metrics(row)["max_return_10d_30d"] == 1.0


def test_risk_levels_are_only_added_to_baseline_candidates() -> None:
  frame = pd.DataFrame([
    {
      "baseline_candidate": True,
      "atr_ratio": 0.04,
      "max_drawdown60": 0.10,
      "max_return_10d_30d": 0.20,
    },
    {
      "baseline_candidate": True,
      "atr_ratio": 0.06,
      "max_drawdown60": 0.10,
      "max_return_10d_30d": 0.20,
    },
    {
      "baseline_candidate": False,
      "atr_ratio": 0.07,
      "max_drawdown60": 0.19,
      "max_return_10d_30d": 0.70,
    },
  ])

  result = _with_risk_levels(frame)

  assert result["risk_level"].tolist() == ["NORMAL", "ELEVATED", None]
