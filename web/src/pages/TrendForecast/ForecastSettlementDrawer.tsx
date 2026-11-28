import { ChevronLeft, ChevronRight, ListFilter, Search, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getForecastSettlements } from './api';
import type { ForecastSettlementEntry, ForecastSettlementResult } from './types';

type ForecastSettlementDrawerProps = {
  isOpen: boolean;
  onClose: () => void;
};

const PAGE_SIZE = 30;
const SLOT_OPTIONS = [
  { key: '', label: '全部时段' },
  { key: 'PREOPEN', label: '开盘前' },
  { key: 'MIDDAY', label: '午间' },
  { key: 'POSTCLOSE', label: '收盘后' },
] as const;
const RESULT_OPTIONS: Array<{ key: '' | ForecastSettlementResult; label: string }> = [
  { key: '', label: '全部结果' },
  { key: 'hit', label: '命中' },
  { key: 'miss', label: '未命中' },
  { key: 'pending', label: '待结算' },
  { key: 'unresolved', label: '无法结算' },
];

const LABELS: Record<string, string> = { bull: '看多', range: '震荡', bear: '看空' };
const SLOT_LABELS: Record<ForecastSettlementEntry['run_slot'], string> = {
  PREOPEN: '开盘前',
  MIDDAY: '午间',
  POSTCLOSE: '收盘后',
};

function outcome(entry: ForecastSettlementEntry): string {
  if (entry.status === 'pending') return '待结算';
  if (entry.status === 'unresolved') return '无法结算';
  return entry.is_correct ? '命中' : '未命中';
}

function outcomeClass(entry: ForecastSettlementEntry): string {
  if (entry.status === 'pending') return 'is-pending';
  if (entry.status === 'unresolved') return 'is-unresolved';
  return entry.is_correct ? 'is-hit' : 'is-miss';
}

export function ForecastSettlementDrawer({ isOpen, onClose }: ForecastSettlementDrawerProps) {
  const [symbol, setSymbol] = useState('');
  const [result, setResult] = useState<'' | ForecastSettlementResult>('');
  const [runSlot, setRunSlot] = useState<'' | ForecastSettlementEntry['run_slot']>('');
  const [page, setPage] = useState(0);
  const settlements = useQuery({
    queryKey: ['trendForecast', 'forecastSettlements', symbol, result, runSlot, page],
    queryFn: () => getForecastSettlements({
      symbol,
      result: result || undefined,
      runSlot: runSlot || undefined,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    }),
    enabled: isOpen,
    staleTime: 30_000,
  });

  useEffect(() => {
    setPage(0);
  }, [symbol, result, runSlot]);

  if (!isOpen) return null;
  const total = settlements.data?.total_count ?? 0;
  const pageStart = total ? page * PAGE_SIZE + 1 : 0;
  const pageEnd = Math.min((page + 1) * PAGE_SIZE, total);

  return <div className="trend-drawer-layer" role="presentation" onMouseDown={onClose}>
    <aside className="trend-drawer trend-settlement-drawer" role="dialog" aria-modal="true" aria-label="预测结算明细" onMouseDown={(event) => event.stopPropagation()}>
      <header><div><p>FORECAST LEDGER</p><h2><ListFilter size={19} /> 预测结算明细</h2></div><button type="button" aria-label="关闭" onClick={onClose}><X size={19} /></button></header>
      <p className="trend-settlement-description">逐条查看与预测质量仪表盘同源的实时结算事实；按目标交易日倒序排列。</p>
      <div className="trend-settlement-filters">
        <label className="trend-search-box"><Search size={16} /><input value={symbol} onChange={(event) => setSymbol(event.target.value)} placeholder="股票代码，如 688981.SH" /></label>
        <select aria-label="结算结果" value={result} onChange={(event) => setResult(event.target.value as '' | ForecastSettlementResult)}>{RESULT_OPTIONS.map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}</select>
        <select aria-label="预测时段" value={runSlot} onChange={(event) => setRunSlot(event.target.value as '' | ForecastSettlementEntry['run_slot'])}>{SLOT_OPTIONS.map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}</select>
      </div>
      {settlements.isLoading ? <p className="trend-settlement-state">正在读取结算明细…</p> : null}
      {settlements.isError ? <p className="trend-settlement-state trend-state-error">结算明细读取失败，请稍后重试。</p> : null}
      {!settlements.isLoading && !settlements.isError ? <>
        <div className="trend-settlement-summary">共 {total} 条记录{total ? `，当前显示 ${pageStart}–${pageEnd}` : ''}</div>
        <div className="trend-settlement-table-wrap"><table className="trend-settlement-table"><thead><tr><th>预测日</th><th>目标日</th><th>股票</th><th>时段</th><th>预测</th><th>实际</th><th>结果</th><th>错误归因</th></tr></thead><tbody>{settlements.data?.items.map((entry) => <tr key={entry.evaluation_id}><td>{entry.forecasted_at.slice(0, 10)}</td><td>{entry.target_date}</td><td>{entry.symbol}</td><td>{SLOT_LABELS[entry.run_slot]}</td><td>{LABELS[entry.predicted_label] ?? entry.predicted_label}</td><td>{entry.actual_label ? LABELS[entry.actual_label] ?? entry.actual_label : '—'}</td><td><span className={`trend-settlement-badge ${outcomeClass(entry)}`}>{outcome(entry)}</span>{entry.unresolved_reason ? <small title={entry.unresolved_reason}>原因</small> : null}</td><td>{entry.attribution_primary_category ?? entry.attribution_status ?? '—'}</td></tr>)}{!settlements.data?.items.length ? <tr><td className="trend-settlement-empty" colSpan={8}>没有符合筛选条件的结算记录。</td></tr> : null}</tbody></table></div>
        <footer className="trend-settlement-pagination"><button type="button" disabled={page === 0} onClick={() => setPage((current) => current - 1)}><ChevronLeft size={16} /> 上一页</button><button type="button" disabled={pageEnd >= total} onClick={() => setPage((current) => current + 1)}>下一页 <ChevronRight size={16} /></button></footer>
      </> : null}
    </aside>
  </div>;
}
