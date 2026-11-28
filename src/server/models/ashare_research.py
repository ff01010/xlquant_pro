"""Response models for the A-share trend research module."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ResearchStock(BaseModel):
  """A mainland stock resolved from the local market database."""

  symbol: str
  code: str
  name: str
  exchange: Literal["SH", "SZ", "BJ"]
  board: str | None = None
  industry: str | None = None


class ResearchSearchResponse(BaseModel):
  """Search results for the trend research stock picker."""

  query: str
  results: list[ResearchStock] = Field(default_factory=list)
  count: int = 0


class ResearchPrice(BaseModel):
  """Latest locally persisted daily price."""

  as_of_date: str
  close: float
  change_percent: float | None = None
  previous_close: float | None = None
  volume: float | None = None
  is_suspended: bool = False


class ResearchBar(BaseModel):
  """One local daily OHLCV bar."""

  date: str
  open: float | None = None
  high: float | None = None
  low: float | None = None
  close: float | None = None
  volume: float | None = None


class ResearchQuality(BaseModel):
  """Freshness and coverage facts for the displayed research data."""

  fresh: bool
  coverage: float
  expected_latest_date: str | None = None
  missing_items: list[str] = Field(default_factory=list)
  warnings: list[str] = Field(default_factory=list)


class FeatureSnapshot(BaseModel):
  """Selected calculated features from the local pipeline."""

  ma5: float | None = None
  ma10: float | None = None
  ma20: float | None = None
  ret_5d: float | None = None
  volume_ratio_5d: float | None = None
  atr14: float | None = None


class ForecastAvailability(BaseModel):
  """Availability state for a persisted model prediction."""

  available: bool
  as_of_date: str | None = None
  label: str | None = None
  confidence: float | None = None
  reason: str


class ForecastWaveletComponent(BaseModel):
  """One wavelet direction score emitted by the forecast producer."""

  target: str
  score: float
  label: str


class ForecastAnalogComponent(BaseModel):
  """Historical analogue probabilities emitted by the forecast producer."""

  target: str
  up: float
  flat: float
  down: float


class ForecastLogisticComponent(BaseModel):
  """Six-factor logistic probabilities emitted by the forecast producer."""

  target: str
  up: float
  down: float


class ForecastComponents(BaseModel):
  """Raw component outputs; the research page must not recompute them."""

  wavelet: ForecastWaveletComponent
  analog: ForecastAnalogComponent
  logistic_6f: ForecastLogisticComponent


class ForecastResearchView(BaseModel):
  """Final three-state research conclusion produced upstream."""

  bull: float
  range: float
  bear: float
  regime: str
  confidence: str
  conflict: bool
  mode: str


class ForecastOutputQuality(BaseModel):
  """Quality facts attached to one upstream forecast snapshot."""

  coverage: float
  fresh: bool
  warnings: list[str] = Field(default_factory=list)


class ForecastModelVersions(BaseModel):
  """Versions of every upstream component used for the snapshot."""

  wavelet: str
  analog: str
  logistic_6f: str


class ForecastProductionStatus(BaseModel):
  """Whether a forecast is production-ready or limited to validation."""

  ready: bool
  reason: str


ForecastRunSlot = Literal["PREOPEN", "MIDDAY", "POSTCLOSE"]


class TrendForecastSnapshot(BaseModel):
  """The immutable contract emitted by the external trend-forecast module."""

  symbol: str
  as_of: str
  target_date: str
  data_cutoff: str
  forecast_scope: str
  components: ForecastComponents
  research_view: ForecastResearchView
  quality: ForecastOutputQuality
  model_versions: ForecastModelVersions
  production_status: ForecastProductionStatus
  run_slot: ForecastRunSlot | None = None
  context_markets: list[str] = Field(default_factory=list)
  market_context: dict[str, object] = Field(default_factory=dict)


class ForecastRunRequest(BaseModel):
  """Optional explicit trading date for one remote forecast run."""

  target_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
  run_slot: ForecastRunSlot | None = None
  context_markets: list[str] | None = None


class ForecastRunResponse(BaseModel):
  """Accepted remote forecast task exposed through LangAlpha."""

  task_id: str
  status: str
  symbol: str
  target_date: str
  run_slot: ForecastRunSlot | None = None


class AgentForecastEvidence(BaseModel):
  """One real analysis basis displayed in the forecast card's component area."""

  title: str = Field(max_length=80)
  conclusion: str = Field(max_length=160)
  detail: str = Field(max_length=320)


class ForecastMarketIndex(BaseModel):
  """One immutable market index observation used by a project forecast."""

  code: str
  name: str
  trade_date: str
  captured_at: str
  open: float | None = None
  high: float | None = None
  low: float | None = None
  morning_price_basis: Literal["minute_ohlc", "minute_close"] | None = None
  close: float | None = None
  previous_close: float | None = None
  change_amount: float | None = None
  pct_chg: float | None = None
  volume: float | None = None
  data_source: str


class ForecastMarketContext(BaseModel):
  """Frozen index context shared by every stock in one forecast run."""

  target_date: str
  ashare_indices: list[ForecastMarketIndex] = Field(default_factory=list)
  overseas_indices: list[ForecastMarketIndex] = Field(default_factory=list)
  missing_indices: list[str] = Field(default_factory=list)


class AgentForecastResearchView(BaseModel):
  """Normalized three-state conclusion used by the project agent."""

  bull: float = Field(ge=0, le=1)
  range: float = Field(ge=0, le=1)
  bear: float = Field(ge=0, le=1)
  regime: Literal["bull", "range", "bear"]
  confidence: Literal["low", "medium", "high"]
  conflict: bool
  mode: Literal["aligned_bull", "aligned_bear", "both_sides_or_observe"]

  @model_validator(mode="before")
  @classmethod
  def normalize_labels(cls, value: Any) -> Any:
    """Keep stored free-text agent output compatible with the card contract."""

    if not isinstance(value, dict):
      return value
    normalized = dict(value)
    probabilities = {
      direction: cls._probability(normalized.get(direction))
      for direction in ("bull", "range", "bear")
    }
    normalized.update(probabilities)
    normalized["regime"] = "range" if not any(probabilities.values()) else max(probabilities, key=probabilities.get)
    normalized["confidence"] = cls._confidence(normalized.get("confidence"))
    normalized["mode"] = cls._mode(normalized.get("mode"), normalized["regime"])
    return normalized

  @staticmethod
  def _probability(value: object) -> float:
    try:
      return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
      return 0.0

  @staticmethod
  def _confidence(value: object) -> Literal["low", "medium", "high"]:
    labels = {"低": "low", "low": "low", "中": "medium", "medium": "medium", "高": "high", "high": "high"}
    return labels.get(str(value).strip().lower(), "low")  # type: ignore[return-value]

  @staticmethod
  def _mode(value: object, regime: Literal["bull", "range", "bear"]) -> Literal["aligned_bull", "aligned_bear", "both_sides_or_observe"]:
    valid_modes = {"aligned_bull", "aligned_bear", "both_sides_or_observe"}
    normalized_value = str(value).strip().lower()
    if normalized_value in valid_modes:
      return normalized_value  # type: ignore[return-value]
    if regime == "bull":
      return "aligned_bull"
    if regime == "bear":
      return "aligned_bear"
    return "both_sides_or_observe"


class AgentForecastConclusion(BaseModel):
  """Project-agent result rendered by the existing trend forecast card."""

  as_of: str
  data_cutoff: str
  forecast_scope: str
  research_view: AgentForecastResearchView
  quality: ForecastOutputQuality
  production_status: ForecastProductionStatus
  evidence: list[AgentForecastEvidence] = Field(default_factory=list, max_length=4)
  market_context: ForecastMarketContext | None = None


class AgentForecastAssessment(BaseModel):
  """Persisted project-level forecast result displayed by the trend page."""

  symbol: str
  target_date: date
  run_slot: ForecastRunSlot
  status: Literal["completed", "unavailable"]
  data_cutoff: str | None = None
  source_task_id: str | None = None
  source_snapshot: TrendForecastSnapshot | None = None
  conclusion: AgentForecastConclusion | None = None
  error_reason: str | None = None
  reference_date: date | None = None
  reference_price: float | None = None
  reference_source: str | None = None
  created_at: datetime


class ForecastHistoryDate(BaseModel):
  """One forecast target date and its available prediction rounds."""

  target_date: date
  run_slots: list[ForecastRunSlot] = Field(default_factory=list)


class ForecastHistoryResponse(BaseModel):
  """Available project forecast dates for the current user."""

  items: list[ForecastHistoryDate] = Field(default_factory=list)


class ForecastPerformanceSlot(BaseModel):
  """One forecast slot's persisted directional-settlement score."""

  run_slot: ForecastRunSlot
  settled_count: int
  correct_count: int
  win_rate: float | None = None
  pending_count: int
  unresolved_count: int
  actual_bull_count: int
  actual_range_count: int
  actual_bear_count: int


class ForecastPerformanceDashboard(BaseModel):
  """Aggregated scorecard for forecast quality, never inferred at read time."""

  settled_count: int
  correct_count: int
  win_rate: float | None = None
  label_schema_version: str
  slots: list[ForecastPerformanceSlot] = Field(default_factory=list)


ForecastSettlementStatus = Literal["pending", "settled", "unresolved"]
ForecastSettlementResult = Literal["hit", "miss", "pending", "unresolved"]


class ForecastSettlementEntry(BaseModel):
  """One persisted forecast outcome behind the quality scorecard."""

  evaluation_id: str
  symbol: str
  forecasted_at: datetime
  target_date: date
  run_slot: ForecastRunSlot
  predicted_label: str
  actual_label: str | None = None
  is_correct: bool | None = None
  status: ForecastSettlementStatus
  unresolved_reason: str | None = None
  attribution_status: str | None = None
  attribution_primary_category: str | None = None


class ForecastSettlementPage(BaseModel):
  """A paginated projection of live forecast settlement records."""

  items: list[ForecastSettlementEntry] = Field(default_factory=list)
  total_count: int


class ForecastAttributionDimension(BaseModel):
  key: str
  count: int


class ForecastAttributionCategory(BaseModel):
  category: str
  count: int


class ForecastAttributionDashboard(BaseModel):
  """Persisted attribution summary for one live daily-prediction label schema."""

  label_schema_version: str
  total_count: int
  completed_count: int
  pending_count: int
  unavailable_count: int
  categories: list[ForecastAttributionCategory] = Field(default_factory=list)
  slots: list[ForecastAttributionDimension] = Field(default_factory=list)
  symbols: list[ForecastAttributionDimension] = Field(default_factory=list)


HistoricalDirectionRegime = Literal["TREND", "RANGE"]
HistoricalDirection = Literal["UP", "DOWN"]
HistoricalDirectionLabel = Literal["TREND_UP", "TREND_DOWN", "RANGE_UP", "RANGE_DOWN"]


class HistoricalDirectionLabelRunRequest(BaseModel):
  """A user-selected historical label batch independent from the research pool."""

  symbols: list[str] = Field(min_length=1, max_length=50)
  start_date: date
  end_date: date
  run_name: str = Field(min_length=1, max_length=120)
  model_version: str = Field(default="default", max_length=120)
  prompt_version: str = Field(default="historical-label-v1", max_length=64)

  @field_validator("symbols")
  @classmethod
  def normalize_symbols(cls, values: list[str]) -> list[str]:
    normalized = list(dict.fromkeys(value.strip().upper() for value in values if value.strip()))
    if not normalized:
      raise ValueError("至少选择一只股票")
    return normalized

  @model_validator(mode="after")
  def validate_dates(self) -> "HistoricalDirectionLabelRunRequest":
    if self.start_date > self.end_date:
      raise ValueError("开始日期不能晚于结束日期")
    return self


class HistoricalDirectionLabelRun(BaseModel):
  run_id: str
  run_name: str
  start_date: date
  end_date: date
  symbols: list[str] = Field(default_factory=list)
  model_version: str
  prompt_version: str
  status: str
  total_count: int = 0
  completed_count: int = 0
  failed_count: int = 0
  unresolved_count: int = 0
  created_at: datetime


class HistoricalDirectionLabelRecord(BaseModel):
  label_id: str
  symbol: str
  prediction_date: date
  target_date: date
  predicted_regime: HistoricalDirectionRegime | None = None
  predicted_direction: HistoricalDirection | None = None
  predicted_label: HistoricalDirectionLabel | None = None
  confidence: Literal["low", "medium", "high"] | None = None
  evidence: list[str] = Field(default_factory=list)
  actual_open: float | None = None
  actual_close: float | None = None
  actual_regime: HistoricalDirectionRegime | None = None
  actual_direction: HistoricalDirection | None = None
  actual_label: HistoricalDirectionLabel | None = None
  is_correct: bool | None = None
  direction_correct: bool | None = None
  regime_correct: bool | None = None
  attribution_status: str | None = None
  attribution_primary_category: str | None = None
  status: str
  unresolved_reason: str | None = None


HistoricalAttributionStatus = Literal["pending", "running", "completed", "failed", "unresolved"]
HistoricalAttributionCategory = Literal[
  "OPENING_GAP", "INTRADAY_REVERSAL", "VOLATILITY_BREAKOUT",
  "EXTERNAL_MARKET_DIVERGENCE", "NEWS_EVENT_MISSING",
  "MODEL_SIGNAL_CONFLICT", "DATA_QUALITY", "HORIZON_MISMATCH",
  "NO_CLEAR_CAUSE",
]


class HistoricalLabelAttribution(BaseModel):
  attribution_id: str
  label_id: str
  run_id: str
  symbol: str
  prediction_date: date
  target_date: date
  predicted_label: HistoricalDirectionLabel | None = None
  actual_label: HistoricalDirectionLabel | None = None
  direction_correct: bool | None = None
  regime_correct: bool | None = None
  status: HistoricalAttributionStatus
  primary_category: HistoricalAttributionCategory | None = None
  secondary_categories: list[HistoricalAttributionCategory] = Field(default_factory=list)
  summary: str | None = None
  evidence: list[str] = Field(default_factory=list)
  recommended_action: str | None = None
  confidence: Literal["low", "medium", "high"] | None = None
  analysis_snapshot: dict[str, Any] = Field(default_factory=dict)
  model_version: str | None = None
  prompt_version: str | None = None
  retry_count: int = 0
  error_reason: str | None = None
  created_at: datetime
  updated_at: datetime


class HistoricalAttributionCategoryCount(BaseModel):
  category: HistoricalAttributionCategory
  count: int


class HistoricalAttributionSummary(BaseModel):
  total_count: int = 0
  completed_count: int = 0
  pending_count: int = 0
  running_count: int = 0
  failed_count: int = 0
  unresolved_count: int = 0
  categories: list[HistoricalAttributionCategoryCount] = Field(default_factory=list)


class HistoricalAttributionRunResponse(BaseModel):
  summary: HistoricalAttributionSummary
  items: list[HistoricalLabelAttribution] = Field(default_factory=list)


class HistoricalAttributionTaskResponse(BaseModel):
  queued_count: int
  status: str


class HistoricalAttributionDimensionCount(BaseModel):
  key: str
  count: int


class HistoricalAttributionDashboard(HistoricalAttributionSummary):
  symbols: list[HistoricalAttributionDimensionCount] = Field(default_factory=list)
  months: list[HistoricalAttributionDimensionCount] = Field(default_factory=list)


class ForecastRunStatusResponse(BaseModel):
  """Safe status projection for a remote forecast task."""

  task_id: str
  status: str
  progress: dict[str, int] = Field(default_factory=dict)
  items: list[dict[str, object]] = Field(default_factory=list)


class PredictionLedgerForecast(BaseModel):
  """Frozen fields shown for one locally persisted prediction run."""

  created_at: str | None = None
  label: str | None = None
  confidence: float | None = None
  model_version: str | None = None
  feature_version: str | None = None
  event_hash: str


class PredictionLedgerSettlement(BaseModel):
  """Observed close-to-close outcome for a settled prediction target."""

  settled_at: str
  actual_label: str
  return_percent: float


class PredictionLedgerEntry(BaseModel):
  """One prediction date paired with its next-trading-day settlement."""

  id: str
  target_date: str | None = None
  prediction: PredictionLedgerForecast
  settlement: PredictionLedgerSettlement | None = None


class PredictionLedgerResponse(BaseModel):
  """Date-ordered local prediction history for one stock."""

  symbol: str
  items: list[PredictionLedgerEntry] = Field(default_factory=list)


class StrategyStatus(BaseModel):
  """Honest execution state for one of the three research strategies."""

  key: Literal["wavelet", "analogue", "logistic6f"]
  name: str
  target: str
  state: Literal["waiting", "input_ready", "available"]
  detail: str


class ConflictStatus(BaseModel):
  """Whether three independent strategy outputs can be compared."""

  available: bool
  conflict: bool | None = None
  reason: str


class ResearchPoolItem(BaseModel):
  """One stock in the configured local research pool."""

  stock: ResearchStock
  as_of_date: str | None = None
  close: float | None = None
  change_percent: float | None = None
  fresh: bool = False
  forecast_available: bool = False


class ResearchPoolResponse(BaseModel):
  """Batch state for the active local research pool."""

  pool_name: str | None = None
  items: list[ResearchPoolItem] = Field(default_factory=list)
  generated_at: str


class ResearchPoolForecastItem(ResearchPoolItem):
  """One research-pool stock paired with its honest forecast snapshot state."""

  forecast_state: Literal["available", "missing", "unavailable"]
  forecast_detail: str
  snapshot: TrendForecastSnapshot | None = None
  agent_forecast: AgentForecastConclusion | None = None
  forecast_target_date: date | None = None


class ResearchPoolForecastResponse(BaseModel):
  """Batch forecast view for every active research-pool stock."""

  pool_name: str | None = None
  items: list[ResearchPoolForecastItem] = Field(default_factory=list)
  generated_at: str


class ResearchPoolItemRequest(BaseModel):
  """A request to activate one data-covered stock in the research pool."""

  symbol: str = Field(min_length=6, max_length=16)
  note: str | None = Field(default=None, max_length=240)

  @field_validator("symbol")
  @classmethod
  def normalize_symbol(cls, value: str) -> str:
    return value.strip().upper()


class ResearchDetailResponse(BaseModel):
  """Complete view model for one trend-research page."""

  stock: ResearchStock
  price: ResearchPrice
  history: list[ResearchBar] = Field(default_factory=list)
  quality: ResearchQuality
  features: FeatureSnapshot | None = None
  forecast: ForecastAvailability
  strategies: list[StrategyStatus] = Field(default_factory=list)
  conflict: ConflictStatus
