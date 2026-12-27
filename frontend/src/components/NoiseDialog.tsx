import { useState } from 'react';
import type { CustomRule, NoiseSettings, Overview } from '../types';
import { Dialog } from './Dialog';
import { Icon } from './Icon';

interface Props {
  noise: Overview['noise'];
  counts: Record<string, number>;
  onSave: (settings: NoiseSettings) => Promise<void>;
  onClose: () => void;
}

export function NoiseDialog({ noise, counts, onSave, onClose }: Props) {
  const [settings, setSettings] = useState<NoiseSettings>(noise.settings);
  const [draft, setDraft] = useState<CustomRule>({ category: 'vendor', target: 'path', pattern: '' });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const categories = Object.entries(noise.categories);

  const flip = (key: 'hidden_categories' | 'disabled_rules', value: string) => {
    const list = settings[key];
    const next = list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
    setSettings({ ...settings, [key]: next });
  };
  const addRule = () => {
    setSettings({ ...settings, custom_rules: [...settings.custom_rules, { ...draft, pattern: draft.pattern.trim() }] });
    setDraft({ ...draft, pattern: '' });
  };
  const save = async () => {
    setBusy(true);
    try {
      await onSave(settings);
      onClose();
    } catch (reason) {
      setError((reason as Error).message);
      setBusy(false);
    }
  };

  return (
    <Dialog title="降噪规则" onClose={onClose}>
      <div className="dialog-scroll">
        <h3>隐藏这些类别</h3>
        <div className="checks">
          {categories.map(([id, label]) => (
            <label key={id}>
              <input
                type="checkbox"
                checked={settings.hidden_categories.includes(id)}
                onChange={() => flip('hidden_categories', id)}
              />
              {label}
              {counts[id] ? <span className="muted">{counts[id]} 个文件</span> : null}
            </label>
          ))}
        </div>

        <h3>自定义规则</h3>
        {settings.custom_rules.map((rule, index) => (
          <div className="row static" key={`${index}-${rule.target}-${rule.pattern}`}>
            <span className="tag">{noise.categories[rule.category]}</span>
            <span className="mono clip grow">{rule.pattern}</span>
            <span className="sub">{rule.target === 'path' ? '路径' : '函数名'}</span>
            <button
              type="button"
              className="icon-button"
              title="删除规则"
              onClick={() =>
                setSettings({ ...settings, custom_rules: settings.custom_rules.filter((_, i) => i !== index) })
              }
            >
              <Icon name="trash" size={14} />
            </button>
          </div>
        ))}
        <div className="rule-form">
          <select
            value={draft.category}
            aria-label="类别"
            onChange={(event) => setDraft({ ...draft, category: event.target.value })}
          >
            {categories.map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
          <select
            value={draft.target}
            aria-label="匹配对象"
            onChange={(event) => setDraft({ ...draft, target: event.target.value as CustomRule['target'] })}
          >
            <option value="path">文件路径</option>
            <option value="function">函数名（正则）</option>
          </select>
          <input
            value={draft.pattern}
            spellCheck={false}
            aria-label="匹配表达式"
            placeholder={draft.target === 'path' ? '**/legacy/**' : '^Debug_'}
            onChange={(event) => setDraft({ ...draft, pattern: event.target.value })}
          />
          <button type="button" className="button" disabled={!draft.pattern.trim()} onClick={addRule}>
            添加
          </button>
        </div>

        <details>
          <summary>内置规则（{noise.rules.length}）</summary>
          {noise.rules.map((rule) => (
            <label className="rule" key={rule.id}>
              <input
                type="checkbox"
                checked={!settings.disabled_rules.includes(rule.id)}
                onChange={() => flip('disabled_rules', rule.id)}
              />
              <span className="mono clip grow" title={rule.pattern}>
                {rule.description || rule.pattern}
              </span>
              <span className="sub">{noise.categories[rule.category]}</span>
            </label>
          ))}
        </details>
      </div>
      {error && <p className="error-text">{error}</p>}
      <footer className="dialog-foot">
        <span className="grow" />
        <button type="button" className="button" onClick={onClose}>
          取消
        </button>
        <button type="button" className="button primary" disabled={busy} onClick={() => void save()}>
          保存规则
        </button>
      </footer>
    </Dialog>
  );
}
