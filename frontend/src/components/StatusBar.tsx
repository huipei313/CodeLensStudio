import { memo, type ReactNode } from 'react';

export type Connection = 'online' | 'lost' | 'stopped';

export const StatusBar = memo(function StatusBar({ connection, children }: { connection: Connection; children?: ReactNode }) {
  return (
    <footer className="statusbar" aria-label="状态栏">
      <span className={`status-connection ${connection}`} role="status">
        <span className="dot" />
        {connection === 'online' ? '服务正常' : '连接中断，正在重试'}
      </span>
      {children}
    </footer>
  );
});
