/**
 * Batch snapshot API primitives for the quote layer.
 *
 * Live in lib/quotes so nothing in lib/ imports a page — `quoteBatcher` calls
 * these directly and Dashboard/utils/api re-exports them for back-compat. Both
 * hit the shared axios client and return the raw batch envelope
 * (`snapshots | results | data`), swallowing network errors to `{}`.
 */
import { api } from '@/api/client';
import { normalizeIndexKey } from '@/lib/marketUtils';

export interface SnapshotEntry {
  symbol: string;
  name?: string;
  price?: number;
  change?: number;
  change_percent?: number;
  previous_close?: number;
  early_trading_change_percent?: number;
  late_trading_change_percent?: number;
  // Backend ships additional fields (open/high/low/volume, …); accept them so a
  // snapshot row is assignable to the quote layer's QuoteRow.
  [key: string]: unknown;
}

export interface SnapshotResponse {
  snapshots?: SnapshotEntry[];
  results?: SnapshotEntry[];
  data?: SnapshotEntry[];
}

// Default index basket for a no-arg indexes batch (mirrors Dashboard's).
const DEFAULT_INDEX_SYMBOLS: string[] = ['000001.SH', '399001.SZ', '399006.SZ', '000300.SH', '000688.SH'];

/**
 * GET /api/v1/market-data/snapshots/indexes?symbols=000001.SH,399001.SZ,...
 * Batch snapshot for mainland index symbols (uppercase).
 */
export async function getSnapshotIndexes(symbols: string[] = DEFAULT_INDEX_SYMBOLS): Promise<SnapshotResponse> {
  const list = symbols.map((s) => normalizeIndexKey(s));
  try {
    const { data } = await api.get('/api/v1/market-data/snapshots/indexes', {
      params: { symbols: list.join(',') },
    });
    return data || {};
  } catch (e: unknown) {
    const err = e as { message?: string };
    console.error('[API] getSnapshotIndexes failed:', err?.message);
    return {};
  }
}

/**
 * GET /api/v1/market-data/snapshots/stocks?symbols=AAPL,TSLA,...
 * Batch snapshot for stock symbols (trimmed, uppercased).
 */
export async function getSnapshotStocks(symbols: string[]): Promise<SnapshotResponse> {
  const list = [...(symbols || [])].map((s) => String(s).trim().toUpperCase()).filter(Boolean);
  if (!list.length) return {};
  try {
    const { data } = await api.get('/api/v1/market-data/snapshots/stocks', {
      params: { symbols: list.join(',') },
    });
    return data || {};
  } catch (e: unknown) {
    const err = e as { message?: string };
    console.error('[API] getSnapshotStocks failed:', err?.message);
    return {};
  }
}
