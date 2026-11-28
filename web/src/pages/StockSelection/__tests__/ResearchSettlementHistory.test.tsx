import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const getEventOutcomeHistory = vi.hoisted(() => vi.fn());

vi.mock('../utils/api', async (importOriginal) => ({
  ...await importOriginal<typeof import('../utils/api')>(),
  getEventOutcomeHistory,
}));

import ResearchSettlementHistory from '../ResearchSettlementHistory';

function renderHistory() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ResearchSettlementHistory
        asOfDate="2026-10-08"
        settlements={[
          {
            horizon_days: 3,
            completed_count: 40,
            pending_count: 12,
            skipped_count: 0,
            suppressed_count: 3,
          },
          {
            horizon_days: 5,
            completed_count: 31,
            pending_count: 21,
            skipped_count: 0,
            suppressed_count: 2,
          },
        ]}
      />
    </QueryClientProvider>,
  );
}

describe('ResearchSettlementHistory', () => {
  beforeEach(() => {
    getEventOutcomeHistory.mockReset();
    getEventOutcomeHistory.mockResolvedValue({
      观察期: 5,
      口径: '未扣交易成本',
      排序: '累计收益率从高到低',
      数量: 2,
      总数: 2,
      分页: { limit: 50, offset: 0 },
      历史: [
        outcome('高收益股票', '000001.SZ', '0.25000000'),
        outcome('低收益股票', '000002.SZ', '-0.05000000'),
      ],
    });
  });

  it('loads and expands the selected horizon in descending return order', async () => {
    renderHistory();

    expect(screen.queryByRole('button', { name: /40 日观察期/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /3 日观察期/ }));

    expect(await screen.findByText('高收益股票')).toBeInTheDocument();
    expect(screen.getByText('已结算 40')).toBeInTheDocument();
    expect(screen.getByText('重复信号已忽略 3')).toHaveAttribute(
      'title',
      '同一股票在本观察期持仓未结束前再次出现突破，不重复入场。',
    );
    expect(screen.getByText('3 日观察期 · 统计截至 2026-10-08')).toBeInTheDocument();
    expect(screen.getByText('D3 历史持仓记录')).toBeInTheDocument();
    expect(getEventOutcomeHistory).toHaveBeenCalledWith(3, 50, 0);
    const rows = screen.getAllByRole('row');
    expect(within(rows[1]).getByText('高收益股票')).toBeInTheDocument();
    expect(within(rows[2]).getByText('低收益股票')).toBeInTheDocument();
    expect(screen.getByText('按累计净收益率从高到低')).toBeInTheDocument();
    expect(screen.getByText('D1触及止损')).toBeInTheDocument();
    expect(screen.getByText('涨停价模拟入场')).toBeInTheDocument();
  });
});

function outcome(stockName: string, stockCode: string, stockReturn: string) {
  return {
    stock_code: stockCode,
    stock_name: stockName,
    industry: '测试行业',
    signal_date: '2026-09-01',
    signal_status: 'BREAKOUT' as const,
    risk_level: 'NORMAL' as const,
    total_score: '80.0',
    entry_date: '2026-09-02',
    exit_date: '2026-09-08',
    entry_price: '10.000000',
    exit_price: '12.500000',
    stock_return: stockReturn,
    benchmark_return: '0.01000000',
    excess_return: '0.24000000',
    mfe: '0.30000000',
    mae: '-0.02000000',
    exit_reason: stockCode === '000001.SZ' ? 'd1_touch_stop' : 'fixed_horizon',
    entry_fill_mode: stockCode === '000001.SZ' ? 'limit_up_close_simulation' : null,
  };
}
