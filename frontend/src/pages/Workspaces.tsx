import { useEffect, useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth';
import { apiRequest, errorMessage, type Workspace } from '../lib/api';

export function AccountMenu() {
  const { user, logout } = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function signOut() {
    setBusy(true); setError('');
    try { await logout(); } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  }
  return <div className="text-sm"><div className="flex flex-wrap items-center gap-4">
    <span className="text-slate-400">{user?.name}</span>
    <button className="underline disabled:opacity-50" disabled={busy} onClick={signOut}>{busy ? 'Signing out…' : 'Sign out'}</button>
  </div>{error && <p role="alert" className="mt-2 text-amber-200">Sign out failed: {error} Please retry.</p>}</div>;
}

export default function Workspaces() {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const navigate = useNavigate();
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    apiRequest<Workspace[]>('/api/v1/workspaces', { signal: controller.signal })
      .then(setWorkspaces).catch(err => { if (!controller.signal.aborted) setError(errorMessage(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [attempt]);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const name = String(new FormData(event.currentTarget).get('name') ?? '').trim();
    if (!name) { setError('Enter a workspace name.'); return; }
    setBusy(true); setError('');
    try {
      const workspace = await apiRequest<Workspace>('/api/v1/workspaces', { method: 'POST', body: JSON.stringify({ name }) });
      navigate(`/workspaces/${workspace.id}`);
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  }
  return <main className="mx-auto max-w-4xl px-6 py-12">
    <header className="flex flex-wrap items-center justify-between gap-4"><Link to="/" className="text-xl font-semibold text-emerald-300">RAGBalance</Link><AccountMenu /></header>
    <h1 className="mt-12 text-3xl font-semibold">Your workspaces</h1>
    <p className="mt-3 text-slate-400">Choose a workspace or create one for your team.</p>
    {loading && <p className="mt-6" role="status">Loading workspaces…</p>}
    {error && <div className="mt-6 text-amber-200" role="alert">{error} <button className="underline" onClick={() => setAttempt(value => value + 1)}>Reload list</button></div>}
    <div className="mt-8 grid gap-4 sm:grid-cols-2">{workspaces.map(workspace => <Link key={workspace.id} to={`/workspaces/${workspace.id}`} className="rounded-xl border border-white/10 p-6 hover:border-emerald-300/50">
      <h2 className="break-words text-lg font-medium">{workspace.name}</h2><p className="mt-2 text-sm capitalize text-slate-400">{workspace.role}</p>
    </Link>)}</div>
    {!loading && !error && workspaces.length === 0 && <p className="text-slate-400">No workspaces yet. Create one below, or ask an owner to add your registered email.</p>}
    <form onSubmit={create} className="mt-10 rounded-xl border border-white/10 p-6">
      <h2 className="text-xl font-medium">Create a workspace</h2>
      <label className="mt-4 block">Workspace name<input className="input" name="name" placeholder="e.g. Research team" required maxLength={100} /></label>
      <button className="button mt-4" disabled={busy}>{busy ? 'Creating…' : 'Create workspace'}</button>
    </form>
  </main>;
}
