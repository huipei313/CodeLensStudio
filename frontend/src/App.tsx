import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, ApiError, request } from './api';
import { AiSettings, type Provider } from './components/AiSettings';
import { Learning } from './components/Learning';
import { Assembly } from './components/Assembly';
import { Manuals } from './components/Manuals';
import { Memory } from './components/Memory';
import { matchRegister, Registers } from './components/Registers';
import { AuditPanel } from './components/AuditPanel';
import { CodeEditor } from './components/CodeEditor';
import { ContextPanel } from './components/ContextPanel';
import { EntryList, Timeline, useCollapsed } from './components/EntryPanel';
import { FileTree } from './components/FileTree';
import { Progress, Summary, Welcome } from './components/Home';
import { Icon } from './components/Icon';
import { ImportDialog } from './components/ImportDialog';
import type { CodeSource } from './components/InlineCallee';
import { NoiseDialog } from './components/NoiseDialog';
import { NotesSection } from './components/NotesSection';
import { Splitter, useWidth } from './components/Splitter';
import { StepBar } from './components/StepBar';
import { TopBar } from './components/TopBar';
import { callsFromFunction, callsFromSlice } from './inline';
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
  TreeDir,
} from './types';

type Tab = 'entries' | 'files' | 'audit';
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

export function App({ onLogout }: { onLogout?: () => void }) {
  const [provider, setProvider] = useState<Provider>();
  const [showSettings, setShowSettings] = useState(false);
  useEffect(() => {
    request<Provider>('/api/ai/settings').then(setProvider, () => setProvider(undefined));
  }, []);
  const configure = provider?.editable ? () => setShowSettings(true) : undefined;
  const [projects, setProjects] = useState<Project[]>([]);
  const [job, setJob] = useState<Job | null>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [dialog, setDialog] = useState<'local' | 'github' | 'noise' | null>(null);
  const [error, setError] = useState('');
  const [hit, setHit] = useState<SearchHit | null>(null);

  const report = useCallback((reason: unknown) => setError((reason as Error).message), []);
  const refreshProjects = useCallback(() => api.projects().then(setProjects, report), [report]);

  const load = useCallback(
    async (pid: string) => {
      const [overview, tree, audit] = await Promise.all([api.overview(pid), api.tree(pid), api.audit(pid)]);
      setHit(null);
      setLoaded({ overview, tree, audit });
      setJob(null);
      localStorage.setItem(LAST_PROJECT, pid);
      void refreshProjects();
    },
    [refreshProjects],
  );

  const follow = useCallback(
    async (started: Job) => {
      setDialog(null);
      setError('');
      let current = started;
      setJob(current);
      try {
        while (current.status === 'running') {
          await pause(200);
          current = await api.job(current.id);
          setJob(current);
        }
        if (current.status === 'done' && current.project_id) await load(current.project_id);
      } catch (reason) {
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

  useEffect(() => {
    api.projects().then((found) => {
      setProjects(found);
      const last = found.find((project) => project.id === localStorage.getItem(LAST_PROJECT));
      // Reloading the page returns to the project; after a service restart it has to be opened again.
      if (last?.loaded) load(last.id).catch(report);
    }, report);
  }, [load, report]);

  const remove = async (project: Project) => {
    const detail =
      project.kind === 'github' ? '本机缓存的克隆会被删除，' : '本地目录不受影响，';
    if (!window.confirm(`从列表移除 ${project.name}？${detail}读码笔记、手册和锚点会保留。`)) return;
    try {
      await api.remove(project.id);
      if (loaded?.overview.project.id === project.id) setLoaded(null);
      await refreshProjects();
    } catch (reason) {
      report(reason);
    }
  };

  const saveNoise = async (settings: NoiseSettings) => {
    if (!loaded) return;
    const pid = loaded.overview.project.id;
    const overview = await api.saveNoise(pid, settings);
    const [tree, audit] = await Promise.all([api.tree(pid), api.audit(pid)]);
    setLoaded({ overview, tree, audit });
  };

  const searchInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        event.stopPropagation();
        searchInput.current?.focus();
        searchInput.current?.select();
      }
    };
    window.addEventListener('keydown', shortcut, true);
    return () => window.removeEventListener('keydown', shortcut, true);
  }, []);

  return (
    <div className="app">
      <TopBar
        overview={loaded?.overview ?? null}
        projects={projects}
        busy={job?.status === 'running'}
        searchInput={searchInput}
        onImport={setDialog}
        onSwitch={(project) => void open(project)}
        onRemove={(project) => void remove(project)}
        onRefresh={() => loaded && void open(loaded.overview.project, true)}
        onHit={(found) => setHit({ ...found })}
        onSettings={configure}
        onLogout={onLogout}
      />
      {showSettings && provider && <AiSettings current={provider} onSave={setProvider} onClose={() => setShowSettings(false)} />}
      {error && (
        <div className="banner" role="alert">
          <Icon name="warning" />
          <span className="grow">{error}</span>
          <button type="button" className="icon-button" onClick={() => setError('')} title="关闭">
            <Icon name="close" />
          </button>
        </div>
      )}
      {job ? (
        <Progress job={job} onDismiss={() => setJob(null)} />
      ) : loaded ? (
        <Workspace
          key={`${loaded.overview.project.id}-${loaded.overview.project.opened_at}`}
          loaded={loaded}
          provider={provider}
          configure={configure}
          hit={hit}
          onNoise={saveNoise}
          onEditRules={() => setDialog('noise')}
          onError={report}
        />
      ) : (
        <Welcome projects={projects} onImport={setDialog} onOpen={(project) => void open(project)} />
      )}
      {(dialog === 'local' || dialog === 'github') && (
        <ImportDialog mode={dialog} onClose={() => setDialog(null)} onStarted={(started) => void follow(started)} />
      )}
      {dialog === 'noise' && loaded && (
        <NoiseDialog
          noise={loaded.overview.noise}
          counts={loaded.overview.stats.noise_files}
          onSave={saveNoise}
          onClose={() => setDialog(null)}
        />
      )}
    </div>
  );
}

interface WorkspaceProps {
  loaded: Loaded;
  hit: SearchHit | null;
  onNoise: (settings: NoiseSettings) => Promise<void>;
  onEditRules: () => void;
  onError: (reason: unknown) => void;
  provider?: Provider;
  configure?: () => void;
}

function Workspace({ loaded, hit, onNoise, onEditRules, onError, provider, configure }: WorkspaceProps) {
  const { overview, tree, audit } = loaded;
  const pid = overview.project.id;
  const { settings } = overview.noise;
  const hidden = useMemo(() => new Set(settings.hidden_categories), [settings]);

  const [tab, setTab] = useState<Tab>('entries');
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
  const [panel, setPanel] = useState<Panel>('context');
  const [peripherals, setPeripherals] = useState<string[]>([]);
  const [register, setRegister] = useState({ token: '', version: 0 });
  const [selection, setSelection] = useState<SourceSelection | null>(null);
  const [highlights, setHighlights] = useState<number[]>([]);
  const [anchors, setAnchors] = useState<Anchor[]>([]);
  const [jump, setJump] = useState<Anchor | null>(null);
  const [openedAssembly, setOpenedAssembly] = useState(false);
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
      const known = files.current.get(path) ?? api.file(pid, path);
      files.current.set(path, known);
      known.catch(() => files.current.delete(path));
      return known;
    },
    [pid],
  );
  const loadFunction = useCallback(
    (id: string) => {
      const known = functions.current.get(id) ?? api.function(pid, id);
      functions.current.set(id, known);
      known.catch(() => functions.current.delete(id));
      return known;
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
      if (!(await show(place))) return;
      const { places, index } = history.current;
      history.current = { places: [...places.slice(0, index + 1), place].slice(-100), index: Math.min(index + 1, 99) };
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
      setStepKey(node.key);
      void go({ file: node.file, line: node.start, focus: { start: node.start, end: node.end } });
    },
    [go],
  );

  const loadSlice = useCallback(
    async (id: string, name: string, depth: number, expand: string[]) => {
      try {
        const data = await api.slice(pid, id, depth, expand);
        setSlice({ function: id, name, depth, expand, data });
        return data;
      } catch (reason) {
        onError(reason);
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
      setTab('entries');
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
    while (!keys.has(key)) key = key.slice(0, key.lastIndexOf('.'));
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

  // Visibility changes alter both the slice and every cached function view.
  const firstRender = useRef(true);
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    functions.current.clear();
    setContext(null);
    if (slice) {
      void loadSlice(slice.function, slice.name, slice.depth, []).then((data) => {
        changeCollapsed((keys) => keys.clear());
        if (data && showTimeline) select(data.root);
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

  useEffect(() => {
    if (!hit) return;
    const place: Place = { file: hit.file, line: hit.line };
    if (!hit.function) {
      void go(place);
      return;
    }
    loadFunction(hit.function).then(
      (view) => void go({ ...place, focus: { start: view.start, end: view.end } }),
      onError,
    );
  }, [hit, go, loadFunction, onError]);

  useEffect(() => {
    const keys = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      const inEditor = target.closest('.monaco-editor') && !target.closest('.find-widget, .callee');
      if (target.closest('dialog') || (target.closest('input, textarea, select') && !inEditor)) return;
      if (event.altKey && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
        travel(event.key === 'ArrowLeft' ? -1 : 1);
      } else if (!event.ctrlKey && !event.metaKey && !event.altKey && /^Bracket(Left|Right)$/.test(event.code)) {
        move(event.code === 'BracketLeft' ? -1 : 1);
      } else return;
      event.preventDefault();
      event.stopPropagation();
    };
    window.addEventListener('keydown', keys, true);
    return () => window.removeEventListener('keydown', keys, true);
  }, [move, travel]);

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
      const exact = found.find((item) => item.name === word && item.kind !== 'file');
      if (exact) void go({ file: exact.file, line: exact.line });
    } catch (reason) {
      onError(reason);
    }
  };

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
      if (ref.file === spot.view.path) lines[ref.line - 1] = `    /* 填空 ${i + 1}  ________ */`;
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
  const fileNotes = useMemo(() => notes.filter((note) => note.file === spot?.view.path), [notes, spot]);
  const pathParts = spot?.view.path.split('/') ?? [];

  const toggleNoise = (hide: boolean) => {
    const hidden_categories = hide ? Object.keys(overview.noise.categories) : [];
    onNoise({ ...settings, hidden_categories }).catch(onError);
  };

  return (
    <main className="workspace">
      <aside className="panel left" style={{ width: leftWidth }}>
        <div className="tabs" role="tablist">
          {(
            [
              ['entries', '执行主干', null],
              ['files', '文件', null],
              ['audit', '安全审计', audit.findings.length],
            ] as const
          ).map(([id, label, count]) => (
            <button type="button" key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}>
              {label}
              {count !== null && count > 0 && <span className="count">{count}</span>}
            </button>
          ))}
        </div>
        {tab === 'entries' &&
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
              hidden={hidden}
              onOpen={(entry) => void openSlice(entry.id, entry.name)}
            />
          ))}
        {tab === 'files' && (
          <FileTree
            tree={tree}
            overview={overview}
            hidden={hidden}
            current={spot?.view.path ?? null}
            onOpen={(file) => void go({ file, line: 1 })}
            onToggleNoise={toggleNoise}
            onEditRules={onEditRules}
          />
        )}
        {tab === 'audit' && (
          <AuditPanel
            audit={audit}
            selected={selectedFinding}
            onSelect={setSelectedFinding}
            go={(place) => void go(place)}
          />
        )}
      </aside>
      <Splitter label="左侧栏宽度" width={leftWidth} direction={1} onChange={setLeftWidth} />
      <section className="center">
        {slice && step && spot && (
          <StepBar
            node={step}
            chain={chain}
            index={stepIndex}
            total={steps.length}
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
              {spot.view.stale && <span className="stale">文件已改动，请重新分析</span>}
              <span className="muted">第 {cursor} 行</span>
            </nav>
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
            />
          </>
        ) : (
          <Summary overview={overview} onTab={setTab} />
        )}
      </section>
      <Splitter label="右侧栏宽度" width={inContext ? rightWidth : toolWidth} direction={-1}
        onChange={inContext ? setRightWidth : setToolWidth} />
      <div className={`right-wrap${inContext ? '' : ' tools'}`} style={{ width: inContext ? rightWidth : toolWidth }}>
        <div className="tabs lab-tabs" role="tablist" aria-label="分析工具">
          {(Object.keys(panels) as Panel[]).map((key) => (
            <button key={key} type="button" role="tab" aria-selected={panel === key} aria-controls={`lab-${key}`}
              onClick={() => {
                if (key === 'assembly') setOpenedAssembly(true);
                setPanel(key);
              }}>{panels[key]}</button>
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
                setTab('audit');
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
              <button onClick={() => setPanel('registers')}>寄存器<span className="sub">导入 SVD，解析快照和位域差异</span></button>
              <button onClick={() => { setOpenedAssembly(true); setPanel('assembly'); }}>汇编剖析<span className="sub">逐行对照指令，比较代码段大小</span></button>
              <button onClick={() => setPanel('memory')}>内存剖析<span className="sub">分析 MAP / ELF，查看对齐和数值位模式</span></button>
              <button onClick={() => setPanel('manuals')}>手册联读<span className="sub">挂载 PDF，把高亮摘录关联到源码行</span></button>
            </section>
          )}
        </div>
        <div className="lab-body" id="lab-learning" role="tabpanel" hidden={panel !== 'learning'}>
          <Learning pid={pid} spec={spec} steps={spec ? steps : []} cursor={spot ? { file: spot.view.path, line: cursor } : null}
            provider={provider} configure={configure} go={go} onMask={mask} onNotes={setNotes} />
        </div>
        <div className="lab-body" id="lab-registers" role="tabpanel" hidden={panel !== 'registers'}>
          <Registers pid={pid} token={register.token} tokenVersion={register.version} onPeripherals={setPeripherals} />
        </div>
        <div className="lab-body" id="lab-assembly" role="tabpanel" hidden={panel !== 'assembly'}>
          {openedAssembly && <Assembly pid={pid} file={spot?.view ?? null} cursor={cursor} selection={selection}
            onLine={(line) => spot && void go({ file: spot.view.path, line })} onHighlight={setHighlights} />}
        </div>
        <div className="lab-body" id="lab-memory" role="tabpanel" hidden={panel !== 'memory'}>
          <Memory pid={pid} selection={selection} />
        </div>
        <div className="lab-body" id="lab-manuals" role="tabpanel" hidden={panel !== 'manuals'}>
          <Manuals pid={pid} target={spot ? { file: spot.view.path, line: cursor } : null}
            visible={panel === 'manuals'} anchors={anchors} onAnchors={setAnchors} jump={jump} go={go} />
        </div>
      </div>
    </main>
  );
}
