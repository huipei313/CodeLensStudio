import { type RefObject, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { baseName } from '../labels';
import type { Overview, Project, SearchHit } from '../types';
import { Icon } from './Icon';

interface Props {
  overview: Overview | null;
  projects: Project[];
  busy: boolean;
  searchInput: RefObject<HTMLInputElement | null>;
  onImport: (mode: 'local' | 'github') => void;
  onSwitch: (project: Project) => void;
  onRemove: (project: Project) => void;
  onRefresh: () => void;
  onHit: (hit: SearchHit) => void;
  onSettings?: () => void;
  onLogout?: () => void;
}

export function TopBar(props: Props) {
  const { overview, projects, busy, searchInput, onImport, onSwitch, onRemove, onRefresh, onHit } = props;
  return (
    <header className="topbar">
      <div className="brand">
        <img src="/icon.svg" alt="" width={20} height={20} />
        <span>CodeLens Studio</span>
      </div>
      <ProjectMenu overview={overview} projects={projects} busy={busy} onSwitch={onSwitch} onRemove={onRemove} />
      <button type="button" className="button" disabled={busy} onClick={() => onImport('local')}>
        <Icon name="folder" />
        打开本地目录
      </button>
      <button type="button" className="button" disabled={busy} onClick={() => onImport('github')}>
        <Icon name="repo" />
        导入 GitHub
      </button>
      {overview && (
        <button
          type="button"
          className="icon-button"
          disabled={busy}
          onClick={onRefresh}
          title={overview.project.kind === 'github' ? '重新克隆并分析' : '重新扫描并分析'}
        >
          <Icon name="refresh" />
        </button>
      )}
      <span className="grow" />
      {overview && <SearchBox key={overview.project.id} pid={overview.project.id} input={searchInput} onHit={onHit} />}
      {props.onSettings && <button className="button" onClick={props.onSettings}>AI 设置</button>}
      {props.onLogout && <button className="text-button logout" onClick={props.onLogout}>退出登录</button>}
    </header>
  );
}

function useDismiss(open: boolean, close: () => void) {
  const element = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: MouseEvent) => !element.current?.contains(event.target as Node) && close();
    const escape = (event: KeyboardEvent) => event.key === 'Escape' && close();
    window.addEventListener('mousedown', outside);
    window.addEventListener('keydown', escape);
    return () => {
      window.removeEventListener('mousedown', outside);
      window.removeEventListener('keydown', escape);
    };
  });
  return element;
}

type MenuProps = Pick<Props, 'overview' | 'projects' | 'busy' | 'onSwitch' | 'onRemove'>;

function ProjectMenu({ overview, projects, busy, onSwitch, onRemove }: MenuProps) {
  const [open, setOpen] = useState(false);
  const element = useDismiss(open, () => setOpen(false));
  if (projects.length === 0) return null;
  return (
    <div className="menu" ref={element}>
      <button type="button" className="button" aria-expanded={open} disabled={busy} onClick={() => setOpen(!open)}>
        <span className="clip project-name">{overview?.project.name ?? '选择项目'}</span>
        <Icon name="down" size={12} />
      </button>
      {open && (
        <div className="popover">
          {projects.map((project) => (
            <div className="menu-item" key={project.id}>
              <button
                type="button"
                className={`row${project.id === overview?.project.id ? ' active' : ''}`}
                onClick={() => {
                  setOpen(false);
                  onSwitch(project);
                }}
              >
                <Icon name={project.kind === 'github' ? 'repo' : 'folder'} size={14} />
                <span className="grow">
                  <span className="clip">{project.name}</span>
                  <span className="sub clip">{project.origin || project.root}</span>
                </span>
              </button>
              <button
                type="button"
                className="icon-button"
                title="从列表移除"
                onClick={() => {
                  setOpen(false);
                  onRemove(project);
                }}
              >
                <Icon name="close" size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

const KIND: Record<string, string> = {
  function: '函数',
  struct: '结构体',
  union: '联合体',
  enum: '枚举',
  class: '类',
  typedef: '类型',
  macro: '宏',
  variable: '变量',
  file: '文件',
};

function SearchBox(props: { pid: string; input: RefObject<HTMLInputElement | null>; onHit: Props['onHit'] }) {
  const { pid, input, onHit } = props;
  const [text, setText] = useState('');
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [active, setActive] = useState(0);
  const [open, setOpen] = useState(false);
  const element = useDismiss(open, () => setOpen(false));
  const list = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!text.trim()) {
      setHits(null);
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api.search(pid, text, controller.signal).then(
        (found) => {
          setHits(found);
          setActive(0);
        },
        () => {},
      );
    }, 120);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [pid, text]);

  useEffect(() => {
    list.current?.children[active]?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const choose = (hit: SearchHit | undefined) => {
    if (!hit) return;
    setOpen(false);
    input.current?.blur();
    onHit(hit);
  };

  return (
    <div className="search" ref={element}>
      <Icon name="search" />
      <input
        ref={input}
        value={text}
        spellCheck={false}
        placeholder="搜索函数、类型、宏、变量、文件"
        aria-label="全局符号搜索"
        onFocus={() => setOpen(true)}
        onChange={(event) => {
          setText(event.target.value);
          setOpen(true);
        }}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing || !hits) return;
          if (event.key === 'ArrowDown') setActive(Math.min(active + 1, hits.length - 1));
          else if (event.key === 'ArrowUp') setActive(Math.max(active - 1, 0));
          else if (event.key === 'Enter') choose(hits[active]);
          else return;
          event.preventDefault();
        }}
      />
      <kbd>Ctrl K</kbd>
      {open && hits && (
        <div className="popover results" ref={list}>
          {hits.length === 0 && <p className="empty">没有匹配的符号。样板代码隐藏时不参与搜索。</p>}
          {hits.map((hit, index) => (
            <button
              type="button"
              key={`${hit.kind}-${hit.file}-${hit.line}-${hit.name}`}
              className={`row${index === active ? ' active' : ''}`}
              onMouseMove={() => setActive(index)}
              onClick={() => choose(hit)}
            >
              <span className="tag kind">{KIND[hit.kind] ?? hit.kind}</span>
              <span className="mono clip grow">{hit.name}</span>
              <span className="sub">
                {baseName(hit.file)}:{hit.line}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
