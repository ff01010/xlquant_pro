import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiMock = vi.hoisted(() => ({
  get: vi.fn(),
}));

vi.mock('@/api/client', () => ({ api: apiMock }));

import {
  getDailyPerformance,
  getEventOutcomeHistory,
  getSimulatedEntries,
} from '../api';

describe('getSimulatedEntries', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it('requests the selected settlement horizon while retaining daily returns', async () => {
    apiMock.get.mockResolvedValueOnce({ data: { 模拟买点: [] } });

    await getSimulatedEntries(5);

    expect(apiMock.get).toHaveBeenCalledWith(
      '/api/v1/stock-selection/research/simulated-entries',
      { params: { horizon_days: 5 } },
    );
  });

  it('requests the latest daily position performance', async () => {
    apiMock.get.mockResolvedValueOnce({ data: {} });

    await getDailyPerformance();

    expect(apiMock.get).toHaveBeenCalledWith(
      '/api/v1/stock-selection/research/daily-performance',
    );
  });

  it('requests a page of completed outcomes for the selected horizon', async () => {
    apiMock.get.mockResolvedValueOnce({ data: { 历史: [], 总数: 0 } });

    await getEventOutcomeHistory(10, 50, 100);

    expect(apiMock.get).toHaveBeenCalledWith(
      '/api/v1/stock-selection/research/outcomes/history',
      { params: { horizon_days: 10, limit: 50, offset: 100 } },
    );
  });
});
