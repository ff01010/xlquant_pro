import { Braces, CircleAlert, DatabaseZap } from 'lucide-react';
import type { ForecastAttributionDashboard as ForecastAttributionDashboardData } from './types';

type ForecastErrorAttributionDashboardProps = {
  data?: ForecastAttributionDashboardData;
  isLoading: boolean;
  isError: boolean;
};

const CATEGORY_LABELS: Record<string, string> = {
  market_regime: '市场状态误判',
  signal_conflict: '信号冲突',
  data_quality: '数据质量',
  event_risk: '事件风险',
  threshold: '方向阈值',
  timing: '预测时点',
  reasoning: '推理问题',
  unknown: '无法可靠归因',
};

const SLOT_LABELS: Record<string, string> = {
  PREOPEN: '开盘前',
  MIDDAY: '午间',
  POSTCLOSE: '收盘后',
};

function percentage(value: number, total: number): string {
  return total ? `${((value / total) * 100).toFixed(0)}%` : '0%';
}

function DimensionList({ title, items }: { title: string; items: Array<{ key: string; count: number }> }) {
  const maximum = Math.max(...items.map((item) => item.count), 1);
  return <section className="attribution-dimension">
    <h3>{title}</h3>
    {items.length ? items.map((item) => <div className="attribution-dimension-row" key={item.key}>
      <span>{SLOT_LABELS[item.key] ?? item.key}</span><i><b style={{ width: `${(item.count / maximum) * 100}%` }} /></i><em>{item.count}</em>
    </div>) : <p>暂无已完成归因</p>}
  </section>;
}

export function ForecastErrorAttributionDashboard({ data, isLoading, isError }: ForecastErrorAttributionDashboardProps) {
  if (isLoading) return <section className="attribution-dashboard attribution-dashboard-state">正在汇总日预测错误归因…</section>;
  if (isError || !data) return <section className="attribution-dashboard attribution-dashboard-state is-error"><CircleAlert size={17} /> 日预测错误归因读取失败。</section>;
  return <section className="attribution-dashboard">
    <header>
      <div><p>ERROR INTELLIGENCE</p><h2><Braces size={18} /> 日预测错误归因</h2></div>
      <span><DatabaseZap size={15} /> 三分类日预测 · {data.label_schema_version}</span>
    </header>
    <div className="attribution-overview">
      <div><span>归因覆盖率</span><strong>{percentage(data.completed_count, data.total_count)}</strong><small>{data.completed_count} / {data.total_count} 条预测失误已分析</small></div>
      <p>仅对已结算且方向未命中的预测归因。模型只读取冻结的预测结论与结算事实；事实不足时保留“无法可靠归因”。</p>
      <div className="attribution-states"><span>待处理 {data.pending_count}</span><span>已完成 {data.completed_count}</span><span>暂不可用 {data.unavailable_count}</span></div>
    </div>
    <div className="attribution-content">
      <section className="attribution-causes"><h3>主错因分布</h3>{data.categories.length ? data.categories.map((item) => <div className="attribution-cause-row" key={item.category}>
        <span>{CATEGORY_LABELS[item.category] ?? item.category}</span><i><b style={{ width: percentage(item.count, data.completed_count) }} /></i><em>{item.count}</em>
      </div>) : <p>尚无可展示的归因结果。</p>}</section>
      <div className="attribution-dimensions"><DimensionList title="预测时段" items={data.slots} /><DimensionList title="高频标的" items={data.symbols} /></div>
    </div>
  </section>;
}
