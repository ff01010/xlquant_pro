"""Contracts for importing versioned research factors."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


FactorSourceType = Literal["formula", "python"]
FactorImportItemStatus = Literal["imported", "duplicate", "conflict", "failed"]
FactorImportBatchStatus = Literal["processing", "completed", "partial_failed", "failed"]


class FactorImportRequest(BaseModel):
  factor_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  description: str = Field(default="", max_length=2_000)
  tags: list[str] = Field(default_factory=list, max_length=20)
  source_type: FactorSourceType
  source_code: str = Field(min_length=1, max_length=200_000)
  source_path: str | None = Field(default=None, max_length=512)
  entrypoint: str | None = Field(default=None, max_length=80)
  timeframe: str = Field(default="1d", min_length=1, max_length=32)
  required_window: int = Field(ge=1, le=5_000)
  input_contract: dict[str, object] = Field(default_factory=dict)
  parameter_schema: dict[str, object] = Field(default_factory=dict)
  output_contract: dict[str, object] = Field(default_factory=lambda: {"type": "number", "frequency": "1d"})
  runtime_id: str = Field(default="research-factor-v1", min_length=1, max_length=120)
  visibility: Literal["private", "team"] = "team"

  @model_validator(mode="after")
  def validate_source(self) -> "FactorImportRequest":
    if self.source_type == "formula" and self.entrypoint is not None:
      raise ValueError("公式因子不能声明 entrypoint")
    if self.source_type == "python" and (self.entrypoint or "compute") != "compute":
      raise ValueError("首期 Python 因子的入口函数固定为 compute")
    if len(set(self.tags)) != len(self.tags):
      raise ValueError("tags 不能重复")
    return self


class FactorImportItemResponse(BaseModel):
  import_item_id: UUID | None = None
  item_index: int
  factor_key: str | None = None
  display_name: str | None = None
  source_type: FactorSourceType | None = None
  source_path: str | None = None
  source_hash: str | None = None
  status: FactorImportItemStatus
  factor_definition_id: UUID | None = None
  error_code: str | None = None
  error_message: str | None = None


class FactorImportBatchResponse(BaseModel):
  import_batch_id: UUID
  filename: str
  archive_hash: str
  status: FactorImportBatchStatus
  item_count: int
  imported_count: int
  duplicate_count: int
  failed_count: int
  created_at: datetime
  completed_at: datetime | None = None
  items: list[FactorImportItemResponse] = Field(default_factory=list)


class FactorImportSingleResponse(BaseModel):
  item: FactorImportItemResponse

