const baseUrl = (import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000').replace(/\/$/, '');
let accessToken: string | null = null;
let onUnauthorized: (() => void) | undefined;

export function configureAuth(token: string | null, expired?: () => void) {
  accessToken = token;
  onUnauthorized = expired;
}

export class ApiError extends Error {
  constructor(message: string, public status: number, public requestId?: string) {
    super(message);
    this.name = 'ApiError';
  }
}

export async function apiRequest<T>(path: string, options: RequestInit = {}, timeoutMs = 15000): Promise<T> {
  const token = accessToken;
  const headers = new Headers(options.headers);
  headers.set('Accept', 'application/json');
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  if (token) headers.set('Authorization', `Bearer ${token}`);
  let response: Response;
  try {
    response = await fetch(`${baseUrl}${path}`, {
      ...options, headers, cache: 'no-store',
      signal: options.signal ? AbortSignal.any([options.signal, AbortSignal.timeout(timeoutMs)]) : AbortSignal.timeout(timeoutMs),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new ApiError('Unable to reach the API. Make sure the backend is running.', 0);
  }
  if (!response.ok) {
    if (response.status === 401 && token && token === accessToken) onUnauthorized?.();
    const payload = await response.json().catch(() => null);
    throw new ApiError(payload?.error?.message ?? 'The request could not be completed.',
      response.status, response.headers.get('X-Request-ID') ?? undefined);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export interface ApplicationInfo { name: string; version: string; module: string }
export interface User { id: string; email: string; name: string }
export interface Session { access_token: string; expires_at: string; user: User }
export interface Workspace { id: string; name: string; role: 'owner' | 'member'; corpus_revision: number }
export interface Member { user_id: string; name: string; email: string; role: 'owner' | 'member' }
export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.';
}
