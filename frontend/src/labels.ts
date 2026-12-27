import type { EntryKind, Guard, Severity, Side } from './types';

export const SIDE_LABEL: Record<Side, string> = { isr: '中断', thread: '主循环/任务', exception: '异常' };
export const SEVERITY_LABEL: Record<Severity, string> = { high: '高', medium: '中', low: '低' };
export const RULE_LABEL: Record<string, string> = {
  'shared-missing-volatile': '共享变量缺少 volatile',
  'shared-unprotected-rmw': '读改写缺少临界区',
  'shared-torn-access': '64 位变量非原子访问',
  'isr-unsafe-call': '中断内调用不安全接口',
};

/** Which colour family an entry belongs to. */
export function kindTone(kind: EntryKind): 'isr' | 'thread' | 'task' | 'fault' {
  if (kind === 'isr' || kind === 'callback') return 'isr';
  if (kind === 'exception') return 'fault';
  return kind === 'main' || kind === 'command' ? 'thread' : 'task';
}

export function guardText([kind, text]: Guard): string {
  switch (kind) {
    case 'loop':
      return '主循环内';
    case 'else':
      return `非 (${text})`;
    case 'case':
      return text === 'default' ? 'default' : `case ${text}`;
    case 'if':
    case 'elif':
      return text;
    default:
      return `${kind} ${text}`;
  }
}

export function baseName(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1);
}
