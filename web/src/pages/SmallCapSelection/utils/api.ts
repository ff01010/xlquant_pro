import { api } from '@/api/client';

export type NumericValue = number | string | null;

export type SmallCapRun = {
  research_run_id: string;
  strategy_version: string;
  start_date: string;
  end_date: string;
  completed_at: string;
  methodology: Record<string, unknown>;
  recommended_variant: string;
};

export type SmallCapVariant = {
  variant_key: string;
  size_metric: string;
  rebalance_frequency: string;
  holding_count: number;
  minimum_listing_days: number;
  minimum_average_amount_20: NumericValue;
  variant_parameters: {
    base_pool_count?: number;
    risk_ranking_weights?: number[];
  };
  cumulative_return: NumericValue;
  annualized_return: NumericValue;
  benchmark_return: NumericValue;
  excess_return: NumericValue;
  maximum_drawdown: NumericValue;
  sharpe_ratio: NumericValue;
  annual_turnover: NumericValue;
  total_trading_cost: NumericValue;
  total_delisting_write_off: NumericValue;
  average_holding_count: NumericValue;
  positive_window_count: number;
  test_window_count: number;
  assessment_status: string;
  assessment_reason: string;
};

export type SmallCapWindow = {
  window_key: string;
  window_start: string;
  window_end: string;
  cumulative_return: NumericValue;
  benchmark_return: NumericValue;
  excess_return: NumericValue;
  maximum_drawdown: NumericValue;
  sharpe_ratio: NumericValue;
};

export type SmallCapOverview = {
  run: SmallCapRun;
  recommended_variant: string;
  variants: SmallCapVariant[];
  yearly_results: SmallCapWindow[];
};

export type SmallCapSnapshot = {
  signal_date: string;
  entry_date: string;
  selected_count: number;
  bought_count: number;
  held_count: number;
  blocked_limit_up_count: number;
  missing_bar_count: number;
};

export type SmallCapSelection = {
  stock_code: string;
  stock_name: string;
  industry: string | null;
  signal_date: string;
  entry_date: string;
  size_rank: number;
  market_cap: NumericValue;
  average_amount_20: NumericValue;
  target_weight: NumericValue;
  execution_status: string;
};

export type SmallCapNavPoint = {
  trade_date: string;
  normalized_nav: NumericValue;
  benchmark_nav: NumericValue;
  daily_return: NumericValue;
  drawdown: NumericValue;
  holding_count: number;
};

export async function getSmallCapOverview(): Promise<SmallCapOverview> {
  return (await api.get<SmallCapOverview>('/api/v1/small-cap/overview')).data;
}

export async function getSmallCapSnapshots(): Promise<SmallCapSnapshot[]> {
  return (await api.get<{ snapshots: SmallCapSnapshot[] }>('/api/v1/small-cap/snapshots')).data.snapshots;
}

export async function getSmallCapSelections(signalDate?: string): Promise<{
  signal_date: string | null;
  selections: SmallCapSelection[];
}> {
  return (await api.get('/api/v1/small-cap/selections', {
    params: { signal_date: signalDate },
  })).data;
}

export async function getSmallCapNav(): Promise<SmallCapNavPoint[]> {
  return (await api.get<{ nav: SmallCapNavPoint[] }>('/api/v1/small-cap/nav')).data.nav;
}
