"""Parse and validate factor imports without executing uploaded code."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import PurePosixPath
import stat
from typing import Any, Literal
from zipfile import BadZipFile, ZipFile, ZipInfo

from pydantic import BaseModel, Field, ValidationError, model_validator

from src.server.database import research_factor_imports as repository
from src.server.models.research_factor_imports import FactorImportRequest
from src.server.services.research_factor_formula import compile_factor_formula


MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_SOURCE_BYTES = 200_000
MAX_FACTOR_COUNT = 100
MAX_ARCHIVE_ENTRIES = 202
_ALLOWED_IMPORTS = {"math", "statistics", "numpy", "pandas"}
_BLOCKED_CALLS = {"open", "eval", "exec", "compile", "__import__", "input", "getattr", "setattr", "delattr"}
_BLOCKED_ATTRIBUTES = {
  "read_csv", "read_excel", "read_feather", "read_html", "read_json", "read_parquet",
  "read_pickle", "read_sql", "read_xml", "to_csv", "to_excel", "to_feather", "to_json",
  "to_parquet", "to_pickle", "load", "save", "savez",
}
_BLOCKED_MODULES = {"os", "sys", "subprocess", "socket", "pathlib", "requests", "httpx", "urllib", "shutil", "importlib"}
_NESTED_ARCHIVE_SUFFIXES = {".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar"}


class _ManifestItem(BaseModel):
  factor_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
  display_name: str = Field(min_length=1, max_length=120)
  description: str = Field(default="", max_length=2_000)
  tags: list[str] = Field(default_factory=list, max_length=20)
  source_type: Literal["formula", "python"]
  formula: str | None = Field(default=None, max_length=2_000)
  source: str | None = Field(default=None, max_length=512)
  entrypoint: str | None = Field(default=None, max_length=80)
  timeframe: str | None = Field(default=None, min_length=1, max_length=32)
  required_window: int = Field(ge=1, le=5_000)
  input_contract: dict[str, object] = Field(default_factory=dict)
  parameter_schema: dict[str, object] = Field(default_factory=dict)
  output_contract: dict[str, object] = Field(default_factory=lambda: {"type": "number", "frequency": "1d"})
  runtime_id: str | None = Field(default=None, min_length=1, max_length=120)
  visibility: Literal["private", "team"] | None = None

  @model_validator(mode="after")
  def validate_source_reference(self) -> "_ManifestItem":
    if self.source_type == "formula" and not self.formula:
      raise ValueError("公式因子必须提供 formula")
    if self.source_type == "python" and not self.source:
      raise ValueError("Python 因子必须提供 source")
    return self


class _BatchManifest(BaseModel):
  version: Literal[1]
  timeframe: str = Field(default="1d", min_length=1, max_length=32)
  runtime_id: str = Field(default="research-factor-v1", min_length=1, max_length=120)
  visibility: Literal["private", "team"] = "team"
  factors: list[_ManifestItem] = Field(min_length=1, max_length=MAX_FACTOR_COUNT)


@dataclass(frozen=True)
class PreparedFactorImport:
  item_index: int
  factor_key: str | None
  display_name: str | None
  source_type: str | None
  source_path: str | None
  source_hash: str | None
  request: FactorImportRequest | None
  validation_report: dict[str, object] | None = None
  error_code: str | None = None
  error_message: str | None = None


class FactorBatchImporter:
  """Expose one import interface while hiding archive, validation, and persistence rules."""

  async def import_single(self, user_id: str, request: FactorImportRequest) -> dict[str, Any]:
    prepared = _prepare_request(0, request, request.source_path)
    fingerprint = _request_hash(request)
    batch = await repository.persist_import_batch(
      user_id=user_id,
      filename=f"single-{request.factor_key}.json",
      archive_hash=fingerprint,
      items=[prepared],
    )
    return {"item": batch["items"][0]}

  async def import_archive(self, user_id: str, filename: str, content: bytes) -> dict[str, Any]:
    if not content:
      raise ValueError("导入压缩包不能为空")
    if len(content) > MAX_ARCHIVE_BYTES:
      raise ValueError("导入压缩包不能超过 20 MB")
    archive_hash = sha256(content).hexdigest()
    items = _read_archive(content)
    return await repository.persist_import_batch(
      user_id=user_id,
      filename=filename,
      archive_hash=archive_hash,
      items=items,
    )

  async def list_batches(self, user_id: str, limit: int) -> list[dict[str, Any]]:
    return await repository.list_import_batches(user_id, limit)

  async def get_batch(self, user_id: str, import_batch_id: str) -> dict[str, Any] | None:
    return await repository.get_import_batch(user_id, import_batch_id)


def _read_archive(content: bytes) -> list[PreparedFactorImport]:
  try:
    with ZipFile(BytesIO(content)) as archive:
      files = _safe_archive_files(archive)
      manifest_bytes = files.get("manifest.json")
      if manifest_bytes is None:
        raise ValueError("压缩包根目录必须包含 manifest.json")
      try:
        raw_manifest = json.loads(manifest_bytes.decode("utf-8"))
        manifest = _BatchManifest.model_validate(raw_manifest)
      except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as error:
        raise ValueError(f"manifest.json 格式无效：{error}") from error
      return _prepare_manifest_items(manifest, files)
  except BadZipFile as error:
    raise ValueError("上传文件不是有效的 ZIP 压缩包") from error


def _safe_archive_files(archive: ZipFile) -> dict[str, bytes]:
  infos = archive.infolist()
  if len(infos) > MAX_ARCHIVE_ENTRIES:
    raise ValueError(f"压缩包文件数量不能超过 {MAX_ARCHIVE_ENTRIES}")
  total_size = 0
  files: dict[str, bytes] = {}
  for info in infos:
    if info.is_dir():
      continue
    name = _safe_member_name(info)
    total_size += info.file_size
    if total_size > MAX_UNCOMPRESSED_BYTES:
      raise ValueError("压缩包解压后总大小不能超过 50 MB")
    if PurePosixPath(name).suffix.lower() in _NESTED_ARCHIVE_SUFFIXES:
      raise ValueError(f"不允许嵌套压缩包：{name}")
    if info.file_size > MAX_SOURCE_BYTES and name != "manifest.json":
      raise ValueError(f"单个源码文件不能超过 200 KB：{name}")
    if name in files:
      raise ValueError(f"压缩包包含重复路径：{name}")
    files[name] = archive.read(info)
  return files


def _safe_member_name(info: ZipInfo) -> str:
  raw_name = info.filename.replace("\\", "/")
  path = PurePosixPath(raw_name)
  mode = info.external_attr >> 16
  if path.is_absolute() or ".." in path.parts or raw_name.startswith("/"):
    raise ValueError(f"压缩包包含不安全路径：{raw_name}")
  if stat.S_ISLNK(mode):
    raise ValueError(f"压缩包不允许符号链接：{raw_name}")
  normalized = path.as_posix()
  if not normalized or normalized == ".":
    raise ValueError("压缩包包含空路径")
  return normalized


def _prepare_manifest_items(
  manifest: _BatchManifest,
  files: dict[str, bytes],
) -> list[PreparedFactorImport]:
  prepared: list[PreparedFactorImport] = []
  seen_keys: set[str] = set()
  for index, item in enumerate(manifest.factors):
    if item.factor_key in seen_keys:
      prepared.append(_failed_item(index, item, "duplicate_key", "同一批次内 factor_key 不能重复"))
      continue
    seen_keys.add(item.factor_key)
    try:
      source_code, source_path = _manifest_source(item, files)
      request = FactorImportRequest(
        factor_key=item.factor_key,
        display_name=item.display_name,
        description=item.description,
        tags=item.tags,
        source_type=item.source_type,
        source_code=source_code,
        source_path=source_path,
        entrypoint=item.entrypoint,
        timeframe=item.timeframe or manifest.timeframe,
        required_window=item.required_window,
        input_contract=item.input_contract,
        parameter_schema=item.parameter_schema,
        output_contract=item.output_contract,
        runtime_id=item.runtime_id or manifest.runtime_id,
        visibility=item.visibility or manifest.visibility,
      )
      prepared.append(_prepare_request(index, request, source_path))
    except (UnicodeDecodeError, ValidationError, ValueError) as error:
      prepared.append(_failed_item(index, item, "validation_failed", str(error)))
  return prepared


def _manifest_source(item: _ManifestItem, files: dict[str, bytes]) -> tuple[str, str | None]:
  if item.source_type == "formula":
    return str(item.formula), None
  source_path = _normalize_source_path(str(item.source))
  source_bytes = files.get(source_path)
  if source_bytes is None:
    raise ValueError(f"源码文件不存在：{source_path}")
  return source_bytes.decode("utf-8"), source_path


def _normalize_source_path(value: str) -> str:
  normalized = PurePosixPath(value.replace("\\", "/"))
  if normalized.is_absolute() or ".." in normalized.parts or normalized.suffix.lower() != ".py":
    raise ValueError(f"Python 源码路径必须是压缩包内的 .py 文件：{value}")
  return normalized.as_posix()


def _prepare_request(index: int, request: FactorImportRequest, source_path: str | None) -> PreparedFactorImport:
  try:
    report = _validate_source(request)
    normalized_contract = dict(request.input_contract)
    normalized_contract.setdefault("timeframe", request.timeframe)
    normalized_contract.setdefault("requiredWindow", request.required_window)
    request = request.model_copy(update={
      "input_contract": normalized_contract,
      "entrypoint": "compute" if request.source_type == "python" else None,
    })
    return PreparedFactorImport(
      item_index=index,
      factor_key=request.factor_key,
      display_name=request.display_name,
      source_type=request.source_type,
      source_path=source_path,
      source_hash=_request_hash(request),
      request=request,
      validation_report=report,
    )
  except ValueError as error:
    return PreparedFactorImport(
      item_index=index,
      factor_key=request.factor_key,
      display_name=request.display_name,
      source_type=request.source_type,
      source_path=source_path,
      source_hash=None,
      request=None,
      error_code="validation_failed",
      error_message=str(error),
    )


def _validate_source(request: FactorImportRequest) -> dict[str, object]:
  if request.source_type == "formula":
    formula = compile_factor_formula(request.source_code)
    if formula.required_window != request.required_window:
      raise ValueError(
        f"声明窗口 {request.required_window} 与公式所需窗口 {formula.required_window} 不一致"
      )
    return {"valid": True, "engine": "research-factor-formula-v1", "checks": ["syntax", "window"]}
  _validate_python_source(request.source_code)
  return {
    "valid": True,
    "engine": "research-factor-python-static-v1",
    "checks": ["syntax", "entrypoint", "imports", "blocked_io"],
    "executed": False,
  }


def _validate_python_source(source: str) -> None:
  try:
    tree = ast.parse(source, mode="exec")
  except SyntaxError as error:
    raise ValueError(f"Python 语法错误：{error.msg}") from error
  compute_functions = [
    node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "compute"
  ]
  if len(compute_functions) != 1 or isinstance(compute_functions[0], ast.AsyncFunctionDef):
    raise ValueError("Python 因子必须且只能定义一个同步 compute 函数")
  for node in ast.walk(tree):
    if isinstance(node, ast.Import):
      for alias in node.names:
        _validate_import(alias.name)
    elif isinstance(node, ast.ImportFrom):
      _validate_import(node.module or "")
    elif isinstance(node, ast.Call):
      if isinstance(node.func, ast.Name) and node.func.id in _BLOCKED_CALLS:
        raise ValueError(f"Python 因子不允许调用 {node.func.id}")
      if isinstance(node.func, ast.Attribute) and node.func.attr in _BLOCKED_ATTRIBUTES:
        raise ValueError(f"Python 因子不允许调用 {node.func.attr}")
    elif isinstance(node, ast.Name) and node.id in _BLOCKED_MODULES:
      raise ValueError(f"Python 因子不允许访问 {node.id}")


def _validate_import(module_name: str) -> None:
  root = module_name.split(".", 1)[0]
  if root not in _ALLOWED_IMPORTS:
    raise ValueError(f"Python 因子只允许导入：{', '.join(sorted(_ALLOWED_IMPORTS))}")


def _request_hash(request: FactorImportRequest) -> str:
  payload = request.model_dump(mode="json", exclude={"source_path"})
  payload["source_code"] = request.source_code.replace("\r\n", "\n").rstrip() + "\n"
  encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  return sha256(encoded).hexdigest()


def _failed_item(index: int, item: _ManifestItem, code: str, message: str) -> PreparedFactorImport:
  return PreparedFactorImport(
    item_index=index,
    factor_key=item.factor_key,
    display_name=item.display_name,
    source_type=item.source_type,
    source_path=item.source,
    source_hash=None,
    request=None,
    error_code=code,
    error_message=message,
  )


def factor_source_hash(request: FactorImportRequest) -> str:
  return _request_hash(request)
