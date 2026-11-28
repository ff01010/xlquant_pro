import { useEffect, useMemo, useRef, useState } from 'react';
import { ColorType, CrosshairMode, createChart } from 'lightweight-charts';
import type { BusinessDay, IChartApi, ISeriesApi, MouseEventParams, SeriesMarker, Time } from 'lightweight-charts';
import { useTheme } from '@/contexts/ThemeContext';
import { getChartTheme } from '@/pages/MarketView/utils/chartConstants';
import type { FactorPricePreview } from './workbenchApi';

export type EvidenceMarker = {
  action?: 'long' | 'short' | 'flat';
  date: string;
  label: string;
};

type Props = {
  markers: EvidenceMarker[];
  points: FactorPricePreview[];
  onSelectDate: (date: string) => void;
};

function toBusinessDay(value: string): BusinessDay | null {
  const [year, month, day] = value.slice(0, 10).split('-').map(Number);
  return year && month && day ? { year, month, day } : null;
}

function dateFromTime(time: Time): string {
  if (typeof time === 'object') return `${time.year}-${String(time.month).padStart(2, '0')}-${String(time.day).padStart(2, '0')}`;
  return String(time).slice(0, 10);
}

export default function ResearchEvidenceChart({ markers, points, onSelectDate }: Props) {
  const { theme } = useTheme();
  const [factorMode, setFactorMode] = useState<'raw' | 'zscore'>('raw');
  const priceContainerRef = useRef<HTMLDivElement | null>(null);
  const factorContainerRef = useRef<HTMLDivElement | null>(null);
  const priceChartRef = useRef<IChartApi | null>(null);
  const factorChartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const factorRef = useRef<ISeriesApi<'Line'> | null>(null);
  const factorByDate = useMemo(() => {
    const values = points.flatMap(point => typeof point.factor_value === 'number' ? [point.factor_value] : []);
    const mean = values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : 0;
    const variance = values.length ? values.reduce((sum, value) => sum + ((value - mean) ** 2), 0) / values.length : 0;
    const deviation = Math.sqrt(variance);
    return new Map(points.map(point => {
      const raw = point.factor_value;
      const value = factorMode === 'zscore' && typeof raw === 'number' && deviation > 0 ? (raw - mean) / deviation : raw;
      return [point.factor_time.slice(0, 10), value];
    }));
  }, [factorMode, points]);

  useEffect(() => {
    const priceContainer = priceContainerRef.current;
    const factorContainer = factorContainerRef.current;
    if (!priceContainer || !factorContainer) return undefined;
    const palette = getChartTheme(theme);
    const shared = {
      autoSize: true,
      layout: { background: { type: ColorType.Solid as const, color: palette.bg }, textColor: palette.text, attributionLogo: false },
      grid: { vertLines: { color: palette.grid }, horzLines: { color: palette.grid } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: palette.grid },
    };
    const priceChart = createChart(priceContainer, {
      ...shared,
      timeScale: { borderColor: palette.grid, visible: false, rightOffset: 4, barSpacing: 8, minBarSpacing: 3 },
    });
    const factorChart = createChart(factorContainer, {
      ...shared,
      timeScale: { borderColor: palette.grid, timeVisible: true, secondsVisible: false, rightOffset: 4, barSpacing: 8, minBarSpacing: 3 },
      handleScroll: false,
      handleScale: false,
    });
    const upColor = theme === 'dark' ? '#f05252' : '#d92d20';
    const downColor = theme === 'dark' ? '#31c48d' : '#039855';
    const candles = priceChart.addCandlestickSeries({ upColor, downColor, borderVisible: false, wickUpColor: upColor, wickDownColor: downColor });
    const factor = factorChart.addLineSeries({ color: theme === 'dark' ? '#a78bfa' : '#7c3aed', lineWidth: 2, priceLineVisible: false });
    const syncRange = (range: { from: number; to: number } | null) => {
      if (range) factorChart.timeScale().setVisibleLogicalRange(range);
    };
    const selectPoint = (event: MouseEventParams<Time>) => {
      if (!event.time) {
        factorChart.clearCrosshairPosition();
        return;
      }
      const date = dateFromTime(event.time);
      onSelectDate(date);
      const factorValue = factorByDate.get(date);
      if (typeof factorValue === 'number') factorChart.setCrosshairPosition(factorValue, event.time, factor);
      else factorChart.clearCrosshairPosition();
    };
    priceChart.timeScale().subscribeVisibleLogicalRangeChange(syncRange);
    priceChart.subscribeCrosshairMove(selectPoint);
    priceChartRef.current = priceChart;
    factorChartRef.current = factorChart;
    candleRef.current = candles;
    factorRef.current = factor;
    return () => {
      priceChart.timeScale().unsubscribeVisibleLogicalRangeChange(syncRange);
      priceChart.unsubscribeCrosshairMove(selectPoint);
      priceChart.remove();
      factorChart.remove();
      priceChartRef.current = null;
      factorChartRef.current = null;
      candleRef.current = null;
      factorRef.current = null;
    };
  }, [factorByDate, onSelectDate, theme]);

  useEffect(() => {
    const priceChart = priceChartRef.current;
    const candles = candleRef.current;
    const factor = factorRef.current;
    if (!priceChart || !candles || !factor) return;
    const candleData = points.flatMap(point => {
      const time = toBusinessDay(point.factor_time);
      if (!time || [point.open_price, point.high_price, point.low_price, point.close_price].some(value => typeof value !== 'number')) return [];
      return [{ time, open: point.open_price as number, high: point.high_price as number, low: point.low_price as number, close: point.close_price as number }];
    });
    candles.setData(candleData);
    factor.setData(points.flatMap(point => {
      const time = toBusinessDay(point.factor_time);
      if (!time) return [];
      const value = factorByDate.get(point.factor_time.slice(0, 10));
      return typeof value === 'number' ? [{ time, value }] : [{ time }];
    }));
    const availableDates = new Set(candleData.map(point => dateFromTime(point.time)));
    candles.setMarkers(markers.flatMap((marker): SeriesMarker<Time>[] => {
      const time = toBusinessDay(marker.date);
      if (!time || !availableDates.has(marker.date)) return [];
      const isLong = marker.action === 'long';
      const isShort = marker.action === 'short';
      return [{
        time,
        position: isLong ? 'belowBar' : 'aboveBar',
        color: isLong ? '#d92d20' : isShort ? '#039855' : '#64748b',
        shape: isLong ? 'arrowUp' : isShort ? 'arrowDown' : 'circle',
      }];
    }));
    if (candleData.length) priceChart.timeScale().setVisibleLogicalRange({ from: Math.max(0, candleData.length - 80), to: candleData.length + 4 });
  }, [factorByDate, markers, points]);

  return <div className="space-y-3"><div><div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500"><span>价格 K 线</span><span className="flex flex-wrap gap-3"><span className="text-rose-700">↑ 做多</span><span className="text-emerald-700">↓ 做空</span><span>● 空仓 / 预测</span><span>滚轮缩放 · 拖动查看</span></span></div><div ref={priceContainerRef} className="h-80 overflow-hidden rounded-xl border border-slate-100" /></div><div><div className="mb-2 flex items-center justify-between gap-3 text-xs text-slate-500"><span>因子副图 · 与主图共享时间范围</span><div className="flex rounded-lg border border-slate-200 bg-white p-0.5"><button type="button" onClick={() => setFactorMode('raw')} className={`rounded-md px-2.5 py-1 font-medium ${factorMode === 'raw' ? 'bg-slate-900 text-white' : 'text-slate-600'}`}>原始值</button><button type="button" onClick={() => setFactorMode('zscore')} className={`rounded-md px-2.5 py-1 font-medium ${factorMode === 'zscore' ? 'bg-slate-900 text-white' : 'text-slate-600'}`}>Z-score</button></div></div><div ref={factorContainerRef} className="h-44 overflow-hidden rounded-xl border border-slate-100" /></div></div>;
}
