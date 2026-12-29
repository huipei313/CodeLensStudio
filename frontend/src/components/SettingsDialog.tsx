import { useEffect, useState } from 'react';
import { api } from '../api';
import { allCommands, keyLabel } from '../commands';
import { formatBytes } from '../labels';
import { FONT_SIZES, setPrefs, usePrefs, ZOOMS, type Prefs } from '../prefs';
import type { StorageItem, SystemInfo, UpdateStatus } from '../types';
import { AiSettings, type Provider } from './AiSettings';
import { Dialog } from './Dialog';
import { confirmAction, toast } from './Overlays';

const SECTIONS = { appearance: '外观', startup: '启动', ai: 'AI 模型', storage: '本地数据', keys: '快捷键', about: '关于与更新' };
export type SettingsSection = keyof typeof SECTIONS;

interface Props {
  section: SettingsSection;
  system: SystemInfo | null;
  provider?: Provider;
  update: UpdateStatus | null;
  onUpdate: (status: UpdateStatus) => void;
  onInstalling: () => void;
  onProvider: (provider: Provider) => void;
  onClose: () => void;
}

export function SettingsDialog({
  section, system, provider, update, onUpdate, onInstalling, onProvider, onClose,
}: Props) {
  const [current, setCurrent] = useState(section);
  return (
    <Dialog title="设置" onClose={onClose} wide>
      <div className="settings">
        <nav className="settings-nav" aria-label="设置分类">
          {(Object.keys(SECTIONS) as SettingsSection[]).map((id) => (
            <button type="button" key={id} aria-current={current === id ? 'page' : undefined} onClick={() => setCurrent(id)}>
              {SECTIONS[id]}
            </button>
          ))}
        </nav>
        <div className="settings-page">
          {current === 'appearance' && <Appearance native={system?.native ?? false} />}
          {current === 'startup' && <Startup native={system?.native ?? false} />}
          {current === 'ai' &&
            (provider?.editable ? (
              <AiSettings key={JSON.stringify(provider)} current={provider} onSave={onProvider} />
            ) : (
              <p className="muted">请在服务所在电脑上，用本机地址打开 CodeLens Studio 后修改 AI 设置。</p>
            ))}
          {current === 'storage' && <Storage system={system} />}
          {current === 'keys' && <Keys native={system?.native ?? false} />}
          {current === 'about' && (
            <About system={system} update={update} onUpdate={onUpdate} onInstalling={onInstalling} />
          )}
        </div>
      </div>
    </Dialog>
  );
}

const THEMES: Record<Prefs['theme'], string> = { dark: '深色', light: '浅色', system: '跟随系统' };

function Toggle({
  label, hint, name,
}: {
  label: string;
  hint: string;
  name: 'wordWrap' | 'minimap' | 'restore' | 'checkUpdates';
}) {
  const prefs = usePrefs();
  return (
    <label className="setting">
      <span className="grow">
        {label}
        <span className="sub">{hint}</span>
      </span>
      <input type="checkbox" checked={prefs[name]} onChange={(event) => setPrefs({ [name]: event.target.checked })} />
    </label>
  );
}

function Appearance({ native }: { native: boolean }) {
  const { theme, fontSize, zoom } = usePrefs();
  return (
    <>
      <div className="setting">
        <span className="grow" id="theme-label">主题</span>
        <div className="segmented" role="group" aria-labelledby="theme-label">
          {(Object.keys(THEMES) as Prefs['theme'][]).map((id) => (
            <button type="button" key={id} aria-pressed={theme === id} onClick={() => setPrefs({ theme: id })}>
              {THEMES[id]}
            </button>
          ))}
        </div>
      </div>
      <label className="setting">
        <span className="grow">代码字号</span>
        <select value={fontSize} onChange={(event) => setPrefs({ fontSize: Number(event.target.value) })}>
          {FONT_SIZES.map((size) => <option key={size} value={size}>{size} px</option>)}
        </select>
      </label>
      {native ? (
        <label className="setting">
          <span className="grow">界面大小</span>
          <select value={zoom} onChange={(event) => setPrefs({ zoom: Number(event.target.value) })}>
            {ZOOMS.map((value) => <option key={value} value={value}>{Math.round(value * 100)}%</option>)}
          </select>
        </label>
      ) : (
        <div className="setting">
          <span className="grow">
            界面大小
            <span className="sub">浏览器标签页模式下请使用浏览器缩放（Ctrl++ / Ctrl+- / Ctrl+0）</span>
          </span>
        </div>
      )}
      <Toggle name="wordWrap" label="自动换行" hint="长行折到编辑器宽度以内" />
      <Toggle name="minimap" label="显示缩略图" hint="在代码右侧显示整个文件的轮廓" />
    </>
  );
}

function Startup({ native }: { native: boolean }) {
  return (
    <>
      <Toggle name="restore" label="启动时打开上次的项目" hint="关闭后，启动时停在开始页" />
      <Toggle name="checkUpdates" label="启动时自动检查更新" hint="在后台静默检查 GitHub Releases 新版本，不自动下载或安装" />
      <p className="muted">
        每个项目都会记住打开的标签、光标位置、切片步骤和面板，下次打开时恢复。{native ? '这些设置保存在本机数据目录' : '这些设置保存在当前窗口的浏览器数据里'}，不写入工程目录。
      </p>
    </>
  );
}

function Storage({ system }: { system: SystemInfo | null }) {
  const [items, setItems] = useState<StorageItem[] | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const local = system?.local ?? false;
  const load = () => {
    setError('');
    return api.storage().then(setItems, (reason: Error) => setError(reason.message));
  };
  useEffect(() => {
    if (local) void load();
  }, [local]);
  if (!local) {
    return <p className="muted">请在服务所在电脑上查看和清理本地数据。</p>;
  }
  const clear = async () => {
    const yes = await confirmAction({
      title: '清理汇编结果缓存',
      message: '将删除本机缓存的汇编编译结果，下次编译时会重新生成。不会影响工程文件或笔记。',
      action: '清理缓存',
      danger: true,
    });
    if (!yes) return;
    setBusy(true);
    setError('');
    try {
      const { removed } = await api.clearAssembly();
      toast(removed > 0 ? `已清理 ${removed} 个汇编结果` : '没有需要清理的汇编结果');
      await load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      {system?.home && (
        <div className="setting">
          <span className="grow wrap">
            数据目录
            <span className="sub mono selectable">{system.home}</span>
          </span>
          {system.can_reveal && (
            <button type="button" className="button" onClick={() => api.revealHome().catch((e: Error) => setError(e.message))}>
              打开
            </button>
          )}
        </div>
      )}
      {error && <p className="error-text">{error}</p>}
      {!items && !error && <p className="muted">正在统计…</p>}
      {items?.map((item) => (
        <div className="setting" key={item.id}>
          <span className="grow">{item.label}</span>
          <span className="sub">{item.bytes > 0 ? formatBytes(item.bytes) : '空'}</span>
          {item.clearable && (
            <button type="button" className="button" disabled={busy || item.files === 0} onClick={() => void clear()}>
              清理
            </button>
          )}
        </div>
      ))}
      <p className="muted">清理汇编缓存后，再次编译会重新生成。克隆的仓库在从列表移除项目时删除。</p>
    </>
  );
}

const EXTRA: [string, string][] = [
  ['跳转到定义', 'Ctrl+点击'],
  ['添加笔记（在笔记输入框中）', 'Ctrl+Enter'],
  ['编辑区右键菜单', 'Shift+F10'],
];

function Keys({ native }: { native: boolean }) {
  const [commands] = useState(() => allCommands().filter((command) => command.keys?.length));
  return (
    <>
      {!native && (
        <p className="muted">
          在浏览器标签页中使用时，<kbd>Ctrl+W</kbd> 和 <kbd>Ctrl+Tab</kbd> 由浏览器占用，请改用 <kbd>Alt+W</kbd> 和 <kbd>Alt+PageDown</kbd>。
        </p>
      )}
      <table className="keys">
        <tbody>
          {commands.map((command) => (
            <tr key={command.id}>
              <td>{command.title}</td>
              <td>{command.keys!.map((keys) => <kbd key={keys}>{keyLabel(keys)}</kbd>)}</td>
            </tr>
          ))}
          {EXTRA.map(([title, keys]) => (
            <tr key={title}><td>{title}</td><td><kbd>{keys}</kbd></td></tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

const MODE_LABEL: Record<UpdateStatus['install_mode'], string> = {
  installed: '已安装桌面版',
  portable: '便携版',
  source: '源码运行',
};

function About({
  system, update, onUpdate, onInstalling,
}: {
  system: SystemInfo | null;
  update: UpdateStatus | null;
  onUpdate: (status: UpdateStatus) => void;
  onInstalling: () => void;
}) {
  const [checking, setChecking] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState('');
  const local = system?.local ?? false;
  const job = update?.job;
  const running = job?.state === 'downloading' || job?.state === 'verifying' || job?.state === 'installing';

  useEffect(() => {
    if (!local) return;
    let active = true;
    api.updateStatus().then(
      (status) => {
        if (active) onUpdate(status);
      },
      () => undefined,
    );
    return () => {
      active = false;
    };
  }, [local, onUpdate]);

  useEffect(() => {
    if (!local || !running) return;
    let active = true;
    const timer = setInterval(() => {
      api.updateStatus().then(
        (status) => {
          if (active) onUpdate(status);
        },
        () => undefined,
      );
    }, 300);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [local, running, onUpdate]);

  useEffect(() => {
    if (job?.state !== 'installing') return;
    const timer = setTimeout(onInstalling, 600);
    return () => clearTimeout(timer);
  }, [job?.state, onInstalling]);

  const check = async () => {
    setChecking(true);
    setError('');
    try {
      const next = await api.checkUpdate(true);
      onUpdate(next);
      if (next.has_update) toast(`发现新版本 ${next.latest_version}`);
      else if (next.message) toast(next.message);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setChecking(false);
    }
  };

  const apply = async (action: 'overwrite' | 'download') => {
    if (action === 'overwrite') {
      const yes = await confirmAction({
        title: '下载并覆盖更新',
        message: '将下载并校验 SHA-256，完成后自动关闭当前窗口并覆盖安装（完成后自动重启）。你的工程列表、阅读位置、笔记、手册和设置都会保留。',
        action: '开始更新',
      });
      if (!yes) return;
    }
    setStarting(true);
    setError('');
    try {
      const next = await api.applyUpdate(action);
      onUpdate(next);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setStarting(false);
    }
  };

  const percent =
    job && job.total_bytes > 0 ? Math.min(100, Math.round((job.done_bytes / job.total_bytes) * 100)) : 0;
  const size = update
    ? update.install_mode === 'portable'
      ? update.portable_size || update.setup_size
      : update.setup_size
    : 0;

  return (
    <div className="about-wrap">
      <div className="about">
        <img src="/icon.svg" alt="" width={48} height={48} />
        <div className="grow">
          <h3>CodeLens Studio {update?.current_version || system?.version}</h3>
          <p className="sub mono selectable">
            {update ? MODE_LABEL[update.install_mode] : ''}
            {update?.current_commit ? ` · ${update.current_commit.slice(0, 7)}` : ''}
          </p>
          <p className="muted">
            沿真实调用顺序阅读 C、C++ 和 Python 工程，对照寄存器、汇编、内存与手册。被打开的工程只读，不会写入任何文件。
          </p>
          <p className="muted">
            本地分析不联网。启动检查更新会查询 GitHub Releases（可在“启动”中关闭）；其余联网操作仅在导入 GitHub、下载 SVD、确认使用 Godbolt 或请求远端模型时触发。
          </p>
        </div>
      </div>

      {local && (
        <section className="update-section">
          <div className="setting">
            <span className="grow">
              <strong>软件更新</strong>
              <span className="sub">
                {update?.has_update
                  ? `发现新版本 ${update.latest_version}${update.reason === 'build' && update.latest_commit ? `（${update.latest_commit.slice(0, 7)}）` : ''}`
                  : update?.message || '从 GitHub Releases 检查更新，由你手动确认后下载与覆盖。'}
              </span>
            </span>
            <button type="button" className="button" disabled={checking || running || starting} onClick={() => void check()}>
              {checking ? '正在检查…' : '检查更新'}
            </button>
          </div>

          {error && <p className="error-text">{error}</p>}
          {job?.state === 'error' && job.error && <p className="error-text">{job.error}</p>}

          {update?.has_update && (
            <div className="update-card">
              <div className="update-card-head">
                <strong>
                  版本 {update.latest_version}
                  {update.latest_commit ? <span className="tag commit">{update.latest_commit.slice(0, 7)}</span> : null}
                </strong>
                <span className="sub">
                  {update.published_at ? update.published_at.slice(0, 10) : ''}
                  {size > 0 ? ` · ${formatBytes(size)}` : ''}
                </span>
              </div>
              <pre className="update-notes selectable">{update.notes || '包含最新功能与修复。'}</pre>

              {running && job && (
                <div className="update-progress">
                  <div className="progress-track">
                    <div
                      className={`progress-fill${job.total_bytes > 0 && job.state === 'downloading' ? '' : ' indeterminate'}`}
                      style={job.total_bytes > 0 && job.state === 'downloading' ? { width: `${percent}%` } : undefined}
                    />
                  </div>
                  <p className="sub" role="status">
                    {job.state === 'downloading' && `正在下载… ${formatBytes(job.done_bytes)}${job.total_bytes > 0 ? ` / ${formatBytes(job.total_bytes)}` : ''}`}
                    {job.state === 'verifying' && '正在校验 SHA-256…'}
                    {job.state === 'installing' && '正在关闭当前窗口并覆盖安装，完成后将自动重启…'}
                  </p>
                </div>
              )}

              {job?.state === 'downloaded' && (
                <p className="sub" role="status">
                  更新包已校验并下载完成，已在资源管理器中定位。
                </p>
              )}

              {!running && (
                <div className="update-actions">
                  {update.can_overwrite ? (
                    <>
                      <button type="button" className="button primary" disabled={starting} onClick={() => void apply('overwrite')}>
                        下载并覆盖更新
                      </button>
                      <button type="button" className="button" disabled={starting} onClick={() => void apply('download')}>
                        仅下载更新包
                      </button>
                    </>
                  ) : (
                    <>
                      <button type="button" className="button primary" disabled={starting} onClick={() => void apply('download')}>
                        下载最新安装包
                      </button>
                      <span className="sub">源码运行模式也可直接执行 git pull 更新。</span>
                    </>
                  )}
                </div>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
