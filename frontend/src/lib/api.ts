import type {
  ApiErrorEnvelope,
  AuthSessionResponse,
  CandidateProfile,
  CandidateProfileUpdate,
  DashboardSummaryResponse,
  HealthCheckResponse,
  ResumeDetail,
  ResumeSearchResponse,
  ResumeSummary,
  UserResponse,
} from '../types/api';

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, '') || '';
const API_PREFIX = `${API_BASE_URL}/api/v1`;

const LEGACY_ACCESS_TOKEN_KEY = 'careerpilot_access_token';
const LEGACY_REFRESH_TOKEN_KEY = 'careerpilot_refresh_token';
const REFRESH_LOCK_KEY = 'careerpilot.auth.refresh_lock';
const AUTH_REFRESH_LOCK_NAME = 'careerpilot_auth_refresh';
export const AUTH_SESSION_EPOCH_KEY = 'careerpilot.auth.session_epoch';
export const AUTH_BROADCAST_CHANNEL_NAME = 'careerpilot_auth';
export const CSRF_COOKIE_NAME = 'cp_csrf';
export const CSRF_HEADER_NAME = 'X-CSRF-Token';

const STATE_CHANGING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

const TAB_ID =
  typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `tab_${Math.random().toString(36).slice(2)}`;

export function getAuthTabId(): string {
  return TAB_ID;
}

export type AuthSyncMessage =
  | {
      type: 'TOKEN_REFRESHED' | 'LOGIN';
      epoch: string;
      sourceTabId: string;
    }
  | {
      type: 'LOGOUT';
      sourceTabId: string;
    };

export function clearLegacyTokenStorage(): void {
  try {
    localStorage.removeItem(LEGACY_ACCESS_TOKEN_KEY);
    localStorage.removeItem(LEGACY_REFRESH_TOKEN_KEY);
  } catch {
    // Ignore storage access errors in restricted contexts.
  }
}

export function getCsrfToken(): string | null {
  if (typeof document === 'undefined' || !document.cookie) {
    return null;
  }
  const cookies = document.cookie.split(';');
  const prefix = `${CSRF_COOKIE_NAME}=`;
  for (const rawCookie of cookies) {
    const trimmed = rawCookie.trim();
    if (trimmed.startsWith(prefix)) {
      const value = trimmed.slice(prefix.length);
      if (!value) {
        return null;
      }
      try {
        return decodeURIComponent(value);
      } catch {
        return value;
      }
    }
  }
  return null;
}

export function getAuthEpoch(): string | null {
  try {
    return localStorage.getItem(AUTH_SESSION_EPOCH_KEY);
  } catch {
    return null;
  }
}

export function bumpAuthEpoch(): string {
  const next = `${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
  try {
    localStorage.setItem(AUTH_SESSION_EPOCH_KEY, next);
  } catch {
    // Ignore storage access errors.
  }
  return next;
}

export function clearAuthEpoch(): void {
  try {
    localStorage.removeItem(AUTH_SESSION_EPOCH_KEY);
  } catch {
    // Ignore storage access errors.
  }
}

export function broadcastAuthEvent(
  event: { type: 'TOKEN_REFRESHED' | 'LOGIN'; epoch: string } | { type: 'LOGOUT' },
): void {
  if (typeof BroadcastChannel === 'undefined') {
    return;
  }
  try {
    const channel = new BroadcastChannel(AUTH_BROADCAST_CHANNEL_NAME);
    const payload: AuthSyncMessage = { ...event, sourceTabId: TAB_ID };
    channel.postMessage(payload);
    channel.close();
  } catch {
    // Ignore BroadcastChannel failures in restricted environments.
  }
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string | null;

  constructor(
    message: string,
    status: number,
    code = 'API_ERROR',
    requestId?: string | null,
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

function attachCsrfHeaderIfNeeded(headers: Headers, method?: string): void {
  const normalizedMethod = (method || 'GET').toUpperCase();
  if (!STATE_CHANGING_METHODS.has(normalizedMethod)) {
    return;
  }
  if (!headers.has(CSRF_HEADER_NAME)) {
    const csrfToken = getCsrfToken();
    if (csrfToken) {
      headers.set(CSRF_HEADER_NAME, csrfToken);
    }
  }
}

let refreshPromise: Promise<boolean> | null = null;
const DEFAULT_LOCK_LEASE_MS = 10_000;
const DEFAULT_LOCK_WAIT_TIMEOUT_MS = 8_000;
const DEFAULT_LOCK_POLL_MS = 40;
const DEFAULT_LOCK_VERIFY_DELAY_MS = 5;

export interface RefreshLockConfig {
  leaseMs: number;
  waitTimeoutMs: number;
  pollMs: number;
  verifyDelayMs: number;
}

let refreshLockConfig: RefreshLockConfig = {
  leaseMs: DEFAULT_LOCK_LEASE_MS,
  waitTimeoutMs: DEFAULT_LOCK_WAIT_TIMEOUT_MS,
  pollMs: DEFAULT_LOCK_POLL_MS,
  verifyDelayMs: DEFAULT_LOCK_VERIFY_DELAY_MS,
};

export function configureRefreshLockForTests(overrides?: Partial<RefreshLockConfig>): void {
  refreshLockConfig = {
    leaseMs: overrides?.leaseMs ?? DEFAULT_LOCK_LEASE_MS,
    waitTimeoutMs: overrides?.waitTimeoutMs ?? DEFAULT_LOCK_WAIT_TIMEOUT_MS,
    pollMs: overrides?.pollMs ?? DEFAULT_LOCK_POLL_MS,
    verifyDelayMs: overrides?.verifyDelayMs ?? DEFAULT_LOCK_VERIFY_DELAY_MS,
  };
}

let lockLeaseSequence = 0;

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

interface RefreshLockLease {
  owner: string;
  expiresAt: number;
}

function readRefreshLock(): RefreshLockLease | null {
  try {
    const raw = localStorage.getItem(REFRESH_LOCK_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<RefreshLockLease>;
    if (typeof parsed.owner === 'string' && typeof parsed.expiresAt === 'number') {
      return { owner: parsed.owner, expiresAt: parsed.expiresAt };
    }
  } catch {
    // Corrupted lock entry is treated as expired/absent.
  }
  return null;
}

type LocalLockResult = { acquired: true; value: boolean } | { acquired: false };

async function withLocalStorageRefreshLock(
  fn: () => Promise<boolean>,
): Promise<LocalLockResult> {
  const { leaseMs, waitTimeoutMs, pollMs, verifyDelayMs } = refreshLockConfig;
  const ownerToken = `${TAB_ID}:${++lockLeaseSequence}`;
  const deadline = Date.now() + waitTimeoutMs;
  let acquired = false;

  while (Date.now() < deadline) {
    const existing = readRefreshLock();
    if (existing && existing.expiresAt > Date.now() && existing.owner !== ownerToken) {
      await delay(pollMs);
      continue;
    }

    const lease: RefreshLockLease = {
      owner: ownerToken,
      expiresAt: Date.now() + leaseMs,
    };
    try {
      localStorage.setItem(REFRESH_LOCK_KEY, JSON.stringify(lease));
    } catch {
      return { acquired: false };
    }

    await delay(verifyDelayMs);
    const confirmed = readRefreshLock();
    if (confirmed?.owner === ownerToken && confirmed.expiresAt > Date.now()) {
      acquired = true;
      break;
    }
  }

  if (!acquired) {
    return { acquired: false };
  }

  const renewIntervalMs = Math.max(10, Math.floor(leaseMs / 3));
  const renewTimer = setInterval(() => {
    try {
      const current = readRefreshLock();
      if (current?.owner === ownerToken) {
        const renewed: RefreshLockLease = {
          owner: ownerToken,
          expiresAt: Date.now() + leaseMs,
        };
        localStorage.setItem(REFRESH_LOCK_KEY, JSON.stringify(renewed));
      }
    } catch {
      // Ignore transient storage errors during lease renewal.
    }
  }, renewIntervalMs);

  try {
    return { acquired: true, value: await fn() };
  } finally {
    clearInterval(renewTimer);
    try {
      const current = readRefreshLock();
      if (current?.owner === ownerToken) {
        localStorage.removeItem(REFRESH_LOCK_KEY);
      }
    } catch {
      // Ignore storage cleanup failure.
    }
  }
}

async function withCrossTabRefreshLock(
  fn: () => Promise<boolean>,
  failedAuthEpoch?: string | null,
): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.locks && typeof navigator.locks.request === 'function') {
    return navigator.locks.request(AUTH_REFRESH_LOCK_NAME, fn);
  }
  const result = await withLocalStorageRefreshLock(fn);
  if (!result.acquired) {
    const currentEpoch = getAuthEpoch();
    return Boolean(getCsrfToken() && currentEpoch && currentEpoch !== failedAuthEpoch);
  }
  return result.value;
}

export async function refreshAccessToken(
  failedAuthEpoch?: string | null,
): Promise<boolean> {
  if (!getCsrfToken()) {
    return false;
  }

  if (!refreshPromise) {
    refreshPromise = withCrossTabRefreshLock(async () => {
      try {
        const csrfToken = getCsrfToken();
        if (!csrfToken) {
          return false;
        }
        const currentEpoch = getAuthEpoch();
        // Another tab already rotated the HttpOnly cookie session while we waited.
        if (currentEpoch && currentEpoch !== failedAuthEpoch) {
          return true;
        }

        const headers = new Headers({ 'Content-Type': 'application/json' });
        headers.set(CSRF_HEADER_NAME, csrfToken);

        const res = await fetch(`${API_PREFIX}/auth/refresh`, {
          method: 'POST',
          credentials: 'include',
          headers,
        });
        if (!res.ok) {
          if (res.status !== 429 && res.status < 500) {
            clearAuthEpoch();
            broadcastAuthEvent({ type: 'LOGOUT' });
          }
          return false;
        }
        const nextEpoch = bumpAuthEpoch();
        broadcastAuthEvent({ type: 'TOKEN_REFRESHED', epoch: nextEpoch });
        return true;
      } catch {
        return false;
      }
    }, failedAuthEpoch).finally(() => {
      refreshPromise = null;
    });
  }

  return refreshPromise;
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  retryOnUnauthorized = true,
): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has('Content-Type') && options.body && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }
  attachCsrfHeaderIfNeeded(headers, options.method);

  const requestEpoch = getAuthEpoch();
  const response = await fetch(`${API_PREFIX}${path}`, {
    ...options,
    credentials: 'include',
    headers,
  });

  if (response.status === 401 && retryOnUnauthorized && getCsrfToken()) {
    const refreshed = await refreshAccessToken(requestEpoch);
    if (refreshed) {
      const retryHeaders = new Headers(options.headers);
      if (!retryHeaders.has('Content-Type') && options.body && !(options.body instanceof FormData)) {
        retryHeaders.set('Content-Type', 'application/json');
      }
      retryHeaders.delete(CSRF_HEADER_NAME);
      attachCsrfHeaderIfNeeded(retryHeaders, options.method);
      return request<T>(path, { ...options, headers: retryHeaders }, false);
    }
  }

  if (!response.ok) {
    throw await parseApiError(response, `Request failed with status ${response.status}`);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

function sendUploadXhr(
  file: File,
  options: {
    title?: string;
    replaceResumeId?: string;
    onProgress?: (percent: number) => void;
  },
): Promise<ResumeDetail> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_PREFIX}/resumes/upload`);
    xhr.withCredentials = true;

    const csrfToken = getCsrfToken();
    if (csrfToken) {
      xhr.setRequestHeader(CSRF_HEADER_NAME, csrfToken);
    }

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && options.onProgress) {
        options.onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(JSON.parse(xhr.responseText) as ResumeDetail);
        return;
      }
      let message = `Upload failed with status ${xhr.status}`;
      let code = 'UPLOAD_ERROR';
      let requestId: string | null | undefined;
      try {
        const payload = JSON.parse(xhr.responseText) as Partial<ApiErrorEnvelope>;
        if (payload.error) {
          message = payload.error.message || message;
          code = payload.error.code || code;
          requestId = payload.error.request_id;
        }
      } catch {
        // Non-JSON error response
      }
      reject(new ApiError(message, xhr.status, code, requestId));
    };

    xhr.onerror = () => {
      reject(new ApiError('Network error while uploading resume', 0, 'NETWORK_ERROR'));
    };

    const formData = new FormData();
    formData.append('file', file);
    if (options.title) {
      formData.append('title', options.title);
    }
    if (options.replaceResumeId) {
      formData.append('replace_resume_id', options.replaceResumeId);
    }
    xhr.send(formData);
  });
}

export async function uploadResumeWithProgress(
  file: File,
  options: {
    title?: string;
    replaceResumeId?: string;
    onProgress?: (percent: number) => void;
  } = {},
): Promise<ResumeDetail> {
  const initialEpoch = getAuthEpoch();
  try {
    return await sendUploadXhr(file, options);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401 && getCsrfToken()) {
      const refreshed = await refreshAccessToken(initialEpoch);
      if (refreshed) {
        return sendUploadXhr(file, options);
      }
    }
    throw err;
  }
}

async function parseApiError(res: Response, defaultMessage: string): Promise<ApiError> {
  let message = defaultMessage;
  let code = 'HTTP_ERROR';
  let requestId: string | null | undefined;
  try {
    const payload = (await res.json()) as Partial<ApiErrorEnvelope>;
    if (payload.error) {
      message = payload.error.message || message;
      code = payload.error.code || code;
      requestId = payload.error.request_id;
    }
  } catch {
    // Non-JSON error response
  }
  return new ApiError(message, res.status, code, requestId);
}

async function fetchDownloadBlob(id: string, retryOnUnauthorized = true): Promise<Blob> {
  const requestEpoch = getAuthEpoch();
  const res = await fetch(`${API_PREFIX}/resumes/${id}/download`, {
    credentials: 'include',
  });

  if (res.status === 401 && retryOnUnauthorized && getCsrfToken()) {
    const refreshed = await refreshAccessToken(requestEpoch);
    if (refreshed) {
      return fetchDownloadBlob(id, false);
    }
  }

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to download resume');
  }
  return res.blob();
}

export const apiClient = {
  getHealth: () => request<HealthCheckResponse>('/health', {}, false),
  register: (payload: { email: string; password: string; full_name: string }) =>
    request<UserResponse>('/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
    }, false),
  login: (payload: { email: string; password: string }) =>
    request<AuthSessionResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    }, false),
  logout: async (): Promise<void> => {
    const headers = new Headers({ 'Content-Type': 'application/json' });
    attachCsrfHeaderIfNeeded(headers, 'POST');
    let res: Response;
    try {
      res = await fetch(`${API_PREFIX}/auth/logout`, {
        method: 'POST',
        credentials: 'include',
        headers,
        body: JSON.stringify({}),
      });
    } catch {
      throw new ApiError(
        'Network error while signing out. Please check your connection and try again.',
        0,
        'NETWORK_ERROR',
      );
    }
    // 2xx confirms server revocation + cookie deletion; 401 confirms session invalidation + cookie cleanup.
    if (res.ok || res.status === 401) {
      return;
    }
    throw await parseApiError(res, `Logout failed with status ${res.status}`);
  },
  getMe: () => request<UserResponse>('/auth/me'),
  getDashboardSummary: () => request<DashboardSummaryResponse>('/dashboard/summary'),

  // Phase 2: Resumes & Profile
  listResumes: () => request<ResumeSummary[]>('/resumes'),
  getResume: (id: string) => request<ResumeDetail>(`/resumes/${id}`),
  deleteResume: (id: string) =>
    request<{ message: string }>(`/resumes/${id}`, { method: 'DELETE' }),
  downloadResumeBlob: (id: string): Promise<Blob> => fetchDownloadBlob(id),
  searchResumes: (payload: { query: string; top_k?: number; resume_id?: string }) =>
    request<ResumeSearchResponse>('/resumes/search', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getProfile: () => request<CandidateProfile>('/profile'),
  updateProfile: (payload: CandidateProfileUpdate) =>
    request<CandidateProfile>('/profile', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
};
