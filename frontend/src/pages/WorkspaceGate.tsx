import { useEffect, useState } from 'react';
import { Link, NavLink, Outlet, useParams } from 'react-router-dom';
import { apiRequest, errorMessage, type Workspace } from '../lib/api';
import { AccountMenu } from './Workspaces';

const navigation = [
  { to: '', label: 'Overview', end: true },
  { to: 'documents', label: 'Documents' },
  { to: 'chat', label: 'Chat' },
  { to: 'analytics', label: 'Usage & costs' },
  { to: 'settings', label: 'Settings' },
  { to: 'members', label: 'Members' },
];

export default function WorkspaceGate() {
  const { workspaceId } = useParams();
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setWorkspace(null); setError('');
    apiRequest<Workspace>(`/api/v1/workspaces/${encodeURIComponent(workspaceId ?? '')}`, { signal: controller.signal })
      .then(setWorkspace).catch(err => { if (!controller.signal.aborted) setError(errorMessage(err)); });
    return () => controller.abort();
  }, [workspaceId, attempt]);
  if (error) return <main className="p-10"><p role="alert" className="text-amber-200">{error}</p>
    <button className="button mt-4" onClick={() => setAttempt(value => value + 1)}>Retry</button>
    <Link className="ml-5 underline" to="/workspaces">Choose another workspace</Link>
  </main>;
  if (!workspace || workspace.id !== workspaceId) return <main className="p-10" role="status">Loading workspace…</main>;
  return <div className="min-h-screen lg:grid lg:grid-cols-[250px_minmax(0,1fr)]">
    <aside className="border-b border-white/10 bg-slate-950/85 px-5 py-5 lg:sticky lg:top-0 lg:h-screen lg:border-r lg:border-b-0 lg:px-6 lg:py-7">
      <div className="flex items-center justify-between gap-4 lg:block">
        <Link to={`/workspaces/${workspace.id}`} className="flex items-center gap-3 text-lg font-semibold tracking-tight">
          <span className="grid size-9 place-items-center rounded-xl bg-emerald-300 text-slate-950">R</span>RAGBalance
        </Link>
        <Link to="/workspaces" className="text-xs text-slate-400 underline lg:mt-4 lg:block">Switch workspace</Link>
      </div>
      <div className="mt-5 hidden lg:block"><p className="break-words font-medium">{workspace.name}</p><p className="mt-1 text-xs capitalize text-slate-500">{workspace.role}</p></div>
      <nav aria-label="Workspace navigation" className="mt-5 flex gap-2 overflow-x-auto pb-1 lg:block lg:space-y-1">
        {navigation.map(item => <NavLink key={item.label} end={item.end} to={item.to}
          className={({ isActive }) => `shrink-0 rounded-lg px-3 py-2 text-sm lg:block ${isActive ? 'bg-emerald-300/10 text-emerald-200' : 'text-slate-400 hover:bg-white/5 hover:text-slate-100'}`}>
          {item.label}
        </NavLink>)}
      </nav>
      <div className="mt-8 hidden border-t border-white/10 pt-5 lg:block"><AccountMenu /></div>
    </aside>
    <div className="min-w-0"><Outlet key={workspace.id} context={workspace} /></div>
  </div>;
}
