import { createRoot } from 'react-dom/client';
import { App } from './App';
import { ErrorBoundary } from './components/ErrorBoundary';
import { Session } from './components/Session';
import './styles.css';
import './learning.css';
import './shell.css';

// Dropping a file anywhere but on a file field would replace the application with that file.
for (const type of ['dragover', 'drop'] as const) {
  window.addEventListener(type, (event) => {
    if (!(event.target instanceof HTMLInputElement && event.target.type === 'file')) event.preventDefault();
  });
}

// Suppress browser ghost dragging of icons and links.
window.addEventListener('dragstart', (event) => {
  if (event.target instanceof HTMLImageElement || event.target instanceof HTMLAnchorElement) event.preventDefault();
});

// Keep the native browser context menu limited to text fields, code editors, and selected selectable prose.
window.addEventListener('contextmenu', (event) => {
  if (event.defaultPrevented) return;
  const target = event.target instanceof Element ? event.target : null;
  if (!target) {
    event.preventDefault();
    return;
  }
  if (target.closest('input, textarea, [contenteditable="true"], .monaco-editor')) return;
  const hasSelection = Boolean(window.getSelection()?.toString().trim());
  if (hasSelection && target.closest('.selectable')) return;
  event.preventDefault();
});

createRoot(document.getElementById('root')!).render(
  <ErrorBoundary label="应用">
    <Session>{(logout) => <App onLogout={logout} />}</Session>
  </ErrorBoundary>,
);
