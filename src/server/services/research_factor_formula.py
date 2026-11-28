"""Controlled factor-formula parsing and daily time-series evaluation."""

from __future__ import annotations

import ast
import math
from dataclasses import dataclass
from decimal import Decimal
from statistics import fmean, pstdev
from typing import Any


_FIELDS = {"open", "high", "low", "close", "pre_close", "pct_chg", "volume", "amount"}
_WINDOW_FUNCTIONS = {"MA", "STD", "RSI", "RET", "ZSCORE"}
_ALLOWED_NODES = (
  ast.Expression, ast.BinOp, ast.UnaryOp, ast.Call, ast.Name, ast.Constant,
  ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.USub, ast.UAdd,
)


@dataclass(frozen=True)
class FactorFormula:
  expression: str
  required_window: int
  tree: ast.Expression

  def evaluate(self, rows: list[dict[str, Any]], index: int) -> float | None:
    value = _evaluate_node(self.tree.body, rows, index)
    return value if value is not None and math.isfinite(value) else None


def compile_factor_formula(expression: str) -> FactorFormula:
  try:
    tree = ast.parse(expression, mode="eval")
  except SyntaxError as error:
    raise ValueError(f"因子公式语法错误：{error.msg}") from error
  windows = _validate_formula(tree)
  return FactorFormula(expression=expression, required_window=max(windows, default=1), tree=tree)


def _validate_formula(tree: ast.Expression) -> list[int]:
  windows: list[int] = []
  for node in ast.walk(tree):
    if isinstance(node, ast.Attribute):
      raise ValueError("因子公式不允许属性访问")
    if not isinstance(node, _ALLOWED_NODES):
      raise ValueError(f"因子公式不允许 {type(node).__name__}")
    if isinstance(node, ast.Name) and node.id not in _FIELDS | _WINDOW_FUNCTIONS | {"ABS"}:
      raise ValueError(f"因子公式不允许字段或函数 {node.id}")
    if isinstance(node, ast.Call):
      windows.append(_validate_call(node))
  return windows


def _validate_call(node: ast.Call) -> int:
  if not isinstance(node.func, ast.Name):
    raise ValueError("因子公式不允许属性调用")
  function_name = node.func.id
  if function_name == "ABS" and len(node.args) == 1 and not node.keywords:
    return 1
  if function_name not in _WINDOW_FUNCTIONS or len(node.args) != 2 or node.keywords:
    raise ValueError("因子函数只允许 MA、STD、RSI、RET、ZSCORE 或 ABS")
  window_node = node.args[1]
  if not isinstance(window_node, ast.Constant) or not isinstance(window_node.value, int):
    raise ValueError("因子窗口必须是整数常量")
  if not 2 <= window_node.value <= 500:
    raise ValueError("因子窗口必须在 2 到 500 之间")
  return window_node.value + (1 if function_name in {"RSI", "RET"} else 0)


def _evaluate_node(node: ast.AST, rows: list[dict[str, Any]], index: int) -> float | None:
  if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
    return float(node.value)
  if isinstance(node, ast.Name):
    return _number(rows[index].get(node.id))
  if isinstance(node, ast.UnaryOp):
    return _apply_unary(node, _evaluate_node(node.operand, rows, index))
  if isinstance(node, ast.BinOp):
    return _apply_binary(node, _evaluate_node(node.left, rows, index), _evaluate_node(node.right, rows, index))
  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
    return _evaluate_call(node.func.id, node.args, rows, index)
  return None


def _apply_unary(node: ast.UnaryOp, value: float | None) -> float | None:
  if value is None:
    return None
  if isinstance(node.op, ast.USub):
    return -value
  if isinstance(node.op, ast.UAdd):
    return value
  return None


def _apply_binary(node: ast.BinOp, left: float | None, right: float | None) -> float | None:
  if left is None or right is None:
    return None
  if isinstance(node.op, ast.Add):
    return left + right
  if isinstance(node.op, ast.Sub):
    return left - right
  if isinstance(node.op, ast.Mult):
    return left * right
  if isinstance(node.op, ast.Div):
    return None if right == 0 else left / right
  if isinstance(node.op, ast.Mod):
    return None if right == 0 else left % right
  return None


def _evaluate_call(name: str, args: list[ast.expr], rows: list[dict[str, Any]], index: int) -> float | None:
  if name == "ABS":
    value = _evaluate_node(args[0], rows, index)
    return None if value is None else abs(value)
  window = int(args[1].value)
  values = _window_values(args[0], rows, index, window + (1 if name in {"RSI", "RET"} else 0))
  if values is None:
    return None
  if name == "MA":
    return fmean(values)
  if name == "STD":
    return pstdev(values)
  if name == "RET":
    return None if values[0] == 0 else values[-1] / values[0] - 1
  if name == "ZSCORE":
    deviation = pstdev(values)
    return None if deviation == 0 else (values[-1] - fmean(values)) / deviation
  return _rsi(values)


def _window_values(node: ast.expr, rows: list[dict[str, Any]], index: int, size: int) -> list[float] | None:
  if index + 1 < size:
    return None
  values = [_evaluate_node(node, rows, offset) for offset in range(index - size + 1, index + 1)]
  return None if any(value is None for value in values) else [float(value) for value in values]


def _rsi(values: list[float]) -> float | None:
  gains = [max(current - previous, 0.0) for previous, current in zip(values, values[1:])]
  losses = [max(previous - current, 0.0) for previous, current in zip(values, values[1:])]
  average_loss = fmean(losses)
  if average_loss == 0:
    return 100.0 if fmean(gains) > 0 else None
  relative_strength = fmean(gains) / average_loss
  return 100 - 100 / (1 + relative_strength)


def _number(value: object) -> float | None:
  if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
    return None
  number = float(value)
  return number if math.isfinite(number) else None
