import { useEffect, useState } from 'react';
import { Link, useOutletContext } from 'react-router-dom';
import { apiRequest, errorMessage, type Workspace } from '../lib/api';

interface Summary { requests: number; input_tokens: number; output_tokens: number; embedding_tokens: number; cost: number; currency: string; cache_hits: number; cache_hit_rate: number; average_latency_ms: number }
interface Budget { monthly_budget_usd: number; spent_usd: number; reserved_usd: number; remaining_usd: number }

export default function Overview() {
  const workspace = useOutletContext<Workspace>();
  const [summary, setSummary] = useState<Summary | null>(null);
  const [budget, setBudget] = useState<Budget | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    Promise.all([
      apiRequest<Summary>(`/api/v1/workspaces/${workspace.id}/analytics/summary`, { signal: controller.signal }),
      apiRequest<Budget>(`/api/v1/workspaces/${workspace.id}/budget`, { signal: controller.signal }),
    ]).then(([usage, limits]) => { setSummary(usage); setBudget(limits); })
      .catch(err => { if (!controller.signal.aborted) setError(errorMessage(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [workspace.id, attempt]);
  const cards = [
    ['Requests', summary?.requests.toLocaleString() ?? '—'],
    ['Cost this period', budget ? `$${Number(budget.spent_usd).toFixed(4)}` : '—'],
    ['Cache hit rate', summary ? `${(summary.cache_hit_rate * 100).toFixed(1)}%` : '—'],
    ['Average latency', summary ? `${summary.average_latency_ms.toFixed(0)} ms` : '—'],
  ];
  return <main className="mx-auto max-w-7xl px-5 py-8 md:px-8 md:py-10">
    <header><p className="text-sm text-emerald-300">{workspace.name}</p><h1 className="mt-2 text-3xl font-semibold tracking-tight md:text-4xl">Overview</h1><p className="mt-3 max-w-2xl text-slate-400">Real activity across retrieval, caching, model routing, and workspace spend.</p></header>
    {loading && <p role="status" className="mt-8 text-slate-400">Loading workspace overview…</p>}
    {error && <p role="alert" className="mt-8 rounded-xl bg-amber-300/10 p-4 text-amber-200">{error} <button className="underline" onClick={() => setAttempt(value => value + 1)}>Retry</button></p>}
    <section className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="Workspace totals">
      {cards.map(([label, value]) => <article key={label} className="panel"><p className="text-sm text-slate-400">{label}</p><p className="mt-3 text-2xl font-semibold">{value}</p></article>)}
    </section>
    {budget && <section className="panel mt-6"><div className="flex flex-wrap justify-between gap-3"><div><h2 className="text-lg font-medium">Monthly budget</h2><p className="mt-1 text-sm text-slate-400">Settled spend and active reservations are included.</p></div><p className="text-sm text-slate-300">${Number(budget.remaining_usd).toFixed(4)} remaining of ${Number(budget.monthly_budget_usd).toFixed(2)}</p></div>
      <div className="mt-5 h-2 overflow-hidden rounded-full bg-slate-800"><div className="h-full rounded-full bg-emerald-300" style={{ width: `${Math.min(100, Number(budget.monthly_budget_usd) ? ((Number(budget.spent_usd) + Number(budget.reserved_usd)) / Number(budget.monthly_budget_usd)) * 100 : 0)}%` }} /></div>
    </section>}
    <section className="mt-6 grid gap-4 md:grid-cols-3">
      <Link className="panel transition hover:border-emerald-300/40" to="documents"><p className="text-xs uppercase tracking-widest text-emerald-300">Knowledge</p><h2 className="mt-4 text-xl font-medium">Manage documents</h2><p className="mt-2 text-sm leading-6 text-slate-400">Upload, replace, and inspect searchable versions.</p></Link>
      <Link className="panel transition hover:border-emerald-300/40" to="chat"><p className="text-xs uppercase tracking-widest text-emerald-300">Answers</p><h2 className="mt-4 text-xl font-medium">Open document chat</h2><p className="mt-2 text-sm leading-6 text-slate-400">Ask questions and inspect routing, sources, cache use, latency, and cost.</p></Link>
      <Link className="panel transition hover:border-emerald-300/40" to="analytics"><p className="text-xs uppercase tracking-widest text-emerald-300">Operations</p><h2 className="mt-4 text-xl font-medium">Explore analytics</h2><p className="mt-2 text-sm leading-6 text-slate-400">Review real request, spend, cache, model, and latency trends.</p></Link>
    </section>
    {!loading && !error && summary?.requests === 0 && <p className="mt-8 rounded-xl border border-dashed border-white/15 p-6 text-sm text-slate-400">No usage has been recorded yet. Upload a document and ask your first question to populate the dashboard.</p>}
  </main>;
}
