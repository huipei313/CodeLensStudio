import { memo, useMemo, useState } from 'react';
import { baseName, RULE_LABEL, SEVERITY_LABEL } from '../labels';
import type { Audit, Finding, FindingAccess, Place } from '../types';

type ScopeFilter = 'all' | 'isr' | 'functional';

interface Props {
  audit: Audit;
  selected: string | null;
  onSelect: (id: string | null) => void;
  go: (place: Place) => void;
}

export const AuditPanel = memo(function AuditPanel({ audit, selected, onSelect, go }: Props) {
  const [scope, setScope] = useState<ScopeFilter>('all');
  const [rule, setRule] = useState('');

  const scopedFindings = useMemo(
    () => audit.findings.filter((f) => scope === 'all' || (f.scope ?? 'isr') === scope),
    [audit.findings, scope],
  );
  const rules = useMemo(() => [...new Set(scopedFindings.map((f) => f.rule))], [scopedFindings]);
  const activeRule = rules.includes(rule) ? rule : '';
  const shown = useMemo(
    () => scopedFindings.filter((f) => !activeRule || f.rule === activeRule),
    [scopedFindings, activeRule],
  );
  const isrCount = audit.scopes?.isr ?? audit.findings.filter((f) => (f.scope ?? 'isr') === 'isr').length;
  const funcCount = audit.scopes?.functional ?? audit.findings.filter((f) => f.scope === 'functional').length;

  return (
    <>
      <div className="audit-summary">
        <p>
          检查了 {audit.isr_entries} 个中断入口、{audit.thread_entries} 个主循环/任务入口
          {audit.checked_functions !== undefined ? `，以及 ${audit.checked_functions} 个业务函数` : ''}。
        </p>
        <div className="segmented audit-scope" role="group" aria-label="按审计类别筛选">
          <button type="button" aria-pressed={scope === 'all'} onClick={() => setScope('all')}>
            全部 ({audit.findings.length})
          </button>
          <button type="button" aria-pressed={scope === 'isr'} onClick={() => setScope('isr')}>
            中断并发 ({isrCount})
          </button>
          <button type="button" aria-pressed={scope === 'functional'} onClick={() => setScope('functional')}>
            功能代码 ({funcCount})
          </button>
        </div>
        {rules.length > 1 && (
          <select value={activeRule} onChange={(event) => setRule(event.target.value)} aria-label="按规则筛选">
            <option value="">全部规则（{scopedFindings.length}）</option>
            {rules.map((id) => (
              <option key={id} value={id}>
                {RULE_LABEL[id] ?? id}（{scopedFindings.filter((f) => f.rule === id).length}）
              </option>
            ))}
          </select>
        )}
      </div>
      <div className="scroll">
        {shown.length === 0 && (
          <p className="empty">
            {scope === 'isr' && audit.isr_entries === 0
              ? '没有识别到中断入口，因此没有可检查的中断上下文。'
              : '没有发现风险点。'}
          </p>
        )}
        {shown.map((finding) => (
          <FindingCard
            key={finding.id}
            finding={finding}
            open={finding.id === selected}
            onToggle={() => {
              const opening = finding.id !== selected;
              onSelect(opening ? finding.id : null);
              if (opening) go({ file: finding.file, line: finding.line });
            }}
            go={go}
          />
        ))}
      </div>
    </>
  );
});

function FindingCard(props: { finding: Finding; open: boolean; onToggle: () => void; go: (place: Place) => void }) {
  const { finding, open, onToggle, go } = props;
  return (
    <article className={`finding${open ? ' open' : ''}`}>
      <button type="button" className="finding-head" aria-expanded={open} onClick={onToggle}>
        <span className={`severity ${finding.severity}`} title={`${SEVERITY_LABEL[finding.severity]}风险`}>
          {SEVERITY_LABEL[finding.severity]}
        </span>
        <span className="grow">
          <span className="finding-title">{finding.title}</span>
          <span className="sub clip">
            {finding.scope === 'functional' ? '功能代码 · ' : ''}
            {baseName(finding.file)}:{finding.line}
            {finding.inferred && ' · 依据推断的调用关系'}
          </span>
        </span>
      </button>
      {open && (
        <div className="finding-body">
          <p>{finding.message}</p>
          <p>
            <strong>建议</strong> {finding.suggestion}
          </p>
          {finding.chain && (
            <>
              <h4>调用链</h4>
              <ol className="chain">
                {finding.chain.map((step, index) => (
                  <li key={`${index}-${step.name}`}>
                    <button type="button" className="row" onClick={() => go({ file: step.file, line: step.line })}>
                      <span className="mono clip grow">{step.name}</span>
                      <span className="sub">
                        {baseName(step.file)}:{step.line}
                      </span>
                    </button>
                  </li>
                ))}
              </ol>
              {finding.entries && finding.entries.length > 1 && (
                <p className="muted">可达入口：{finding.entries.map((e) => e.name).join('、')}</p>
              )}
            </>
          )}
          {finding.isr_accesses && <AccessList title="中断中的访问" items={finding.isr_accesses} go={go} />}
          {finding.thread_accesses && <AccessList title="主循环或任务中的访问" items={finding.thread_accesses} go={go} />}
        </div>
      )}
    </article>
  );
}

const MODE: Record<string, string> = { r: '读', w: '写', rw: '读改写' };

function AccessList({ title, items, go }: { title: string; items: FindingAccess[]; go: (place: Place) => void }) {
  return (
    <>
      <h4>{title}</h4>
      {items.map((item) => (
        <button
          type="button"
          key={`${item.function}-${item.line}-${item.rw}-${item.phase}`}
          className="row"
          onClick={() => go({ file: item.file, line: item.line })}
          title={`来自 ${item.entries.map((e) => e.name + (e.inferred ? '（推断）' : '')).join('、')}`}
        >
          <span className={`rw ${item.rw}`}>{MODE[item.rw] ?? item.rw}</span>
          <span className="mono clip grow">{item.name}</span>
          {item.phase === 'init' && <span className="tag">初始化</span>}
          {item.protected && <span className="tag">临界区</span>}
          <span className="sub">
            {baseName(item.file)}:{item.line}
          </span>
        </button>
      ))}
    </>
  );
}
