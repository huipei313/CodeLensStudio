import { Fragment, useEffect, useRef, useState } from 'react';
import { request } from '../api';
import { baseName } from '../labels';
import type { FileView, SourceSelection } from '../types';
import '../assembly.css';
import { confirmAction } from './Overlays';

interface Props {
  pid: string;
  file: FileView | null;
  cursor: number;
  selection: SourceSelection | null;
  onLine: (line: number) => void;
  onHighlight: (lines: number[]) => void;
}

type Target = 'gcc' | 'arm' | 'godbolt';
type Scope = 'auto' | 'function' | 'file' | 'custom';
interface Instruction {
  address: string;
  function: string;
  text: string;
  line: number | null;
}
interface Output {
  rows: Instruction[];
  bytes: number | null;
  sections: Record<string, number>;
  flags: string;
  cached: boolean;
}
interface Snapshot extends Output {
  name: string;
  path: string | null;
  start: number;
  source: string[];
  remote: boolean;
}

const example = `int scale(int value, int gain) {
    return (value * gain) >> 15;
}`;
const bytes = (size: number | null) => (size === null ? '大小未知' : `${size.toLocaleString()} B`);

export function Assembly({ pid, file, cursor, selection, onLine, onHighlight }: Props) {
  const [tools, setTools] = useState<Record<string, string> | null>(null);
  const [compiler, setCompiler] = useState<Target>('gcc');
  const [optimization, setOptimization] = useState('O2');
  const [fpu, setFpu] = useState('soft');
  const [remoteId, setRemoteId] = useState('');
  const [mode, setMode] = useState<Scope>('auto');
  const [draft, setDraft] = useState(example);
  const [lang, setLang] = useState('c');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<Snapshot | null>(null);
  const [baseline, setBaseline] = useState<Snapshot | null>(null);
  const [showBaseline, setShowBaseline] = useState(false);
  const [draftLine, setDraftLine] = useState(1);
  const listing = useRef<HTMLDivElement>(null);
  const compileAbort = useRef<AbortController | null>(null);
  useEffect(() => () => compileAbort.current?.abort(), []);
  const base = `/api/projects/${pid}`;
  useEffect(() => {
    const controller = new AbortController();
    request<Record<string, string>>(`${base}/compilers`, { signal: controller.signal }).then(
      (found) => {
        setTools(found);
        if (!found.gcc && found.arm) setCompiler('arm');
      },
      (reason) => { if (!controller.signal.aborted) setError(reason.message); },
    );
    return () => controller.abort();
  }, [base]);

  const unit = file?.language === 'c' || file?.language === 'cpp' ? file : null;
  const fn = unit?.functions.find((f) => f.start <= cursor && f.end >= cursor);
  const custom = mode === 'custom' || !unit;
  const selected = mode === 'auto' && selection && selection.text.trim() ? selection : null;
  const current = mode === 'function' && fn ? fn : null;
  const source = custom ? draft : selected?.text ?? (current
    ? unit.text.split('\n').slice(current.start - 1, current.end).join('\n')
    : unit.text);
  const start = custom ? 1 : selected?.start ?? current?.start ?? 1;
  const language = custom ? lang : unit.language;
  const remote = compiler === 'godbolt';
  const label = custom ? '独立片段' : `${baseName(unit.path)} · ${current?.name ?? (selected ? `L${start}–${selected.end}` : '全文')}`;
  const active = showBaseline ? baseline : result;
  const linked = !!active?.path && active.path === file?.path;
  const focus = linked ? cursor : draftLine;
  const activeLine = focus - (active?.start ?? 1) + 1;
  const hasMatch = active?.rows.some((row) => row.line === activeLine);
  const highlight = useRef(onHighlight);
  highlight.current = onHighlight;
  useEffect(() => {
    highlight.current(linked && hasMatch ? [cursor] : []);
    if (hasMatch) {
      const container = listing.current;
      for (const column of container?.querySelectorAll<HTMLElement>('.asm-column') ?? []) {
        const match = column.querySelector<HTMLElement>('[aria-current="location"]');
        if (!match) continue;
        const distance = match.offsetTop - column.scrollTop;
        if (distance < 0 || distance + match.offsetHeight > column.clientHeight) {
          column.scrollTop = match.offsetTop - column.clientHeight / 3;
        }
      }
    }
  }, [active, activeLine, linked, hasMatch, cursor]);

  const compile = async () => {
    if (remote && !(await confirmAction({
      title: '发送到公开服务',
      message: `将把「${label}」的 ${source.length} 个字符发送到公开的 Godbolt 服务。请确认代码可以公开。`,
      action: '发送并编译',
    }))) return;
    compileAbort.current?.abort();
    const controller = new AbortController();
    compileAbort.current = controller;
    setError('');
    setBusy(true);
    const settings = [remote ? remoteId || (language === 'c' ? 'cg132' : 'g132') : compiler, `-${optimization}`];
    if (compiler === 'arm') settings.push(fpu);
    try {
      const output = await request<Output>(`${base}/assembly`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          source, language, compiler, optimization, fpu: compiler === 'arm' ? fpu : 'soft',
          remote_id: remote ? remoteId : '', consent: remote,
        }),
      });
      if (controller.signal.aborted) return;
      const first = output.rows.find((row) => row.line)?.line ?? 1;
      setDraftLine(start + first - 1);
      setResult({ ...output, path: custom ? null : unit.path, source: source.split(/\r?\n/), start, remote,
        name: `${label} · ${settings.join(' ')}` });
      setShowBaseline(false);
    } catch (reason) {
      if (!controller.signal.aborted) setError((reason as Error).message);
    } finally {
      if (compileAbort.current === controller) {
        compileAbort.current = null;
        setBusy(false);
      }
    }
  };
  const jump = (line: number) => {
    if (linked) onLine(line);
    else setDraftLine(line);
  };
  const delta = baseline?.bytes != null && result?.bytes != null && baseline.remote === result.remote
    ? result.bytes - baseline.bytes : null;

  return (
    <section className="asm-panel" aria-label="汇编剖析">
      <div className="asm-controls">
        <select aria-label="编译器" disabled={!tools || busy} value={compiler} title={tools?.[compiler]}
          onChange={(event) => setCompiler(event.target.value as Target)}>
          <option value="gcc" disabled={!tools?.gcc}>本机 GCC</option>
          <option value="arm" disabled={!tools?.arm}>Arm GCC</option>
          <option value="godbolt">Godbolt · 在线</option>
        </select>
        <select aria-label="优化等级" value={optimization} onChange={(e) => setOptimization(e.target.value)}>
          {['O0', 'O1', 'O2', 'Os'].map((o) => <option value={o} key={o}>-{o}</option>)}
        </select>
        {compiler === 'arm' && (
          <select aria-label="浮点 ABI" title="Armv7E-M · FPv4-SP-D16" value={fpu} onChange={(e) => setFpu(e.target.value)}>
            <option value="soft">soft · 软件</option>
            <option value="softfp">softfp · FPU</option>
            <option value="hard">hard · FPU</option>
          </select>
        )}
        {remote && <input aria-label="Godbolt 编译器 ID" value={remoteId} placeholder={language === 'c' ? 'cg132' : 'g132'}
          onChange={(event) => setRemoteId(event.target.value)} maxLength={48} />}
        <button type="button" className="button primary" disabled={busy || !source.trim() || (!remote && !tools?.[compiler])}
          onClick={() => void compile()}>{busy ? '编译中…' : remote ? '发送并编译' : '编译'}</button>
      </div>
      <div className="asm-controls">
        {unit && (
          <select aria-label="编译范围" value={mode === 'function' && !fn ? 'file' : mode}
            onChange={(event) => setMode(event.target.value as Scope)}>
            <option value="auto">{selection?.text.trim() ? '当前选区' : '自动 · 全文'}</option>
            <option value="function" disabled={!fn}>当前函数</option>
            <option value="file">整个文件</option>
            <option value="custom">独立片段</option>
          </select>
        )}
        {custom && <select aria-label="片段语言" value={lang} onChange={(e) => setLang(e.target.value)}>
          <option value="c">C</option><option value="cpp">C++</option>
        </select>}
        <span className="clip grow sub" title={label}>{label}</span>
        {!custom && <button className="link" type="button" onClick={() => {
          setMode('custom'); setDraft(source); setLang(language);
        }}>复制到片段</button>}
      </div>
      {custom && <textarea spellCheck={false} className="mono" rows={5} aria-label="独立编译片段" value={draft}
        onChange={(e) => setDraft(e.target.value)} />}
      {remote && <p className="asm-warning">Godbolt 会收到本次编译的源码。请勿发送私有代码。</p>}
      {!tools && !error && <p className="muted" role="status">正在探测本机编译器（GCC / Arm GCC）…</p>}
      {tools && !remote && !tools[compiler] && <p className="error-text">未检测到 GCC。请检查 PATH 或 CODELENS_ARM_GCC，重启后再试。</p>}
      {error && <p className="error-text" role="alert">{error}</p>}
      {!result && <p className="muted">选择完整函数或编辑独立片段。只编译可信代码，不执行程序。支持常用标准头文件，工程依赖需在片段中补全。</p>}
      {result && active && <>
        <div className="asm-compare">
          <button type="button" onClick={() => setShowBaseline(false)} aria-pressed={!showBaseline}>
            <span className="grow clip" title={result.name}>{result.name}</span><strong>{bytes(result.bytes)}</strong>
          </button>
          {baseline && <button type="button" onClick={() => setShowBaseline(true)} aria-pressed={showBaseline}>
            <span className="grow clip" title={baseline.name}>基准 · {baseline.name}</span><strong>{bytes(baseline.bytes)}</strong>
          </button>}
        </div>
        <div className="asm-controls sub">
          <span className="grow">{delta != null && `相对基准 ${delta > 0 ? '+' : ''}${delta} B`}</span>
          <button type="button" className="link" onClick={() => { setBaseline(result); setShowBaseline(false); }}>
            {baseline ? '以最新结果为基准' : '设为对比基准'}
          </button>
          {baseline && <button type="button" className="text-button" onClick={() => { setBaseline(null); setShowBaseline(false); }}>清除</button>}
        </div>
        <details className="asm-details sub">
          <summary>{active.remote ? '远程指令字节' : '目标文件代码段（含对齐）'} · {active.rows.length} 条指令{active.cached && ' · 本地缓存'}</summary>
          <code>{active.flags}</code>
          {Object.entries(active.sections).map(([key, size]) => <div key={key}>{key} · {bytes(size)}</div>)}
        </details>
        <p className="sub">{linked ? '点击汇编可跳回编辑器。' : '点击源码快照可联动高亮对应指令。'}{!hasMatch && '当前行没有对应指令，优化可能合并或移除源码行。'}</p>
        <div className={linked ? 'asm-list' : 'asm-list paired'} ref={listing}>
          {!linked && <div className="asm-column" aria-label="源码快照">
            {active.source.map((sourceLine, index) => (
              <button type="button" key={index} aria-current={index + 1 === activeLine ? 'location' : undefined}
                onClick={() => jump(active.start + index)}>
                <span>{index + active.start}</span><code>{sourceLine}</code>
              </button>
            ))}
          </div>}
          <div className="asm-column" aria-label="汇编指令">
            {active.rows.map((row, index) => {
              const line = row.line && row.line > 0 && row.line <= active.source.length ? active.start + row.line - 1 : null;
              return <Fragment key={index}>
                {row.function && row.function !== active.rows[index - 1]?.function && <h4>{row.function}</h4>}
                <button type="button" title={line ? active.source[line - active.start] : '无对应源码行'}
                  disabled={!line} aria-current={line === focus ? 'location' : undefined}
                  onClick={() => line && jump(line)}>
                  <span>{line ?? '·'}</span><span>{row.address}</span><code>{row.text}</code>
                </button>
              </Fragment>;
            })}
          </div>
        </div>
      </>}
    </section>
  );
}
