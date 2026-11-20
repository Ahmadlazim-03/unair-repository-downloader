const BASE = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '');

export type Health = {
  status: string; logged_in: boolean; username: string; retention_seconds: number;
  max_pages: number; vpn_enabled: boolean; vpn_active: boolean; warning: string;
  wireproxy_available: boolean;
};
export type Connectivity = { reachable: boolean; needs_vpn: boolean; message: string };
export type VpnProfile = { id: string; name: string };
export type LoginResult = {
  logged_in: boolean; username?: string; vpn_active?: boolean; warning?: string;
  needs_approval?: boolean; authorize_url?: string; connecting?: boolean;
};
export type VpnStatus = { state: 'idle' | 'waiting' | 'connecting' | 'active' | 'error'; message: string };
export type Program = { id: string; name: string; total: number };
export type Faculty = { name: string; total: number; programs: Program[] };
export type Work = { id: string; title: string; author: string; year: string; material: string };
export type ProgramWorks = { items: Work[]; total: number };
export type SearchResult = { items: Work[]; page: number; limit: number; total: number; pages: number; first: number; last: number };
export type Detail = {
  id: string; url: string; title: string; author: string; advisor: string; program: string;
  faculty: string; subject: string; language: string; published: string; year: string; has_reader: boolean;
};
export type Option = { value: string; label: string };
export type Options = { materials: Option[]; fields: Option[]; max_limit: number };
export type Ticket = { id: string; token: string; expires_at: number };
export type SavedFile = { path: string; folder: string; name: string; bytes: number };
export type Progress = {
  state: string; message: string; current: number; total: number; warning?: string | null;
  result?: { pages: number; bytes: number; title: string } | null; expires_at: number;
};

async function call(path: string, options: RequestInit = {}) {
  const response = await fetch(BASE + path, { ...options, cache: 'no-store', referrerPolicy: 'no-referrer' });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : `Server menjawab HTTP ${response.status}.`);
  }
  return response;
}

const json = async <T,>(path: string, options: RequestInit = {}): Promise<T> =>
  (await call(path, options)).json();

const post = (path: string, body?: unknown) =>
  json(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });

const query = (params: Record<string, string | number>) =>
  new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString();

export const api = {
  health: () => json<Health>('/health', { signal: AbortSignal.timeout(8000) }),
  connectivity: () => json<Connectivity>('/connectivity', { signal: AbortSignal.timeout(20000) }),
  options: () => json<Options>('/catalog/options'),
  login: (username: string, password: string, profileId = '') =>
    post('/login', { username, password, profile_id: profileId }) as Promise<LoginResult>,
  logout: () => post('/logout') as Promise<{ warning?: string }>,
  vpnStatus: () => json<VpnStatus>('/vpn/status', { signal: AbortSignal.timeout(8000) }),
  faculties: () => json<{ faculties: Faculty[] }>('/catalog/faculties', { signal: AbortSignal.timeout(45000) }),
  program: (id: string) => json<ProgramWorks>(`/catalog/programs/${id}`, { signal: AbortSignal.timeout(45000) }),
  search: (p: { keyword: string; field: string; material: string; page: number; limit: number }) =>
    json<SearchResult>(`/catalog/search?${query(p)}`, { signal: AbortSignal.timeout(45000) }),
  detail: (id: string) => json<Detail>(`/catalog/detail/${id}`, { signal: AbortSignal.timeout(30000) }),
  createJob: (catalogId: string) => post('/jobs', { catalog_id: catalogId }) as Promise<Ticket>,
  jobStatus: (t: Ticket) => json<Progress>(`/jobs/${t.id}`, { headers: { Authorization: `Bearer ${t.token}` }, signal: AbortSignal.timeout(15000) }),
  savePdf: (t: Ticket) => json<SavedFile>(`/jobs/${t.id}/save`, {
    method: 'POST', headers: { Authorization: `Bearer ${t.token}` },
    signal: AbortSignal.timeout(60000) }),
  deleteJob: (t: Ticket) => call(`/jobs/${t.id}`, { method: 'DELETE', headers: { Authorization: `Bearer ${t.token}` } }),
};
