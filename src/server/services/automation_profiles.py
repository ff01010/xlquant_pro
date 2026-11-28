"""Shared classification for instruction-driven automation profiles."""

from __future__ import annotations


def get_forecast_profile(instruction: str) -> str | None:
  """Return the deterministic forecast profile requested by an instruction."""
  normalized = "".join(instruction.lower().split())
  if "研究池" not in normalized:
    return None
  if "下一个交易日" in normalized or "下一交易日" in normalized:
    return "postclose_pool"
  noon_terms = ("上午行情", "午间", "午盘")
  afternoon_terms = ("下午走势", "午后走势")
  if any(term in normalized for term in noon_terms) and any(
    term in normalized for term in afternoon_terms
  ):
    return "midday_pool"
  if "本交易日" in normalized or "当日" in normalized:
    return "preopen_pool"
  return None
