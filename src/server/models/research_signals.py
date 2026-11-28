"""Contracts for versioned research signals consumed by backtesting."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


Visibility = Literal["private", "team"]
SignalAction = Literal["long", "short", "flat"]
LabelSchemaStatus = Literal["draft", "published", "archived"]
ActionPolicyStatus = Literal["draft", "published", "archived"]
ModelVersionStatus = Literal["draft", "validated", "published", "archived"]
PredictionDatasetStatus = Literal["draft", "generated", "evaluated", "archived"]
SignalDatasetStatus = Literal["draft", "published", "archived"]
FactorDefinitionStatus = Literal["draft", "published", "archived"]
FactorValueDatasetStatus = Literal["draft", "generated", "archived"]
BacktestRunStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class LabelDefinition(BaseModel):
  label_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  description: str = Field(min_length=1, max_length=500)


class CreateLabelSchemaRequest(BaseModel):
  schema_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  visibility: Visibility = "team"
  labels: list[LabelDefinition] = Field(min_length=2, max_length=50)

  @model_validator(mode="after")
  def validate_label_ids(self) -> "CreateLabelSchemaRequest":
    label_ids = [label.label_id for label in self.labels]
    if len(label_ids) != len(set(label_ids)):
      raise ValueError("标签标识不能重复")
    return self


class LabelSchemaResponse(BaseModel):
  label_schema_id: UUID
  schema_key: str
  version: int
  display_name: str
  visibility: Visibility
  labels: list[LabelDefinition]
  status: LabelSchemaStatus
  created_at: datetime
  published_at: datetime | None = None


class CreateActionPolicyRequest(BaseModel):
  policy_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  label_schema_id: UUID
  visibility: Visibility = "team"
  mappings: dict[str, SignalAction] = Field(min_length=1, max_length=50)


class ActionPolicyResponse(BaseModel):
  action_policy_id: UUID
  policy_key: str
  version: int
  display_name: str
  label_schema_id: UUID
  visibility: Visibility
  mappings: dict[str, SignalAction]
  status: ActionPolicyStatus
  created_at: datetime
  published_at: datetime | None = None


class CreateModelVersionRequest(BaseModel):
  model_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  label_schema_id: UUID
  factor_definition_id: UUID
  source_code: str = Field(min_length=1, max_length=200_000)
  visibility: Visibility = "team"


class ModelVersionResponse(BaseModel):
  model_version_id: UUID
  model_key: str
  version: int
  display_name: str
  label_schema_id: UUID
  factor_definition_id: UUID | None = None
  visibility: Visibility
  source_hash: str
  input_contract: dict[str, object]
  status: ModelVersionStatus
  validation_report: dict[str, object]
  created_at: datetime
  published_at: datetime | None = None


class CreatePredictionDatasetRequest(BaseModel):
  dataset_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  model_version_id: UUID
  label_schema_id: UUID
  factor_value_dataset_id: UUID
  timeframe: str = Field(min_length=1, max_length=32)
  visibility: Visibility = "team"


class PredictionRecordInput(BaseModel):
  signal_id: UUID = Field(default_factory=uuid4)
  instrument: str = Field(min_length=1, max_length=32)
  signal_time: datetime
  available_at: datetime
  effective_at: datetime
  feature_cutoff: datetime | None = None
  prediction_time: datetime | None = None
  execution_time: datetime | None = None
  sequence: int = Field(ge=1)
  predicted_label_id: str | None = Field(default=None, max_length=80)
  feature_input_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
  quality_status: str = Field(min_length=1, max_length=64)
  diagnostic: dict[str, object] = Field(default_factory=dict)

  @model_validator(mode="after")
  def validate_prediction_timing(self) -> "PredictionRecordInput":
    if self.available_at > self.effective_at:
      raise ValueError("available_at 不能晚于 effective_at")
    if self.quality_status == "predicted" and not self.predicted_label_id:
      raise ValueError("已预测记录必须包含 predicted_label_id")
    if self.quality_status != "predicted" and self.predicted_label_id:
      raise ValueError("非预测记录不能包含 predicted_label_id")
    return self


class AppendPredictionRecordsRequest(BaseModel):
  records: list[PredictionRecordInput] = Field(min_length=1, max_length=1_000)


class RunPredictionDatasetRequest(BaseModel):
  start_date: date
  end_date: date

  @model_validator(mode="after")
  def validate_run_range(self) -> "RunPredictionDatasetRequest":
    if self.start_date > self.end_date:
      raise ValueError("start_date 不能晚于 end_date")
    if (self.end_date - self.start_date).days > 366:
      raise ValueError("首期单次推理范围不能超过 366 天")
    return self


class PredictionDatasetResponse(BaseModel):
  prediction_dataset_id: UUID
  dataset_key: str
  version: int
  display_name: str
  model_version_id: UUID
  label_schema_id: UUID
  factor_value_dataset_id: UUID | None = None
  timeframe: str
  visibility: Visibility
  status: PredictionDatasetStatus
  record_count: int = 0
  created_at: datetime


class CreateFactorDefinitionRequest(BaseModel):
  factor_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  formula: str = Field(min_length=1, max_length=2_000)
  timeframe: str = Field(default="1d", min_length=1, max_length=32)
  visibility: Visibility = "team"


class FactorDefinitionResponse(BaseModel):
  factor_definition_id: UUID
  factor_key: str
  version: int
  display_name: str
  formula: str | None = None
  formula_hash: str
  source_type: Literal["formula", "python"] = "formula"
  source_code: str | None = None
  source_hash: str | None = None
  description: str = ""
  tags: list[str] = Field(default_factory=list)
  entrypoint: str | None = None
  input_contract: dict[str, object] = Field(default_factory=dict)
  parameter_schema: dict[str, object] = Field(default_factory=dict)
  output_contract: dict[str, object] = Field(default_factory=dict)
  runtime_id: str = "research-factor-v1"
  import_batch_id: UUID | None = None
  timeframe: str
  required_window: int
  visibility: Visibility
  status: FactorDefinitionStatus
  validation_report: dict[str, object]
  created_at: datetime
  published_at: datetime | None = None


class ComputeFactorValuesRequest(BaseModel):
  dataset_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  factor_definition_id: UUID
  instrument: str = Field(min_length=1, max_length=32)
  start_date: date
  end_date: date
  visibility: Visibility = "team"

  @model_validator(mode="after")
  def validate_dates(self) -> "ComputeFactorValuesRequest":
    if self.start_date > self.end_date:
      raise ValueError("start_date 不能晚于 end_date")
    return self


class FactorValueDatasetResponse(BaseModel):
  factor_value_dataset_id: UUID
  dataset_key: str
  version: int
  display_name: str
  factor_definition_id: UUID
  instrument: str
  timeframe: str
  start_date: date
  end_date: date
  visibility: Visibility
  status: FactorValueDatasetStatus
  record_count: int
  created_at: datetime
  generated_at: datetime | None = None


class FactorValueRecordResponse(BaseModel):
  instrument: str
  factor_time: datetime
  available_at: datetime
  factor_value: float | None = None
  quality_status: str


class FactorPricePreviewResponse(BaseModel):
  factor_time: datetime
  available_at: datetime
  factor_value: float | None = None
  quality_status: str
  open_price: float | None = None
  high_price: float | None = None
  low_price: float | None = None
  close_price: float | None = None
  volume: float | None = None


class PredictionEvaluationInput(BaseModel):
  signal_id: UUID
  actual_label_id: str = Field(min_length=1, max_length=80)


class SetPredictionEvaluationsRequest(BaseModel):
  records: list[PredictionEvaluationInput] = Field(min_length=1, max_length=1_000)

  @model_validator(mode="after")
  def validate_signal_ids(self) -> "SetPredictionEvaluationsRequest":
    signal_ids = [record.signal_id for record in self.records]
    if len(signal_ids) != len(set(signal_ids)):
      raise ValueError("同一预测记录只能提交一条真值标签")
    return self


class LabelPredictionMetric(BaseModel):
  label_id: str
  support: int
  predicted_count: int
  true_positive: int
  precision: float | None = None
  recall: float | None = None
  f1: float | None = None


class ConfusionMatrixRow(BaseModel):
  actual_label_id: str
  counts: dict[str, int]


class PredictionMetricTrendPoint(BaseModel):
  period: str
  evaluated_count: int
  accuracy: float | None = None
  macro_f1: float | None = None


class PredictionQualityRecord(BaseModel):
  signal_id: UUID
  instrument: str
  signal_time: datetime
  available_at: datetime
  effective_at: datetime
  predicted_label_id: str | None = None
  actual_label_id: str | None = None
  quality_status: str
  evaluation_status: Literal["pending", "settled", "unresolved"]
  is_correct: bool | None = None
  unresolved_reason: str | None = None


class PredictionMetricsResponse(BaseModel):
  prediction_dataset_id: UUID
  total_count: int
  predicted_count: int
  evaluated_count: int
  pending_count: int
  unresolved_count: int
  accuracy: float | None = None
  macro_precision: float | None = None
  macro_recall: float | None = None
  macro_f1: float | None = None
  weighted_f1: float | None = None
  labels: list[LabelPredictionMetric]
  confusion_matrix: list[ConfusionMatrixRow]
  trend: list[PredictionMetricTrendPoint]
  records: list[PredictionQualityRecord]


class CreateSignalDatasetRequest(BaseModel):
  dataset_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  prediction_dataset_id: UUID
  action_policy_id: UUID
  visibility: Visibility = "team"


class SignalDatasetResponse(BaseModel):
  signal_dataset_id: UUID
  dataset_key: str
  version: int
  display_name: str
  prediction_dataset_id: UUID
  action_policy_id: UUID
  visibility: Visibility
  status: SignalDatasetStatus
  manifest: dict[str, object]
  record_count: int = 0
  created_at: datetime
  published_at: datetime | None = None


class SignalRecordResponse(BaseModel):
  signal_id: UUID
  instrument: str
  timeframe: str
  signal_time: datetime
  available_at: datetime
  effective_at: datetime
  sequence: int
  predicted_label_id: str
  action: SignalAction
  model_version_id: UUID
  source_hash: str
  diagnostic: dict[str, object] = Field(default_factory=dict)


class SignalRecordPageResponse(BaseModel):
  """供回测服务按游标读取已发布信号的内部分页响应。"""

  rows: list[SignalRecordResponse]
  next_cursor: str | None = None


class BacktestLinkUpsertRequest(BaseModel):
  """回测服务回传的终态结果，字段别名与回测端协议保持一致。"""

  model_config = ConfigDict(populate_by_name=True)

  backtest_instance_id: str = Field(
    alias="backtestInstanceId", pattern=r"^[a-z][a-z0-9_-]{0,31}$",
  )
  backtest_run_id: UUID = Field(alias="backtestRunId")
  signal_dataset_id: UUID = Field(alias="signalDatasetId")
  signal_dataset_version: int = Field(alias="signalDatasetVersion", ge=1)
  snapshot_hash: str = Field(alias="snapshotHash", pattern=r"^[a-f0-9]{64}$")
  status: BacktestRunStatus
  performance_summary: dict[str, object] = Field(alias="performanceSummary")


class BacktestLinkResponse(BaseModel):
  backtest_instance_id: str
  backtest_run_id: UUID
  signal_dataset_id: UUID
  signal_dataset_version: int
  signal_dataset_name: str | None = None
  snapshot_hash: str
  status: BacktestRunStatus
  performance_summary: dict[str, object]
  linked_at: datetime
  updated_at: datetime
