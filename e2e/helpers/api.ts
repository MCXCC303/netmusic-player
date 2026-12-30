import { APIRequestContext, expect } from '@playwright/test';

export type Track = {
  id: number;
  source_path: string;
  source_sha256: string;
  source_ext: string;
  metadata: Record<string, any>;
  status: 'unpublished' | 'published' | 'withdrawn';
  source_invalid: boolean;
  short_hash: string | null;
  published_ext: string | null;
  duration_seconds: number | null;
  publish_mode: 'copy' | 'transcode';
  has_cover: boolean;
  cover_url: string | null;
  preview_available: boolean;
  preview_url: string | null;
  public_url: string | null;
  created_at: string;
  updated_at: string;
  published_at: string | null;
  withdrawn_at: string | null;
  expires_at: string | null;
};

export type JobItem = {
  track_id: number;
  title: string;
  source_path?: string;
  artist: string;
  status: 'queued' | 'running' | 'success' | 'failed' | 'cancelled';
  stage: string;
  progress: number;
  will_transcode: boolean;
  error: string | null;
  error_code: string | null;
  short_hash: string | null;
};

export type Job = {
  id: string;
  status: 'running' | 'completed' | 'cancelled';
  total: number;
  success_count: number;
  failed_count: number;
  cancelled_count: number;
  cancel_requested: boolean;
  items: JobItem[];
  transcode: Record<string, any>;
};

export type SessionInfo = {
  initialized: boolean;
  authenticated: boolean;
  csrf_token: string;
  ui: { language: string; theme: string };
  version: string;
};

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string | null,
    public body: any,
  ) {
    super(message);
  }
}

export class ApiClient {
  csrf = '';
  constructor(
    private ctx: APIRequestContext,
    private baseURL: string,
  ) {}

  async session(): Promise<SessionInfo> {
    const res = await this.ctx.get(`${this.baseURL}/api/auth/session`);
    expect(res.status(), 'GET /api/auth/session').toBe(200);
    const data = (await res.json()) as SessionInfo;
    this.csrf = data.csrf_token;
    return data;
  }

  async setup(password: string): Promise<SessionInfo> {
    await this.session();
    const res = await this.post('/api/auth/setup', { password });
    const data = (await res.json()) as SessionInfo;
    this.csrf = data.csrf_token ?? this.csrf;
    return data;
  }

  async login(password: string, remember = false): Promise<SessionInfo> {
    await this.session();
    const res = await this.post('/api/auth/login', { password, remember });
    const data = (await res.json()) as SessionInfo;
    this.csrf = data.csrf_token ?? this.csrf;
    return data;
  }

  async logout(): Promise<void> {
    await this.post('/api/auth/logout', {});
  }

  async ensureAuth(password: string): Promise<void> {
    const s = await this.session();
    if (!s.initialized) {
      await this.setup(password);
      return;
    }
    if (!s.authenticated) {
      await this.login(password);
    }
  }

  async request(method: string, path: string, data?: any, headers: Record<string, string> = {}) {
    const upper = method.toUpperCase();
    const needsCsrf = !['GET', 'HEAD'].includes(upper) && path.startsWith('/api/');
    if (needsCsrf && !this.csrf) await this.session();
    const h: Record<string, string> = { ...headers };
    if (needsCsrf) h['X-CSRF-Token'] = this.csrf;
    const res = await this.ctx.fetch(`${this.baseURL}${path}`, {
      method: upper,
      headers: h,
      ...(data !== undefined ? { data } : {}),
    });
    return res;
  }

  async post(path: string, data: any = {}, headers: Record<string, string> = {}) {
    return this.request('POST', path, data, headers);
  }

  async put(path: string, data: any = {}) {
    return this.request('PUT', path, data);
  }

  async del(path: string) {
    return this.request('DELETE', path);
  }

  async expectOk(res: { status(): number; text(): Promise<string> }, label = 'request') {
    const status = res.status();
    if (status >= 400) {
      const text = await res.text();
      throw new ApiError(`${label} failed: HTTP ${status} ${text}`, status, null, text);
    }
    return res;
  }

  async json<T = any>(res: any, label = 'request'): Promise<T> {
    const status = res.status();
    const text = await res.text();
    if (status >= 400) {
      let code: string | null = null;
      try {
        code = JSON.parse(text)?.error?.code ?? null;
      } catch {}
      throw new ApiError(`${label} failed: HTTP ${status} ${text}`, status, code, text);
    }
    return JSON.parse(text) as T;
  }

  // ---- typed helpers ----
  async tracks(): Promise<{ tracks: Track[]; counts: Record<string, number> }> {
    const res = await this.request('GET', '/api/tracks');
    return this.json(res, 'GET /api/tracks');
  }

  async track(id: number): Promise<Track> {
    const res = await this.request('GET', `/api/tracks/${id}`);
    const data = await this.json<{ track: Track }>(res, `GET /api/tracks/${id}`);
    return data.track;
  }

  async scanFolder(folder: string): Promise<any> {
    const res = await this.post('/api/library/scan', { path: folder });
    return this.json(res, 'scan');
  }

  async addTrack(file: string): Promise<any> {
    const res = await this.post('/api/library/add-track', { path: file });
    return this.json(res, 'add-track');
  }

  async checkSources(): Promise<any> {
    const res = await this.post('/api/library/check-sources', {});
    return this.json(res, 'check-sources');
  }

  async withdraw(id: number): Promise<Track> {
    const res = await this.post(`/api/tracks/${id}/withdraw`, {});
    return (await this.json<{ track: Track }>(res, 'withdraw')).track;
  }

  async restore(id: number): Promise<Track> {
    const res = await this.post(`/api/tracks/${id}/restore`, {});
    return (await this.json<{ track: Track }>(res, 'restore')).track;
  }

  async deleteArchive(id: number): Promise<any> {
    const res = await this.post(`/api/tracks/${id}/delete-archive`, {});
    return this.json(res, 'delete-archive');
  }

  async deleteTrack(id: number): Promise<any> {
    const res = await this.del(`/api/tracks/${id}`);
    return this.json(res, 'delete-track');
  }

  async createJob(trackIds: number[], transcode?: Record<string, any>): Promise<Job> {
    const body: any = { track_ids: trackIds };
    if (transcode) body.transcode = transcode;
    const res = await this.post('/api/publish/jobs', body);
    return this.json<Job>(res, 'create publish job');
  }

  async getJob(jobId: string): Promise<Job> {
    const res = await this.request('GET', `/api/publish/jobs/${jobId}`);
    return this.json<Job>(res, 'get publish job');
  }

  async cancelJob(jobId: string): Promise<Job> {
    const res = await this.post(`/api/publish/jobs/${jobId}/cancel`, {});
    return this.json<Job>(res, 'cancel publish job');
  }

  async waitJob(jobId: string, timeoutMs = 90_000): Promise<Job> {
    const deadline = Date.now() + timeoutMs;
    let last: Job | null = null;
    while (Date.now() < deadline) {
      last = await this.getJob(jobId);
      if (last.status !== 'running') return last;
      await new Promise((r) => setTimeout(r, 150));
    }
    throw new Error(`job ${jobId} still running after ${timeoutMs}ms: ${JSON.stringify(last)}`);
  }

  async publishAndWait(trackIds: number[], transcode?: Record<string, any>, timeoutMs = 90_000): Promise<Job> {
    const job = await this.createJob(trackIds, transcode);
    return this.waitJob(job.id, timeoutMs);
  }

  async renderPrint(trackIds: number[]): Promise<any> {
    const res = await this.post('/api/print/render', { track_ids: trackIds });
    return this.json(res, 'print render');
  }

  async getSettings(): Promise<any> {
    const res = await this.request('GET', '/api/settings');
    return this.json(res, 'GET settings');
  }

  async updateSettings(payload: any): Promise<any> {
    const res = await this.put('/api/settings', payload);
    return this.json(res, 'PUT settings');
  }

  async browse(path?: string, mode: 'dirs' | 'files' = 'files'): Promise<any> {
    const q = new URLSearchParams();
    if (path) q.set('path', path);
    q.set('mode', mode);
    const res = await this.request('GET', `/api/browse?${q.toString()}`);
    return this.json(res, 'GET browse');
  }
}
