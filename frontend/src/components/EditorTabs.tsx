import { memo, useEffect, useMemo, useRef } from 'react';
import { baseName, folderName } from '../labels';
import type { OpenTab } from '../prefs';
import { Icon } from './Icon';
import { contextMenu, copyText, type MenuItem } from './Overlays';

interface Props {
  tabs: OpenTab[];
  active: string | null;
  onOverview: () => void;
  onOpen: (path: string) => void;
  onPin: (path: string) => void;
  onClose: (paths: string[]) => void;
  onReveal?: (path: string) => void;
}

export const EditorTabs = memo(function EditorTabs({ tabs, active, onOverview, onOpen, onPin, onClose, onReveal }: Props) {
  const strip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    strip.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [active, tabs]);
  const repeated = useMemo(() => {
    const seen = new Map<string, number>();
    for (const { path } of tabs) seen.set(baseName(path), (seen.get(baseName(path)) ?? 0) + 1);
    return seen;
  }, [tabs]);

  const items = (path: string): (MenuItem | null)[] => {
    const all = tabs.map((tab) => tab.path);
    const right = all.slice(all.indexOf(path) + 1);
    return [
      { label: '关闭', run: () => onClose([path]) },
      { label: '关闭其他标签', run: () => onClose(all.filter((other) => other !== path)), disabled: all.length < 2 },
      { label: '关闭右侧标签', run: () => onClose(right), disabled: right.length === 0 },
      { label: '全部关闭', run: () => onClose(all) },
      null,
      { label: '保持打开', run: () => onPin(path), disabled: tabs.some((tab) => tab.path === path && tab.pinned) },
      { label: '复制相对路径', run: () => void copyText(path, '已复制路径') },
      ...(onReveal ? [{ label: '在资源管理器中显示', run: () => onReveal(path) }] : []),
    ];
  };
  return (
    <div
      className="editor-tabs"
      role="tablist"
      aria-label="打开的文件"
      ref={strip}
      onWheel={(event) => {
        if (strip.current && event.deltaY) strip.current.scrollLeft += event.deltaY;
      }}
    >
      <div className={`editor-tab overview-tab${active === null ? ' active' : ''}`} title="工程概览">
        <button type="button" role="tab" aria-selected={active === null} onClick={onOverview}>
          <Icon name="slice" size={13} />
          概览
        </button>
      </div>
      {tabs.map(({ path, pinned }) => (
        <div
          key={path}
          className={`editor-tab${path === active ? ' active' : ''}${pinned ? '' : ' preview'}`}
          title={pinned ? path : `${path}（预览标签，双击保持打开）`}
          onContextMenu={(event) => contextMenu(event, items(path))}
          onMouseDown={(event) => event.button === 1 && event.preventDefault()}
          onAuxClick={(event) => event.button === 1 && onClose([path])}
          onDoubleClick={() => onPin(path)}
        >
          <button type="button" role="tab" aria-selected={path === active} onClick={() => onOpen(path)}>
            {baseName(path)}
            {repeated.get(baseName(path))! > 1 && <span className="sub">{folderName(path) || '根目录'}</span>}
          </button>
          <button type="button" className="tab-close" title="关闭" aria-label={`关闭 ${baseName(path)}`} onClick={() => onClose([path])}>
            <Icon name="close" size={12} />
          </button>
        </div>
      ))}
    </div>
  );
});
