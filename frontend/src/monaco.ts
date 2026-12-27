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

self.MonacoEnvironment = { getWorker: () => new EditorWorker() };

export const THEME = 'codelens';
export const LINE_HEIGHT = 20;
export const FONT_SIZE = 13;
export const FONT_FAMILY = "'Cascadia Code', 'JetBrains Mono', Consolas, 'Microsoft YaHei UI', monospace";

monaco.editor.defineTheme(THEME, {
  base: 'vs-dark',
  inherit: true,
  rules: [
    { token: '', foreground: 'cfd6da' },
    { token: 'comment', foreground: '6d7b84' },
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
    'editorLineNumber.foreground': '#475159',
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
  },
});
monaco.editor.setTheme(THEME);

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
