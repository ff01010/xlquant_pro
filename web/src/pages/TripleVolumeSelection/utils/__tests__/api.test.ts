import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiMock = vi.hoisted(() => ({
  get: vi.fn(),
}));

vi.mock('@/api/client', () => ({ api: apiMock }));

import {
  getTripleVolumeCandidates,
  type TripleVolumeCandidatesResponse,
} from '../api';

const response = {
  as_of_date: '2026-09-21',
  window_start: '2026-09-11',
  trading_days: ['2026-09-21'],
  candidates: [
    {
      stock_code: '600000.SH',
      stock_name: '测试股票',
      industry: '银行',
      signal_date: '2026-09-21',
      previous_trade_date: '2026-09-18',
      as_of_date: '2026-09-21',
      trading_day_age: 0,
      volume_ratio: 3.5,
      five_day_average_volume_ratio: 3.2,
      consolidation_range_ratio: 0.08,
      consolidation_slope_per_day: 0.0004,
      consolidation_atr_ratio: 0.02,
      consolidation_volume_ratio_5_to_20: 0.75,
      signal_open: 10,
      signal_high: 11,
      signal_low: 9.8,
      signal_close: 10.8,
      signal_limit_up: false,
      latest_close: 10.8,
      support_distance: 0.1,
      signal_return: 0,
      phase: 'SIGNAL',
      base_position_ratio: 0,
      reserve_position_ratio: 0.5,
    },
  ],
  count: 1,
  rule: {
    volume_ratio: 3,
    volume_reference: 'previous_trading_day',
    additional_volume_reference: 'previous_5_trading_days_average',
    volume_average_days: 5,
    volume_logic: 'all',
    requires_positive_close: true,
    positive_close_reference: 'previous_close',
    close_above_moving_averages: [5, 10, 20],
    support: 'signal_low',
    entry_days: [2, 3],
    entry_ratio_each: 0.25,
    display_trading_days: 7,
    excluded_boards: ['STAR', 'CHINEXT', 'BSE'],
    t1_rejection: {
      bearish_candle: true,
      volume_greater_than_signal_day: true,
    },
    consolidation: {
      window: 20,
      exclude_signal_day: true,
      range_ratio_threshold: 0.12,
      slope_abs_per_day_threshold: 0.0015,
      atr_period: 14,
      atr_ratio_threshold: 0.03,
      atr_method: 'simple_true_range_mean',
      volume_short_window: 5,
      volume_long_window: 20,
      strict_less_than: true,
    },
  },
} satisfies TripleVolumeCandidatesResponse;

describe('getTripleVolumeCandidates', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it('loads only the production candidate feed', async () => {
    apiMock.get.mockResolvedValueOnce({ data: response });

    const result = await getTripleVolumeCandidates();

    expect(apiMock.get).toHaveBeenCalledWith('/api/v1/triple-volume/candidates');
    expect(result).toEqual(response);
  });
});
