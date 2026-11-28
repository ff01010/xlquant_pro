import { ArrowLeft, ShieldAlert } from 'lucide-react';

export default function ResearchAccessRequired() {
  return (
    <div className="grid min-h-screen place-items-center bg-[#101713] px-6 text-white">
      <section className="w-full max-w-lg border border-white/15 bg-[#172019] p-8 shadow-2xl">
        <ShieldAlert className="text-amber-300" size={34} strokeWidth={1.5} />
        <p className="mt-6 font-mono text-[11px] uppercase tracking-[.28em] text-emerald-300">Research session required</p>
        <h1 className="mt-2 text-2xl font-semibold">请从回测系统进入研究中心</h1>
        <p className="mt-4 text-sm leading-7 text-slate-300">当前没有有效的研究会话，或会话已经过期。研究中心不会回退到本地默认用户，以免因子资产归属错误。</p>
        <button type="button" onClick={() => window.history.back()} className="mt-7 inline-flex items-center gap-2 border border-white/20 px-4 py-2 text-sm font-semibold transition hover:border-emerald-300 hover:text-emerald-300">
          <ArrowLeft size={16} /> 返回上一页
        </button>
      </section>
    </div>
  );
}

