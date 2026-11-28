import React from 'react';
import { X, Loader2 } from 'lucide-react';
import {
  PerformanceBarChart,
  AnalystRatingsChart,
  QuarterlyRevenueChart,
  MarginsChart,
  EarningsSurpriseChart,
  CashFlowChart,
  RevenueBreakdownChart,
} from '../../ChatAgent/components/charts/MarketDataCharts';
import './CompanyOverviewPanel.css';

const GREEN = 'var(--color-profit)';
const RED = 'var(--color-loss)';
const TEXT_COLOR = 'var(--color-text-secondary)';

interface QuoteData {
  price?: number;
  change?: number;
  changePct?: number;
  open?: number;
  previousClose?: number;
  dayLow?: number;
  dayHigh?: number;
  yearLow?: number;
  yearHigh?: number;
  volume?: number;
  marketCap?: number;
  pe?: number;
  eps?: number;
}

// TODO: type properly once MarketDataCharts exports its prop types
interface OverviewData {
  symbol?: string;
  name?: string;
  quote?: QuoteData;
  performance?: unknown;
  analystRatings?: unknown;
  quarterlyFundamentals?: unknown;
  earningsSurprises?: unknown;
  cashFlow?: unknown;
  revenueByProduct?: unknown;
  revenueByGeo?: unknown;
  [key: string]: unknown;
}

interface QuoteStatProps {
  label: string;
  value: string;
}

interface QuoteSummaryProps {
  data: OverviewData;
}

interface CompanyOverviewPanelProps {
  symbol: string;
  visible: boolean;
  onClose: () => void;
  data: OverviewData | null;
  loading: boolean;
}

const formatNumber = (num: number | null | undefined): string => {
    if (num == null) return '暂无';
    if (Math.abs(num) >= 1e12) return `¥${(num / 1e12).toFixed(2)}万亿`;
  if (Math.abs(num) >= 1e8) return `¥${(num / 1e8).toFixed(2)}亿`;
  if (Math.abs(num) >= 1e4) return `¥${(num / 1e4).toFixed(2)}万`;
  return typeof num === 'number' ? `¥${num.toFixed(2)}` : String(num);
};

function QuoteStat({ label, value }: QuoteStatProps) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', padding: '2px 0' }}>
      <span style={{ fontSize: 12, color: TEXT_COLOR, opacity: 0.7 }}>{label}</span>
      <span style={{ fontSize: 12, color: 'var(--color-text-primary)' }}>{value}</span>
    </div>
  );
}

function QuoteSummary({ data }: QuoteSummaryProps) {
  const { symbol, name, quote } = data;
  if (!quote) return null;

  return (
    <div style={{ marginBottom: 16 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginBottom: 8 }}>
        <span style={{ fontSize: 18, fontWeight: 700, color: 'var(--color-text-primary)' }}>
          {name || symbol}
        </span>
        <span style={{ fontSize: 13, color: TEXT_COLOR }}>{symbol}</span>
      </div>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginBottom: 10 }}>
        <span style={{ fontSize: 22, fontWeight: 700, color: 'var(--color-text-primary)' }}>
          ¥{quote.price?.toFixed(2) || '暂无'}
        </span>
        {quote.change != null && (
          <span style={{ fontSize: 13, color: quote.change >= 0 ? GREEN : RED }}>
            {quote.change >= 0 ? '+' : ''}{quote.change?.toFixed(2)} ({quote.changePct?.toFixed(2)}%)
          </span>
        )}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0 16px' }}>
        {quote.open != null && <QuoteStat label="开盘" value={`¥${quote.open.toFixed(2)}`} />}
        {quote.previousClose != null && <QuoteStat label="昨收" value={`¥${quote.previousClose.toFixed(2)}`} />}
        {quote.dayLow != null && quote.dayHigh != null && (
          <QuoteStat label="日内区间" value={`¥${quote.dayLow.toFixed(2)} - ¥${quote.dayHigh.toFixed(2)}`} />
        )}
        {quote.yearLow != null && quote.yearHigh != null && (
          <QuoteStat label="52 周区间" value={`¥${quote.yearLow.toFixed(2)} - ¥${quote.yearHigh.toFixed(2)}`} />
        )}
        {quote.volume != null && <QuoteStat label="成交量" value={formatNumber(quote.volume).replace('$', '')} />}
        {quote.marketCap != null && <QuoteStat label="市值" value={formatNumber(quote.marketCap)} />}
        {quote.pe != null && <QuoteStat label="市盈率" value={quote.pe.toFixed(2)} />}
        {quote.eps != null && <QuoteStat label="每股收益" value={`¥${quote.eps.toFixed(2)}`} />}
      </div>
    </div>
  );
}

export default function CompanyOverviewPanel({ symbol: _symbol, visible, onClose, data, loading }: CompanyOverviewPanelProps) {
  if (!visible) return null;

  const error = !data && !loading ? '暂无数据' : null;

  return (
    <div className="company-overview-panel">
      <div className="company-overview-header">
        <h3>公司概况</h3>
        <button className="company-overview-close" onClick={onClose}>
          <X size={16} />
        </button>
      </div>

      {loading && (
        <div className="company-overview-loading">
          <Loader2 size={16} className="animate-spin" />
          正在加载…
        </div>
      )}

      {error && !loading && (
        <div className="company-overview-error">{error}</div>
      )}

      {data && !loading && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <QuoteSummary data={data} />
          <PerformanceBarChart performance={data.performance as Record<string, number> | undefined} />
          <AnalystRatingsChart ratings={data.analystRatings as Record<string, unknown> | undefined} />
          <QuarterlyRevenueChart data={data.quarterlyFundamentals as Record<string, unknown>[] | undefined} />
          <MarginsChart data={data.quarterlyFundamentals as Record<string, unknown>[] | undefined} />
          <EarningsSurpriseChart data={data.earningsSurprises as Record<string, unknown>[] | undefined} />
          <CashFlowChart data={data.cashFlow as Record<string, unknown>[] | undefined} />
          <RevenueBreakdownChart revenueByProduct={data.revenueByProduct as Record<string, number> | undefined} revenueByGeo={data.revenueByGeo as Record<string, number> | undefined} />
        </div>
      )}
    </div>
  );
}
