import { FormEvent, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowRight, BarChart3, CheckCircle2, ChevronRight, CircleDot,
  Database, FlaskConical, Play, Rocket, Sparkles, Workflow,
} from 'lucide-react';
import {
  ActionPolicy, BacktestLink, FactorDataset, FactorDefinition, LabelSchema, Metrics, ModelVersion, PredictionDataset,
  SignalDataset, computeFactorValues, createActionPolicy,
  createLabelSchema, createModelVersion, createPredictionDataset, createSignalDataset,
  getActionPolicies, getFactorDatasets, getFactorDefinitions, getFactorPricePreview, getFactorValues,
  getBacktestLinks, getLabelSchemas, getMetrics, getModelVersions, getPredictionDatasets, getSignalDatasets, getSignalRecords,
  publishActionPolicy, publishLabelSchema, publishModelVersion,
  runPredictionDataset, setPredictionEvaluations,
} from './workbenchApi';
import PredictionQualityPanel from './PredictionQualityPanel';
import ResearchWorkbenchPanel from './ResearchWorkbenchPanel';
import FactorLibraryPanel from './FactorLibraryPanel';
import { canPublishAsset, compatibleFactorDatasets, modelSourceForFactor } from './researchFlow';
import { queryKeys } from '@/lib/queryKeys';

type Panel = 'workbench' | 'assets' | 'pipeline' | 'quality' | 'review';
type AssetKind = 'label' | 'policy' | 'model' | 'prediction' | 'signal';

const today = new Date().toISOString().slice(0, 10);

function readableError(error: unknown): string {
  if (error && typeof error === 'object' && 'response' in error) {
    const response = error.response as { data?: { detail?: string } };
    return response.data?.detail ?? '请求未完成，请检查填写内容后重试。';
  }
  return '请求未完成，请检查网络与登录状态。';
}

function StatusPill({ status }: { status: string }) {
  const published = status === 'published' || status === 'generated' || status === 'evaluated';
  return <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${published ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}`}>{status}</span>;
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="block space-y-1.5 text-xs font-medium text-slate-600"><span>{label}</span>{children}</label>;
}

function inputClassName(): string {
  return 'w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-teal-500 focus:ring-2 focus:ring-teal-100';
}

function EmptyState({ children }: { children: React.ReactNode }) {
  return <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 px-4 py-6 text-center text-sm text-slate-500">{children}</div>;
}

function MetricStrip({ metrics }: { metrics?: Metrics }) {
  const metricItems = [
    ['评价样本', metrics?.evaluated_count?.toLocaleString() ?? '—'],
    ['准确率', metrics?.accuracy == null ? '—' : `${(metrics.accuracy * 100).toFixed(1)}%`],
    ['Macro F1', metrics?.macro_f1 == null ? '—' : `${(metrics.macro_f1 * 100).toFixed(1)}%`],
  ];
  return <div className="grid grid-cols-3 divide-x divide-slate-200 overflow-hidden rounded-xl border border-slate-200 bg-white">{metricItems.map(([label, value]) => <div key={label} className="px-3 py-3"><p className="text-[11px] text-slate-500">{label}</p><p className="mt-1 text-lg font-semibold text-slate-900">{value}</p></div>)}</div>;
}

export default function ResearchLabWorkspace() {
  const client = useQueryClient();
  const [panel, setPanel] = useState<Panel>('workbench');
  const [notice, setNotice] = useState('');
  const [selectedFactorDatasetId, setSelectedFactorDatasetId] = useState('');
  const [selectedPredictionId, setSelectedPredictionId] = useState('');
  const [selectedSignalId, setSelectedSignalId] = useState('');
  const schemas = useQuery({ queryKey: ['research', 'schemas'], queryFn: getLabelSchemas });
  const policies = useQuery({ queryKey: ['research', 'policies'], queryFn: getActionPolicies });
  const models = useQuery({ queryKey: ['research', 'models'], queryFn: getModelVersions });
  const factors = useQuery({ queryKey: queryKeys.research.factors(), queryFn: getFactorDefinitions });
  const factorDatasets = useQuery({ queryKey: ['research', 'factor-datasets'], queryFn: getFactorDatasets });
  const predictions = useQuery({ queryKey: ['research', 'predictions'], queryFn: getPredictionDatasets });
  const signals = useQuery({ queryKey: ['research', 'signals'], queryFn: getSignalDatasets });
  const backtestLinks = useQuery({ queryKey: ['research', 'backtest-links'], queryFn: getBacktestLinks });
  const factorValues = useQuery({ queryKey: ['research', 'factor-values', selectedFactorDatasetId], queryFn: () => getFactorValues(selectedFactorDatasetId), enabled: Boolean(selectedFactorDatasetId) });
  const factorPricePreview = useQuery({ queryKey: ['research', 'factor-price-preview', selectedFactorDatasetId], queryFn: () => getFactorPricePreview(selectedFactorDatasetId), enabled: Boolean(selectedFactorDatasetId) });
  const metrics = useQuery({ queryKey: ['research', 'metrics', selectedPredictionId], queryFn: () => getMetrics(selectedPredictionId), enabled: Boolean(selectedPredictionId) });
  const signalRecords = useQuery({ queryKey: ['research', 'signal-records', selectedSignalId], queryFn: () => getSignalRecords(selectedSignalId), enabled: Boolean(selectedSignalId) });

  const refresh = async (): Promise<void> => {
    await client.invalidateQueries({ queryKey: ['research'] });
  };
  const createMutation = useMutation({
    mutationFn: async ({ kind, payload }: { kind: AssetKind; payload: Record<string, unknown> }) => {
      if (kind === 'label') return createLabelSchema(payload);
      if (kind === 'policy') return createActionPolicy(payload);
      if (kind === 'model') return createModelVersion(payload);
      if (kind === 'prediction') return createPredictionDataset(payload);
      return createSignalDataset(payload);
    },
    onSuccess: async () => { setNotice('已保存为新版本。完成发布后即可被后续环节引用。'); await refresh(); },
    onError: error => setNotice(readableError(error)),
  });
  const publishMutation = useMutation({
    mutationFn: async ({ kind, id }: { kind: 'label' | 'policy' | 'model'; id: string }) => {
      if (kind === 'label') return publishLabelSchema(id);
      if (kind === 'policy') return publishActionPolicy(id);
      return publishModelVersion(id);
    },
    onSuccess: async () => { setNotice('已发布，可供团队内的下游研究任务使用。'); await refresh(); },
    onError: error => setNotice(readableError(error)),
  });
  const computeMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) => computeFactorValues(payload),
    onSuccess: async () => { setNotice('因子值数据集已生成。'); await refresh(); },
    onError: error => setNotice(readableError(error)),
  });
  const runMutation = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: Record<string, unknown> }) => runPredictionDataset(id, payload),
    onSuccess: async () => { setNotice('推理任务已完成，预测数据与状态已刷新。'); await refresh(); },
    onError: error => setNotice(readableError(error)),
  });
  const evaluationMutation = useMutation({
    mutationFn: (records: Array<{ signal_id: string; actual_label_id: string }>) => (
      setPredictionEvaluations(selectedPredictionId, { records })
    ),
    onSuccess: async () => { setNotice('预测真值已保存，评价指标已刷新。'); await refresh(); },
    onError: error => setNotice(readableError(error)),
  });
  const publishedSchemas = (schemas.data ?? []).filter(item => item.status === 'published');
  const publishedModels = (models.data ?? []).filter(
    item => item.status === 'published' && item.factor_definition_id,
  );
  const publishedFactors = (factors.data ?? []).filter(
    item => item.status === 'published' && item.source_type === 'formula',
  );

  const submit = (event: FormEvent<HTMLFormElement>, kind: AssetKind, makePayload: (data: FormData) => Record<string, unknown>) => {
    event.preventDefault();
    createMutation.mutate({ kind, payload: makePayload(new FormData(event.currentTarget)) });
  };

  return <main className="min-h-full bg-[#f7f8f6] text-slate-900">
    <div className="mx-auto max-w-7xl space-y-6 p-5 md:p-8">
      {panel !== 'workbench' && <section className="overflow-hidden rounded-2xl bg-slate-950 px-6 py-7 text-white shadow-xl shadow-slate-300/30 md:px-8">
        <div className="flex flex-col justify-between gap-6 lg:flex-row lg:items-end">
          <div className="max-w-2xl"><p className="flex items-center gap-2 text-xs font-semibold tracking-[0.2em] text-teal-300"><Sparkles size={14} /> RESEARCH CONTROL ROOM</p><h1 className="mt-3 text-3xl font-semibold tracking-tight md:text-4xl">从研究假设到可回测信号</h1><p className="mt-3 text-sm leading-6 text-slate-300">为标签、模型、因子和交易动作建立版本化证据链。发布后的信号会进入回测系统的数据源选择器。</p></div>
          <div className="grid grid-cols-3 divide-x divide-slate-700 rounded-xl border border-slate-700 bg-slate-900/70 text-center"><div className="px-4 py-3"><p className="text-2xl font-semibold">{publishedSchemas.length}</p><p className="text-[11px] text-slate-400">标签池</p></div><div className="px-4 py-3"><p className="text-2xl font-semibold">{publishedModels.length}</p><p className="text-[11px] text-slate-400">已发布模型</p></div><div className="px-4 py-3"><p className="text-2xl font-semibold">{(signals.data ?? []).filter(item => item.status === 'published').length}</p><p className="text-[11px] text-slate-400">可回测信号</p></div></div>
        </div>
      </section>}

      <nav className="flex gap-1 overflow-x-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-sm">{[
        ['workbench', '研究工作台', BarChart3], ['assets', '01–02 定义与模型', Database], ['pipeline', '03 计算与预测', Workflow], ['quality', '03 预测质量', CheckCircle2], ['review', '04 信号与回测', Rocket],
      ].map(([key, label, Icon]) => <button key={key as string} onClick={() => setPanel(key as Panel)} className={`flex min-w-max items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium transition ${panel === key ? 'bg-slate-900 text-white shadow-sm' : 'text-slate-600 hover:bg-slate-100'}`}><Icon size={16} />{label as string}</button>)}</nav>
      {notice && <div className="flex items-center justify-between rounded-xl border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-800"><span>{notice}</span><button className="text-xs font-semibold" onClick={() => setNotice('')}>关闭</button></div>}

      {panel === 'workbench' && <ResearchWorkbenchPanel factorDatasets={factorDatasets.data ?? []} factorPricePreview={factorPricePreview.data ?? []} isLoading={factorPricePreview.isLoading} metrics={metrics.data} models={models.data ?? []} predictions={predictions.data ?? []} schemas={schemas.data ?? []} selectedFactorDatasetId={selectedFactorDatasetId} selectedPredictionId={selectedPredictionId} selectedSignalId={selectedSignalId} signalRecords={signalRecords.data ?? []} signals={signals.data ?? []} onFactorDatasetChange={setSelectedFactorDatasetId} onPredictionChange={setSelectedPredictionId} onSignalChange={setSelectedSignalId} onNavigate={setPanel} />}
      {panel === 'assets' && <AssetsPanel schemas={schemas.data ?? []} models={models.data ?? []} factors={factors.data ?? []} createPending={createMutation.isPending} publishPending={publishMutation.isPending} onCreate={submit} onPublish={(kind, id) => publishMutation.mutate({ kind, id })} />}
      {panel === 'pipeline' && <PipelinePanel publishedFactors={publishedFactors} schemas={publishedSchemas} models={publishedModels} factorDatasets={factorDatasets.data ?? []} predictions={predictions.data ?? []} selectedFactorDatasetId={selectedFactorDatasetId} selectedPredictionId={selectedPredictionId} factorValues={factorValues.data ?? []} metrics={metrics.data} busy={createMutation.isPending || computeMutation.isPending || runMutation.isPending} onFactorDatasetChange={setSelectedFactorDatasetId} onPredictionChange={setSelectedPredictionId} onCompute={payload => computeMutation.mutate(payload)} onCreatePrediction={data => createMutation.mutate({ kind: 'prediction', payload: data })} onRun={(id, data) => runMutation.mutate({ id, payload: data })} />}
      {panel === 'quality' && <PredictionQualityPanel metrics={metrics.data} predictions={predictions.data ?? []} selectedPredictionId={selectedPredictionId} busy={evaluationMutation.isPending} onPredictionChange={setSelectedPredictionId} onSubmitEvaluations={records => evaluationMutation.mutate(records)} />}
      {panel === 'review' && <SignalsPanel schemas={publishedSchemas} policies={policies.data ?? []} predictions={predictions.data ?? []} signals={signals.data ?? []} backtestLinks={backtestLinks.data ?? []} busy={createMutation.isPending || publishMutation.isPending} onCreatePolicy={data => createMutation.mutate({ kind: 'policy', payload: data })} onPublishPolicy={id => publishMutation.mutate({ kind: 'policy', id })} onCreateSignal={data => createMutation.mutate({ kind: 'signal', payload: data })} />}
    </div>
  </main>;
}

function AssetsPanel({ schemas, models, factors, createPending, publishPending, onCreate, onPublish }: {
  schemas: LabelSchema[]; models: ModelVersion[]; factors: FactorDefinition[];
  createPending: boolean; publishPending: boolean; onCreate: (event: FormEvent<HTMLFormElement>, kind: AssetKind, makePayload: (data: FormData) => Record<string, unknown>) => void; onPublish: (kind: 'label' | 'policy' | 'model', id: string) => void;
}) {
  const [modelSchemaId, setModelSchemaId] = useState('');
  const [modelFactorId, setModelFactorId] = useState('');
  const [modelSource, setModelSource] = useState('');
  const publishedSchemas = schemas.filter(item => item.status === 'published');
  const publishedFactors = factors.filter(
    item => item.status === 'published' && item.source_type === 'formula',
  );
  const updateModelSource = (factorId: string, schemaId: string): void => {
    const factor = publishedFactors.find(item => item.factor_definition_id === factorId);
    const schema = publishedSchemas.find(item => item.label_schema_id === schemaId);
    setModelSource(factor ? modelSourceForFactor(factor, schema) : '');
  };
  return <div className="space-y-10">
    <section className="space-y-5"><WorkflowHeader index="01" title="定义预测标签" description="先定义模型最终要输出的标签，并发布为固定版本。" />
      <div className="grid gap-4 xl:grid-cols-[1fr_1.2fr]"><form className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" onSubmit={event => onCreate(event, 'label', data => ({ schema_key: data.get('schema_key'), display_name: data.get('display_name'), labels: String(data.get('labels')).split(';').map(value => { const [label_id, display_name, description] = value.trim().split('|'); return { label_id, display_name, description: description || display_name }; }) }))}><CardTitle icon={CircleDot} title="新建标签池" note="格式：标识|名称|说明；每项用分号分隔" /><div className="mt-4 space-y-3"><Field label="标签池标识"><input required name="schema_key" placeholder="trend_labels" className={inputClassName()} /></Field><Field label="显示名称"><input required name="display_name" placeholder="趋势方向标签" className={inputClassName()} /></Field><Field label="标签定义"><textarea required name="labels" rows={3} defaultValue="UP|上涨|未来走势向上;DOWN|下跌|未来走势向下" className={inputClassName()} /></Field><SubmitButton busy={createPending} label="保存标签池" /></div></form>
      <AssetList title="标签池版本" items={schemas} idKey="label_schema_id" detail={item => `${item.labels.length} 个标签 · ${item.schema_key} v${item.version}`} publishKind="label" onPublish={onPublish} disabled={publishPending} />
      </div>
    </section>
    <section className="space-y-5"><WorkflowHeader index="02" title="定义因子并封装模型" description="先发布因子，再让模型显式绑定该因子版本和标签池。" />
      <FactorLibraryPanel factors={factors} />
      <div className="grid gap-4 xl:grid-cols-[1.2fr_.8fr]"><form className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" onSubmit={event => onCreate(event, 'model', data => ({ model_key: data.get('model_key'), display_name: data.get('display_name'), label_schema_id: modelSchemaId, factor_definition_id: modelFactorId, source_code: modelSource }))}><CardTitle icon={Sparkles} title="新建模型版本" note="选择因子后会生成一致的输入契约，保存后需要发布。" /><div className="mt-4 space-y-3"><div className="grid gap-3 md:grid-cols-2"><Field label="模型标识"><input required name="model_key" placeholder="trend_classifier" className={inputClassName()} /></Field><Field label="显示名称"><input required name="display_name" placeholder="趋势分类器" className={inputClassName()} /></Field><Field label="标签池"><select required value={modelSchemaId} onChange={event => { setModelSchemaId(event.target.value); updateModelSource(modelFactorId, event.target.value); }} className={inputClassName()}><option value="">选择已发布标签池</option>{publishedSchemas.map(item => <option value={item.label_schema_id} key={item.label_schema_id}>{item.display_name} v{item.version}</option>)}</select></Field><Field label="因子版本"><select required value={modelFactorId} onChange={event => { setModelFactorId(event.target.value); updateModelSource(event.target.value, modelSchemaId); }} className={inputClassName()}><option value="">选择已发布因子</option>{publishedFactors.map(item => <option value={item.factor_definition_id} key={item.factor_definition_id}>{item.display_name} v{item.version}</option>)}</select></Field></div><Field label="模型源码"><textarea required name="source_code" rows={10} value={modelSource} onChange={event => setModelSource(event.target.value)} placeholder="先选择标签池和因子版本" className={`${inputClassName()} font-mono text-xs leading-5`} /></Field><SubmitButton busy={createPending} label="校验并保存模型" /></div></form>
      <AssetList title="模型版本" items={models} idKey="model_version_id" detail={item => `${item.model_key} · v${item.version}`} publishKind="model" onPublish={onPublish} disabled={publishPending} /></div>
    </section>
  </div>;
}

function PipelinePanel({ publishedFactors, schemas, models, factorDatasets, predictions, selectedFactorDatasetId, selectedPredictionId, factorValues, metrics, busy, onFactorDatasetChange, onPredictionChange, onCompute, onCreatePrediction, onRun }: {
  publishedFactors: Array<{ factor_definition_id: string; display_name: string; version: number }>; schemas: LabelSchema[]; models: ModelVersion[]; factorDatasets: FactorDataset[]; predictions: PredictionDataset[]; selectedFactorDatasetId: string; selectedPredictionId: string; factorValues: Array<{ factor_time: string; factor_value: number | null; quality_status: string }>; metrics?: Metrics; busy: boolean; onFactorDatasetChange: (value: string) => void; onPredictionChange: (value: string) => void; onCompute: (data: Record<string, unknown>) => void; onCreatePrediction: (data: Record<string, unknown>) => void; onRun: (id: string, data: Record<string, unknown>) => void;
}) {
  const [runId, setRunId] = useState('');
  const [predictionModelId, setPredictionModelId] = useState('');
  const [predictionFactorDatasetId, setPredictionFactorDatasetId] = useState('');
  const selectedPredictionModel = models.find(item => item.model_version_id === predictionModelId);
  const selectedPredictionSchema = schemas.find(
    item => item.label_schema_id === selectedPredictionModel?.label_schema_id,
  );
  const compatibleDatasets = compatibleFactorDatasets(selectedPredictionModel, factorDatasets);
  const selectedRunPrediction = predictions.find(item => item.prediction_dataset_id === runId);
  const selectedRunFactor = factorDatasets.find(
    item => item.factor_value_dataset_id === selectedRunPrediction?.factor_value_dataset_id,
  );
  return <div className="space-y-6"><WorkflowHeader index="03" title="计算、推理、评价" description="先计算已发布因子，再以已发布模型生成预测。选择数据集即可查看运行结果与评价。" />
    <div className="grid gap-5 xl:grid-cols-2"><form className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" onSubmit={event => { event.preventDefault(); const data = new FormData(event.currentTarget); onCompute({ dataset_key: data.get('dataset_key'), display_name: data.get('display_name'), factor_definition_id: data.get('factor_definition_id'), instrument: data.get('instrument'), start_date: data.get('start_date'), end_date: data.get('end_date') }); }}><CardTitle icon={BarChart3} title="计算因子值" note="计算任务直接产出不可变的数据集版本。" /><div className="mt-4 grid gap-3 md:grid-cols-2"><Field label="因子版本"><select required name="factor_definition_id" className={inputClassName()}><option value="">选择已发布因子</option>{publishedFactors.map(item => <option value={item.factor_definition_id} key={item.factor_definition_id}>{item.display_name} v{item.version}</option>)}</select></Field><Field label="股票代码"><input required name="instrument" defaultValue="600519.SH" className={inputClassName()} /></Field><Field label="数据集标识"><input required name="dataset_key" placeholder="momentum_600519" className={inputClassName()} /></Field><Field label="显示名称"><input required name="display_name" placeholder="贵州茅台动量" className={inputClassName()} /></Field><Field label="开始日期"><input required type="date" name="start_date" defaultValue="2025-01-01" className={inputClassName()} /></Field><Field label="结束日期"><input required type="date" name="end_date" defaultValue={today} className={inputClassName()} /></Field><div className="md:col-span-2"><SubmitButton busy={busy} label="计算因子数据集" /></div></div></form>
      <form className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" onSubmit={event => { event.preventDefault(); if (!selectedPredictionModel) return; const data = new FormData(event.currentTarget); onCreatePrediction({ dataset_key: data.get('dataset_key'), display_name: data.get('display_name'), model_version_id: selectedPredictionModel.model_version_id, label_schema_id: selectedPredictionModel.label_schema_id, factor_value_dataset_id: predictionFactorDatasetId, timeframe: '1d' }); }}><CardTitle icon={Play} title="建立预测任务" note="选择模型后自动锁定标签池，只展示兼容的因子值数据集。" /><div className="mt-4 grid gap-3 md:grid-cols-2"><Field label="模型版本"><select required value={predictionModelId} onChange={event => { setPredictionModelId(event.target.value); setPredictionFactorDatasetId(''); }} className={inputClassName()}><option value="">选择已绑定因子的发布模型</option>{models.map(item => <option value={item.model_version_id} key={item.model_version_id}>{item.display_name} v{item.version}</option>)}</select></Field><Field label="标签池（模型锁定）"><div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700">{selectedPredictionSchema ? `${selectedPredictionSchema.display_name} v${selectedPredictionSchema.version}` : '选择模型后自动带出'}</div></Field><div className="md:col-span-2"><Field label="因子值数据集"><select required value={predictionFactorDatasetId} onChange={event => setPredictionFactorDatasetId(event.target.value)} className={inputClassName()}><option value="">{selectedPredictionModel ? '选择兼容的因子数据集' : '请先选择模型'}</option>{compatibleDatasets.map(item => <option value={item.factor_value_dataset_id} key={item.factor_value_dataset_id}>{item.display_name} · {item.instrument} · {item.start_date} 至 {item.end_date}</option>)}</select></Field></div><Field label="预测标识"><input required name="dataset_key" placeholder="trend_600519" className={inputClassName()} /></Field><Field label="显示名称"><input required name="display_name" placeholder="贵州茅台趋势预测" className={inputClassName()} /></Field><div className="md:col-span-2"><SubmitButton busy={busy} label="建立预测数据集" /></div></div></form></div>
    <div className="grid gap-5 xl:grid-cols-2"><article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><CardTitle icon={Play} title="运行预测" note="股票与可运行区间由绑定的因子值数据集确定。" /><div className="mt-4 space-y-3"><select value={runId} onChange={event => setRunId(event.target.value)} className={inputClassName()}><option value="">选择草稿预测数据集</option>{predictions.filter(item => item.status === 'draft' && item.factor_value_dataset_id).map(item => <option key={item.prediction_dataset_id} value={item.prediction_dataset_id}>{item.display_name}</option>)}</select>{selectedRunFactor && <p className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600">绑定数据：{selectedRunFactor.instrument} · {selectedRunFactor.start_date} 至 {selectedRunFactor.end_date}</p>}<form key={runId} onSubmit={event => { event.preventDefault(); const data = new FormData(event.currentTarget); if (runId) onRun(runId, { start_date: data.get('start_date'), end_date: data.get('end_date') }); }} className="grid gap-3 md:grid-cols-[1fr_1fr_auto]"><input required type="date" name="start_date" min={selectedRunFactor?.start_date} max={selectedRunFactor?.end_date} defaultValue={selectedRunFactor?.start_date ?? ''} className={inputClassName()} /><input required type="date" name="end_date" min={selectedRunFactor?.start_date} max={selectedRunFactor?.end_date} defaultValue={selectedRunFactor?.end_date ?? ''} className={inputClassName()} /><button disabled={!runId || !selectedRunFactor || busy} className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">运行</button></form></div></article>
      <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><CardTitle icon={Database} title="预测质量" note="选择已运行的数据集查看已结算评价。" /><select value={selectedPredictionId} onChange={event => onPredictionChange(event.target.value)} className={`mt-4 ${inputClassName()}`}><option value="">选择预测数据集</option>{predictions.map(item => <option key={item.prediction_dataset_id} value={item.prediction_dataset_id}>{item.display_name} · {item.status}</option>)}</select><div className="mt-4"><MetricStrip metrics={metrics} /></div></article></div>
    <div className="grid gap-5 xl:grid-cols-2"><article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><CardTitle icon={FlaskConical} title="因子时序值" note="抽样展示最近计算记录。" /><select value={selectedFactorDatasetId} onChange={event => onFactorDatasetChange(event.target.value)} className={`mt-4 ${inputClassName()}`}><option value="">选择因子数据集</option>{factorDatasets.map(item => <option key={item.factor_value_dataset_id} value={item.factor_value_dataset_id}>{item.display_name} · {item.instrument}</option>)}</select><div className="mt-4 max-h-64 overflow-auto rounded-lg border border-slate-100">{factorValues.length ? factorValues.map(item => <div key={item.factor_time} className="flex justify-between border-b border-slate-100 px-3 py-2 font-mono text-xs last:border-0"><span>{item.factor_time.slice(0, 10)}</span><span>{item.factor_value?.toFixed(5) ?? item.quality_status}</span></div>) : <EmptyState>选择数据集后展示因子时间序列。</EmptyState>}</div></article><article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><CardTitle icon={CheckCircle2} title="标签级评价" note="需要先提交预测真值，才会产生指标。" /><div className="mt-4 space-y-2">{metrics?.labels?.length ? metrics.labels.map(item => <div key={item.label_id} className="grid grid-cols-[1fr_auto_auto] items-center rounded-lg bg-slate-50 px-3 py-2 text-sm"><span className="font-medium">{item.label_id}</span><span className="text-xs text-slate-500">样本 {item.support}</span><span className="font-mono text-xs">F1 {item.f1 == null ? '—' : item.f1.toFixed(3)}</span></div>) : <EmptyState>选择含评价记录的预测数据集。</EmptyState>}</div></article></div>
  </div>;
}

function SignalsPanel({ schemas, policies, predictions, signals, backtestLinks, busy, onCreatePolicy, onPublishPolicy, onCreateSignal }: { schemas: LabelSchema[]; policies: ActionPolicy[]; predictions: PredictionDataset[]; signals: SignalDataset[]; backtestLinks: BacktestLink[]; busy: boolean; onCreatePolicy: (data: Record<string, unknown>) => void; onPublishPolicy: (id: string) => void; onCreateSignal: (data: Record<string, unknown>) => void }) {
  const [schemaId, setSchemaId] = useState('');
  const selectedSchema = schemas.find(item => item.label_schema_id === schemaId);
  const publishedPolicies = policies.filter(item => item.status === 'published');
  const localBacktestUrl = ((import.meta.env.VITE_LOCAL_BACKTEST_WEB_URL as string | undefined) || 'http://localhost:28601').replace(/\/+$/, '');
  const serverBacktestUrl = ((import.meta.env.VITE_SERVER_BACKTEST_WEB_URL as string | undefined) || 'http://192.168.251.1:28601').replace(/\/+$/, '');
  return <div className="space-y-6"><WorkflowHeader index="04" title="映射动作并进入回测" description="先把标签映射为交易动作，再发布标准信号供回测系统使用。" />
    <div className="grid gap-5 xl:grid-cols-[.9fr_1.1fr]"><form className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" onSubmit={event => { event.preventDefault(); const data = new FormData(event.currentTarget); onCreatePolicy({ policy_key: data.get('policy_key'), display_name: data.get('display_name'), label_schema_id: schemaId, mappings: selectedSchema?.labels.reduce<Record<string, string>>((result, label) => ({ ...result, [label.label_id]: data.get(`action_${label.label_id}`) as string }), {}) ?? {} }); }}><CardTitle icon={ArrowRight} title="配置动作策略" note="动作策略必须完整覆盖标签池，保存后需要发布。" /><div className="mt-4 space-y-3"><Field label="标签池"><select required value={schemaId} onChange={event => setSchemaId(event.target.value)} className={inputClassName()}><option value="">选择已发布标签池</option>{schemas.map(item => <option value={item.label_schema_id} key={item.label_schema_id}>{item.display_name} v{item.version}</option>)}</select></Field><Field label="策略标识"><input required name="policy_key" placeholder="trend_action" className={inputClassName()} /></Field><Field label="显示名称"><input required name="display_name" placeholder="趋势交易动作" className={inputClassName()} /></Field>{selectedSchema?.labels.map(label => <Field key={label.label_id} label={`${label.display_name} (${label.label_id})`}><select name={`action_${label.label_id}`} defaultValue="flat" className={inputClassName()}><option value="long">long · 做多</option><option value="short">short · 做空</option><option value="flat">flat · 空仓</option></select></Field>)}<SubmitButton busy={busy} label="保存动作策略" /></div></form>
      <AssetList title="动作策略版本" items={policies} idKey="action_policy_id" detail={item => `${Object.keys(item.mappings).length} 条映射 · ${item.policy_key} v${item.version}`} publishKind="policy" onPublish={(_, id) => onPublishPolicy(id)} disabled={busy} /></div>
    <div className="grid gap-5 xl:grid-cols-[.9fr_1.1fr]"><form className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" onSubmit={event => { event.preventDefault(); const data = new FormData(event.currentTarget); onCreateSignal({ dataset_key: data.get('dataset_key'), display_name: data.get('display_name'), prediction_dataset_id: data.get('prediction_dataset_id'), action_policy_id: data.get('action_policy_id') }); }}><CardTitle icon={Rocket} title="构建信号数据集" note="仅已生成预测和已发布动作策略可参与构建。" /><div className="mt-4 space-y-3"><Field label="预测数据集"><select required name="prediction_dataset_id" className={inputClassName()}><option value="">选择已生成预测</option>{predictions.filter(item => item.status === 'generated' || item.status === 'evaluated').map(item => <option key={item.prediction_dataset_id} value={item.prediction_dataset_id}>{item.display_name} · {item.record_count} 条</option>)}</select></Field><Field label="动作策略"><select required name="action_policy_id" className={inputClassName()}><option value="">选择已发布策略</option>{publishedPolicies.map(item => <option key={item.action_policy_id} value={item.action_policy_id}>{item.display_name} v{item.version}</option>)}</select></Field><Field label="信号标识"><input required name="dataset_key" placeholder="trend_signal_600519" className={inputClassName()} /></Field><Field label="显示名称"><input required name="display_name" placeholder="贵州茅台趋势交易信号" className={inputClassName()} /></Field><SubmitButton busy={busy} label="构建并发布信号" /></div></form>
      <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><CardTitle icon={ChevronRight} title="回测交接状态" note="研究侧只负责版本化与发布，回测侧负责取数、快照与执行。" /><ol className="mt-5 space-y-4">{[['01', '发布信号数据集', '研究中心生成带时间戳与来源哈希的信号。'], ['02', '回测选择研究信号', '在回测系统策略配置中选择“研究信号”数据源。'], ['03', '冻结回测快照', '执行前固定信号版本，保证结果可以回放与审计。']].map(([index, title, text]) => <li key={index} className="flex gap-3"><span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-900 text-xs font-semibold text-white">{index}</span><div><p className="text-sm font-semibold">{title}</p><p className="mt-0.5 text-xs leading-5 text-slate-500">{text}</p></div></li>)}</ol></article></div>
    <section className="rounded-2xl border border-slate-200 bg-white shadow-sm"><div className="flex items-center justify-between border-b border-slate-100 px-5 py-4"><div><h2 className="font-semibold">信号发布台账</h2><p className="mt-1 text-xs text-slate-500">每一行对应一个不可变的研究信号版本。</p></div><span className="text-xs text-slate-500">{signals.length} 个数据集</span></div>{signals.length ? <div className="divide-y divide-slate-100">{signals.map(item => <div key={item.signal_dataset_id} className="grid gap-3 px-5 py-4 md:grid-cols-[1fr_auto_auto_auto] md:items-center"><div><p className="font-medium">{item.display_name}</p><p className="mt-1 font-mono text-xs text-slate-500">{item.dataset_key}</p></div><span className="text-sm text-slate-600">{item.record_count.toLocaleString()} 条</span><span className="text-xs text-slate-500">{String(item.manifest.timeframe ?? '—')}</span><div className="flex gap-2"><a href={`${localBacktestUrl}/?signalDatasetId=${item.signal_dataset_id}`} className="rounded-md border border-teal-200 px-2.5 py-1 text-xs font-semibold text-teal-700 hover:bg-teal-50">本机回测</a><a href={`${serverBacktestUrl}/?signalDatasetId=${item.signal_dataset_id}`} className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50">服务器回测</a></div><StatusPill status={item.status} /></div>)}</div> : <div className="p-5"><EmptyState>先完成预测生成和动作策略发布，再构建首个可回测信号。</EmptyState></div>}</section>
    <section className="rounded-2xl border border-slate-200 bg-white shadow-sm"><div className="flex items-center justify-between border-b border-slate-100 px-5 py-4"><div><h2 className="font-semibold">回测复盘</h2><p className="mt-1 text-xs text-slate-500">展示冻结信号身份与交易绩效摘要；Accuracy、F1 等预测质量请在“预测质量”查看。</p></div><span className="text-xs text-slate-500">{backtestLinks.length} 条结果</span></div>{backtestLinks.length ? <div className="divide-y divide-slate-100">{backtestLinks.map(item => <div key={`${item.backtest_instance_id}:${item.backtest_run_id}`} className="grid gap-3 px-5 py-4 md:grid-cols-[auto_minmax(0,1fr)_minmax(170px,.8fr)_auto] md:items-center"><span className={`w-fit rounded-full px-2 py-1 text-xs font-semibold ${item.backtest_instance_id === 'server' ? 'bg-indigo-100 text-indigo-700' : 'bg-slate-100 text-slate-700'}`}>{item.backtest_instance_id === 'server' ? '服务器' : item.backtest_instance_id === 'local' ? '本机' : item.backtest_instance_id}</span><div className="min-w-0"><p className="truncate text-sm font-medium">{item.signal_dataset_name ?? item.signal_dataset_id}</p><p className="mt-1 truncate font-mono text-[11px] text-slate-500">任务 {item.backtest_run_id}</p><p className="mt-1 truncate font-mono text-[11px] text-slate-500">快照 {item.snapshot_hash.slice(0, 16)}…</p></div><PerformanceSummary summary={item.performance_summary} /><div className="space-y-2 md:text-right"><StatusPill status={item.status} /><p className="text-xs text-slate-500">{new Date(item.updated_at).toLocaleString()}</p></div></div>)}</div> : <div className="p-5"><EmptyState>尚未收到正式服务器的研究信号回测结果。</EmptyState></div>}</section>
  </div>;
}

function PerformanceSummary({ summary }: { summary: Record<string, unknown> }) {
  const labels: Record<string, string> = { total_return: '收益', totalReturn: '收益', max_drawdown: '最大回撤', maxDrawdown: '最大回撤', sharpe: '夏普', sharpe_ratio: '夏普', trade_count: '交易次数', tradeCount: '交易次数' };
  const entries = Object.entries(summary).filter(([, value]) => typeof value === 'number' || typeof value === 'string').slice(0, 3);
  if (!entries.length) return <p className="text-xs text-slate-500">尚无绩效摘要</p>;
  return <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-600">{entries.map(([key, value]) => <span key={key}><b className="font-medium text-slate-800">{labels[key] ?? key}</b> {String(value)}</span>)}</div>;
}

function WorkflowHeader({ index, title, description }: { index: string; title: string; description: string }) {
  return <div className="flex gap-4"><span className="font-mono text-sm font-semibold text-teal-700">{index}</span><div><h2 className="text-xl font-semibold tracking-tight">{title}</h2><p className="mt-1 text-sm text-slate-500">{description}</p></div></div>;
}

function CardTitle({ icon: Icon, title, note }: { icon: typeof Sparkles; title: string; note: string }) {
  return <div className="flex gap-3"><span className="rounded-lg bg-teal-50 p-2 text-teal-700"><Icon size={17} /></span><div><h3 className="font-semibold">{title}</h3><p className="mt-0.5 text-xs leading-5 text-slate-500">{note}</p></div></div>;
}

function SubmitButton({ busy, label }: { busy: boolean; label: string }) {
  return <button disabled={busy} className="w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50">{busy ? '处理中…' : label}</button>;
}

function AssetList<T extends Record<string, unknown>>({ title, items, idKey, detail, publishKind, onPublish, disabled }: { title: string; items: T[]; idKey: keyof T; detail: (item: T) => string; publishKind: 'label' | 'policy' | 'model'; onPublish: (kind: 'label' | 'policy' | 'model', id: string) => void; disabled: boolean }) {
  return <section className="rounded-2xl border border-slate-200 bg-white shadow-sm"><div className="border-b border-slate-100 px-5 py-3"><h3 className="text-sm font-semibold">{title}</h3></div>{items.length ? <div className="divide-y divide-slate-100">{items.map(item => <div key={String(item[idKey])} className="flex items-center gap-3 px-5 py-3"><div className="min-w-0 flex-1"><p className="truncate text-sm font-medium">{String(item.display_name)}</p><p className="mt-0.5 truncate text-xs text-slate-500">{detail(item)}</p></div><StatusPill status={String(item.status)} />{canPublishAsset(String(item.status)) && <button disabled={disabled} onClick={() => onPublish(publishKind, String(item[idKey]))} className="rounded-md border border-slate-200 px-2.5 py-1 text-xs font-semibold text-slate-700 hover:border-teal-400 hover:text-teal-700 disabled:opacity-50">发布</button>}</div>)}</div> : <div className="p-4"><EmptyState>尚无版本，使用上方表单创建首个版本。</EmptyState></div>}</section>;
}
