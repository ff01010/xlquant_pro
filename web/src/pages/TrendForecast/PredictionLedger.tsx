import { CheckCircle2, Clock3, History } from 'lucide-react';
import type { TrendLedger } from './types';

type PredictionLedgerProps = {
  ledger?: TrendLedger;
  isLoading: boolean;
  isError: boolean;
};

function formatConfidence(value: number | null | undefined): string {
  return typeof value === 'number' ? `${(value * 100).toFixed(0)}% 置信度` : '置信度未记录';
}

function formatReturn(value: number): string {
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`;
}

function formatCreatedAt(value: string | null | undefined): string {
  if (!value) return '生成时间未记录';
  return `冻结预测 · ${value.replace('T', ' ').slice(0, 16)}`;
}

export function PredictionLedger({ ledger, isLoading, isError }: PredictionLedgerProps) {
  if (isLoading) return <section className="trend-card trend-ledger-state">正在读取历史预测账本…</section>;
  if (isError) return <section className="trend-card trend-ledger-state trend-state-error">预测账本暂不可用，不影响当前研究结果。</section>;

  const entries = ledger?.items ?? [];
  return (
    <section className="trend-card trend-ledger-card">
      <div className="trend-ledger-header">
        <div>
          <p>本地审计账本</p>
          <h3><History size={18} /> 历史预测账本</h3>
        </div>
        <span>预测快照与事实结算</span>
      </div>
      {!entries.length ? <div className="trend-empty-inline">当前标的尚无真实模型预测记录。预测任务写入本地库后，账本会按目标交易日自动展示。</div> : (
        <div className="trend-ledger-list">
          {entries.map((entry) => <article className="trend-ledger-row" key={entry.id}>
            <div className="trend-ledger-date"><b>{entry.target_date ?? '待定'}</b><span>目标交易日</span></div>
            <div className="trend-ledger-prediction">
              <span>{formatCreatedAt(entry.prediction.created_at)}</span>
              <strong>{entry.prediction.label ?? '预测标签未记录'}</strong>
              <small>{formatConfidence(entry.prediction.confidence)}</small>
              <code>模型 {entry.prediction.model_version ?? '—'} · 特征 {entry.prediction.feature_version ?? '—'}</code>
              <code>快照 {entry.prediction.event_hash}</code>
            </div>
            <div className="trend-ledger-settlement">
              {entry.settlement ? <><span><CheckCircle2 size={14} /> 事实结算 · {entry.settlement.settled_at}</span><strong className={entry.settlement.return_percent >= 0 ? 'trend-up' : 'trend-down'}>{entry.settlement.actual_label} · {formatReturn(entry.settlement.return_percent)}</strong></> : <><span><Clock3 size={14} /> 事实结算</span><strong>等待目标日收盘</strong></>}
            </div>
          </article>)}
        </div>
      )}
    </section>
  );
}
