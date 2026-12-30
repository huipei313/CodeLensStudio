import { useEffect, useRef, useState, type ReactNode } from 'react';
import { request, send } from '../api';

type Status = { required: boolean; authenticated: boolean };

export function Session({ children }: { children: (logout?: () => void) => ReactNode }) {
  const [status, setStatus] = useState<Status>();
  const [error, setError] = useState('');
  const [waiting, setWaiting] = useState(false);
  const [showToken, setShowToken] = useState(false);
  const tokenInput = useRef<HTMLInputElement>(null);
  const update = async (task: Promise<Status>) => {
    setError('');
    setWaiting(true);
    try {
      setStatus(await task);
    } catch (reason) {
      setError((reason as Error).message);
      requestAnimationFrame(() => {
        tokenInput.current?.focus();
        tokenInput.current?.select();
      });
    } finally {
      setWaiting(false);
    }
  };
  useEffect(() => {
    void update(request('/api/session'));
    const expire = () => setStatus({ required: true, authenticated: false });
    window.addEventListener('session-expired', expire);
    return () => window.removeEventListener('session-expired', expire);
  }, []);
  useEffect(() => {
    if (!status?.authenticated) document.title = 'CodeLens Studio';
  }, [status?.authenticated]);
  if (status?.authenticated) {
    return <>{error && <div role="alert" className="banner">{error}</div>}
      {children(status.required ? () => {
        setShowToken(false);
        void update(send('DELETE', '/api/session'));
      } : undefined)}
    </>;
  }
  return <main className="access">
    <form className="access-card" noValidate onSubmit={(event) => {
      event.preventDefault();
      const value = tokenInput.current?.value ?? '';
      if (!value.trim()) {
        setError('请输入启动服务时设置的访问令牌。');
        tokenInput.current?.focus();
        return;
      }
      void update(send('POST', '/api/session', { token: value }));
    }}>
      <h1><img src="/icon.svg" alt="" width={24} height={24} />CodeLens Studio</h1>
      {status && <>
        <label htmlFor="token">输入启动服务时设置的访问令牌</label>
        <div className="token-field">
          <input
            ref={tokenInput}
            type={showToken ? 'text' : 'password'}
            id="token"
            name="token"
            autoFocus
            required
            autoComplete="off"
            spellCheck={false}
            maxLength={512}
            onChange={() => error && setError('')}
          />
          <button
            type="button"
            className="button"
            aria-pressed={showToken}
            onClick={() => setShowToken((prev) => !prev)}
          >
            {showToken ? '隐藏' : '显示'}
          </button>
        </div>
        <p className="muted">仅在受信任的网络或 Tailscale 内登录。请勿填写模型密钥。</p>
        <button type="submit" className="button primary" disabled={waiting}>进入工作区</button>
      </>}
      {error && <p className="error-text" role="alert">{error}</p>}
      {!status && (error ? <button className="button" type="button" onClick={() => void update(request('/api/session'))}>重新连接</button>
        : <p className="muted">正在连接本机服务…</p>)}
    </form>
  </main>;
}
