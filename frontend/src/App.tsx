import { lazy, type RefObject, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { api, ApiError, download, request } from './api';
import { runCommand, useCommands, useShortcuts } from './commands';
import type { Provider } from './components/AiSettings';
import { Learning } from './components/Learning';
import { Assembly } from './components/Assembly';
import { Manuals } from './components/Manuals';
import { Memory } from './components/Memory';
import { matchRegister, Registers } from './components/Registers';
import { AuditPanel } from './components/AuditPanel';
import { ContextPanel } from './components/ContextPanel';
import { EditorTabs } from './components/EditorTabs';
import { ErrorBoundary } from './components/ErrorBoundary';
import { EntryList, Timeline, useCollapsed } from './components/EntryPanel';
import { FileTree } from './components/FileTree';
import { Progress, Summary, Welcome } from './components/Home';
import { Icon, type IconName } from './components/Icon';
import { ImportDialog } from './components/ImportDialog';
import type { CodeSource } from './components/InlineCallee';
import { NoiseDialog } from './components/NoiseDialog';
import { NotesPanel } from './components/NotesPanel';
import { NotesSection } from './components/NotesSection';
import { confirmAction, copyText, Overlays, toast } from './components/Overlays';
import { type Navigator, Palette } from './components/Palette';
import { SearchPanel, type SearchRequest } from './components/SearchPanel';
import { SettingsDialog, type SettingsSection } from './components/SettingsDialog';
import { Splitter, useWidth } from './components/Splitter';
import { type Connection, StatusBar } from './components/StatusBar';
import { StepBar } from './components/StepBar';
import { TopBar } from './components/TopBar';
import { callsFromFunction, callsFromSlice } from './inline';
import { baseName, LANGUAGE } from './labels';
import type { monaco } from './monaco';
import {
  forgetSession, getPrefs, loadSession, type OpenTab, saveSession, setPrefs, usePrefs, type View, ZOOMS,
} from './prefs';
import type {
  Anchor,
  SourceSelection,
  Audit,
  FileView,
  FunctionView,
  Job,
  NoiseSettings,
  Note,
  Overview,
  Place,
  Project,
  SearchHit,
  Slice,
  SliceNode,
  SystemInfo,
  TreeDir,
  UpdateStatus,
} from './types';

const CodeEditor = lazy(() => import('./components/CodeEditor'));

function wordAtCursor(editor: monaco.editor.ICodeEditor | null): string {
  const position = editor?.getPosition();
  return (position && editor?.getModel()?.getWordAtPosition(position)?.word) || '';
}

function countLines(text: string): number {
  let count = 1;
  for (let i = 0; i < text.length; i += 1) {
    if (text.charCodeAt(i) === 10) count += 1;
  }
  return count;
}

const views: Record<View, { label: string; title: string; icon: IconName; key: string }> = {
  entries: { label: '主干', title: '执行主干', icon: 'slice', key: 'Ctrl+Shift+Y' },
  files: { label: '文件', title: '文件', icon: 'files', key: 'Ctrl+Shift+E' },
  search: { label: '搜索', title: '全文搜索', icon: 'search', key: 'Ctrl+Shift+F' },
  audit: { label: '审计', title: '安全审计', icon: 'shield', key: 'Ctrl+Shift+A' },
  notes: { label: '笔记', title: '读码笔记', icon: 'note', key: 'Ctrl+Shift+M' },
};
const panels = { context: '上下文', learning: '学习', registers: '寄存器', assembly: '汇编', memory: '内存', manuals: '手册' };
type Panel = keyof typeof panels;
const noHighlights: number[] = [];

interface Loaded {
  overview: Overview;
  tree: TreeDir;
  audit: Audit;
}

interface SliceState {
  function: string;
  name: string;
  depth: number;
  expand: string[];
  data: Slice;
}

const LAST_PROJECT = 'codelens.project';
const DEFAULT_DEPTH = 6;
const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Notices when the service goes away and when it answers again. */
function useConnection(onReturn: () => void): [Connection, () => void] {
  const [connection, setConnection] = useState<Connection>('online');
  const returned = useRef(onReturn);
  returned.current = onReturn;
  useEffect(() => {
    if (connection === 'stopped') return;
    let cancelled = false;
    let active: AbortController | null = null;
    const lost = () => {
      if (!cancelled) setConnection('lost');
    };
    window.addEventListener('service-lost', lost);
    const check = async () => {
      if (connection === 'online' && document.hidden) return;
      active?.abort();
      const controller = new AbortController();
      active = controller;
      try {
        const response = await fetch('/api/session', { cache: 'no-store', signal: controller.signal });
        if (cancelled) return;
        if (!response.ok) {
          lost();
          return;
        }
        const status = (await response.json().catch(() => null)) as { required?: boolean; authenticated?: boolean } | null;
        if (cancelled) return;
        if (status?.required && !status.authenticated) {
          window.dispatchEvent(new Event('session-expired'));
          return;
        }
        if (connection === 'online') return;
        setConnection('online');
        returned.current();
      } catch (error) {
        if (cancelled || (error instanceof DOMException && error.name === 'AbortError')) return;
        lost();
      }
    };
    const timer = setInterval(() => void check(), connection === 'online' ? 5000 : 1500);
    return () => {
      cancelled = true;
      active?.abort();
      clearInterval(timer);
      window.removeEventListener('service-lost', lost);
    };
  }, [connection]);
  return [connection, () => setConnection('stopped')];
}

export function App({ onLogout }: { onLogout?: () => void }) {
  const [provider, setProvider] = useState<Provider>();
  const [system, setSystem] = useState<SystemInfo | null>(null);
  const [update, setUpdate] = useState<UpdateStatus | null>(null);
  const [settings, setSettings] = useState<SettingsSection | null>(null);
  const [palette, setPalette] = useState<{ id: number; initial: string } | null>(null);
  const paletteSeq = useRef(0);
  const openPalette = useCallback((initial: string) => setPalette({ id: ++paletteSeq.current, initial }), []);
  const [projects, setProjects] = useState<Project[]>([]);
  const [job, setJob] = useState<Job | null>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [dialog, setDialog] = useState<'local' | 'github' | 'noise' | null>(null);
  const navigator = useRef<Navigator | null>(null);
  const prefs = usePrefs();
  useShortcuts();

  const report = useCallback((reason: unknown) => toast((reason as Error).message, 'error'), []);
  const refreshProjects = useCallback(() => api.projects().then(setProjects, report), [report]);
  const refreshSystem = useCallback(() => {
    request<Provider>('/api/ai/settings').then(setProvider, () => setProvider(undefined));
    api.system().then(setSystem, () => setSystem(null));
  }, []);
  useEffect(refreshSystem, [refreshSystem]);
  const configure = provider?.editable ? () => setSettings('ai') : undefined;

  const loadTicket = useRef(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      loadTicket.current += 1;
    };
  }, []);

  const load = useCallback(
    async (pid: string, ticket = ++loadTicket.current) => {
      const [overview, tree, audit] = await Promise.all([api.overview(pid), api.tree(pid), api.audit(pid)]);
      if (!mounted.current || ticket !== loadTicket.current) return;
      setLoaded({ overview, tree, audit });
      setJob(null);
      try {
        localStorage.setItem(LAST_PROJECT, pid);
      } catch {
        // Storage quota does not block opening the project.
      }
      void refreshProjects();
    },
    [refreshProjects],
  );

  const follow = useCallback(
    async (started: Job) => {
      const ticket = ++loadTicket.current;
      setDialog(null);
      let current = started;
      setJob(current);
      try {
        while (current.status === 'running') {
          await pause(200);
          if (!mounted.current || ticket !== loadTicket.current) return;
          current = await api.job(current.id);
          if (!mounted.current || ticket !== loadTicket.current) return;
          setJob(current);
        }
        if (current.status === 'done' && current.project_id) await load(current.project_id, ticket);
      } catch (reason) {
        if (!mounted.current || ticket !== loadTicket.current) return;
        setJob(null);
        report(reason);
      }
    },
    [load, report],
  );

  const open = useCallback(
    async (project: Project, refresh = false) => {
      try {
        if (project.loaded && !refresh) await load(project.id);
        else await follow(await api.open(project.id, refresh));
      } catch (reason) {
        report(reason);
      }
    },
    [follow, load, report],
  );

  /** Open the folder that Explorer or the command line asked for. */
  const openLaunched = useCallback(async () => {
    const { path } = await api.launch();
    if (!path) return false;
    setSettings(null);
    setPalette(null);
    try {
      await follow(await api.importLocal(path));
    } catch (reason) {
      report(reason);
    }
    return true;
  }, [follow, report]);

  useEffect(() => {
    const start = async () => {
      const found = await api.projects();
      setProjects(found);
      if (await openLaunched()) return;
      const last = found.find((project) => project.id === localStorage.getItem(LAST_PROJECT));
      // A loaded project means the page was only refreshed. Otherwise the application has just started.
      if (last && (last.loaded || getPrefs().restore)) await open(last);
    };
    start().catch(report);
    const again = () => void openLaunched().catch(report);
    window.addEventListener('codelens-launch', again);
    return () => window.removeEventListener('codelens-launch', again);
  }, [open, openLaunched, report]);

  // The title bar and the scale belong to the window, not to the page.
  const native = system?.native ?? false;
  const frameless = system?.frameless ?? false;
  const isLocal = system?.local ?? false;
  const [maximized, setMaximized] = useState(false);
  const [inactive, setInactive] = useState(false);
  const [activeFile, setActiveFile] = useState<string | null>(null);
  const [panelLayout, setPanelLayout] = useState({ sidebar: true, inspector: true });
  useEffect(() => {
    if (system?.maximized !== undefined) setMaximized(system.maximized);
  }, [system?.maximized]);
  useEffect(() => {
    const onState = (event: Event) => {
      const detail = (event as CustomEvent<{ maximized?: boolean }>).detail;
      if (typeof detail?.maximized === 'boolean') setMaximized(detail.maximized);
    };
    const onFocus = () => setInactive(false);
    const onBlur = () => setInactive(true);
    window.addEventListener('codelens-window-state', onState);
    window.addEventListener('focus', onFocus);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('codelens-window-state', onState);
      window.removeEventListener('focus', onFocus);
      window.removeEventListener('blur', onBlur);
    };
  }, []);
  useEffect(() => {
    if (!loaded || job) setActiveFile(null);
  }, [loaded, job]);
  useEffect(() => {
    if (!isLocal || !getPrefs().checkUpdates) return;
    let active = true;
    const timer = setTimeout(() => {
      api.checkUpdate(false).then(
        (status) => {
          if (active) setUpdate(status);
        },
        () => undefined,
      );
    }, 1500);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [isLocal]);
  useEffect(() => {
    if (!native) return;
    const send = () => {
      const style = getComputedStyle(document.documentElement);
      const dark = document.documentElement.dataset.theme !== 'light';
      const colour = (name: string) => style.getPropertyValue(name).trim();
      api.windowLook({
        dark,
        back: colour('--chrome') || colour('--panel'),
        text: colour('--text'),
        zoom: getPrefs().zoom,
      }).catch(() => undefined);
    };
    send();
    const themes = new MutationObserver(send);
    themes.observe(document.documentElement, { attributeFilter: ['data-theme'] });
    return () => themes.disconnect();
  }, [native, prefs.zoom]);

  // The service ends when the last window closes, which it notices by this connection being dropped.
  // A browser allows few connections per address, so all windows share one: the others wait for the lock.
  const endsWithWindow = system?.ends_with_window ?? false;
  useEffect(() => {
    if (!endsWithWindow) return;
    const done = new AbortController();
    const hold = () =>
      new Promise<void>((resolve) => {
        const source = new EventSource('/api/system/page');
        done.signal.addEventListener('abort', () => {
          source.close();
          resolve();
        });
      });
    window.navigator.locks.request('codelens-window', { signal: done.signal }, hold).catch(() => undefined);
    return () => done.abort();
  }, [endsWithWindow]);

  const [connection, stopped] = useConnection(() => {
    refreshSystem();
    if (!loaded) {
      void refreshProjects();
      return;
    }
    // A restarted service has to load the project again; the workspace then restores its own state.
    api.projects().then((found) => {
      setProjects(found);
      const current = found.find((project) => project.id === loaded.overview.project.id);
      if (current && !current.loaded) void open(current);
    }, report);
  });

  const remove = async (project: Project) => {
    const detail = project.kind === 'github' ? '本机缓存的克隆会被删除，' : '本地目录不受影响，';
    const yes = await confirmAction({
      title: `移除 ${project.name}`,
      message: `${detail}读码笔记、手册和锚点会保留，重新打开后可以继续使用。`,
      action: '从列表移除',
      danger: project.kind === 'github',
    });
    if (!yes) return;
    try {
      await api.remove(project.id);
      forgetSession(project.id);
      if (loaded?.overview.project.id === project.id) {
        loadTicket.current += 1;
        setLoaded(null);
      }
      await refreshProjects();
    } catch (reason) {
      report(reason);
    }
  };

  const saveNoise = async (noise: NoiseSettings) => {
    if (!loaded) return;
    const pid = loaded.overview.project.id;
    const overview = await api.saveNoise(pid, noise);
    const [tree, audit] = await Promise.all([api.tree(pid), api.audit(pid)]);
    setLoaded({ overview, tree, audit });
  };

  const quit = async () => {
    const yes = await confirmAction({
      title: '退出 CodeLens Studio',
      message: '本机服务会停止，其他已打开的窗口也无法继续使用。阅读位置和笔记已经保存。',
      action: '退出',
    });
    if (!yes) return;
    try {
      await api.quit();
      stopped();
      window.close();
    } catch (reason) {
      report(reason);
    }
  };

  const zoomBy = (step: number) => setPrefs({ zoom: ZOOMS[ZOOMS.indexOf(prefs.zoom) + step] ?? prefs.zoom });
  const busy = job?.status === 'running';
  const project = loaded?.overview.project;
  useCommands('app', [
    { id: 'file.open', title: '打开本地目录…', keys: ['Ctrl+O'], enabled: !busy, run: () => setDialog('local') },
    { id: 'file.github', title: '导入 GitHub 仓库…', enabled: !busy, run: () => setDialog('github') },
    ...(project && !job
      ? [
          {
            id: 'file.rescan', keys: ['F5'], run: () => void open(project, true),
            title: project.kind === 'github' ? '重新克隆并分析' : '重新扫描并分析',
          },
          { id: 'file.noise', title: '降噪规则…', run: () => setDialog('noise') },
          {
            id: 'file.close', title: '关闭项目',
            run: () => {
              loadTicket.current += 1;
              setLoaded(null);
              localStorage.removeItem(LAST_PROJECT);
            },
          },
          {
            id: 'file.report', title: '导出 Markdown 学习报告',
            run: () => {
              download(api.reportUrl(project.id));
              toast('正在导出学习报告');
            },
          },
          { id: 'file.notes', title: '导出笔记 JSON', run: () => download(api.exportNotesUrl(project.id)) },
        ]
      : []),
    { id: 'app.settings', title: '设置…', keys: ['Ctrl+,'], run: () => setSettings('appearance') },
    ...(onLogout ? [{ id: 'app.logout', title: '退出登录', run: onLogout }] : []),
    ...(system?.can_quit
      ? [{ id: 'app.quit', title: native ? '退出 CodeLens Studio' : '停止本机服务', run: () => void quit() }]
      : []),
    { id: 'app.palette', title: '命令面板', keys: ['Ctrl+Shift+P', 'F1'], run: () => openPalette('>') },
    { id: 'go.anything', title: '转到文件或符号…', keys: ['Ctrl+P', 'Ctrl+K'], run: () => openPalette(loaded && !job ? '' : '>') },
    {
      id: 'view.wrap', title: '自动换行', keys: ['Alt+Z'], checked: prefs.wordWrap,
      run: () => setPrefs({ wordWrap: !prefs.wordWrap }),
    },
    { id: 'view.minimap', title: '缩略图', checked: prefs.minimap, run: () => setPrefs({ minimap: !prefs.minimap }) },
    {
      id: 'view.theme', title: '切换深色与浅色主题',
      run: () => setPrefs({ theme: document.documentElement.dataset.theme === 'light' ? 'dark' : 'light' }),
    },
    ...(native
      ? [
          { id: 'view.zoomIn', title: '放大界面', keys: ['Ctrl+=', 'Ctrl+Shift+='], enabled: prefs.zoom < ZOOMS.at(-1)!, run: () => zoomBy(1) },
          { id: 'view.zoomOut', title: '缩小界面', keys: ['Ctrl+-'], enabled: prefs.zoom > ZOOMS[0], run: () => zoomBy(-1) },
          { id: 'view.zoomReset', title: '恢复界面大小', keys: ['Ctrl+0'], enabled: prefs.zoom !== 1, run: () => setPrefs({ zoom: 1 }) },
        ]
      : []),
    { id: 'help.keys', title: '快捷键', run: () => setSettings('keys') },
    { id: 'help.about', title: '关于', run: () => setSettings('about') },
  ]);

  useEffect(() => {
    if (!project || job) document.title = 'CodeLens Studio';
  }, [project, job]);

  if (connection === 'stopped') {
    return (
      <main className="access">
        <div className="access-card stopped">
          <h1><img src="/icon.svg" alt="" width={24} height={24} />CodeLens Studio 已退出</h1>
          <p className="muted">可以关闭这个窗口。再次启动后会回到刚才的阅读位置。</p>
        </div>
      </main>
    );
  }
  return (
    <div className="app">
      <TopBar
        overview={loaded?.overview ?? null}
        activeFile={loaded && !job ? activeFile : null}
        projects={projects}
        busy={busy}
        frameless={frameless}
        maximized={maximized}
        inactive={inactive}
        hasWorkspace={Boolean(loaded && !job)}
        sidebarOpen={panelLayout.sidebar}
        inspectorOpen={panelLayout.inspector}
        onMaximized={setMaximized}
        onSwitch={(target) => void open(target)}
        onRemove={(target) => void remove(target)}
        onLogout={onLogout}
      />
      {job || !loaded ? (
        <main className="workspace">
          <nav className="activity" aria-label="视图">
            {(Object.keys(views) as View[]).map((id) => (
              <button type="button" key={id} disabled title={`${views[id].title}（打开工程后可用）`}>
                <Icon name={views[id].icon} size={18} />
                {views[id].label}
              </button>
            ))}
            <span className="grow" />
            <button type="button" title="设置（Ctrl+,）" onClick={() => runCommand('app.settings')}>
              <Icon name="settings" size={18} />
              设置
            </button>
          </nav>
          {job ? (
            <Progress job={job} onDismiss={() => setJob(null)} />
          ) : (
            <Welcome
              projects={projects}
              onOpen={(target) => void open(target)}
              onRemove={(target) => void remove(target)}
            />
          )}
        </main>
      ) : (
        <Workspace
          key={`${loaded.overview.project.id}-${loaded.overview.project.opened_at}`}
          loaded={loaded}
          provider={provider}
          configure={configure}
          system={system}
          connection={connection}
          navigator={navigator}
          onPalette={openPalette}
          onNoise={saveNoise}
          onEditRules={() => setDialog('noise')}
          onError={report}
          update={update}
          onOpenUpdate={() => setSettings('about')}
          onActiveFile={setActiveFile}
          onLayout={setPanelLayout}
        />
      )}
      {(job || !loaded) && (
        <StatusBar connection={connection}>
          <span className="grow" />
          {update?.has_update && (
            <button
              type="button"
              className="status-update"
              onClick={() => setSettings('about')}
              title="查看更新内容并手动覆盖安装"
            >
              <span className="dot" />
              发现更新 {update.latest_version}
              {update.reason === 'build' && update.latest_commit ? ` (${update.latest_commit.slice(0, 7)})` : ''}
            </button>
          )}
          {system && <span>版本 {system.version}</span>}
        </StatusBar>
      )}
      {(dialog === 'local' || dialog === 'github') && (
        <ImportDialog
          mode={dialog}
          canPick={system?.can_pick ?? false}
          onClose={() => setDialog(null)}
          onStarted={(started) => void follow(started)}
        />
      )}
      {dialog === 'noise' && loaded && (
        <NoiseDialog
          noise={loaded.overview.noise}
          counts={loaded.overview.stats.noise_files}
          onSave={saveNoise}
          onClose={() => setDialog(null)}
        />
      )}
      {settings && (
        <SettingsDialog
          section={settings}
          system={system}
          provider={provider}
          update={update}
          onUpdate={setUpdate}
          onInstalling={() => {
            stopped();
            window.close();
          }}
          onProvider={setProvider}
          onClose={() => setSettings(null)}
        />
      )}
      {palette !== null && (
        <Palette
          key={palette.id}
          pid={loaded && !job ? loaded.overview.project.id : null}
          initial={palette.initial}
          navigator={navigator.current}
          onClose={() => setPalette(null)}
        />
      )}
      <Overlays />
    </div>
  );
}

interface WorkspaceProps {
  loaded: Loaded;
  system: SystemInfo | null;
  connection: Connection;
  navigator: RefObject<Navigator | null>;
  onPalette: (initial: string) => void;
  onNoise: (settings: NoiseSettings) => Promise<void>;
  onEditRules: () => void;
  onError: (reason: unknown) => void;
  update: UpdateStatus | null;
  onOpenUpdate: () => void;
  onActiveFile?: (path: string | null) => void;
  onLayout?: (layout: { sidebar: boolean; inspector: boolean }) => void;
  provider?: Provider;
  configure?: () => void;
}

function Workspace({
  loaded, system, connection, navigator, onPalette, onNoise, onEditRules, onError, update, onOpenUpdate, onActiveFile, onLayout, provider, configure,
}: WorkspaceProps) {
  const { overview, tree, audit } = loaded;
  const pid = overview.project.id;
  const { settings } = overview.noise;
  const hidden = useMemo(() => new Set(settings.hidden_categories), [settings]);

  const [saved] = useState(() => loadSession(pid));
  const [view, setView] = useState<View>(saved?.view ?? 'entries');
  const [entryTab, setEntryTab] = useState<'entries' | 'modules'>('entries');
  const [sidebar, setSidebar] = useState(saved?.sidebar ?? true);
  const [inspector, setInspector] = useState(saved?.inspector ?? true);
  const [tabs, setTabs] = useState<OpenTab[]>([]);
  const [searching, setSearching] = useState<SearchRequest>({ version: 0 });
  const editor = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const reveal = (id: View, tab?: 'entries' | 'modules') => {
    setView(id);
    if (tab) {
      setEntryTab(tab);
      setShowTimeline(false);
    }
    setSidebar(true);
  };
  const [spot, setSpot] = useState<{ view: FileView; place: Place } | null>(null);
  const [cursor, setCursor] = useState(1);
  const [slice, setSlice] = useState<SliceState | null>(null);
  const [showTimeline, setShowTimeline] = useState(false);
  const [stepKey, setStepKey] = useState('0');
  const [collapsed, changeCollapsed] = useCollapsed();
  const [selectedFinding, setSelectedFinding] = useState<string | null>(null);
  const [notes, setNotes] = useState<Note[]>([]);
  const [context, setContext] = useState<FunctionView | null>(null);
  const [leftWidth, setLeftWidth] = useWidth('codelens.left', 300);
  const [rightWidth, setRightWidth] = useWidth('codelens.right', 320);
  const [toolWidth, setToolWidth] = useWidth('codelens.tools', 480);
  const [panel, choosePanel] = useState<Panel>(saved && saved.panel in panels ? (saved.panel as Panel) : 'context');
  const setPanel = (id: Panel) => {
    choosePanel(id);
    setInspector(true);
    if (id === 'assembly') setOpenedAssembly(true);
  };
  const [peripherals, setPeripherals] = useState<string[]>([]);
  const [register, setRegister] = useState({ token: '', version: 0 });
  const [selection, setSelection] = useState<SourceSelection | null>(null);
  const [highlights, setHighlights] = useState<number[]>([]);
  const [anchors, setAnchors] = useState<Anchor[]>([]);
  const [jump, setJump] = useState<Anchor | null>(null);
  const [openedAssembly, setOpenedAssembly] = useState(panel === 'assembly');
  const fileAnchors = useMemo(() => anchors.filter((a) => a.file === spot?.view.path), [anchors, spot?.view.path]);
  const inContext = panel === 'context';
  const inspect = (text: string, column: number) => {
    const token = matchRegister(text, column, peripherals);
    if (!token) return;
    setRegister((previous) => ({ token, version: previous.version + 1 }));
    setPanel('registers');
  };
  const openAnchor = (id: string) => {
    const anchor = anchors.find((pin) => pin.id === id);
    if (!anchor) return;
    setPanel('manuals');
    setJump({ ...anchor });
  };

  // ---- loading code -------------------------------------------------------------------------------

  const files = useRef(new Map<string, Promise<FileView>>());
  const functions = useRef(new Map<string, Promise<FunctionView>>());
  const loadFile = useCallback(
    (path: string) => {
      const existing = files.current.get(path);
      if (existing) return existing;
      const created = api.file(pid, path);
      files.current.set(path, created);
      created.catch(() => {
        if (files.current.get(path) === created) files.current.delete(path);
      });
      return created;
    },
    [pid],
  );
  const loadFunction = useCallback(
    (id: string) => {
      const existing = functions.current.get(id);
      if (existing) return existing;
      const created = api.function(pid, id);
      functions.current.set(id, created);
      created.catch(() => {
        if (functions.current.get(id) === created) functions.current.delete(id);
      });
      return created;
    },
    [pid],
  );

  // ---- navigation ---------------------------------------------------------------------------------

  const history = useRef<{ places: Place[]; index: number }>({ places: [], index: -1 });
  const sequence = useRef(0);
  const show = useCallback(
    async (place: Place) => {
      const ticket = ++sequence.current;
      try {
        const view = await loadFile(place.file);
        if (ticket !== sequence.current) return false;
        setSpot({ view, place });
        setCursor(place.line);
        setTabs((open) => {
          if (open.some((tab) => tab.path === place.file)) return open;
          const next = { path: place.file, pinned: false };
          return open.some((tab) => !tab.pinned)
            ? open.map((tab) => (tab.pinned ? tab : next))
            : [...open, next];
        });
        return true;
      } catch (reason) {
        onError(reason);
        return false;
      }
    },
    [loadFile, onError],
  );
  const go = useCallback(
    async (place: Place) => {
      if (!(await show(place))) return false;
      const { places, index } = history.current;
      const here = places[index];
      // Opening the same place twice should not take two steps back.
      const kept = places.slice(0, here?.file === place.file && here.line === place.line ? index : index + 1);
      history.current = { places: [...kept, place].slice(-100), index: Math.min(kept.length, 99) };
      return true;
    },
    [show],
  );
  const travel = useCallback(
    (offset: number) => {
      const target = history.current.places[history.current.index + offset];
      if (!target) return;
      history.current.index += offset;
      void show(target);
    },
    [show],
  );

  /** Where each file was left, so that returning to its tab continues there. */
  const lastPlaces = useRef(new Map<string, Place>());
  useEffect(() => {
    if (spot) lastPlaces.current.set(spot.view.path, { ...spot.place, line: cursor, restore: true });
  }, [spot, cursor]);
  const revisit = useCallback(
    (path: string) => go(lastPlaces.current.get(path) ?? { file: path, line: 1, restore: true }),
    [go],
  );
  const pin = useCallback(
    (path: string) => setTabs((open) => open.map((tab) => (tab.path === path ? { ...tab, pinned: true } : tab))),
    [],
  );
  const closedTabs = useRef<string[]>([]);
  const closeTabs = (paths: string[]) => {
    const left = tabs.filter((tab) => !paths.includes(tab.path));
    closedTabs.current = [...closedTabs.current.filter((path) => !paths.includes(path)), ...paths].slice(-20);
    setTabs(left);
    if (!spot || !paths.includes(spot.view.path)) return;
    const at = tabs.findIndex((tab) => tab.path === spot.view.path);
    const next =
      tabs.slice(at + 1).find((tab) => left.includes(tab)) ?? tabs.slice(0, at).findLast((tab) => left.includes(tab));
    if (next) void revisit(next.path);
    else {
      sequence.current += 1; // Drop a file that is still loading.
      setSpot(null);
    }
  };
  const reopenTab = async () => {
    const openPaths = new Set(tabs.map((tab) => tab.path));
    let path: string | undefined;
    while (closedTabs.current.length > 0 && !path) {
      const candidate = closedTabs.current.pop()!;
      if (!openPaths.has(candidate)) path = candidate;
    }
    if (!path) return;
    if (await revisit(path)) pin(path);
  };
  const cycleTab = (offset: number) => {
    if (tabs.length === 0) return;
    const at = tabs.findIndex((tab) => tab.path === spot?.view.path);
    const next = at === -1 ? (offset >= 0 ? tabs[0] : tabs[tabs.length - 1]) : tabs[(at + offset + tabs.length) % tabs.length];
    if (next) void revisit(next.path);
  };

  const source = useMemo<CodeSource>(
    () => ({ hidden, file: loadFile, function: loadFunction, go: (place) => void go(place) }),
    [hidden, loadFile, loadFunction, go],
  );

  // ---- slices -------------------------------------------------------------------------------------

  const { nodes, steps, numbers } = useMemo(() => {
    const nodes = new Map<string, SliceNode>();
    const steps: SliceNode[] = [];
    const walk = (node: SliceNode, visible: boolean) => {
      nodes.set(node.key, node);
      if (visible && !node.external) steps.push(node);
      for (const child of node.children) walk(child, visible && !collapsed.has(node.key));
    };
    if (slice) walk(slice.data.root, true);
    return { nodes, steps, numbers: new Map(steps.map((node, index) => [node.key, index + 1])) };
  }, [slice, collapsed]);

  const select = useCallback(
    (node: SliceNode) => {
      if (!node.file) return;
      if (node.key.includes('.')) {
        const parts = node.key.split('.');
        changeCollapsed((keys) => {
          for (let i = 1; i < parts.length; i += 1) keys.delete(parts.slice(0, i).join('.'));
        });
      }
      setStepKey(node.key);
      void go({ file: node.file, line: node.start, focus: { start: node.start, end: node.end } });
    },
    [go],
  );

  const sliceTicket = useRef(0);
  const loadSlice = useCallback(
    async (id: string, name: string, depth: number, expand: string[]) => {
      const ticket = ++sliceTicket.current;
      try {
        const data = await api.slice(pid, id, depth, expand);
        if (ticket !== sliceTicket.current) return null;
        setSlice({ function: id, name, depth, expand, data });
        return data;
      } catch (reason) {
        if (ticket === sliceTicket.current) onError(reason);
        return null;
      }
    },
    [pid, onError],
  );

  const openSlice = useCallback(
    async (id: string, name: string) => {
      const data = await loadSlice(id, name, DEFAULT_DEPTH, []);
      if (!data) return;
      changeCollapsed((keys) => keys.clear());
      reveal('entries');
      setShowTimeline(true);
      select(data.root);
    },
    [loadSlice, select],
  );

  const changeDepth = async (depth: number) => {
    if (!slice) return;
    const data = await loadSlice(slice.function, slice.name, depth, slice.expand);
    if (!data) return;
    // A shallower slice may no longer contain the current step: fall back to its closest ancestor.
    const keys = new Set<string>();
    const walk = (node: SliceNode) => {
      keys.add(node.key);
      node.children.forEach(walk);
    };
    walk(data.root);
    let key = stepKey;
    while (!keys.has(key) && key.includes('.')) key = key.slice(0, key.lastIndexOf('.'));
    if (!keys.has(key)) key = data.root.key;
    if (key !== stepKey) setStepKey(key);
  };

  const toggleNode = (node: SliceNode) => {
    if (node.children.length === 0) {
      if (slice) void loadSlice(slice.function, slice.name, slice.depth, [...slice.expand, node.key]);
      return;
    }
    const collapsing = !collapsed.has(node.key);
    changeCollapsed((keys) => (collapsing ? keys.add(node.key) : keys.delete(node.key)));
    if (collapsing && stepKey.startsWith(`${node.key}.`)) select(node);
  };

  const collapseAll = (collapse: boolean) => {
    changeCollapsed((keys) => {
      keys.clear();
      if (collapse) {
        for (const node of nodes.values()) if (node.key !== '0' && node.children.length > 0) keys.add(node.key);
      }
    });
    if (collapse && stepKey.split('.').length > 2) {
      const ancestor = nodes.get(stepKey.split('.').slice(0, 2).join('.'));
      if (ancestor) select(ancestor);
    }
  };

  const step = nodes.get(stepKey) ?? null;
  const stepIndex = steps.findIndex((node) => node.key === stepKey);
  const onStepNow =
    step !== null && spot !== null && spot.place.file === step.file && spot.place.focus?.start === step.start;
  const move = useCallback(
    (offset: number) => {
      const next = steps[stepIndex + offset];
      if (next) select(next);
    },
    [steps, stepIndex, select],
  );
  const chain = useMemo(() => {
    const parts = stepKey.split('.');
    return parts.flatMap((_, index) => nodes.get(parts.slice(0, index + 1).join('.')) ?? []);
  }, [nodes, stepKey]);
  const repeatOf = useMemo(() => {
    if (!step || step.state !== 'repeat' || !step.repeat_of) return null;
    const origin = nodes.get(step.repeat_of);
    if (!origin) return null;
    const parentKey = step.repeat_of.includes('.') ? step.repeat_of.slice(0, step.repeat_of.lastIndexOf('.')) : '';
    return {
      node: origin,
      step: numbers.get(step.repeat_of),
      callerName: parentKey ? nodes.get(parentKey)?.name : undefined,
    };
  }, [step, nodes, numbers]);

  // Visibility changes alter the slice, cached file noise markers and cached function views.
  const currentPath = useRef<string | null>(null);
  currentPath.current = spot?.view.path ?? null;
  const firstRender = useRef(true);
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    files.current.clear();
    functions.current.clear();
    setContext(null);
    const openedPath = currentPath.current;
    if (openedPath) {
      loadFile(openedPath).then(
        (view) => setSpot((prev) => (prev && prev.view.path === openedPath ? { ...prev, view } : prev)),
        () => undefined,
      );
    }
    if (slice) {
      void loadSlice(slice.function, slice.name, slice.depth, []).then((data) => {
        changeCollapsed((keys) => keys.clear());
        if (data && view === 'entries' && showTimeline) select(data.root);
        else setStepKey('0');
      });
    }
    // Runs only when the settings change; the rest is read at that moment.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [settings]);

  // ---- context of the cursor ----------------------------------------------------------------------

  const active = useMemo(() => {
    const inside = spot?.view.functions.filter((f) => f.start <= cursor && cursor <= f.end) ?? [];
    return inside.reduce<(typeof inside)[number] | null>((best, f) => (!best || f.start >= best.start ? f : best), null);
  }, [spot, cursor]);

  useEffect(() => {
    if (!active) {
      setContext(null);
      return;
    }
    let current = true;
    loadFunction(active.id).then((view) => current && setContext(view), onError);
    return () => {
      current = false;
    };
  }, [active, loadFunction, onError, settings]);

  useEffect(() => {
    api.notes(pid).then(setNotes, onError);
  }, [pid, onError]);

  const openHit = (hit: SearchHit) => {
    const place: Place = { file: hit.file, line: hit.line };
    if (!hit.function) {
      void go(place);
      return;
    }
    loadFunction(hit.function).then(
      (target) => void go({ ...place, focus: { start: target.start, end: target.end } }),
      onError,
    );
  };

  const definition = async (word: string, line: number) => {
    const callee = context?.callees.find((c) => c.name === word && c.file && c.lines.includes(line));
    if (callee?.file) {
      void go({ file: callee.file, line: callee.start, focus: { start: callee.start, end: callee.end } });
      return;
    }
    const variable = context?.variables.find((v) => v.name.split('.')[0] === word);
    if (variable) {
      void go({ file: variable.file, line: variable.line });
      return;
    }
    try {
      const found = await api.search(pid, word, new AbortController().signal);
      const exact = found.find(
        (item) =>
          item.kind !== 'file' &&
          (item.name === word || item.name.endsWith(`::${word}`) || item.name.endsWith(`.${word}`)),
      );
      if (exact) void go({ file: exact.file, line: exact.line });
      else toast(`项目中没有找到 ${word} 的定义`);
    } catch (reason) {
      onError(reason);
    }
  };
  const searchText = (query?: Omit<SearchRequest, 'version'>) => {
    reveal('search');
    setSearching((previous) => ({ ...query, version: previous.version + 1 }));
  };
  const occurrences = (word: string) => searchText({ q: word, word: true, case: true });
  const writeNote = () => {
    setPanel('context');
    // The field only exists once the panel is shown.
    setTimeout(() => document.getElementById('new-note')?.focus(), 50);
  };
  const copyLocation = () => {
    if (!spot) return;
    const range = selection && selection.end > selection.start ? `${selection.start}-${selection.end}` : cursor;
    void copyText(`${spot.view.path}:${range}`, '已复制代码位置');
  };
  const showInExplorer = system?.can_reveal
    ? (path: string) => void api.reveal(pid, path).catch(onError)
    : undefined;

  // ---- restoring and saving the reading position --------------------------------------------------

  const [restored, setRestored] = useState(saved === null);
  useEffect(() => {
    if (!saved) return;
    let current = true;
    const known = new Set<string>();
    const collect = (dir: TreeDir) => {
      for (const file of dir.files) known.add(file.path);
      dir.dirs.forEach(collect);
    };
    collect(tree);
    const restore = async () => {
      setTabs(saved.tabs.filter((tab) => known.has(tab.path)));
      if (saved.slice) {
        const { collapsed: folded, step: key, ...wanted } = saved.slice;
        // The function may have been renamed or removed since; the slice is then simply not shown.
        const data = await api.slice(pid, wanted.function, wanted.depth, wanted.expand).catch(() => null);
        if (!current) return;
        if (data) {
          const validKeys = new Set<string>();
          const collectKeys = (node: SliceNode) => {
            validKeys.add(node.key);
            node.children.forEach(collectKeys);
          };
          collectKeys(data.root);
          let safeKey = key;
          while (!validKeys.has(safeKey) && safeKey.includes('.')) {
            safeKey = safeKey.slice(0, safeKey.lastIndexOf('.'));
          }
          if (!validKeys.has(safeKey)) safeKey = data.root.key;
          setSlice({ ...wanted, data });
          changeCollapsed((keys) => folded.forEach((item) => keys.add(item)));
          setStepKey(safeKey);
          setShowTimeline(saved.timeline);
        }
      }
      if (saved.active && known.has(saved.active.file) && sequence.current === 0) {
        await go({ ...saved.active, restore: true });
      }
      if (current) setRestored(true);
    };
    void restore();
    return () => {
      current = false;
    };
    // Runs once for each opened project.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pendingSession = useRef<Parameters<typeof saveSession>[1] | null>(null);
  useEffect(() => {
    if (!restored) return;
    const payload: Parameters<typeof saveSession>[1] = {
      tabs,
      active: spot && { file: spot.view.path, line: cursor, focus: spot.place.focus },
      view,
      sidebar,
      inspector,
      panel,
      timeline: showTimeline,
      slice: slice && {
        function: slice.function,
        name: slice.name,
        depth: slice.depth,
        expand: slice.expand,
        collapsed: [...collapsed],
        step: stepKey,
      },
    };
    pendingSession.current = payload;
    const timer = setTimeout(() => {
      pendingSession.current = null;
      saveSession(pid, payload);
    }, 300);
    return () => clearTimeout(timer);
  }, [restored, pid, tabs, spot, cursor, view, sidebar, inspector, panel, showTimeline, slice, collapsed, stepKey]);
  useEffect(
    () => () => {
      if (pendingSession.current) saveSession(pid, pendingSession.current);
    },
    [pid],
  );

  const path = spot?.view.path;
  useEffect(() => {
    document.title = `${path ? `${baseName(path)} - ` : ''}${overview.project.name} - CodeLens Studio`;
    onActiveFile?.(path ?? null);
  }, [path, overview.project.name, onActiveFile]);
  useEffect(() => {
    onLayout?.({ sidebar, inspector });
  }, [sidebar, inspector, onLayout]);

  const [masks, setMasks] = useState<Place[]>([]);
  const mask = useCallback((refs: Place[]) => {
    setMasks(refs);
    if (refs.length) void go(refs[0]);
  }, [go]);
  const masking = panel === 'learning' && masks.length > 0;
  const editorView = useMemo(() => {
    if (!spot || !masking) return spot?.view;
    const lines = spot.view.text.split('\n');
    masks.forEach((ref, i) => {
      if (ref.file === spot.view.path && ref.line >= 1 && ref.line <= lines.length) {
        lines[ref.line - 1] = `    /* 填空 ${i + 1}  ________ */`;
      }
    });
    return { ...spot.view, text: lines.join('\n') };
  }, [spot?.view, masks, masking]);
  const spec = slice && showTimeline ? {
    function: slice.function, depth: slice.depth, expand: slice.expand, collapsed: [...collapsed],
  } : null;
  const sliceCalls = onStepNow && step && (step.children.length > 0 || step.state === 'leaf') ? step : null;
  const calls = useMemo(() => {
    if (sliceCalls) return callsFromSlice(sliceCalls);
    return context && context.id === active?.id ? callsFromFunction(context, hidden) : [];
  }, [sliceCalls, context, active, hidden]);
  const scope = (onStepNow ? step?.function : active?.id) ?? '';
  const lineCount = useMemo(() => (spot?.view.text ? countLines(spot.view.text) : 0), [spot?.view]);

  useLayoutEffect(() => {
    navigator.current = {
      file: spot?.view ?? null,
      recent: [...new Set([...history.current.places.map((place) => place.file).reverse(), ...tabs.map((t) => t.path)])]
        .filter((file) => file !== path)
        .slice(0, 12),
      go: (place) => void (place.restore ? revisit(place.file) : go(place)),
      openHit,
      searchText: (q) => searchText({ q }),
    };
  });
  useEffect(() => () => void (navigator.current = null), [navigator]);

  const withEditor = (id: string) => () => {
    editor.current?.focus();
    editor.current?.trigger('menu', id, null);
  };
  const atCursor = (action: (word: string) => void) => () => {
    const word = wordAtCursor(editor.current);
    if (word) action(word);
    else toast('请先把光标放在一个名称上');
  };
  const opened = spot !== null;
  useCommands('workspace', [
    { id: 'edit.copy', title: '复制选中代码', keys: [], enabled: selection !== null, run: () => selection && void copyText(selection.text, '已复制') },
    { id: 'edit.location', title: '复制代码位置', enabled: opened, run: copyLocation },
    { id: 'edit.find', title: '在当前文件中查找', keys: ['Ctrl+F'], enabled: opened, run: withEditor('actions.find') },
    { id: 'view.overview', title: '项目概览', run: () => setSpot(null) },
    ...(Object.keys(views) as View[]).map((id) => ({
      id: `view.${id}`, title: views[id].title, keys: [views[id].key], checked: sidebar && view === id,
      run: () => (id === 'search' ? searchText(selectedWord()) : reveal(id)),
    })),
    ...(Object.keys(panels) as Panel[]).map((id, index) => ({
      id: `panel.${id}`, title: `${panels[id]}面板`, keys: [`Alt+${index + 1}`], checked: inspector && panel === id,
      run: () => setPanel(id),
    })),
    { id: 'view.sidebar', title: '左侧栏', keys: ['Ctrl+B'], checked: sidebar, run: () => setSidebar(!sidebar) },
    { id: 'view.inspector', title: '右侧栏', keys: ['Ctrl+Alt+B'], checked: inspector, run: () => setInspector(!inspector) },
    { id: 'go.symbol', title: '转到当前文件的符号…', keys: ['Ctrl+Shift+O'], enabled: opened, run: () => onPalette('@') },
    { id: 'go.line', title: '转到行…', keys: ['Ctrl+G'], enabled: opened, run: () => onPalette(':') },
    { id: 'go.definition', title: '转到定义', keys: ['F12'], enabled: opened, run: atCursor((word) => void definition(word, cursor)) },
    { id: 'go.occurrences', title: '查找所有出现位置', keys: ['Shift+F12'], enabled: opened, run: atCursor(occurrences) },
    { id: 'edit.note', title: '为当前行写笔记', keys: ['Ctrl+M'], enabled: opened, run: writeNote },
    { id: 'go.back', title: '后退', keys: ['Alt+ArrowLeft'], run: () => travel(-1) },
    { id: 'go.forward', title: '前进', keys: ['Alt+ArrowRight'], run: () => travel(1) },
    { id: 'go.previousStep', title: '上一步', keys: ['['], enabled: slice !== null && stepIndex > 0, run: () => move(-1) },
    { id: 'go.nextStep', title: '下一步', keys: [']'], enabled: slice !== null && stepIndex < steps.length - 1, run: () => move(1) },
    { id: 'tab.next', title: '下一个标签', keys: ['Ctrl+Tab', 'Alt+PageDown'], enabled: tabs.length > 1, run: () => cycleTab(1) },
    { id: 'tab.previous', title: '上一个标签', keys: ['Ctrl+Shift+Tab', 'Alt+PageUp'], enabled: tabs.length > 1, run: () => cycleTab(-1) },
    { id: 'tab.close', title: '关闭标签', keys: ['Ctrl+W', 'Alt+W'], enabled: opened, run: () => spot && closeTabs([spot.view.path]) },
    { id: 'tab.reopen', title: '重新打开关闭的标签', keys: ['Ctrl+Shift+T'], run: () => void reopenTab() },
    ...(showInExplorer ? [{ id: 'file.reveal', title: '在资源管理器中显示', run: () => showInExplorer(path ?? '') }] : []),
  ]);
  const selectedWord = () => {
    const text = selection?.text.trim();
    return text && !text.includes('\n') && text.length <= 200 ? { q: text } : undefined;
  };
  const fileNotes = useMemo(() => notes.filter((note) => note.file === spot?.view.path), [notes, spot]);
  const pathParts = spot?.view.path.split('/') ?? [];

  const toggleNoise = (hide: boolean) => {
    const hidden_categories = hide ? Object.keys(overview.noise.categories) : [];
    onNoise({ ...settings, hidden_categories }).catch(onError);
  };

  return (
    <>
    <main className="workspace">
      <nav className="activity" aria-label="视图">
        {(Object.keys(views) as View[]).map((id) => {
          const shown = sidebar && view === id;
          const count = id === 'audit' ? audit.findings.length : id === 'notes' ? notes.length : 0;
          return (
            <button
              type="button"
              key={id}
              aria-pressed={shown}
              title={`${views[id].title}（${views[id].key}）`}
              onClick={() => {
                if (shown) setSidebar(false);
                else reveal(id);
              }}
            >
              <Icon name={views[id].icon} size={18} />
              {views[id].label}
              {count > 0 && <span className="badge">{count > 99 ? '99+' : count}</span>}
            </button>
          );
        })}
        <span className="grow" />
        <button type="button" title="设置（Ctrl+,）" onClick={() => runCommand('app.settings')}>
          <Icon name="settings" size={18} />
          设置
        </button>
      </nav>
      <aside className="panel left" style={{ width: leftWidth }} hidden={!sidebar} aria-label={views[view].title}>
        <h2 className="panel-title">{views[view].title}</h2>
        {view === 'entries' &&
          (slice && showTimeline ? (
            <Timeline
              title={slice.name}
              slice={slice.data}
              depth={slice.depth}
              current={stepKey}
              collapsed={collapsed}
              steps={numbers}
              onBack={() => setShowTimeline(false)}
              onDepth={(depth) => void changeDepth(depth)}
              onStep={select}
              onToggle={toggleNode}
              onCollapseAll={collapseAll}
            />
          ) : (
            <EntryList
              entries={overview.entries}
              modules={overview.modules}
              tab={entryTab}
              onTab={setEntryTab}
              hidden={hidden}
              onOpen={(entry) => void openSlice(entry.id, entry.name)}
            />
          ))}
        {view === 'files' && (
          <FileTree
            tree={tree}
            overview={overview}
            hidden={hidden}
            current={path ?? null}
            onOpen={(file) => void revisit(file)}
            onPin={(file) => void revisit(file).then(() => pin(file))}
            onReveal={showInExplorer}
            onToggleNoise={toggleNoise}
            onEditRules={onEditRules}
          />
        )}
        <SearchPanel
          pid={pid}
          request={searching}
          visible={view === 'search'}
          noiseKey={JSON.stringify(settings)}
          go={(place) => void go(place)}
          onEditRules={onEditRules}
        />
        {view === 'audit' && (
          <AuditPanel
            audit={audit}
            selected={selectedFinding}
            onSelect={setSelectedFinding}
            go={(place) => void go(place)}
          />
        )}
        {view === 'notes' && (
          <NotesPanel
            pid={pid}
            notes={notes}
            onOpen={(place) => {
              setPanel('context');
              void go(place);
            }}
            onChange={setNotes}
            onError={(message) => onError(new Error(message))}
          />
        )}
      </aside>
      {sidebar && <Splitter label="左侧栏宽度" width={leftWidth} direction={1} onChange={setLeftWidth} />}
      <section className="center">
        <EditorTabs
          tabs={tabs}
          active={path ?? null}
          onOverview={() => setSpot(null)}
          onOpen={(file) => void revisit(file)}
          onPin={pin}
          onClose={closeTabs}
          onReveal={showInExplorer}
        />
        {slice && step && spot && (
          <StepBar
            node={step}
            chain={chain}
            index={stepIndex}
            total={steps.length}
            repeatOf={repeatOf}
            onStepNow={onStepNow}
            onMove={move}
            onSelect={select}
            onCallSite={(caller, line) =>
              caller.file && void go({ file: caller.file, line, focus: { start: caller.start, end: caller.end } })
            }
          />
        )}
        {spot ? (
          <>
            <nav className="breadcrumb" aria-label="位置">
              <button type="button" className="icon-button" onClick={() => travel(-1)} title="后退（Alt+←）">
                <Icon name="back" size={14} />
              </button>
              <button type="button" className="icon-button" onClick={() => travel(1)} title="前进（Alt+→）">
                <Icon name="forward" size={14} />
              </button>
              {pathParts.map((part, index) => (
                <span key={`${index}-${part}`} className={index === pathParts.length - 1 ? 'here' : ''}>
                  {index > 0 && <span className="separator">/</span>}
                  {part}
                </span>
              ))}
              {active && (
                <>
                  <span className="separator">›</span>
                  <button
                    type="button"
                    className="link mono"
                    onClick={() =>
                      void go({
                        file: active.file,
                        line: active.start,
                        focus: { start: active.start, end: active.end },
                      })
                    }
                  >
                    {active.name}
                  </button>
                </>
              )}
              <span className="grow" />
              {spot.view.stale && (
                <button type="button" className="stale" onClick={() => runCommand('file.rescan')}>
                  文件已改动，重新分析
                </button>
              )}
            </nav>
            <ErrorBoundary label="代码编辑器">
              <Suspense fallback={<p className="empty">正在加载编辑器…</p>}>
                <CodeEditor
                  view={editorView!}
                  place={spot.place}
                  calls={masking ? [] : calls}
                  scope={scope}
                  source={source}
                  notes={fileNotes}
                  findings={audit.findings}
                  onCursor={setCursor}
                  anchors={fileAnchors}
                  highlights={panel === 'assembly' ? highlights : noHighlights}
                  onAnchor={openAnchor}
                  onInspect={(text, column) => { if (panel !== 'learning') inspect(text, column); }}
                  onSelection={setSelection}
                  onDefinition={(word, line) => void definition(word, line)}
                  onOccurrences={occurrences}
                  onNote={writeNote}
                  onCopyLocation={copyLocation}
                  onEditor={(instance) => (editor.current = instance)}
                />
              </Suspense>
            </ErrorBoundary>
          </>
        ) : (
          <Summary
            overview={overview}
            onView={reveal}
            onSearch={() => reveal('search')}
            onOpenSlice={(entry) => void openSlice(entry.id, entry.name)}
          />
        )}
      </section>
      {inspector && <Splitter label="右侧栏宽度" width={inContext ? rightWidth : toolWidth} direction={-1}
        onChange={inContext ? setRightWidth : setToolWidth} />}
      <div className={`right-wrap${inContext ? '' : ' tools'}`} style={{ width: inContext ? rightWidth : toolWidth }}
        hidden={!inspector}>
        <div className="tabs lab-tabs" role="tablist" aria-label="分析工具">
          {(Object.keys(panels) as Panel[]).map((key) => (
            <button key={key} type="button" role="tab" aria-selected={panel === key} aria-controls={`lab-${key}`}
              onClick={() => setPanel(key)}>{panels[key]}</button>
          ))}
        </div>
        <div className="lab-body" id="lab-context" role="tabpanel" hidden={!inContext}>
          {spot ? (
            <ContextPanel
              pid={pid}
              file={spot.view}
              view={active && context?.id === active.id ? context : null}
              findings={audit.findings}
              hidden={hidden}
              go={(place) => void go(place)}
              onSlice={(id, name) => void openSlice(id, name)}
              onFinding={(id) => {
                reveal('audit');
                setSelectedFinding(id);
              }}
            >
              <NotesSection
                pid={pid}
                notes={notes}
                target={{ file: spot.view.path, function: active?.qualname ?? '', line: cursor }}
                go={(place) => void go(place)}
                onChange={setNotes}
                onError={(message) => onError(new ApiError(message, 0))}
              />
            </ContextPanel>
          ) : (
            <section className="lab-intro">
              <p>打开文件或选择左侧入口，查看调用关系、变量和笔记。</p>
              <button onClick={() => setPanel('learning')}>切片精读<span className="sub">跟踪数据流，重填关键行，核对手推结果</span></button>
              <button onClick={() => setPanel('manuals')}>手册联读<span className="sub">挂载 PDF，把高亮摘录关联到源码行</span></button>
              {overview.stats.languages.c || overview.stats.languages.cpp || overview.stats.languages.asm ? (
                <>
                  <button onClick={() => setPanel('registers')}>寄存器<span className="sub">导入 SVD，解析快照和位域差异</span></button>
                  <button onClick={() => setPanel('assembly')}>汇编剖析<span className="sub">逐行对照指令，比较代码段大小</span></button>
                  <button onClick={() => setPanel('memory')}>内存剖析<span className="sub">分析 MAP / ELF，查看对齐和数值位模式</span></button>
                </>
              ) : (
                <details className="lab-more">
                  <summary className="sub">嵌入式与底层工具（C / C++ 适用）</summary>
                  <div className="lab-more-list">
                    <button onClick={() => setPanel('registers')}>寄存器<span className="sub">导入 SVD，解析快照和位域差异</span></button>
                    <button onClick={() => setPanel('assembly')}>汇编剖析<span className="sub">逐行对照指令，比较代码段大小</span></button>
                    <button onClick={() => setPanel('memory')}>内存剖析<span className="sub">分析 MAP / ELF，查看对齐和数值位模式</span></button>
                  </div>
                </details>
              )}
            </section>
          )}
        </div>
        <div className="lab-body" id="lab-learning" role="tabpanel" hidden={panel !== 'learning'}>
          <ErrorBoundary label="学习面板">
            <Learning pid={pid} spec={spec} steps={spec ? steps : []} cursor={spot ? { file: spot.view.path, line: cursor } : null}
              provider={provider} configure={configure} go={go} onDepth={(depth) => void changeDepth(depth)} onMask={mask} onNotes={setNotes} />
          </ErrorBoundary>
        </div>
        <div className="lab-body" id="lab-registers" role="tabpanel" hidden={panel !== 'registers'}>
          <ErrorBoundary label="寄存器面板">
            <Registers pid={pid} token={register.token} tokenVersion={register.version} onPeripherals={setPeripherals} />
          </ErrorBoundary>
        </div>
        <div className="lab-body" id="lab-assembly" role="tabpanel" hidden={panel !== 'assembly'}>
          {openedAssembly && (
            <ErrorBoundary label="汇编面板">
              <Assembly pid={pid} file={spot?.view ?? null} cursor={cursor} selection={selection}
                onLine={(line) => spot && void go({ file: spot.view.path, line })} onHighlight={setHighlights} />
            </ErrorBoundary>
          )}
        </div>
        <div className="lab-body" id="lab-memory" role="tabpanel" hidden={panel !== 'memory'}>
          <ErrorBoundary label="内存面板">
            <Memory pid={pid} selection={selection} />
          </ErrorBoundary>
        </div>
        <div className="lab-body" id="lab-manuals" role="tabpanel" hidden={panel !== 'manuals'}>
          <ErrorBoundary label="手册面板">
            <Manuals pid={pid} target={spot ? { file: spot.view.path, line: cursor } : null}
              visible={panel === 'manuals'} anchors={anchors} onAnchors={setAnchors} jump={jump} go={go} />
          </ErrorBoundary>
        </div>
      </div>
    </main>
    <StatusBar connection={connection}>
      <button type="button" onClick={() => reveal('audit')} title="安全审计">
        <span className="dot fault" /> 高 {audit.counts.high}
        <span className="dot isr" /> 中 {audit.counts.medium}
        <span className="dot" /> 低 {audit.counts.low}
      </button>
      {slice && step && (
        <button type="button" onClick={() => select(step)} title={`回到切片 ${slice.name} 的当前步骤`}>
          {slice.name}：第 {stepIndex + 1} / {steps.length} 步
        </button>
      )}
      <span className="grow" />
      {update?.has_update && (
        <button
          type="button"
          className="status-update"
          onClick={onOpenUpdate}
          title="查看更新内容并手动覆盖安装"
        >
          <span className="dot" />
          发现更新 {update.latest_version}
          {update.reason === 'build' && update.latest_commit ? ` (${update.latest_commit.slice(0, 7)})` : ''}
        </button>
      )}
      {spot && (
        <>
          {active && <span className="mono clip status-function">{active.name}</span>}
          <button type="button" onClick={() => runCommand('go.line')} title="转到行（Ctrl+G）">
            第 {cursor} / {lineCount} 行
          </button>
          <span className="status-optional">{LANGUAGE[spot.view.language] ?? spot.view.language}</span>
        </>
      )}
      {configure && (
        <button type="button" className="status-optional" onClick={configure} title="AI 设置">
          {provider?.ready ? `模型 ${provider.model}` : '未配置模型'}
        </button>
      )}
    </StatusBar>
    </>
  );
}
