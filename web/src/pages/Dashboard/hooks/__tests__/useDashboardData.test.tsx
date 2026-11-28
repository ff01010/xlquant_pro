import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { Mock } from 'vitest';
import { renderHookWithProviders } from '../../../../test/utils';
import { useDashboardData } from '../useDashboardData';
import { waitFor } from '@testing-library/react';

// Partial mock: pure formatting helpers stay real; only network calls are mocked.
vi.mock('../../utils/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../utils/api')>();
  return {
    ...actual,
    getDashboardIndices: vi.fn(),
    getNews: vi.fn(),
  };
});

// Partial mock so the real normalizeIndexKey (used by the batcher + snapshotApi)
// survives; only fetchMarketStatus is stubbed.
vi.mock('@/lib/marketUtils', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/marketUtils')>()),
  fetchMarketStatus: vi.fn(),
}));

import { getDashboardIndices, getNews } from '../../utils/api';
import { fetchMarketStatus } from '@/lib/marketUtils';

const mockFetchMarketStatus = fetchMarketStatus as Mock;
const mockGetDashboardIndices = getDashboardIndices as Mock;
const mockGetNews = getNews as Mock;

describe('useDashboardData', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockFetchMarketStatus.mockResolvedValue({ market: 'open', afterHours: false, earlyHours: false });
    mockGetDashboardIndices.mockResolvedValue([
      { symbol: 'GSPC', name: '标普 500', price: 5000, change: 50, changePercent: 1.0, isPositive: true, sparklineData: [] },
    ]);
    mockGetNews.mockResolvedValue({ results: [], count: 0 });
  });

  it('returns marketStatus from the fetched data', async () => {
    const { result } = renderHookWithProviders(() => useDashboardData());

    await waitFor(() => expect(result.current.marketStatus).not.toBeNull());
    expect(result.current.marketStatus!.market).toBe('open');
  });

  it('returns indices data', async () => {
    const { result } = renderHookWithProviders(() => useDashboardData());

    await waitFor(() => expect(result.current.indices).toBeDefined());
    // Dashboard indices now resolve from the Redis-only server endpoint.
    expect(Array.isArray(result.current.indices)).toBe(true);
    expect(mockGetDashboardIndices).toHaveBeenCalledOnce();
  });

  it('returns newsItems as an empty array when no news', async () => {
    mockGetNews.mockResolvedValue({ results: [] });

    const { result } = renderHookWithProviders(() => useDashboardData());

    await waitFor(() => expect(result.current.newsLoading).toBe(false));
    expect(result.current.newsItems).toEqual([]);
  });

  it('transforms news results into formatted items', async () => {
    mockGetNews.mockResolvedValue({
      results: [
        {
          id: 'n-1',
          title: 'Markets rally',
          published_at: new Date().toISOString(),
          has_sentiment: true,
          source: { name: 'Reuters', favicon_url: 'https://favicon.com/r.ico' },
          image_url: 'https://img.com/1.jpg',
          tickers: ['AAPL'],
        },
      ],
      count: 1,
    });

    const { result } = renderHookWithProviders(() => useDashboardData());

    await waitFor(() => expect(result.current.newsItems.length).toBe(1));
    const item = result.current.newsItems[0];
    expect(item.id).toBe('n-1');
    expect(item.title).toBe('Markets rally');
    expect(item.source).toBe('Reuters');
    expect(item.isHot).toBe(true);
    expect(item.tickers).toEqual(['AAPL']);
  });

  it('provides a marketStatusRef for backward compatibility', async () => {
    const { result } = renderHookWithProviders(() => useDashboardData());

    await waitFor(() => expect(result.current.marketStatus).not.toBeNull());
    expect(result.current.marketStatusRef).toBeDefined();
    expect(result.current.marketStatusRef.current).toEqual(result.current.marketStatus);
  });
});
