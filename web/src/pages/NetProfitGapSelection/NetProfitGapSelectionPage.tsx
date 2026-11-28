import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  ArrowRight,
  BookOpenCheck,
  CalendarClock,
  FlaskConical,
  Gauge,
  Layers3,
  ShieldAlert,
} from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  Line,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import StockSelectionStrategyNav from '@/components/StockSelectionStrategyNav';
import { createFormatter } from '@/lib/format';
import { queryKeys } from '@/lib/queryKeys';
import {
  getNetProfitGapNav,
  getNetProfitGapOverview,
  getNetProfitGapParameters,
  getNetProfitGapSignals,
  getNetProfitGapSnapshots,
  getNetProfitGapTrades,
  type NetProfitGapVariant,
  type NumericValue,
} from './utils/api';

const percent = createFormatter({ style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 });
const decimal = createFormatter({ minimumFractionDigits: 2, maximumFractionDigits: 2 });
const compact = createFormatter({ notation: 'compact', maximumFractionDigits: 1 });

const eventLabels: Record<string, string> = {
  forecast: '业绩预告',
  express: '业绩快报',
  report: '正式财报',
};

const executionLabels: Record<string, string> = {
  bought: '已模拟成交',
  capacity_full: '组合未执行',
  blocked_limit_up: '一字涨停未成交',
  blocked_st: 'ST过滤',
  suspended: '停牌未成交',
  missing_bar: '行情不足',
  candidate: '候选',
};

const exitLabels: Record<string, string> = {
  take_profit: '止盈',
  stop_loss: '止损',
  max_holding: '到期退出',
  delisted: '退市处理',
  backtest_end: '回测期末',
};

const parameterGroups = [
  { key: 'final', label: '交叉复验' },
  { key: 'signal', label: '信号阈值' },
  { key: 'entry', label: '买入时点' },
  { key: 'exit', label: '退出规则' },
  { key: 'portfolio', label: '持仓组合' },
];

function numberValue(value: NumericValue): number {
  return value === null ? 0 : Number(value);
}

function percentage(value: NumericValue): string {
  return value === null ? '—' : percent(Number(value));
}

function MeasuredChart({ children }: { children: (width: number) => ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return <div ref={ref} className="h-72 min-w-0">{width > 0 && children(width)}</div>;
}

function parameterSummary(variant?: NetProfitGapVariant): string {
  if (!variant) return '等待参数结果';
  const item = variant.variant_parameters;
  const parts = [
    `净利润增长≥${percentage(item.profit_growth ?? null)}`,
    `跳空≥${percentage(item.opening_gap ?? null)}`,
    item.bullish_close ? '要求收阳' : '不强制收阳',
    item.industry_scope === 'four_industries' ? '消费·医药·电子·通信' : '全A股',
    item.entry_method === 'next_open' ? '次日开盘' : item.entry_method === 'next_close' ? '次日收盘' : '三日回踩',
    `最长${item.maximum_holding_days ?? '—'}天`,
    item.take_profit == null ? '不设固定止盈' : `止盈${percentage(item.take_profit)}`,
    `止损${percentage(item.stop_loss ?? null)}`,
    `最多${item.maximum_positions ?? '—'}只`,
  ];
  return parts.join(' · ');
}

function Metric({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="border-l border-slate-700/70 pl-4 first:border-l-0 first:pl-0">
      <p className="text-[10px] font-semibold tracking-[0.22em] text-slate-400">{label}</p>
      <p className="mt-2 font-mono text-2xl font-semibold text-slate-50">{value}</p>
      <p className="mt-1 text-xs text-slate-400">{note}</p>
    </div>
  );
}

function VariantName({ item, recommended }: { item: NetProfitGapVariant; recommended: string }) {
  const active = item.variant_key === recommended;
  return (
    <div>
      <div className="flex items-center gap-2 font-medium">
        {active ? '交叉复验推荐' : item.variant_key === 'article_baseline' ? '文章原始参数' : item.variant_key}
        {active && <span className="rounded-full bg-cyan-400 px-2 py-0.5 text-[10px] font-bold text-slate-950">推荐复核</span>}
      </div>
      <p className="mt-1 max-w-xl text-xs leading-5 text-muted-foreground">{parameterSummary(item)}</p>
    </div>
  );
}

export default function NetProfitGapSelectionPage() {
  const [parameterGroup, setParameterGroup] = useState('final');
  const [selectedReactionDate, setSelectedReactionDate] = useState<string>();
  const overview = useQuery({ queryKey: queryKeys.netProfitGap.overview(), queryFn: getNetProfitGapOverview });
  const parameters = useQuery({
    queryKey: queryKeys.netProfitGap.parameters(parameterGroup),
    queryFn: () => getNetProfitGapParameters(parameterGroup),
  });
  const snapshots = useQuery({ queryKey: queryKeys.netProfitGap.snapshots(), queryFn: getNetProfitGapSnapshots });
  const signals = useQuery({
    queryKey: queryKeys.netProfitGap.signals(selectedReactionDate),
    queryFn: () => getNetProfitGapSignals(selectedReactionDate),
  });
  const trades = useQuery({ queryKey: queryKeys.netProfitGap.trades(), queryFn: getNetProfitGapTrades });
  const nav = useQuery({ queryKey: queryKeys.netProfitGap.nav(), queryFn: getNetProfitGapNav });

  if (overview.isLoading) return <div className="p-8 text-sm text-muted-foreground">正在读取净利润断层研究结果…</div>;
  if (overview.isError || !overview.data) return <div className="p-8 text-sm text-rose-600">暂时无法读取净利润断层研究结果。</div>;

  const recommended = overview.data.variants.find((item) => item.variant_key === overview.data.recommended_variant);
  const baseline = overview.data.variants.find((item) => item.variant_key === 'article_baseline');
  const chartData = (nav.data ?? []).map((item) => ({
    日期: item.trade_date,
    策略净值: numberValue(item.normalized_nav),
    沪深300: numberValue(item.benchmark_nav),
    回撤: numberValue(item.drawdown),
  }));

  return (
    <div className="h-full overflow-auto bg-[radial-gradient(circle_at_12%_0%,rgba(34,211,238,0.08),transparent_32%),radial-gradient(circle_at_92%_18%,rgba(249,115,22,0.07),transparent_28%)]">
      <div className="mx-auto max-w-[1500px] space-y-5 p-4 sm:p-6 lg:p-8">
        <StockSelectionStrategyNav />
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950 dark:border-amber-700 dark:bg-amber-950/30 dark:text-amber-100">
          <span className="font-semibold">人工风险检查：</span>当前未执行 ST／*ST 自动过滤，请在使用候选名单前人工排除风险警示股票。
        </div>

        <section className="relative overflow-hidden rounded-[28px] border border-slate-700/60 bg-slate-950 px-6 py-7 text-slate-50 shadow-2xl shadow-slate-950/10 sm:px-8">
          <div className="pointer-events-none absolute -right-20 -top-24 h-72 w-72 rounded-full border-[42px] border-cyan-400/10" />
          <div className="relative grid gap-8 xl:grid-cols-[1.15fr_1fr]">
            <div>
              <div className="flex items-center gap-2 text-xs font-semibold tracking-[0.24em] text-cyan-300">
                <BookOpenCheck className="h-4 w-4" />
                基本面事件 × 价格确认
              </div>
              <h1 className="mt-4 text-3xl font-semibold tracking-tight sm:text-4xl">净利润断层策略</h1>
              <p className="mt-3 max-w-3xl text-sm leading-6 text-slate-300">
                不预测财报，只观察公开业绩事件之后市场是否用跳空确认。所有反应日严格晚于公告日，参数结论来自2021年以来的逐年复验。
              </p>
              <div className="mt-6 flex flex-wrap items-center gap-2 text-xs">
                {['公告公开', '跳空确认', '次日模拟执行'].map((label, index) => (
                  <div key={label} className="flex items-center gap-2">
                    <span className="rounded-full border border-cyan-300/30 bg-cyan-300/10 px-3 py-1.5 text-cyan-100">{label}</span>
                    {index < 2 && <ArrowRight className="h-3.5 w-3.5 text-slate-600" />}
                  </div>
                ))}
              </div>
            </div>
            <div className="grid grid-cols-2 gap-5 self-end sm:grid-cols-4 xl:grid-cols-2">
              <Metric label="年化收益" value={percentage(recommended?.annualized_return ?? null)} note="推荐参数历史模拟" />
              <Metric label="最大回撤" value={percentage(recommended?.maximum_drawdown ?? null)} note="推荐上限控制35%" />
              <Metric label="夏普比率" value={decimal(numberValue(recommended?.sharpe_ratio ?? null))} note="含手续费与滑点" />
              <Metric label="年度正超额" value={`${recommended?.positive_window_count ?? 0}/${recommended?.test_window_count ?? 0}`} note="逐年独立复验" />
            </div>
          </div>
          <div className="relative mt-7 rounded-2xl border border-white/10 bg-white/[0.045] px-4 py-3 text-xs leading-5 text-slate-300">
            <span className="font-semibold text-cyan-200">当前建议人工复核：</span> {parameterSummary(recommended)}
          </div>
        </section>

        <section className="grid gap-5 xl:grid-cols-[1.6fr_1fr]">
          <article className="rounded-2xl border bg-card p-5 shadow-sm">
            <div className="mb-4 flex items-start justify-between gap-4">
              <div><h2 className="font-semibold">策略净值与沪深300</h2><p className="mt-1 text-xs text-muted-foreground">推荐参数，截止 {overview.data.run.end_date}</p></div>
              <Activity className="h-5 w-5 text-cyan-600" />
            </div>
            <MeasuredChart>{(width) => (
              <AreaChart width={width} height={288} data={chartData} margin={{ top: 8, right: 8, bottom: 0, left: -14 }}>
                <defs><linearGradient id="profit-gap-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#06b6d4" stopOpacity={0.28} /><stop offset="100%" stopColor="#06b6d4" stopOpacity={0.01} /></linearGradient></defs>
                <CartesianGrid strokeDasharray="3 5" vertical={false} opacity={0.25} />
                <XAxis dataKey="日期" minTickGap={72} tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} domain={['auto', 'auto']} />
                <Tooltip />
                <Area type="monotone" dataKey="策略净值" stroke="#0891b2" strokeWidth={2.2} fill="url(#profit-gap-fill)" isAnimationActive={false} />
                <Line type="monotone" dataKey="沪深300" stroke="#f97316" strokeWidth={1.5} dot={false} isAnimationActive={false} />
              </AreaChart>
            )}</MeasuredChart>
          </article>

          <article className="rounded-2xl border bg-card p-5 shadow-sm">
            <div className="flex items-center gap-2"><ShieldAlert className="h-5 w-5 text-orange-500" /><h2 className="font-semibold">原始规则对照</h2></div>
            <div className="mt-5 grid grid-cols-2 gap-3">
              <div className="rounded-xl bg-muted/50 p-3"><p className="text-xs text-muted-foreground">原始年化</p><p className="mt-1 font-mono text-xl">{percentage(baseline?.annualized_return ?? null)}</p></div>
              <div className="rounded-xl bg-muted/50 p-3"><p className="text-xs text-muted-foreground">原始回撤</p><p className="mt-1 font-mono text-xl text-rose-600">{percentage(baseline?.maximum_drawdown ?? null)}</p></div>
              <div className="rounded-xl bg-muted/50 p-3"><p className="text-xs text-muted-foreground">模拟交易</p><p className="mt-1 font-mono text-xl">{baseline?.trade_count ?? 0}</p></div>
              <div className="rounded-xl bg-muted/50 p-3"><p className="text-xs text-muted-foreground">胜率</p><p className="mt-1 font-mono text-xl">{percentage(baseline?.win_rate ?? null)}</p></div>
            </div>
            <p className="mt-4 text-xs leading-5 text-muted-foreground">原文参数保留为固定基准，不会因研究推荐变化而被覆盖。</p>
          </article>
        </section>

        <section className="rounded-2xl border bg-card shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-4 border-b p-5">
            <div><h2 className="font-semibold">最近完整交易日候选</h2><p className="mt-1 text-xs text-muted-foreground">反应日 {signals.data?.reaction_date ?? '暂无'}，没有信号时保持为空</p></div>
            <div className="flex items-center gap-3">
              <select
                value={selectedReactionDate ?? ''}
                onChange={(event) => setSelectedReactionDate(event.target.value || undefined)}
                className="rounded-lg border bg-background px-3 py-2 text-xs"
                aria-label="选择候选日期"
              >
                <option value="">最新完整交易日</option>
                {(snapshots.data ?? []).map((item) => (
                  <option key={item.reaction_date} value={item.reaction_date}>
                    {item.reaction_date} · {item.signal_count}只
                  </option>
                ))}
              </select>
              <CalendarClock className="h-5 w-5 text-cyan-600" />
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[900px] text-sm">
              <thead className="bg-muted/40 text-left text-xs text-muted-foreground"><tr><th className="px-5 py-3">股票</th><th className="px-4 py-3">事件</th><th className="px-4 py-3">净利润增长</th><th className="px-4 py-3">跳空</th><th className="px-4 py-3">公告/反应</th><th className="px-4 py-3">计划执行</th><th className="px-4 py-3">状态</th></tr></thead>
              <tbody className="divide-y">
                {(signals.data?.signals ?? []).map((item) => (
                  <tr key={`${item.stock_code}-${item.announcement_date}`} className="hover:bg-muted/25">
                    <td className="px-5 py-3"><p className="font-medium">{item.stock_name}</p><p className="font-mono text-xs text-muted-foreground">{item.stock_code}</p></td>
                    <td className="px-4 py-3">{eventLabels[item.event_type] ?? item.event_type}<p className="text-xs text-muted-foreground">{item.report_date}</p></td>
                    <td className="px-4 py-3 font-mono text-emerald-600">{percentage(item.net_profit_growth_yoy)}</td>
                    <td className="px-4 py-3 font-mono">{percentage(item.opening_gap)}</td>
                    <td className="px-4 py-3 text-xs"><p>{item.announcement_date}</p><p className="text-muted-foreground">→ {item.reaction_date}</p></td>
                    <td className="px-4 py-3 font-mono text-xs">{item.planned_entry_date ?? '—'}</td>
                    <td className="px-4 py-3"><span className="rounded-full bg-cyan-50 px-2 py-1 text-xs text-cyan-800 dark:bg-cyan-950/40 dark:text-cyan-200">{executionLabels[item.execution_status] ?? item.execution_status}</span></td>
                  </tr>
                ))}
                {!signals.data?.signals.length && <tr><td colSpan={7} className="px-5 py-10 text-center text-sm text-muted-foreground">最近完整交易日没有新增净利润断层候选。</td></tr>}
              </tbody>
            </table>
          </div>
        </section>

        <section className="rounded-2xl border bg-card shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-4 border-b p-5">
            <div className="flex items-center gap-2"><FlaskConical className="h-5 w-5 text-cyan-600" /><div><h2 className="font-semibold">参数研究台</h2><p className="mt-1 text-xs text-muted-foreground">先看稳定平台，再看单项最高收益</p></div></div>
            <div className="flex flex-wrap rounded-xl bg-muted p-1">
              {parameterGroups.map((group) => <button key={group.key} type="button" onClick={() => setParameterGroup(group.key)} className={`rounded-lg px-3 py-1.5 text-xs transition ${parameterGroup === group.key ? 'bg-background font-medium shadow-sm' : 'text-muted-foreground'}`}>{group.label}</button>)}
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1000px] text-sm">
              <thead className="bg-muted/40 text-left text-xs text-muted-foreground"><tr><th className="px-5 py-3">参数组合</th><th className="px-4 py-3">样本/交易</th><th className="px-4 py-3">胜率</th><th className="px-4 py-3">年化收益</th><th className="px-4 py-3">最大回撤</th><th className="px-4 py-3">夏普</th><th className="px-4 py-3">年度稳定</th><th className="px-4 py-3">结论</th></tr></thead>
              <tbody className="divide-y">
                {(parameters.data ?? []).map((item) => <tr key={item.variant_key} className="align-top hover:bg-muted/25"><td className="max-w-xl px-5 py-3"><VariantName item={item} recommended={overview.data.recommended_variant} /></td><td className="px-4 py-3 font-mono">{item.signal_count}/{item.trade_count}</td><td className="px-4 py-3 font-mono">{percentage(item.win_rate)}</td><td className="px-4 py-3 font-mono">{percentage(item.annualized_return)}</td><td className="px-4 py-3 font-mono text-rose-600">{percentage(item.maximum_drawdown)}</td><td className="px-4 py-3 font-mono">{item.sharpe_ratio === null ? '—' : decimal(numberValue(item.sharpe_ratio))}</td><td className="px-4 py-3 font-mono">{item.positive_window_count}/{item.test_window_count}</td><td className="px-4 py-3"><p className="font-medium">{item.assessment_status}</p><p className="mt-1 max-w-xs text-xs leading-5 text-muted-foreground">{item.assessment_reason}</p></td></tr>)}
              </tbody>
            </table>
          </div>
        </section>

        <section className="grid gap-5 xl:grid-cols-[1fr_1.4fr]">
          <article className="rounded-2xl border bg-card p-5 shadow-sm">
            <div className="flex items-center gap-2"><Gauge className="h-5 w-5 text-cyan-600" /><h2 className="font-semibold">年度复验</h2></div>
            <div className="mt-4 space-y-2">{overview.data.yearly_results.map((item) => <div key={item.window_key} className="grid grid-cols-[48px_1fr_1fr] rounded-xl bg-muted/40 px-3 py-2.5 text-sm"><span className="font-mono font-semibold">{item.window_key}</span><span>策略 {percentage(item.cumulative_return)}</span><span className="text-right text-muted-foreground">超额 {percentage(item.excess_return)}</span></div>)}</div>
          </article>
          <article className="rounded-2xl border bg-card p-5 shadow-sm">
            <div className="flex items-center gap-2"><Layers3 className="h-5 w-5 text-orange-500" /><h2 className="font-semibold">数据覆盖与口径</h2></div>
            <div className="mt-4 grid gap-3 sm:grid-cols-3">{overview.data.data_coverage.map((item) => <div key={`${item.event_type}-${item.data_source}`} className="rounded-xl border p-3"><p className="text-xs text-muted-foreground">{eventLabels[item.event_type] ?? item.event_type} · {item.data_source === 'qmt' ? 'QMT' : 'AKShare'}</p><p className="mt-2 font-mono text-xl font-semibold">{compact(item.record_count)}</p><p className="mt-1 text-xs text-muted-foreground">覆盖 {compact(item.stock_count)} 只</p></div>)}</div>
            <p className="mt-4 text-xs leading-5 text-muted-foreground">公告仅有日期时，反应日固定为公告日之后的首个交易日；历史结果含手续费、滑点、停牌、涨停无法成交和退市约束，ST／*ST 需人工排除，仅用于参数研究。</p>
          </article>
        </section>

        <section className="rounded-2xl border bg-card p-5 shadow-sm">
          <div className="flex items-center gap-2"><Layers3 className="h-5 w-5 text-cyan-600" /><h2 className="font-semibold">最近模拟退出</h2></div>
          <div className="mt-4 overflow-x-auto"><table className="w-full min-w-[850px] text-sm"><thead className="text-left text-xs text-muted-foreground"><tr><th className="py-2">股票</th><th>买入</th><th>退出</th><th>持有</th><th>净收益</th><th>原因</th></tr></thead><tbody className="divide-y">{(trades.data ?? []).slice(0, 20).map((item) => <tr key={`${item.stock_code}-${item.entry_date}`}><td className="py-3"><span className="font-medium">{item.stock_name}</span><span className="ml-2 font-mono text-xs text-muted-foreground">{item.stock_code}</span></td><td>{item.entry_date}</td><td>{item.exit_date}</td><td>{item.holding_days}天</td><td className={numberValue(item.net_return) >= 0 ? 'font-mono text-emerald-600' : 'font-mono text-rose-600'}>{percentage(item.net_return)}</td><td>{exitLabels[item.exit_reason] ?? item.exit_reason}</td></tr>)}</tbody></table></div>
        </section>
      </div>
    </div>
  );
}
