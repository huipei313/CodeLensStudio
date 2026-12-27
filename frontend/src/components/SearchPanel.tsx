import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { baseName, folderName } from '../labels';
import type { Place, TextQuery, TextSearch } from '../types';
import { Icon } from './Icon';

export interface SearchRequest extends Partial<TextQuery> {
  /** Changes for every request so that asking for the same text again works. */
  version: number;
}

interface Props {
  pid: string;
  request: SearchRequest;
  visible: boolean;
  noiseKey: string;
  go: (place: Place) => void;
  onEditRules: () => void;
}

const EMPTY: TextQuery = { q: '', regex: false, case: false, word: false, include: '' };

export function SearchPanel({ pid, request, visible, noiseKey, go, onEditRules }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState(EMPTY);
  const [result, setResult] = useState<TextSearch | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [closed, setClosed] = useState<ReadonlySet<string>>(new Set());
  const [last, setLast] = useState('');

  useEffect(() => {
    if (request.version === 0) return;
    const { version: _version, ...wanted } = request;
    // Opening the panel from the menu keeps the previous search.
    if (wanted.q !== undefined) setQuery({ ...EMPTY, ...wanted });
    input.current?.focus();
    const frame = requestAnimationFrame(() => input.current?.select());
    return () => cancelAnimationFrame(frame);
  }, [request]);

  useEffect(() => {
    if (!query.q.trim()) {
      setResult(null);
      setError('');
      setBusy(false);
      return;
    }
    const controller = new AbortController();
    setBusy(true);
    const timer = setTimeout(
      () => {
        api.text(pid, query, controller.signal).then(
          (found) => {
            setResult(found);
            setError('');
            setClosed(new Set());
            setBusy(false);
          },
          (reason: Error) => {
            if (controller.signal.aborted) return;
            setResult(null);
            setError(reason.message);
            setBusy(false);
          },
        );
      },
      query.regex ? 450 : 250,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [pid, query, noiseKey]);

  const change = (patch: Partial<TextQuery>) => setQuery({ ...query, ...patch });
  const option = (key: 'case' | 'word' | 'regex', label: string, title: string) => (
    <button
      type="button"
      className="search-option"
      aria-pressed={query[key]}
      title={title}
      onClick={() => change({ [key]: !query[key] })}
    >
      {label}
    </button>
  );

  return (
    <div className="search-panel" hidden={!visible}>
      <div className="search-form">
        <div className="search-field">
          <input
            ref={input}
            value={query.q}
            maxLength={300}
            spellCheck={false}
            placeholder="在源码中搜索"
            aria-label="全文搜索"
            onChange={(event) => change({ q: event.target.value })}
          />
          {option('case', 'Aa', '区分大小写')}
          {option('word', '全字', '全字匹配')}
          {option('regex', '.*', '正则表达式，按行匹配')}
        </div>
        <input
          value={query.include}
          maxLength={300}
          spellCheck={false}
          placeholder="限定文件，例如 *.c, Core/"
          aria-label="限定文件范围"
          onChange={(event) => change({ include: event.target.value })}
        />
        <p className="search-summary" role="status">
          {busy && !result
            ? '正在搜索…'
            : result &&
              (result.count === 0
                ? `在 ${result.searched} 个文件中没有找到。`
                : `${result.files.length} 个文件，${result.count} 行${result.truncated ? '，结果过多，仅显示一部分' : ''}`)}
          {result && result.hidden_files > 0 && (
            <button type="button" className="text-button" onClick={onEditRules} title="调整降噪规则">
              未搜索 {result.hidden_files} 个样板文件
            </button>
          )}
        </p>
        {error && <p className="error-text">{error}</p>}
      </div>
      <div className="scroll" aria-busy={busy}>
        {result?.files.map((file) => {
          const open = !closed.has(file.path);
          return (
            <section key={file.path}>
              <button
                type="button"
                className="row search-file"
                aria-expanded={open}
                title={file.path}
                onClick={() => {
                  const next = new Set(closed);
                  if (open) next.add(file.path);
                  else next.delete(file.path);
                  setClosed(next);
                }}
              >
                <Icon name={open ? 'down' : 'forward'} size={12} />
                <span className="search-name">{baseName(file.path)}</span>
                <span className="sub clip grow">{folderName(file.path)}</span>
                <span className="count">{file.lines.length}</span>
              </button>
              {open &&
                file.lines.map(({ line, parts }) => (
                  <button
                    type="button"
                    className={`row search-line${last === `${file.path}:${line}` ? ' active' : ''}`}
                    key={line}
                    onClick={() => {
                      setLast(`${file.path}:${line}`);
                      go({ file: file.path, line });
                    }}
                  >
                    <span className="count">{line}</span>
                    <code>{parts.map((part, index) => (index % 2 ? <mark key={index}>{part}</mark> : part))}</code>
                  </button>
                ))}
            </section>
          );
        })}
        {!query.q && (
          <p className="empty">
            搜索注释、字符串和任意代码片段。在代码中按 <kbd>Shift+F12</kbd> 可以列出光标处名称的所有出现位置。
          </p>
        )}
      </div>
    </div>
  );
}
