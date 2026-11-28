from datetime import date, timedelta

import pandas as pd

from scripts.run_stock_selection_risk_position_research import (
  BASELINE_POLICY,
  PositionPolicy,
  apply_position_policy,
  select_position_policy,
)


def _training_frame() -> pd.DataFrame:
  rows = []
  for tier, net_return, drawdown in (
    ("NORMAL", 0.03, -0.08),
    ("ELEVATED", 0.02, -0.12),
    ("HIGH", -0.10, -0.25),
  ):
    for offset in range(25):
      rows.append({
        "risk_level": tier,
        "signal_date": date(2025, 1, 1) + timedelta(days=offset),
        "net_return": net_return,
        "excess_return": net_return,
        "max_drawdown": drawdown,
      })
  return pd.DataFrame(rows)


def test_position_policy_scales_return_and_drawdown_without_changing_exit() -> None:
  frame = _training_frame().iloc[[50]].copy()
  frame["exit_date"] = date(2025, 2, 1)
  policy = PositionPolicy("half_high", 1.0, 1.0, 0.5)

  result = apply_position_policy(frame, policy)

  assert result.iloc[0]["portfolio_return"] == -0.05
  assert result.iloc[0]["weighted_max_drawdown"] == -0.125
  assert result.iloc[0]["exit_date"] == date(2025, 2, 1)


def test_training_selects_lower_high_risk_weight_when_tail_improves() -> None:
  policies = (
    BASELINE_POLICY,
    PositionPolicy("half_high", 1.0, 1.0, 0.5),
    PositionPolicy("skip_high", 1.0, 1.0, 0.0),
  )

  selected = select_position_policy(_training_frame(), policies)

  assert selected.key == "skip_high"


def test_training_falls_back_when_a_reduced_tier_is_too_small() -> None:
  frame = _training_frame().loc[lambda value: value["risk_level"] != "HIGH"]

  selected = select_position_policy(frame)

  assert selected == BASELINE_POLICY
