from datetime import date, timedelta

import pandas as pd

from scripts.run_stock_selection_segmented_exit_research import (
  apply_segment_mapping,
  classify_market_regime,
  select_segment_mapping,
)


def test_market_regime_uses_signal_date_ma20_and_momentum() -> None:
  dates = [date(2025, 1, 1) + timedelta(days=offset) for offset in range(51)]
  closes = [float(value) for value in range(1, 31)] + [float(value) for value in range(29, 9, -1)] + [9.0]
  benchmark = pd.DataFrame({"trade_date": dates, "close": closes}).set_index(
    "trade_date"
  )
  signals = pd.DataFrame({"signal_date": [dates[25], dates[-1]]})

  result = classify_market_regime(signals, benchmark)

  assert result["market_regime"].tolist() == ["STRONG", "WEAK"]


def _result_rows(segment: str, count: int) -> list[dict[str, object]]:
  rows: list[dict[str, object]] = []
  for index in range(count):
    common = {
      "risk_level": segment,
      "stock_code": f"{index:06d}.SZ",
      "signal_date": date(2025, 1, 1) + timedelta(days=index),
    }
    rows.extend([
      {
        **common,
        "variant_key": "baseline_d20",
        "net_return": -0.10,
        "excess_return": -0.10,
        "holding_days": 20,
        "max_drawdown": -0.15,
      },
      {
        **common,
        "variant_key": "candidate",
        "net_return": -0.04,
        "excess_return": -0.04,
        "holding_days": 8,
        "max_drawdown": -0.06,
      },
    ])
  return rows


def test_segment_mapping_selects_risk_improving_candidate() -> None:
  frame = pd.DataFrame(_result_rows("HIGH", 25))

  mapping = select_segment_mapping(frame, "risk_level", minimum_cycles=20)
  selected = apply_segment_mapping(frame, "risk_level", mapping)

  assert mapping == {"HIGH": "candidate"}
  assert len(selected) == 25
  assert set(selected["variant_key"]) == {"candidate"}


def test_segment_mapping_falls_back_when_training_sample_is_small() -> None:
  frame = pd.DataFrame(_result_rows("ELEVATED", 10))

  mapping = select_segment_mapping(frame, "risk_level", minimum_cycles=20)

  assert mapping == {"ELEVATED": "baseline_d20"}
