import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import TripleVolumeSelectionPage from '../TripleVolumeSelectionPage';
import type { TripleVolumeCandidate } from '../utils/api';

const useQueryMock = vi.hoisted(() => vi.fn());

vi.mock('@tanstack/react-query', () => ({ useQuery: useQueryMock }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({}) }));
vi.mock('@/components/StockSelectionStrategyNav', () => ({ default: () => null }));

const baseCandidate: TripleVolumeCandidate = {
  stock_code: '600621.SH',
  stock_name: '华鑫股份',
  industry: '证券',
  signal_date: '2026-09-18',
  previous_trade_date: '2026-09-17',
  as_of_date: '2026-09-21',
  trading_day_age: 1,
  volume_ratio: 3.42,
  five_day_average_volume_ratio: 4.19,
  consolidation_range_ratio: 0.08,
  consolidation_slope_per_day: 0.0004,
  consolidation_atr_ratio: 0.02,
  consolidation_volume_ratio_5_to_20: 0.75,
  signal_open: 12.97,
  signal_high: 14.1,
  signal_low: 12.93,
  signal_close: 14.1,
  signal_limit_up: true,
  latest_close: 14.24,
  support_distance: 0.1013,
  signal_return: 0.0099,
  phase: 'OBSERVING',
  base_position_ratio: 0,
  reserve_position_ratio: 1,
};

function candidate(
  overrides: Partial<TripleVolumeCandidate>,
): TripleVolumeCandidate {
  return { ...baseCandidate, ...overrides };
}

describe('TripleVolumeSelectionPage', () => {
  beforeEach(() => {
    useQueryMock.mockReset();
    useQueryMock.mockReturnValue({
      data: {
        as_of_date: '2026-09-21',
        window_start: '2026-09-11',
        candidates: [
          baseCandidate,
          candidate({
            stock_code: '000002.SZ',
            stock_name: '万科A',
            signal_limit_up: false,
            trading_day_age: 2,
            phase: 'ENTRY_T2',
          }),
        ],
      },
      isError: false,
      isLoading: false,
    });
  });

  it('separates limit-up and regular candidates with independent counts', () => {
    render(<TripleVolumeSelectionPage />);

    const limitUpGroup = screen.getByRole('region', { name: '放量日涨停' });
    const regularGroup = screen.getByRole('region', { name: '放量日非涨停' });

    expect(within(limitUpGroup).getByText('华鑫股份')).toBeInTheDocument();
    expect(within(limitUpGroup).queryByText('万科A')).not.toBeInTheDocument();
    expect(within(regularGroup).getByText('万科A')).toBeInTheDocument();
    expect(within(regularGroup).queryByText('华鑫股份')).not.toBeInTheDocument();
    expect(within(limitUpGroup).getByLabelText('放量日涨停数量')).toHaveTextContent('1 只');
    expect(within(regularGroup).getByLabelText('放量日非涨停数量')).toHaveTextContent('1 只');
  });

  it('shows both required volume ratios for each candidate', () => {
    render(<TripleVolumeSelectionPage />);

    const limitUpGroup = screen.getByRole('region', { name: '放量日涨停' });
    expect(within(limitUpGroup).getByText('昨量 3.42×')).toBeInTheDocument();
    expect(within(limitUpGroup).getByText('5均 4.19×')).toBeInTheDocument();
  });

  it('shows the four consolidation metrics for each candidate', () => {
    render(<TripleVolumeSelectionPage />);

    const limitUpGroup = screen.getByRole('region', { name: '放量日涨停' });
    expect(within(limitUpGroup).getByText('振幅 8.0%')).toBeInTheDocument();
    expect(within(limitUpGroup).getByText('斜率 +0.04%')).toBeInTheDocument();
    expect(within(limitUpGroup).getByText('ATR 2.00%')).toBeInTheDocument();
    expect(within(limitUpGroup).getByText('量缩 0.75×')).toBeInTheDocument();
  });

  it('applies the phase filter to both candidate groups', () => {
    render(<TripleVolumeSelectionPage />);

    fireEvent.click(screen.getByRole('button', { name: 'T+2 首批' }));

    const limitUpGroup = screen.getByRole('region', { name: '放量日涨停' });
    const regularGroup = screen.getByRole('region', { name: '放量日非涨停' });
    expect(within(limitUpGroup).getByText('当前阶段没有放量日涨停候选')).toBeInTheDocument();
    expect(within(limitUpGroup).getByLabelText('放量日涨停数量')).toHaveTextContent('0 / 1 只');
    expect(within(regularGroup).getByText('万科A')).toBeInTheDocument();
    expect(within(regularGroup).getByLabelText('放量日非涨停数量')).toHaveTextContent('1 只');
  });
});
