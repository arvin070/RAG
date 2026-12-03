import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { useOutletContext } from 'react-router-dom';
import { apiRequest, errorMessage, type Workspace } from '../lib/api';

interface SettingsData {
  small_model: string; large_model: string; semantic_similarity_threshold: number;
  cache_ttl_seconds: number; retrieval_count: number; context_token_limit: number;
  output_token_limit: number; request_budget_usd: number; updated_at: string;
}
interface Budget { monthly_budget_usd: number; spent_usd: number; reserved_usd: number; remaining_usd: number; period_start: string }

export default function Settings() {
  const workspace = useOutletContext<Workspace>();
  const base = `/api/v1/workspaces/${workspace.id}`;
  const [settings, setSettings] = useState<SettingsData | null>(null);
  const [budget, setBudget] = useState<Budget | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError('');
    Promise.all([apiRequest<SettingsData>(`${base}/settings`, { signal: controller.signal }), apiRequest<Budget>(`${base}/budget`, { signal: controller.signal })])
      .then(([configuration, limits]) => { setSettings(configuration); setBudget(limits); })
      .catch(err => { if (!controller.signal.aborted) setError(errorMessage(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [base, attempt]);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (!settings || !budget || busy || workspace.role !== 'owner') return;
    setBusy(true); setError(''); setNotice('');
    try {
      const [configuration, limits] = await Promise.all([
        apiRequest<SettingsData>(`${base}/settings`, { method: 'PATCH', body: JSON.stringify(settings) }),
        apiRequest<Budget>(`${base}/budget`, { method: 'PATCH', body: JSON.stringify({ monthly_budget_usd: Number(budget.monthly_budget_usd) }) }),
      ]);
      setSettings(configuration); setBudget(limits); setNotice('Workspace settings saved. Prior cache generations are no longer eligible.');
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  }
  function number<K extends keyof SettingsData>(key: K, value: string) { setSettings(current => current ? { ...current, [key]: Number(value) } : current); }
  const readOnly = workspace.role !== 'owner';
  return <main className="mx-auto max-w-5xl px-5 py-8 md:px-8 md:py-10">
    <header><p className="text-sm text-emerald-300">Workspace controls</p><h1 className="mt-2 text-3xl font-semibold tracking-tight">Settings</h1><p className="mt-3 text-slate-400">Tune routing, retrieval, caching, context, and budgets. Provider credentials remain backend-only.</p></header>
    {readOnly && <p className="mt-6 rounded-xl bg-sky-300/10 p-4 text-sm text-sky-200">You can view these settings. Only workspace owners can change them.</p>}
    {loading && <p role="status" className="mt-8">Loading workspace settings…</p>}
    {error && <p role="alert" className="mt-6 rounded-xl bg-rose-400/10 p-4 text-rose-200">{error} <button className="underline" onClick={() => setAttempt(value => value + 1)}>Reload</button></p>}
    {notice && <p role="status" className="mt-6 rounded-xl bg-emerald-300/10 p-4 text-emerald-200">{notice}</p>}
    {settings && budget && <form onSubmit={save} className="mt-8 space-y-6">
      <section className="panel"><h2 className="text-lg font-medium">Models</h2><p className="mt-2 text-sm text-slate-400">Use provider-qualified model names. API keys and provider URLs are never exposed here.</p><div className="mt-5 grid gap-5 md:grid-cols-2">
        <Field label="Small model"><input className="input" disabled={readOnly || busy} value={settings.small_model} onChange={event => setSettings({ ...settings, small_model: event.target.value })} required maxLength={255}/></Field>
        <Field label="Large model"><input className="input" disabled={readOnly || busy} value={settings.large_model} onChange={event => setSettings({ ...settings, large_model: event.target.value })} required maxLength={255}/></Field>
      </div></section>
      <section className="panel"><h2 className="text-lg font-medium">Cache & retrieval</h2><div className="mt-5 grid gap-5 md:grid-cols-3">
        <Field label="Semantic similarity"><input className="input" type="number" min="0" max="1" step="0.01" disabled={readOnly || busy} value={settings.semantic_similarity_threshold} onChange={event => number('semantic_similarity_threshold', event.target.value)}/></Field>
        <Field label="Cache TTL (seconds)"><input className="input" type="number" min="1" max="2592000" disabled={readOnly || busy} value={settings.cache_ttl_seconds} onChange={event => number('cache_ttl_seconds', event.target.value)}/></Field>
        <Field label="Retrieval candidates"><input className="input" type="number" min="1" max="50" disabled={readOnly || busy} value={settings.retrieval_count} onChange={event => number('retrieval_count', event.target.value)}/></Field>
      </div></section>
      <section className="panel"><h2 className="text-lg font-medium">Context & output</h2><div className="mt-5 grid gap-5 md:grid-cols-2">
        <Field label="Evidence context limit"><input className="input" type="number" min="256" max="100000" disabled={readOnly || busy} value={settings.context_token_limit} onChange={event => number('context_token_limit', event.target.value)}/></Field>
        <Field label="Reserved output tokens"><input className="input" type="number" min="1" max="32768" disabled={readOnly || busy} value={settings.output_token_limit} onChange={event => number('output_token_limit', event.target.value)}/></Field>
      </div></section>
      <section className="panel"><h2 className="text-lg font-medium">Budgets</h2><div className="mt-5 grid gap-5 md:grid-cols-2">
        <Field label="Default request budget (USD)"><input className="input" type="number" min="0.000001" max="100" step="0.000001" disabled={readOnly || busy} value={settings.request_budget_usd} onChange={event => number('request_budget_usd', event.target.value)}/></Field>
        <Field label="Monthly workspace budget (USD)"><input className="input" type="number" min="0.000001" max="1000000" step="0.000001" disabled={readOnly || busy} value={budget.monthly_budget_usd} onChange={event => setBudget({ ...budget, monthly_budget_usd: Number(event.target.value) })}/></Field>
      </div><p className="mt-4 text-sm text-slate-400">Spent ${Number(budget.spent_usd).toFixed(6)} · Reserved ${Number(budget.reserved_usd).toFixed(6)} · Remaining ${Number(budget.remaining_usd).toFixed(6)}</p></section>
      {!readOnly && <button className="button" disabled={busy}>{busy ? 'Saving settings…' : 'Save workspace settings'}</button>}
    </form>}
  </main>;
}

function Field({ label, children }: { label: string; children: ReactNode }) { return <label className="block text-sm text-slate-300">{label}{children}</label>; }
