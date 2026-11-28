import { api } from '@/api/client';

export type StockSelectionResult = {
  stock_code: string;
  stock_name: string;
  industry: string;
  rank: number;
  total_score: string;
  signal_status: string;
  risk_level?: string;
  risk_flags?: string[];
  score_breakdown: Record<string, number>;
};

export type StockSelectionResponse = {
  run: {
    trade_date: string;
    completed_at: string;
    universe_count: number;
    eligible_count: number;
    candidate_count: number;
  };
  results: StockSelectionResult[];
};

export type StockSelectionSnapshot = {
  run_id: string;
  trade_date: string;
  completed_at: string;
  universe_count: number;
  eligible_count: number;
  candidate_count: number;
};

export type StockSelectionWatch = {
  watch_id: string;
  stock_code: string;
  stock_name: string;
  industry: string | null;
  source_date: string;
  state: 'WAIT' | 'BREAKOUT';
  state_date: string;
  last_candidate_date: string;
  breakout_date: string | null;
  breakout_level: string | null;
  expire_date: string;
  latest_snapshot: Record<string, unknown>;
};

export type FactorResult = {
  factor_key: string;
  bucket_label: string;
  horizon_days: number;
  sample_count: number;
  average_stock_return: string | null;
  median_stock_return: string | null;
  stock_win_rate: string | null;
  average_excess_return: string | null;
  median_excess_return: string | null;
  excess_win_rate: string | null;
  average_mfe: string | null;
  average_mae: string | null;
  worst_decile_excess_return: string | null;
  pending_count: number;
  skipped_count: number;
};

export type FactorStudy = {
  study_version: string;
  observation_start: string;
  observation_end: string;
  limitations: string[];
  results: FactorResult[];
  rank_ic: RankIcSummary[];
};

export type RankIcSummary = {
  horizon_days: number;
  sample_days: number;
  average_daily_sample: string;
  average_rank_ic: string | null;
  median_rank_ic: string | null;
  positive_rank_ic_rate: string | null;
};

export type ResearchSettlement = {
  horizon_days: number;
  completed_count: number;
  pending_count: number;
  skipped_count: number;
  suppressed_count: number;
};

export type ResearchStatus = {
  正式信号: {
    信号日: string | null;
    结算进度: ResearchSettlement[];
  };
  阶段B研究: Array<{
    research_run_id: string;
    study_key: string;
    observation_start: string;
    observation_end: string;
    completed_at: string;
  }>;
  参数平台: {
    研究运行: { observation_end: string; completed_at: string } | null;
    候选阈值: Array<{
      factor_key: string;
      threshold: string;
      positive_test_windows: number;
      test_window_count: number;
      sample_count: number;
      average_excess_return: string | null;
    }>;
    升级门槛: string;
  };
};

export type EventOutcomeHistoryRow = {
  stock_code: string;
  stock_name: string;
  industry: string | null;
  signal_date: string;
  signal_status: 'BREAKOUT' | 'PULLBACK' | 'WAIT' | 'NONE';
  risk_level: 'NORMAL' | 'ELEVATED' | 'HIGH';
  total_score: string | null;
  entry_date: string;
  exit_date: string;
  entry_price: string;
  exit_price: string;
  stock_return: string;
  benchmark_return: string;
  excess_return: string;
  mfe: string;
  mae: string;
};

export type EventOutcomeHistoryPage = {
  观察期: number;
  口径: string;
  排序: string;
  历史: EventOutcomeHistoryRow[];
  数量: number;
  总数: number;
  分页: { limit: number; offset: number };
};

export type DailyReview = {
  trade_date: string;
  status: 'running' | 'completed' | 'failed';
  summary: {
    candidate_count?: number;
    simulated_entry_count?: number;
    entered_count?: number;
    pending_entry_count?: number;
    skipped_entry_count?: number;
    settled_count?: number;
    pending_outcome_count?: number;
  };
  strategy_version: string;
  candidate_count: number;
};

export type DailyPerformance = {
  valuation_date: string | null;
  active_position_count: number;
  available_position_count: number;
  today_portfolio_return: string | null;
  current_portfolio_net_return: string | null;
  positive_position_count: number;
  negative_position_count: number;
  flat_position_count: number;
  exited_position_count: number;
  exited_average_net_return: string | null;
};

export type SimulatedEntry = {
  entry_id: string;
  stock_code: string;
  stock_name: string;
  industry: string | null;
  risk_warning_statuses: string[];
  entry_rule:
    | 'candidate_next_open'
    | 'breakout_next_open'
    | 'pullback_next_open'
    | 'breakout_retest'
    | 'breakout_same_close'
    | 'pullback_same_close'
    | 'breakout_retest_same_close';
  entry_price_basis: 'next_open' | 'same_close';
  trigger_date: string;
  planned_entry_date: string | null;
  entry_date: string | null;
  entry_price: string | null;
  status: 'triggered' | 'entered' | 'skipped' | 'untriggered';
  unavailable_reason: string | null;
  source_context: {
    entry_rules?: SimulatedEntry['entry_rule'][];
    signal_events?: SimulatedSignalEvent[];
    [key: string]: unknown;
  };
  horizon_days: number | null;
  outcome_exit_date: string | null;
  net_return: string | null;
  excess_return: string | null;
  outcome_status: 'pending' | 'completed' | 'skipped' | null;
  current_return_date: string | null;
  holding_days: number | null;
  current_close_price: string | null;
  current_net_return: string | null;
  current_excess_return: string | null;
  current_return_status: 'available' | 'unavailable' | null;
  current_return_unavailable_reason: string | null;
  daily_returns: SimulatedDailyReturn[];
};

export type SimulatedSignalEvent = {
  trigger_date: string;
  entry_rules: SimulatedEntry['entry_rule'][];
  signal_status?: string | null;
  total_score?: number | string | null;
};

export type SimulatedDailyReturn = {
  valuation_date: string;
  holding_days: number | null;
  close_price: number | string | null;
  net_return: number | string | null;
  excess_return: number | string | null;
  status: 'available' | 'unavailable';
  unavailable_reason: string | null;
};

export type SimulatedEntrySummary = {
  entry_rule: SimulatedEntry['entry_rule'];
  triggered_count: number;
  entered_count: number;
  skipped_count: number;
  settled_count: number;
  average_net_return: string | null;
  median_net_return: string | null;
  win_rate: string | null;
  average_excess_return: string | null;
  average_mae: string | null;
};

export type CounterfactualAssessment = {
  variant_key: string;
  horizon_days: number;
  baseline_completed_count: number;
  candidate_completed_count: number;
  positive_window_count: number;
  test_window_count: number;
  average_excess_return_delta: string | null;
  net_win_rate_delta: string | null;
  average_mae_delta: string | null;
  assessment_status: '正式参数' | '证据不足' | '未通过' | '建议人工复核';
  assessment_reason: string;
  observation_start: string;
  observation_end: string;
};

export type ShortPositionResult = {
  factor_key: string;
  bucket_label: string;
  completed_count: number;
  average_net_return: string | null;
  net_win_rate: string | null;
  average_excess_return: string | null;
  average_mfe: string | null;
  average_mae: string | null;
  observation_start: string;
  observation_end: string;
};

export type EntryParameterAssessment = {
  entry_variant_key: string;
  baseline_variant_key: string;
  horizon_days: number;
  baseline_completed_count: number;
  candidate_completed_count: number;
  eligible_count: number;
  triggered_count: number;
  untriggered_count: number;
  positive_window_count: number;
  test_window_count: number;
  average_excess_return_delta: string | null;
  net_win_rate_delta: string | null;
  average_mae_delta: string | null;
  assessment_status: '观察基准' | '建议人工复核' | '证据不足' | '未通过';
  assessment_reason: string;
  observation_start: string;
  observation_end: string;
};

export async function getStockSelection(tradeDate?: string): Promise<StockSelectionResponse> {
  return (await api.get<StockSelectionResponse>('/api/v1/stock-selection/results', {
    params: { limit: 50, trade_date: tradeDate },
  })).data;
}

export async function getStockSelectionSnapshots(): Promise<StockSelectionSnapshot[]> {
  return (await api.get<{ 快照: StockSelectionSnapshot[] }>('/api/v1/stock-selection/snapshots')).data.快照;
}

export async function getStockSelectionWatchPool(): Promise<StockSelectionWatch[]> {
  return (await api.get<{ 观察池: StockSelectionWatch[] }>('/api/v1/stock-selection/watch')).data.观察池;
}

export async function markStockSelectionWatchEntry(watchId: string): Promise<void> {
  await api.post(`/api/v1/stock-selection/watch/${watchId}/entry`, { note: null });
}

export async function getLatestFactorStudy(studyKey: string): Promise<FactorStudy> {
  return (await api.get<FactorStudy>('/api/v1/stock-selection/research/factors/latest', {
    params: { study_key: studyKey },
  })).data;
}

export async function getResearchStatus(): Promise<ResearchStatus> {
  return (await api.get<ResearchStatus>('/api/v1/stock-selection/research/status')).data;
}

export async function getEventOutcomeHistory(
  horizonDays: number,
  limit: number,
  offset: number,
): Promise<EventOutcomeHistoryPage> {
  return (await api.get<EventOutcomeHistoryPage>(
    '/api/v1/stock-selection/research/outcomes/history',
    { params: { horizon_days: horizonDays, limit, offset } },
  )).data;
}

export async function getDailyReviews(): Promise<DailyReview[]> {
  return (await api.get<{ 复盘: DailyReview[] }>('/api/v1/stock-selection/research/daily-reviews')).data.复盘;
}

export async function getDailyPerformance(): Promise<DailyPerformance> {
  return (await api.get<DailyPerformance>(
    '/api/v1/stock-selection/research/daily-performance',
  )).data;
}

export async function getSimulatedEntries(horizonDays: number): Promise<SimulatedEntry[]> {
  return (await api.get<{ 模拟买点: SimulatedEntry[] }>('/api/v1/stock-selection/research/simulated-entries', {
    params: { horizon_days: horizonDays },
  })).data.模拟买点;
}

export async function getSimulatedEntrySummary(horizonDays: number): Promise<SimulatedEntrySummary[]> {
  return (await api.get<{ 规则汇总: SimulatedEntrySummary[] }>('/api/v1/stock-selection/research/simulated-summary', {
    params: { horizon_days: horizonDays },
  })).data.规则汇总;
}

export async function getCounterfactualAssessments(horizonDays: number): Promise<CounterfactualAssessment[]> {
  return (await api.get<{ 参数结论: CounterfactualAssessment[] }>('/api/v1/stock-selection/research/counterfactual-assessment', {
    params: { horizon_days: horizonDays },
  })).data.参数结论;
}

export async function getShortPositionResults(horizonDays: number): Promise<ShortPositionResult[]> {
  return (await api.get<{ 位置分组: ShortPositionResult[] }>('/api/v1/stock-selection/research/short-position', {
    params: { horizon_days: horizonDays },
  })).data.位置分组;
}

export async function getEntryParameterAssessments(horizonDays: number): Promise<EntryParameterAssessment[]> {
  return (await api.get<{ 买点结论: EntryParameterAssessment[] }>('/api/v1/stock-selection/research/entry-parameter-assessment', {
    params: { horizon_days: horizonDays },
  })).data.买点结论;
}
