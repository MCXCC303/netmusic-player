import type {
  AddTrackResult,
  ArchiveDeleteResult,
  BrowseResponse,
  CheckResult,
  Job,
  JobsResponse,
  PrintResult,
  ScanResult,
  SessionPayload,
  SettingsPayload,
  SettingsResponse,
  Track,
  TracksResponse,
  TranscodeOverride,
} from './types';

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly details: unknown;
  readonly serverMessage: string;

  constructor(code: string, status: number, details: unknown, serverMessage: string) {
    super(serverMessage || code);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.details = details;
    this.serverMessage = serverMessage;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

export function errorCode(error: unknown): string {
  if (error instanceof ApiError) return error.code;
  return 'unknown_error';
}

export function errorDetails(error: unknown): unknown {
  if (error instanceof ApiError) return error.details;
  return undefined;
}

let csrfToken = '';
let unauthorizedHandler: (() => void) | null = null;

export function setCsrfToken(token: string): void {
  csrfToken = token || '';
}

export function getCsrfToken(): string {
  return csrfToken;
}

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
  skipAuthHandler?: boolean;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = (options.method ?? 'GET').toUpperCase();
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && method !== 'HEAD' && csrfToken) {
    headers['X-CSRF-Token'] = csrfToken;
  }

  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      credentials: 'same-origin',
      cache: 'no-store',
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new ApiError('network_error', 0, undefined, 'Network request failed');
  }

  let data: unknown = null;
  const text = await response.text();
  if (text.length > 0) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }

  if (!response.ok) {
    let code = 'http_' + String(response.status);
    let message = response.statusText || 'Request failed';
    let details: unknown = undefined;
    if (data && typeof data === 'object' && 'error' in data) {
      const body = (data as { error?: { code?: unknown; message?: unknown; details?: unknown } }).error;
      if (body && typeof body === 'object') {
        if (typeof body.code === 'string') code = body.code;
        if (typeof body.message === 'string') message = body.message;
        details = body.details;
      }
    } else if (response.status === 401) {
      code = 'unauthenticated';
    }
    const apiError = new ApiError(code, response.status, details, message);
    if (response.status === 401 && code === 'unauthenticated' && !options.skipAuthHandler) {
      unauthorizedHandler?.();
    }
    throw apiError;
  }

  return data as T;
}

function query(params: Record<string, string | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') search.set(key, value);
  }
  const s = search.toString();
  return s ? '?' + s : '';
}

export const api = {
  session: () => request<SessionPayload>('/api/auth/session', { skipAuthHandler: true }),
  setupPassword: (password: string) =>
    request<SessionPayload>('/api/auth/setup', { method: 'POST', body: { password }, skipAuthHandler: true }),
  login: (password: string, remember: boolean) =>
    request<SessionPayload>('/api/auth/login', { method: 'POST', body: { password, remember }, skipAuthHandler: true }),
  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST', skipAuthHandler: true }),
  changePassword: (current_password: string, new_password: string) =>
    request<SessionPayload>('/api/auth/password', { method: 'POST', body: { current_password, new_password } }),

  tracks: () => request<TracksResponse>('/api/tracks'),
  addTrack: (path: string) => request<AddTrackResult>('/api/library/add-track', { method: 'POST', body: { path } }),
  scanFolder: (path: string) => request<ScanResult>('/api/library/scan', { method: 'POST', body: { path } }),
  checkSources: () => request<CheckResult>('/api/library/check-sources', { method: 'POST' }),
  browse: (path: string | undefined, mode: 'dirs' | 'files') =>
    request<BrowseResponse>('/api/browse' + query({ path, mode })),

  withdraw: (id: number) => request<{ track: Track }>('/api/tracks/' + String(id) + '/withdraw', { method: 'POST' }),
  restore: (id: number) => request<{ track: Track }>('/api/tracks/' + String(id) + '/restore', { method: 'POST' }),
  deleteArchive: (id: number) =>
    request<ArchiveDeleteResult>('/api/tracks/' + String(id) + '/delete-archive', { method: 'POST' }),
  deleteTrack: (id: number) => request<{ deleted: boolean }>('/api/tracks/' + String(id), { method: 'DELETE' }),

  listJobs: () => request<JobsResponse>('/api/publish/jobs'),
  getJob: (id: string) => request<Job>('/api/publish/jobs/' + encodeURIComponent(id)),
  createJob: (track_ids: number[], transcode?: TranscodeOverride | null) =>
    request<Job>('/api/publish/jobs', {
      method: 'POST',
      body: transcode ? { track_ids, transcode } : { track_ids },
    }),
  cancelJob: (id: string) =>
    request<Job>('/api/publish/jobs/' + encodeURIComponent(id) + '/cancel', { method: 'POST' }),

  renderPrint: (track_ids: number[]) =>
    request<PrintResult>('/api/print/render', { method: 'POST', body: { track_ids } }),

  getSettings: () => request<SettingsResponse>('/api/settings'),
  putSettings: (payload: SettingsPayload) =>
    request<SettingsResponse>('/api/settings', { method: 'PUT', body: payload }),
};
