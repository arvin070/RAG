import { useEffect, useState, type FormEvent } from 'react';
import { Link, useOutletContext } from 'react-router-dom';
import { apiRequest, errorMessage, type Member, type Workspace } from '../lib/api';
import { AccountMenu } from './Workspaces';

export default function Members() {
  const workspace = useOutletContext<Workspace>();
  const [members, setMembers] = useState<Member[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const path = `/api/v1/workspaces/${workspace.id}/members`;
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    apiRequest<Member[]>(path, { signal: controller.signal }).then(setMembers)
      .catch(err => { if (!controller.signal.aborted) setError(errorMessage(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [path, attempt]);
  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const email = new FormData(form).get('email');
    setBusy(true); setError('');
    try {
      const member = await apiRequest<Member>(path, { method: 'POST', body: JSON.stringify({ email }) });
      setMembers(current => [...current, member]); form.reset();
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  }
  async function remove(member: Member) {
    if (busy) return;
    setBusy(true); setError('');
    try {
      await apiRequest<void>(`${path}/${member.user_id}`, { method: 'DELETE' });
      setMembers(current => current.filter(item => item.user_id !== member.user_id));
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  }
  return <main className="mx-auto max-w-4xl px-6 py-12">
    <header className="flex flex-wrap justify-between gap-4"><Link className="text-emerald-300 underline" to={`/workspaces/${workspace.id}`}>Back to {workspace.name}</Link><AccountMenu /></header>
    <h1 className="mt-10 text-3xl font-semibold">Workspace members</h1>
    {error && <p role="alert" className="mt-6 text-amber-200">{error} <button className="underline" onClick={() => setAttempt(value => value + 1)}>Reload members</button></p>}
    {loading ? <p role="status" className="mt-6">Loading members…</p> : <ul className="mt-6 divide-y divide-white/10">{members.map(member => <li key={member.user_id} className="flex flex-wrap items-center justify-between gap-4 py-5">
      <div><p>{member.name} <span className="text-xs text-emerald-300">{member.role}</span></p><p className="break-all text-sm text-slate-400">{member.email}</p></div>
      {workspace.role === 'owner' && member.role !== 'owner' && <button disabled={busy} className="text-sm text-amber-200 underline disabled:opacity-50" onClick={() => remove(member)}>Remove member</button>}
    </li>)}</ul>}
    {workspace.role === 'owner' && <form onSubmit={add} className="mt-8 rounded-xl border border-white/10 p-6">
      <h2 className="text-xl">Add a member</h2><p className="mt-2 text-sm text-slate-400">They must already have a RAGBalance account.</p>
      <label className="mt-4 block">Email<input className="input" name="email" type="email" required maxLength={320} /></label>
      <button className="button mt-4" disabled={busy || loading}>{busy ? 'Saving…' : 'Add member'}</button>
    </form>}
  </main>;
}
