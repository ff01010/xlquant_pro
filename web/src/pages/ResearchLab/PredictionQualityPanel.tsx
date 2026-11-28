import { useState } from 'react';
import { CheckCircle2, Sigma } from 'lucide-react';
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { Metrics, PredictionDataset } from './workbenchApi';
import { evaluationPayload } from './researchFlow';

type Props = {
  metrics?: Metrics;
  predictions: PredictionDataset[];
  selectedPredictionId: string;
  busy: boolean;
  onPredictionChange: (value: string) => void;
  onSubmitEvaluations: (records: Array<{ signal_id: string; actual_label_id: string }>) => void;
};

function percent(value: number | null | undefined): string {
  return value == null ? '不可计算' : `${(value * 100).toFixed(1)}%`;
}

export default function PredictionQualityPanel({ metrics, predictions, selectedPredictionId, busy, onPredictionChange, onSubmitEvaluations }: Props) {
  const [truths, setTruths] = useState<Record<string, string>>({});
  const labels = metrics?.labels ?? [];
  const matrix = new Map((metrics?.confusion_matrix ?? []).map(row => [row.actual_label_id, row.counts]));
  return <div className="space-y-6">
    <section className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm md:flex-row md:items-end"><div><p className="flex items-center gap-2 text-xs font-semibold tracking-[0.18em] text-teal-700"><CheckCircle2 size={14} /> PREDICTION QUALITY</p><h1 className="mt-3 text-2xl font-semibold tracking-tight text-slate-950">先验证预测，再解释交易</h1><p className="mt-2 text-sm leading-6 text-slate-500">本页只评价预测标签与真值标签的一致性，不展示交易收益。</p></div><label className="block text-xs font-medium text-slate-600"><span className="mb-1.5 block">预测数据集</span><select value={selectedPredictionId} onChange={event => onPredictionChange(event.target.value)} className="min-w-72 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-teal-500"><option value="">选择预测数据集</option>{predictions.map(item => <option key={item.prediction_dataset_id} value={item.prediction_dataset_id}>{item.display_name} · {item.status}</option>)}</select></label></section>
    {!metrics ? <EmptyQuality /> : <>
      <TruthEntryPanel metrics={metrics} truths={truths} busy={busy} onTruthChange={(signalId, labelId) => setTruths(current => ({ ...current, [signalId]: labelId }))} onSubmit={() => { const records = evaluationPayload(metrics.records, truths); if (records.length) { onSubmitEvaluations(records); setTruths({}); } }} />
      <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5"><Metric label="全部时点" value={metrics.total_count.toLocaleString()} /><Metric label="有效预测" value={metrics.predicted_count.toLocaleString()} /><Metric label="已评估" value={metrics.evaluated_count.toLocaleString()} /><Metric label="待评估" value={metrics.pending_count.toLocaleString()} /><Metric label="不可评估" value={metrics.unresolved_count.toLocaleString()} /></section>
      <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5"><Metric label="Accuracy" value={percent(metrics.accuracy)} /><Metric label="Macro Precision" value={percent(metrics.macro_precision)} /><Metric label="Macro Recall" value={percent(metrics.macro_recall)} /><Metric label="Macro F1" value={percent(metrics.macro_f1)} /><Metric label="Weighted F1" value={percent(metrics.weighted_f1)} /></section>
      <QualityTrend data={metrics.trend} />
      <section className="grid gap-6 xl:grid-cols-[1.1fr_.9fr]"><article className="rounded-2xl border border-slate-200 bg-white shadow-sm"><SectionHeader title="标签级指标" note="样本不足的类别不会被伪造为 0 或满分。" /><div className="overflow-x-auto"><table className="min-w-full text-left text-sm"><thead className="border-b border-slate-100 text-xs text-slate-500"><tr><th className="px-5 py-3 font-medium">标签</th><th className="px-3 py-3 text-right font-medium">样本</th><th className="px-3 py-3 text-right font-medium">Precision</th><th className="px-3 py-3 text-right font-medium">Recall</th><th className="px-5 py-3 text-right font-medium">F1</th></tr></thead><tbody className="divide-y divide-slate-100">{labels.map(item => <tr key={item.label_id}><td className="px-5 py-3 font-medium text-slate-800">{item.label_id}</td><td className="px-3 py-3 text-right text-slate-600">{item.support}</td><td className="px-3 py-3 text-right text-slate-600">{percent(item.precision)}</td><td className="px-3 py-3 text-right text-slate-600">{percent(item.recall)}</td><td className="px-5 py-3 text-right font-medium text-slate-800">{percent(item.f1)}</td></tr>)}</tbody></table></div></article><article className="rounded-2xl border border-slate-200 bg-white shadow-sm"><SectionHeader title="混淆矩阵" note="行是真值标签，列是预测标签。" /><div className="overflow-x-auto p-5"><table className="min-w-full border-separate border-spacing-1 text-center text-xs"><thead><tr><th className="px-2 py-2 text-left font-medium text-slate-500">真值 \ 预测</th>{labels.map(label => <th key={label.label_id} className="px-2 py-2 font-medium text-slate-500">{label.label_id}</th>)}</tr></thead><tbody>{labels.map(actual => <tr key={actual.label_id}><th className="px-2 py-2 text-left font-medium text-slate-600">{actual.label_id}</th>{labels.map(predicted => { const value = matrix.get(actual.label_id)?.[predicted.label_id] ?? 0; return <td key={predicted.label_id} className={`rounded-md px-2 py-2 font-mono ${actual.label_id === predicted.label_id && value > 0 ? 'bg-emerald-100 text-emerald-800' : value > 0 ? 'bg-amber-50 text-amber-800' : 'bg-slate-50 text-slate-400'}`}>{value}</td>; })}</tr>)}</tbody></table></div></article></section>
      <PredictionRecords records={metrics.records} />
    </>}
  </div>;
}

function TruthEntryPanel({ metrics, truths, busy, onTruthChange, onSubmit }: { metrics: Metrics; truths: Record<string, string>; busy: boolean; onTruthChange: (signalId: string, labelId: string) => void; onSubmit: () => void }) {
  const pendingRecords = metrics.records.filter(record => record.evaluation_status === 'pending');
  const selectedCount = evaluationPayload(metrics.records, truths).length;
  if (!pendingRecords.length) return <section className="rounded-2xl border border-slate-200 bg-white p-5 text-sm text-slate-500 shadow-sm">当前预测数据集没有待录入的真值。</section>;
  return <section className="rounded-2xl border border-slate-200 bg-white shadow-sm"><SectionHeader title="录入预测真值" note="为待评估记录选择实际标签；可分批提交，已结算记录不会重复提交。" /><div className="max-h-80 divide-y divide-slate-100 overflow-auto">{pendingRecords.map(record => <div key={record.signal_id} className="grid gap-3 px-5 py-3 md:grid-cols-[1fr_auto_auto] md:items-center"><div><p className="text-sm font-medium text-slate-800">{record.instrument} · {record.signal_time.replace('T', ' ').slice(0, 16)}</p><p className="mt-1 text-xs text-slate-500">预测标签：{record.predicted_label_id ?? '—'}</p></div><select aria-label={`${record.instrument} ${record.signal_time} 真值`} value={truths[record.signal_id] ?? ''} onChange={event => onTruthChange(record.signal_id, event.target.value)} className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"><option value="">选择实际标签</option>{metrics.labels.map(label => <option key={label.label_id} value={label.label_id}>{label.label_id}</option>)}</select></div>)}</div><div className="flex items-center justify-between border-t border-slate-100 px-5 py-4"><span className="text-xs text-slate-500">已选择 {selectedCount} 条</span><button type="button" disabled={!selectedCount || busy} onClick={onSubmit} className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">{busy ? '提交中…' : '提交真值并刷新评价'}</button></div></section>;
}

function QualityTrend({ data }: { data: Metrics['trend'] }) {
  return <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><SectionHeader title="预测质量时间趋势" note="按月展示已结算样本的 Accuracy 与 Macro F1。" />{data.length ? <div className="mt-4 h-64"><ResponsiveContainer width="100%" height="100%"><LineChart data={data}><XAxis dataKey="period" tick={{ fill: '#64748b', fontSize: 11 }} axisLine={false} tickLine={false} /><YAxis domain={[0, 1]} tickFormatter={value => `${Math.round(value * 100)}%`} tick={{ fill: '#64748b', fontSize: 11 }} axisLine={false} tickLine={false} /><Tooltip formatter={value => percent(typeof value === 'number' ? value : null)} /><Line type="monotone" dataKey="accuracy" name="Accuracy" stroke="#0f766e" strokeWidth={2} /><Line type="monotone" dataKey="macro_f1" name="Macro F1" stroke="#7c3aed" strokeWidth={2} /></LineChart></ResponsiveContainer></div> : <p className="mt-4 rounded-xl bg-slate-50 px-4 py-8 text-center text-sm text-slate-500">暂无跨月份已评估样本。</p>}</article>;
}

function PredictionRecords({ records }: { records: Metrics['records'] }) {
  return <article className="rounded-2xl border border-slate-200 bg-white shadow-sm"><SectionHeader title="预测证据明细" note="逐时点展示最终预测、真值、评价状态和不可评估原因。" /><div className="max-h-[420px] overflow-auto"><table className="min-w-full text-left text-xs"><thead className="sticky top-0 border-b border-slate-100 bg-white text-slate-500"><tr><th className="px-5 py-3 font-medium">预测时点</th><th className="px-3 py-3 font-medium">标的</th><th className="px-3 py-3 font-medium">预测</th><th className="px-3 py-3 font-medium">真值</th><th className="px-3 py-3 font-medium">状态</th><th className="px-5 py-3 font-medium">说明</th></tr></thead><tbody className="divide-y divide-slate-100">{records.map(item => <tr key={item.signal_id}><td className="px-5 py-3 font-mono text-slate-600">{item.signal_time.replace('T', ' ').slice(0, 16)}</td><td className="px-3 py-3 text-slate-700">{item.instrument}</td><td className="px-3 py-3 font-medium text-slate-800">{item.predicted_label_id ?? '—'}</td><td className="px-3 py-3 text-slate-700">{item.actual_label_id ?? '—'}</td><td className="px-3 py-3"><span className={`rounded-full px-2 py-1 font-medium ${item.evaluation_status === 'settled' ? item.is_correct ? 'bg-emerald-100 text-emerald-700' : 'bg-rose-100 text-rose-700' : item.evaluation_status === 'pending' ? 'bg-amber-100 text-amber-700' : 'bg-slate-100 text-slate-600'}`}>{item.evaluation_status === 'settled' ? item.is_correct ? '命中' : '误判' : item.evaluation_status === 'pending' ? '待评估' : '不可评估'}</span></td><td className="px-5 py-3 text-slate-500">{item.unresolved_reason ?? item.quality_status}</td></tr>)}</tbody></table></div></article>;
}

function Metric({ label, value }: { label: string; value: string }) {
  return <article className="rounded-xl border border-slate-200 bg-white px-4 py-4 shadow-sm"><p className="text-xs text-slate-500">{label}</p><p className="mt-2 text-2xl font-semibold tracking-tight text-slate-900">{value}</p></article>;
}

function SectionHeader({ title, note }: { title: string; note: string }) {
  return <div className="border-b border-slate-100 px-5 py-4"><h2 className="font-semibold text-slate-900">{title}</h2><p className="mt-1 text-xs text-slate-500">{note}</p></div>;
}

function EmptyQuality() {
  return <div className="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-16 text-center"><Sigma className="mx-auto text-teal-700" size={28} /><h2 className="mt-4 font-semibold text-slate-900">选择已运行的预测数据集</h2><p className="mx-auto mt-2 max-w-md text-sm leading-6 text-slate-500">预测记录与真值标签完成匹配后，这里会展示 Accuracy、Precision、Recall、F1、时间趋势和混淆矩阵。</p></div>;
}
