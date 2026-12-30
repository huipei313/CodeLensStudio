import { type FormEvent, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import type { Job, Listing } from '../types';
import { Dialog } from './Dialog';
import { Icon } from './Icon';

interface Props {
  mode: 'local' | 'github';
  canPick: boolean;
  onClose: () => void;
  onStarted: (job: Job) => void;
}

export function ImportDialog({ mode, canPick, onClose, onStarted }: Props) {
  return (
    <Dialog title={mode === 'local' ? '打开本地目录' : '导入 GitHub 仓库'} onClose={onClose}>
      {mode === 'local' ? <LocalForm canPick={canPick} onStarted={onStarted} /> : <GithubForm onStarted={onStarted} />}
    </Dialog>
  );
}

function useSubmit(onStarted: (job: Job) => void) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const submit = async (start: () => Promise<Job>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError('');
    try {
      onStarted(await start());
    } catch (reason) {
      setError((reason as Error).message);
      busyRef.current = false;
      setBusy(false);
    }
  };
  return { error, busy, submit, clearError: () => setError('') };
}

function LocalForm({ canPick, onStarted }: { canPick: boolean; onStarted: (job: Job) => void }) {
  const [picking, setPicking] = useState(false);
  const [path, setPath] = useState('');
  const [listing, setListing] = useState<Listing | null>(null);
  const [listError, setListError] = useState('');
  const { error, busy, submit, clearError } = useSubmit(onStarted);
  const browseTicket = useRef(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      browseTicket.current += 1;
    };
  }, []);

  const browse = async (target: string) => {
    const ticket = ++browseTicket.current;
    clearError();
    try {
      const result = await api.browse(target);
      if (!mounted.current || ticket !== browseTicket.current) return;
      setListing(result);
      setListError('');
      if (result.path) setPath(result.path);
    } catch (reason) {
      if (!mounted.current || ticket !== browseTicket.current) return;
      setListError((reason as Error).message);
    }
  };
  useEffect(() => {
    void browse('');
  }, []);
  const pick = async () => {
    setPicking(true);
    try {
      const { path: chosen } = await api.pickDirectory();
      if (chosen) await browse(chosen);
    } catch (reason) {
      setListError((reason as Error).message);
    } finally {
      setPicking(false);
    }
  };

  return (
    <form
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        void submit(() => api.importLocal(path));
      }}
    >
      <div className="path-row">
        <label className="field grow">
          <span>目录路径</span>
          <input
            value={path}
            maxLength={4000}
            autoFocus
            spellCheck={false}
            placeholder="例如 D:\projects\firmware"
            onChange={(event) => {
              browseTicket.current += 1;
              clearError();
              setListError('');
              setPath(event.target.value);
            }}
          />
        </label>
        {canPick && (
          <button type="button" className="button" disabled={picking} onClick={() => void pick()}>
            {picking ? '请在系统窗口中选择' : '系统窗口…'}
          </button>
        )}
      </div>
      <div className="browser">
        {listing?.parent != null && (
          <button type="button" className="row" onClick={() => void browse(listing.parent!)}>
            <Icon name="up" size={14} />
            <span className="grow">上一级</span>
          </button>
        )}
        {listing?.dirs.map((dir) => (
          <button type="button" className="row" key={dir.path} onClick={() => void browse(dir.path)}>
            <Icon name="folder" size={14} />
            <span className="clip grow">{dir.name}</span>
          </button>
        ))}
        {listing?.dirs.length === 0 && <p className="empty">没有子目录。</p>}
      </div>
      {(error || listError) && <p role="alert" className="error-text">{error || listError}</p>}
      <footer className="dialog-foot">
        <span className="muted grow">只读扫描，不会改动目录中的任何文件。</span>
        <button type="submit" className="button primary" disabled={busy || picking || !path.trim()}>
          打开这个目录
        </button>
      </footer>
    </form>
  );
}

function GithubForm({ onStarted }: { onStarted: (job: Job) => void }) {
  const [url, setUrl] = useState('');
  const { error, busy, submit, clearError } = useSubmit(onStarted);
  return (
    <form
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        void submit(() => api.importGithub(url));
      }}
    >
      <label className="field">
        <span>公开仓库地址</span>
        <input
          value={url}
          maxLength={500}
          autoFocus
          spellCheck={false}
          placeholder="https://github.com/owner/repo"
          onChange={(event) => {
            clearError();
            setUrl(event.target.value);
          }}
        />
      </label>
      {error && <p role="alert" className="error-text">{error}</p>}
      <footer className="dialog-foot">
        <span className="muted grow">浅克隆到本机缓存，也可以粘贴带 /tree/分支名 的地址。</span>
        <button type="submit" className="button primary" disabled={busy || !url.trim()}>
          克隆并分析
        </button>
      </footer>
    </form>
  );
}
