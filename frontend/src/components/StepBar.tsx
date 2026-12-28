import { memo } from 'react';
import { guardText } from '../labels';
import type { SliceNode } from '../types';
import { Icon } from './Icon';

interface Props {
  node: SliceNode;
  chain: SliceNode[];
  index: number;
  total: number;
  repeatOf?: { node: SliceNode; step?: number; callerName?: string } | null;
  /** False while the editor shows something other than the current step. */
  onStepNow: boolean;
  onMove: (offset: number) => void;
  onSelect: (node: SliceNode) => void;
  onCallSite: (caller: SliceNode, line: number) => void;
}

export const StepBar = memo(function StepBar({ node, chain, index, total, repeatOf, onStepNow, onMove, onSelect, onCallSite }: Props) {
  const caller = chain.at(-2);
  return (
    <div className="stepbar">
      <div className="stepbar-main">
        <button type="button" className="button" disabled={index <= 0} onClick={() => onMove(-1)} title="上一步（[ 键）">
          <Icon name="back" />
          上一步
        </button>
        <button
          type="button"
          className="button"
          disabled={index >= total - 1}
          onClick={() => onMove(1)}
          title="下一步（] 键）"
        >
          下一步
          <Icon name="forward" />
        </button>
        <span className="step-count">
          {index + 1} / {total}
        </span>
        <nav className="chain-path" aria-label="调用链">
          {chain.map((item, position) => (
            <span key={item.key}>
              {position > 0 && <span className="separator">›</span>}
              <button
                type="button"
                className={`link mono${item === node ? ' current' : ''}`}
                onClick={() => onSelect(item)}
              >
                {item.name}
              </button>
            </span>
          ))}
        </nav>
        {!onStepNow && (
          <button type="button" className="button primary" onClick={() => onSelect(node)}>
            回到第 {index + 1} 步
          </button>
        )}
      </div>
      {(caller || repeatOf || node.excluded.length > 0 || node.dead_calls > 0 || node.hidden_calls.length > 0) && (
        <p className="step-info">
          {caller && (
            <span>
              在 {caller.name} 的第{' '}
              {node.call_lines.map((line, position) => (
                <span key={line}>
                  {position > 0 && '、'}
                  <button type="button" className="link" onClick={() => onCallSite(caller, line)}>
                    {line}
                  </button>
                </span>
              ))}{' '}
              行进入
            </span>
          )}
          {repeatOf && (
            <span>
              与{' '}
              <button type="button" className="link" onClick={() => onSelect(repeatOf.node)}>
                {repeatOf.step !== undefined ? `第 ${repeatOf.step} 步` : '首次展开处'}
              </button>
              {repeatOf.callerName ? `（${repeatOf.callerName}）` : ''} 相同，默认不再重复展开
            </span>
          )}
          {node.via.length > 0 && <span>经 {node.via.join(' → ')}</span>}
          {node.guards.length > 0 && <span className="guard">条件：{node.guards.map(guardText).join(' 且 ')}</span>}
          {node.critical && <span>调用时处于临界区</span>}
          {node.inferred && <span>调用关系为推断</span>}
          {node.excluded.length > 0 && <span>已排除不属于此入口的分支：{node.excluded.join('、')}</span>}
          {node.dead_calls > 0 && <span>{node.dead_calls} 处调用位于 return 之后，不会执行</span>}
          {node.hidden_calls.length > 0 && (
            <span title={node.hidden_calls.join('\n')}>已隐藏 {node.hidden_calls.length} 个样板调用</span>
          )}
        </p>
      )}
    </div>
  );
});
