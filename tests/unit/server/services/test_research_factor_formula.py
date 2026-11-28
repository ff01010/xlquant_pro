import pytest
from decimal import Decimal

from src.server.services.research_factor_formula import compile_factor_formula


ROWS = [
  {"close": 10.0, "volume": 100.0},
  {"close": 12.0, "volume": 110.0},
  {"close": 14.0, "volume": 120.0},
]


def test_calculates_rolling_factor_and_keeps_warmup_missing() -> None:
  formula = compile_factor_formula("close / MA(close, 2) - 1")

  assert formula.required_window == 2
  assert formula.evaluate(ROWS, 0) is None
  assert formula.evaluate(ROWS, 2) == pytest.approx(14 / 13 - 1)


def test_calculates_rsi_with_required_prior_value() -> None:
  formula = compile_factor_formula("RSI(close, 2)")

  assert formula.required_window == 3
  assert formula.evaluate(ROWS, 1) is None
  assert formula.evaluate(ROWS, 2) == 100.0


def test_rejects_python_attribute_access_and_unapproved_names() -> None:
  with pytest.raises(ValueError, match="属性访问"):
    compile_factor_formula("close.real")
  with pytest.raises(ValueError, match="不允许字段"):
    compile_factor_formula("unknown_field + 1")


def test_accepts_database_decimal_values() -> None:
  formula = compile_factor_formula("MA(close, 2)")
  rows = [{"close": Decimal("10")}, {"close": Decimal("12")}]

  assert formula.evaluate(rows, 1) == 11.0
