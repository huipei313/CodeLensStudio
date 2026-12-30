import { useState } from 'react';
import { send } from '../api';
import { confirmAction, toast } from './Overlays';

export type Provider = {
  base_url: string;
  model: string;
  format: 'json_schema' | 'json_object' | 'prompt';
  local: boolean;
  has_key: boolean;
  ready: boolean;
  editable: boolean;
  error?: string;
};

interface Props {
  current: Provider;
  onSave: (settings: Provider) => void;
}

const PRESETS: { label: string; base_url: string; model: string; local: boolean; format: Provider['format'] }[] = [
  { label: 'OpenAI', base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini', local: false, format: 'json_schema' },
  { label: 'Gemini', base_url: 'https://generativelanguage.googleapis.com/v1beta/openai/', model: 'gemini-2.5-flash', local: false, format: 'json_schema' },
  { label: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', local: false, format: 'json_object' },
  { label: '本地 Ollama', base_url: 'http://127.0.0.1:11434/v1', model: 'qwen2.5-coder:7b', local: true, format: 'json_schema' },
];

export function AiSettings({ current, onSave }: Props) {
  const [url, setUrl] = useState(current.base_url);
  const [model, setModel] = useState(current.model);
  const [format, setFormat] = useState(current.format);
  const [local, setLocal] = useState(current.local);
  const [clear, setClear] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(current.error ?? '');
  const keep = current.has_key && url.trim() === current.base_url && !local;
  const apply = async (task: Promise<Provider>) => {
    setError('');
    setPending(true);
    try {
      onSave(await task);
      toast('AI 设置已保存');
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  };
  return (
    <form className="provider" autoComplete="off" noValidate onSubmit={(event) => {
      event.preventDefault();
      const base = url.trim();
      const name = model.trim();
      if (!base) {
        setError('请填写 OpenAI 兼容端点地址，或点击上方常用预设快速填入。');
        return;
      }
      if (!/^https?:\/\//i.test(base)) {
        setError('端点地址需以 http:// 或 https:// 开头。');
        return;
      }
      if (!name) {
        setError('请填写服务端提供的模型名。');
        return;
      }
      const field = event.currentTarget.elements.namedItem('credential') as HTMLInputElement;
      const key = field.value.trim();
      field.value = '';
      void apply(send('PUT', '/api/ai/settings', { base_url: base, model: name, format, local,
        api_key: local || clear ? '' : key || undefined }));
    }}>
      <p className="muted">仅在你请求讲解、出题或批改时连接模型。配置和密钥保存在服务所在电脑，不写入工程。</p>
      <div className="chips" aria-label="常用服务商预设">
        <span className="sub">快速填入：</span>
        {PRESETS.map((preset) => (
          <button
            type="button"
            key={preset.label}
            className="chip preset-chip"
            onClick={() => {
              setUrl(preset.base_url);
              setModel(preset.model);
              setLocal(preset.local);
              setFormat(preset.format);
              setError('');
            }}
          >
            {preset.label}
          </button>
        ))}
      </div>
      <label>OpenAI 兼容端点
        <input type="url" placeholder="https://…/v1" value={url} required spellCheck={false}
          onChange={(e) => { setUrl(e.target.value); setError(''); }} />
      </label>
      <p className="sub">填写 API 基址或完整的 /chat/completions 地址。远端请使用 HTTPS，不要在网址中附加密钥。</p>
      <label>模型名<input required value={model} spellCheck={false} placeholder="与服务端的模型 ID 一致"
        onChange={(e) => { setModel(e.target.value); setError(''); }} /></label>
      <label className="check"><input type="checkbox" checked={local} onChange={(e) => {
        setLocal(e.target.checked);
        if (e.target.checked && !url) setUrl('http://127.0.0.1:11434/v1');
      }} />本机免密模式（如 Ollama，仅回环地址）</label>
      <label>API Key<input name="credential" key={`${local}-${clear}`} type="password" disabled={local || clear}
        autoComplete="new-password" spellCheck={false} maxLength={4096}
        placeholder={local ? '本机免密' : keep ? '已保存，留空保留原密钥' : '未配置密钥时仅使用离线功能'} /></label>
      {keep && <label className="check"><input type="checkbox" checked={clear} onChange={(e) => setClear(e.target.checked)} />清除已保存的密钥</label>}
      {current.has_key && !keep && <p className="sub">更改端点或使用免密模式后，原密钥不会沿用。</p>}
      <label>输出格式<select value={format} onChange={(e) => setFormat(e.target.value as Provider['format'])}>
        <option value="json_schema">严格 JSON Schema</option>
        <option value="json_object">JSON 对象 · 兼容代理</option>
        <option value="prompt">提示词指定 JSON · 不发送 response_format</option>
      </select></label>
      <p className="sub">三种格式都要通过本机结构和源码引用校验。切换格式可适配不同代理。</p>
      {error && <p role="alert" className="error-text">{error}</p>}
      <footer className="dialog-foot">
        <button type="button" className="text-button" disabled={pending} onClick={() => {
          void confirmAction({
            title: '恢复环境配置',
            message: '界面保存的设置和密钥会被删除，改用环境变量与 .env。',
            action: '删除并恢复',
            danger: true,
          }).then((yes) => {
            if (yes) void apply(send('DELETE', '/api/ai/settings'));
          });
        }}>恢复环境配置</button>
        <span className="grow" />
        <button className="button primary" disabled={pending} type="submit">保存设置</button>
      </footer>
    </form>
  );
}
