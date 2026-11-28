import { useQuery } from '@tanstack/react-query';
import { Activity, CalendarDays, Flame, Layers3, Rows3, ShieldCheck } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import StockSelectionStrategyNav from '@/components/StockSelectionStrategyNav';
import { createFormatter } from '@/lib/format';
import { queryKeys } from '@/lib/queryKeys';
import { cn } from '@/lib/utils';
import {
  getTripleVolumeCandidates,
  type TripleVolumeCandidate,
  type TripleVolumePhase,
} from './utils/api';

const decimal = createFormatter({ minimumFractionDigits: 2, maximumFractionDigits: 2 });
const percent = createFormatter({ style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 });
const precisePercent = createFormatter({ style: 'percent', minimumFractionDigits: 2, maximumFractionDigits: 2 });
const signedPercent = createFormatter({
  style: 'percent',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
  signDisplay: 'always',
});

const phaseLabels: Record<TripleVolumePhase, string> = {
  SIGNAL: '放量确认',
  OBSERVING: 'T+1 观察',
  ENTRY_T2: 'T+2 首批',
  ENTRY_T3: 'T+3 二批',
  CONSOLIDATING: '持续震荡',
  RIGHT_SIDE: '右侧确认',
};

const phaseStyles: Record<TripleVolumePhase, string> = {
  SIGNAL: 'bg-violet-100 text-violet-700 dark:bg-violet-950/50 dark:text-violet-300',
  OBSERVING: 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200',
  ENTRY_T2: 'bg-amber-100 text-amber-800 dark:bg-amber-950/50 dark:text-amber-300',
  ENTRY_T3: 'bg-orange-100 text-orange-800 dark:bg-orange-950/50 dark:text-orange-300',
  CONSOLIDATING: 'bg-blue-100 text-blue-700 dark:bg-blue-950/50 dark:text-blue-300',
  RIGHT_SIDE: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300',
};

type PhaseFilter = 'ALL' | TripleVolumePhase;

function plannedPosition(candidate: TripleVolumeCandidate): string {
  if (candidate.trading_day_age < 2) return '等待建仓窗口';
  if (candidate.phase === 'RIGHT_SIDE') return '50%底仓 · 机动仓确认';
  if (candidate.base_position_ratio >= 0.5) return '50%底仓 · 50%机动';
  return `${percent(candidate.base_position_ratio)}目标仓位`;
}

function SummaryCard({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="rounded-2xl border bg-card p-4 shadow-sm">
      <p className="text-xs font-medium tracking-wide text-muted-foreground">{label}</p>
      <p className="mt-2 text-2xl font-semibold">{value}</p>
      <p className="mt-1 text-xs text-muted-foreground">{note}</p>
    </div>
  );
}

type CandidateGroupProps = {
  candidates: TripleVolumeCandidate[];
  emptyMessage: string;
  id: string;
  isLoading: boolean;
  title: string;
  description: string;
  tone: 'limit-up' | 'regular';
  totalCount: number;
};

function CandidateGroup({
  candidates,
  emptyMessage,
  id,
  isLoading,
  title,
  description,
  tone,
  totalCount,
}: CandidateGroupProps) {
  const isLimitUp = tone === 'limit-up';
  const Icon = isLimitUp ? Flame : Rows3;
  const visibleCount = candidates.length;
  const countLabel = visibleCount === totalCount
    ? `${totalCount} 只`
    : `${visibleCount} / ${totalCount} 只`;

  return (
    <section
      aria-labelledby={`${id}-title`}
      className={cn(
        'overflow-hidden rounded-2xl border bg-card shadow-sm',
        isLimitUp && 'border-rose-500/25 shadow-[0_16px_48px_-36px_rgba(244,63,94,0.7)]',
      )}
    >
      <div
        className={cn(
          'flex flex-wrap items-center justify-between gap-4 border-b px-5 py-4',
          isLimitUp
            ? 'border-rose-500/15 bg-gradient-to-r from-rose-500/[0.09] via-rose-500/[0.025] to-transparent'
            : 'bg-muted/20',
        )}
      >
        <div className="flex items-start gap-3">
          <div
            className={cn(
              'mt-0.5 grid h-9 w-9 shrink-0 place-items-center rounded-xl border',
              isLimitUp
                ? 'border-rose-500/20 bg-rose-500/10 text-rose-500'
                : 'border-border bg-background text-muted-foreground',
            )}
          >
            <Icon className="h-4 w-4" />
          </div>
          <div>
            <h3 id={`${id}-title`} className="font-semibold tracking-tight">{title}</h3>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">{description}</p>
          </div>
        </div>
        <span
          aria-label={`${title}数量`}
          className={cn(
            'rounded-full border px-3 py-1 font-mono text-xs font-semibold tabular-nums',
            isLimitUp
              ? 'border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-300'
              : 'border-border bg-background text-muted-foreground',
          )}
        >
          {isLoading ? '—' : countLabel}
        </span>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full min-w-[1260px] text-sm">
          <thead className="bg-muted/40 text-left text-xs text-muted-foreground">
            <tr><th className="px-4 py-3">股票</th><th>行业</th><th>放量日</th><th>双量比</th><th>横盘指标</th><th>防守价</th><th>最新价</th><th>距防守价</th><th>信号后涨跌</th><th>阶段</th><th>仓位计划</th></tr>
          </thead>
          <tbody>
            {candidates.map((item) => (
              <tr key={`${item.stock_code}-${item.signal_date}`} className="border-t transition-colors hover:bg-muted/30">
                <td className="px-4 py-3"><div className="font-medium">{item.stock_name}</div><div className="text-xs text-muted-foreground">{item.stock_code}</div></td>
                <td>{item.industry ?? '未分类'}</td>
                <td><div className="font-mono">{item.signal_date}</div><div className="text-xs text-muted-foreground">T+{item.trading_day_age}</div></td>
                <td>
                  <div className="whitespace-nowrap font-mono font-semibold text-violet-600">昨量 {decimal(item.volume_ratio)}×</div>
                  <div className="mt-0.5 whitespace-nowrap font-mono text-xs text-muted-foreground">5均 {decimal(item.five_day_average_volume_ratio)}×</div>
                </td>
                <td>
                  <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 whitespace-nowrap font-mono text-[11px] leading-5 text-muted-foreground">
                    <span title="信号日前20日价格区间振幅">振幅 {percent(item.consolidation_range_ratio)}</span>
                    <span title="信号日前20日标准化斜率">斜率 {signedPercent(item.consolidation_slope_per_day)}</span>
                    <span title="ATR14占收盘价比例">ATR {precisePercent(item.consolidation_atr_ratio)}</span>
                    <span title="5日均量与20日均量之比">量缩 {decimal(item.consolidation_volume_ratio_5_to_20)}×</span>
                  </div>
                </td>
                <td className="font-mono">{decimal(item.signal_low)}</td>
                <td className="font-mono">{decimal(item.latest_close)}</td>
                <td className="font-mono text-emerald-600">{percent(item.support_distance)}</td>
                <td className={`font-mono ${item.signal_return >= 0 ? 'text-emerald-600' : 'text-rose-600'}`}>{percent(item.signal_return)}</td>
                <td><span className={`rounded-full px-2.5 py-1 text-xs font-medium ${phaseStyles[item.phase]}`}>{phaseLabels[item.phase]}</span></td>
                <td className="text-xs">{plannedPosition(item)}</td>
              </tr>
            ))}
            {!isLoading && candidates.length === 0 && (
              <tr><td colSpan={11} className="p-12 text-center text-muted-foreground">{emptyMessage}</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export default function TripleVolumeSelectionPage() {
  useTranslation();
  const [phaseFilter, setPhaseFilter] = useState<PhaseFilter>('ALL');
  const query = useQuery({
    queryKey: queryKeys.tripleVolume.candidates(),
    queryFn: getTripleVolumeCandidates,
  });
  const candidates = query.data?.candidates ?? [];
  const filtered = candidates.filter(
    (item) => phaseFilter === 'ALL' || item.phase === phaseFilter,
  );
  const limitUpCandidates = candidates.filter((item) => item.signal_limit_up);
  const regularCandidates = candidates.filter((item) => !item.signal_limit_up);
  const filteredLimitUp = filtered.filter((item) => item.signal_limit_up);
  const filteredRegular = filtered.filter((item) => !item.signal_limit_up);
  const entryWindowCount = candidates.filter(
    (item) => item.phase === 'ENTRY_T2' || item.phase === 'ENTRY_T3',
  ).length;
  const rightSideCount = candidates.filter((item) => item.phase === 'RIGHT_SIDE').length;

  return (
    <div className="min-h-full bg-background px-4 py-5 text-foreground sm:px-6 lg:px-8">
      <div className="mx-auto max-w-[1500px] space-y-5">
        <StockSelectionStrategyNav />

        <section className="overflow-hidden rounded-[28px] bg-slate-950 text-white shadow-[0_24px_80px_-34px_rgba(15,23,42,0.8)]">
          <div className="relative px-6 py-7 sm:px-8">
            <div className="absolute right-4 top-0 h-44 w-44 rounded-full bg-violet-500/20 blur-3xl" />
            <div className="relative flex flex-wrap items-start justify-between gap-5">
              <div>
                <p className="text-xs font-bold tracking-[0.24em] text-violet-300">三倍量承接 · 最近7个交易日</p>
                <h1 className="mt-2 text-3xl font-semibold tracking-tight">三倍量策略</h1>
                <p className="mt-3 max-w-2xl text-sm leading-6 text-slate-300">
                  放量日成交量须同时达到前一交易日成交量的三倍和前5个交易日平均量的三倍，收盘价高于昨收，并站上 MA5、MA10、MA20；放量日最低价是防守位，跌破后不再出现在有效候选中。
                  股票范围仅限沪深主板，已排除创业板、科创板和北交所。
                  T+1若收盘价低于开盘价且成交量超过放量日，视为承接失败并移出观察池。
                </p>
                <p className="mt-2 max-w-3xl text-xs leading-5 text-slate-400">
                  横盘过滤取信号日前20个交易日（不含T日）：价格振幅低于12%、标准化斜率绝对值低于0.15%/日、ATR14占收盘价低于3%，且5日均量低于20日均量。
                </p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/5 px-5 py-4 text-right backdrop-blur">
                <p className="text-xs text-slate-400">最新数据日</p>
                <p className="mt-1 font-mono text-lg font-semibold">{query.data?.as_of_date ?? '加载中'}</p>
                <p className="mt-1 text-xs text-slate-400">窗口起点 {query.data?.window_start ?? '—'}</p>
              </div>
            </div>
          </div>
        </section>

        {query.isError && (
          <section className="rounded-2xl border border-rose-200 bg-rose-50 p-5 text-sm text-rose-700 dark:border-rose-900 dark:bg-rose-950/30 dark:text-rose-300">
            三倍量候选加载失败，请确认后端服务与 A 股历史数据库可用。
          </section>
        )}

        <section className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <SummaryCard label="有效候选" value={query.isLoading ? '—' : `${candidates.length} 只`} note={`涨停 ${limitUpCandidates.length} · 非涨停 ${regularCandidates.length}`} />
          <SummaryCard label="分批窗口" value={`${entryWindowCount} 只`} note="处于 T+2 或 T+3" />
          <SummaryCard label="右侧确认" value={`${rightSideCount} 只`} note="最新日突破前高且量能增加" />
          <SummaryCard label="防守规则" value="放量日最低价" note="严格跌破即移出有效列表" />
        </section>

        <section className="rounded-2xl border bg-card p-5 shadow-sm">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div>
              <div className="flex items-center gap-2"><Activity className="h-5 w-5 text-violet-500" /><h2 className="font-semibold">最近7个交易日有效候选</h2></div>
              <p className="mt-1 text-xs text-muted-foreground">按放量日是否收盘涨停分区；阶段筛选同时作用于两个区域，不展示离线回测结果。</p>
            </div>
            <div className="flex flex-wrap gap-2">
              {(['ALL', 'SIGNAL', 'OBSERVING', 'ENTRY_T2', 'ENTRY_T3', 'CONSOLIDATING', 'RIGHT_SIDE'] as PhaseFilter[]).map((phase) => (
                <button
                  key={phase}
                  type="button"
                  onClick={() => setPhaseFilter(phase)}
                  className={`rounded-full px-3 py-1.5 text-xs font-medium transition-colors ${phaseFilter === phase ? 'bg-foreground text-background' : 'bg-muted text-muted-foreground hover:text-foreground'}`}
                >
                  {phase === 'ALL' ? '全部' : phaseLabels[phase]}
                </button>
              ))}
            </div>
          </div>
        </section>

        <div className="space-y-4">
          <CandidateGroup
            id="limit-up-candidates"
            title="放量日涨停"
            description="放量日收盘封住涨停价；阶段与仓位计划仍按统一候选规则计算。"
            candidates={filteredLimitUp}
            totalCount={limitUpCandidates.length}
            tone="limit-up"
            isLoading={query.isLoading}
            emptyMessage="当前阶段没有放量日涨停候选"
          />
          <CandidateGroup
            id="regular-candidates"
            title="放量日非涨停"
            description="放量日未以涨停价收盘；与涨停组使用相同的阶段筛选与防守规则。"
            candidates={filteredRegular}
            totalCount={regularCandidates.length}
            tone="regular"
            isLoading={query.isLoading}
            emptyMessage="当前阶段没有放量日非涨停候选"
          />
        </div>

        <section className="grid gap-4 md:grid-cols-3">
          <div className="rounded-2xl border bg-card p-5"><CalendarDays className="h-5 w-5 text-violet-500" /><p className="mt-3 font-medium">T+2 / T+3 分批</p><p className="mt-1 text-xs leading-5 text-muted-foreground">分别建立目标仓位的25%，先形成50%底仓。</p></div>
          <div className="rounded-2xl border bg-card p-5"><Layers3 className="h-5 w-5 text-blue-500" /><p className="mt-3 font-medium">保留机动仓</p><p className="mt-1 text-xs leading-5 text-muted-foreground">剩余50%等待持续震荡或右侧确认，具体加仓参数仍由离线研究验证。</p></div>
          <div className="rounded-2xl border bg-card p-5"><ShieldCheck className="h-5 w-5 text-emerald-500" /><p className="mt-3 font-medium">低点防守</p><p className="mt-1 text-xs leading-5 text-muted-foreground">信号出现后任何有效交易日跌破放量日最低价，候选失效。</p></div>
        </section>
      </div>
    </div>
  );
}
