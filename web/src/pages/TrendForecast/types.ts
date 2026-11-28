export interface TrendStock {
  symbol: string;
  code: string;
  name: string;
  exchange: 'SH' | 'SZ' | 'BJ';
  board?: string | null;
  industry?: string | null;
}

export interface TrendPrice {
  as_of_date: string;
  close: number;
  change_percent?: number | null;
  previous_close?: number | null;
  volume?: number | null;
  is_suspended: boolean;
}

export interface TrendBar {
  date: string;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  close?: number | null;
  volume?: number | null;
}

export interface TrendQuality {
  fresh: boolean;
  coverage: number;
  expected_latest_date?: string | null;
  missing_items: string[];
  warnings: string[];
}

export interface TrendFeatures {
  ma5?: number | null;
  ma10?: number | null;
  ma20?: number | null;
  ret_5d?: number | null;
  volume_ratio_5d?: number | null;
  atr14?: number | null;
}

export interface TrendForecast {
  available: boolean;
  as_of_date?: string | null;
  label?: string | null;
  confidence?: number | null;
  reason: string;
}

export interface TrendForecastSnapshot {
  symbol: string;
  as_of: string;
  target_date: string;
  data_cutoff: string;
  forecast_scope: string;
  components: {
    wavelet: { target: string; score: number; label: string };
    analog: { target: string; up: number; flat: number; down: number };
    logistic_6f: { target: string; up: number; down: number };
  };
  research_view: {
    bull: number;
    range: number;
    bear: number;
    regime: string;
    confidence: string;
    conflict: boolean;
    mode: string;
  };
  quality: { coverage: number; fresh: boolean; warnings: string[] };
  model_versions: { wavelet: string; analog: string; logistic_6f: string };
  production_status: { ready: boolean; reason: string };
  run_slot?: 'PREOPEN' | 'MIDDAY' | 'POSTCLOSE' | null;
  context_markets?: string[];
  market_context?: Record<string, unknown>;
}

export interface AgentForecastAssessment {
  symbol: string;
  target_date: string;
  run_slot: 'PREOPEN' | 'MIDDAY' | 'POSTCLOSE';
  status: 'completed' | 'unavailable';
  data_cutoff?: string | null;
  source_task_id?: string | null;
  source_snapshot?: TrendForecastSnapshot | null;
  conclusion?: {
    as_of: string;
    data_cutoff: string;
    forecast_scope: string;
    research_view: {
      bull: number;
      range: number;
      bear: number;
      regime: 'bull' | 'range' | 'bear';
      confidence: 'low' | 'medium' | 'high';
      conflict: boolean;
      mode: 'aligned_bull' | 'aligned_bear' | 'both_sides_or_observe';
    };
    quality: TrendForecastSnapshot['quality'];
    production_status: TrendForecastSnapshot['production_status'];
    evidence: Array<{
      title: string;
      conclusion: string;
      detail: string;
    }>;
  } | null;
  error_reason?: string | null;
  created_at: string;
}

export interface TrendForecastHistory {
  items: Array<{
    target_date: string;
    run_slots: Array<'PREOPEN' | 'MIDDAY' | 'POSTCLOSE'>;
  }>;
}

export interface ForecastPerformanceSlot {
  run_slot: 'PREOPEN' | 'MIDDAY' | 'POSTCLOSE';
  settled_count: number;
  correct_count: number;
  win_rate?: number | null;
  pending_count: number;
  unresolved_count: number;
  actual_bull_count: number;
  actual_range_count: number;
  actual_bear_count: number;
}

export interface ForecastPerformanceDashboard {
  settled_count: number;
  correct_count: number;
  win_rate?: number | null;
  label_schema_version: string;
  slots: ForecastPerformanceSlot[];
}

export type ForecastSettlementResult = 'hit' | 'miss' | 'pending' | 'unresolved';
export type ForecastSettlementStatus = 'pending' | 'settled' | 'unresolved';

export interface ForecastSettlementEntry {
  evaluation_id: string;
  symbol: string;
  forecasted_at: string;
  target_date: string;
  run_slot: 'PREOPEN' | 'MIDDAY' | 'POSTCLOSE';
  predicted_label: string;
  actual_label?: string | null;
  is_correct?: boolean | null;
  status: ForecastSettlementStatus;
  unresolved_reason?: string | null;
  attribution_status?: string | null;
  attribution_primary_category?: string | null;
}

export interface ForecastSettlementPage {
  items: ForecastSettlementEntry[];
  total_count: number;
}

export interface ForecastAttributionDimension {
  key: string;
  count: number;
}

export interface ForecastAttributionCategory {
  category: string;
  count: number;
}

export interface ForecastAttributionDashboard {
  label_schema_version: string;
  total_count: number;
  completed_count: number;
  pending_count: number;
  unavailable_count: number;
  categories: ForecastAttributionCategory[];
  slots: ForecastAttributionDimension[];
  symbols: ForecastAttributionDimension[];
}

export interface TrendLedgerForecast {
  created_at?: string | null;
  label?: string | null;
  confidence?: number | null;
  model_version?: string | null;
  feature_version?: string | null;
  event_hash: string;
}

export interface TrendLedgerSettlement {
  settled_at: string;
  actual_label: string;
  return_percent: number;
}

export interface TrendLedgerEntry {
  id: string;
  target_date?: string | null;
  prediction: TrendLedgerForecast;
  settlement?: TrendLedgerSettlement | null;
}

export interface TrendLedger {
  symbol: string;
  items: TrendLedgerEntry[];
}

export interface TrendForecastRun {
  task_id: string;
  status: string;
  symbol: string;
  target_date: string;
  progress?: Record<string, number>;
  items?: Array<Record<string, unknown>>;
}

export interface TrendStrategy {
  key: 'wavelet' | 'analogue' | 'logistic6f';
  name: string;
  target: string;
  state: 'waiting' | 'input_ready' | 'available';
  detail: string;
}

export interface TrendConflict {
  available: boolean;
  conflict?: boolean | null;
  reason: string;
}

export interface TrendPoolItem {
  stock: TrendStock;
  as_of_date?: string | null;
  close?: number | null;
  change_percent?: number | null;
  fresh: boolean;
  forecast_available: boolean;
}

export interface TrendPool {
  pool_name?: string | null;
  items: TrendPoolItem[];
  generated_at: string;
}

export type TrendForecastState = 'available' | 'missing' | 'unavailable';

export interface TrendPoolForecastItem extends TrendPoolItem {
  forecast_state: TrendForecastState;
  forecast_detail: string;
  snapshot: TrendForecastSnapshot | null;
  agent_forecast?: AgentForecastAssessment['conclusion'];
  forecast_target_date?: string | null;
}

export interface TrendPoolForecasts {
  pool_name?: string | null;
  items: TrendPoolForecastItem[];
  generated_at: string;
}

export interface TrendResearch {
  stock: TrendStock;
  price: TrendPrice;
  history: TrendBar[];
  quality: TrendQuality;
  features?: TrendFeatures | null;
  forecast: TrendForecast;
  strategies: TrendStrategy[];
  conflict: TrendConflict;
}

export interface TrendSearchResponse {
  query: string;
  results: TrendStock[];
  count: number;
}

export type HistoricalLabelStatus = 'pending' | 'running' | 'completed' | 'failed' | 'unresolved' | 'cancelled';

export interface HistoricalLabelRun {
  run_id: string;
  run_name: string;
  start_date: string;
  end_date: string;
  symbols: string[];
  model_version: string;
  prompt_version: string;
  status: string;
  total_count: number;
  completed_count: number;
  failed_count: number;
  unresolved_count: number;
  created_at: string;
}

export interface HistoricalLabelRecord {
  label_id: string;
  symbol: string;
  prediction_date: string;
  target_date: string;
  predicted_regime?: 'TREND' | 'RANGE' | null;
  predicted_direction?: 'UP' | 'DOWN' | null;
  predicted_label?: 'TREND_UP' | 'TREND_DOWN' | 'RANGE_UP' | 'RANGE_DOWN' | null;
  confidence?: 'low' | 'medium' | 'high' | null;
  evidence: string[];
  actual_open?: number | null;
  actual_close?: number | null;
  actual_regime?: 'TREND' | 'RANGE' | null;
  actual_direction?: 'UP' | 'DOWN' | null;
  actual_label?: string | null;
  is_correct?: boolean | null;
  direction_correct?: boolean | null;
  regime_correct?: boolean | null;
  attribution_status?: 'pending' | 'running' | 'completed' | 'failed' | 'unresolved' | null;
  attribution_primary_category?: HistoricalAttributionCategory | null;
  status: HistoricalLabelStatus;
  unresolved_reason?: string | null;
}

export type HistoricalAttributionCategory = 'OPENING_GAP' | 'INTRADAY_REVERSAL' | 'VOLATILITY_BREAKOUT' | 'EXTERNAL_MARKET_DIVERGENCE' | 'NEWS_EVENT_MISSING' | 'MODEL_SIGNAL_CONFLICT' | 'DATA_QUALITY' | 'HORIZON_MISMATCH' | 'NO_CLEAR_CAUSE';
export type HistoricalAttributionStatus = 'pending' | 'running' | 'completed' | 'failed' | 'unresolved';

export interface HistoricalLabelAttribution {
  attribution_id: string;
  label_id: string;
  run_id: string;
  symbol: string;
  prediction_date: string;
  target_date: string;
  predicted_label?: string | null;
  actual_label?: string | null;
  direction_correct?: boolean | null;
  regime_correct?: boolean | null;
  status: HistoricalAttributionStatus;
  primary_category?: HistoricalAttributionCategory | null;
  secondary_categories: HistoricalAttributionCategory[];
  summary?: string | null;
  evidence: string[];
  recommended_action?: string | null;
  confidence?: 'low' | 'medium' | 'high' | null;
  analysis_snapshot: Record<string, unknown>;
  model_version?: string | null;
  prompt_version?: string | null;
  retry_count: number;
  error_reason?: string | null;
  created_at: string;
  updated_at: string;
}

export interface HistoricalAttributionCategoryCount {
  category: HistoricalAttributionCategory;
  count: number;
}

export interface HistoricalAttributionSummary {
  total_count: number;
  completed_count: number;
  pending_count: number;
  running_count: number;
  failed_count: number;
  unresolved_count: number;
  categories: HistoricalAttributionCategoryCount[];
}

export interface HistoricalAttributionRunResponse {
  summary: HistoricalAttributionSummary;
  items: HistoricalLabelAttribution[];
}

export interface HistoricalAttributionTaskResponse {
  queued_count: number;
  status: string;
}

export interface HistoricalAttributionDimensionCount {
  key: string;
  count: number;
}

export interface HistoricalAttributionDashboard extends HistoricalAttributionSummary {
  symbols: HistoricalAttributionDimensionCount[];
  months: HistoricalAttributionDimensionCount[];
}

export interface HistoricalLabelRunRequest {
  symbols: string[];
  start_date: string;
  end_date: string;
  run_name: string;
  model_version?: string;
  prompt_version?: string;
}
