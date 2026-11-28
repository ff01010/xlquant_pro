import { useQuery } from '@tanstack/react-query';
import { Activity, CalendarRange, CircleDollarSign, ShieldCheck } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Area,
  AreaChart,
  CartesianGrid,
  Line,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { createFormatter } from '@/lib/format';
import { queryKeys } from '@/lib/queryKeys';
import StockSelectionStrategyNav from '@/components/StockSelectionStrategyNav';
import {
  getSmallCapNav,
  getSmallCapOverview,
  getSmallCapSelections,
  getSmallCapSnapshots,
  type NumericValue,
  type SmallCapVariant,
} from './utils/api';

const percentFormatter = createFormatter({ style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 });
const decimalFormatter = createFormatter({ minimumFractionDigits: 2, maximumFractionDigits: 2 });
const currencyFormatter = createFormatter({ notation: 'compact', maximumFractionDigits: 2 });

const variantLabels: Record<string, string> = {
  secondary__n15__rank_balanced: '风险优选15只',
  secondary__baseline_n50: '基础池50只',
  secondary__naive_n20: '直接截取20只',
  secondary__n20__rank_low_atr: '低波动优选20只',
};

const executionLabels: Record<string, string> = {
  bought: '本期新入',
  held: '继续持有',
  blocked_limit_up: '涨停未成交',
  missing_bar: '行情缺失',
};

function MeasuredChart({ children }: { children: (width: number) => ReactNode }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => {
      setWidth(Math.max(0, Math.round(entry.contentRect.width)));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return <div ref={containerRef} className="h-72 min-h-0 min-w-0">{width > 0 && children(width)}</div>;
}

function numberValue(value: NumericValue): number {
  return value === null ? 0 : Number(value);
}

function percentage(value: NumericValue): string {
  return value === null ? '—' : percentFormatter(Number(value));
}

function MetricCard({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="border-l border-white/15 px-4 first:border-l-0">
      <p className="text-[11px] font-medium tracking-[0.18em] text-slate-400">{label}</p>
      <p className="mt-2 font-mono text-2xl font-semibold text-white">{value}</p>
      <p className="mt-1 text-xs text-slate-400">{note}</p>
    </div>
  );
}

function ComparisonRow({ item, recommended }: { item: SmallCapVariant; recommended: string }) {
  const active = item.variant_key === recommended;
  return (
    <tr className={active ? 'bg-amber-50/80 dark:bg-amber-950/20' : ''}>
      <td className="px-4 py-3">
        <div className="flex items-center gap-2 font-medium">
          {variantLabels[item.variant_key] ?? item.variant_key}
          {active && <span className="rounded-full bg-amber-500 px-2 py-0.5 text-[10px] font-bold text-slate-950">推荐</span>}
        </div>
        <div className="mt-1 text-xs text-muted-foreground">平均持仓 {decimalFormatter(numberValue(item.average_holding_count))} 只</div>
      </td>
      <td className="px-4 py-3 font-mono">{percentage(item.annualized_return)}</td>
      <td className="px-4 py-3 font-mono text-rose-600">{percentage(item.maximum_drawdown)}</td>
      <td className="px-4 py-3 font-mono">{decimalFormatter(numberValue(item.sharpe_ratio))}</td>
      <td className="px-4 py-3 font-mono">{decimalFormatter(numberValue(item.annual_turnover))}倍</td>
      <td className="px-4 py-3 font-mono">{currencyFormatter(numberValue(item.total_delisting_write_off))}</td>
    </tr>
  );
}

export default function SmallCapSelectionPage() {
  useTranslation();
  const [selectedSignalDate, setSelectedSignalDate] = useState<string>();
  const overview = useQuery({ queryKey: queryKeys.smallCap.overview(), queryFn: getSmallCapOverview });
  const snapshots = useQuery({ queryKey: queryKeys.smallCap.snapshots(), queryFn: getSmallCapSnapshots });
  const selections = useQuery({
    queryKey: queryKeys.smallCap.selections(selectedSignalDate),
    queryFn: () => getSmallCapSelections(selectedSignalDate),
  });
  const nav = useQuery({ queryKey: queryKeys.smallCap.nav(), queryFn: getSmallCapNav });
  const recommended = overview.data?.variants.find(
    (item) => item.variant_key === overview.data?.recommended_variant,
  );
  const latestSnapshot = snapshots.data?.[0];
  const chartData = (nav.data ?? []).map((point) => ({
    日期: point.trade_date,
    策略净值: numberValue(point.normalized_nav),
    沪深300: numberValue(point.benchmark_nav),
  }));

  if (overview.isError) {
    return <div className="mx-auto max-w-[1500px] space-y-5 p-6"><StockSelectionStrategyNav /><div className="text-sm text-rose-600">小市值策略数据加载失败，请确认后端已重启并完成数据库迁移。</div></div>;
  }

  return (
    <div className="min-h-full bg-background px-4 py-5 text-foreground sm:px-6 lg:px-8">
      <div className="mx-auto max-w-[1500px] space-y-5">
        <StockSelectionStrategyNav />
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950 dark:border-amber-700 dark:bg-amber-950/30 dark:text-amber-100">
          <span className="font-semibold">人工风险检查：</span>当前未执行 ST／*ST 自动过滤，请在使用候选名单前人工排除风险警示股票。
        </div>
        <section className="overflow-hidden rounded-[28px] bg-slate-950 text-white shadow-[0_24px_80px_-34px_rgba(15,23,42,0.8)]">
          <div className="relative px-6 py-7 sm:px-8">
            <div className="absolute right-0 top-0 h-44 w-44 rounded-full bg-amber-400/15 blur-3xl" />
            <div className="relative flex flex-wrap items-start justify-between gap-5">
              <div>
                <p className="text-xs font-bold tracking-[0.28em] text-amber-400">独立策略 · 月度风险优选</p>
                <h1 className="mt-3 text-3xl font-semibold tracking-tight sm:text-4xl">小市值策略</h1>
                <p className="mt-3 max-w-2xl text-sm leading-6 text-slate-300">
                  从总市值最小的50只合格股票中，按波动风险与60日回撤风险各50%排序，形成15只月度研究名单。
                </p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.06] px-5 py-4 text-right backdrop-blur">
                <p className="text-xs text-slate-400">当前信号日</p>
                <p className="mt-1 font-mono text-lg font-semibold">{latestSnapshot?.signal_date ?? '加载中'}</p>
                <p className="mt-1 text-xs text-slate-400">{latestSnapshot ? `${latestSnapshot.entry_date} 开盘生效` : '等待月度结果'}</p>
              </div>
            </div>
          </div>
          <div className="grid gap-y-5 border-t border-white/10 bg-white/[0.03] py-5 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard label="年化收益" value={percentage(recommended?.annualized_return ?? null)} note="已计交易成本" />
            <MetricCard label="最大回撤" value={percentage(recommended?.maximum_drawdown ?? null)} note="历史日级净值" />
            <MetricCard label="风险收益比" value={recommended ? decimalFormatter(numberValue(recommended.sharpe_ratio)) : '—'} note="夏普比率" />
            <MetricCard label="平均持仓" value={recommended ? `${decimalFormatter(numberValue(recommended.average_holding_count))}只` : '—'} note="目标15只" />
          </div>
        </section>

        <section className="grid gap-5 xl:grid-cols-[1.5fr_1fr]">
          <article className="min-w-0 rounded-2xl border bg-card p-5 shadow-sm">
            <div className="flex items-center justify-between gap-3">
              <div><h2 className="font-semibold">历史净值</h2><p className="mt-1 text-xs text-muted-foreground">2021-01-12起，策略已计佣金、滑点、印花税与退市核销。</p></div>
              <Activity className="h-5 w-5 text-amber-500" />
            </div>
            <div className="mt-5 min-w-0">
              <MeasuredChart>
                {(width) => <AreaChart width={width} height={288} data={chartData} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                  <defs><linearGradient id="small-cap-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#f59e0b" stopOpacity={0.3} /><stop offset="100%" stopColor="#f59e0b" stopOpacity={0.01} /></linearGradient></defs>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} opacity={0.18} />
                  <XAxis dataKey="日期" minTickGap={70} tick={{ fontSize: 10 }} axisLine={false} tickLine={false} />
                  <YAxis tick={{ fontSize: 10 }} axisLine={false} tickLine={false} width={38} />
                  <Tooltip formatter={(value) => decimalFormatter(Number(value))} />
                  <Area type="monotone" dataKey="策略净值" stroke="#f59e0b" strokeWidth={2} fill="url(#small-cap-fill)" />
                  <Line type="monotone" dataKey="沪深300" stroke="#64748b" strokeWidth={1.5} dot={false} />
                </AreaChart>}
              </MeasuredChart>
            </div>
          </article>

          <article className="rounded-2xl border bg-card p-5 shadow-sm">
            <div className="flex items-center gap-2"><ShieldCheck className="h-5 w-5 text-emerald-600" /><h2 className="font-semibold">策略口径</h2></div>
            <div className="mt-5 space-y-4">
              {[
                ['基础股票池', '总市值从小到大前50只'],
                ['交易过滤', '自动排除停牌与上市不足250天；ST需人工排除'],
                ['流动性', '20日平均成交额不低于3000万元'],
                ['风险排序', 'ATR波动50%＋60日回撤50%'],
                ['执行方式', '月末收盘确认，次日开盘调仓'],
              ].map(([label, value], index) => (
                <div key={label} className="grid grid-cols-[32px_1fr] gap-3">
                  <span className="flex h-8 w-8 items-center justify-center rounded-full bg-slate-100 font-mono text-xs font-bold text-slate-600 dark:bg-slate-800 dark:text-slate-300">{index + 1}</span>
                  <div><p className="text-xs text-muted-foreground">{label}</p><p className="mt-0.5 text-sm font-medium">{value}</p></div>
                </div>
              ))}
            </div>
          </article>
        </section>

        <section className="rounded-2xl border bg-card shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b p-5">
            <div><h2 className="font-semibold">本期15只名单</h2><p className="mt-1 text-xs text-muted-foreground">50只仅用于机器内部排序，页面展示最终风险优选结果。</p></div>
            <div className="flex items-center gap-2"><CalendarRange className="h-4 w-4 text-muted-foreground" /><select value={selectedSignalDate ?? ''} onChange={(event) => setSelectedSignalDate(event.target.value || undefined)} className="rounded-lg border bg-background px-3 py-2 text-xs"><option value="">最新月份</option>{(snapshots.data ?? []).map((item) => <option key={item.signal_date} value={item.signal_date}>{item.signal_date} · {item.selected_count}只</option>)}</select></div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[820px] text-sm">
              <thead className="bg-muted/40 text-left text-xs text-muted-foreground"><tr><th className="px-4 py-3">基础池排名</th><th>股票</th><th>行业</th><th>总市值</th><th>20日平均成交额</th><th>目标权重</th><th>本期状态</th></tr></thead>
              <tbody>{(selections.data?.selections ?? []).map((item) => <tr key={item.stock_code} className="border-t transition-colors hover:bg-muted/30"><td className="px-4 py-3 font-mono">#{item.size_rank}</td><td><div className="font-medium">{item.stock_name}</div><div className="text-xs text-muted-foreground">{item.stock_code}</div></td><td>{item.industry ?? '未分类'}</td><td className="font-mono">{decimalFormatter(numberValue(item.market_cap) / 100_000_000)}亿元</td><td className="font-mono">{currencyFormatter(numberValue(item.average_amount_20))}</td><td className="font-mono">{percentage(item.target_weight)}</td><td><span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-200">{executionLabels[item.execution_status] ?? item.execution_status}</span></td></tr>)}</tbody>
            </table>
          </div>
        </section>

        <section className="grid gap-5 xl:grid-cols-[1.2fr_1fr]">
          <article className="overflow-hidden rounded-2xl border bg-card shadow-sm">
            <div className="border-b p-5"><h2 className="font-semibold">方案对比</h2><p className="mt-1 text-xs text-muted-foreground">风险优选不是简单截取市值最小的前15只。</p></div>
            <div className="overflow-x-auto"><table className="w-full min-w-[760px] text-sm"><thead className="bg-muted/40 text-left text-xs text-muted-foreground"><tr><th className="px-4 py-3">方案</th><th>年化收益</th><th>最大回撤</th><th>夏普</th><th>年换手</th><th>退市核销</th></tr></thead><tbody>{(overview.data?.variants ?? []).map((item) => <ComparisonRow key={item.variant_key} item={item} recommended={overview.data?.recommended_variant ?? ''} />)}</tbody></table></div>
          </article>
          <article className="rounded-2xl border bg-card p-5 shadow-sm">
            <div className="flex items-center gap-2"><CircleDollarSign className="h-5 w-5 text-amber-500" /><h2 className="font-semibold">逐年验证</h2></div>
            <div className="mt-4 space-y-2">{(overview.data?.yearly_results ?? []).map((item) => <div key={item.window_key} className="grid grid-cols-[52px_1fr_1fr] items-center rounded-xl bg-muted/40 px-3 py-2.5 text-sm"><span className="font-mono font-semibold">{item.window_key}</span><span className={numberValue(item.cumulative_return) >= 0 ? 'text-emerald-600' : 'text-rose-600'}>策略 {percentage(item.cumulative_return)}</span><span className="text-right text-muted-foreground">超额 {percentage(item.excess_return)}</span></div>)}</div>
            <p className="mt-4 text-xs leading-5 text-muted-foreground">历史结果仅用于参数研究，不构成收益承诺或买卖建议。</p>
          </article>
        </section>
      </div>
    </div>
  );
}
