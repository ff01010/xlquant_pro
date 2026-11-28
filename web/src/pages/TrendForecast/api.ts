import { api } from '@/api/client';
import type { AgentForecastAssessment, ForecastAttributionDashboard, ForecastPerformanceDashboard, ForecastSettlementPage, ForecastSettlementResult, HistoricalAttributionDashboard, HistoricalAttributionRunResponse, HistoricalAttributionTaskResponse, HistoricalLabelRecord, HistoricalLabelRun, HistoricalLabelRunRequest, TrendForecastHistory, TrendForecastRun, TrendForecastSnapshot, TrendLedger, TrendPool, TrendPoolForecasts, TrendResearch, TrendSearchResponse } from './types';

export async function searchTrendStocks(query: string): Promise<TrendSearchResponse> {
  const { data } = await api.get('/api/v1/ashare-research/stocks', {
    params: { q: query, limit: 12 },
  });
  return data;
}

export async function getTrendResearch(symbol: string): Promise<TrendResearch> {
  const { data } = await api.get(`/api/v1/ashare-research/stocks/${encodeURIComponent(symbol)}`);
  return data;
}

export async function getTrendLedger(symbol: string): Promise<TrendLedger> {
  const { data } = await api.get(`/api/v1/ashare-research/stocks/${encodeURIComponent(symbol)}/ledger`);
  return data;
}

export async function getTrendForecastSnapshot(
  symbol: string,
  runSlot?: 'PREOPEN' | 'MIDDAY' | 'POSTCLOSE',
): Promise<TrendForecastSnapshot | null> {
  const response = await api.get<TrendForecastSnapshot>(
    `/api/v1/ashare-research/stocks/${encodeURIComponent(symbol)}/forecast`,
    { params: runSlot ? { run_slot: runSlot } : undefined, validateStatus: (status) => status === 200 || status === 404 },
  );
  return response.status === 404 ? null : response.data;
}

export async function getTrendAgentForecast(symbol: string, runSlot: 'PREOPEN' | 'MIDDAY' | 'POSTCLOSE', targetDate?: string): Promise<AgentForecastAssessment | null> {
  const response = await api.get<AgentForecastAssessment>(
    `/api/v1/ashare-research/stocks/${encodeURIComponent(symbol)}/agent-forecast`,
    { params: { run_slot: runSlot, target_date: targetDate }, validateStatus: (status) => status === 200 || status === 404 },
  );
  return response.status === 404 ? null : response.data;
}

export async function createTrendForecastRun(symbol: string): Promise<TrendForecastRun> {
  const { data } = await api.post(`/api/v1/ashare-research/stocks/${encodeURIComponent(symbol)}/forecast-runs`, {});
  return data;
}

export async function getTrendForecastRun(taskId: string): Promise<TrendForecastRun> {
  const { data } = await api.get(`/api/v1/ashare-research/forecast-runs/${encodeURIComponent(taskId)}`);
  return data;
}

export async function getTrendPool(): Promise<TrendPool> {
  const { data } = await api.get('/api/v1/ashare-research/pool');
  return data;
}

export async function getTrendPoolForecasts(runSlot: 'PREOPEN' | 'MIDDAY' | 'POSTCLOSE', targetDate?: string): Promise<TrendPoolForecasts> {
  const { data } = await api.get('/api/v1/ashare-research/pool/forecasts', { params: { run_slot: runSlot, target_date: targetDate } });
  return data;
}

export async function getTrendForecastHistory(): Promise<TrendForecastHistory> {
  const { data } = await api.get('/api/v1/ashare-research/forecast-history');
  return data;
}

export async function getTrendForecastPerformance(): Promise<ForecastPerformanceDashboard> {
  const { data } = await api.get('/api/v1/ashare-research/forecast-performance');
  return data;
}

export async function getForecastSettlements(params: {
  symbol?: string;
  result?: ForecastSettlementResult;
  runSlot?: 'PREOPEN' | 'MIDDAY' | 'POSTCLOSE';
  limit: number;
  offset: number;
}): Promise<ForecastSettlementPage> {
  const { data } = await api.get('/api/v1/ashare-research/forecast-settlements', {
    params: {
      symbol: params.symbol || undefined,
      result: params.result,
      run_slot: params.runSlot,
      limit: params.limit,
      offset: params.offset,
    },
  });
  return data;
}

export async function getForecastErrorAttribution(): Promise<ForecastAttributionDashboard> {
  const { data } = await api.get('/api/v1/ashare-research/forecast-error-attribution');
  return data;
}

export async function addTrendPoolItem(symbol: string): Promise<TrendPool> {
  const { data } = await api.post('/api/v1/ashare-research/pool/items', { symbol });
  return data;
}

export async function removeTrendPoolItem(symbol: string): Promise<TrendPool> {
  const { data } = await api.delete(`/api/v1/ashare-research/pool/items/${encodeURIComponent(symbol)}`);
  return data;
}

export async function createHistoricalLabelRun(request: HistoricalLabelRunRequest): Promise<HistoricalLabelRun> {
  const { data } = await api.post('/api/v1/ashare-research/historical-label-runs', request);
  return data;
}

export async function getHistoricalLabelRuns(): Promise<HistoricalLabelRun[]> {
  const { data } = await api.get('/api/v1/ashare-research/historical-label-runs');
  return data;
}

export async function getHistoricalLabels(runId: string): Promise<HistoricalLabelRecord[]> {
  const { data } = await api.get(`/api/v1/ashare-research/historical-label-runs/${encodeURIComponent(runId)}/labels`);
  return data;
}

export async function retryHistoricalLabelRun(runId: string): Promise<HistoricalLabelRun> {
  const { data } = await api.post(`/api/v1/ashare-research/historical-label-runs/${encodeURIComponent(runId)}/retry`);
  return data;
}

export async function cancelHistoricalLabelRun(runId: string): Promise<HistoricalLabelRun> {
  const { data } = await api.post(`/api/v1/ashare-research/historical-label-runs/${encodeURIComponent(runId)}/cancel`);
  return data;
}

export async function getHistoricalLabelAttributions(runId: string): Promise<HistoricalAttributionRunResponse> {
  const { data } = await api.get(`/api/v1/ashare-research/historical-label-runs/${encodeURIComponent(runId)}/attributions`);
  return data;
}

export async function backfillHistoricalLabelAttributions(runId: string): Promise<HistoricalAttributionTaskResponse> {
  const { data } = await api.post(`/api/v1/ashare-research/historical-label-runs/${encodeURIComponent(runId)}/attributions/backfill`);
  return data;
}

export async function retryHistoricalLabelAttributions(runId: string): Promise<HistoricalAttributionTaskResponse> {
  const { data } = await api.post(`/api/v1/ashare-research/historical-label-runs/${encodeURIComponent(runId)}/attributions/retry`);
  return data;
}

export async function getHistoricalAttributionDashboard(): Promise<HistoricalAttributionDashboard> {
  const { data } = await api.get('/api/v1/ashare-research/historical-label-attribution-dashboard');
  return data;
}

export function historicalLabelExportUrl(runId: string): string {
  return `/api/v1/ashare-research/historical-label-runs/${encodeURIComponent(runId)}/export`;
}
