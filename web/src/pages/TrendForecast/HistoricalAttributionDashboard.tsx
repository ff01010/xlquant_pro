import { Braces, CircleAlert, DatabaseZap } from 'lucide-react';
import type { HistoricalAttributionDashboard as HistoricalAttributionDashboardData } from './types';

type HistoricalAttributionDashboardProps = {
  data?: HistoricalAttributionDashboardData;
  isLoading: boolean;
  isError: boolean;
};

const CATEGORY_LABELS: Record<string, string> = {
  OPENING_GAP: '开盘跳空',
  INTRADAY_REVERSAL: '盘中反转',
  VOLATILITY_BREAKOUT: '异常波动',
  EXTERNAL_MARKET_DIVERGENCE: '外围背离',
  NEWS_EVENT_MISSING: '新闻缺口',
  MODEL_SIGNAL_CONFLICT: '信号冲突',
  DATA_QUALITY: '数据质量',
  HORIZON_MISMATCH: '周期错配',
  NO_CLEAR_CAUSE: '无法可靠归因',
};

function percentage(value: number, total: number): string {
  return total ? `${((value / total) * 100).toFixed(0)}%` : '0%';
}

function DimensionList({ title, items }: { title: string; items: Array<{ key: string; count: number }> }) {
  const maximum = Math.max(...items.map((item) => item.count), 1);
  return <section className="attribution-dimension">
    <h3>{title}</h3>
    {items.length ? items.slice(0, 6).map((item) => <div className="attribution-dimension-row" key={item.key}>
      <span>{item.key}</span><i><b style={{ width: `${(item.count / maximum) * 100}%` }} /></i><em>{item.count}</em>
    </div>) : <p>暂无已完成归因</p>}
  </section>;
}

export function HistoricalAttributionDashboard({ data, isLoading, isError }: HistoricalAttributionDashboardProps) {
  if (isLoading) return <section className="attribution-dashboard attribution-dashboard-state">正在汇总日预测错误归因…</section>;
  if (isError || !data) return <section className="attribution-dashboard attribution-dashboard-state is-error"><CircleAlert size={17} /> 归因仪表盘读取失败。</section>;
  const completed = data.completed_count + data.unresolved_count;
  const total = data.total_count;
  return <section className="attribution-dashboard">
    <header>
      <div><p>ERROR INTELLIGENCE</p><h2><Braces size={18} /> 日预测错误归因</h2></div>
      <span><DatabaseZap size={15} /> 仅使用冻结预测与结算事实</span>
    </header>
    <div className="attribution-overview">
      <div><span>归因覆盖率</span><strong>{percentage(completed, total)}</strong><small>{completed} / {total} 条未命中已分析</small></div>
      <p>归因是用于改进优先级的分析假设，不是市场因果结论。新闻、外围市场或分钟行情未冻结时，会明确保留“无法验证”。</p>
      <div className="attribution-states"><span>待处理 {data.pending_count}</span><span>运行中 {data.running_count}</span><span>失败 {data.failed_count}</span></div>
    </div>
    <div className="attribution-content">
      <section className="attribution-causes"><h3>主错因分布</h3>{data.categories.length ? data.categories.map((item) => <div className="attribution-cause-row" key={item.category}>
        <span>{CATEGORY_LABELS[item.category] ?? item.category}</span><i><b style={{ width: percentage(item.count, data.completed_count) }} /></i><em>{item.count}</em>
      </div>) : <p>尚无可展示的归因结果。</p>}</section>
      <div className="attribution-dimensions"><DimensionList title="高频标的" items={data.symbols} /><DimensionList title="月份分布" items={data.months} /></div>
    </div>
  </section>;
}

export { CATEGORY_LABELS };
