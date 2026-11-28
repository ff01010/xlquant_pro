import { api } from '@/api/client';

export type NumericValue = number | string | null;

export type NetProfitGapRun = {
  research_run_id: string;
  strategy_version: string;
  start_date: string;
  end_date: string;
  completed_at: string;
  methodology: Record<string, unknown>;
  recommended_variant: string;
};

export type NetProfitGapVariant = {
  variant_key: string;
  variant_parameters: {
    study_group?: string;
    profit_growth?: number;
    opening_gap?: number;
    bullish_close?: boolean;
    industry_scope?: string;
    entry_method?: string;
    maximum_holding_days?: number;
    take_profit?: number | null;
    stop_loss?: number;
    maximum_positions?: number;
    ranking_method?: string;
  };
  signal_count: number;
  trade_count: number;
  win_rate: NumericValue;
  average_trade_return: NumericValue;
  median_trade_return: NumericValue;
  cumulative_return: NumericValue;
  annualized_return: NumericValue;
  benchmark_return: NumericValue;
  excess_return: NumericValue;
  maximum_drawdown: NumericValue;
  annualized_volatility: NumericValue;
  sharpe_ratio: NumericValue;
  average_holding_days: NumericValue;
  positive_window_count: number;
  test_window_count: number;
  event_outcomes: Record<string, unknown>;
  assessment_status: string;
  assessment_reason: string;
};

export type NetProfitGapWindow = {
  window_key: string;
  window_start: string;
  window_end: string;
  signal_count: number;
  trade_count: number;
  win_rate: NumericValue;
  cumulative_return: NumericValue;
  benchmark_return: NumericValue;
  excess_return: NumericValue;
  maximum_drawdown: NumericValue;
  sharpe_ratio: NumericValue;
};

export type NetProfitGapCoverage = {
  event_type: string;
  data_source: string;
  record_count: number;
  stock_count: number;
  first_announcement_date: string;
  last_announcement_date: string;
};

export type NetProfitGapSignal = {
  stock_code: string;
  stock_name: string;
  industry: string | null;
  report_date: string;
  announcement_date: string;
  reaction_date: string;
  planned_entry_date: string | null;
  event_type: string;
  data_source: string;
  net_profit_growth_yoy: NumericValue;
  opening_gap: NumericValue;
  bullish_close: boolean;
  rank: number | null;
  execution_status: string;
  forecast_type: string | null;
  event_summary: string | null;
};

export type NetProfitGapSnapshot = {
  reaction_date: string;
  completed_at: string;
  signal_count: number;
  bought_count: number;
};

export type NetProfitGapTrade = {
  stock_code: string;
  stock_name: string;
  entry_date: string;
  entry_price: NumericValue;
  exit_date: string;
  exit_price: NumericValue;
  holding_days: number;
  gross_return: NumericValue;
  net_return: NumericValue;
  exit_reason: string;
  trading_cost: NumericValue;
  event_type: string;
  report_date: string;
  announcement_date: string;
};

export type NetProfitGapNavPoint = {
  trade_date: string;
  normalized_nav: NumericValue;
  benchmark_nav: NumericValue;
  daily_return: NumericValue;
  drawdown: NumericValue;
  holding_count: number;
  cash_ratio: NumericValue;
};

export type NetProfitGapOverview = {
  run: NetProfitGapRun;
  recommended_variant: string;
  variants: NetProfitGapVariant[];
  yearly_results: NetProfitGapWindow[];
  data_coverage: NetProfitGapCoverage[];
};

export async function getNetProfitGapOverview(): Promise<NetProfitGapOverview> {
  return (await api.get<NetProfitGapOverview>('/api/v1/net-profit-gap/overview')).data;
}

export async function getNetProfitGapParameters(group: string): Promise<NetProfitGapVariant[]> {
  return (await api.get<{ variants: NetProfitGapVariant[] }>('/api/v1/net-profit-gap/parameters', {
    params: { group, limit: 30 },
  })).data.variants;
}

export async function getNetProfitGapSignals(reactionDate?: string): Promise<{
  reaction_date: string | null;
  signals: NetProfitGapSignal[];
}> {
  return (await api.get('/api/v1/net-profit-gap/signals', {
    params: { reaction_date: reactionDate },
  })).data;
}

export async function getNetProfitGapSnapshots(): Promise<NetProfitGapSnapshot[]> {
  return (await api.get<{ snapshots: NetProfitGapSnapshot[] }>('/api/v1/net-profit-gap/snapshots')).data.snapshots;
}

export async function getNetProfitGapTrades(): Promise<NetProfitGapTrade[]> {
  return (await api.get<{ trades: NetProfitGapTrade[] }>('/api/v1/net-profit-gap/trades')).data.trades;
}

export async function getNetProfitGapNav(): Promise<NetProfitGapNavPoint[]> {
  return (await api.get<{ nav: NetProfitGapNavPoint[] }>('/api/v1/net-profit-gap/nav')).data.nav;
}
