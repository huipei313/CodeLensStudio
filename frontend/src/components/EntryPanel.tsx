import { memo, useEffect, useMemo, useRef, useState } from 'react';
import { baseName, folderName, guardText, kindTone } from '../labels';
import type { Entry, FeatureModule, ModuleFunction, Slice, SliceNode } from '../types';
import { Icon } from './Icon';

interface ListProps {
  entries: Entry[];
  modules: FeatureModule[];
  tab: 'entries' | 'modules';
  onTab: (tab: 'entries' | 'modules') => void;
  hidden: ReadonlySet<string>;
  onOpen: (target: { id: string; name: string }) => void;
}

export const EntryList = memo(function EntryList({ entries, modules, tab, onTab, hidden, onOpen }: ListProps) {
  const visible = entries.filter((entry) => !(entry.noise && hidden.has(entry.noise)));
  const groups = new Map<string, Entry[]>();
  for (const entry of visible) groups.set(entry.kind_label, [...(groups.get(entry.kind_label) ?? []), entry]);
  const totalFunctions = modules.reduce((sum, mod) => sum + mod.total_count, 0);

  return (
    <>
      <div className="entry-tabs">
        <div className="segmented" role="tablist" aria-label="主干分类">
          <button type="button" role="tab" aria-selected={tab === 'entries'} onClick={() => onTab('entries')}>
            执行入口 ({visible.length})
          </button>
          <button type="button" role="tab" aria-selected={tab === 'modules'} onClick={() => onTab('modules')}>
            功能模块 ({totalFunctions})
          </button>
        </div>
      </div>
      {tab === 'entries' ? (
        <div className="scroll">
          {visible.length === 0 ? (
            <p className="empty">没有找到程序入口。可以切换到“功能模块”打开任意核心业务函数生成切片。</p>
          ) : (
            [...groups].map(([label, items]) => (
              <section key={label}>
                <h3 className="group">
                  {label}
                  <span>{items.length}</span>
                </h3>
                {items.map((entry) => (
                  <button type="button" key={entry.id} className="row entry" onClick={() => onOpen(entry)}>
                    <span className={`dot ${kindTone(entry.kind)}`} />
                    <span className="grow">
                      <span className="mono clip">{entry.name}</span>
                      <span className="sub clip">
                        {entry.detail}
                        {entry.triggered_by.length > 0 && ` · 由 ${entry.triggered_by.map((t) => t.name).join('、')} 触发`}
                      </span>
                    </span>
                    <span className="count" title="从这里可达的用户函数数量">
                      {entry.reach}
                    </span>
                  </button>
                ))}
              </section>
            ))
          )}
        </div>
      ) : (
        <ModuleList modules={modules} onOpen={onOpen} />
      )}
    </>
  );
});

function ModuleList({ modules, onOpen }: { modules: FeatureModule[]; onOpen: (fn: ModuleFunction) => void }) {
  const [query, setQuery] = useState('');
  const hasCore = useMemo(() => modules.some((mod) => mod.core_count > 0), [modules]);
  const [showAll, setShowAll] = useState(!hasCore);
  const needle = query.trim().toLowerCase();

  const filtered = useMemo(() => {
    const out: { module: FeatureModule; functions: ModuleFunction[] }[] = [];
    for (const mod of modules) {
      const fns = mod.functions.filter((fn) => {
        if (!showAll && !needle && fn.role !== 'core') return false;
        if (!needle) return true;
        return (
          fn.name.toLowerCase().includes(needle) ||
          mod.file.toLowerCase().includes(needle) ||
          fn.doc.toLowerCase().includes(needle)
        );
      });
      if (fns.length > 0) out.push({ module: mod, functions: fns });
    }
    return out;
  }, [modules, needle, showAll]);

  return (
    <>
      <div className="module-tools">
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="筛选功能函数或文件…"
          aria-label="筛选功能模块"
          spellCheck={false}
        />
        {hasCore && !needle && (
          <label className="switch">
            <input type="checkbox" checked={showAll} onChange={(event) => setShowAll(event.target.checked)} />
            <span>含初始化/辅助</span>
          </label>
        )}
      </div>
      <div className="scroll">
        {filtered.length === 0 ? (
          <p className="empty">
            {modules.length === 0 ? '没有找到非入口的业务函数。' : '没有匹配的功能函数。'}
          </p>
        ) : (
          filtered.map(({ module, functions }) => {
            const dir = folderName(module.file);
            return (
              <details key={module.file} className="module-group" open>
                <summary className="module-head" title={module.file}>
                  <span className="mono clip grow">{baseName(module.file)}</span>
                  {dir && <span className="sub clip module-dir">{dir}</span>}
                  <span className="count">{functions.length}</span>
                </summary>
                {functions.map((fn) => {
                  const isr = fn.sides.includes('isr');
                  const thread = fn.sides.includes('thread');
                  const dot = isr ? 'isr' : thread ? 'thread' : '';
                  const embedded = /\.(?:[ch](?:pp|xx)?|cc|hh|hpp|hxx|ino|s|asm)$/i.test(module.file);
                  const sideTag = isr && thread ? '双上下文' : isr ? '中断' : thread ? (embedded ? '主循环' : '主流程') : '';
                  return (
                    <button type="button" key={fn.id} className="row entry" onClick={() => onOpen(fn)}>
                      <span className={`dot${dot ? ` ${dot}` : ''}`} />
                      <span className="grow">
                        <span className="step-title">
                          <span className="mono clip">{fn.name}</span>
                          {sideTag && <span className="tag">{sideTag}</span>}
                          {fn.role === 'init' && <span className="tag">初始化</span>}
                          {fn.role !== 'init' && fn.callers === 0 && <span className="tag inferred">未调用</span>}
                        </span>
                        <span className="sub clip">
                          {fn.doc || `第 ${fn.start}–${fn.end} 行 · ${fn.lines} 行`}
                        </span>
                      </span>
                      <span className="count" title="从这里可达的用户函数数量">
                        {fn.reach}
                      </span>
                    </button>
                  );
                })}
              </details>
            );
          })
        )}
      </div>
    </>
  );
}

interface TimelineProps {
  title: string;
  slice: Slice;
  depth: number;
  current: string | null;
  collapsed: ReadonlySet<string>;
  steps: ReadonlyMap<string, number>;
  onBack: () => void;
  onDepth: (depth: number) => void;
  onStep: (node: SliceNode) => void;
  onToggle: (node: SliceNode) => void;
  onCollapseAll: (collapse: boolean) => void;
}

export const Timeline = memo(function Timeline(props: TimelineProps) {
  const { title, slice, depth, current, collapsed, steps, onBack, onDepth, onStep, onToggle, onCollapseAll } = props;
  const list = useRef<HTMLDivElement>(null);

  useEffect(() => {
    list.current?.querySelector('[aria-current="step"]')?.scrollIntoView({ block: 'nearest' });
  }, [current, slice]);

  const { rows, byKey, parentOf } = useMemo(() => {
    const rows: SliceNode[] = [];
    const byKey = new Map<string, SliceNode>();
    const parentOf = new Map<string, SliceNode>();
    const walk = (node: SliceNode, visible: boolean, parent: SliceNode | null) => {
      byKey.set(node.key, node);
      if (parent) parentOf.set(node.key, parent);
      if (visible) rows.push(node);
      const childrenVisible = visible && !collapsed.has(node.key);
      for (const child of node.children) walk(child, childrenVisible, node);
    };
    walk(slice.root, true, null);
    return { rows, byKey, parentOf };
  }, [slice, collapsed]);

  return (
    <>
      <div className="timeline-head">
        <button type="button" className="icon-button" onClick={onBack} title="返回入口列表">
          <Icon name="back" />
        </button>
        <span className="mono clip grow" title={title}>
          {title}
        </span>
      </div>
      <div className="timeline-tools">
        <span className="stepper" title="沿调用树展开的层数">
          深度
          <button type="button" onClick={() => onDepth(depth - 1)} disabled={depth <= 1} aria-label="减少深度">
            <Icon name="minus" size={12} />
          </button>
          <output>{depth}</output>
          <button type="button" onClick={() => onDepth(depth + 1)} disabled={depth >= 20} aria-label="增加深度">
            <Icon name="plus" size={12} />
          </button>
        </span>
        <span className="grow" />
        <button type="button" className="text-button" onClick={() => onCollapseAll(true)}>
          全部收起
        </button>
        <button type="button" className="text-button" onClick={() => onCollapseAll(false)}>
          全部展开
        </button>
      </div>
      <div className="scroll timeline" ref={list}>
        {rows.map((node) => {
          const originNode = node.state === 'repeat' && node.repeat_of ? byKey.get(node.repeat_of) : undefined;
          const originStep = node.state === 'repeat' && node.repeat_of ? steps.get(node.repeat_of) : undefined;
          const originCaller = node.state === 'repeat' && node.repeat_of ? parentOf.get(node.repeat_of) : undefined;
          return (
            <TimelineRow
              key={node.key}
              node={node}
              number={steps.get(node.key)}
              active={node.key === current}
              collapsed={collapsed.has(node.key)}
              originNode={originNode}
              originStep={originStep}
              originCaller={originCaller}
              onStep={onStep}
              onToggle={onToggle}
            />
          );
        })}
        {slice.truncated && <p className="empty">切片过大，已停止展开。可以减小深度，或从更靠内的函数开始。</p>}
      </div>
    </>
  );
});

interface RowProps {
  node: SliceNode;
  number: number | undefined;
  active: boolean;
  collapsed: boolean;
  originNode?: SliceNode;
  originStep?: number;
  originCaller?: SliceNode;
  onStep: (node: SliceNode) => void;
  onToggle: (node: SliceNode) => void;
}

function TimelineRow({
  node, number, active, collapsed, originNode, originStep, originCaller, onStep, onToggle,
}: RowProps) {
  const expandable = node.children.length > 0 || node.state === 'truncated' || node.state === 'repeat';
  const closed = collapsed || node.children.length === 0;
  const guards = node.guards.map(guardText).join(' 且 ');
  const indent = { paddingLeft: 6 + Math.min(node.depth, 12) * 13 };
  if (node.external) {
    return (
      <div className="step external" style={indent} title="项目中没有它的实现">
        <span className="step-toggle" />
        <span className="step-number" />
        <span className="mono clip">{node.name}</span>
      </div>
    );
  }
  const repeatLabel = originStep !== undefined ? `同第 ${originStep} 步` : '重复';
  const repeatTitle = originNode
    ? `首次展开于${originStep !== undefined ? `第 ${originStep} 步` : '前面分支'}${originCaller ? `（在 ${originCaller.name} 中调用）` : ''}，点击跳转；点击左侧箭头可在此处再次展开`
    : '前面已展开过相同函数，点击左侧箭头可在此处再次展开';
  return (
    <div className={`step${active ? ' active' : ''}`} style={indent} aria-current={active ? 'step' : undefined}>
      {expandable ? (
        <button
          type="button"
          className="step-toggle"
          aria-expanded={!closed}
          onClick={() => onToggle(node)}
          title={node.state === 'repeat' ? '前面已出现过，点击在此处再次展开' : closed ? '展开' : '收起'}
        >
          <Icon name={closed ? 'forward' : 'down'} size={12} />
        </button>
      ) : (
        <span className="step-toggle" />
      )}
      <button type="button" className="step-main" onClick={() => onStep(node)}>
        <span className="step-number">{number}</span>
        <span className="grow">
          <span className="step-title">
            <span className="mono clip">{node.name}</span>
            {node.call_lines.length > 1 && <span className="tag">×{node.call_lines.length}</span>}
            {node.inferred && (
              <span className="tag inferred" title="由函数指针或命名约定推断，不是直接调用">
                推断
              </span>
            )}
            {node.state === 'repeat' && !originNode && <span className="tag" title={repeatTitle}>重复</span>}
            {node.state === 'recursive' && <span className="tag">递归</span>}
            {node.state === 'truncated' && <span className="tag">更多</span>}
            {node.critical && <span className="tag">临界区</span>}
          </span>
          <span className="sub clip" title={guards || undefined}>
            {node.file && baseName(node.file)}
            {guards && <span className="guard"> · {guards}</span>}
          </span>
        </span>
      </button>
      {node.state === 'repeat' && originNode && (
        <button
          type="button"
          className="tag repeat-link"
          title={repeatTitle}
          onClick={() => onStep(originNode)}
        >
          {originStep !== undefined ? repeatLabel : '跳转首次'}
        </button>
      )}
    </div>
  );
}

export function useCollapsed(): [ReadonlySet<string>, (update: (keys: Set<string>) => void) => void] {
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const change = (update: (keys: Set<string>) => void) =>
    setCollapsed((previous) => {
      const next = new Set(previous);
      update(next);
      return next;
    });
  return [collapsed, change];
}
