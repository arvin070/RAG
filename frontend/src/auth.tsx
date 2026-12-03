import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { apiRequest, ApiError, configureAuth, errorMessage, type Session, type User } from './lib/api';

const storageKey = 'ragbalance.session';
interface AuthState {
  user: User | null;
  acceptSession: (session: Session) => void;
  logout: () => Promise<void>;
}
const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const expiryTimer = useRef<number | undefined>(undefined);
  const clear = useCallback(() => {
    window.clearTimeout(expiryTimer.current);
    try { sessionStorage.removeItem(storageKey); } catch { /* Memory-only mode. */ }
    configureAuth(null);
    setSession(null);
  }, []);
  const acceptSession = useCallback((value: Session) => {
    window.clearTimeout(expiryTimer.current);
    configureAuth(value.access_token, clear);
    try { sessionStorage.setItem(storageKey, JSON.stringify(value)); } catch { /* Memory-only mode. */ }
    setSession(value);
    expiryTimer.current = window.setTimeout(clear, Math.max(0, Date.parse(value.expires_at) - Date.now()));
  }, [clear]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    async function restore() {
      let saved: Session | null = null;
      try {
        saved = JSON.parse(sessionStorage.getItem(storageKey) ?? 'null') as Session | null;
      } catch { clear(); }
      if (!saved || typeof saved.access_token !== 'string' ||
          !Number.isFinite(Date.parse(saved.expires_at)) || Date.parse(saved.expires_at) <= Date.now()) {
        clear();
        setLoading(false);
        return;
      }
      configureAuth(saved.access_token, clear);
      try {
        const user = await apiRequest<User>('/api/v1/auth/me', { signal: controller.signal });
        if (!controller.signal.aborted) acceptSession({ ...saved, user });
      } catch (err) {
        if (controller.signal.aborted) return;
        if (err instanceof ApiError && err.status === 401) clear();
        else setError(errorMessage(err));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void restore();
    return () => controller.abort();
  }, [acceptSession, clear, attempt]);

  useEffect(() => () => window.clearTimeout(expiryTimer.current), []);

  async function logout() {
    try { await apiRequest<void>('/api/v1/auth/logout', { method: 'POST' }); }
    catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) throw err;
    }
    clear();
  }

  if (loading) return <main className="p-10" role="status">Restoring your session…</main>;
  if (error) return <main className="p-10"><p role="alert">{error}</p>
    <button className="button mt-4" onClick={() => setAttempt(value => value + 1)}>Retry connection</button>
    <button className="ml-4 underline" onClick={() => { clear(); setError(''); }}>Return to sign in</button>
  </main>;
  return <AuthContext.Provider value={{ user: session?.user ?? null, acceptSession, logout }}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) throw new Error('AuthProvider is required');
  return value;
}

export function ProtectedRoute() {
  const { user } = useAuth();
  const location = useLocation();
  return user ? <Outlet /> : <Navigate to="/login" replace state={{ from: location.pathname }} />;
}
