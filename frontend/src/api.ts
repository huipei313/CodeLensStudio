import type {
  Audit,
  FileView,
  FunctionView,
  Job,
  Listing,
  NoiseSettings,
  Note,
  Overview,
  Project,
  SearchHit,
  Slice,
  StorageItem,
  SystemInfo,
  TextQuery,
  TextSearch,
  TreeDir,
  UpdateStatus,
  VariableView,
  WindowLook,
} from './types';

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    window.dispatchEvent(new Event('service-lost'));
    throw new ApiError('连接不到本地服务，请确认 CodeLens Studio 仍在运行。', 0);
  }
  if (response.status === 401 && url !== '/api/session') window.dispatchEvent(new Event('session-expired'));
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    const detail = typeof body?.detail === 'string' ? body.detail : `请求失败（${response.status}）`;
    throw new ApiError(detail, response.status);
  }
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

export function download(url: string) {
  const link = document.createElement('a');
  link.href = url;
  link.download = '';
  link.click();
}

export function send<T>(method: string, url: string, body?: unknown): Promise<T> {
  if (body === undefined) return request<T>(url, { method });
  return request<T>(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

function query(parameters: Record<string, string | number | boolean | string[]>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(parameters)) {
    for (const item of Array.isArray(value) ? value : [value]) search.append(key, String(item));
  }
  return `?${search}`;
}

const base = (pid: string) => `/api/projects/${pid}`;

export const api = {
  projects: () => request<Project[]>('/api/projects'),
  browse: (path: string) => request<Listing>(`/api/fs${query({ path })}`),
  importLocal: (path: string) => send<Job>('POST', '/api/projects/local', { path }),
  importGithub: (url: string, refresh = false) => send<Job>('POST', '/api/projects/github', { url, refresh }),
  open: (pid: string, refresh = false) => send<Job>('POST', `${base(pid)}/open${query({ refresh: String(refresh) })}`),
  remove: (pid: string) => send<void>('DELETE', base(pid)),
  job: (id: string) => request<Job>(`/api/jobs/${id}`),
  overview: (pid: string) => request<Overview>(base(pid)),
  tree: (pid: string) => request<TreeDir>(`${base(pid)}/tree`),
  file: (pid: string, path: string) => request<FileView>(`${base(pid)}/file${query({ path })}`),
  function: (pid: string, id: string) => request<FunctionView>(`${base(pid)}/function${query({ id })}`),
  variable: (pid: string, id: string) => request<VariableView>(`${base(pid)}/variable${query({ id })}`),
  slice: (pid: string, id: string, depth: number, expand: string[]) =>
    request<Slice>(`${base(pid)}/slice${query({ function: id, depth, expand })}`),
  audit: (pid: string) => request<Audit>(`${base(pid)}/audit`),
  search: (pid: string, q: string, signal: AbortSignal) =>
    request<SearchHit[]>(`${base(pid)}/search${query({ q })}`, { signal }),
  text: (pid: string, options: TextQuery, signal: AbortSignal) =>
    request<TextSearch>(`${base(pid)}/text${query({ ...options })}`, { signal }),
  saveNoise: (pid: string, settings: NoiseSettings) => send<Overview>('PUT', `${base(pid)}/noise`, settings),
  notes: (pid: string) => request<Note[]>(`${base(pid)}/notes`),
  addNote: (pid: string, note: Pick<Note, 'file' | 'function' | 'line' | 'text'>) =>
    send<Note>('POST', `${base(pid)}/notes`, note),
  updateNote: (pid: string, id: string, text: string) => send<Note>('PUT', `${base(pid)}/notes/${id}`, { text }),
  deleteNote: (pid: string, id: string) => send<void>('DELETE', `${base(pid)}/notes/${id}`),
  importNotes: (pid: string, document: unknown) =>
    send<{ imported: number; unchanged: number; total: number }>('POST', `${base(pid)}/notes/import`, document),
  exportNotesUrl: (pid: string) => `${base(pid)}/notes/export`,
  reportUrl: (pid: string) => `${base(pid)}/report`,
  system: () => request<SystemInfo>('/api/system'),
  storage: () => request<StorageItem[]>('/api/system/storage'),
  clearAssembly: () => send<{ removed: number }>('DELETE', '/api/system/storage/assembly'),
  pickDirectory: () => send<{ path: string | null }>('POST', '/api/system/pick-directory'),
  launch: () => send<{ path: string | null }>('POST', '/api/system/launch'),
  windowLook: (look: WindowLook) => send<void>('PUT', '/api/system/window', look),
  windowControl: (action: 'minimize' | 'maximize' | 'close') =>
    send<{ maximized: boolean }>('POST', '/api/system/window/control', { action }),
  revealHome: () => send<void>('POST', '/api/system/reveal'),
  reveal: (pid: string, path = '') => send<void>('POST', `${base(pid)}/reveal`, { path }),
  quit: () => send<void>('POST', '/api/system/quit'),
  updateStatus: () => request<UpdateStatus>('/api/system/update'),
  checkUpdate: (force = true) => send<UpdateStatus>('POST', `/api/system/update/check${query({ force })}`),
  applyUpdate: (action: 'overwrite' | 'download') =>
    send<UpdateStatus>('POST', '/api/system/update/apply', { action }),
};
