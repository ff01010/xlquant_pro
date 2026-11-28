import { useEffect, useMemo, useRef, useState } from 'react';
import { ColorType, CrosshairMode, createChart } from 'lightweight-charts';
import type { BusinessDay, IChartApi, ISeriesApi, MouseEventParams, Time } from 'lightweight-charts';
import { useTheme } from '@/contexts/ThemeContext';
import { getChartTheme } from '@/pages/MarketView/utils/chartConstants';
import type { TrendBar } from './types';

type ChartBar = {
  date: string;
  time: BusinessDay;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
};

type TooltipBar = Omit<ChartBar, 'time'>;

function toChartBars(bars: TrendBar[]): ChartBar[] {
  return bars.flatMap((bar) => {
    if ([bar.open, bar.high, bar.low, bar.close].some((value) => typeof value !== 'number')) return [];
    const [year, month, day] = bar.date.split('-').map(Number);
    if (!year || !month || !day) return [];
    return [{
      date: bar.date,
      time: { year, month, day },
      open: bar.open as number,
      high: bar.high as number,
      low: bar.low as number,
      close: bar.close as number,
      volume: bar.volume ?? 0,
    }];
  });
}

function formatNumber(value: number): string {
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 }).format(value);
}

export function ResearchCandlestickChart({ bars }: { bars: TrendBar[] }) {
  const { theme } = useTheme();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const [tooltip, setTooltip] = useState<TooltipBar | null>(null);
  const chartBars = useMemo(() => toChartBars(bars), [bars]);
  const displayCount = Math.min(chartBars.length, 65);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return undefined;
    const baseTheme = getChartTheme(theme);
    const upColor = theme === 'dark' ? '#f05252' : '#d92d20';
    const downColor = theme === 'dark' ? '#31c48d' : '#039855';
    const chart = createChart(container, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: baseTheme.bg },
        textColor: baseTheme.text,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: baseTheme.grid },
        horzLines: { color: baseTheme.grid },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: {
        borderColor: baseTheme.grid,
        scaleMargins: { top: 0.1, bottom: 0.23 },
      },
      timeScale: {
        borderColor: baseTheme.grid,
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 5,
        barSpacing: 8,
        minBarSpacing: 3,
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: true },
    });
    const candles = chart.addCandlestickSeries({
      upColor,
      downColor,
      borderVisible: false,
      wickUpColor: upColor,
      wickDownColor: downColor,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    });
    const volume = chart.addHistogramSeries({ priceFormat: { type: 'volume' }, priceScaleId: 'volume' });
    chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    chart.subscribeCrosshairMove((event: MouseEventParams<Time>) => {
      const bar = event.seriesData.get(candles) as (Omit<ChartBar, 'date'> & { time: BusinessDay }) | undefined;
      if (!bar || !event.time) {
        setTooltip(null);
        return;
      }
      const date = typeof event.time === 'object'
        ? `${event.time.year}-${String(event.time.month).padStart(2, '0')}-${String(event.time.day).padStart(2, '0')}`
        : String(event.time);
      setTooltip({ date, open: bar.open, high: bar.high, low: bar.low, close: bar.close, volume: bar.volume ?? 0 });
    });
    chartRef.current = chart;
    candleRef.current = candles;
    volumeRef.current = volume;
    return () => {
      chart.remove();
      chartRef.current = null;
      candleRef.current = null;
      volumeRef.current = null;
    };
  }, [theme]);

  useEffect(() => {
    const chart = chartRef.current;
    const candles = candleRef.current;
    const volume = volumeRef.current;
    if (!chart || !candles || !volume) return;
    candles.setData(chartBars);
    volume.setData(chartBars.map((bar) => ({
      time: bar.time,
      value: bar.volume,
      color: bar.close >= bar.open ? 'rgba(217, 45, 32, .28)' : 'rgba(3, 152, 85, .28)',
    })));
    if (chartBars.length) {
      chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, chartBars.length - displayCount), to: chartBars.length + 5 });
    }
  }, [chartBars, displayCount]);

  if (!chartBars.length) return <div className="trend-chart-empty">本地日线不足，暂无法绘制 K 线。</div>;
  return (
    <div className="trend-candle-shell">
      <div className="trend-candle-canvas" ref={containerRef} />
      {tooltip ? <div className="trend-candle-tooltip"><b>{tooltip.date}</b><span>开 {formatNumber(tooltip.open)} · 高 {formatNumber(tooltip.high)} · 低 {formatNumber(tooltip.low)} · 收 {formatNumber(tooltip.close)}</span><small>成交量 {formatNumber(tooltip.volume)}</small></div> : <div className="trend-candle-hint">滚轮缩放 · 拖动查看历史 · 十字光标查看 OHLC</div>}
    </div>
  );
}
