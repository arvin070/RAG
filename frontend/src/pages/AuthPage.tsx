import { useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth';
import { apiRequest, errorMessage, type Session } from '../lib/api';

export default function AuthPage({ register = false }: { register?: boolean }) {
  const { user, acceptSession } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  if (user) return <Navigate to="/workspaces" replace />;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true); setError('');
    try {
      const session = await apiRequest<Session>(`/api/v1/auth/${register ? 'register' : 'login'}`, {
        method: 'POST', body: JSON.stringify({ email: form.get('email'), password: form.get('password'),
          ...(register ? { name: form.get('name') } : {}) }),
      });
      acceptSession(session);
      const from = location.state?.from;
      navigate(typeof from === 'string' && from.startsWith('/workspaces') ? from : '/workspaces', { replace: true });
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  }

  return <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6 py-12">
    <Link to="/" className="text-xl font-semibold text-emerald-300">RAGBalance</Link>
    <h1 className="mt-8 text-3xl font-semibold">{register ? 'Create your account' : 'Welcome back'}</h1>
    <p className="mt-3 text-slate-400">{register ? 'Bring your knowledge into a shared workspace.' : 'Sign in to your workspaces.'}</p>
    <form className="mt-8 space-y-5" onSubmit={submit}>
      {register && <label className="block">Name<input className="input" name="name" autoComplete="name" required maxLength={100} /></label>}
      <label className="block">Email<input className="input" type="email" name="email" autoComplete="email" required maxLength={320} /></label>
      <label className="block">Password<input className="input" type="password" name="password" autoComplete={register ? 'new-password' : 'current-password'} required minLength={register ? 12 : 1} maxLength={128} /></label>
      {register && <p className="text-xs text-slate-400">Use 12–128 characters. Passwords are case-sensitive.</p>}
      {error && <p role="alert" className="text-sm text-amber-200">{error}</p>}
      <button className="button w-full" disabled={busy}>{busy ? 'Please wait…' : register ? 'Create account' : 'Sign in'}</button>
    </form>
    <p className="mt-6 text-sm text-slate-400">{register ? 'Already have an account? ' : 'New to RAGBalance? '}
      <Link className="text-emerald-300 underline" to={register ? '/login' : '/register'}>{register ? 'Sign in' : 'Create an account'}</Link>
    </p>
  </main>;
}
