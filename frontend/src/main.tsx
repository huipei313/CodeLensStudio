import { createRoot } from 'react-dom/client';
import { App } from './App';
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

createRoot(document.getElementById('root')!).render(<Session>{(logout) => <App onLogout={logout} />}</Session>);
