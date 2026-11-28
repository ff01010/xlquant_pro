import { useQuery, useInfiniteQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { getDashboardIndices, getNews } from '../utils/api';
import { fetchMarketStatus } from '@/lib/marketUtils';
import type { IndexData } from '@/types/market';
import {
  type DashboardNewsItem,
  NEWS_POLL_INTERVAL_MS,
  NEWS_STALE_MS,
  mapNewsResults,
} from '../utils/newsItem';

type NewsItem = DashboardNewsItem;

interface MarketStatusData {
  market?: string;
  afterHours?: boolean;
  earlyHours?: boolean;
  [key: string]: unknown;
}

interface DashboardData {
  indices: IndexData[] | undefined;
  indicesLoading: boolean;
  newsItems: NewsItem[];
  newsLoading: boolean;
  curatedItems: NewsItem[];
  curatedLoading: boolean;
  curatedHasNextPage: boolean;
  curatedIsFetchingNextPage: boolean;
  curatedFetchNextPage: () => void;
  marketStatus: MarketStatusData | null;
  marketStatusRef: { current: MarketStatusData | null };
}

/**
 * useDashboardData Hook
 * Uses TanStack Query to manage fetching, caching, and auto-polling of data.
 * Eliminates race conditions and reduces boilerplate of manual useEffects.
 */
export function useDashboardData(): DashboardData {
  // 1. Market Status (Polls every 60s, cached globally)
  const { data: marketStatus = null } = useQuery<MarketStatusData | null>({
    queryKey: ['dashboard', 'marketStatus'],
    queryFn: fetchMarketStatus,
    refetchInterval: 60000,
    refetchIntervalInBackground: false,
    staleTime: 30000,
  });

  // 2. Market Indices. The browser reads only the server's Redis snapshot;
  // Yahoo calls are centralized in DashboardIndexCacheService once per minute.
  const { data: indices = [], isLoading: indicesLoading } = useQuery<IndexData[]>({
    queryKey: ['dashboard', 'redisIndices'],
    queryFn: getDashboardIndices,
    refetchInterval: 60000,
    refetchIntervalInBackground: false,
    staleTime: 30000,
  });

  // 3. Market General Feed — kept warm server-side by the news poller, so we
  //    re-poll every 60s to surface the latest articles in an open tab.
  const { data: newsItems = [], isLoading: newsLoading } = useQuery<NewsItem[]>({
    queryKey: ['dashboard', 'news'],
    queryFn: async (): Promise<NewsItem[]> => {
      const data = await getNews({ limit: 50 });
      return data.results?.length ? mapNewsResults(data.results) : [];
    },
    staleTime: NEWS_STALE_MS,
    refetchInterval: NEWS_POLL_INTERVAL_MS,
    refetchIntervalInBackground: false,
  });

  // 4. Local "Top" feed — cursor-paginated from the same persisted A-share
  //    news source. Poll only page 1 after the user has loaded more pages.
  const curated = useInfiniteQuery({
    queryKey: ['dashboard', 'curatedNews'],
    queryFn: ({ pageParam }) => getNews({ limit: 50, cursor: pageParam }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
    staleTime: NEWS_STALE_MS,
    refetchInterval: (query) =>
      (query.state.data?.pages.length ?? 0) <= 1 ? NEWS_POLL_INTERVAL_MS : false,
    refetchIntervalInBackground: false,
  });

  // Flatten loaded pages, de-duping by id (guards against feed rotation between
  // page fetches reintroducing a story).
  const curatedItems = useMemo<NewsItem[]>(() => {
    const rows = curated.data?.pages.flatMap((p) => p.results) ?? [];
    const seen = new Set<string>();
    const unique = rows.filter((r) => {
      const id = r.id as string;
      if (!id || seen.has(id)) return false;
      seen.add(id);
      return true;
    });
    return mapNewsResults(unique);
  }, [curated.data]);

  return {
    indices,
    indicesLoading,
    newsItems,
    newsLoading,
    curatedItems,
    curatedLoading: curated.isLoading,
    curatedHasNextPage: !!curated.hasNextPage,
    curatedIsFetchingNextPage: curated.isFetchingNextPage,
    curatedFetchNextPage: () => {
      void curated.fetchNextPage();
    },
    marketStatus,
    // Kept for backward compatibility with components that might use MarketStatusRef
    marketStatusRef: { current: marketStatus }
  };
}
