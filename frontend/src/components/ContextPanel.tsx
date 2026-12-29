import { type ReactNode, useEffect, useState } from 'react';
import { api } from '../api';
import { baseName, kindTone, SIDE_LABEL } from '../labels';
import type { FileView, Finding, FunctionView, Place, Side, VariableUse, VariableView } from '../types';
import { Icon } from './Icon';

interface Props {
  pid: string;
  file: FileView | null;
  view: FunctionView | null;
  findings: Finding[];
  hidden: ReadonlySet<string>;
  go: (place: Place) => void;
  onSlice: (id: string, name: string) => void;
  onFinding: (id: string) => void;
  children: ReactNode;
}

export function ContextPanel({ pid, file, view, findings, hidden, go, onSlice, onFinding, children }: Props) {
  return (
    <aside className="panel right" aria-label="上下文">
      <div className="scroll">
        {view ? (
          <FunctionContext {...{ pid, view, findings, hidden, go, onSlice, onFinding }} />
        ) : (
          file && <FileContext file={file} go={go} />
        )}
        {children}
      </div>
    </aside>
  );
}

function Section({ title, count, children }: { title: string; count?: number; children: ReactNode }) {
  const [open, setOpen] = useState(true);
  return (
    <section className="section">
      <button type="button" className="section-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name={open ? 'down' : 'forward'} size={12} />
        <span className="grow">{title}</span>
        {count !== undefined && <span className="count">{count}</span>}
      </button>
      {open && children}
    </section>
  );
}

type FunctionProps = Omit<Props, 'file' | 'view' | 'children'> & { view: FunctionView };

function FunctionContext({ pid, view, findings, hidden, go, onSlice, onFinding }: FunctionProps) {
  const [allContexts, setAllContexts] = useState(false);
  const callers = view.callers.filter((c) => !(c.noise && hidden.has(c.noise)));
  const callees = view.callees.filter((c) => !(c.noise && hidden.has(c.noise)));
  const hiddenCallees = view.callees.length - callees.length;
  const hiddenCallers = view.callers.filter((c) => !callers.includes(c));
  const contexts = allContexts ? view.contexts : view.contexts.slice(0, 5);
  const related = findings.filter((f) => view.findings.includes(f.id));

  return (
    <>
      <header className="context-head">
        <h2 className="mono">{view.name}</h2>
        <code className="signature">{view.signature}</code>
        {view.doc && <p className="doc">{view.doc}</p>}
        <div className="chips">
          {view.entry && <span className={`chip ${kindTone(view.entry.kind)}`}>{view.entry.label}入口</span>}
          {view.static && <span className="chip">static</span>}
          {view.weak && <span className="chip">weak</span>}
        </div>
        <button type="button" className="button" onClick={() => onSlice(view.id, view.name)}>
          <Icon name="slice" />
          从这里生成切片
        </button>
      </header>

      <Section title="运行上下文" count={view.contexts.length}>
        {view.contexts.length === 0 && <p className="empty">没有从任何入口找到调用路径。</p>}
        {contexts.map((context) => (
          <div className="row static" key={context.entry}>
            <span className={`dot ${kindTone(context.kind)}`} />
            <span className="mono clip grow">{context.name}</span>
            {context.phases.length === 1 && context.phases[0] === 'init' && <span className="tag">仅初始化</span>}
            {context.inferred && <span className="tag inferred">推断</span>}
          </div>
        ))}
        {view.contexts.length > 5 && (
          <button type="button" className="text-button pad" onClick={() => setAllContexts(!allContexts)}>
            {allContexts ? '收起' : `显示全部 ${view.contexts.length} 个`}
          </button>
        )}
      </Section>

      {related.length > 0 && (
        <Section title="安全审计" count={related.length}>
          {related.map((finding) => (
            <button type="button" className="row" key={finding.id} onClick={() => onFinding(finding.id)}>
              <span className={`severity ${finding.severity}`} />
              <span className="grow wrap">{finding.title}</span>
            </button>
          ))}
        </Section>
      )}

      <Section title="调用者" count={callers.length}>
        {view.callers.length === 0 && (
          <p className="empty">
            {!view.entry
              ? '没有找到调用者。'
              : view.entry.kind === 'main'
                ? '程序从这里启动。'
                : '由硬件、调度器或框架进入。'}
          </p>
        )}
        {callers.map((caller) => (
          <button
            type="button"
            className="row"
            key={caller.id}
            onClick={() =>
              go({ file: caller.file, line: caller.lines[0], focus: { start: caller.start, end: caller.end } })
            }
          >
            <span className="mono clip grow">{caller.name}</span>
            {caller.inferred && <span className="tag inferred">推断</span>}
            <span className="sub">
              {baseName(caller.file)}:{caller.lines.slice(0, 3).join(', ')}
              {caller.lines.length > 3 && '…'}
            </span>
          </button>
        ))}
        {hiddenCallers.length > 0 && (
          <p className="empty">由已隐藏的样板代码调用：{hiddenCallers.map((c) => c.name).join('、')}</p>
        )}
      </Section>

      <Section title="被调函数" count={callees.length}>
        {callees.map((callee) => (
          <button
            type="button"
            className="row"
            key={callee.id ?? callee.name}
            disabled={!callee.file}
            title={callee.file ? undefined : '项目中没有它的实现'}
            onClick={() =>
              callee.file &&
              go({ file: callee.file, line: callee.start, focus: { start: callee.start, end: callee.end } })
            }
          >
            <span className="mono clip grow">{callee.name}</span>
            {callee.via_macro && <span className="tag">宏 {callee.via_macro}</span>}
            {callee.dead && <span className="tag">不可达</span>}
            {callee.inferred && <span className="tag inferred">推断</span>}
            <span className="sub">{callee.file ? baseName(callee.file) : '外部'}</span>
          </button>
        ))}
        {hiddenCallees > 0 && (
          <p className="empty">
            {callees.length === 0
              ? `直接调用均归入样板或库（${hiddenCallees} 个），执行主干会自动穿过它们定位到业务回调。`
              : `另有 ${hiddenCallees} 个样板或库调用已隐藏。`}
          </p>
        )}
        {view.callees.length === 0 && <p className="empty">没有调用其他函数。</p>}
      </Section>

      <Section title="全局变量" count={view.variables.length}>
        {view.variables.length === 0 && <p className="empty">没有读写全局变量。</p>}
        {view.variables.map((variable) => (
          <VariableRow key={variable.id + variable.name} pid={pid} variable={variable} go={go} />
        ))}
      </Section>
    </>
  );
}

const names = (sides: Side[]) => (sides.length > 0 ? sides.map((s) => SIDE_LABEL[s]).join('、') : '无');

function VariableRow({ pid, variable, go }: { pid: string; variable: VariableUse; go: (place: Place) => void }) {
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<VariableView | null>(null);
  const [error, setError] = useState('');
  const all = new Set([...variable.sides.read, ...variable.sides.write]);
  const shared = all.has('isr') && all.has('thread') && variable.sides.write.length > 0;

  useEffect(() => {
    if (!open || detail) return;
    let current = true;
    setError('');
    api.variable(pid, variable.id).then(
      (data) => current && setDetail(data),
      (reason: Error) => current && setError(reason.message),
    );
    return () => {
      current = false;
    };
  }, [open, detail, pid, variable.id]);

  const field = variable.name.slice(variable.name.indexOf('.') + 1);
  const accesses = detail?.accesses.filter((a) => !variable.name.includes('.') || !a.path || a.path === field) ?? [];
  return (
    <div className="variable">
      <button type="button" className="row" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="rw-pair">
          <span className={`rw ${variable.read.length > 0 ? 'r' : 'off'}`}>读</span>
          <span className={`rw ${variable.write.length > 0 ? 'w' : 'off'}`}>写</span>
        </span>
        <span className="grow">
          <span className="mono clip">{variable.name}</span>
          <span className="sub clip">
            {variable.volatile && 'volatile '}
            {variable.type}
          </span>
        </span>
        {shared && <span className="chip isr" title="中断与主循环都会访问">跨上下文</span>}
      </button>
      {open && (
        <div className="variable-detail">
          <p className="muted">
            读：{names(variable.sides.read)}；写：{names(variable.sides.write)}
          </p>
          <button type="button" className="row" onClick={() => go({ file: variable.file, line: variable.line })}>
            <span className="grow">声明</span>
            <span className="sub">
              {baseName(variable.file)}:{variable.line}
            </span>
          </button>
          {error && <p className="error-text">{error}</p>}
          {accesses.map((access, index) => (
            <button
              type="button"
              className="row"
              key={`${access.function}-${access.line}-${access.rw}-${access.path}-${index}`}
              onClick={() => go({ file: access.file, line: access.line })}
            >
              <span className={`rw ${access.rw}`}>{{ r: '读', w: '写', rw: '改', addr: '址' }[access.rw]}</span>
              <span className="mono clip grow">{access.name}</span>
              {access.critical && <span className="tag">临界区</span>}
              {access.sides.includes('isr') && <span className="dot isr" title="中断上下文" />}
              {access.sides.includes('thread') && <span className="dot thread" title="主循环或任务" />}
              <span className="sub">
                {baseName(access.file)}:{access.line}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function FileContext({ file, go }: { file: FileView; go: (place: Place) => void }) {
  return (
    <>
      <header className="context-head">
        <h2 className="mono">{baseName(file.path)}</h2>
        <p className="muted wrap">{file.path}</p>
      </header>
      <Section title="函数" count={file.functions.length}>
        {file.functions.map((f) => (
          <button
            type="button"
            className="row"
            key={f.id}
            onClick={() => go({ file: f.file, line: f.start, focus: { start: f.start, end: f.end } })}
          >
            <span className="mono clip grow">{f.qualname}</span>
            <span className="sub">{f.start}</span>
          </button>
        ))}
      </Section>
      <Section title="包含与导入" count={file.includes.length}>
        {file.includes.map((item) => (
          <button
            type="button"
            className="row"
            key={`${item.line}-${item.target}`}
            disabled={!item.file}
            title={item.file ?? '不在项目中'}
            onClick={() => item.file && go({ file: item.file, line: 1 })}
          >
            <span className="mono clip grow">{item.target}</span>
            {!item.file && <span className="sub">外部</span>}
          </button>
        ))}
      </Section>
      <Section title="被这些文件包含" count={file.included_by.length}>
        {file.included_by.map((path) => (
          <button type="button" className="row" key={path} title={path} onClick={() => go({ file: path, line: 1 })}>
            <span className="mono clip grow">{baseName(path)}</span>
          </button>
        ))}
      </Section>
    </>
  );
}
