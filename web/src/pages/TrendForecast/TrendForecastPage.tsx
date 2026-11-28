import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CalendarDays, ChevronLeft, ChevronRight, Database, Plus, Search, Settings2, TrendingDown, TrendingUp, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { addTrendPoolItem, getForecastErrorAttribution, getTrendAgentForecast, getTrendForecastHistory, getTrendForecastPerformance, getTrendPool, getTrendPoolForecasts, getTrendResearch, removeTrendPoolItem, searchTrendStocks } from './api';
import { ForecastErrorAttributionDashboard } from './ForecastErrorAttributionDashboard';
import { ForecastQualityDashboard } from './ForecastQualityDashboard';
import { ForecastSettlementDrawer } from './ForecastSettlementDrawer';
import { ForecastSnapshotPanel } from './ForecastSnapshotPanel';
import { ResearchPoolForecastOverview } from './ResearchPoolForecastOverview';
import { ResearchCandlestickChart } from './ResearchCandlestickChart';
import './TrendForecastPage.css';

const DEFAULT_SYMBOL = '688981.SH';
const FORECAST_SLOTS = [{ key: 'PREOPEN', label: '开盘前' }, { key: 'MIDDAY', label: '午间' }, { key: 'POSTCLOSE', label: '收盘后' }] as const;
function formatNumber(value: number | null | undefined, digits = 2): string {
  return typeof value === 'number'
    ? new Intl.NumberFormat('zh-CN', { maximumFractionDigits: digits }).format(value)
    : '—';
}

function formatPercent(value: number | null | undefined): string {
  return typeof value === 'number' ? `${value >= 0 ? '+' : ''}${value.toFixed(2)}%` : '—';
}

export default function TrendForecastPage() {
  const [selectedSymbol, setSelectedSymbol] = useState(DEFAULT_SYMBOL);
  const [selectedDate, setSelectedDate] = useState<string>();
  const [selectedSlot, setSelectedSlot] = useState<'PREOPEN' | 'MIDDAY' | 'POSTCLOSE'>('MIDDAY');
  const [isManagerOpen, setIsManagerOpen] = useState(false);
  const [isSettlementOpen, setIsSettlementOpen] = useState(false);
  const [managerQuery, setManagerQuery] = useState('');
  const queryClient = useQueryClient();
  const pool = useQuery({ queryKey: ['trendForecast', 'pool'], queryFn: getTrendPool, staleTime: 30_000 });
  const forecastHistory = useQuery({ queryKey: ['trendForecast', 'forecastHistory'], queryFn: getTrendForecastHistory, staleTime: 30_000 });
  const forecastPerformance = useQuery({ queryKey: ['trendForecast', 'forecastPerformance'], queryFn: getTrendForecastPerformance, staleTime: 30_000 });
  const attributionDashboard = useQuery({ queryKey: ['trendForecast', 'forecastErrorAttribution'], queryFn: getForecastErrorAttribution, staleTime: 30_000 });
  const poolForecasts = useQuery({ queryKey: ['trendForecast', 'poolForecasts', selectedSlot, selectedDate], queryFn: () => getTrendPoolForecasts(selectedSlot, selectedDate), staleTime: 30_000 });
  const stockSearch = useQuery({
    queryKey: ['trendForecast', 'managerSearch', managerQuery],
    queryFn: () => searchTrendStocks(managerQuery),
    enabled: isManagerOpen && managerQuery.trim().length > 0,
    staleTime: 30_000,
  });
  const research = useQuery({
    queryKey: ['trendForecast', 'research', selectedSymbol],
    queryFn: () => getTrendResearch(selectedSymbol),
    enabled: Boolean(selectedSymbol),
    staleTime: 30_000,
  });
  const agentForecast = useQuery({
    queryKey: ['trendForecast', 'agentForecast', selectedSymbol, selectedSlot, selectedDate],
    queryFn: () => getTrendAgentForecast(selectedSymbol, selectedSlot, selectedDate),
    enabled: Boolean(selectedSymbol),
    staleTime: 30_000,
  });
  const detail = research.data;
  const isPositive = (detail?.price.change_percent ?? 0) >= 0;
  const featureRows = detail?.features ? [
    ['MA5', detail.features.ma5], ['MA10', detail.features.ma10], ['MA20', detail.features.ma20],
    ['5 日收益', detail.features.ret_5d == null ? null : detail.features.ret_5d * 100],
    ['量比', detail.features.volume_ratio_5d], ['ATR14', detail.features.atr14],
  ] : [];
  const poolItems = pool.data?.items ?? [];
  const historyItems = forecastHistory.data?.items ?? [];
  const historyIndex = historyItems.findIndex((item) => item.target_date === selectedDate);
  const staleCount = poolItems.filter((item) => !item.fresh).length;
  const applyPool = (nextPool: typeof pool.data) => {
    queryClient.setQueryData(['trendForecast', 'pool'], nextPool);
  };
  const addItem = useMutation({
    mutationFn: addTrendPoolItem,
    onSuccess: (nextPool) => {
      applyPool(nextPool);
      setManagerQuery('');
    },
  });
  const removeItem = useMutation({
    mutationFn: removeTrendPoolItem,
    onSuccess: (nextPool) => applyPool(nextPool),
  });
  useEffect(() => {
    if (!poolItems.length) {
      setSelectedSymbol('');
      return;
    }
    if (!poolItems.some((item) => item.stock.symbol === selectedSymbol)) {
      setSelectedSymbol(poolItems[0].stock.symbol);
    }
  }, [poolItems, selectedSymbol]);
  useEffect(() => {
    const latest = forecastHistory.data?.items[0];
    if (!latest || selectedDate) return;
    setSelectedDate(latest.target_date);
    if (latest.run_slots.includes('MIDDAY')) setSelectedSlot('MIDDAY');
    else setSelectedSlot(latest.run_slots[0]);
  }, [forecastHistory.data, selectedDate]);

  return (
    <div className="trend-page">
      <header className="trend-header">
        <div>
          <p className="trend-eyebrow">A 股研究 · 本地数据</p>
          <h1>趋势预测</h1>
          <p className="trend-subtitle">真实本地日线与特征数据。预测结果仅在本地模型任务产出后展示。</p>
        </div>
        <div className="trend-header-actions">
          <div className="trend-source-note"><Database size={15} /> 日线：ashare_agent · 预测：项目 Agent</div>
          <Link className="trend-manage-button" to="/trend-forecast/labels"><CalendarDays size={15} /> 历史策略标签</Link>
          <button className="trend-manage-button" type="button" onClick={() => setIsManagerOpen(true)}><Settings2 size={15} /> 管理研究池 <b>{poolItems.length}</b></button>
        </div>
      </header>

      <section className="trend-pool-summary">
        <div><span>研究池</span><b>{pool.data?.pool_name ?? '加载中'}</b></div>
        <div><span>覆盖标的</span><b>{poolItems.length || '—'}</b></div>
        <div><span>数据待更新</span><b>{poolItems.length ? staleCount : '—'}</b></div>
        <p>{poolItems.length ? '午间自动化完成后，项目 Agent 将把研究池预测写入本页。' : '正在读取本地研究池。'}</p>
      </section>

      <section className="trend-forecast-history" aria-label="预测历史筛选">
        <header><div><CalendarDays size={16} /><span>预测回溯</span></div><small>按交易日查看三轮判断</small></header>
        <div className="trend-history-controls">
          <div className="trend-history-date"><button aria-label="较新预测日" disabled={historyIndex <= 0} type="button" onClick={() => setSelectedDate(historyItems[historyIndex - 1]?.target_date)}><ChevronLeft size={16} /></button><select aria-label="预测日期" value={selectedDate ?? ''} onChange={(event) => setSelectedDate(event.target.value)}>{historyItems.map((item) => <option key={item.target_date} value={item.target_date}>{item.target_date}</option>)}</select><button aria-label="较早预测日" disabled={historyIndex < 0 || historyIndex >= historyItems.length - 1} type="button" onClick={() => setSelectedDate(historyItems[historyIndex + 1]?.target_date)}><ChevronRight size={16} /></button></div>
          <div className="trend-history-slots">{FORECAST_SLOTS.map((slot) => <button className={selectedSlot === slot.key ? 'is-active' : ''} disabled={Boolean(selectedDate && !historyItems.find((item) => item.target_date === selectedDate)?.run_slots.includes(slot.key))} key={slot.key} type="button" onClick={() => setSelectedSlot(slot.key)}>{slot.label}</button>)}</div>
        </div>
      </section>

      <ForecastQualityDashboard data={forecastPerformance.data} isError={forecastPerformance.isError} isLoading={forecastPerformance.isLoading} onOpenDetails={() => setIsSettlementOpen(true)} />
      <ForecastErrorAttributionDashboard data={attributionDashboard.data} isError={attributionDashboard.isError} isLoading={attributionDashboard.isLoading} />

      <ResearchPoolForecastOverview
        data={poolForecasts.data}
        isError={poolForecasts.isError}
        isLoading={poolForecasts.isLoading}
        onSelect={setSelectedSymbol}
        selectedSymbol={selectedSymbol}
      />

      <div className="trend-layout">
        <aside className="trend-picker">
          <div className="trend-picker-heading"><span>本地研究池</span><small>{poolItems.length} 只</small></div>
          {poolItems.map((item) => <button className={`trend-stock-row ${selectedSymbol === item.stock.symbol ? 'is-selected' : ''}`} key={item.stock.symbol} type="button" onClick={() => setSelectedSymbol(item.stock.symbol)}>
            <span className="trend-stock-code">{item.stock.symbol}</span><span>{item.stock.name}</span><small>{formatPercent(item.change_percent)}</small>
          </button>)}
          {!poolItems.length && !pool.isLoading ? <p className="trend-picker-empty">研究池为空，请通过右上角管理入口添加标的。</p> : null}
        </aside>

        <main className="trend-content">
          {research.isLoading ? <section className="trend-state">正在读取本地 A 股研究数据…</section> : null}
          {research.isError ? <section className="trend-state trend-state-error">无法读取该标的的本地研究数据，请确认代码或稍后重试。</section> : null}
          {!selectedSymbol && !pool.isLoading ? <section className="trend-state">当前研究池为空。请从右上角“管理研究池”中添加已覆盖日线的股票。</section> : null}
          {detail ? <>
            <section className="trend-hero-card">
              <div className="trend-stock-heading">
                <div><p>{detail.stock.symbol} · {detail.stock.board ?? detail.stock.exchange}</p><h2>{detail.stock.name}</h2></div>
                <span className={detail.quality.fresh ? 'trend-fresh' : 'trend-stale'}>{detail.quality.fresh ? '数据已对齐最近交易日' : '数据待更新'}</span>
              </div>
              <div className="trend-price-row">
                <div><span>最近收盘</span><strong>{formatNumber(detail.price.close)}</strong></div>
                <div className={isPositive ? 'trend-up' : 'trend-down'}>{isPositive ? <TrendingUp size={18} /> : <TrendingDown size={18} />}<b>{formatPercent(detail.price.change_percent)}</b><small>截至 {detail.price.as_of_date}</small></div>
              </div>
              <div className="trend-chart"><ResearchCandlestickChart bars={detail.history} /></div>
            </section>

            <section className="trend-forecast-section">
              <ForecastSnapshotPanel assessment={agentForecast.data} isLoading={agentForecast.isLoading} isError={agentForecast.isError} />
            </section>

            <section className="trend-card trend-features-card">
              <div className="trend-card-title"><span>本地特征快照</span><small>特征日期与日线独立维护</small></div>
              {featureRows.length ? <div className="trend-feature-grid">{featureRows.map(([label, value]) => <div key={label}><span>{label}</span><b>{label === '5 日收益' ? formatPercent(value as number | null) : formatNumber(value as number | null, 3)}</b></div>)}</div> : <div className="trend-empty-inline">本地特征尚未生成，暂不展示推导指标。</div>}
            </section>

            <section className="trend-card trend-quality-card">
              <div className="trend-card-title"><span><Database size={17} /> 数据质量</span><small>本地日线完整性</small></div>
              <div className="trend-quality-content">
                <div className="trend-quality-score"><strong>{Math.round(detail.quality.coverage * 100)}%</strong><span>近 60 个交易日覆盖</span></div>
                <div className="trend-quality-notes">{[...detail.quality.missing_items, ...detail.quality.warnings].map((item) => <p className="trend-quality-note" key={item}>{item}</p>)}</div>
              </div>
            </section>
          </> : null}
        </main>
      </div>

      {isManagerOpen ? <div className="trend-drawer-layer" role="presentation" onMouseDown={() => setIsManagerOpen(false)}>
        <aside className="trend-drawer" role="dialog" aria-modal="true" aria-label="管理研究池" onMouseDown={(event) => event.stopPropagation()}>
          <header><div><p>研究池</p><h2>管理研究池</h2></div><button type="button" aria-label="关闭" onClick={() => setIsManagerOpen(false)}><X size={19} /></button></header>
          <section className="trend-drawer-current"><span>当前有效标的</span><b>{poolItems.length} 只</b><p>取消关注只会结束有效期，不会删除历史记录。</p></section>
          <section className="trend-drawer-section">
            <label htmlFor="trend-manager-search">加入已覆盖日线的股票</label>
            <div className="trend-search-box"><Search size={16} /><input id="trend-manager-search" autoFocus value={managerQuery} onChange={(event) => setManagerQuery(event.target.value)} placeholder="输入代码或名称" /></div>
            <div className="trend-drawer-results">
              {stockSearch.isFetching ? <p>正在检索可研究标的…</p> : null}
              {stockSearch.data?.results.map((stock) => {
                const inPool = poolItems.some((item) => item.stock.symbol === stock.symbol);
                return <div className="trend-drawer-stock" key={stock.symbol}><div><b>{stock.name}</b><span>{stock.symbol}</span></div><button type="button" disabled={inPool || addItem.isPending} onClick={() => addItem.mutate(stock.symbol)}>{inPool ? '已关注' : <><Plus size={14} /> 加入</>}</button></div>;
              })}
              {stockSearch.data && !stockSearch.data.results.length ? <p>没有找到已覆盖日线的股票。</p> : null}
              {addItem.isError ? <p className="trend-drawer-error">加入失败，请稍后重试。</p> : null}
            </div>
          </section>
          <section className="trend-drawer-section"><label>当前研究池</label><div className="trend-drawer-results">{poolItems.map((item) => <div className="trend-drawer-stock" key={item.stock.symbol}><div><b>{item.stock.name}</b><span>{item.stock.symbol}</span></div><button className="trend-remove-button" type="button" disabled={removeItem.isPending} onClick={() => removeItem.mutate(item.stock.symbol)}>取消关注</button></div>)}{removeItem.isError ? <p className="trend-drawer-error">取消关注失败，请稍后重试。</p> : null}</div></section>
        </aside>
      </div> : null}
      <ForecastSettlementDrawer isOpen={isSettlementOpen} onClose={() => setIsSettlementOpen(false)} />
    </div>
  );
}
