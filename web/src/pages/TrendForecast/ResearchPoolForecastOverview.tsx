import { AlertTriangle, ArrowDownUp, CircleDashed, Sparkles } from 'lucide-react';
import { useMemo, useState } from 'react';
import type { TrendPoolForecastItem, TrendPoolForecasts } from './types';

type SortKey = 'bull' | 'symbol';

type ResearchPoolForecastOverviewProps = {
  data?: TrendPoolForecasts;
  isError: boolean;
  isLoading: boolean;
  onSelect: (symbol: string) => void;
  selectedSymbol: string;
};

function formatProbability(value: number): string {
  return `${(value * 100).toFixed(0)}%`;
}

function regimeLabel(value: string): string {
  return ({ bull: '偏多', range: '震荡', bear: '偏空' } as Record<string, string>)[value] ?? '震荡';
}

function confidenceLabel(value: string): string {
  return ({ low: '低', medium: '中', high: '高' } as Record<string, string>)[value] ?? '低';
}

function researchView(item: TrendPoolForecastItem) {
  return item.agent_forecast?.research_view ?? item.snapshot?.research_view;
}

function sortItems(items: TrendPoolForecastItem[], sortKey: SortKey): TrendPoolForecastItem[] {
  return [...items].sort((left, right) => {
    const stateOrder = Number(right.forecast_state === 'available') - Number(left.forecast_state === 'available');
    if (stateOrder) return stateOrder;
    if (sortKey === 'bull') return (researchView(right)?.bull ?? -1) - (researchView(left)?.bull ?? -1);
    return left.stock.symbol.localeCompare(right.stock.symbol);
  });
}

function ForecastProbabilities({ item }: { item: TrendPoolForecastItem }) {
  const view = researchView(item);
  if (!view) return <p className="trend-overview-card-detail">{item.forecast_detail}</p>;
  return <div className="trend-overview-probabilities">
    <span>多 {formatProbability(view.bull)}</span><span>锯 {formatProbability(view.range)}</span><span>空 {formatProbability(view.bear)}</span>
  </div>;
}

function statusLabel(item: TrendPoolForecastItem): string {
  if (item.forecast_state === 'available') return `置信度 ${confidenceLabel(researchView(item)?.confidence ?? '')}`;
  if (item.forecast_state === 'missing') return '等待预测';
  return '暂不可用';
}

function ForecastCard({ item, onSelect, selected }: { item: TrendPoolForecastItem; onSelect: () => void; selected: boolean }) {
  const view = researchView(item);
  return <button className={`trend-overview-card is-${item.forecast_state} ${selected ? 'is-selected' : ''}`} type="button" onClick={onSelect}>
    <div className="trend-overview-card-heading"><span>{item.stock.symbol}</span><em>{statusLabel(item)}</em></div>
    <strong>{item.stock.name}</strong>
    <div className="trend-overview-regime">{view ? regimeLabel(view.regime) : '暂无研究结论'}</div>
    <ForecastProbabilities item={item} />
    <footer><span>{item.forecast_target_date ? `目标日 ${item.forecast_target_date}` : item.snapshot ? `目标日 ${item.snapshot.target_date}` : item.as_of_date ? `日线 ${item.as_of_date}` : '等待数据'}</span><span>{item.fresh ? '数据新鲜' : '数据待更新'}</span></footer>
  </button>;
}

function OverviewState({ isError, isLoading }: Pick<ResearchPoolForecastOverviewProps, 'isError' | 'isLoading'>) {
  if (isLoading) return <section className="trend-overview-state"><CircleDashed size={17} className="trend-spin" /> 正在汇总研究池预测快照…</section>;
  if (isError) return <section className="trend-overview-state is-error"><AlertTriangle size={17} /> 预测总览暂不可用，不展示推断结果。</section>;
  return <section className="trend-overview-state"><Sparkles size={17} /> 当前研究池尚无标的。</section>;
}

export function ResearchPoolForecastOverview(props: ResearchPoolForecastOverviewProps) {
  const [sortKey, setSortKey] = useState<SortKey>('bull');
  const items = useMemo(() => sortItems(props.data?.items ?? [], sortKey), [props.data?.items, sortKey]);
  if (!items.length) return <OverviewState isError={props.isError} isLoading={props.isLoading} />;

  return <section className="trend-overview" aria-label="研究池预测总览">
    <header className="trend-overview-header"><div><p>POOL FORECAST BOARD</p><h2>研究池预测总览</h2></div><div className="trend-overview-sort" aria-label="排序方式"><ArrowDownUp size={14} /><button className={sortKey === 'bull' ? 'is-active' : ''} type="button" onClick={() => setSortKey('bull')}>看多概率</button><button className={sortKey === 'symbol' ? 'is-active' : ''} type="button" onClick={() => setSortKey('symbol')}>代码</button></div></header>
    <div className="trend-overview-grid">{items.map((item) => <ForecastCard item={item} key={item.stock.symbol} onSelect={() => props.onSelect(item.stock.symbol)} selected={item.stock.symbol === props.selectedSymbol} />)}</div>
  </section>;
}
