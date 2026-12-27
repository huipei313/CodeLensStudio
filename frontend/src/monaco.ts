// The language pack has to run before any other Monaco module reads its messages.
import 'monaco-editor/nls/lang/zh-cn.js';
import * as monaco from 'monaco-editor/editor/editor.api.js';
import EditorWorker from 'monaco-editor/editor/editor.worker.js?worker';
import 'monaco-editor/features/bracketMatching/register.js';
import 'monaco-editor/features/clipboard/register.js';
import 'monaco-editor/features/codeEditor/register.js';
import 'monaco-editor/features/codicon/register.js';
import 'monaco-editor/features/contextmenu/register.js';
import 'monaco-editor/features/find/register.js';
import 'monaco-editor/features/folding/register.js';
import 'monaco-editor/features/gotoLine/register.js';
import 'monaco-editor/features/hover/register.js';
import 'monaco-editor/features/wordHighlighter/register.js';
import 'monaco-editor/languages/definitions/cpp/register.js';
import 'monaco-editor/languages/definitions/python/register.js';
import { getPrefs, onPrefs } from './prefs';

self.MonacoEnvironment = { getWorker: () => new EditorWorker() };

export const FONT_FAMILY = "'Cascadia Code', 'JetBrains Mono', Consolas, 'Microsoft YaHei UI', monospace";
export const lineHeight = (fontSize: number) => Math.round(fontSize * 1.54);

const DARK = 'codelens-dark';
const LIGHT = 'codelens-light';

monaco.editor.defineTheme(DARK, {
  base: 'vs-dark',
  inherit: true,
  rules: [
    { token: '', foreground: 'cfd6da' },
    { token: 'comment', foreground: '7d8b94' },
    { token: 'keyword', foreground: '8fb8d8' },
    { token: 'keyword.directive', foreground: 'a895c4' },
    { token: 'string', foreground: 'a9bf8b' },
    { token: 'number', foreground: 'd0a683' },
    { token: 'delimiter', foreground: '9aa6ad' },
    { token: 'identifier', foreground: 'cfd6da' },
  ],
  colors: {
    'editor.background': '#121517',
    'editor.foreground': '#cfd6da',
    'editorLineNumber.foreground': '#56626b',
    'editorLineNumber.activeForeground': '#9aa6ad',
    'editor.lineHighlightBackground': '#1a1f22',
    'editor.lineHighlightBorder': '#00000000',
    'editor.selectionBackground': '#2c4a5e',
    'editorGutter.background': '#121517',
    'editorOverviewRuler.border': '#00000000',
    'scrollbarSlider.background': '#3a444b80',
    'scrollbarSlider.hoverBackground': '#4a565e99',
    'editorWidget.background': '#1b2023',
    'editorWidget.border': '#2d3539',
    'menu.background': '#1f2529',
    'menu.foreground': '#d3dade',
    'menu.selectionBackground': '#2b5876',
    'menu.selectionForeground': '#f0f6fa',
    'menu.separatorBackground': '#38424a',
  },
});

monaco.editor.defineTheme(LIGHT, {
  base: 'vs',
  inherit: true,
  rules: [
    { token: '', foreground: '1d262b' },
    { token: 'comment', foreground: '66737b' },
    { token: 'keyword', foreground: '1b5f94' },
    { token: 'keyword.directive', foreground: '6d4a9c' },
    { token: 'string', foreground: '4a6a1e' },
    { token: 'number', foreground: '9a4e12' },
    { token: 'delimiter', foreground: '4d5b63' },
    { token: 'identifier', foreground: '1d262b' },
  ],
  colors: {
    'editor.background': '#fcfdfd',
    'editor.foreground': '#1d262b',
    'editorLineNumber.foreground': '#7b878e',
    'editorLineNumber.activeForeground': '#36434b',
    'editor.lineHighlightBackground': '#eff3f5',
    'editor.lineHighlightBorder': '#00000000',
    'editor.selectionBackground': '#bcd8ea',
    'editorGutter.background': '#fcfdfd',
    'editorBracketHighlight.foreground2': '#2b7540',
    'editorOverviewRuler.border': '#00000000',
    'scrollbarSlider.background': '#a7b2b880',
    'scrollbarSlider.hoverBackground': '#8d9aa199',
    'editorWidget.background': '#f2f4f5',
    'editorWidget.border': '#b9c3c8',
    'menu.background': '#f2f4f5',
    'menu.foreground': '#1d262b',
    'menu.selectionBackground': '#23658f',
    'menu.selectionForeground': '#ffffff',
    'menu.separatorBackground': '#d3d9dc',
  },
});

// ---- appearance ---------------------------------------------------------------------------------

const systemLight = window.matchMedia('(prefers-color-scheme: light)');

function applyAppearance() {
  const { theme, fontSize } = getPrefs();
  const light = theme === 'light' || (theme === 'system' && systemLight.matches);
  const root = document.documentElement;
  root.dataset.theme = light ? 'light' : 'dark';
  root.style.setProperty('--code-size', `${fontSize}px`);
  root.style.setProperty('--code-line', `${lineHeight(fontSize)}px`);
  // The title bar of an application window takes this colour.
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', light ? '#f2f4f5' : '#171b1e');
  monaco.editor.setTheme(light ? LIGHT : DARK);
}

applyAppearance();
onPrefs(applyAppearance);
systemLight.addEventListener('change', applyAppearance);

export function editorLanguage(language: string): string {
  if (language === 'c' || language === 'cpp') return 'cpp';
  return language === 'python' ? 'python' : 'plaintext';
}

/** Highlighted HTML for each line. Monaco escapes the source text. */
export async function colorizeLines(text: string, language: string): Promise<string[]> {
  const html = await monaco.editor.colorize(text, editorLanguage(language), { tabSize: 4 });
  const lines = html.split('<br/>');
  if (lines.at(-1) === '') lines.pop();
  return lines;
}

export { monaco };
