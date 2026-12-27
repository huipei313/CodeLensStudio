import { useEffect, useRef, useState } from 'react';
import { runCommand } from '../commands';
import { formatAge } from '../labels';
import type { Overview, Project } from '../types';
import { Icon } from './Icon';
import { MenuBar } from './MenuBar';

interface Props {
  overview: Overview | null;
  projects: Project[];
  busy: boolean;
  native?: boolean;
  onSwitch: (project: Project) => void;
  onRemove: (project: Project) => void;
  onLogout?: () => void;
}

export function TopBar({ overview, projects, busy, native, onSwitch, onRemove, onLogout }: Props) {
  return (
    <header className="topbar">
      {!native && <img className="brand" src="/icon.svg" alt="CodeLens Studio" width={18} height={18} />}
      <MenuBar />
      <button type="button" className="search-button" onClick={() => runCommand('go.anything')}>
        <Icon name="search" size={13} />
        <span className="clip grow">{overview ? '搜索文件、函数、变量…' : '搜索命令…'}</span>
        <kbd>Ctrl+P</kbd>
      </button>
      <ProjectMenu overview={overview} projects={projects} busy={busy} onSwitch={onSwitch} onRemove={onRemove} />
      {onLogout && <button type="button" className="text-button logout" onClick={onLogout}>退出登录</button>}
    </header>
  );
}

type MenuProps = Omit<Props, 'onLogout'>;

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
      <button type="button" className="button" aria-expanded={open} disabled={busy} onClick={() => setOpen(!open)}>
        <Icon name={overview?.project.kind === 'github' ? 'repo' : 'folder'} size={14} />
        <span className="clip project-name">{overview?.project.name ?? '打开项目'}</span>
        <Icon name="down" size={12} />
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
