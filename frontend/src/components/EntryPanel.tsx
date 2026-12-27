import { useEffect, useRef, useState } from 'react';
import { baseName, guardText, kindTone } from '../labels';
import type { Entry, Slice, SliceNode } from '../types';
import { Icon } from './Icon';

interface ListProps {
  entries: Entry[];
  hidden: ReadonlySet<string>;
  onOpen: (entry: Entry) => void;
}

export function EntryList({ entries, hidden, onOpen }: ListProps) {
  const visible = entries.filter((entry) => !(entry.noise && hidden.has(entry.noise)));
  const groups = new Map<string, Entry[]>();
  for (const entry of visible) groups.set(entry.kind_label, [...(groups.get(entry.kind_label) ?? []), entry]);

  if (visible.length === 0) {
    return <p className="empty">没有找到程序入口。可以用上方搜索打开任意函数，再从它生成切片。</p>;
  }
  return (
    <div className="scroll">
      {[...groups].map(([label, items]) => (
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
      ))}
    </div>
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

export function Timeline(props: TimelineProps) {
  const { title, slice, depth, current, collapsed, steps, onBack, onDepth, onStep, onToggle, onCollapseAll } = props;
  const list = useRef<HTMLDivElement>(null);

  useEffect(() => {
    list.current?.querySelector('[aria-current="step"]')?.scrollIntoView({ block: 'nearest' });
  }, [current, slice]);

  const rows: SliceNode[] = [];
  const walk = (node: SliceNode) => {
    rows.push(node);
    if (!collapsed.has(node.key)) node.children.forEach(walk);
  };
  walk(slice.root);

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
        {rows.map((node) => (
          <TimelineRow
            key={node.key}
            node={node}
            number={steps.get(node.key)}
            active={node.key === current}
            collapsed={collapsed.has(node.key)}
            onStep={onStep}
            onToggle={onToggle}
          />
        ))}
        {slice.truncated && <p className="empty">切片过大，已停止展开。可以减小深度，或从更靠内的函数开始。</p>}
      </div>
    </>
  );
}

interface RowProps {
  node: SliceNode;
  number: number | undefined;
  active: boolean;
  collapsed: boolean;
  onStep: (node: SliceNode) => void;
  onToggle: (node: SliceNode) => void;
}

function TimelineRow({ node, number, active, collapsed, onStep, onToggle }: RowProps) {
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
            {node.state === 'repeat' && <span className="tag">重复</span>}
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
