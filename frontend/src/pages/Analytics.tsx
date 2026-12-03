import { useEffect, useState, type ReactNode } from 'react';
import { useOutletContext } from 'react-router-dom';
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { apiRequest, errorMessage, type Workspace } from '../lib/api';

interface Summary { requests: number; input_tokens: number; output_tokens: number; embedding_tokens: number; cost: number; currency: string; cache_hits: number; cache_hit_rate: number; average_latency_ms: number }
interface Daily { date: string; requests: number; cost: number; cache_hits: number; cache_rate: number; average_latency_ms: number }
interface ModelItem { model: string; requests: number; cost: number }
interface Latency { cache_ms: number; retrieval_ms: number; generation_ms: number; total_ms: number }
const colors = ['#6ee7b7', '#7dd3fc', '#c4b5fd', '#fcd34d', '#fda4af'];
const money = (value: number) => `$${value.toFixed(6)}`;

export default function Analytics() {
  const workspace = useOutletContext<Workspace>();
  const base = `/api/v1/workspaces/${workspace.id}/analytics`;
  const [summary, setSummary] = useState<Summary | null>(null);
  const [daily, setDaily] = useState<Daily[]>([]);
  const [models, setModels] = useState<ModelItem[]>([]);
  const [latency, setLatency] = useState<Latency | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError('');
    Promise.all([
      apiRequest<Summary>(`${base}/summary`, { signal: controller.signal }),
      apiRequest<{ items: Daily[] }>(`${base}/daily?days=30`, { signal: controller.signal }),
      apiRequest<{ items: ModelItem[] }>(`${base}/models`, { signal: controller.signal }),
      apiRequest<Latency>(`${base}/latency`, { signal: controller.signal }),
    ]).then(([totals, trend, distribution, timings]) => {
      setSummary(totals); setDaily(trend.items.map(item => ({ ...item, cache_rate: item.requests ? item.cache_hits / item.requests * 100 : 0 })));
      setModels(distribution.items); setLatency(timings);
    }).catch(err => { if (!controller.signal.aborted) setError(errorMessage(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [base, attempt]);
  const latencyData = latency ? [
    { phase: 'Cache', ms: latency.cache_ms }, { phase: 'Retrieval', ms: latency.retrieval_ms },
    { phase: 'Generation', ms: latency.generation_ms }, { phase: 'Total', ms: latency.total_ms },
  ] : [];
  const chart = <div className="grid h-full place-items-center text-sm text-slate-500">No real usage data for this period.</div>;
  return <main className="mx-auto max-w-7xl px-5 py-8 md:px-8 md:py-10">
    <header><p className="text-sm text-emerald-300">Operations</p><h1 className="mt-2 text-3xl font-semibold tracking-tight">Usage & cost analytics</h1><p className="mt-3 text-slate-400">Thirty-day views backed only by recorded workspace requests.</p></header>
    {loading && <p role="status" className="mt-8">Loading analytics…</p>}
    {error && <p role="alert" className="mt-8 rounded-xl bg-amber-300/10 p-4 text-amber-200">{error} <button className="underline" onClick={() => setAttempt(value => value + 1)}>Retry</button></p>}
    <section className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <article className="panel"><p className="text-sm text-slate-400">Total requests</p><p className="mt-3 text-2xl font-semibold">{summary?.requests ?? '—'}</p></article>
      <article className="panel"><p className="text-sm text-slate-400">Recorded cost</p><p className="mt-3 text-2xl font-semibold">{summary ? money(summary.cost) : '—'}</p></article>
      <article className="panel"><p className="text-sm text-slate-400">Cache hit rate</p><p className="mt-3 text-2xl font-semibold">{summary ? `${(summary.cache_hit_rate * 100).toFixed(1)}%` : '—'}</p></article>
      <article className="panel"><p className="text-sm text-slate-400">Tokens</p><p className="mt-3 text-2xl font-semibold">{summary ? (summary.input_tokens + summary.output_tokens + summary.embedding_tokens).toLocaleString() : '—'}</p></article>
    </section>
    <section className="mt-6 grid gap-6 xl:grid-cols-2">
      <ChartPanel title="Daily spending"><ResponsiveContainer width="100%" height="100%">{daily.length ? <AreaChart data={daily}><defs><linearGradient id="spend" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#6ee7b7" stopOpacity={0.35}/><stop offset="95%" stopColor="#6ee7b7" stopOpacity={0}/></linearGradient></defs><CartesianGrid stroke="#334155" vertical={false}/><XAxis dataKey="date" tick={{ fill: '#94a3b8', fontSize: 11 }}/><YAxis tick={{ fill: '#94a3b8', fontSize: 11 }}/><Tooltip formatter={(value) => money(Number(value))}/><Area type="monotone" dataKey="cost" stroke="#6ee7b7" fill="url(#spend)" /></AreaChart> : chart}</ResponsiveContainer></ChartPanel>
      <ChartPanel title="Request volume"><ResponsiveContainer width="100%" height="100%">{daily.length ? <BarChart data={daily}><CartesianGrid stroke="#334155" vertical={false}/><XAxis dataKey="date" tick={{ fill: '#94a3b8', fontSize: 11 }}/><YAxis allowDecimals={false} tick={{ fill: '#94a3b8', fontSize: 11 }}/><Tooltip/><Bar dataKey="requests" fill="#7dd3fc" radius={[5,5,0,0]}/></BarChart> : chart}</ResponsiveContainer></ChartPanel>
      <ChartPanel title="Daily cache hit rate"><ResponsiveContainer width="100%" height="100%">{daily.length ? <LineChart data={daily}><CartesianGrid stroke="#334155" vertical={false}/><XAxis dataKey="date" tick={{ fill: '#94a3b8', fontSize: 11 }}/><YAxis domain={[0,100]} tickFormatter={value => `${value}%`} tick={{ fill: '#94a3b8', fontSize: 11 }}/><Tooltip formatter={(value) => `${Number(value).toFixed(1)}%`}/><Line type="monotone" dataKey="cache_rate" stroke="#c4b5fd" strokeWidth={2}/></LineChart> : chart}</ResponsiveContainer></ChartPanel>
      <ChartPanel title="Model distribution"><ResponsiveContainer width="100%" height="100%">{models.length ? <PieChart><Pie data={models} dataKey="requests" nameKey="model" innerRadius={55} outerRadius={90}>{models.map((item, index) => <Cell key={item.model} fill={colors[index % colors.length]}/>)}</Pie><Tooltip/><Legend wrapperStyle={{ fontSize: 12 }}/></PieChart> : chart}</ResponsiveContainer></ChartPanel>
      <ChartPanel title="Average latency by phase" wide><ResponsiveContainer width="100%" height="100%">{summary?.requests ? <BarChart data={latencyData} layout="vertical"><CartesianGrid stroke="#334155" horizontal={false}/><XAxis type="number" tick={{ fill: '#94a3b8', fontSize: 11 }}/><YAxis type="category" dataKey="phase" width={85} tick={{ fill: '#94a3b8', fontSize: 11 }}/><Tooltip formatter={(value) => `${Number(value).toFixed(0)} ms`}/><Bar dataKey="ms" fill="#6ee7b7" radius={[0,5,5,0]}/></BarChart> : chart}</ResponsiveContainer></ChartPanel>
    </section>
    {!loading && !error && summary?.requests === 0 && <p className="mt-6 text-sm text-slate-500">Charts remain empty until real requests are recorded. No estimated savings or benchmark values are shown.</p>}
  </main>;
}

function ChartPanel({ title, children, wide = false }: { title: string; children: ReactNode; wide?: boolean }) {
  return <article className={`panel ${wide ? 'xl:col-span-2' : ''}`}><h2 className="text-base font-medium">{title}</h2><div className="mt-5 h-72">{children}</div></article>;
}
