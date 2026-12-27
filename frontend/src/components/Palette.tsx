import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api';
import { allCommands, keyLabel } from '../commands';
import { baseName, folderName, KIND_LABEL } from '../labels';
import type { FileView, Place, SearchHit } from '../types';

/** What the open project offers to the palette. */
export interface Navigator {
  file: FileView | null;
  recent: string[];
  go: (place: Place) => void;
  openHit: (hit: SearchHit) => void;
  searchText: (query: string) => void;
}

interface Item {
  key: string;
  label: string;
  tag?: string;
  detail?: string;
  keys?: string;
  code?: boolean;
  run: () => void;
}

interface Props {
  pid: string | null;
  initial: string;
  navigator: Navigator | null;
  onClose: () => void;
}

const matches = (text: string, words: string[]) => {
  const lowered = text.toLowerCase();
  return words.every((word) => lowered.includes(word));
};

export function Palette({ pid, initial, navigator, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [text, setText] = useState(initial);
  const [hits, setHits] = useState<{ query: string; found: SearchHit[] } | null>(null);
  const [error, setError] = useState('');
  const [active, setActive] = useState(0);
  const mode = /^[>@:]/.test(text) ? text[0] : '';
  const query = text.slice(mode.length).trim();

  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);

  useEffect(() => {
    if (mode || !query || !pid) {
      setError('');
      if (!query) setHits(null);
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api.search(pid, query, controller.signal).then(
        (found) => {
          setHits({ query, found });
          setError('');
        },
        (reason: Error) => {
          if (controller.signal.aborted) return;
          setHits(null);
          setError(reason.message);
        },
      );
    }, 100);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [mode, query, pid]);

  const items = useMemo<Item[]>(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    if (mode === '>') {
      return allCommands()
        .filter((command) => command.id !== 'app.palette' && command.enabled !== false && matches(command.title, words))
        .map((command) => ({
          key: command.id,
          label: command.title,
          keys: command.keys?.[0] && keyLabel(command.keys[0]),
          run: command.run,
        }));
    }
    if (!navigator) return [];
    const { file, recent, go, openHit, searchText } = navigator;
    if (mode === ':') {
      const line = Number(query);
      const last = file?.text.split('\n').length ?? 0;
      if (!file || !Number.isInteger(line) || line < 1) return [];
      const target = Math.min(line, last);
      return [{ key: 'line', label: `跳到第 ${target} 行`, detail: baseName(file.path), run: () => go({ file: file.path, line: target }) }];
    }
    if (mode === '@') {
      if (!file) return [];
      const symbols = [
        ...file.functions.map((f) => ({ name: f.qualname, kind: 'function', line: f.start, end: f.end })),
        ...file.types.map((t) => ({ name: t.name, kind: t.kind, line: t.line, end: 0 })),
        ...file.globals.map((g) => ({ name: g.name, kind: 'variable', line: g.line, end: 0 })),
      ];
      return symbols
        .filter((symbol) => matches(symbol.name, words))
        .sort((a, b) => a.line - b.line)
        .map((symbol) => ({
          key: `${symbol.kind}-${symbol.line}-${symbol.name}`,
          label: symbol.name,
          tag: KIND_LABEL[symbol.kind] ?? symbol.kind,
          detail: `第 ${symbol.line} 行`,
          code: true,
          run: () =>
            go({
              file: file.path,
              line: symbol.line,
              focus: symbol.end ? { start: symbol.line, end: symbol.end } : undefined,
            }),
        }));
    }
    if (!query) {
      return recent.map((path) => ({
        key: path,
        label: baseName(path),
        tag: '最近',
        detail: folderName(path),
        code: true,
        run: () => go({ file: path, line: 1, restore: true }),
      }));
    }
    const found: Item[] = (hits?.found ?? []).map((hit) => ({
      key: `${hit.kind}-${hit.file}-${hit.line}-${hit.name}`,
      label: hit.name,
      tag: KIND_LABEL[hit.kind] ?? hit.kind,
      detail: hit.kind === 'file' ? folderName(hit.file) : `${baseName(hit.file)}:${hit.line}`,
      code: true,
      run: () => openHit(hit),
    }));
    return [...found, { key: 'text', label: `在全部源码中搜索“${query}”`, tag: '全文', run: () => searchText(query) }];
  }, [mode, query, hits, navigator]);

  // The full-text entry comes last, so it is only preselected when nothing else matched.
  useEffect(() => setActive(0), [text, hits]);
  useEffect(() => {
    list.current?.children[active]?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const choose = (item: Item | undefined) => {
    if (!item) return;
    onClose();
    item.run();
  };
  const waiting = !mode && query !== '' && hits?.query !== query && !error;

  return (
    <dialog
      ref={dialog}
      className="palette"
      aria-label="快速打开"
      onClose={onClose}
      onMouseDown={(event) => event.target === dialog.current && dialog.current.close()}
    >
      <input
        value={text}
        maxLength={200}
        autoFocus
        spellCheck={false}
        role="combobox"
        aria-expanded
        aria-controls="palette-list"
        aria-activedescendant={items[active] ? `palette-${active}` : undefined}
        aria-label="快速打开"
        placeholder={pid ? '搜索文件、函数、类型、宏、变量' : '输入 > 执行命令'}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing) return;
          const last = items.length - 1;
          if (event.key === 'ArrowDown') setActive(active >= last ? 0 : active + 1);
          else if (event.key === 'ArrowUp') setActive(active <= 0 ? Math.max(last, 0) : active - 1);
          else if (event.key === 'PageDown') setActive(Math.min(active + 10, Math.max(last, 0)));
          else if (event.key === 'PageUp') setActive(Math.max(active - 10, 0));
          else if (event.key === 'Enter' && !waiting) choose(items[active]);
          else return;
          event.preventDefault();
        }}
      />
      <div className="palette-list" id="palette-list" role="listbox" ref={list} aria-busy={waiting}>
        {items.map((item, index) => (
          <button
            type="button"
            role="option"
            id={`palette-${index}`}
            aria-selected={index === active}
            tabIndex={-1}
            key={item.key}
            className={`row${index === active ? ' active' : ''}`}
            onMouseMove={() => setActive(index)}
            onClick={() => choose(item)}
          >
            {item.tag && <span className="tag kind">{item.tag}</span>}
            <span className={`clip${item.code ? ' mono' : ''}`}>{item.label}</span>
            <span className="sub clip grow palette-detail">{item.detail}</span>
            {item.keys && <kbd>{item.keys}</kbd>}
          </button>
        ))}
        {items.length === 0 && (
          <p className="empty">
            {mode === ':'
              ? navigator?.file
                ? '输入行号。'
                : '先打开一个文件，再跳转到行。'
              : mode === '@' && !navigator?.file
                ? '先打开一个文件，再查找其中的符号。'
                : mode || query
                  ? '没有匹配项。'
                  : pid
                    ? '输入名称开始搜索。'
                    : '打开项目后可以搜索文件和符号。'}
          </p>
        )}
      </div>
      {error && <p className="error-text pad">{error}</p>}
      <footer className="palette-help">
        <span><kbd>&gt;</kbd> 命令</span>
        <span><kbd>@</kbd> 当前文件的符号</span>
        <span><kbd>:</kbd> 行号</span>
      </footer>
    </dialog>
  );
}
