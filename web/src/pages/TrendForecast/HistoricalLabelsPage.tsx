import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, BrainCircuit, Download, History, Play, RefreshCw, RotateCcw, XCircle } from 'lucide-react';
import { Link } from 'react-router-dom';
import { backfillHistoricalLabelAttributions, cancelHistoricalLabelRun, createHistoricalLabelRun, getHistoricalLabelAttributions, getHistoricalLabelRuns, getHistoricalLabels, getTrendPool, historicalLabelExportUrl, retryHistoricalLabelAttributions, retryHistoricalLabelRun } from './api';
import { CATEGORY_LABELS } from './HistoricalAttributionDashboard';
import type { HistoricalLabelAttribution, HistoricalLabelRunRequest } from './types';
import './HistoricalLabelsPage.css';

const defaultEndDate = new Date().toISOString().slice(0, 10);
const defaultStartDate = new Date(new Date().setFullYear(new Date().getFullYear() - 1)).toISOString().slice(0, 10);

function labelName(value?: string | null): string {
  return value ? value.replace('_', ' · ') : '待生成';
}

function attributionName(value?: string | null): string {
  return value ? CATEGORY_LABELS[value] ?? value : '—';
}

function hitName(value?: boolean | null): string {
  return value === true ? '命中' : value === false ? '未命中' : '—';
}

function factValue(attribution: HistoricalLabelAttribution, key: string): string {
  const facts = attribution.analysis_snapshot.deterministic_facts;
  if (!facts || typeof facts !== 'object') return '—';
  const value = (facts as Record<string, unknown>)[key];
  return typeof value === 'number' ? `${(value * 100).toFixed(2)}%` : String(value ?? '—');
}

export default function HistoricalLabelsPage() {
  const [selectedSymbols, setSelectedSymbols] = useState<string[]>([]);
  const [runName, setRunName] = useState('过去一年四分类标签');
  const [startDate, setStartDate] = useState(defaultStartDate);
  const [endDate, setEndDate] = useState(defaultEndDate);
  const [selectedRunId, setSelectedRunId] = useState<string>();
  const queryClient = useQueryClient();
  const pool = useQuery({ queryKey: ['trendForecast', 'pool'], queryFn: getTrendPool, staleTime: 30_000 });
  const runs = useQuery({ queryKey: ['historicalLabelRuns'], queryFn: getHistoricalLabelRuns, refetchInterval: 5_000 });
  const selectedRun = useMemo(() => runs.data?.find((run) => run.run_id === selectedRunId) ?? runs.data?.[0], [runs.data, selectedRunId]);
  const [selectedLabelId, setSelectedLabelId] = useState<string>();
  const poolItems = pool.data?.items ?? [];
  const labels = useQuery({ queryKey: ['historicalLabels', selectedRun?.run_id], queryFn: () => getHistoricalLabels(selectedRun!.run_id), enabled: Boolean(selectedRun), refetchInterval: selectedRun?.status === 'running' ? 5_000 : false });
  const attributions = useQuery({ queryKey: ['historicalLabelAttributions', selectedRun?.run_id], queryFn: () => getHistoricalLabelAttributions(selectedRun!.run_id), enabled: Boolean(selectedRun), refetchInterval: selectedRun?.status === 'completed' ? 5_000 : false });
  const selectedAttribution = useMemo(() => attributions.data?.items.find((item) => item.label_id === selectedLabelId), [attributions.data, selectedLabelId]);
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['historicalLabelRuns'] });
    if (selectedRun) queryClient.invalidateQueries({ queryKey: ['historicalLabels', selectedRun.run_id] });
    if (selectedRun) queryClient.invalidateQueries({ queryKey: ['historicalLabelAttributions', selectedRun.run_id] });
    queryClient.invalidateQueries({ queryKey: ['trendForecast', 'historicalAttributionDashboard'] });
  };
  const createRun = useMutation({ mutationFn: createHistoricalLabelRun, onSuccess: (run) => { setSelectedRunId(run.run_id); invalidate(); } });
  const retryRun = useMutation({ mutationFn: retryHistoricalLabelRun, onSuccess: invalidate });
  const cancelRun = useMutation({ mutationFn: cancelHistoricalLabelRun, onSuccess: invalidate });
  const backfillAttributions = useMutation({ mutationFn: backfillHistoricalLabelAttributions, onSuccess: invalidate });
  const retryAttributions = useMutation({ mutationFn: retryHistoricalLabelAttributions, onSuccess: invalidate });
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!selectedSymbols.length) return;
    const request: HistoricalLabelRunRequest = { symbols: selectedSymbols, start_date: startDate, end_date: endDate, run_name: runName };
    createRun.mutate(request);
  };
  const toggleSymbol = (symbol: string) => setSelectedSymbols((current) => current.includes(symbol) ? current.filter((item) => item !== symbol) : [...current, symbol]);
  const cancelSelectedRun = () => {
    if (selectedRun && window.confirm(`确认取消“${selectedRun.run_name}”吗？未开始的标签将不再调用模型。`)) cancelRun.mutate(selectedRun.run_id);
  };

  return <div className="history-label-page">
    <header className="history-label-hero">
      <div><p>趋势预测 / 历史研究</p><h1>历史策略标签</h1><span>冻结当日数据，批量生成次交易日四分类标签。</span></div>
      <Link className="history-back-link" to="/trend-forecast"><ArrowLeft size={16} /> 返回实时预测</Link>
    </header>

    <section className="history-label-notice"><History size={18} /><p>本期只产出四分类预测标签。日线实际方向按“收红即 UP”记录；实际市场状态按 ADX14 自动结算。已结算但未命中的标签会生成可审计的错误归因。</p></section>
    <section className="history-label-grid">
      <form className="history-create-card" onSubmit={submit}>
        <div className="history-card-heading"><span>创建批次</span><small>复用趋势预测研究池</small></div>
        <div className="history-pool-selector"><div className="history-pool-selector-header"><span>选择标的</span><small>已选 {selectedSymbols.length} / {poolItems.length}</small><div><button type="button" onClick={() => setSelectedSymbols(poolItems.map((item) => item.stock.symbol))} disabled={!poolItems.length}>全选</button><button type="button" onClick={() => setSelectedSymbols([])} disabled={!selectedSymbols.length}>清空</button></div></div><div className="history-pool-options">{poolItems.map((item) => <label className="history-pool-option" key={item.stock.symbol}><input type="checkbox" checked={selectedSymbols.includes(item.stock.symbol)} onChange={() => toggleSymbol(item.stock.symbol)} /><span><b>{item.stock.name}</b><small>{item.stock.symbol}{item.fresh ? '' : ' · 数据待更新'}</small></span></label>)}{pool.isLoading ? <p className="history-empty">正在读取趋势预测研究池…</p> : null}{!pool.isLoading && !poolItems.length ? <p className="history-empty">趋势预测研究池为空，请先在实时预测页添加标的。</p> : null}</div></div>
        <label>批次名称<input value={runName} onChange={(event) => setRunName(event.target.value)} required /></label>
        <div className="history-date-row"><label>开始日期<input type="date" value={startDate} onChange={(event) => setStartDate(event.target.value)} required /></label><label>结束日期<input type="date" value={endDate} onChange={(event) => setEndDate(event.target.value)} required /></label></div>
        {createRun.isError ? <p className="history-error">{createRun.error instanceof Error ? createRun.error.message : '创建批次失败，请检查股票与日期。'}</p> : null}
        <button className="history-primary-button" disabled={createRun.isPending || !selectedSymbols.length} type="submit"><Play size={16} /> {createRun.isPending ? '正在创建…' : '创建并开始批量生成'}</button>
      </form>
      <section className="history-run-card">
        <div className="history-card-heading"><span>批次进度</span><small>{runs.data?.length ?? 0} 个批次</small></div>
        <div className="history-run-list">{runs.data?.map((run) => <button className={selectedRun?.run_id === run.run_id ? 'is-selected' : ''} key={run.run_id} onClick={() => setSelectedRunId(run.run_id)} type="button"><div><b>{run.run_name}</b><small>{run.start_date} 至 {run.end_date} · {run.symbols.length} 只</small></div><span className={`history-status status-${run.status}`}>{run.status}</span><em>{run.completed_count}/{run.total_count}</em></button>)}{!runs.data?.length && !runs.isLoading ? <p className="history-empty">尚未创建批次。</p> : null}</div>
      </section>
    </section>

    {selectedRun ? <section className="history-results-card">
      <header><div><span>批次结果</span><small>{selectedRun.run_name} · {selectedRun.completed_count}/{selectedRun.total_count} 已完成</small></div><div>{selectedRun.status === 'pending' || selectedRun.status === 'running' ? <button className="history-secondary-button history-cancel-button" disabled={cancelRun.isPending} onClick={cancelSelectedRun} type="button"><XCircle size={15} /> {cancelRun.isPending ? '正在取消…' : '取消批次'}</button> : null}{selectedRun.status !== 'cancelled' && selectedRun.failed_count ? <button className="history-secondary-button" disabled={retryRun.isPending} onClick={() => retryRun.mutate(selectedRun.run_id)} type="button"><RefreshCw size={15} /> 重试失败项</button> : null}{selectedRun.status === 'completed' ? <button className="history-secondary-button" disabled={backfillAttributions.isPending} onClick={() => backfillAttributions.mutate(selectedRun.run_id)} type="button"><BrainCircuit size={15} /> 补跑归因</button> : null}{selectedRun.status === 'completed' && ((attributions.data?.summary.failed_count ?? 0) + (attributions.data?.summary.unresolved_count ?? 0) > 0) ? <button className="history-secondary-button" disabled={retryAttributions.isPending} onClick={() => retryAttributions.mutate(selectedRun.run_id)} type="button"><RotateCcw size={15} /> 重试归因</button> : null}<a className="history-secondary-button" href={historicalLabelExportUrl(selectedRun.run_id)}><Download size={15} /> 导出 CSV</a></div></header>
      {cancelRun.isError ? <p className="history-error">{cancelRun.error instanceof Error ? cancelRun.error.message : '取消批次失败，请稍后重试。'}</p> : null}
      {attributions.data ? <section className="history-attribution-summary"><div><b>错误归因</b><small>{attributions.data.summary.completed_count + attributions.data.summary.unresolved_count}/{attributions.data.summary.total_count} 已处理</small></div><div className="history-attribution-bars">{attributions.data.summary.categories.length ? attributions.data.summary.categories.map((item) => <span key={item.category} title={`${attributionName(item.category)} ${item.count}`} style={{ width: `${(item.count / Math.max(attributions.data!.summary.completed_count, 1)) * 100}%` }}>{attributionName(item.category)} <b>{item.count}</b></span>) : <small>尚无已完成归因</small>}</div></section> : null}
      {backfillAttributions.isError || retryAttributions.isError ? <p className="history-error">归因任务提交失败，请稍后重试。</p> : null}
      <div className="history-table-wrap"><table><thead><tr><th>标的</th><th>预测日</th><th>目标日</th><th>预测标签</th><th>实际标签</th><th>四分类</th><th>方向</th><th>主错因</th><th>归因状态</th><th>结算状态</th></tr></thead><tbody>{labels.data?.map((item) => <tr className={selectedLabelId === item.label_id ? 'is-selected' : ''} key={item.label_id} onClick={() => setSelectedLabelId(item.label_id)}><td>{item.symbol}</td><td>{item.prediction_date}</td><td>{item.target_date}</td><td><span className={`history-label label-${item.predicted_regime?.toLowerCase()}`}>{labelName(item.predicted_label)}</span></td><td>{labelName(item.actual_label)}</td><td>{hitName(item.is_correct)}</td><td>{hitName(item.direction_correct)}</td><td>{attributionName(item.attribution_primary_category)}</td><td>{item.attribution_status ?? '—'}</td><td title={item.unresolved_reason ?? ''}>{item.status === 'completed' && !item.actual_label ? '待状态结算' : item.status}</td></tr>)}{!labels.data?.length && !labels.isLoading ? <tr><td colSpan={10} className="history-empty">该批次暂未生成记录。</td></tr> : null}</tbody></table></div>
      {selectedAttribution ? <section className="history-attribution-detail"><header><div><span>归因详情</span><small>{selectedAttribution.symbol} · {selectedAttribution.target_date} · {selectedAttribution.status}</small></div><b>{attributionName(selectedAttribution.primary_category)}</b></header><p>{selectedAttribution.summary ?? '归因尚未完成。'}</p><div className="history-attribution-facts"><span>开盘跳空 <b>{factValue(selectedAttribution, 'opening_gap_percent')}</b></span><span>日内振幅 <b>{factValue(selectedAttribution, 'daily_range_percent')}</b></span><span>波动放大 <b>{factValue(selectedAttribution, 'volatility_ratio')}</b></span><span>日内路径 <b>{factValue(selectedAttribution, 'intraday_path_available') === 'true' ? '已覆盖' : '未覆盖'}</b></span></div><ul>{selectedAttribution.evidence.map((evidence) => <li key={evidence}>{evidence}</li>)}</ul><footer><span>建议：{selectedAttribution.recommended_action ?? '—'}</span><span>置信度：{selectedAttribution.confidence ?? '—'}</span><span>版本：{selectedAttribution.prompt_version ?? '—'}</span></footer></section> : null}
    </section> : null}
  </div>;
}
