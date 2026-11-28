"""Validation and execution for the initial controlled research-model source."""

from __future__ import annotations

import ast
import hashlib
import math
from typing import Any, Callable


_SAFE_FUNCTIONS: dict[str, Callable[..., object]] = {
  "abs": abs,
  "max": max,
  "min": min,
  "round": round,
}
_ALLOWED_NODES = (
  ast.Module, ast.Assign, ast.AnnAssign, ast.FunctionDef, ast.arguments, ast.arg,
  ast.Expr, ast.Return, ast.If, ast.Name, ast.Load, ast.Store, ast.Constant,
  ast.Dict, ast.List, ast.Tuple, ast.Subscript, ast.BinOp, ast.UnaryOp,
  ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.keyword, ast.Add, ast.Sub,
  ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd,
  ast.Not, ast.And, ast.Or, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt,
  ast.GtE, ast.In, ast.NotIn,
)


def validate_model_source(source_code: str) -> tuple[dict[str, object], dict[str, object], str]:
  """Validate source before it is persisted or executed by the inference worker."""

  module = _parse_source(source_code)
  _validate_controlled_syntax(module)
  input_contract = _find_input_contract(module)
  _validate_input_contract(input_contract)
  _validate_predict_signature(module)
  source_hash = hashlib.sha256(source_code.encode("utf-8")).hexdigest()
  report = {"valid": True, "checks": ["syntax", "controlled_ast", "input_contract", "predict_signature"]}
  return input_contract, report, source_hash


def execute_model_source(source_code: str, features: dict[str, float]) -> str:
  """Run a validated predict function with only numeric feature values and safe helpers."""

  validate_model_source(source_code)
  _validate_feature_values(features)
  namespace: dict[str, object] = {"__builtins__": {}, **_SAFE_FUNCTIONS}
  exec(compile(source_code, "<research-model>", "exec"), namespace, namespace)
  result = namespace["predict"](dict(features))
  if not isinstance(result, str) or not result:
    raise ValueError("predict 必须返回非空字符串标签")
  return result


def _parse_source(source_code: str) -> ast.Module:
  try:
    return ast.parse(source_code, mode="exec")
  except SyntaxError as error:
    raise ValueError(f"模型源码语法错误：{error.msg}") from error


def _validate_controlled_syntax(module: ast.Module) -> None:
  for node in ast.walk(module):
    if not isinstance(node, _ALLOWED_NODES):
      raise ValueError(f"模型源码不允许 {type(node).__name__}")
    if isinstance(node, ast.Attribute):
      raise ValueError("模型源码不允许属性访问")
    if isinstance(node, ast.Name) and node.id.startswith("__"):
      raise ValueError("模型源码不允许双下划线名称")
    if isinstance(node, ast.Call):
      _validate_call(node)
  _validate_module_body(module)
  _validate_module_assignments(module)


def _validate_module_body(module: ast.Module) -> None:
  functions = [node for node in module.body if isinstance(node, ast.FunctionDef)]
  if len(functions) != 1 or functions[0].name != "predict":
    raise ValueError("模型源码只能定义一个 predict 函数")
  for node in module.body:
    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.FunctionDef)):
      continue
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
      continue
    raise ValueError("模型源码模块层只能声明常量和 predict 函数")
  if functions[0].decorator_list:
    raise ValueError("predict 不允许装饰器")
  for statement in functions[0].body:
    if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return, ast.If)):
      continue
    raise ValueError(f"predict 不允许 {type(statement).__name__}")


def _validate_call(node: ast.Call) -> None:
  if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCTIONS:
    raise ValueError("模型源码只允许调用 abs、min、max、round")


def _validate_module_assignments(module: ast.Module) -> None:
  for node in module.body:
    if not isinstance(node, (ast.Assign, ast.AnnAssign)):
      continue
    value = node.value
    try:
      ast.literal_eval(value)
    except ValueError as error:
      raise ValueError("模型源码模块层只能使用字面量常量") from error
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    if any(not isinstance(target, ast.Name) for target in targets):
      raise ValueError("模型源码模块层只能赋值给简单名称")


def _find_input_contract(module: ast.Module) -> dict[str, object]:
  assignment = next(
    (
      node for node in module.body
      if isinstance(node, ast.Assign)
      and any(isinstance(target, ast.Name) and target.id == "INPUT_CONTRACT" for target in node.targets)
    ),
    None,
  )
  if assignment is None:
    raise ValueError("模型源码必须声明 INPUT_CONTRACT")
  try:
    contract = ast.literal_eval(assignment.value)
  except ValueError as error:
    raise ValueError("INPUT_CONTRACT 必须是字面量字典") from error
  if not isinstance(contract, dict):
    raise ValueError("INPUT_CONTRACT 必须是字典")
  return {str(key): value for key, value in contract.items()}


def _validate_input_contract(contract: dict[str, object]) -> None:
  timeframe = contract.get("timeframe")
  features = contract.get("features")
  missing_policy = contract.get("missingPolicy")
  if not isinstance(timeframe, str) or not timeframe:
    raise ValueError("INPUT_CONTRACT.timeframe 必须是非空字符串")
  if missing_policy != "skip_signal":
    raise ValueError("首期 INPUT_CONTRACT.missingPolicy 只能为 skip_signal")
  if not isinstance(features, dict) or not features:
    raise ValueError("INPUT_CONTRACT.features 必须是非空字典")
  for name, definition in features.items():
    if not isinstance(name, str) or not isinstance(definition, dict):
      raise ValueError("特征定义必须使用字符串名称和字典值")
    source = definition.get("source")
    if not isinstance(source, str) or not source:
      raise ValueError(f"特征 {name} 缺少 source")


def _validate_predict_signature(module: ast.Module) -> None:
  function = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "predict")
  arguments = function.args
  if len(arguments.args) != 1 or arguments.args[0].arg != "features":
    raise ValueError("predict 必须只接受 features 参数")
  if arguments.defaults or arguments.kw_defaults or arguments.vararg or arguments.kwarg:
    raise ValueError("predict 不允许可选参数、可变参数或关键字参数")
  if not any(isinstance(node, ast.Return) for node in ast.walk(function)):
    raise ValueError("predict 必须返回一个最终标签")


def _validate_feature_values(features: dict[str, float]) -> None:
  for name, value in features.items():
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
      raise ValueError(f"特征 {name} 必须是有限数值")
