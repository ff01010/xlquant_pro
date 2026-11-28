import { AlertTriangle, CheckCircle2, GitCompareArrows, Layers3, Sparkles } from 'lucide-react';
import type { AgentForecastAssessment, TrendForecastSnapshot } from './types';

type ForecastSnapshotPanelProps = {
  assessment?: AgentForecastAssessment | null;
  snapshot?: TrendForecastSnapshot | null;
  isLoading: boolean;
  isError: boolean;
};

function formatProbability(value: number): string {
  return `${(value * 100).toFixed(0)}%`;
}

function formatDateTime(value: string): string {
  return value.replace('T', ' ').replace('+08:00', '').slice(0, 16);
}

function regimeLabel(value: string): string {
  return ({ bull: '偏多', range: '震荡', bear: '偏空' } as Record<string, string>)[value] ?? '震荡';
}

function confidenceLabel(value: string): string {
  return ({ low: '低', medium: '中', high: '高' } as Record<string, string>)[value] ?? '低';
}

function modeLabel(value: string): string {
  return ({
    aligned_bull: '多头一致',
    aligned_bear: '空头一致',
    both_sides_or_observe: '双向应对或观望',
  } as Record<string, string>)[value] ?? value;
}

function ComponentOutputs({ snapshot }: { snapshot: TrendForecastSnapshot }) {
  const { analog, logistic_6f: logistic, wavelet } = snapshot.components;
  const versions = snapshot.model_versions;
  return <div className="trend-snapshot-component-grid">
    <article><span>小波趋势模型 · {versions.wavelet}</span><b>{regimeLabel(wavelet.label)}</b><small>{wavelet.target} · {wavelet.score.toFixed(2)}</small></article>
    <article><span>历史相似日 · {versions.analog}</span><b>涨平跌概率</b><small>涨 {formatProbability(analog.up)} · 平 {formatProbability(analog.flat)} · 跌 {formatProbability(analog.down)}</small></article>
    <article><span>逻辑回归六因子 · {versions.logistic_6f}</span><b>开收方向概率</b><small>涨 {formatProbability(logistic.up)} · 跌 {formatProbability(logistic.down)}</small></article>
  </div>;
}

function slotLabel(value: AgentForecastAssessment['run_slot']): string {
  return ({ PREOPEN: '开盘前预测', MIDDAY: '午间预测', POSTCLOSE: '收盘后预测' } as Record<string, string>)[value];
}

function AgentConclusionPanel({ assessment }: { assessment: AgentForecastAssessment | null | undefined }) {
  if (!assessment) return <article className="trend-card trend-forecast-snapshot"><div className="trend-card-title"><span><Sparkles size={17} /> 研究结论</span><small>项目 Agent</small></div><div className="trend-forecast-empty"><AlertTriangle size={20} /><div><b>等待项目 Agent 写入预测</b><p>自动化完成后，页面会在此展示今日午后的综合预测。</p></div></div></article>;
  if (assessment.status !== 'completed' || !assessment.conclusion) {
    return <article className="trend-card trend-forecast-snapshot trend-snapshot-state trend-state-error"><div className="trend-card-title"><span><Sparkles size={17} /> 研究结论</span><small>项目 Agent</small></div><p>{assessment.error_reason ?? '综合预测暂不可用。'}</p></article>;
  }
  const conclusion = assessment.conclusion;
  return <article className="trend-card trend-forecast-snapshot">
    <div className="trend-card-title"><span><Sparkles size={17} /> 研究结论</span><small>{assessment.target_date} · {slotLabel(assessment.run_slot)}</small></div>
    <div className="trend-snapshot-summary">
      <div><span>最终状态</span><strong>{regimeLabel(conclusion.research_view.regime)}</strong><small>置信度 {confidenceLabel(conclusion.research_view.confidence)}</small></div>
      <div className={conclusion.production_status.ready ? 'trend-snapshot-ready' : 'trend-snapshot-shadow'}>{conclusion.production_status.ready ? <CheckCircle2 size={15} /> : <AlertTriangle size={15} />}<span>{conclusion.production_status.ready ? '正式可用' : '审慎参考'}</span><small>{conclusion.production_status.reason}</small></div>
    </div>
    <div className="trend-snapshot-probabilities">
      {[['多头', conclusion.research_view.bull, 'bull'], ['拉锯', conclusion.research_view.range, 'range'], ['空头', conclusion.research_view.bear, 'bear']].map(([label, value, key]) => <div key={key}><span>{label}</span><b>{formatProbability(value as number)}</b></div>)}
    </div>
    <div className="trend-snapshot-meta"><span>预测基准 {formatDateTime(conclusion.as_of)}</span><span>数据截止 {conclusion.data_cutoff}</span><span>范围 {conclusion.forecast_scope}</span></div>
    <div className="trend-snapshot-status"><span><GitCompareArrows size={14} /> {conclusion.research_view.conflict ? '证据存在冲突' : '证据方向一致'}</span><span><Layers3 size={14} /> {modeLabel(conclusion.research_view.mode)}</span></div>
    <div className="trend-snapshot-component-grid">{conclusion.evidence.map((item) => <article key={item.title}><span>{item.title}</span><b>{item.conclusion}</b><small>{item.detail}</small></article>)}</div>
    <div className="trend-snapshot-quality"><span>数据覆盖 {formatProbability(conclusion.quality.coverage)} · {conclusion.quality.fresh ? '数据新鲜' : '数据待更新'}</span>{conclusion.quality.warnings.map((warning) => <small key={warning}>{warning}</small>)}</div>
  </article>;
}

export function ForecastSnapshotPanel({ assessment, snapshot, isLoading, isError }: ForecastSnapshotPanelProps) {
  if (assessment || isLoading || isError) {
    if (isLoading && !assessment) return <article className="trend-card trend-forecast-snapshot trend-snapshot-state">正在读取项目预测…</article>;
    if (isError && !assessment) return <article className="trend-card trend-forecast-snapshot trend-snapshot-state trend-state-error">项目预测暂不可用，不展示推断结果。</article>;
    return <AgentConclusionPanel assessment={assessment} />;
  }
  if (!snapshot) return <AgentConclusionPanel assessment={assessment} />;

  const { production_status: production, quality, research_view: view } = snapshot;
  return <article className="trend-card trend-forecast-snapshot">
    <div className="trend-card-title"><span><Sparkles size={17} /> 研究结论</span><small>{snapshot.target_date} · 开盘至收盘</small></div>
    <div className="trend-snapshot-summary">
      <div><span>最终状态</span><strong>{regimeLabel(view.regime)}</strong><small>置信度 {confidenceLabel(view.confidence)}</small></div>
      <div className={production.ready ? 'trend-snapshot-ready' : 'trend-snapshot-shadow'}>{production.ready ? <CheckCircle2 size={15} /> : <AlertTriangle size={15} />}<span>{production.ready ? '正式可用' : '影子验证'}</span><small>{production.reason}</small></div>
    </div>
    <div className="trend-snapshot-probabilities">
      {[['多头', view.bull, 'bull'], ['拉锯', view.range, 'range'], ['空头', view.bear, 'bear']].map(([label, value, key]) => <div key={key}><span>{label}</span><b>{formatProbability(value as number)}</b></div>)}
    </div>
    <div className="trend-snapshot-meta"><span>预测基准 {formatDateTime(snapshot.as_of)}</span><span>数据截止 {snapshot.data_cutoff}</span><span>范围 {snapshot.forecast_scope}</span></div>
    <div className="trend-snapshot-status"><span><GitCompareArrows size={14} /> {view.conflict ? '组件结论存在冲突' : '组件结论方向一致'}</span><span><Layers3 size={14} /> {modeLabel(view.mode)}</span></div>
    <ComponentOutputs snapshot={snapshot} />
    <div className="trend-snapshot-quality"><span>数据覆盖 {formatProbability(quality.coverage)} · {quality.fresh ? '数据新鲜' : '数据待更新'}</span>{quality.warnings.map((warning) => <small key={warning}>{warning}</small>)}</div>
  </article>;
}
