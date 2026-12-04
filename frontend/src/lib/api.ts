import type {
  ApiErrorEnvelope,
  CandidateProfile,
  CandidateProfileUpdate,
  DashboardSummaryResponse,
  HealthCheckResponse,
  ResumeDetail,
  ResumeSearchResponse,
  ResumeSummary,
  TokenResponse,
  UserResponse,
} from '../types/api';

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, '') || '';
const API_PREFIX = `${API_BASE_URL}/api/v1`;

const ACCESS_TOKEN_KEY = 'careerpilot_access_token';
const REFRESH_TOKEN_KEY = 'careerpilot_refresh_token';
const REFRESH_LOCK_KEY = 'careerpilot.auth.refresh_lock';
const AUTH_REFRESH_LOCK_NAME = 'careerpilot_auth_refresh';
export const AUTH_BROADCAST_CHANNEL_NAME = 'careerpilot_auth';
export const AUTH_ACCESS_TOKEN_KEY = ACCESS_TOKEN_KEY;
export const AUTH_REFRESH_TOKEN_KEY = REFRESH_TOKEN_KEY;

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
      tokens: TokenResponse;
      sourceTabId: string;
    }
  | {
      type: 'LOGOUT';
      sourceTabId: string;
    };

export function broadcastAuthEvent(
  event: { type: 'TOKEN_REFRESHED' | 'LOGIN'; tokens: TokenResponse } | { type: 'LOGOUT' },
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

export const tokenStorage = {
  getAccessToken: () => localStorage.getItem(ACCESS_TOKEN_KEY),
  getRefreshToken: () => localStorage.getItem(REFRESH_TOKEN_KEY),
  setTokens: (tokens: TokenResponse) => {
    localStorage.setItem(ACCESS_TOKEN_KEY, tokens.access_token);
    localStorage.setItem(REFRESH_TOKEN_KEY, tokens.refresh_token);
  },
  clear: () => {
    localStorage.removeItem(ACCESS_TOKEN_KEY);
    localStorage.removeItem(REFRESH_TOKEN_KEY);
  },
};

let refreshPromise: Promise<string | null> | null = null;
const LOCK_LEASE_MS = 10_000;
const LOCK_WAIT_TIMEOUT_MS = 8_000;
const LOCK_POLL_MS = 40;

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

async function withLocalStorageRefreshLock(
  fn: () => Promise<string | null>,
): Promise<string | null> {
  const deadline = Date.now() + LOCK_WAIT_TIMEOUT_MS;
  let acquired = false;

  while (Date.now() < deadline) {
    const existing = readRefreshLock();
    if (existing && existing.expiresAt > Date.now() && existing.owner !== TAB_ID) {
      await delay(LOCK_POLL_MS);
      continue;
    }

    const lease: RefreshLockLease = {
      owner: TAB_ID,
      expiresAt: Date.now() + LOCK_LEASE_MS,
    };
    try {
      localStorage.setItem(REFRESH_LOCK_KEY, JSON.stringify(lease));
    } catch {
      // Storage unavailable: proceed without cross-tab lock rather than blocking login.
      return fn();
    }

    // Brief yield to resolve same-tick races between tabs sharing storage.
    await delay(5);
    const confirmed = readRefreshLock();
    if (confirmed?.owner === TAB_ID) {
      acquired = true;
      break;
    }
  }

  try {
    return await fn();
  } finally {
    if (acquired) {
      const current = readRefreshLock();
      if (current?.owner === TAB_ID) {
        localStorage.removeItem(REFRESH_LOCK_KEY);
      }
    }
  }
}

async function withCrossTabRefreshLock(
  fn: () => Promise<string | null>,
): Promise<string | null> {
  if (typeof navigator !== 'undefined' && navigator.locks && typeof navigator.locks.request === 'function') {
    return navigator.locks.request(AUTH_REFRESH_LOCK_NAME, fn);
  }
  return withLocalStorageRefreshLock(fn);
}

export async function refreshAccessToken(
  failedAccessToken?: string | null,
): Promise<string | null> {
  const refreshToken = tokenStorage.getRefreshToken();
  if (!refreshToken) return null;

  if (!refreshPromise) {
    refreshPromise = withCrossTabRefreshLock(async () => {
      try {
        const latestRefresh = tokenStorage.getRefreshToken();
        const latestAccess = tokenStorage.getAccessToken();
        if (!latestRefresh) {
          return null;
        }
        // Another tab already rotated tokens while we waited on the lock.
        if (failedAccessToken && latestAccess && latestAccess !== failedAccessToken) {
          return latestAccess;
        }

        const res = await fetch(`${API_PREFIX}/auth/refresh`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: latestRefresh }),
        });
        if (!res.ok) {
          if (res.status !== 429 && res.status < 500) {
            tokenStorage.clear();
            broadcastAuthEvent({ type: 'LOGOUT' });
          }
          return null;
        }
        const tokens = (await res.json()) as TokenResponse;
        tokenStorage.setTokens(tokens);
        broadcastAuthEvent({ type: 'TOKEN_REFRESHED', tokens });
        return tokens.access_token;
      } catch {
        return null;
      } finally {
        refreshPromise = null;
      }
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

  const token = tokenStorage.getAccessToken();
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const response = await fetch(`${API_PREFIX}${path}`, {
    ...options,
    headers,
  });

  const usedToken =
    headers.get('Authorization')?.replace(/^Bearer\s+/i, '') ?? token;

  if (response.status === 401 && retryOnUnauthorized && tokenStorage.getRefreshToken()) {
    const nextToken = await refreshAccessToken(usedToken);
    if (nextToken) {
      headers.set('Authorization', `Bearer ${nextToken}`);
      return request<T>(path, { ...options, headers }, false);
    }
  }

  if (!response.ok) {
    let message = `Request failed with status ${response.status}`;
    let code = 'HTTP_ERROR';
    let requestId: string | null | undefined;
    try {
      const payload = (await response.json()) as Partial<ApiErrorEnvelope>;
      if (payload.error) {
        message = payload.error.message || message;
        code = payload.error.code || code;
        requestId = payload.error.request_id;
      }
    } catch {
      // Fallback to status message when body is non-JSON
    }
    throw new ApiError(message, response.status, code, requestId);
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
  accessToken: string | null,
): Promise<ResumeDetail> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_PREFIX}/resumes/upload`);

    if (accessToken) {
      xhr.setRequestHeader('Authorization', `Bearer ${accessToken}`);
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
  const initialToken = tokenStorage.getAccessToken();
  try {
    return await sendUploadXhr(file, options, initialToken);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401 && tokenStorage.getRefreshToken()) {
      const nextToken = await refreshAccessToken(initialToken);
      if (nextToken) {
        return sendUploadXhr(file, options, nextToken);
      }
    }
    throw err;
  }
}

async function fetchDownloadBlob(id: string, retryOnUnauthorized = true): Promise<Blob> {
  const token = tokenStorage.getAccessToken();
  const res = await fetch(`${API_PREFIX}/resumes/${id}/download`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });

  if (res.status === 401 && retryOnUnauthorized && tokenStorage.getRefreshToken()) {
    const nextToken = await refreshAccessToken(token);
    if (nextToken) {
      return fetchDownloadBlob(id, false);
    }
  }

  if (!res.ok) {
    let message = 'Failed to download resume';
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
    throw new ApiError(message, res.status, code, requestId);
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
    request<TokenResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    }, false),
  logout: async (refreshToken?: string | null, accessToken?: string | null): Promise<void> => {
    const effectiveRefresh = refreshToken ?? tokenStorage.getRefreshToken();
    const effectiveAccess = accessToken ?? tokenStorage.getAccessToken();
    if (!effectiveRefresh && !effectiveAccess) {
      return;
    }
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (effectiveAccess) {
      headers.Authorization = `Bearer ${effectiveAccess}`;
    }
    await fetch(`${API_PREFIX}/auth/logout`, {
      method: 'POST',
      headers,
      body: JSON.stringify(effectiveRefresh ? { refresh_token: effectiveRefresh } : {}),
    });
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
