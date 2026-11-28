"""Business operations for versioned research signal assets."""

from __future__ import annotations

from typing import Any
from datetime import date, datetime, time
from hashlib import sha256
import json
from zoneinfo import ZoneInfo
from uuid import uuid4

from src.server.database import research_signal_assets as repository
from src.server.models.research_signals import (
  AppendPredictionRecordsRequest,
  BacktestLinkUpsertRequest,
  CreateActionPolicyRequest,
  CreateLabelSchemaRequest,
  CreateModelVersionRequest,
  CreatePredictionDatasetRequest,
  CreateSignalDatasetRequest,
  ComputeFactorValuesRequest,
  CreateFactorDefinitionRequest,
  RunPredictionDatasetRequest,
  SetPredictionEvaluationsRequest,
)
from src.server.services.research_factor_formula import compile_factor_formula
from src.server.services.research_model_contract import execute_model_source, validate_model_source
from src.server.services.research_prediction_metrics import build_prediction_quality


class ResearchSignalService:
  """Keep research-side versioning and signal publication out of API routes."""

  async def create_label_schema(self, user_id: str, request: CreateLabelSchemaRequest) -> dict[str, Any]:
    return await repository.create_label_schema(user_id, request.model_dump())

  async def publish_label_schema(self, user_id: str, label_schema_id: str) -> dict[str, Any] | None:
    return await repository.publish_label_schema(user_id, label_schema_id)

  async def list_label_schemas(self, user_id: str) -> list[dict[str, Any]]:
    return await repository.list_label_schemas(user_id)

  async def create_action_policy(self, user_id: str, request: CreateActionPolicyRequest) -> dict[str, Any]:
    return await repository.create_action_policy(user_id, request.model_dump())

  async def publish_action_policy(self, user_id: str, action_policy_id: str) -> dict[str, Any] | None:
    return await repository.publish_action_policy(user_id, action_policy_id)

  async def list_action_policies(self, user_id: str) -> list[dict[str, Any]]:
    return await repository.list_action_policies(user_id)

  async def create_model_version(self, user_id: str, request: CreateModelVersionRequest) -> dict[str, Any]:
    input_contract, report, source_hash = validate_model_source(request.source_code)
    factor = await repository.get_factor_definition(user_id, str(request.factor_definition_id))
    if factor is None or factor["status"] != "published":
      raise ValueError("模型只能绑定已发布因子版本")
    source = _model_factor_source(input_contract)
    expected = f"factor:{factor['factor_key']}:{factor['version']}"
    if source != expected:
      raise ValueError(f"模型源码引用的因子版本 {source} 与所选因子版本 {expected} 不一致")
    payload = request.model_dump()
    payload.update({"input_contract": input_contract, "validation_report": report, "source_hash": source_hash})
    return await repository.create_model_version(user_id, payload)

  async def publish_model_version(self, user_id: str, model_version_id: str) -> dict[str, Any] | None:
    return await repository.publish_model_version(user_id, model_version_id)

  async def list_model_versions(self, user_id: str) -> list[dict[str, Any]]:
    return await repository.list_model_versions(user_id)

  async def create_prediction_dataset(self, user_id: str, request: CreatePredictionDatasetRequest) -> dict[str, Any]:
    context = await repository.get_prediction_creation_context(
      user_id,
      str(request.model_version_id),
      str(request.factor_value_dataset_id),
    )
    if context is None:
      raise ValueError("模型版本或因子值数据集不存在或无权访问")
    _validate_prediction_binding(request, context)
    return await repository.create_prediction_dataset(user_id, request.model_dump())

  async def create_factor_definition(self, user_id: str, request: CreateFactorDefinitionRequest) -> dict[str, Any]:
    formula = compile_factor_formula(request.formula)
    payload = request.model_dump()
    payload.update({
      "formula_hash": sha256(request.formula.encode("utf-8")).hexdigest(),
      "source_type": "formula",
      "source_code": request.formula,
      "source_hash": sha256(request.formula.encode("utf-8")).hexdigest(),
      "required_window": formula.required_window,
      "input_contract": {"timeframe": request.timeframe, "requiredWindow": formula.required_window},
      "output_contract": {"type": "number", "frequency": request.timeframe},
      "validation_report": {"valid": True, "engine": "research-factor-formula-v1"},
    })
    return await repository.create_factor_definition(user_id, payload)

  async def publish_factor_definition(self, user_id: str, factor_definition_id: str) -> dict[str, Any] | None:
    return await repository.publish_factor_definition(user_id, factor_definition_id)

  async def list_factor_definitions(self, user_id: str) -> list[dict[str, Any]]:
    return await repository.list_factor_definitions(user_id)

  async def compute_factor_values(self, user_id: str, request: ComputeFactorValuesRequest) -> dict[str, Any]:
    definition = await repository.get_factor_definition(user_id, str(request.factor_definition_id))
    if definition is None or definition["status"] != "published":
      raise ValueError("因子值数据集只能引用已发布因子版本")
    if definition.get("source_type", "formula") != "formula":
      raise ValueError("Python 因子将在后续计算阶段启用，当前只能计算公式因子")
    if definition["timeframe"] != "1d":
      raise ValueError("首期仅支持 1d 因子计算")
    formula = compile_factor_formula(definition["formula"])
    rows = await repository.fetch_factor_source_rows(request.instrument, request.end_date, 500 + formula.required_window)
    values = _factor_values_for_range(request, formula, rows)
    if not values:
      raise ValueError("请求范围内没有可计算的日线行情")
    payload = {**request.model_dump(), "timeframe": definition["timeframe"]}
    return await repository.create_factor_value_dataset(user_id, payload, values)

  async def list_factor_value_datasets(self, user_id: str) -> list[dict[str, Any]]:
    return await repository.list_factor_value_datasets(user_id)

  async def list_factor_value_records(self, user_id: str, factor_value_dataset_id: str, limit: int) -> list[dict[str, Any]]:
    return await repository.list_factor_value_records(user_id, factor_value_dataset_id, limit)

  async def list_factor_price_preview(self, user_id: str, factor_value_dataset_id: str, limit: int) -> list[dict[str, Any]]:
    return await repository.list_factor_price_preview(user_id, factor_value_dataset_id, limit)

  async def append_prediction_records(
    self,
    user_id: str,
    prediction_dataset_id: str,
    request: AppendPredictionRecordsRequest,
  ) -> int:
    records = [record.model_dump() for record in request.records]
    return await repository.append_prediction_records(user_id, prediction_dataset_id, records)

  async def run_prediction_dataset(
    self,
    user_id: str,
    prediction_dataset_id: str,
    request: RunPredictionDatasetRequest,
  ) -> dict[str, int]:
    context = await repository.get_prediction_execution_context(user_id, prediction_dataset_id)
    if context is None or context["status"] != "draft":
      raise ValueError("预测数据集不存在或不可执行推理")
    contract, _, _ = validate_model_source(context["source_code"])
    _validate_prediction_execution(context, contract, request)
    rows = await repository.list_prediction_factor_records(
      str(context["factor_value_dataset_id"]), request.start_date, request.end_date,
    )
    calendar_dates = await repository.fetch_next_trade_dates(request.start_date, (request.end_date - request.start_date).days + 30)
    records = _build_prediction_records(context, contract, rows, calendar_dates)
    if not records:
      raise ValueError("请求范围内没有冻结的因子值记录")
    await repository.append_prediction_records(user_id, prediction_dataset_id, records)
    predicted = sum(record["quality_status"] == "predicted" for record in records)
    return {"accepted": len(records), "predicted": predicted, "missing": len(records) - predicted}

  async def list_prediction_datasets(self, user_id: str) -> list[dict[str, Any]]:
    return await repository.list_prediction_datasets(user_id)

  async def set_prediction_evaluations(
    self,
    user_id: str,
    prediction_dataset_id: str,
    request: SetPredictionEvaluationsRequest,
  ) -> int:
    records = [record.model_dump() for record in request.records]
    return await repository.set_prediction_evaluations(user_id, prediction_dataset_id, records)

  async def get_prediction_metrics(self, user_id: str, prediction_dataset_id: str) -> dict[str, Any]:
    dataset, records, label_ids = await repository.get_prediction_metrics(user_id, prediction_dataset_id)
    return build_prediction_quality(str(dataset["prediction_dataset_id"]), label_ids, records)

  async def build_signal_dataset(self, user_id: str, request: CreateSignalDatasetRequest) -> dict[str, Any]:
    return await repository.build_signal_dataset(user_id, request.model_dump())

  async def list_signal_datasets(self, user_id: str) -> list[dict[str, Any]]:
    return await repository.list_signal_datasets(user_id)

  async def get_signal_dataset(self, user_id: str, signal_dataset_id: str) -> dict[str, Any] | None:
    return await repository.get_signal_dataset(user_id, signal_dataset_id)

  async def list_signal_records(
    self,
    user_id: str,
    signal_dataset_id: str,
    limit: int,
    offset: int = 0,
    instrument: str | None = None,
    timeframe: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
  ) -> tuple[list[dict[str, Any]], bool]:
    return await repository.list_signal_records(
      user_id, signal_dataset_id, limit, offset, instrument, timeframe, start_date, end_date,
    )

  async def upsert_backtest_link(self, request: BacktestLinkUpsertRequest) -> dict[str, Any]:
    return await repository.upsert_backtest_link(request.model_dump())

  async def list_backtest_links(self, user_id: str, limit: int = 100) -> list[dict[str, Any]]:
    return await repository.list_backtest_links(user_id, limit)


def _factor_values_for_range(
  request: ComputeFactorValuesRequest,
  formula: Any,
  rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
  timezone = ZoneInfo("Asia/Shanghai")
  values: list[dict[str, Any]] = []
  for index, row in enumerate(rows):
    trade_date = row["trade_date"]
    if trade_date < request.start_date:
      continue
    factor_value = formula.evaluate(rows, index)
    factor_time = datetime.combine(trade_date, time(15, 0), tzinfo=timezone)
    values.append({
      "instrument": request.instrument,
      "factor_time": factor_time,
      "available_at": factor_time,
      "factor_value": factor_value,
      "quality_status": "calculated" if factor_value is not None else "missing_input",
    })
  return values


def _parse_factor_source(source: str) -> tuple[str, int]:
  parts = source.split(":")
  if len(parts) != 3 or not parts[1] or not parts[2].isdigit() or int(parts[2]) < 1:
    raise ValueError(f"因子来源格式应为 factor:<factorKey>:<version>：{source}")
  return parts[1], int(parts[2])


def _model_factor_source(contract: dict[str, Any]) -> str:
  definitions = contract.get("features")
  if not isinstance(definitions, dict) or not definitions:
    raise ValueError("模型输入契约的特征定义无效")
  sources: set[str] = set()
  for definition in definitions.values():
    source = definition.get("source") if isinstance(definition, dict) else None
    if not isinstance(source, str) or not source.startswith("factor:"):
      raise ValueError(f"冻结因子预测不允许使用实时行情或未绑定的特征来源：{source}")
    factor_key, version = _parse_factor_source(source)
    sources.add(f"factor:{factor_key}:{version}")
  if len(sources) != 1:
    raise ValueError("首期预测任务只能绑定一个因子版本")
  return next(iter(sources))


def _validate_prediction_binding(request: CreatePredictionDatasetRequest, context: dict[str, Any]) -> None:
  if context["model_status"] != "published":
    raise ValueError("预测数据集只能引用已发布模型")
  if str(context["model_label_schema_id"]) != str(request.label_schema_id):
    raise ValueError("预测数据集标签池必须与模型绑定的标签池一致")
  if (
    context["model_factor_definition_id"] is None
    or context["model_factor_definition_id"] != context["dataset_factor_definition_id"]
  ):
    raise ValueError("所选因子值数据集必须来自模型绑定的因子版本")
  if context["factor_dataset_status"] != "generated":
    raise ValueError("预测数据集只能引用已生成的因子值数据集")
  if (
    request.timeframe != "1d"
    or context["input_contract"].get("timeframe") != request.timeframe
    or context["factor_timeframe"] != request.timeframe
  ):
    raise ValueError("模型、预测任务与因子值数据集的周期必须一致，首期仅支持 1d")
  source = _model_factor_source(context["input_contract"])
  expected = f"factor:{context['factor_key']}:{context['factor_version']}"
  if source != expected:
    raise ValueError(f"模型引用的因子版本 {source} 与所选因子值数据集 {expected} 不一致")


def _validate_prediction_execution(
  context: dict[str, Any],
  contract: dict[str, Any],
  request: RunPredictionDatasetRequest,
) -> None:
  if context.get("factor_value_dataset_id") is None:
    raise ValueError("旧预测任务未绑定因子值数据集，请重新建立预测任务")
  if context["factor_dataset_status"] != "generated":
    raise ValueError("预测任务绑定的因子值数据集不可用")
  if (
    context["timeframe"] != "1d"
    or contract.get("timeframe") != context["timeframe"]
    or context["factor_timeframe"] != context["timeframe"]
  ):
    raise ValueError("模型、预测任务与因子值数据集的周期必须一致，首期仅支持 1d")
  source = _model_factor_source(contract)
  expected = f"factor:{context['factor_key']}:{context['factor_version']}"
  if source != expected:
    raise ValueError(f"模型引用的因子版本 {source} 与绑定因子值数据集 {expected} 不一致")
  if request.start_date < context["factor_start_date"] or request.end_date > context["factor_end_date"]:
    raise ValueError(
      f"预测区间必须位于因子值数据集范围 "
      f"{context['factor_start_date']} 至 {context['factor_end_date']} 内"
    )


def _build_prediction_records(
  context: dict[str, Any],
  contract: dict[str, Any],
  rows: list[dict[str, Any]],
  calendar_dates: list[date],
) -> list[dict[str, Any]]:
  source_dates = [row["factor_time"].date() for row in rows]
  next_dates = _next_trade_dates(source_dates, calendar_dates)
  label_ids = {str(label["label_id"]) for label in context["label_definitions"]}
  expected_source = f"factor:{context['factor_key']}:{context['factor_version']}"
  records: list[dict[str, Any]] = []
  for row in rows:
    records.append(_build_prediction_record(context, row, next_dates, contract, label_ids, expected_source))
  return records


def _next_trade_dates(source_dates: list[date], calendar_dates: list[date]) -> dict[date, date]:
  next_dates: dict[date, date] = {}
  calendar_index = 0
  for current in source_dates:
    while calendar_index < len(calendar_dates) and calendar_dates[calendar_index] <= current:
      calendar_index += 1
    if calendar_index < len(calendar_dates):
      next_dates[current] = calendar_dates[calendar_index]
  return next_dates


def _build_prediction_record(
  context: dict[str, Any],
  row: dict[str, Any],
  next_dates: dict[date, date],
  contract: dict[str, Any],
  label_ids: set[str],
  expected_source: str,
) -> dict[str, Any]:
  timezone = ZoneInfo("Asia/Shanghai")
  cutoff = row["factor_time"]
  available_at = row["available_at"]
  factor_date = cutoff.date()
  effective_at = _effective_time(next_dates.get(factor_date), timezone)
  if available_at > effective_at:
    raise ValueError("冻结因子值的可用时点晚于预测生效时点")
  features = _build_frozen_feature_values(contract, row, expected_source)
  base = _prediction_record_base(context["factor_instrument"], cutoff, available_at, effective_at, features)
  diagnostic = {
    "factorValueDatasetId": str(context["factor_value_dataset_id"]),
    "factorTime": cutoff.isoformat(),
    "featureCutoff": cutoff.isoformat(),
  }
  if features is None:
    return {**base, "quality_status": "missing_input", "diagnostic": {**diagnostic, "reason": "required_feature_missing"}}
  label = execute_model_source(context["source_code"], features)
  if label not in label_ids:
    raise ValueError(f"模型返回了标签池外的标签：{label}")
  return {**base, "predicted_label_id": label, "quality_status": "predicted", "diagnostic": diagnostic}


def _effective_time(next_date: date | None, timezone: ZoneInfo) -> datetime:
  if next_date is None:
    raise ValueError("缺少下一交易日，无法确定信号生效时点")
  return datetime.combine(next_date, time(9, 30), tzinfo=timezone)


def _prediction_record_base(
  instrument: str,
  cutoff: datetime,
  available_at: datetime,
  effective_at: datetime,
  features: dict[str, float] | None,
) -> dict[str, Any]:
  feature_hash = None if features is None else sha256(json.dumps(features, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
  return {
    "signal_id": uuid4(), "instrument": instrument, "signal_time": available_at, "available_at": available_at,
    "effective_at": effective_at, "feature_cutoff": cutoff, "prediction_time": available_at,
    "execution_time": effective_at, "sequence": 1, "feature_input_hash": feature_hash,
  }


def _build_frozen_feature_values(
  contract: dict[str, Any],
  row: dict[str, Any],
  expected_source: str,
) -> dict[str, float] | None:
  if row["quality_status"] != "calculated":
    return None
  value = _finite_number(row["factor_value"])
  if value is None:
    return None
  definitions = contract.get("features")
  if not isinstance(definitions, dict):
    raise ValueError("模型输入契约的特征定义无效")
  values: dict[str, float] = {}
  for name, definition in definitions.items():
    source = definition.get("source") if isinstance(definition, dict) else None
    if source != expected_source:
      raise ValueError(f"模型特征来源 {source} 与绑定因子值数据集 {expected_source} 不一致")
    values[str(name)] = value
  return values


def _finite_number(value: object) -> float | None:
  try:
    number = float(value)
  except (TypeError, ValueError):
    return None
  return number if number == number and abs(number) != float("inf") else None
