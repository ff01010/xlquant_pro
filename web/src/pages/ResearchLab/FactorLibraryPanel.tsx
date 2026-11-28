import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Archive, Box, Braces, Check, ChevronRight, Code2, FileArchive,
  Hash, Search, UploadCloud, X,
} from 'lucide-react';

import { queryKeys } from '@/lib/queryKeys';
import {
  archiveFactorDefinition,
  type FactorDefinition,
  type FactorImportBatch,
  type FactorImportPayload,
  getFactorImportBatches,
  importFactorBatch,
  importSingleFactor,
  publishFactorDefinition,
} from './workbenchApi';

type SourceFilter = 'all' | 'formula' | 'python';
type StatusFilter = 'all' | 'draft' | 'published' | 'archived';

const inputClass = 'w-full border border-slate-300 bg-white px-3 py-2 text-sm outline-none transition focus:border-emerald-600 focus:ring-2 focus:ring-emerald-100';

export default function FactorLibraryPanel({ factors }: { factors: FactorDefinition[] }) {
  const client = useQueryClient();
  const [mode, setMode] = useState<'single' | 'batch'>('single');
  const [query, setQuery] = useState('');
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>('all');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [selected, setSelected] = useState<FactorDefinition | null>(null);
  const [notice, setNotice] = useState('');
  const [uploadProgress, setUploadProgress] = useState(0);
  const [latestBatch, setLatestBatch] = useState<FactorImportBatch | null>(null);
  const imports = useQuery({
    queryKey: queryKeys.research.factorImports(),
    queryFn: getFactorImportBatches,
  });

  const refresh = async (): Promise<void> => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.research.factors() }),
      client.invalidateQueries({ queryKey: queryKeys.research.factorImports() }),
    ]);
  };
  const singleMutation = useMutation({
    mutationFn: importSingleFactor,
    onSuccess: async result => {
      setNotice(result.item.status === 'duplicate' ? '相同因子版本已存在，已关联原版本。' : '因子已导入为草稿版本。');
      await refresh();
    },
    onError: error => setNotice(errorMessage(error)),
  });
  const batchMutation = useMutation({
    mutationFn: (file: File) => importFactorBatch(file, setUploadProgress),
    onSuccess: async result => {
      setLatestBatch(result);
      setNotice(`批次处理完成：导入 ${result.imported_count}，重复 ${result.duplicate_count}，失败 ${result.failed_count}。`);
      await refresh();
    },
    onError: error => setNotice(errorMessage(error)),
    onSettled: () => setUploadProgress(0),
  });
  const statusMutation = useMutation({
    mutationFn: ({ action, id }: { action: 'publish' | 'archive'; id: string }) => (
      action === 'publish' ? publishFactorDefinition(id) : archiveFactorDefinition(id)
    ),
    onSuccess: async () => {
      setSelected(null);
      setNotice('因子状态已更新。');
      await refresh();
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const visibleFactors = useMemo(() => factors.filter(factor => {
    const text = `${factor.display_name} ${factor.factor_key} ${factor.tags.join(' ')}`.toLowerCase();
    return text.includes(query.trim().toLowerCase())
      && (sourceFilter === 'all' || factor.source_type === sourceFilter)
      && (statusFilter === 'all' || factor.status === statusFilter);
  }), [factors, query, sourceFilter, statusFilter]);

  return (
    <section className="space-y-5">
      <div className="grid overflow-hidden border border-slate-300 bg-[#f7f7f2] shadow-[0_18px_45px_rgba(15,23,42,.08)] xl:grid-cols-[420px_1fr]">
        <aside className="border-b border-slate-300 bg-[#172019] text-white xl:border-b-0 xl:border-r">
          <div className="border-b border-white/10 px-5 py-5">
            <p className="font-mono text-[10px] uppercase tracking-[.28em] text-emerald-300">Factor intake</p>
            <h3 className="mt-2 text-xl font-semibold">导入因子资产</h3>
            <p className="mt-2 text-xs leading-5 text-slate-300">源码只做静态检查，不会在导入请求中执行。</p>
          </div>
          <div className="grid grid-cols-2 border-b border-white/10">
            <ModeButton active={mode === 'single'} onClick={() => setMode('single')} icon={Code2} label="单个导入" />
            <ModeButton active={mode === 'batch'} onClick={() => setMode('batch')} icon={FileArchive} label="批量 ZIP" />
          </div>
          <div className="p-5">
            {mode === 'single'
              ? <SingleImportForm busy={singleMutation.isPending} onSubmit={payload => singleMutation.mutate(payload)} />
              : <BatchImportForm busy={batchMutation.isPending} progress={uploadProgress} onSubmit={file => batchMutation.mutate(file)} />}
          </div>
        </aside>

        <div className="min-w-0">
          <div className="border-b border-slate-300 bg-white px-5 py-4">
            <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
              <div>
                <p className="font-mono text-[10px] uppercase tracking-[.24em] text-emerald-700">Immutable factor versions</p>
                <h3 className="mt-1 text-lg font-semibold text-slate-950">因子组件库 <span className="font-mono text-sm font-normal text-slate-400">/{factors.length}</span></h3>
              </div>
              <div className="flex flex-wrap gap-2">
                <label className="relative min-w-56 flex-1 lg:flex-none">
                  <Search className="absolute left-3 top-2.5 text-slate-400" size={15} />
                  <input value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索名称、标识或标签" className={`${inputClass} pl-9`} />
                </label>
                <FilterSelect value={sourceFilter} onChange={value => setSourceFilter(value as SourceFilter)} options={[['all', '全部类型'], ['formula', '公式'], ['python', 'Python']]} />
                <FilterSelect value={statusFilter} onChange={value => setStatusFilter(value as StatusFilter)} options={[['all', '全部状态'], ['draft', '草稿'], ['published', '已发布'], ['archived', '已归档']]} />
              </div>
            </div>
          </div>
          {notice && <div className="flex items-center justify-between border-b border-emerald-200 bg-emerald-50 px-5 py-3 text-xs text-emerald-900"><span>{notice}</span><button type="button" onClick={() => setNotice('')}><X size={14} /></button></div>}
          <div className="grid bg-[#f7f7f2] sm:grid-cols-2 2xl:grid-cols-3">
            {visibleFactors.map(factor => <FactorCard key={factor.factor_definition_id} factor={factor} onOpen={() => setSelected(factor)} />)}
          </div>
          {!visibleFactors.length && <div className="grid min-h-72 place-items-center bg-[#f7f7f2] p-8 text-center"><div><Box className="mx-auto text-slate-400" size={30} /><p className="mt-3 text-sm font-semibold text-slate-700">没有匹配的因子版本</p><p className="mt-1 text-xs text-slate-500">导入新因子或调整筛选条件。</p></div></div>}
        </div>
      </div>

      <ImportLedger batches={imports.data ?? []} latest={latestBatch} />
      {selected && <FactorDrawer factor={selected} busy={statusMutation.isPending} onClose={() => setSelected(null)} onAction={action => statusMutation.mutate({ action, id: selected.factor_definition_id })} />}
    </section>
  );
}

function SingleImportForm({ busy, onSubmit }: { busy: boolean; onSubmit: (payload: FactorImportPayload) => void }) {
  const [sourceType, setSourceType] = useState<'formula' | 'python'>('formula');
  const submit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const requiredWindow = Number(data.get('required_window'));
    const fields = String(data.get('inputs') ?? '').split(',').map(value => value.trim()).filter(Boolean);
    onSubmit({
      factor_key: String(data.get('factor_key')),
      display_name: String(data.get('display_name')),
      description: String(data.get('description') ?? ''),
      tags: String(data.get('tags') ?? '').split(',').map(value => value.trim()).filter(Boolean),
      source_type: sourceType,
      source_code: String(data.get('source_code')),
      required_window: requiredWindow,
      timeframe: '1d',
      input_contract: { fields, timeframe: '1d', requiredWindow },
      parameter_schema: {},
      output_contract: { type: 'number', frequency: '1d' },
      runtime_id: 'research-factor-v1',
      visibility: 'team',
    });
  };
  return (
    <form className="space-y-3" onSubmit={submit}>
      <div className="grid grid-cols-2 gap-2">
        <DarkField label="因子标识"><input required name="factor_key" placeholder="momentum_20" className={inputClass} /></DarkField>
        <DarkField label="显示名称"><input required name="display_name" placeholder="20日动量" className={inputClass} /></DarkField>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <DarkField label="源码类型"><select value={sourceType} onChange={event => setSourceType(event.target.value as 'formula' | 'python')} className={inputClass}><option value="formula">受控公式</option><option value="python">Python</option></select></DarkField>
        <DarkField label="历史窗口"><input required type="number" min={1} max={5000} name="required_window" defaultValue={21} className={inputClass} /></DarkField>
      </div>
      <DarkField label="输入字段"><input required name="inputs" defaultValue="close" placeholder="close, volume" className={inputClass} /></DarkField>
      <DarkField label="标签"><input name="tags" placeholder="动量, 趋势" className={inputClass} /></DarkField>
      <DarkField label="说明"><textarea name="description" rows={2} placeholder="说明因子经济含义与适用范围" className={inputClass} /></DarkField>
      <DarkField label={sourceType === 'formula' ? '因子公式' : 'Python 源码'}>
        <textarea required name="source_code" rows={sourceType === 'formula' ? 3 : 9} defaultValue={sourceType === 'formula' ? 'RET(close, 20)' : 'def compute(inputs, params):\n  return inputs["close"].pct_change(20)'} className={`${inputClass} font-mono text-xs leading-5`} />
      </DarkField>
      <button disabled={busy} className="flex w-full items-center justify-center gap-2 bg-emerald-300 px-4 py-2.5 text-sm font-bold text-[#101713] transition hover:bg-white disabled:opacity-50"><Check size={16} />{busy ? '正在校验…' : '校验并保存草稿'}</button>
    </form>
  );
}

function BatchImportForm({ busy, progress, onSubmit }: { busy: boolean; progress: number; onSubmit: (file: File) => void }) {
  const [file, setFile] = useState<File | null>(null);
  return (
    <div className="space-y-4">
      <label className="grid min-h-52 cursor-pointer place-items-center border border-dashed border-emerald-300/50 bg-emerald-300/5 p-6 text-center transition hover:bg-emerald-300/10">
        <input type="file" accept=".zip,application/zip" className="sr-only" onChange={event => setFile(event.target.files?.[0] ?? null)} />
        <div><UploadCloud className="mx-auto text-emerald-300" size={34} strokeWidth={1.4} /><p className="mt-4 text-sm font-semibold">{file?.name ?? '选择因子 ZIP 压缩包'}</p><p className="mt-2 text-xs leading-5 text-slate-400">根目录包含 manifest.json<br />最多 100 个因子，压缩包不超过 20 MB</p></div>
      </label>
      {busy && <div className="h-1 overflow-hidden bg-white/10"><div className="h-full bg-emerald-300 transition-all" style={{ width: `${progress}%` }} /></div>}
      <button type="button" disabled={!file || busy} onClick={() => file && onSubmit(file)} className="w-full bg-emerald-300 px-4 py-2.5 text-sm font-bold text-[#101713] transition hover:bg-white disabled:opacity-40">{busy ? `上传中 ${progress}%` : '开始批量导入'}</button>
    </div>
  );
}

function FactorCard({ factor, onOpen }: { factor: FactorDefinition; onOpen: () => void }) {
  return (
    <button type="button" onClick={onOpen} className="group min-h-52 border-b border-r border-slate-300 bg-[#f7f7f2] p-5 text-left transition hover:bg-white">
      <div className="flex items-start justify-between gap-3">
        <span className={`grid h-9 w-9 place-items-center border ${factor.source_type === 'python' ? 'border-blue-300 bg-blue-50 text-blue-700' : 'border-emerald-300 bg-emerald-50 text-emerald-700'}`}>{factor.source_type === 'python' ? <Code2 size={17} /> : <Braces size={17} />}</span>
        <StatusBadge status={factor.status} />
      </div>
      <p className="mt-6 text-base font-semibold text-slate-950">{factor.display_name}</p>
      <p className="mt-1 truncate font-mono text-[11px] text-slate-500">{factor.factor_key} / v{factor.version}</p>
      <div className="mt-5 flex flex-wrap gap-1.5 text-[10px] uppercase tracking-wide text-slate-600"><span className="border border-slate-300 px-2 py-1">{factor.source_type}</span><span className="border border-slate-300 px-2 py-1">{factor.timeframe}</span><span className="border border-slate-300 px-2 py-1">窗口 {factor.required_window}</span></div>
      <div className="mt-5 flex items-center justify-between border-t border-slate-300 pt-3 text-xs text-slate-500"><span>{factor.tags.slice(0, 2).join(' · ') || '未设置标签'}</span><ChevronRight size={15} className="transition group-hover:translate-x-1 group-hover:text-emerald-700" /></div>
    </button>
  );
}

function FactorDrawer({ factor, busy, onClose, onAction }: { factor: FactorDefinition; busy: boolean; onClose: () => void; onAction: (action: 'publish' | 'archive') => void }) {
  return (
    <div className="fixed inset-0 z-[70] flex justify-end bg-slate-950/45 backdrop-blur-[2px]" onMouseDown={onClose}>
      <aside className="h-full w-full max-w-2xl overflow-y-auto bg-[#f7f7f2] shadow-2xl" onMouseDown={event => event.stopPropagation()}>
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-slate-300 bg-[#172019] px-6 py-4 text-white"><div><p className="font-mono text-[10px] uppercase tracking-[.25em] text-emerald-300">Factor version</p><h3 className="mt-1 text-lg font-semibold">{factor.display_name} · v{factor.version}</h3></div><button type="button" onClick={onClose} className="p-2 text-slate-300 hover:text-white"><X size={20} /></button></div>
        <div className="space-y-7 p-6">
          <div className="grid gap-px bg-slate-300 sm:grid-cols-3"><DetailMetric label="标识" value={factor.factor_key} /><DetailMetric label="类型" value={factor.source_type} /><DetailMetric label="状态" value={factor.status} /></div>
          <DetailSection title="资产说明"><p className="text-sm leading-7 text-slate-700">{factor.description || '未填写说明。'}</p></DetailSection>
          <DetailSection title="输入契约"><CodeBlock value={JSON.stringify(factor.input_contract, null, 2)} /></DetailSection>
          <DetailSection title="源码"><CodeBlock value={factor.source_code ?? factor.formula ?? ''} /></DetailSection>
          <DetailSection title="校验报告"><CodeBlock value={JSON.stringify(factor.validation_report, null, 2)} /></DetailSection>
          <div className="flex gap-3 border-t border-slate-300 pt-5">
            {factor.status === 'draft' && <button disabled={busy} onClick={() => onAction('publish')} className="bg-emerald-700 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-800 disabled:opacity-50">发布版本</button>}
            {factor.status !== 'archived' && <button disabled={busy} onClick={() => onAction('archive')} className="inline-flex items-center gap-2 border border-slate-400 px-4 py-2 text-sm font-semibold text-slate-700 hover:border-rose-500 hover:text-rose-700 disabled:opacity-50"><Archive size={15} />归档</button>}
          </div>
        </div>
      </aside>
    </div>
  );
}

function ImportLedger({ batches, latest }: { batches: FactorImportBatch[]; latest: FactorImportBatch | null }) {
  const visible = latest ? [latest, ...batches.filter(item => item.import_batch_id !== latest.import_batch_id)] : batches;
  if (!visible.length) return null;
  return <section className="border border-slate-300 bg-white"><div className="flex items-center justify-between border-b border-slate-300 px-5 py-4"><div><p className="font-mono text-[10px] uppercase tracking-[.24em] text-slate-500">Import ledger</p><h3 className="mt-1 text-sm font-semibold">最近导入批次</h3></div><Hash size={17} className="text-slate-400" /></div><div className="divide-y divide-slate-200">{visible.slice(0, 5).map(batch => <div key={batch.import_batch_id} className="grid gap-3 px-5 py-3 text-xs md:grid-cols-[1fr_auto_auto_auto] md:items-center"><div className="min-w-0"><p className="truncate font-semibold text-slate-800">{batch.filename}</p><p className="mt-1 truncate font-mono text-[10px] text-slate-400">{batch.archive_hash}</p></div><span className="text-emerald-700">导入 {batch.imported_count}</span><span className="text-slate-500">重复 {batch.duplicate_count}</span><span className={batch.failed_count ? 'text-rose-700' : 'text-slate-500'}>失败 {batch.failed_count}</span>{batch.items.filter(item => item.error_message).map(item => <p key={`${batch.import_batch_id}:${item.item_index}`} className="md:col-span-4 rounded-sm bg-rose-50 px-3 py-2 text-rose-800">{item.factor_key ?? `第 ${item.item_index + 1} 项`}：{item.error_message}</p>)}</div>)}</div></section>;
}

function ModeButton({ active, onClick, icon: Icon, label }: { active: boolean; onClick: () => void; icon: typeof Code2; label: string }) { return <button type="button" onClick={onClick} className={`flex items-center justify-center gap-2 px-3 py-3 text-xs font-semibold transition ${active ? 'bg-emerald-300 text-[#101713]' : 'text-slate-300 hover:bg-white/5 hover:text-white'}`}><Icon size={15} />{label}</button>; }
function DarkField({ label, children }: { label: string; children: React.ReactNode }) { return <label className="block space-y-1.5 text-[11px] font-medium text-slate-300"><span>{label}</span>{children}</label>; }
function StatusBadge({ status }: { status: string }) { const style = status === 'published' ? 'border-emerald-300 bg-emerald-50 text-emerald-800' : status === 'archived' ? 'border-slate-300 bg-slate-100 text-slate-500' : 'border-amber-300 bg-amber-50 text-amber-800'; return <span className={`border px-2 py-1 font-mono text-[9px] uppercase tracking-wider ${style}`}>{status}</span>; }
function FilterSelect({ value, onChange, options }: { value: string; onChange: (value: string) => void; options: Array<[string, string]> }) { return <select value={value} onChange={event => onChange(event.target.value)} className={inputClass}>{options.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>; }
function DetailMetric({ label, value }: { label: string; value: string }) { return <div className="bg-white p-4"><p className="text-[10px] uppercase tracking-wider text-slate-400">{label}</p><p className="mt-2 break-all font-mono text-xs text-slate-800">{value}</p></div>; }
function DetailSection({ title, children }: { title: string; children: React.ReactNode }) { return <section><h4 className="mb-2 text-xs font-bold uppercase tracking-[.18em] text-slate-500">{title}</h4>{children}</section>; }
function CodeBlock({ value }: { value: string }) { return <pre className="max-h-80 overflow-auto border border-slate-300 bg-[#111814] p-4 font-mono text-xs leading-6 text-emerald-100">{value}</pre>; }
function errorMessage(error: unknown): string { if (error && typeof error === 'object' && 'response' in error) { const response = error.response as { data?: { detail?: string } }; return response.data?.detail ?? '请求未完成。'; } return '请求未完成，请检查网络与登录状态。'; }
