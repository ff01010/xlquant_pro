import { Activity, BookOpenCheck, ScanSearch, TrendingUp } from 'lucide-react';
import { NavLink } from 'react-router-dom';

const strategies = [
  {
    path: '/stock-selection/trend',
    label: '强趋势策略',
    cadence: '每日收盘',
    icon: TrendingUp,
  },
  {
    path: '/stock-selection/small-cap',
    label: '小市值策略',
    cadence: '每月月末',
    icon: ScanSearch,
  },
  {
    path: '/stock-selection/net-profit-gap',
    label: '净利润断层',
    cadence: '每日财报事件',
    icon: BookOpenCheck,
  },
  {
    path: '/stock-selection/triple-volume',
    label: '三倍量策略',
    cadence: '最近7日',
    icon: Activity,
  },
];

export default function StockSelectionStrategyNav() {
  return (
    <section className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border bg-card/80 px-4 py-3 shadow-sm backdrop-blur sm:px-5">
      <div>
        <p className="text-sm font-semibold tracking-wide">选股中心</p>
        <p className="mt-0.5 text-xs text-muted-foreground">选择策略后查看各自独立的候选、组合与研究结果</p>
      </div>
      <nav aria-label="选股策略切换" className="flex rounded-xl border bg-muted/50 p-1">
        {strategies.map(({ path, label, cadence, icon: Icon }) => (
          <NavLink
            key={path}
            to={path}
            className={({ isActive }) => `flex items-center gap-2 rounded-lg px-3 py-2 text-sm transition-colors ${
              isActive
                ? 'bg-background font-medium text-foreground shadow-sm'
                : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            <Icon className="h-4 w-4" />
            <span>{label}</span>
            <span className="hidden text-[10px] text-muted-foreground sm:inline">{cadence}</span>
          </NavLink>
        ))}
      </nav>
    </section>
  );
}
