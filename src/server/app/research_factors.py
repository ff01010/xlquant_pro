"""Research-only factor import and factor-library endpoints."""

from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, Query, UploadFile

from src.server.auth.research_session import ResearchUserId
from src.server.database import research_factor_imports as repository
from src.server.models.research_factor_imports import (
  FactorImportBatchResponse,
  FactorImportRequest,
  FactorImportSingleResponse,
)
from src.server.models.research_signals import FactorDefinitionResponse
from src.server.services.research_factor_import import FactorBatchImporter, MAX_ARCHIVE_BYTES


router = APIRouter(prefix="/api/v1/ashare-research/signal-assets", tags=["Research Factors"])
_UPLOAD_CHUNK_BYTES = 64 * 1024


@router.post("/factor-imports", response_model=FactorImportSingleResponse, status_code=201)
async def import_single_factor(
  request: FactorImportRequest,
  user_id: ResearchUserId,
) -> FactorImportSingleResponse:
  try:
    result = await FactorBatchImporter().import_single(user_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return FactorImportSingleResponse.model_validate(result)


@router.post("/factor-import-batches", response_model=FactorImportBatchResponse, status_code=201)
async def import_factor_batch(
  user_id: ResearchUserId,
  file: UploadFile = File(...),
) -> FactorImportBatchResponse:
  filename = (file.filename or "factor-batch.zip").strip()[:255]
  if not filename.lower().endswith(".zip"):
    raise HTTPException(status_code=415, detail="批量导入只接受 ZIP 文件")
  content = await _read_capped(file)
  try:
    result = await FactorBatchImporter().import_archive(user_id, filename, content)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return FactorImportBatchResponse.model_validate(result)


@router.get("/factor-import-batches", response_model=list[FactorImportBatchResponse])
async def list_factor_import_batches(
  user_id: ResearchUserId,
  limit: int = Query(default=20, ge=1, le=100),
) -> list[FactorImportBatchResponse]:
  rows = await FactorBatchImporter().list_batches(user_id, limit)
  return [FactorImportBatchResponse.model_validate(row) for row in rows]


@router.get("/factor-import-batches/{import_batch_id}", response_model=FactorImportBatchResponse)
async def get_factor_import_batch(
  import_batch_id: str,
  user_id: ResearchUserId,
) -> FactorImportBatchResponse:
  row = await FactorBatchImporter().get_batch(user_id, import_batch_id)
  if row is None:
    raise HTTPException(status_code=404, detail="导入批次不存在或无权访问")
  return FactorImportBatchResponse.model_validate(row)


@router.get("/factor-definitions/{factor_definition_id}", response_model=FactorDefinitionResponse)
async def get_factor_definition(
  factor_definition_id: str,
  user_id: ResearchUserId,
) -> FactorDefinitionResponse:
  row = await repository.get_factor_definition(user_id, factor_definition_id)
  if row is None:
    raise HTTPException(status_code=404, detail="因子版本不存在或无权访问")
  return FactorDefinitionResponse.model_validate(row)


@router.post("/factor-definitions/{factor_definition_id}/archive", response_model=FactorDefinitionResponse)
async def archive_factor_definition(
  factor_definition_id: str,
  user_id: ResearchUserId,
) -> FactorDefinitionResponse:
  row = await repository.archive_factor_definition(user_id, factor_definition_id)
  if row is None:
    raise HTTPException(status_code=404, detail="因子版本不存在或不可归档")
  return FactorDefinitionResponse.model_validate(row)


async def _read_capped(file: UploadFile) -> bytes:
  chunks: list[bytes] = []
  total = 0
  while True:
    chunk = await file.read(_UPLOAD_CHUNK_BYTES)
    if not chunk:
      break
    total += len(chunk)
    if total > MAX_ARCHIVE_BYTES:
      raise HTTPException(status_code=413, detail="导入压缩包不能超过 20 MB")
    chunks.append(chunk)
  return b"".join(chunks)

