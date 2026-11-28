import { useEffect, useMemo, useState } from 'react';
import { BarChart3, CircleCheck, Database, FlaskConical, Play, Rocket } from 'lucide-react';
import ResearchEvidenceChart from './ResearchEvidenceChart';
import type { FactorDataset, FactorPricePreview, LabelSchema, Metrics, ModelVersion, PredictionDataset, SignalDataset, SignalRecord } from './workbenchApi';

type WorkspacePanel = 'pipeline' | 'quality' | 'review';

type Props = {
  factorDatasets: FactorDataset[];
  factorPricePreview: FactorPricePreview[];
  isLoading: boolean;
  models: ModelVersion[];
  metrics?: Metrics;
  predictions: PredictionDataset[];
  schemas: LabelSchema[];
  selectedFactorDatasetId: string;
  selectedPredictionId: string;
  selectedSignalId: string;
  signalRecords: SignalRecord[];
  signals: SignalDataset[];
  onFactorDatasetChange: (value: string) => void;
  onPredictionChange: (value: string) => void;
  onSignalChange: (value: string) => void;
  onNavigate: (panel: WorkspacePanel) => void;
};

function formatValue(value: number | null, digits = 3): string {
  return value == null ? '—' : value.toLocaleString('zh-CN', { maximumFractionDigits: digits });
}

export default function ResearchWorkbenchPanel({
  factorDatasets,
  factorPricePreview,
  isLoading,
  models,
  metrics,
  predictions,
  schemas,
  selectedFactorDatasetId,
  selectedPredictionId,
  selectedSignalId,
  signalRecords,
  signals,
  onFactorDatasetChange,
  onPredictionChange,
  onSignalChange,
  onNavigate,
}: Props) {
  const [selectedDate, setSelectedDate] = useState('');
  const selected = factorDatasets.find(item => item.factor_value_dataset_id === selectedFactorDatasetId);
  const latestDate = factorPricePreview.at(-1)?.factor_time.slice(0, 10) ?? '';
  useEffect(() => {
    if (latestDate) setSelectedDate(latestDate);
  }, [latestDate, selectedFactorDatasetId]);
  const predictionByDate = useMemo(() => new Map((metrics?.records ?? []).map(item => [item.signal_time.slice(0, 10), item])), [metrics?.records]);
  const signalByDate = useMemo(() => new Map(signalRecords.map(item => [item.signal_time.slice(0, 10), item])), [signalRecords]);
  const pointByDate = useMemo(() => new Map(factorPricePreview.map(item => [item.factor_time.slice(0, 10), item])), [factorPricePreview]);
  const point = pointByDate.get(selectedDate);
  const prediction = predictionByDate.get(selectedDate);
  const signal = signalByDate.get(selectedDate);
  const markers = signalRecords.length ? signalRecords.map(item => ({ date: item.signal_time.slice(0, 10), action: item.action, label: `${item.action === 'long' ? '多' : item.action === 'short' ? '空' : '平'} · ${item.predicted_label_id}` })) : (metrics?.records ?? []).filter(item => item.predicted_label_id).map(item => ({ date: item.signal_time.slice(0, 10), label: item.predicted_label_id ?? '预测' }));

  return <div className="space-y-6">
    <section className="overflow-hidden rounded-2xl bg-slate-950 px-6 py-7 text-white shadow-xl shadow-slate-300/30 md:px-8">
      <p className="flex items-center gap-2 text-xs font-semibold tracking-[0.2em] text-teal-300"><FlaskConical size={14} /> RESEARCH WORKBENCH</p>
      <div className="mt-3 flex flex-col justify-between gap-5 lg:flex-row lg:items-end">
        <div className="max-w-2xl"><h1 className="text-3xl font-semibold tracking-tight md:text-4xl">先验证证据，再交给回测</h1><p className="mt-3 text-sm leading-6 text-slate-300">同一时间轴比较价格、因子值与数据可用性。模型推理和历史回测是两项独立工作。</p></div>
        <div className="grid gap-3 md:grid-cols-3"><ContextSelect label="因子数据集" value={selectedFactorDatasetId} onChange={onFactorDatasetChange}><option value="">选择因子</option>{factorDatasets.map(item => <option key={item.factor_value_dataset_id} value={item.factor_value_dataset_id}>{item.display_name} · {item.instrument}</option>)}</ContextSelect><ContextSelect label="预测数据集" value={selectedPredictionId} onChange={onPredictionChange}><option value="">选择预测</option>{predictions.map(item => <option key={item.prediction_dataset_id} value={item.prediction_dataset_id}>{item.display_name}</option>)}</ContextSelect><ContextSelect label="信号数据集" value={selectedSignalId} onChange={onSignalChange}><option value="">选择信号</option>{signals.map(item => <option key={item.signal_dataset_id} value={item.signal_dataset_id}>{item.display_name}</option>)}</ContextSelect></div>
      </div>
    </section>

    {!selected ? <EmptyWorkbench /> : <>
      <section className="grid gap-5 xl:grid-cols-[240px_minmax(0,1fr)_240px]">
        <aside className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><SectionTitle icon={Database} title="研究上下文" note="所有结论绑定固定版本。" /><dl className="mt-5 space-y-4 text-sm"><Detail label="标的" value={selected.instrument} /><Detail label="周期" value={selected.timeframe} /><Detail label="覆盖区间" value={`${selected.start_date} ~ ${selected.end_date}`} /><Detail label="因子数据集" value={selected.display_name} /><Detail label="状态" value={selected.status} /></dl><div className="mt-6 border-t border-slate-100 pt-4 text-xs leading-5 text-slate-500"><p>已发布模型 {models.filter(item => item.status === 'published').length} 个</p><p>已发布标签池 {schemas.filter(item => item.status === 'published').length} 个</p><p>可回测信号 {signals.filter(item => item.status === 'published').length} 个</p></div></aside>
        <article className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><SectionTitle icon={BarChart3} title="价格、因子与信号时序" note="K 线和因子副图共享缩放范围；多空标记来自已发布信号。" />{isLoading ? <LoadingState /> : factorPricePreview.length ? <div className="mt-5"><ResearchEvidenceChart markers={markers} points={factorPricePreview} onSelectDate={setSelectedDate} /></div> : <EmptyChart />}</article>
        <aside className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><SectionTitle icon={CircleCheck} title="时点检查器" note="十字光标停留时同步读取研究证据。" /><dl className="mt-5 space-y-4 text-sm"><Detail label="研究时点" value={selectedDate || '—'} /><Detail label="OHLC" value={point ? `${formatValue(point.open_price, 2)} / ${formatValue(point.high_price, 2)} / ${formatValue(point.low_price, 2)} / ${formatValue(point.close_price, 2)}` : '—'} /><Detail label="因子值" value={point ? formatValue(point.factor_value) : '—'} /><Detail label="数据质量" value={point?.quality_status ?? prediction?.quality_status ?? '—'} /><Detail label="预测 / 真值" value={prediction ? `${prediction.predicted_label_id ?? '无预测'} / ${prediction.actual_label_id ?? '待评估'}` : '—'} /><Detail label="标准信号" value={signal ? `${signal.action} · ${signal.predicted_label_id}` : '—'} /><Detail label="可用 / 生效" value={signal ? `${formatTimestamp(signal.available_at)} / ${formatTimestamp(signal.effective_at)}` : prediction ? `${formatTimestamp(prediction.available_at)} / ${formatTimestamp(prediction.effective_at)}` : point ? formatTimestamp(point.available_at) : '—'} /></dl>{prediction?.unresolved_reason ? <p className="mt-6 rounded-lg bg-amber-50 px-3 py-3 text-xs leading-5 text-amber-800">不可评估原因：{prediction.unresolved_reason}</p> : null}</aside>
      </section>
      <section className="grid gap-4 md:grid-cols-3"><NextAction icon={Play} title="生成模型预测" text="计算因子数据集、建立预测数据集并运行模型推理。" onClick={() => onNavigate('pipeline')} /><NextAction icon={CircleCheck} title="评估预测质量" text="查看 Accuracy、Precision、Recall、F1 与混淆矩阵。" onClick={() => onNavigate('quality')} /><NextAction icon={Rocket} title="发布并复盘回测" text="以固定信号版本交接回测，并回看交易绩效。" onClick={() => onNavigate('review')} /></section>
    </>}
  </div>;
}

function ContextSelect({ label, value, onChange, children }: { label: string; value: string; onChange: (value: string) => void; children: React.ReactNode }) {
  return <label className="block text-xs font-medium text-slate-300"><span className="mb-1.5 block">{label}</span><select value={value} onChange={event => onChange(event.target.value)} className="w-full min-w-44 rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-white outline-none focus:border-teal-300">{children}</select></label>;
}

function NextAction({ icon: Icon, title, text, onClick }: { icon: typeof Play; title: string; text: string; onClick: () => void }) {
  return <button type="button" onClick={onClick} className="group rounded-2xl border border-slate-200 bg-white p-5 text-left shadow-sm transition hover:-translate-y-0.5 hover:border-teal-300 hover:shadow-md"><Icon className="text-teal-700" size={19} /><h2 className="mt-4 text-sm font-semibold text-slate-900">{title}</h2><p className="mt-1 text-xs leading-5 text-slate-500">{text}</p></button>;
}

function Detail({ label, value }: { label: string; value: string }) {
  return <div><dt className="text-xs text-slate-500">{label}</dt><dd className="mt-1 break-words font-medium text-slate-800">{value}</dd></div>;
}

function SectionTitle({ icon: Icon, title, note }: { icon: typeof FlaskConical; title: string; note: string }) {
  return <div className="flex gap-3"><span className="rounded-lg bg-teal-50 p-2 text-teal-700"><Icon size={17} /></span><div><h2 className="font-semibold text-slate-900">{title}</h2><p className="mt-0.5 text-xs leading-5 text-slate-500">{note}</p></div></div>;
}

function EmptyWorkbench() {
  return <div className="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-16 text-center"><FlaskConical className="mx-auto text-teal-700" size={28} /><h2 className="mt-4 font-semibold text-slate-900">从一个因子数据集开始</h2><p className="mx-auto mt-2 max-w-md text-sm leading-6 text-slate-500">先在“模型推理”中计算已发布因子的单标的时序值，再回到此处验证因子与价格的关系。</p></div>;
}

function EmptyChart() {
  return <div className="mt-5 rounded-xl border border-dashed border-slate-200 bg-slate-50 px-4 py-20 text-center text-sm text-slate-500">该数据集尚无可展示的价格与因子时序。</div>;
}

function LoadingState() {
  return <div className="mt-5 rounded-xl border border-slate-100 bg-slate-50 px-4 py-20 text-center text-sm text-slate-500">正在加载研究时序…</div>;
}

function formatTimestamp(value: string): string {
  return value.replace('T', ' ').slice(0, 16);
}
