import { useEffect, useLayoutEffect, useSyncExternalStore } from 'react';

export interface Command {
  id: string;
  title: string;
  /** Key combinations such as `Ctrl+Shift+F`. The first one is shown in menus. */
  keys?: string[];
  enabled?: boolean;
  checked?: boolean;
  run: () => void;
}

const layers = new Map<string, Command[]>();
let version = 0;
const listeners = new Set<() => void>();
const notify = () => {
  version += 1;
  for (const listener of listeners) listener();
};
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};

/** Re-renders consumers when command availability changes. */
export const useCommandVersion = () => useSyncExternalStore(subscribe, () => version);

/** Publish the commands of a component for as long as it is mounted. Later layers win. */
export function useCommands(layer: string, commands: Command[]) {
  useLayoutEffect(() => {
    const prev = layers.get(layer);
    const prevKey = prev?.map((c) => `${c.id}:${c.enabled !== false}`).join(',') ?? '';
    const nextKey = commands.map((c) => `${c.id}:${c.enabled !== false}`).join(',');
    layers.set(layer, commands);
    if (prevKey !== nextKey) notify();
  });
  useEffect(
    () => () => {
      layers.delete(layer);
      notify();
    },
    [layer],
  );
}

export const allCommands = () => [...layers.values()].flat();
export const findCommand = (id: string) => allCommands().findLast((command) => command.id === id);

export function runCommand(id: string) {
  const command = findCommand(id);
  if (command && command.enabled !== false) command.run();
}

const NAMED: Record<string, string> = {
  BracketLeft: '[',
  BracketRight: ']',
  Comma: ',',
  Period: '.',
  Slash: '/',
  Backslash: '\\',
  Equal: '=',
  Minus: '-',
};

/** The combination pressed, independent of the keyboard layout and input method. */
export function chord(event: KeyboardEvent): string {
  const { code } = event;
  const key = /^Key[A-Z]$/.test(code) ? code[3] : /^Digit\d$/.test(code) ? code[5] : (NAMED[code] ?? event.key);
  const held = [
    (event.ctrlKey || event.metaKey) && 'Ctrl',
    event.shiftKey && 'Shift',
    event.altKey && 'Alt',
  ].filter(Boolean);
  return [...held, key].join('+');
}

const LABEL: Record<string, string> = { ArrowLeft: '←', ArrowRight: '→', Tab: 'Tab' };
export const keyLabel = (keys: string) =>
  keys
    .split('+')
    .map((part) => LABEL[part] ?? part)
    .join('+');

const BLOCKED_BROWSER_KEYS = new Set([
  'F5',
  'F3',
  'F7',
  'Ctrl+R',
  'Ctrl+Shift+R',
  'Ctrl+S',
  'Ctrl+U',
  'Ctrl+P',
  'Ctrl+F',
  'Ctrl+G',
]);

function handle(event: KeyboardEvent) {
  if (event.isComposing) return;
  const keys = chord(event);
  const target = event.target instanceof Element ? event.target : document.body;
  const command = allCommands().findLast((item) => item.keys?.includes(keys));
  const dialogOpen = Boolean(document.querySelector('dialog[open]'));
  if (!command) {
    if (BLOCKED_BROWSER_KEYS.has(keys) && !(keys === 'Ctrl+F' && target.closest('.monaco-editor') && !dialogOpen)) {
      event.preventDefault();
    }
    return;
  }
  // The search box of the editor has its own switches on Alt and a letter.
  if (/^Alt\+[A-Z]$/.test(keys) && target.closest('.find-widget')) return;
  const modified = /^(Ctrl|Alt|Shift\+F\d|F\d)/.test(keys);
  const source = target.closest('.monaco-editor') && !target.closest('.find-widget, .callee');
  if (!modified && (target.closest('input, textarea, select, dialog') && !source)) return;
  // Browser defaults such as closing or reloading the window stay blocked even when the command cannot run.
  event.preventDefault();
  event.stopPropagation();
  if (command.enabled !== false && !dialogOpen) command.run();
}

export function useShortcuts() {
  useEffect(() => {
    window.addEventListener('keydown', handle, true);
    return () => window.removeEventListener('keydown', handle, true);
  }, []);
}

/** Menu layout. Commands that are not available in the current state are left out. */
export const MENUS: { title: string; items: string[] }[] = [
  {
    title: '文件',
    items: [
      'file.open', 'file.github', '-', 'file.rescan', 'file.noise', 'file.close', '-', 'file.report', 'file.notes',
      'file.reveal', '-', 'app.settings', 'app.logout', 'app.quit',
    ],
  },
  { title: '编辑', items: ['edit.copy', 'edit.location', 'edit.note', '-', 'edit.find', 'view.search'] },
  {
    title: '查看',
    items: [
      'app.palette', '-', 'view.overview', 'view.entries', 'view.files', 'view.audit', 'view.notes', '-',
      'panel.context', 'panel.learning', 'panel.registers', 'panel.assembly', 'panel.memory', 'panel.manuals', '-',
      'view.sidebar', 'view.inspector', 'view.wrap', 'view.minimap', 'view.theme', '-',
      'view.zoomIn', 'view.zoomOut', 'view.zoomReset',
    ],
  },
  {
    title: '转到',
    items: [
      'go.anything', 'go.symbol', 'go.line', '-', 'go.definition', 'go.occurrences', '-', 'go.back', 'go.forward', '-',
      'go.previousStep', 'go.nextStep', '-', 'tab.next', 'tab.previous', 'tab.close', 'tab.reopen',
    ],
  },
  { title: '帮助', items: ['help.keys', 'help.about'] },
];

/** The menu entries that exist right now, without leading, trailing or doubled separators. */
export function menuItems(items: string[]): (Command | null)[] {
  const found: (Command | null)[] = [];
  for (const id of items) {
    if (id === '-') {
      if (found.at(-1)) found.push(null);
      continue;
    }
    const command = findCommand(id);
    if (command) found.push(command);
  }
  if (found.at(-1) === null) found.pop();
  return found;
}
