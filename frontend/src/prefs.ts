import { useSyncExternalStore } from 'react';
import type { Place } from './types';

export interface Prefs {
  theme: 'dark' | 'light' | 'system';
  fontSize: number;
  wordWrap: boolean;
  minimap: boolean;
  /** Scale of the whole interface in the application window. */
  zoom: number;
  /** Open the last project again when the application starts. */
  restore: boolean;
  /** Silently check GitHub Releases for updates when the application starts. */
  checkUpdates: boolean;
}

const KEY = 'codelens.prefs';
const DEFAULTS: Prefs = {
  theme: 'dark',
  fontSize: 13,
  wordWrap: false,
  minimap: false,
  zoom: 1,
  restore: true,
  checkUpdates: true,
};
export const FONT_SIZES = [11, 12, 13, 14, 15, 16, 18, 20];
export const ZOOMS = [0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75];

function read<T>(key: string): Partial<T> | null {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) ?? 'null');
    return value && typeof value === 'object' ? (value as Partial<T>) : null;
  } catch {
    return null;
  }
}

function clean(raw: Partial<Prefs> | null): Prefs {
  const merged = { ...DEFAULTS, ...raw };
  return {
    theme: ['dark', 'light', 'system'].includes(merged.theme) ? merged.theme : DEFAULTS.theme,
    fontSize: FONT_SIZES.includes(merged.fontSize) ? merged.fontSize : DEFAULTS.fontSize,
    wordWrap: merged.wordWrap === true,
    minimap: merged.minimap === true,
    zoom: ZOOMS.includes(merged.zoom) ? merged.zoom : DEFAULTS.zoom,
    restore: merged.restore !== false,
    checkUpdates: merged.checkUpdates !== false,
  };
}

const systemLight = typeof window !== 'undefined' ? window.matchMedia('(prefers-color-scheme: light)') : null;

let current = clean(read<Prefs>(KEY));
const listeners = new Set<() => void>();

export const getPrefs = () => current;

export function isLightTheme(prefs: Prefs = current): boolean {
  return prefs.theme === 'light' || (prefs.theme === 'system' && Boolean(systemLight?.matches));
}

export function syncAppearance(): void {
  if (typeof document === 'undefined') return;
  const light = isLightTheme(current);
  const root = document.documentElement;
  root.dataset.theme = light ? 'light' : 'dark';
  root.style.setProperty('--code-size', `${current.fontSize}px`);
  root.style.setProperty('--code-line', `${Math.round(current.fontSize * 1.54)}px`);
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', light ? '#dfe5ea' : '#14181c');
}

syncAppearance();
systemLight?.addEventListener('change', syncAppearance);

export function setPrefs(patch: Partial<Prefs>) {
  current = clean({ ...current, ...patch });
  syncAppearance();
  try {
    localStorage.setItem(KEY, JSON.stringify(current));
  } catch {
    // A full store still keeps preferences for the current session.
  }
  for (const listener of listeners) listener();
}

export function onPrefs(listener: () => void) {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

export const usePrefs = () => useSyncExternalStore(onPrefs, getPrefs);

// ---- reading position of each project ---------------------------------------------------------------

export const VIEWS = ['entries', 'files', 'search', 'audit', 'notes'] as const;
export type View = (typeof VIEWS)[number];

export interface OpenTab {
  path: string;
  /** Files visited in passing share one tab until it is pinned. */
  pinned: boolean;
}

export interface SavedSession {
  saved: number;
  tabs: OpenTab[];
  active: Place | null;
  view: View;
  sidebar: boolean;
  inspector: boolean;
  panel: string;
  timeline: boolean;
  slice: { function: string; name: string; depth: number; expand: string[]; collapsed: string[]; step: string } | null;
}

const SESSION = 'codelens.session.';
const MAX_SESSIONS = 30;

export function loadSession(pid: string): SavedSession | null {
  const value = read<SavedSession>(SESSION + pid);
  if (!value || !Array.isArray(value.tabs)) return null;
  const rawSlice = value.slice;
  const slice =
    rawSlice &&
    typeof rawSlice === 'object' &&
    typeof rawSlice.function === 'string' &&
    typeof rawSlice.name === 'string' &&
    typeof rawSlice.depth === 'number' &&
    Array.isArray(rawSlice.expand) &&
    Array.isArray(rawSlice.collapsed)
      ? {
          function: rawSlice.function,
          name: rawSlice.name,
          depth: Math.min(20, Math.max(1, Math.trunc(rawSlice.depth))),
          expand: rawSlice.expand.filter((item): item is string => typeof item === 'string'),
          collapsed: rawSlice.collapsed.filter((item): item is string => typeof item === 'string'),
          step: typeof rawSlice.step === 'string' && /^0(\.\d+)*$/.test(rawSlice.step) ? rawSlice.step : '0',
        }
      : null;
  return {
    saved: 0,
    active: null,
    sidebar: true,
    inspector: true,
    panel: 'context',
    timeline: false,
    ...value,
    slice,
    tabs: value.tabs.filter((tab) => typeof tab?.path === 'string'),
    view: VIEWS.includes(value.view as View) ? (value.view as View) : 'entries',
  };
}

export function saveSession(pid: string, session: Omit<SavedSession, 'saved'>) {
  try {
    localStorage.setItem(SESSION + pid, JSON.stringify({ ...session, saved: Date.now() }));
  } catch {
    return; // A full store only costs the reading position.
  }
  const keys = Object.keys(localStorage).filter((key) => key.startsWith(SESSION));
  if (keys.length <= MAX_SESSIONS) return;
  const age = (key: string) => read<SavedSession>(key)?.saved ?? 0;
  for (const key of keys.sort((a, b) => age(a) - age(b)).slice(0, keys.length - MAX_SESSIONS)) {
    localStorage.removeItem(key);
  }
}

export const forgetSession = (pid: string) => localStorage.removeItem(SESSION + pid);
