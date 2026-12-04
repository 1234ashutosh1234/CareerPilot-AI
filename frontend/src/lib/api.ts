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

async function refreshAccessToken(): Promise<string | null> {
  const refreshToken = tokenStorage.getRefreshToken();
  if (!refreshToken) return null;

  if (!refreshPromise) {
    refreshPromise = (async () => {
      try {
        const res = await fetch(`${API_PREFIX}/auth/refresh`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: refreshToken }),
        });
        if (!res.ok) {
          tokenStorage.clear();
          return null;
        }
        const tokens = (await res.json()) as TokenResponse;
        tokenStorage.setTokens(tokens);
        return tokens.access_token;
      } catch {
        return null;
      } finally {
        refreshPromise = null;
      }
    })();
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

  if (response.status === 401 && retryOnUnauthorized && tokenStorage.getRefreshToken()) {
    const nextToken = await refreshAccessToken();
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
  try {
    return await sendUploadXhr(file, options, tokenStorage.getAccessToken());
  } catch (err) {
    if (err instanceof ApiError && err.status === 401 && tokenStorage.getRefreshToken()) {
      const nextToken = await refreshAccessToken();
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
    const nextToken = await refreshAccessToken();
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
