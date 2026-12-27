import { useEffect, useState } from 'react';
import { api } from '../api';
import { allCommands, keyLabel } from '../commands';
import { formatBytes } from '../labels';
import { FONT_SIZES, setPrefs, usePrefs, ZOOMS, type Prefs } from '../prefs';
import type { StorageItem, SystemInfo } from '../types';
import { AiSettings, type Provider } from './AiSettings';
import { Dialog } from './Dialog';
import { toast } from './Overlays';

const SECTIONS = { appearance: '外观', startup: '启动', ai: 'AI 模型', storage: '本地数据', keys: '快捷键', about: '关于' };
export type SettingsSection = keyof typeof SECTIONS;

interface Props {
  section: SettingsSection;
  system: SystemInfo | null;
  provider?: Provider;
  onProvider: (provider: Provider) => void;
  onClose: () => void;
}

export function SettingsDialog({ section, system, provider, onProvider, onClose }: Props) {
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
          {current === 'about' && <About system={system} />}
        </div>
      </div>
    </Dialog>
  );
}

const THEMES: Record<Prefs['theme'], string> = { dark: '深色', light: '浅色', system: '跟随系统' };

function Toggle({ label, hint, name }: { label: string; hint: string; name: 'wordWrap' | 'minimap' | 'restore' }) {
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
      {native && (
        <label className="setting">
          <span className="grow">界面大小</span>
          <select value={zoom} onChange={(event) => setPrefs({ zoom: Number(event.target.value) })}>
            {ZOOMS.map((value) => <option key={value} value={value}>{Math.round(value * 100)}%</option>)}
          </select>
        </label>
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

function About({ system }: { system: SystemInfo | null }) {
  return (
    <div className="about">
      <img src="/icon.svg" alt="" width={48} height={48} />
      <div>
        <h3>CodeLens Studio {system?.version}</h3>
        <p className="muted">
          沿真实调用顺序阅读 C、C++ 和 Python 工程，对照寄存器、汇编、内存与手册。被打开的工程只读，不会写入任何文件。
        </p>
        <p className="muted">
          本地分析不联网。只有导入 GitHub、下载 SVD、确认使用 Godbolt 或主动请求远端模型时才会连接对应服务。
        </p>
      </div>
    </div>
  );
}
