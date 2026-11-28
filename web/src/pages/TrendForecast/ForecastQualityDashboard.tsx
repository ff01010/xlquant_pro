import { BarChart3, CheckCircle2, CircleAlert, ListFilter } from 'lucide-react';
import type { ForecastPerformanceDashboard, ForecastPerformanceSlot } from './types';

type ForecastQualityDashboardProps = {
  data?: ForecastPerformanceDashboard;
  isLoading: boolean;
  isError: boolean;
  onOpenDetails: () => void;
};

const SLOT_LABELS: Record<ForecastPerformanceSlot['run_slot'], string> = {
  PREOPEN: '开盘前',
  MIDDAY: '午间',
  POSTCLOSE: '收盘后',
};

function percent(value: number | null | undefined): string {
  return typeof value === 'number' ? `${(value * 100).toFixed(1)}%` : '—';
}

function Distribution({ slot }: { slot: ForecastPerformanceSlot }) {
  const total = slot.settled_count || 1;
  const sections = [
    ['bull', slot.actual_bull_count, '看多'],
    ['range', slot.actual_range_count, '震荡'],
    ['bear', slot.actual_bear_count, '看空'],
  ] as const;
  return <div className="forecast-quality-distribution" aria-label="实际方向分布">
    <div className="forecast-quality-distribution-bar">
      {sections.map(([key, count, label]) => <span className={`is-${key}`} key={key} style={{ width: `${(count / total) * 100}%` }} title={`${label} ${count}`} />)}
    </div>
    <small>实际：多 {slot.actual_bull_count} / 震 {slot.actual_range_count} / 空 {slot.actual_bear_count}</small>
  </div>;
}

export function ForecastQualityDashboard({ data, isLoading, isError, onOpenDetails }: ForecastQualityDashboardProps) {
  if (isLoading) return <section className="forecast-quality-dashboard is-state">正在计算已结算预测的质量指标…</section>;
  if (isError) return <section className="forecast-quality-dashboard is-state is-error">预测质量数据暂不可用，保留原始预测记录。</section>;
  if (!data?.settled_count) return <section className="forecast-quality-dashboard is-state">尚无可结算预测；到达目标交易日并获得收盘价后将自动汇总。<button className="forecast-quality-details-button" type="button" onClick={onOpenDetails}><ListFilter size={15} /> 查看结算明细</button></section>;
  return <section className="forecast-quality-dashboard" aria-label="预测质量仪表盘">
    <header>
      <div><p>FORECAST QUALITY</p><h2><BarChart3 size={18} /> 预测质量仪表盘</h2></div>
      <div className="forecast-quality-header-actions"><span><CheckCircle2 size={15} /> 仅统计已结算方向</span><button className="forecast-quality-details-button" type="button" onClick={onOpenDetails}><ListFilter size={15} /> 查看结算明细</button></div>
    </header>
    <div className="forecast-quality-overall">
      <div><span>总体胜率</span><strong>{percent(data.win_rate)}</strong><small>{data.correct_count} / {data.settled_count} 命中</small></div>
      <p>阈值按标的近 20 个交易日波动率动态计算；缺失行情或午间参考价不会进入胜率分母。</p>
    </div>
    <div className="forecast-quality-slots">
      {data.slots.map((slot) => <article key={slot.run_slot}>
        <div className="forecast-quality-slot-heading"><span>{SLOT_LABELS[slot.run_slot]}</span><b>{percent(slot.win_rate)}</b></div>
        <div className="forecast-quality-winbar"><span style={{ width: `${(slot.win_rate ?? 0) * 100}%` }} /></div>
        <div className="forecast-quality-counts"><span>命中 {slot.correct_count}/{slot.settled_count}</span><span>待结算 {slot.pending_count}</span></div>
        <Distribution slot={slot} />
        {slot.unresolved_count ? <small className="forecast-quality-unresolved"><CircleAlert size={12} /> 无法结算 {slot.unresolved_count}</small> : null}
      </article>)}
    </div>
  </section>;
}
