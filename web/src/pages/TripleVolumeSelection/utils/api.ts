import { api } from '@/api/client';

export type TripleVolumePhase =
  | 'SIGNAL'
  | 'OBSERVING'
  | 'ENTRY_T2'
  | 'ENTRY_T3'
  | 'CONSOLIDATING'
  | 'RIGHT_SIDE';

export type TripleVolumeCandidate = {
  stock_code: string;
  stock_name: string;
  industry: string | null;
  signal_date: string;
  previous_trade_date: string;
  as_of_date: string;
  trading_day_age: number;
  volume_ratio: number;
  five_day_average_volume_ratio: number;
  consolidation_range_ratio: number;
  consolidation_slope_per_day: number;
  consolidation_atr_ratio: number;
  consolidation_volume_ratio_5_to_20: number;
  signal_open: number;
  signal_high: number;
  signal_low: number;
  signal_close: number;
  signal_limit_up: boolean;
  latest_close: number;
  support_distance: number;
  signal_return: number;
  phase: TripleVolumePhase;
  base_position_ratio: number;
  reserve_position_ratio: number;
};

export type TripleVolumeCandidatesResponse = {
  as_of_date: string | null;
  window_start: string | null;
  trading_days: string[];
  candidates: TripleVolumeCandidate[];
  count: number;
  rule: {
    volume_ratio: number;
    volume_reference: 'previous_trading_day';
    additional_volume_reference: 'previous_5_trading_days_average';
    volume_average_days: 5;
    volume_logic: 'all';
    requires_positive_close: boolean;
    positive_close_reference: 'previous_close';
    close_above_moving_averages: number[];
    support: string;
    entry_days: number[];
    entry_ratio_each: number;
    display_trading_days: number;
    excluded_boards: string[];
    t1_rejection: {
      bearish_candle: boolean;
      volume_greater_than_signal_day: boolean;
    };
    consolidation: {
      window: 20;
      exclude_signal_day: true;
      range_ratio_threshold: 0.12;
      slope_abs_per_day_threshold: 0.0015;
      atr_period: 14;
      atr_ratio_threshold: 0.03;
      atr_method: 'simple_true_range_mean';
      volume_short_window: 5;
      volume_long_window: 20;
      strict_less_than: true;
    };
  };
};

export async function getTripleVolumeCandidates(): Promise<TripleVolumeCandidatesResponse> {
  return (await api.get<TripleVolumeCandidatesResponse>('/api/v1/triple-volume/candidates')).data;
}
