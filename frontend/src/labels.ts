import type { EntryKind, Guard, Severity, Side } from './types';

export const SIDE_LABEL: Record<Side, string> = { isr: '中断', thread: '主循环/任务', exception: '异常' };
export const SEVERITY_LABEL: Record<Severity, string> = { high: '高', medium: '中', low: '低' };
export const RULE_LABEL: Record<string, string> = {
  'shared-missing-volatile': '共享变量缺少 volatile',
  'shared-unprotected-rmw': '读改写缺少临界区',
  'shared-torn-access': '64 位变量非原子访问',
  'isr-unsafe-call': '中断内调用不安全接口',
  'busy-wait-no-timeout': '轮询等待缺少超时退出',
  'unchecked-status-call': '未检查外设/RTOS 返回状态',
  'unguarded-division': '除/取模缺少零值保护',
  'switch-missing-default': 'switch 缺少 default 分支',
  'empty-catch-block': '空的 catch 异常块',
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

export const LANGUAGE: Record<string, string> = { c: 'C', cpp: 'C++', java: 'Java', python: 'Python', asm: '汇编' };

export const KIND_LABEL: Record<string, string> = {
  function: '函数',
  struct: '结构体',
  union: '联合体',
  enum: '枚举',
  class: '类',
  typedef: '类型',
  macro: '宏',
  variable: '变量',
  file: '文件',
};

export function folderName(path: string): string {
  return path.slice(0, Math.max(0, path.lastIndexOf('/')));
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

export function formatAge(seconds: number): string {
  const minutes = Math.floor((Date.now() / 1000 - seconds) / 60);
  if (minutes < 1) return '刚刚';
  if (minutes < 60) return `${minutes} 分钟前`;
  if (minutes < 24 * 60) return `${Math.floor(minutes / 60)} 小时前`;
  if (minutes < 30 * 24 * 60) return `${Math.floor(minutes / 1440)} 天前`;
  return new Date(seconds * 1000).toLocaleDateString('zh-CN');
}
