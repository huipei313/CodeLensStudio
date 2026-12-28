import { memo, useEffect, useMemo, useState } from 'react';
import type { Overview, TreeDir } from '../types';
import { Icon } from './Icon';
import { contextMenu, copyText } from './Overlays';

interface Props {
  tree: TreeDir;
  overview: Overview;
  hidden: ReadonlySet<string>;
  current: string | null;
  onOpen: (path: string) => void;
  onPin: (path: string) => void;
  onReveal?: (path: string) => void;
  onToggleNoise: (hide: boolean) => void;
  onEditRules: () => void;
}

export const FileTree = memo(function FileTree({ tree, overview, hidden, current, onOpen, onPin, onReveal, onToggleNoise, onEditRules }: Props) {
  const [open, setOpen] = useState<ReadonlyMap<string, boolean>>(new Map());
  const { categories } = overview.noise;
  const hiddenFiles = Object.entries(overview.stats.noise_files)
    .filter(([category]) => hidden.has(category))
    .reduce((sum, [, count]) => sum + count, 0);
  const reducing = hidden.size > 0;

  const parents = useMemo(() => {
    const parts = current?.split('/').slice(0, -1) ?? [];
    return parts.map((_, index) => parts.slice(0, index + 1).join('/'));
  }, [current]);
  useEffect(() => {
    if (parents.length > 0) setOpen((previous) => new Map([...previous, ...parents.map((p) => [p, true] as const)]));
  }, [parents]);

  const isHidden = (noise: string | null) => noise !== null && hidden.has(noise);

  // A folder can mix several kinds of boilerplate, so whether it shows depends on the files left inside.
  const shownFiles = useMemo(() => {
    const totals = new Map<string, number>();
    const total = (dir: TreeDir): number => {
      const own = dir.files.filter((file) => file.noise === null || !hidden.has(file.noise)).length;
      const sum = dir.dirs.reduce((all, child) => all + total(child), own);
      totals.set(dir.path, sum);
      return sum;
    };
    total(tree);
    return totals;
  }, [tree, hidden]);

  const renderDir = (dir: TreeDir, depth: number) => (
    <>
      {dir.dirs
        .filter((child) => shownFiles.get(child.path)! > 0)
        .map((child) => {
          // Boilerplate folders start folded even when they are shown.
          const expanded = open.get(child.path) ?? child.noise === null;
          return (
            <div key={child.path}>
              <button
                type="button"
                className={`row tree${child.noise ? ' noise' : ''}`}
                style={{ paddingLeft: 8 + depth * 14 }}
                aria-expanded={expanded}
                onClick={() => setOpen(new Map(open).set(child.path, !expanded))}
              >
                <Icon name={expanded ? 'down' : 'forward'} size={12} />
                <span className="clip grow">{child.name}</span>
                {child.noise && <span className="sub">{categories[child.noise]}</span>}
                <span className="count">{shownFiles.get(child.path)}</span>
              </button>
              {expanded && renderDir(child, depth + 1)}
            </div>
          );
        })}
      {dir.files
        .filter((file) => !isHidden(file.noise))
        .map((file) => (
          <button
            type="button"
            key={file.path}
            className={`row tree${file.noise ? ' noise' : ''}${file.path === current ? ' active' : ''}`}
            style={{ paddingLeft: 24 + depth * 14 }}
            title={file.rule ? `${categories[file.noise!]}，匹配规则 ${file.rule}` : file.path}
            onClick={() => onOpen(file.path)}
            onDoubleClick={() => onPin(file.path)}
            onContextMenu={(event) =>
              contextMenu(event, [
                { label: '打开', run: () => onOpen(file.path) },
                { label: '复制相对路径', run: () => void copyText(file.path, '已复制路径') },
                ...(onReveal ? [{ label: '在资源管理器中显示', run: () => onReveal(file.path) }] : []),
              ])
            }
          >
            <span className="clip grow">{file.name}</span>
            {file.functions > 0 && <span className="count">{file.functions}</span>}
          </button>
        ))}
    </>
  );

  return (
    <>
      <div className="noise-bar">
        <label className="switch">
          <input type="checkbox" checked={reducing} onChange={(event) => onToggleNoise(event.target.checked)} />
          <span>隐藏样板代码</span>
        </label>
        <span className="muted grow">{hiddenFiles > 0 ? `已隐藏 ${hiddenFiles} 个文件` : ''}</span>
        <button type="button" className="icon-button" onClick={onEditRules} title="降噪规则">
          <Icon name="filter" />
        </button>
      </div>
      <div className="scroll">{renderDir(tree, 0)}</div>
    </>
  );
});
