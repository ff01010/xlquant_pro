import { ArrowLeft, BadgeCheck, Building2 } from 'lucide-react';
import { useState } from 'react';

import type { ResearchSession } from './researchSession';
import { exitResearchSession } from './researchSession';
import ResearchLabPage from './ResearchLabPage';

export default function ResearchPortalShell({ session }: { session: ResearchSession }) {
  const [leaving, setLeaving] = useState(false);
  const [error, setError] = useState('');

  const leave = async (): Promise<void> => {
    setLeaving(true);
    setError('');
    try {
      const result = await exitResearchSession();
      window.location.replace(result.returnUrl);
    } catch {
      setError('暂时无法返回回测系统，请稍后重试。');
      setLeaving(false);
    }
  };

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#eef0eb] text-slate-950">
      <header className="sticky top-0 z-50 shrink-0 border-b border-[#243027] bg-[#101713] text-white shadow-[0_10px_30px_rgba(15,23,18,.18)]">
        <div className="mx-auto flex min-h-16 max-w-[1680px] items-center justify-between gap-4 px-4 sm:px-7">
          <div className="flex min-w-0 items-center gap-3">
            <span className="grid h-9 w-9 shrink-0 place-items-center border border-emerald-500/40 bg-emerald-400/10 text-emerald-300">
              <Building2 size={18} strokeWidth={1.8} />
            </span>
            <div className="min-w-0">
              <p className="truncate font-mono text-[10px] uppercase tracking-[.26em] text-emerald-300">Research Center</p>
              <p className="truncate text-sm font-semibold tracking-wide">因子研究资产工作台</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="hidden items-center gap-2 border-r border-white/15 pr-4 text-xs text-slate-300 sm:flex">
              <BadgeCheck size={15} className="text-emerald-300" />
              <span>{session.userId}</span>
              <span className="rounded-sm bg-white/10 px-1.5 py-0.5 font-mono text-[10px] uppercase">{session.role}</span>
            </div>
            <button
              type="button"
              onClick={leave}
              disabled={leaving}
              className="inline-flex items-center gap-2 border border-emerald-300/60 bg-emerald-300 px-3.5 py-2 text-xs font-bold text-[#101713] transition hover:bg-white disabled:cursor-wait disabled:opacity-60"
            >
              <ArrowLeft size={15} />
              {leaving ? '正在返回…' : '返回回测系统'}
            </button>
          </div>
        </div>
        {error && <p className="border-t border-rose-400/30 bg-rose-950/70 px-4 py-2 text-center text-xs text-rose-100">{error}</p>}
      </header>
      <main className="mx-auto min-h-0 w-full max-w-[1680px] flex-1 overflow-y-auto">
        <ResearchLabPage />
      </main>
    </div>
  );
}
