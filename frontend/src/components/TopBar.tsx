import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { runCommand } from '../commands';
import { baseName, formatAge } from '../labels';
import type { Overview, Project } from '../types';
import { Icon } from './Icon';
import { MenuBar } from './MenuBar';

interface Props {
  overview: Overview | null;
  activeFile: string | null;
  projects: Project[];
  busy: boolean;
  frameless?: boolean;
  maximized?: boolean;
  inactive?: boolean;
  hasWorkspace?: boolean;
  sidebarOpen?: boolean;
  inspectorOpen?: boolean;
  onMaximized?: (maximized: boolean) => void;
  onSwitch: (project: Project) => void;
  onRemove: (project: Project) => void;
  onLogout?: () => void;
}

export function TopBar({
  overview,
  activeFile,
  projects,
  busy,
  frameless,
  maximized,
  inactive,
  hasWorkspace,
  sidebarOpen,
  inspectorOpen,
  onMaximized,
  onSwitch,
  onRemove,
  onLogout,
}: Props) {
  const titleText = [activeFile ? baseName(activeFile) : '', overview?.project.name ?? '', 'CodeLens Studio']
    .filter(Boolean)
    .join(' — ');

  const control = (action: 'minimize' | 'maximize' | 'close') => {
    void api.windowControl(action).then(
      (result) => {
        if (action === 'maximize') onMaximized?.(result.maximized);
      },
      () => undefined,
    );
  };

  return (
    <header
      className={`topbar${frameless ? ' frameless' : ''}${inactive ? ' inactive' : ''}`}
      onDoubleClick={(event) => {
        if (!frameless) return;
        const target = event.target as HTMLElement;
        if (target.closest('button, nav, .project-menu, .drop, .popover')) return;
        control('maximize');
      }}
    >
      <div className="tb-left">
        <img className="brand" src="/icon.svg" alt="" width={16} height={16} />
        <MenuBar />
        <span className="tb-sep" aria-hidden="true" />
        <ProjectMenu overview={overview} projects={projects} busy={busy} onSwitch={onSwitch} onRemove={onRemove} />
        <button
          type="button"
          className="tb-icon"
          title={overview ? '转到文件、符号或命令（Ctrl+P）' : '命令面板（Ctrl+P）'}
          aria-label="快速跳转"
          onClick={() => runCommand('go.anything')}
        >
          <Icon name="search" size={14} />
        </button>
      </div>
      <div className="tb-center" aria-hidden="true">
        <span className="tb-title clip">{titleText}</span>
      </div>
      <div className="tb-right">
        {hasWorkspace && (
          <div className="tb-toggles">
            <button
              type="button"
              className={`tb-icon${sidebarOpen ? ' active' : ''}`}
              title="切换左侧栏（Ctrl+B）"
              aria-label="切换左侧栏"
              aria-pressed={sidebarOpen}
              onClick={() => runCommand('view.sidebar')}
            >
              <Icon name="sidebar" size={14} />
            </button>
            <button
              type="button"
              className={`tb-icon${inspectorOpen ? ' active' : ''}`}
              title="切换右侧栏（Ctrl+Alt+B）"
              aria-label="切换右侧栏"
              aria-pressed={inspectorOpen}
              onClick={() => runCommand('view.inspector')}
            >
              <Icon name="inspector" size={14} />
            </button>
          </div>
        )}
        {onLogout && (
          <button type="button" className="text-button logout" onClick={onLogout}>
            退出登录
          </button>
        )}
        {frameless && (
          <div className="win-controls" role="group" aria-label="窗口控制">
            <button
              type="button"
              className="win-btn"
              title="最小化"
              aria-label="最小化"
              onClick={() => control('minimize')}
            >
              <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" shapeRendering="crispEdges">
                <line x1="0" y1="5" x2="10" y2="5" stroke="currentColor" strokeWidth="1" />
              </svg>
            </button>
            <button
              type="button"
              className="win-btn"
              title={maximized ? '向下还原' : '最大化'}
              aria-label={maximized ? '向下还原' : '最大化'}
              onClick={() => control('maximize')}
            >
              {maximized ? (
                <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" shapeRendering="crispEdges">
                  <path d="M2.5 2.5V0.5H9.5V7.5H7.5" fill="none" stroke="currentColor" strokeWidth="1" />
                  <rect x="0.5" y="2.5" width="7" height="7" fill="none" stroke="currentColor" strokeWidth="1" />
                </svg>
              ) : (
                <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" shapeRendering="crispEdges">
                  <rect x="0.5" y="0.5" width="9" height="9" fill="none" stroke="currentColor" strokeWidth="1" />
                </svg>
              )}
            </button>
            <button
              type="button"
              className="win-btn close"
              title="关闭"
              aria-label="关闭"
              onClick={() => control('close')}
            >
              <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
                <path d="M0.5 0.5L9.5 9.5M9.5 0.5L0.5 9.5" fill="none" stroke="currentColor" strokeWidth="1" />
              </svg>
            </button>
          </div>
        )}
      </div>
    </header>
  );
}

interface MenuProps {
  overview: Overview | null;
  projects: Project[];
  busy: boolean;
  onSwitch: (project: Project) => void;
  onRemove: (project: Project) => void;
}

function ProjectMenu({ overview, projects, busy, onSwitch, onRemove }: MenuProps) {
  const [open, setOpen] = useState(false);
  const element = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: MouseEvent) => !element.current?.contains(event.target as Node) && setOpen(false);
    const escape = (event: KeyboardEvent) => event.key === 'Escape' && setOpen(false);
    const onBlur = () => setOpen(false);
    window.addEventListener('mousedown', outside);
    window.addEventListener('keydown', escape);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('mousedown', outside);
      window.removeEventListener('keydown', escape);
      window.removeEventListener('blur', onBlur);
    };
  }, [open]);
  const leave = (action: () => void) => () => {
    setOpen(false);
    action();
  };
  return (
    <div className="project-menu" ref={element}>
      <button
        type="button"
        className="tb-project"
        aria-expanded={open}
        disabled={busy}
        title={overview?.project.root || '打开或切换项目'}
        onClick={() => setOpen(!open)}
      >
        <Icon name={overview?.project.kind === 'github' ? 'repo' : 'folder'} size={13} />
        <span className="clip project-name">{overview?.project.name ?? '打开项目'}</span>
        <Icon name="down" size={11} />
      </button>
      {open && (
        <div className="popover">
          <button type="button" className="row" onClick={leave(() => runCommand('file.open'))}>
            <Icon name="folder" size={14} />
            打开本地目录…
          </button>
          <button type="button" className="row" onClick={leave(() => runCommand('file.github'))}>
            <Icon name="repo" size={14} />
            导入 GitHub 仓库…
          </button>
          {projects.length > 0 && <h3 className="group">最近的项目</h3>}
          {projects.map((project) => (
            <ProjectRow
              key={project.id}
              project={project}
              active={project.id === overview?.project.id}
              onOpen={leave(() => onSwitch(project))}
              onRemove={leave(() => onRemove(project))}
            />
          ))}
        </div>
      )}
    </div>
  );
}

interface RowProps {
  project: Project;
  active?: boolean;
  onOpen: () => void;
  onRemove: () => void;
}

export function ProjectRow({ project, active, onOpen, onRemove }: RowProps) {
  return (
    <div className="project-row">
      <button type="button" className={`row${active ? ' active' : ''}`} title={project.origin || project.root} onClick={onOpen}>
        <Icon name={project.kind === 'github' ? 'repo' : 'folder'} size={14} />
        <span className="grow">
          <span className="clip">{project.name}</span>
          <span className="sub clip">{project.origin || project.root}</span>
        </span>
        <span className="sub">{formatAge(project.opened_at)}</span>
      </button>
      <button type="button" className="icon-button" title="从列表移除" onClick={onRemove}>
        <Icon name="close" size={14} />
      </button>
    </div>
  );
}
