import { useInfiniteQuery } from '@tanstack/react-query';
import { ChevronDown, LoaderCircle } from 'lucide-react';
import { useState } from 'react';
import { queryKeys } from '@/lib/queryKeys';
import {
  getEventOutcomeHistory,
  type EventOutcomeHistoryRow,
  type ResearchSettlement,
} from './utils/api';

const HORIZONS = [3, 5, 10, 20] as const;
const PAGE_SIZE = 50;

type ResearchSettlementHistoryProps = {
  asOfDate: string | null;
  settlements: ResearchSettlement[];
};

export default function ResearchSettlementHistory(props: ResearchSettlementHistoryProps) {
  const [expandedHorizon, setExpandedHorizon] = useState<number | null>(null);
  const requestedHorizon = expandedHorizon ?? HORIZONS[0];
  const historyQuery = useInfiniteQuery({
    queryKey: queryKeys.stockSelection.eventOutcomes(requestedHorizon),
    queryFn: ({ pageParam }) => getEventOutcomeHistory(requestedHorizon, PAGE_SIZE, pageParam),
    enabled: expandedHorizon !== null,
    initialPageParam: 0,
    getNextPageParam: (lastPage) => {
      const nextOffset = lastPage.分页.offset + lastPage.数量;
      return nextOffset < lastPage.总数 ? nextOffset : undefined;
    },
  });
  const history = historyQuery.data?.pages.flatMap((page) => page.历史) ?? [];

  return <>
    <SettlementCards
      {...props}
      expandedHorizon={expandedHorizon}
      onToggle={(days) => setExpandedHorizon(days === expandedHorizon ? null : days)}
    />
    {expandedHorizon !== null && <HistoryPanel
      horizon={expandedHorizon}
      history={history}
      total={historyQuery.data?.pages[0]?.总数 ?? 0}
      isPending={historyQuery.isPending}
      isError={historyQuery.isError}
      hasNextPage={historyQuery.hasNextPage}
      isFetchingNextPage={historyQuery.isFetchingNextPage}
      onLoadMore={() => historyQuery.fetchNextPage()}
    />}
  </>;
}

type SettlementCardsProps = ResearchSettlementHistoryProps & {
  expandedHorizon: number | null;
  onToggle: (days: number) => void;
};

function SettlementCards({ asOfDate, settlements, expandedHorizon, onToggle }: SettlementCardsProps) {
  return <div className="mt-4 grid gap-3 md:grid-cols-4">
    {HORIZONS.map((days) => {
      const item = settlements.find((row) => row.horizon_days === days);
      const isExpanded = expandedHorizon === days;
      return <button
        key={days}
        type="button"
        aria-expanded={isExpanded}
        aria-controls={`settlement-history-${days}`}
        onClick={() => onToggle(days)}
        className={`group rounded-xl border p-3 text-left transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/70 ${isExpanded ? 'border-emerald-500/50 bg-emerald-50/70 shadow-sm dark:bg-emerald-950/20' : 'border-transparent bg-muted/55 hover:border-emerald-500/30 hover:bg-muted/80'}`}
      >
        <div className="flex items-start justify-between gap-3">
          <div><div className="text-xs text-muted-foreground">{days} 日观察期 · 统计截至 {asOfDate ?? '—'}</div><div className="mt-1 text-sm font-medium">已结算 {item?.completed_count ?? 0}</div></div>
          <ChevronDown className={`mt-1 h-4 w-4 shrink-0 text-muted-foreground transition-transform ${isExpanded ? 'rotate-180 text-emerald-700' : 'group-hover:text-foreground'}`} />
        </div>
        <div className="mt-1 text-xs text-muted-foreground">未到期 {item?.pending_count ?? 0} · 不可结算 {item?.skipped_count ?? 0}</div>
        <div
          className="mt-1 text-xs text-muted-foreground"
          title="同一股票在本观察期持仓未结束前再次出现突破，不重复入场。"
        >
          重复信号已忽略 {item?.suppressed_count ?? 0}
        </div>
        <div className="mt-3 text-[11px] font-medium text-emerald-700">{isExpanded ? '收起历史记录' : '展开历史记录'}</div>
      </button>;
    })}
  </div>;
}

type HistoryPanelProps = {
  horizon: number;
  history: EventOutcomeHistoryRow[];
  total: number;
  isPending: boolean;
  isError: boolean;
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  onLoadMore: () => void;
};

function HistoryPanel(props: HistoryPanelProps) {
  const { horizon, history, total, isPending, isError } = props;
  return <div id={`settlement-history-${horizon}`} className="mt-3 overflow-hidden rounded-xl border bg-background/75">
    <div className="flex flex-wrap items-start justify-between gap-3 border-b bg-muted/25 px-4 py-3">
      <div><div className="text-sm font-semibold">D{horizon} 历史持仓记录</div><div className="mt-1 text-xs text-muted-foreground">突破日收盘进入；仅D1检查2%止损；未触发则持有至对应观察期；累计收益已扣交易成本。</div></div>
      <div className="text-right text-xs text-muted-foreground"><div>共 {total.toLocaleString()} 条</div><div className="mt-1">按累计净收益率从高到低</div></div>
    </div>
    {isPending && <LoadingState />}
    {isError && <div className="p-8 text-center text-sm text-rose-700">历史记录加载失败，请稍后重试。</div>}
    {!isPending && !isError && history.length === 0 && <div className="p-10 text-center text-sm text-muted-foreground">D{horizon} 暂无已结算持仓记录。</div>}
    {history.length > 0 && <HistoryTable history={history} />}
    {props.hasNextPage && <div className="border-t p-3 text-center"><button type="button" disabled={props.isFetchingNextPage} onClick={props.onLoadMore} className="rounded-lg border bg-background px-4 py-2 text-xs font-medium transition-colors hover:bg-muted disabled:cursor-wait disabled:opacity-60">{props.isFetchingNextPage ? '正在加载…' : `加载更多（已显示 ${history.length}/${total}）`}</button></div>}
  </div>;
}

function LoadingState() {
  return <div className="flex items-center justify-center gap-2 p-10 text-sm text-muted-foreground"><LoaderCircle className="h-4 w-4 animate-spin" /> 正在加载历史记录</div>;
}

function HistoryTable({ history }: { history: EventOutcomeHistoryRow[] }) {
  return <div className="max-h-[560px] overflow-auto"><table className="w-full min-w-[1120px] text-sm">
    <thead className="sticky top-0 z-10 bg-muted text-left text-xs text-muted-foreground"><tr><th className="px-4 py-3">排名</th><th>股票</th><th>信号</th><th>持有区间</th><th>入场 / 结算价</th><th>累计净收益率</th><th>沪深300</th><th>超额收益</th><th>区间波动</th></tr></thead>
    <tbody className="divide-y">{history.map((row, index) => <OutcomeRow key={`${row.stock_code}-${row.signal_date}`} row={row} rank={index + 1} />)}</tbody>
  </table></div>;
}

function OutcomeRow({ row, rank }: { row: EventOutcomeHistoryRow; rank: number }) {
  return <tr className="transition-colors hover:bg-muted/20">
    <td className="px-4 py-3 font-mono text-xs text-muted-foreground">#{rank}</td>
    <td><div className="font-medium">{row.stock_name}</div><div className="text-xs text-muted-foreground">{row.stock_code} · {row.industry ?? '行业未分类'}</div></td>
    <td><div>{signalLabel(row.signal_status)}</div><div className="mt-1 text-xs text-muted-foreground">{row.signal_date} · {riskLabel(row.risk_level)}</div></td>
    <td><div className="font-mono text-xs">{row.entry_date}</div><div className="mt-1 font-mono text-xs text-muted-foreground">至 {row.exit_date}</div>{exitReasonLabel(row) && <div className="mt-1 text-xs font-medium text-rose-700">{exitReasonLabel(row)}</div>}</td>
    <td className="font-mono text-xs"><div>{price(row.entry_price)}</div><div className="mt-1 text-muted-foreground">→ {price(row.exit_price)}</div>{entryFillModeLabel(row) && <div className="mt-1 font-sans text-xs font-medium text-amber-700">{entryFillModeLabel(row)}</div>}</td>
    <td className={`font-mono font-semibold ${returnColor(row.stock_return)}`}>{percentage(row.stock_return)}</td>
    <td className={`font-mono ${returnColor(row.benchmark_return)}`}>{percentage(row.benchmark_return)}</td>
    <td className={`font-mono ${returnColor(row.excess_return)}`}>{percentage(row.excess_return)}</td>
    <td className="font-mono text-xs"><div className="text-emerald-700">MFE {percentage(row.mfe)}</div><div className="mt-1 text-rose-700">MAE {percentage(row.mae)}</div></td>
  </tr>;
}

function percentage(value: string): string {
  return `${(Number(value) * 100).toFixed(2)}%`;
}

function price(value: string): string {
  return Number(value).toFixed(2);
}

function returnColor(value: string): string {
  const numeric = Number(value);
  if (numeric > 0) return 'text-emerald-700';
  if (numeric < 0) return 'text-rose-700';
  return 'text-foreground';
}

function signalLabel(value: string): string {
  return { BREAKOUT: '放量突破', WAIT: '等待确认', NONE: '未分类' }[value] ?? value;
}

function riskLabel(value: string): string {
  return { NORMAL: '正常风险', ELEVATED: '风险注意', HIGH: '高风险' }[value] ?? value;
}

function exitReasonLabel(row: EventOutcomeHistoryRow): string | null {
  const reason = (row as EventOutcomeHistoryRow & { exit_reason?: string | null }).exit_reason;
  if (reason === 'd1_gap_stop') return 'D1跳空止损';
  if (reason === 'd1_touch_stop') return 'D1触及止损';
  return null;
}

function entryFillModeLabel(row: EventOutcomeHistoryRow): string | null {
  const fillMode = (row as EventOutcomeHistoryRow & { entry_fill_mode?: string | null }).entry_fill_mode;
  return fillMode === 'limit_up_close_simulation' ? '涨停价模拟入场' : null;
}
