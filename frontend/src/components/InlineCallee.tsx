import { Fragment, useEffect, useMemo, useState } from 'react';
import { baseName, guardText } from '../labels';
import { callsFromFunction, type InlineCall, openKey } from '../inline';
import { colorizeLines } from '../monaco';
import type { FileView, FunctionView, Place } from '../types';
import { Icon } from './Icon';

export interface CodeSource {
  hidden: ReadonlySet<string>;
  file: (path: string) => Promise<FileView>;
  function: (id: string) => Promise<FunctionView>;
  go: (place: Place) => void;
}

interface Props {
  call: InlineCall;
  source: CodeSource;
  /** Functions already open around this one, to stop endless recursion. */
  ancestors: string[];
  onClose: () => void;
}

export function InlineCallee({ call, source, ancestors, onClose }: Props) {
  const [lines, setLines] = useState<string[] | null>(null);
  const [error, setError] = useState('');
  const [calls, setCalls] = useState<InlineCall[]>(call.children ?? []);
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());

  useEffect(() => {
    let current = true;
    const load = async () => {
      const view = await source.file(call.file);
      const text = view.text.split('\n').slice(call.start - 1, call.end).join('\n');
      const html = await colorizeLines(text, view.language);
      const nested = call.children ?? callsFromFunction(await source.function(call.function), source.hidden);
      if (current) {
        setLines(html);
        setCalls(nested);
      }
    };
    load().catch((reason: Error) => current && setError(reason.message));
    return () => {
      current = false;
    };
  }, [call, source]);

  const path = useMemo(() => [...ancestors, call.function], [ancestors, call.function]);
  const byLine = useMemo(() => {
    const map = new Map<number, InlineCall[]>();
    for (const nested of calls) {
      if (path.includes(nested.function)) continue;
      for (const line of new Set(nested.lines)) map.set(line, [...(map.get(line) ?? []), nested]);
    }
    return map;
  }, [calls, path]);

  const toggle = (keys: string[]) =>
    setOpen((previous) => {
      const next = new Set(previous);
      const closing = keys.every((key) => next.has(key));
      for (const key of keys) {
        if (closing) next.delete(key);
        else next.add(key);
      }
      return next;
    });

  return (
    <section className="callee" aria-label={`${call.name} 的代码`}>
      <header className="callee-head">
        <button type="button" className="icon-button" onClick={onClose} title="收起">
          <Icon name="up" size={14} />
        </button>
        <strong>{call.name}</strong>
        <button
          type="button"
          className="link"
          onClick={() => source.go({ file: call.file, line: call.start, focus: { start: call.start, end: call.end } })}
          title="在编辑器中打开"
        >
          {baseName(call.file)}:{call.start}
        </button>
        {call.via.length > 0 && <span className="muted">经 {call.via.join(' → ')}</span>}
        {call.inferred && <span className="tag inferred">推断</span>}
        {call.guards.length > 0 && <span className="muted clip">条件 {call.guards.map(guardText).join(' 且 ')}</span>}
      </header>
      {error && <p className="error-text pad">{error}</p>}
      {!lines && !error && <p className="muted pad">正在读取…</p>}
      {lines && (
        <div className="callee-code">
          {lines.map((html, index) => {
            const line = call.start + index;
            const here = byLine.get(line) ?? [];
            const keys = here.map((nested) => openKey(nested, line));
            const expanded = keys.length > 0 && keys.every((key) => open.has(key));
            return (
              <Fragment key={line}>
                <div className="callee-line">
                  <span className="callee-number">{line}</span>
                  {here.length > 0 ? (
                    <button
                      type="button"
                      className="callee-toggle"
                      aria-expanded={expanded}
                      title={`${expanded ? '收起' : '展开'} ${here.map((n) => n.name).join('、')}`}
                      onClick={() => toggle(keys)}
                    >
                      <Icon name={expanded ? 'down' : 'forward'} size={12} />
                    </button>
                  ) : (
                    <span className="callee-toggle" />
                  )}
                  <span className="callee-text" dangerouslySetInnerHTML={{ __html: html || '&nbsp;' }} />
                </div>
                {here.map((nested) => {
                  const key = openKey(nested, line);
                  return open.has(key) ? (
                    <InlineCallee
                      key={key}
                      call={nested}
                      source={source}
                      ancestors={path}
                      onClose={() => toggle([key])}
                    />
                  ) : null;
                })}
              </Fragment>
            );
          })}
        </div>
      )}
    </section>
  );
}
