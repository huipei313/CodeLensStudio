export type Side = 'isr' | 'thread' | 'exception';
export type EntryKind = 'main' | 'isr' | 'exception' | 'callback' | 'task' | 'timer' | 'command';
export type Severity = 'high' | 'medium' | 'low';
export type Guard = [kind: string, text: string, line: number];

export interface Project {
  id: string;
  name: string;
  root: string;
  kind: 'local' | 'github';
  origin: string;
  revision: string;
  opened_at: number;
  loaded?: boolean;
}

export interface Job {
  id: string;
  status: 'running' | 'done' | 'error';
  stage: string;
  done: number;
  total: number;
  project_id: string | null;
  error: string | null;
}

export interface FunctionRef {
  id: string;
  name: string;
  qualname: string;
  file: string;
  start: number;
  end: number;
  noise: string | null;
}

export interface Entry extends FunctionRef {
  kind: EntryKind;
  kind_label: string;
  detail: string;
  inferred: boolean;
  reach: number;
  registered_at: { file: string; line: number; api: string } | null;
  triggered_by: { name: string; inferred: boolean }[];
}

export interface CustomRule {
  category: string;
  target: 'path' | 'function';
  pattern: string;
  description?: string;
}

export interface NoiseSettings {
  hidden_categories: string[];
  disabled_rules: string[];
  custom_rules: CustomRule[];
}

export interface NoiseRule extends CustomRule {
  id: string;
}

export interface ModuleFunction extends FunctionRef {
  lines: number;
  reach: number;
  role: 'core' | 'helper' | 'init';
  sides: Side[];
  callers: number;
  doc: string;
}

export interface FeatureModule {
  file: string;
  core_count: number;
  total_count: number;
  core_lines: number;
  functions: ModuleFunction[];
}

export interface Overview {
  project: Project;
  stats: {
    files: number;
    lines: number;
    user_files: number;
    user_functions: number;
    functions: number;
    languages: Record<string, number>;
    noise_files: Record<string, number>;
    syntax_warnings: string[];
    skipped: { path: string; reason: string }[];
    parsed: number;
  };
  noise: { settings: NoiseSettings; categories: Record<string, string>; rules: NoiseRule[] };
  entries: Entry[];
  modules: FeatureModule[];
  audit: Record<Severity, number>;
}

export interface TreeFile {
  name: string;
  path: string;
  language: string;
  lines: number;
  functions: number;
  noise: string | null;
  rule: string | null;
}

export interface TreeDir {
  name: string;
  path: string;
  noise: string | null;
  dirs: TreeDir[];
  files: TreeFile[];
}

export interface FileView {
  path: string;
  language: string;
  text: string;
  stale: boolean;
  noise: string | null;
  functions: FunctionRef[];
  types: { name: string; kind: string; line: number; end: number }[];
  globals: { name: string; type: string; line: number; volatile: boolean; extern: boolean }[];
  includes: { target: string; line: number; file: string | null }[];
  included_by: string[];
}

export interface SliceNode {
  key: string;
  function: string | null;
  name: string;
  qualname: string;
  file: string | null;
  start: number;
  end: number;
  signature: string;
  doc: string;
  depth: number;
  noise: string | null;
  external: boolean;
  link: string;
  inferred: boolean;
  via: string[];
  call_lines: number[];
  call_ends: number[];
  guards: Guard[];
  critical: boolean;
  state: 'open' | 'leaf' | 'truncated' | 'repeat' | 'recursive';
  repeat_of?: string;
  hidden_calls: string[];
  dead_calls: number;
  excluded: string[];
  children: SliceNode[];
}

export interface Slice {
  root: SliceNode;
  steps: string[];
  interrupt: boolean;
  max_depth: number;
  truncated: boolean;
}

export interface CallerRef extends FunctionRef {
  lines: number[];
  inferred: boolean;
  link: string;
}

export interface CalleeRef extends Omit<FunctionRef, 'id' | 'file'> {
  id: string | null;
  file: string | null;
  lines: number[];
  inferred: boolean;
  link: string;
  via_macro: string | null;
  dead: boolean;
}

export interface VariableUse {
  id: string;
  name: string;
  type: string;
  volatile: boolean;
  const: boolean;
  file: string;
  line: number;
  read: number[];
  write: number[];
  sides: { read: Side[]; write: Side[] };
}

export interface FunctionView extends FunctionRef {
  language: string;
  signature: string;
  doc: string;
  static: boolean;
  weak: boolean;
  entry: { kind: EntryKind; label: string; detail: string } | null;
  contexts: { entry: string; name: string; kind: EntryKind; phases: string[]; inferred: boolean }[];
  sides: Side[];
  callers: CallerRef[];
  callees: CalleeRef[];
  variables: VariableUse[];
  findings: string[];
}

export interface VariableView {
  id: string;
  name: string;
  type: string;
  volatile: boolean;
  file: string;
  line: number;
  accesses: {
    function: string;
    name: string;
    file: string;
    line: number;
    rw: 'r' | 'w' | 'rw' | 'addr';
    path: string;
    critical: boolean;
    sides: Side[];
  }[];
}

export interface FindingAccess {
  function: string;
  name: string;
  file: string;
  line: number;
  rw: string;
  phase: string;
  protected: boolean;
  entries: { function: string; name: string; inferred: boolean }[];
}

export interface Finding {
  id: string;
  rule: string;
  scope?: 'isr' | 'functional';
  severity: Severity;
  title: string;
  message: string;
  suggestion: string;
  file: string;
  line: number;
  inferred: boolean;
  function?: string;
  chain?: { name: string; function: string | null; file: string; line: number }[];
  entries?: { function: string; name: string; inferred: boolean }[];
  isr_accesses?: FindingAccess[];
  thread_accesses?: FindingAccess[];
}

export interface Audit {
  findings: Finding[];
  counts: Record<Severity, number>;
  scopes?: { isr: number; functional: number };
  isr_entries: number;
  thread_entries: number;
  checked_functions?: number;
}

export interface SearchHit {
  name: string;
  kind: string;
  file: string;
  line: number;
  noise: string | null;
  function: string | null;
}

export interface Note {
  id: string;
  file: string;
  function: string;
  line: number;
  text: string;
  created: number;
  updated: number;
}

export type SourceSelection = { text: string; start: number; end: number };
export type PageRect = [number, number, number, number];

export interface Anchor {
  id: string;
  manual: string;
  page: number;
  rect: PageRect | null;
  excerpt: string;
  file: string;
  line: number;
}

export interface Listing {
  path: string;
  parent: string | null;
  dirs: { name: string; path: string }[];
}

/** A place in the code. `focus` narrows the editor to one function. */
export interface Place {
  file: string;
  line: number;
  focus?: { start: number; end: number };
  /** Return to where the file was last read instead of highlighting the line. */
  restore?: boolean;
}

export interface TextSearch {
  files: { path: string; lines: { line: number; /** Plain and matched text alternate. */ parts: string[] }[] }[];
  count: number;
  searched: number;
  unreadable: number;
  truncated: boolean;
  hidden_files: number;
}

export interface TextQuery {
  q: string;
  regex: boolean;
  case: boolean;
  word: boolean;
  include: string;
}

export interface SystemInfo {
  version: string;
  local: boolean;
  home: string;
  can_quit: boolean;
  ends_with_window: boolean;
  /** The page runs in the application's own window. */
  native: boolean;
  frameless?: boolean;
  maximized?: boolean;
  can_pick: boolean;
  can_reveal: boolean;
}

export interface WindowLook {
  dark: boolean;
  back: string;
  text: string;
  zoom: number;
}

export interface StorageItem {
  id: string;
  label: string;
  bytes: number;
  files: number;
  clearable: boolean;
}

export interface UpdateJob {
  state: 'idle' | 'downloading' | 'verifying' | 'downloaded' | 'installing' | 'error';
  action: string;
  done_bytes: number;
  total_bytes: number;
  file_path: string;
  error: string;
}

export interface UpdateStatus {
  repo: string;
  current_version: string;
  current_commit: string;
  current_built_at: string;
  install_mode: 'installed' | 'portable' | 'source';
  can_overwrite: boolean;
  checked: boolean;
  checked_at: number;
  has_update: boolean;
  reason: '' | 'version' | 'build';
  latest_version: string;
  latest_commit: string;
  published_at: string;
  notes: string;
  html_url: string;
  setup_name: string;
  setup_size: number;
  portable_name: string;
  portable_size: number;
  message: string;
  error: string;
  job: UpdateJob;
}
