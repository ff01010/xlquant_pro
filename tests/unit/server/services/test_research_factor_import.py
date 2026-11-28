import json
from io import BytesIO
from zipfile import ZipFile

import pytest

from src.server.models.research_factor_imports import FactorImportRequest
from src.server.services.research_factor_import import _prepare_request, _read_archive


def _archive(manifest: dict[str, object], files: dict[str, str] | None = None) -> bytes:
  buffer = BytesIO()
  with ZipFile(buffer, "w") as archive:
    archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    for path, source in (files or {}).items():
      archive.writestr(path, source)
  return buffer.getvalue()


def _manifest(factors: list[dict[str, object]]) -> dict[str, object]:
  return {"version": 1, "factors": factors}


def test_prepares_formula_with_normalized_contract_and_hash() -> None:
  request = FactorImportRequest(
    factor_key="momentum_20",
    display_name="20日动量",
    source_type="formula",
    source_code="close / MA(close, 20) - 1",
    required_window=20,
  )

  prepared = _prepare_request(0, request, None)

  assert prepared.error_message is None
  assert prepared.source_hash is not None
  assert prepared.request is not None
  assert prepared.request.input_contract == {"timeframe": "1d", "requiredWindow": 20}
  assert prepared.validation_report == {
    "valid": True,
    "engine": "research-factor-formula-v1",
    "checks": ["syntax", "window"],
  }


def test_formula_window_mismatch_becomes_failed_item() -> None:
  request = FactorImportRequest(
    factor_key="momentum_20",
    display_name="20日动量",
    source_type="formula",
    source_code="close / MA(close, 20) - 1",
    required_window=21,
  )

  prepared = _prepare_request(0, request, None)

  assert prepared.request is None
  assert prepared.error_code == "validation_failed"
  assert "声明窗口 21" in str(prepared.error_message)


def test_reads_python_source_without_executing_it() -> None:
  source = "raise RuntimeError('静态校验不得执行源码')\n\ndef compute(data, params=None):\n  return data['close']\n"
  content = _archive(
    _manifest([{
      "factor_key": "safe_static_check",
      "display_name": "仅静态校验",
      "source_type": "python",
      "source": "factors/safe_static_check.py",
      "required_window": 1,
    }]),
    {"factors/safe_static_check.py": source},
  )

  prepared = _read_archive(content)

  assert len(prepared) == 1
  assert prepared[0].request is not None
  assert prepared[0].validation_report == {
    "valid": True,
    "engine": "research-factor-python-static-v1",
    "checks": ["syntax", "entrypoint", "imports", "blocked_io"],
    "executed": False,
  }


def test_batch_keeps_valid_item_when_another_python_factor_fails() -> None:
  content = _archive(
    _manifest([
      {
        "factor_key": "valid_formula",
        "display_name": "有效公式",
        "source_type": "formula",
        "formula": "MA(close, 5)",
        "required_window": 5,
      },
      {
        "factor_key": "unsafe_python",
        "display_name": "非法 Python",
        "source_type": "python",
        "source": "unsafe.py",
        "required_window": 1,
      },
    ]),
    {"unsafe.py": "import os\n\ndef compute(data):\n  return 1\n"},
  )

  prepared = _read_archive(content)

  assert prepared[0].request is not None
  assert prepared[1].request is None
  assert prepared[1].error_code == "validation_failed"
  assert "只允许导入" in str(prepared[1].error_message)


def test_rejects_archive_path_traversal() -> None:
  buffer = BytesIO()
  with ZipFile(buffer, "w") as archive:
    archive.writestr("manifest.json", json.dumps(_manifest([])))
    archive.writestr("../outside.py", "def compute(data): return 1")

  with pytest.raises(ValueError, match="不安全路径"):
    _read_archive(buffer.getvalue())
