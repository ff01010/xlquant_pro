"""Structured outputs for global-market role analysis."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class GlobalMarketRoleView(BaseModel):
  """One independent role's conclusion from the same snapshot set."""

  stance: Literal["bullish", "bearish", "neutral", "insufficient_data"]
  confidence: float = Field(ge=0, le=1)
  rationale: list[str] = Field(min_length=1, max_length=4)
  risks: list[str] = Field(default_factory=list, max_length=4)
  data_gaps: list[str] = Field(default_factory=list, max_length=4)


class GlobalMarketAdjudication(BaseModel):
  """A judge role's comparison of the two independent views."""

  stance: Literal["bullish", "bearish", "neutral", "insufficient_data"]
  confidence: float = Field(ge=0, le=1)
  summary: str = Field(min_length=1, max_length=500)
  agreement: list[str] = Field(default_factory=list, max_length=4)
  disagreements: list[str] = Field(default_factory=list, max_length=4)
  decisive_factors: list[str] = Field(default_factory=list, max_length=4)
  data_gaps: list[str] = Field(default_factory=list, max_length=4)
