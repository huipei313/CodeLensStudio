import { createRoot } from 'react-dom/client';
import { App } from './App';
import { Session } from './components/Session';
import './styles.css';
import './learning.css';

createRoot(document.getElementById('root')!).render(<Session>{(logout) => <App onLogout={logout} />}</Session>);
