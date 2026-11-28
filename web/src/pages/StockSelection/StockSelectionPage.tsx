import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Activity, ChevronRight, Database, TrendingUp } from 'lucide-react';
import { Fragment, useState } from 'react';
import StockSelectionStrategyNav from '@/components/StockSelectionStrategyNav';
import { queryKeys } from '@/lib/queryKeys';
import ResearchSettlementHistory from './ResearchSettlementHistory';
import {
  getDailyReviews,
  getDailyPerformance,
  getCounterfactualAssessments,
  getEntryParameterAssessments,
  getLatestFactorStudy,
  getResearchStatus,
  getSimulatedEntries,
  getSimulatedEntrySummary,
  getShortPositionResults,
  getStockSelection,
  getStockSelectionSnapshots,
  getStockSelectionWatchPool,
  markStockSelectionWatchEntry,
} from './utils/api';
import { groupSimulatedEntries } from './utils/simulatedEntries';

const RESEARCH_HORIZONS = [3, 5, 10, 20] as const;

const factorLabels: Record<string, string> = {
  rs60_percentile: '60日相对强弱分位',
  atr_ratio: '14日波动率占收盘价比例',
  max_drawdown60: '60日最大回撤',
  extreme_momentum: '近30日最大10日涨幅',
  signal_status: '趋势形态',
  total_score_decile: '总分分层',
};

const bucketLabels: Record<string, string> = {
  BREAKOUT: '放量突破',
  WAIT: '等待确认',
};

const parameterLabels: Record<string, string> = {
  rs60_min: '60 日相对强弱下限',
  atr_max: '波动率上限',
  drawdown60_max: '60 日回撤上限',
  breakout_volume_min: '突破量比下限',
  pullback_volume_max: '回踩量比上限',
  total_score_min: '总分下限',
};

const counterfactualVariantLabels: Record<string, string> = {
  v1_1_baseline: 'V1.1 正式基线', rs60_70: 'RS60 ≥ 70%', rs60_85: 'RS60 ≥ 85%', rs60_90: 'RS60 ≥ 90%',
  drawdown60_15: '60日回撤 < 15%', drawdown60_25: '60日回撤 < 25%', atr_5: 'ATR < 5%', atr_6: 'ATR < 6%', atr_10: 'ATR < 10%',
  breakout_volume_125: '突破量比 ≥ 1.25', breakout_volume_175: '突破量比 ≥ 1.75', breakout_volume_200: '突破量比 ≥ 2.00',
};

const shortPositionFactorLabels: Record<string, string> = {
  near_high5: '距 5 日高点',
  near_high10: '距 10 日高点',
  near_high20: '距 20 日高点',
  distance_ma20: '距 MA20',
  ma20_slope5: 'MA20 五日斜率',
};

const entryParameterLabels: Record<string, string> = {
  candidate_next_open: '候选确认后次日开盘',
  breakout_next_open: '突破确认后次日开盘',
  candidate_same_close_proxy: '候选当日 14:57 尾盘代理',
  breakout_same_close_proxy: '突破当日 14:57 尾盘代理',
};

function percentage(value: string | null): string {
  return value === null ? '—' : `${(Number(value) * 100).toFixed(2)}%`;
}

function decimal(value: string | null): string {
  return value === null ? '—' : Number(value).toFixed(3);
}

const simulatedRuleLabels: Record<string, string> = {
  candidate_next_open: '候选次日开盘',
  breakout_next_open: '突破次日开盘',
  breakout_same_close: '放量突破',
};

const simulatedStatusLabels: Record<string, string> = {
  triggered: '等待开盘',
  entered: '已模拟入场',
  skipped: '不可成交',
  untriggered: '尚未触发',
};

const currentReturnUnavailableLabels: Record<string, string> = {
  benchmark_close_not_available: '沪深300当日收盘数据缺失',
  entry_price_not_available: '模拟入场价缺失',
  stock_close_not_available: '股票当日收盘数据缺失',
};

export default function StockSelectionPage() {
  const queryClient = useQueryClient();
  const [signal, setSignal] = useState('ALL');
  const [selectedTradeDate, setSelectedTradeDate] = useState<string>();
  const [horizon, setHorizon] = useState(20);
  const [researchMode, setResearchMode] = useState<'score' | 'signal'>('score');
  const [expandedTradeId, setExpandedTradeId] = useState<string>();
  const researchStudyKey = researchMode === 'score'
    ? 'trend_strength_score_observational'
    : 'trend_strength_signal_observational';
  const query = useQuery({
    queryKey: queryKeys.stockSelection.results(selectedTradeDate),
    queryFn: () => getStockSelection(selectedTradeDate),
  });
  const snapshots = useQuery({
    queryKey: queryKeys.stockSelection.snapshots(),
    queryFn: getStockSelectionSnapshots,
  });
  const watchPool = useQuery({
    queryKey: queryKeys.stockSelection.watch(),
    queryFn: getStockSelectionWatchPool,
  });
  const markEntry = useMutation({
    mutationFn: markStockSelectionWatchEntry,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.stockSelection.watch() }),
  });
  const factorStudy = useQuery({
    queryKey: queryKeys.stockSelection.research(researchStudyKey),
    queryFn: () => getLatestFactorStudy(researchStudyKey),
  });
  const researchStatus = useQuery({
    queryKey: queryKeys.stockSelection.research('status'),
    queryFn: getResearchStatus,
  });
  const dailyReviews = useQuery({
    queryKey: queryKeys.stockSelection.dailyReviews(),
    queryFn: getDailyReviews,
  });
  const dailyPerformance = useQuery({
    queryKey: queryKeys.stockSelection.dailyPerformance(),
    queryFn: getDailyPerformance,
  });
  const simulatedEntries = useQuery({
    queryKey: queryKeys.stockSelection.simulatedEntries(20),
    queryFn: () => getSimulatedEntries(20),
  });
  const simulatedSummary = useQuery({
    queryKey: queryKeys.stockSelection.simulatedSummary(horizon),
    queryFn: () => getSimulatedEntrySummary(horizon),
  });
  const counterfactualAssessments = useQuery({
    queryKey: queryKeys.stockSelection.counterfactualAssessment(horizon),
    queryFn: () => getCounterfactualAssessments(horizon),
  });
  const shortPositionResults = useQuery({
    queryKey: queryKeys.stockSelection.shortPosition(horizon),
    queryFn: () => getShortPositionResults(horizon),
  });
  const entryParameterAssessments = useQuery({
    queryKey: queryKeys.stockSelection.entryParameterAssessment(horizon),
    queryFn: () => getEntryParameterAssessments(horizon),
  });
  const rows = (query.data?.results ?? []).filter((item) => signal === 'ALL' || item.signal_status === signal);
  const simulatedTradeRows = groupSimulatedEntries(simulatedEntries.data ?? []);
  const performance = dailyPerformance.data;
  const researchRows = (factorStudy.data?.results ?? []).filter(
    (item) => item.horizon_days === horizon && item.bucket_label !== 'PULLBACK',
  );
  const breakoutEntryParameterRows = (entryParameterAssessments.data ?? []).filter(
    (item) => ['breakout_next_open', 'breakout_same_close_proxy'].includes(item.entry_variant_key),
  );
  const run = query.data?.run;
  const settlementRows = researchStatus.data?.正式信号.结算进度 ?? [];
  const bestParameter = researchStatus.data?.参数平台.候选阈值.find(
    (item) => !['ma60_slope_min', 'near60_min', 'pullback_volume_max'].includes(item.factor_key),
  );
  const counterfactualRows = (counterfactualAssessments.data ?? []).filter(
    (item) => !['ma60_slope_', 'ma120_slope_', 'near60_', 'near120_'].some(
      (prefix) => item.variant_key.startsWith(prefix),
    ),
  );
  const overviewCards = [
    { label: '全市场', value: run?.universe_count, icon: Database },
    { label: '基础过滤', value: run?.eligible_count, icon: Activity },
    { label: '趋势池', value: run?.candidate_count, icon: TrendingUp },
  ];
  const signalLabels: Record<string, string> = { ALL: '全部', BREAKOUT: '突破', WAIT: '等待' };
  const riskLabels: Record<string, string> = { NORMAL: '正常', ELEVATED: '注意', HIGH: '高风险' };
  const riskFlagLabels: Record<string, string> = {
    HIGH_VOLATILITY: '高波动（ATR14/收盘价不低于 6%）',
    NEAR_DRAWDOWN_LIMIT: '接近回撤上限（60 日最大回撤不低于 18%）',
    RECENT_EXTREME_MOMENTUM: '近期极端动量（近 30 日最大 10 日涨幅不低于 60%）',
  };
  const watchStateLabels: Record<string, string> = { WAIT: '等待突破', BREAKOUT: '已突破' };
  const markEntryForWatch = (watchId: string, stockName: string) => {
    if (window.confirm(`确认将“${stockName}”标记为已人工交易并结束观察吗？`)) {
      markEntry.mutate(watchId);
    }
  };
  return <div className="mx-auto max-w-7xl space-y-6 p-6 text-foreground">
    <StockSelectionStrategyNav />
    <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950 dark:border-amber-700 dark:bg-amber-950/30 dark:text-amber-100">
      <span className="font-semibold">人工风险检查：</span>当前未执行 ST／*ST 自动过滤，请在使用候选名单前人工排除风险警示股票。
    </div>
    <section className="overflow-hidden rounded-2xl border bg-[linear-gradient(115deg,hsl(var(--card))_0%,hsl(var(--muted))_100%)] p-7 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-4"><div><p className="mb-2 text-xs font-bold tracking-[0.24em] text-emerald-600">趋势强度策略 · V1.13 · 参数待校准</p><h1 className="text-3xl font-semibold tracking-tight">强趋势策略</h1><p className="mt-2 text-sm text-muted-foreground">趋势候选与形态标签仅用于研究，不构成买卖建议。</p></div><div className="rounded-xl border bg-background/70 px-4 py-3 text-right text-sm"><div className="font-medium">数据日 {run?.trade_date ?? '加载中'}</div><div className="mt-1 text-muted-foreground">{run?.candidate_count ?? 0} 只趋势候选</div></div></div>
      <div className="mt-6 grid gap-3 sm:grid-cols-3">{overviewCards.map(({ label, value, icon: Icon }) => <div key={label} className="flex items-center gap-3 rounded-xl bg-background/75 p-4"><Icon className="h-5 w-5 text-emerald-600" /><div><div className="text-xs text-muted-foreground">{label}</div><div className="text-xl font-semibold">{value ?? '—'}</div></div></div>)}</div>
    </section>
    <section className="rounded-2xl border bg-card p-5">
      <div className="flex flex-wrap items-end justify-between gap-4"><div><h2 className="font-semibold">研究结算与参数复验</h2><p className="mt-1 text-xs text-muted-foreground">正式信号会在后续交易日满足观察期后自动结算；阶段 B 结果仅用于人工复核，不会自动变更策略。</p></div><div className="text-xs text-muted-foreground">最新信号日：{researchStatus.data?.正式信号.信号日 ?? '—'}</div></div>
      <ResearchSettlementHistory
        asOfDate={researchStatus.data?.正式信号.信号日 ?? null}
        settlements={settlementRows}
      />
      <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50/60 p-3 text-sm text-amber-950"><span className="font-medium">最新参数复验：</span>{bestParameter ? `${parameterLabels[bestParameter.factor_key] ?? bestParameter.factor_key} ${Number(bestParameter.threshold).toFixed(2)}，${bestParameter.positive_test_windows}/${bestParameter.test_window_count} 个未见窗口为正，平均超额 ${percentage(bestParameter.average_excess_return)}。` : '尚无阶段 B 参数平台结果。'} <span className="text-xs">{researchStatus.data?.参数平台.升级门槛}</span></div>
    </section>
    <details className="group overflow-hidden rounded-2xl border bg-card">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-4 p-4 [&::-webkit-details-marker]:hidden">
        <div><h2 className="font-semibold">研究与参数验证</h2><p className="mt-1 text-xs text-muted-foreground">全市场参数、短周期位置与买点参数默认收起，按需展开查看。</p></div>
        <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
      </summary>
      <div className="space-y-4 border-t bg-muted/15 p-4">
    <section className="overflow-hidden rounded-2xl border bg-card"><div className="flex flex-wrap items-end justify-between gap-3 border-b p-4"><div><h2 className="font-semibold">全市场参数验证</h2><p className="mt-1 text-xs text-muted-foreground">基于 {counterfactualAssessments.data?.[0]?.observation_start ?? '—'} 至 {counterfactualAssessments.data?.[0]?.observation_end ?? '—'} 的时点化全市场回放；达到门槛只进入人工复核，不会自动改参数。</p></div><div className="text-xs text-muted-foreground">{horizon} 日观察期 · 五个未见窗口</div></div><div className="overflow-x-auto"><table className="w-full min-w-[1040px] text-sm"><thead className="bg-muted/50 text-left text-xs text-muted-foreground"><tr><th className="p-4">研究参数</th><th>结论</th><th>正向窗口</th><th>有效样本</th><th>超额收益变化</th><th>胜率变化</th><th>MAE 变化</th><th>中文依据</th></tr></thead><tbody>{counterfactualRows.map((item) => <tr key={item.variant_key} className="border-t"><td className="p-4 font-medium">{counterfactualVariantLabels[item.variant_key] ?? item.variant_key}</td><td><span className={`rounded-full px-2 py-1 text-xs font-medium ${item.assessment_status === '建议人工复核' ? 'bg-emerald-100 text-emerald-700' : item.assessment_status === '未通过' ? 'bg-rose-100 text-rose-700' : item.assessment_status === '正式参数' ? 'bg-sky-100 text-sky-700' : 'bg-amber-100 text-amber-800'}`}>{item.assessment_status}</span></td><td>{item.positive_window_count} / {item.test_window_count}</td><td>{item.candidate_completed_count.toLocaleString()}</td><td className={Number(item.average_excess_return_delta) > 0 ? 'text-emerald-700' : Number(item.average_excess_return_delta) < 0 ? 'text-rose-700' : ''}>{percentage(item.average_excess_return_delta)}</td><td className={Number(item.net_win_rate_delta) > 0 ? 'text-emerald-700' : Number(item.net_win_rate_delta) < 0 ? 'text-rose-700' : ''}>{percentage(item.net_win_rate_delta)}</td><td className={Number(item.average_mae_delta) > 0 ? 'text-emerald-700' : Number(item.average_mae_delta) < 0 ? 'text-rose-700' : ''}>{percentage(item.average_mae_delta)}</td><td className="max-w-md text-xs text-muted-foreground">{item.assessment_reason}</td></tr>)}{!counterfactualAssessments.isLoading && counterfactualRows.length === 0 && <tr><td colSpan={8} className="p-10 text-center text-muted-foreground">全市场参数验证尚未完成</td></tr>}</tbody></table></div></section>
    <section className="overflow-hidden rounded-2xl border bg-card"><div className="flex flex-wrap items-end justify-between gap-3 border-b p-4"><div><h2 className="font-semibold">短周期位置与入场时点研究</h2><p className="mt-1 text-xs text-muted-foreground">比较入选当日距离近期高点、MA20 的位置和 MA20 斜率；仅用于识别更值得人工等待的入场位置，不会自动改变正式策略。</p></div><div className="flex items-center gap-3"><div className="flex rounded-lg bg-muted p-1">{RESEARCH_HORIZONS.map((days) => <button key={days} onClick={() => setHorizon(days)} className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${horizon === days ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'}`}>{days} 日</button>)}</div><div className="text-xs text-muted-foreground">五个窗口按样本数加权</div></div></div><div className="overflow-x-auto"><table className="w-full min-w-[900px] text-sm"><thead className="bg-muted/50 text-left text-xs text-muted-foreground"><tr><th className="p-4">位置维度</th><th>位置分组</th><th>已结算样本</th><th>平均净收益</th><th>净收益胜率</th><th>平均超额</th><th>平均最大不利波动</th></tr></thead><tbody>{(shortPositionResults.data ?? []).map((item) => <tr key={`${item.factor_key}-${item.bucket_label}`} className="border-t"><td className="p-4 font-medium">{shortPositionFactorLabels[item.factor_key] ?? item.factor_key}</td><td>{item.bucket_label}</td><td>{item.completed_count.toLocaleString()}</td><td className={Number(item.average_net_return) > 0 ? 'text-emerald-700' : Number(item.average_net_return) < 0 ? 'text-rose-700' : ''}>{percentage(item.average_net_return)}</td><td>{percentage(item.net_win_rate)}</td><td className={Number(item.average_excess_return) > 0 ? 'text-emerald-700' : Number(item.average_excess_return) < 0 ? 'text-rose-700' : ''}>{percentage(item.average_excess_return)}</td><td className="text-rose-700">{percentage(item.average_mae)}</td></tr>)}{!shortPositionResults.isLoading && (shortPositionResults.data ?? []).length === 0 && <tr><td colSpan={7} className="p-10 text-center text-muted-foreground">短周期位置研究尚未完成</td></tr>}</tbody></table></div></section>
    <section className="overflow-hidden rounded-2xl border bg-card"><div className="flex flex-wrap items-end justify-between gap-3 border-b p-4"><div><h2 className="font-semibold">突破买点参数评比</h2><p className="mt-1 text-xs text-muted-foreground">仅比较放量突破买点；使用相同成本、停牌/涨停过滤和退出周期。“14:57 尾盘代理”以当日收盘价近似成交，仅供研究对照。</p></div><div className="text-xs text-muted-foreground">{horizon} 日持有表现 · 五个未见窗口</div></div><div className="overflow-x-auto"><table className="w-full min-w-[1040px] text-sm"><thead className="bg-muted/50 text-left text-xs text-muted-foreground"><tr><th className="p-4">研究买点</th><th>结论</th><th>可研究 / 已触发 / 未触发</th><th>已结算</th><th>正向窗口</th><th>超额收益变化</th><th>胜率变化</th><th>MAE 变化</th><th>中文依据</th></tr></thead><tbody>{breakoutEntryParameterRows.map((item) => <tr key={item.entry_variant_key} className="border-t"><td className="p-4 font-medium">{entryParameterLabels[item.entry_variant_key] ?? item.entry_variant_key}</td><td><span className={`rounded-full px-2 py-1 text-xs font-medium ${item.assessment_status === '建议人工复核' ? 'bg-emerald-100 text-emerald-700' : item.assessment_status === '未通过' ? 'bg-rose-100 text-rose-700' : item.assessment_status === '观察基准' ? 'bg-sky-100 text-sky-700' : 'bg-amber-100 text-amber-800'}`}>{item.assessment_status}</span></td><td>{item.eligible_count.toLocaleString()} / {item.triggered_count.toLocaleString()} / {item.untriggered_count.toLocaleString()}</td><td>{item.candidate_completed_count.toLocaleString()}</td><td>{item.positive_window_count} / {item.test_window_count}</td><td className={Number(item.average_excess_return_delta) > 0 ? 'text-emerald-700' : Number(item.average_excess_return_delta) < 0 ? 'text-rose-700' : ''}>{percentage(item.average_excess_return_delta)}</td><td className={Number(item.net_win_rate_delta) > 0 ? 'text-emerald-700' : Number(item.net_win_rate_delta) < 0 ? 'text-rose-700' : ''}>{percentage(item.net_win_rate_delta)}</td><td className={Number(item.average_mae_delta) > 0 ? 'text-emerald-700' : Number(item.average_mae_delta) < 0 ? 'text-rose-700' : ''}>{percentage(item.average_mae_delta)}</td><td className="max-w-md text-xs text-muted-foreground">{item.assessment_reason}</td></tr>)}{!entryParameterAssessments.isLoading && breakoutEntryParameterRows.length === 0 && <tr><td colSpan={9} className="p-10 text-center text-muted-foreground">突破买点参数回放正在执行，完成后将在此展示结论。</td></tr>}</tbody></table></div></section>
      </div>
    </details>
    <section className="overflow-hidden rounded-2xl border bg-card">
      <div className="flex flex-wrap items-end justify-between gap-4 border-b p-4"><div><h2 className="font-semibold">每日复盘与模拟买点</h2><p className="mt-1 text-xs text-muted-foreground">同一股票在 20 个交易日内只保留一个模拟持仓；后续信号记录在持仓轨迹中，不重复进场、不加仓。</p></div><div className="text-xs text-muted-foreground">固定 20 个交易日 · 每日收盘更新</div></div>
      <div className="grid gap-px border-b bg-border sm:grid-cols-2 xl:grid-cols-4">
        <div className="bg-card p-4">
          <div className="text-xs text-muted-foreground">今日等权收益</div>
          <div className={`mt-2 text-2xl font-semibold ${Number(performance?.today_portfolio_return) > 0 ? 'text-emerald-700' : Number(performance?.today_portfolio_return) < 0 ? 'text-rose-700' : ''}`}>{percentage(performance?.today_portfolio_return ?? null)}</div>
          <div className="mt-1 text-xs text-muted-foreground">数据日 {performance?.valuation_date ?? '—'} · 有效 {performance?.available_position_count ?? 0}/{performance?.active_position_count ?? 0} 只</div>
        </div>
        <div className="bg-card p-4">
          <div className="text-xs text-muted-foreground">当前累计浮盈</div>
          <div className={`mt-2 text-2xl font-semibold ${Number(performance?.current_portfolio_net_return) > 0 ? 'text-emerald-700' : Number(performance?.current_portfolio_net_return) < 0 ? 'text-rose-700' : ''}`}>{percentage(performance?.current_portfolio_net_return ?? null)}</div>
          <div className="mt-1 text-xs text-muted-foreground">当前 20 日持仓按标的等权汇总</div>
        </div>
        <div className="bg-card p-4">
          <div className="text-xs text-muted-foreground">持仓盈亏分布</div>
          <div className="mt-2 text-2xl font-semibold"><span className="text-emerald-700">{performance?.positive_position_count ?? 0} 涨</span><span className="mx-2 text-muted-foreground">/</span><span className="text-rose-700">{performance?.negative_position_count ?? 0} 跌</span></div>
          <div className="mt-1 text-xs text-muted-foreground">持平 {performance?.flat_position_count ?? 0} 只</div>
        </div>
        <div className="bg-card p-4">
          <div className="text-xs text-muted-foreground">今日离场</div>
          <div className="mt-2 text-2xl font-semibold">{performance?.exited_position_count ?? 0} 只</div>
          <div className="mt-1 text-xs text-muted-foreground">{performance?.exited_average_net_return === null || performance?.exited_average_net_return === undefined ? '暂无 20 日到期离场' : `平均净收益 ${percentage(performance.exited_average_net_return)}`}</div>
        </div>
      </div>
      <div className="grid gap-px border-b bg-border sm:grid-cols-2 xl:grid-cols-4">{(dailyReviews.data ?? []).slice(0, 4).map((review) => <div key={review.trade_date} className="bg-card p-4"><div className="flex items-center justify-between text-xs text-muted-foreground"><span>{review.trade_date}</span><span>{review.status === 'completed' ? '已完成' : '处理中'}</span></div><div className="mt-2 text-lg font-semibold">{review.summary?.simulated_entry_count ?? 0} 条规则样本</div><div className="mt-1 text-xs text-muted-foreground">候选 {review.candidate_count} · 已入场 {review.summary?.entered_count ?? 0} · 不可成交 {review.summary?.skipped_entry_count ?? 0}</div></div>)}{!dailyReviews.isLoading && (dailyReviews.data ?? []).length === 0 && <div className="bg-card p-4 text-sm text-muted-foreground sm:col-span-2 xl:col-span-4">尚未生成每日复盘；首次完成收盘选股后会自动建立。</div>}</div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[920px] text-sm">
          <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
            <tr><th className="p-4">股票</th><th>进场时间</th><th>进场原因</th><th>状态</th><th>持有进度</th><th>净收益</th><th>相对沪深300</th></tr>
          </thead>
          <tbody>
            {simulatedTradeRows.slice(0, 30).map((entry) => {
              const netReturn = entry.net_return ?? entry.current_net_return;
              const excessReturn = entry.excess_return ?? entry.current_excess_return;
              const tradeId = entry.entry_id;
              const isExpanded = expandedTradeId === tradeId;
              const isLimitUpSimulated = entry.source_context.entry_fill_mode === 'limit_up_close_simulation';
              return <Fragment key={tradeId}>
                <tr className="border-t transition-colors hover:bg-muted/25">
                <td className="p-4"><button type="button" aria-expanded={isExpanded} onClick={() => setExpandedTradeId(isExpanded ? undefined : tradeId)} className="group flex items-start gap-2 text-left"><ChevronRight className={`mt-0.5 h-4 w-4 shrink-0 text-muted-foreground transition-transform ${isExpanded ? 'rotate-90' : ''}`} /><span><span className="font-medium group-hover:text-emerald-700">{entry.stock_name}</span><span className="block text-xs text-muted-foreground">{entry.stock_code}</span>{entry.risk_warning_statuses.length > 0 && <span className="mt-1 block text-xs text-amber-700">{entry.risk_warning_statuses.join('、')}</span>}</span></button></td>
                <td><div className="font-mono text-xs">{entry.entry_date ?? entry.planned_entry_date ?? '—'}</div>{entry.entry_price && <div className="mt-1 text-xs text-muted-foreground">收盘 {Number(entry.entry_price).toFixed(2)}</div>}</td>
                <td><div className="flex max-w-xs flex-wrap gap-1"><span className="rounded-full bg-muted px-2 py-1 text-xs">{simulatedRuleLabels[entry.entry_rule]}</span></div><div className="mt-1 text-xs text-muted-foreground">首次信号 {entry.trigger_date}</div></td>
                <td>
                  <div>{simulatedStatusLabels[entry.status]}</div>
                  {isLimitUpSimulated && <div className="mt-1 text-xs text-amber-700">涨停价模拟成交</div>}
                  {entry.unavailable_reason && <div className="mt-1 text-xs text-rose-700">{entry.unavailable_reason}</div>}
                  {entry.status === 'entered' && entry.current_return_status === 'unavailable' && <div className="mt-1 text-xs text-rose-700">{currentReturnUnavailableLabels[entry.current_return_unavailable_reason ?? ''] ?? entry.current_return_unavailable_reason}</div>}
                </td>
                <td>{entry.outcome_status === 'completed' ? <><div className="font-medium">20 / 20</div><div className="mt-1 text-xs text-muted-foreground">已于 {entry.outcome_exit_date} 结算</div></> : entry.current_return_status === 'available' ? <><div className="font-medium">{entry.holding_days ?? 0} / 20</div><div className="mt-1 text-xs text-muted-foreground">更新至 {entry.current_return_date}</div></> : <span className="text-muted-foreground">等待收盘数据</span>}</td>
                <td className={Number(netReturn) > 0 ? 'text-emerald-700' : Number(netReturn) < 0 ? 'text-rose-700' : ''}>{percentage(netReturn)}</td>
                <td className={Number(excessReturn) > 0 ? 'text-emerald-700' : Number(excessReturn) < 0 ? 'text-rose-700' : ''}>{percentage(excessReturn)}</td>
                </tr>
                {isExpanded && <tr className="border-t bg-muted/20"><td colSpan={7} className="p-0"><div className="border-l-2 border-emerald-500/70 px-5 py-4"><div className="mb-4 flex flex-wrap gap-x-6 gap-y-2 text-xs"><span className="font-medium text-foreground">信号轨迹</span>{entry.signal_events.map((event) => <span key={`${event.trigger_date}-${event.entry_rules.join('-')}`} className="text-muted-foreground"><span className="font-mono text-foreground">{event.trigger_date}</span> · {event.entry_rules.map((rule) => simulatedRuleLabels[rule]).join('、')}</span>)}</div><div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">{entry.daily_returns.map((daily) => <div key={daily.valuation_date} className="rounded-lg border bg-background px-3 py-2 shadow-sm"><div className="flex items-center justify-between text-[11px] text-muted-foreground"><span>{daily.valuation_date.slice(5)}</span><span>D{daily.holding_days ?? '—'}</span></div><div className={`mt-2 font-mono text-sm font-semibold ${Number(daily.net_return) > 0 ? 'text-emerald-700' : Number(daily.net_return) < 0 ? 'text-rose-700' : ''}`}>{daily.status === 'available' ? percentage(daily.net_return === null ? null : String(daily.net_return)) : '不可用'}</div><div className="mt-1 text-[11px] text-muted-foreground">收盘 {daily.close_price === null ? '—' : Number(daily.close_price).toFixed(2)}</div></div>)}{entry.daily_returns.length === 0 && <div className="col-span-full rounded-lg border border-dashed p-4 text-center text-xs text-muted-foreground">收盘后将生成逐日浮盈记录</div>}</div></div></td></tr>}
              </Fragment>;
            })}
            {!simulatedEntries.isLoading && (simulatedEntries.data ?? []).length === 0 && <tr><td colSpan={7} className="p-10 text-center text-muted-foreground">暂无模拟买点记录</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
    <details className="group overflow-hidden rounded-2xl border bg-card">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-4 p-4 [&::-webkit-details-marker]:hidden">
        <div><h2 className="font-semibold">入场规则影子研究</h2><p className="mt-1 text-xs text-muted-foreground">不同模拟买点规则的历史对照统计，默认收起。</p></div>
        <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
      </summary>
      <div className="border-t bg-muted/15 p-4">
<section className="rounded-xl border bg-card p-5"><div className="flex flex-wrap items-end justify-between gap-3"><div><h2 className="font-semibold">入场规则验证（影子研究）</h2><p className="mt-1 text-xs text-muted-foreground">比较同一候选在不同研究入场规则下的后续表现；样本不足时只展示，不产生参数变更建议。</p></div><div className="flex rounded-lg bg-muted p-1">{RESEARCH_HORIZONS.map((days) => <button key={days} onClick={() => setHorizon(days)} className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${horizon === days ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'}`}>{days} 日</button>)}</div></div><div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-4">{(simulatedSummary.data ?? []).map((item) => <div key={item.entry_rule} className="rounded-xl border bg-muted/30 p-4"><div className="text-sm font-medium">{simulatedRuleLabels[item.entry_rule]}</div><div className="mt-3 text-xl font-semibold">{percentage(item.average_net_return)}</div><div className="mt-1 text-xs text-muted-foreground">平均净收益 · 已结算 {item.settled_count} / 已入场 {item.entered_count}</div><div className="mt-3 flex justify-between text-xs"><span>胜率 {percentage(item.win_rate)}</span><span>平均超额 {percentage(item.average_excess_return)}</span></div></div>)}{!simulatedSummary.isLoading && (simulatedSummary.data ?? []).length === 0 && <div className="text-sm text-muted-foreground">当前没有已生成的影子入场数据。</div>}</div></section>
      </div>
    </details>
    <section className="rounded-2xl border bg-card"><div className="flex flex-wrap items-center justify-between gap-3 border-b p-4"><div><h2 className="font-semibold">当日候选池</h2><p className="mt-1 text-xs text-muted-foreground">候选池每日重新计算，可以为空；等待表示有效缩量平台仍在形成，只有放量突破才产生入场信号。</p></div><div className="flex flex-wrap items-center gap-2"><label className="text-xs text-muted-foreground" htmlFor="stock-selection-trade-date">数据日</label><select id="stock-selection-trade-date" value={selectedTradeDate ?? ''} onChange={(event) => setSelectedTradeDate(event.target.value || undefined)} className="rounded-lg border bg-background px-2 py-1.5 text-xs"><option value="">最新（{snapshots.data?.[0]?.trade_date ?? '加载中'}）</option>{(snapshots.data ?? []).map((snapshot) => <option key={snapshot.run_id} value={snapshot.trade_date}>{snapshot.trade_date} · {snapshot.candidate_count} 只候选</option>)}</select><div className="flex gap-2">{['ALL', 'BREAKOUT', 'WAIT'].map((value) => <button key={value} onClick={() => setSignal(value)} className={`rounded-full px-3 py-1 text-xs font-medium ${signal === value ? 'bg-foreground text-background' : 'bg-muted text-muted-foreground'}`}>{signalLabels[value]}</button>)}</div></div></div><div className="overflow-x-auto"><table className="w-full text-sm"><thead className="bg-muted/50 text-left text-xs text-muted-foreground"><tr><th className="p-4">排名</th><th>股票</th><th>行业</th><th>总分</th><th>形态</th><th>风险</th><th>趋势 / 相对强度 / 行业</th></tr></thead><tbody>{rows.map((item) => <tr key={item.stock_code} className="border-t"><td className="p-4 font-mono text-muted-foreground">#{item.rank}</td><td><div className="font-medium">{item.stock_name}</div><div className="text-xs text-muted-foreground">{item.stock_code}</div></td><td>{item.industry}</td><td className="font-semibold text-emerald-600">{Number(item.total_score).toFixed(1)}</td><td><span className="rounded-full bg-amber-100 px-2 py-1 text-xs font-medium text-amber-800">{signalLabels[item.signal_status] ?? '—'}</span></td><td><span title={item.risk_flags?.map((flag) => riskFlagLabels[flag] ?? flag).join('、')} className={`rounded-full px-2 py-1 text-xs font-medium ${item.risk_level === 'HIGH' ? 'bg-rose-100 text-rose-700' : item.risk_level === 'ELEVATED' ? 'bg-orange-100 text-orange-700' : 'bg-emerald-100 text-emerald-700'}`}>{riskLabels[item.risk_level ?? 'NORMAL']}</span></td><td className="font-mono text-xs">{item.score_breakdown.trend?.toFixed(1)} / {item.score_breakdown.relative_strength?.toFixed(1)} / {item.score_breakdown.industry?.toFixed(1)}</td></tr>)}{!query.isLoading && rows.length === 0 && <tr><td colSpan={7} className="p-10 text-center text-muted-foreground">当日候选池为空</td></tr>}</tbody></table></div></section>
    <section className="rounded-2xl border bg-card"><div className="flex flex-wrap items-center justify-between gap-3 border-b p-4"><div><h2 className="font-semibold">观察池</h2><p className="mt-1 text-xs text-muted-foreground">曾进入候选池、当前结构尚未结束的股票；即使今天未再次入选，仍会在有效期内继续复核。</p></div><div className="text-sm text-muted-foreground">当前 {watchPool.data?.length ?? 0} 只</div></div><div className="overflow-x-auto"><table className="w-full text-sm"><thead className="bg-muted/50 text-left text-xs text-muted-foreground"><tr><th className="p-4">股票</th><th>状态</th><th>来源 / 最近入选</th><th>突破信息</th><th>有效至</th><th className="p-4 text-right">人工操作</th></tr></thead><tbody>{(watchPool.data ?? []).map((watch) => <tr key={watch.watch_id} className="border-t"><td className="p-4"><div className="font-medium">{watch.stock_name}</div><div className="text-xs text-muted-foreground">{watch.stock_code} · {watch.industry ?? '行业未分类'}</div></td><td><span className={`rounded-full px-2 py-1 text-xs font-medium ${watch.state === 'BREAKOUT' ? 'bg-emerald-100 text-emerald-700' : 'bg-sky-100 text-sky-700'}`}>{watchStateLabels[watch.state]}</span></td><td className="text-xs text-muted-foreground">{watch.source_date} / {watch.last_candidate_date}</td><td>{watch.breakout_level ? <div><div className="font-medium">突破位 {Number(watch.breakout_level).toFixed(2)}</div><div className="text-xs text-muted-foreground">确认日 {watch.breakout_date}</div></div> : <span className="text-muted-foreground">等待收盘确认突破</span>}</td><td>{watch.expire_date}</td><td className="p-4 text-right"><button disabled={markEntry.isPending} onClick={() => markEntryForWatch(watch.watch_id, watch.stock_name)} className="rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50">标记已交易</button></td></tr>)}{!watchPool.isLoading && (watchPool.data ?? []).length === 0 && <tr><td colSpan={6} className="p-10 text-center text-muted-foreground">当前没有需要继续跟踪的观察记录</td></tr>}</tbody></table></div></section>
    <details className="group overflow-hidden rounded-2xl border bg-card">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-4 p-4 [&::-webkit-details-marker]:hidden">
        <div><h2 className="font-semibold">参数研究明细</h2><p className="mt-1 text-xs text-muted-foreground">评分预测力、形态事件与各观察期分组统计，默认收起。</p></div>
        <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
      </summary>
      <section className="overflow-hidden border-t bg-card">
      <div className="flex flex-wrap items-end justify-between gap-4 border-b p-4">
        <div><h2 className="font-semibold">参数研究（观察性）</h2><p className="mt-1 text-xs text-muted-foreground">研究版本 {factorStudy.data?.study_version ?? '—'} · 样本期 {factorStudy.data?.observation_start ?? '—'} 至 {factorStudy.data?.observation_end ?? '—'}；存在幸存者偏差和复权限制，不能直接修改策略参数。</p></div>
        <div className="flex flex-wrap gap-2"><div className="flex rounded-lg bg-muted p-1"><button onClick={() => setResearchMode('score')} className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${researchMode === 'score' ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'}`}>评分验证</button><button onClick={() => setResearchMode('signal')} className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${researchMode === 'signal' ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'}`}>形态事件</button></div><div className="flex rounded-lg bg-muted p-1">{RESEARCH_HORIZONS.map((days) => <button key={days} onClick={() => setHorizon(days)} className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${horizon === days ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'}`}>{days} 日</button>)}</div></div>
      </div>
      {factorStudy.data?.rank_ic?.length ? <div className="grid gap-px border-b bg-border sm:grid-cols-2 xl:grid-cols-4">{factorStudy.data.rank_ic.map((item) => <div key={item.horizon_days} className="bg-card p-4"><div className="text-xs font-medium text-muted-foreground">{item.horizon_days} 日分数预测力</div><div className={`mt-1 font-mono text-lg font-semibold ${Number(item.average_rank_ic) > 0 ? 'text-emerald-700' : 'text-rose-700'}`}>平均秩相关 {decimal(item.average_rank_ic)}</div><div className="mt-1 text-xs text-muted-foreground">中位数 {decimal(item.median_rank_ic)} · 正值日 {percentage(item.positive_rank_ic_rate)} · {item.sample_days} 日样本</div></div>)}</div> : null}
      <div className="overflow-x-auto"><table className="w-full min-w-[1120px] text-sm"><thead className="bg-muted/50 text-left text-xs text-muted-foreground"><tr><th className="p-4">研究项</th><th>分组</th><th>有效样本</th><th>平均收益</th><th>平均超额</th><th>中位超额</th><th>超额胜率</th><th>最大有利波动</th><th>最大不利波动</th><th>最差一成超额</th><th>待结算 / 跳过</th></tr></thead><tbody>{researchRows.map((item) => <tr key={`${item.factor_key}-${item.bucket_label}-${item.horizon_days}`} className="border-t transition-colors hover:bg-muted/30"><td className="p-4 font-medium">{factorLabels[item.factor_key] ?? '其他研究项'}</td><td>{bucketLabels[item.bucket_label] ?? item.bucket_label}</td><td className="font-mono">{item.sample_count.toLocaleString()}</td><td>{percentage(item.average_stock_return)}</td><td>{percentage(item.average_excess_return)}</td><td>{percentage(item.median_excess_return)}</td><td>{percentage(item.excess_win_rate)}</td><td className="text-emerald-700">{percentage(item.average_mfe)}</td><td className="text-rose-700">{percentage(item.average_mae)}</td><td className="text-rose-700">{percentage(item.worst_decile_excess_return)}</td><td className="text-muted-foreground">{item.pending_count.toLocaleString()} / {item.skipped_count.toLocaleString()}</td></tr>)}{!factorStudy.isLoading && researchRows.length === 0 && <tr><td colSpan={11} className="p-10 text-center text-muted-foreground">当前观察期暂无已完成研究结果</td></tr>}</tbody></table></div>
      </section>
    </details>
  </div>;
}
