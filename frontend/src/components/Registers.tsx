import { useEffect, useRef, useState } from 'react';
import { request, send } from '../api';
import '../registers.css';

interface Access {
  name: string;
  description: string;
  access: string;
  modified: string;
  readAction: string;
}

interface BitField extends Access {
  offset: number;
  width: number;
  enums: { name: string; description: string; usage: string; value: string | null; mask: string | null }[];
}

interface Register extends Access {
  offset: string;
  reset: string | null;
  resetMask: string | null;
  size: number;
  fields: BitField[];
}

interface Peripheral {
  name: string;
  base: string;
  description: string;
  registers: Register[];
}

interface Device {
  name: string;
  peripherals: Peripheral[];
}

interface Index {
  total: number;
  message: string;
  results: { path: string; cached: boolean }[];
}

interface Props {
  pid: string;
  token: string;
  tokenVersion?: number;
  onPeripherals: (names: string[]) => void;
}

const compact = (name: string) => name.replace(/\[(\w+)\]/g, '$1').toUpperCase();

export function matchRegister(text: string, column: number, peripherals: string[]): string {
  if (!peripherals.length) return '';
  const chain = /\b[A-Za-z_]\w*(?:\s*\[\s*\d+\s*\])?(?:\s*(?:->|\.)\s*\w+(?:\s*\[\s*\d+\s*\])?)*/g;
  for (const match of text.matchAll(chain)) {
    if (column < match.index + 1 || column > match.index + match[0].length + 1) continue;
    const parts = match[0].replace(/\s+/g, '').split(/->|\./);
    const peripheral = peripherals.find((key) => compact(key) === compact(parts[0]));
    if (peripheral) return parts.length === 1 ? peripheral : `${peripheral}->${parts.slice(1).join('.')}`;
  }
  return '';
}

const modifiedNames: Record<string, string> = {
  oneToClear: 'W1C', oneToSet: 'W1S', oneToToggle: 'W1T', zeroToClear: 'W0C', zeroToSet: 'W0S', zeroToToggle: 'W0T',
};

function access(item: Access) {
  return [item.access || '权限未标注', modifiedNames[item.modified] || item.modified, item.readAction && `读后 ${item.readAction}`]
    .filter(Boolean).join(' · ');
}

const mask = (width: number) => (1n << BigInt(width)) - 1n;
const hex = (value: bigint, width = 0) => `0x${value.toString(16).toUpperCase().padStart(Math.ceil(width / 4), '0')}`;
const decode = (field: BitField, value: bigint) => (value >> BigInt(field.offset)) & mask(field.width);

function parseHex(text: string, size: number): bigint | null {
  if (!/^(?:0x)?[0-9a-f]+$/i.test(text.trim())) return null;
  const number = BigInt(`0x${text.trim().replace(/^0x/i, '')}`);
  return number <= mask(size) ? number : null;
}

function enumName(field: BitField, value: bigint) {
  const found = field.enums.find((e) => e.value !== null && (e.mask ? value & BigInt(e.mask) : value) === BigInt(e.value));
  return (found ?? field.enums.find((e) => e.value === null))?.name;
}

function FieldInput({field, value, update}: {field: BitField; value: bigint | null; update: (v: bigint) => void}) {
  const [draft, setDraft] = useState<string | null>(null);
  const limit = mask(field.width);
  const invalid = draft !== null && (!/^\d+$/.test(draft) || BigInt(draft) > limit);
  return (
    <>
      <input className="mono" aria-label={`${field.name} 正常值`} disabled={value === null}
        value={draft ?? value?.toString() ?? ''} inputMode="numeric" maxLength={310} aria-invalid={invalid}
        onFocus={(event) => event.currentTarget.select()}
        onChange={(event) => {
          const text = event.currentTarget.value;
          setDraft(text);
          if (/^\d+$/.test(text) && BigInt(text) <= limit) update(BigInt(text));
        }}
        onBlur={() => setDraft(null)}
      />
      {invalid && <div className="error-text sub">0 至 {limit.toString()}</div>}
    </>
  );
}

function Snapshot({ register, base }: { register: Register; base: string }) {
  const { size, reset, fields, offset } = register;
  const initial = hex(BigInt(reset ?? 0) & mask(size), size);
  const [normal, setNormal] = useState(initial);
  const [fault, setFault] = useState('');
  const a = parseHex(normal, size);
  const b = parseHex(fault, size);
  const diff = a !== null && b !== null ? a ^ b : null;
  const changed = diff?.toString(2).replaceAll('0', '').length;
  const setField = (field: BitField, value: bigint) => {
    if (a !== null && value >= 0n && value <= mask(field.width)) {
      setNormal(hex(a ^ ((decode(field, a) ^ value) << BigInt(field.offset)), size));
    }
  };
  return (
    <div className="svd-register">
      <div className="svd-address mono">
        <strong>{hex(BigInt(base) + BigInt(offset))}</strong> = {base} + {offset}
      </div>
      <div className="sub">{size} 位 · {access(register)} · 复位 {reset ?? '未标注'}</div>
      {register.resetMask && <div className="sub">复位掩码 {register.resetMask}</div>}
      {register.description && <p className="svd-description">{register.description}</p>}
      <div className="svd-row">
        <label>正常 A<input className="mono" value={normal} maxLength={260} spellCheck={false}
          onChange={(e) => setNormal(e.target.value)} aria-invalid={a === null} /></label>
        <label>故障 B<input className="mono" value={fault} maxLength={260} spellCheck={false} placeholder="可选，十六进制"
          onChange={(e) => setFault(e.target.value)} aria-invalid={!!fault && b === null} /></label>
      </div>
      <div className="svd-row sub">
        <span className="grow" aria-live="polite">
          {a === null || (fault && b === null) ? <span className="error-text">请输入 {size} 位以内的十六进制数。</span>
            : diff === null ? '点击位或编辑位域可修改 A' : `差异 ${changed} 位 · XOR ${hex(diff, size)}`}
        </span>
        <button className="text-button" onClick={() => {setNormal(initial); setFault('');}}>恢复初值</button>
      </div>
      <div className="svd-bits">
        {Array.from({ length: size }, (_, i) => {
          const bit = size - i - 1;
          const flag = 1n << BigInt(bit);
          const name = fields.find((f) => bit >= f.offset && bit < f.offset + f.width)?.name;
          const changedBit = !!(diff !== null && diff & flag);
          return (
            <button key={bit} disabled={a === null} aria-label={`位 ${bit} ${name ?? ''}`} aria-pressed={!!(a !== null && a & flag)}
              title={`位 ${bit} · ${name ?? '未定义'}${changedBit ? ' · 有差异' : ''}`}
              className={changedBit ? 'changed' : ''} onClick={() => a !== null && setNormal(hex(a ^ flag, size))}>
              <small>{bit}</small>
              <span>{a === null ? '–' : Number(!!(a & flag))}</span>
              {b !== null && <span>{Number(!!(b & flag))}</span>}
            </button>
          );
        })}
      </div>
      {b !== null && <div className="sub">每组从上到下为位号、正常值 A、故障值 B。</div>}
      {!fields.length ? <p className="muted">该寄存器没有位域定义。</p> : (
        <table>
          <thead><tr><th>位域与权限</th><th>正常 A</th>{b !== null && <th>故障 B</th>}</tr></thead>
          <tbody>{fields.map((field, index) => {
            const { width, offset, enums, name } = field;
            const av = a === null ? null : decode(field, a);
            const bv = b === null ? null : decode(field, b);
            const different = av !== null && bv !== null && av !== bv;
            return (
              <tr key={index} className={different ? 'changed' : ''}>
                <td>
                  <strong className="mono">{width > 1 ? `[${offset + width - 1}:${offset}]` : `[${offset}]`} {name}</strong>
                  <div className="sub">{access(field)}</div>
                  {field.description && <p className="sub">{field.description}</p>}
                  {enums.length > 0 && (
                    <details>
                      <summary>枚举定义 · {enums.length}</summary>
                      {enums.map((e, i) => <div className="sub" key={i}>{e.value ?? '默认'}{e.mask && ` / ${e.mask}`} {e.name} · {e.usage} {e.description}</div>)}
                    </details>
                  )}
                </td>
                <td>
                  <FieldInput field={field} value={av} update={(value) => setField(field, value)} />
                  {enums.length > 0 && av !== null && (
                    <select aria-label={`${name} 枚举`} value="" onChange={(e) => setField(field, BigInt(e.target.value))}>
                      <option value="" disabled>{enumName(field, av) ?? '选择枚举'}</option>
                      {enums.map((e, i) => e.value !== null && <option key={i} value={e.value}>{e.name} · {e.value}</option>)}
                    </select>
                  )}
                </td>
                {bv !== null && <td className="mono">{bv.toString()}<div>{enumName(field, bv)}</div></td>}
              </tr>
            );
          })}</tbody>
        </table>
      )}
      <p className="sub">仅编辑快照，不会写入硬件。W1C 表示写 1 清零。</p>
    </div>
  );
}

export function Registers({pid, token, tokenVersion, onPeripherals}: Props) {
  const url = `/api/projects/${pid}/svd`;
  const [device, setDevice] = useState<Device | null>(null);
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState<Index | null>(null);
  const [peripheralIndex, setPeripheralIndex] = useState(0);
  const [registerIndex, setRegisterIndex] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('正在读取设备…');
  const [revision, setRevision] = useState(0);
  const [missing, setMissing] = useState('');
  const requestSeq = useRef(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      requestSeq.current += 1;
    };
  }, []);
  const peripheral = device?.peripherals[peripheralIndex];
  const register = peripheral?.registers[registerIndex];

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    request<Device | null>(url, { signal }).then(
      (data) => {
        if (!signal.aborted) {
          setDevice(data);
          setBusy('');
        }
      },
      (reason) => {
        if (!signal.aborted) {
          setError(reason.message);
          setBusy('');
        }
      },
    );
    return () => controller.abort();
  }, [url]);
  useEffect(() => {
    onPeripherals(device?.peripherals.map((item) => item.name) ?? []);
  }, [device, onPeripherals]);
  useEffect(() => {
    if (!token || !device) return;
    const [name, ...path] = token.replace(/\s+/g, '').split(/->|\./);
    const i = device.peripherals.findIndex((item) => compact(item.name) === compact(name));
    if (i < 0) return;
    const registers = device.peripherals[i].registers;
    const key = compact(path.join('.'));
    const j = registers.findIndex((item) => compact(item.name) === key || compact(item.name) === `${compact(name)}_${key}`);
    setPeripheralIndex(i);
    setRegisterIndex(key ? j : 0);
    setMissing(key && j < 0 ? `未找到 ${path.join('.')}，请在 ${name} 中选择寄存器。` : '');
  }, [token, tokenVersion, device]);

  const run = async (message: string, work: (isCurrent: () => boolean) => Promise<void>) => {
    const seq = ++requestSeq.current;
    const isCurrent = () => mounted.current && seq === requestSeq.current;
    setBusy(message);
    setError('');
    try {
      await work(isCurrent);
    } catch (reason) {
      if (isCurrent()) setError((reason as Error).message);
    } finally {
      if (isCurrent()) setBusy('');
    }
  };
  const activate = (source: () => Promise<Device>) => run('正在载入 SVD…', async (isCurrent) => {
    const data = await source();
    if (!isCurrent()) return;
    setPeripheralIndex(0);
    setRegisterIndex(0);
    setMissing('');
    setDevice(data);
    setRevision((previous) => previous + 1);
    setIndex(null);
  });
  const search = (refresh: boolean) => run('正在查询索引…', async (isCurrent) => {
    const data = await request<Index>(`${url}/index?q=${encodeURIComponent(query.trim())}&refresh=${refresh}`);
    if (isCurrent()) setIndex(data);
  });
  return (
    <div className="svd">
      <div className="svd-row">
        <strong className="grow clip" title={device?.name}>{device?.name ?? 'CMSIS-SVD'}</strong>
        <label className="button file-button">导入 SVD
          <input type="file" accept=".svd,.xml" disabled={!!busy} onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) void activate(() => request<Device>(url, {method: 'POST', body: file, headers: {'Content-Type':'application/octet-stream'}}));
          }} />
        </label>
      </div>
      <form className="svd-row" onSubmit={(e) => {e.preventDefault(); void search(false);}}>
        <input className="grow" value={query} maxLength={100} placeholder="输入芯片型号" aria-label="芯片型号"
          onChange={(e) => {setQuery(e.target.value); setIndex(null);}} />
        <button className="button" disabled={!!busy || !query.trim()}>查询索引</button>
      </form>
      {busy && <p className="muted" role="status">{busy}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      {index && <>
        <div className="svd-row">
          <span className="grow sub">{index.message} · {index.total} 项{index.total > 100 && '，仅列前 100 项'}</span>
          <button className="text-button" disabled={!!busy} onClick={() => void search(true)}>更新</button>
          <button className="text-button" onClick={() => setIndex(null)}>收起</button>
        </div>
        <div className="svd-results">{index.results.map((entry) => (
          <button key={entry.path} className="row" disabled={!!busy}
            onClick={() => void activate(() => send<Device>('POST', `${url}/online`, {path: entry.path}))}>
            <span className="grow wrap">{entry.path.slice(5)}</span><span className="sub">{entry.cached ? '载入缓存' : '下载'}</span>
          </button>
        ))}</div>
      </>}
      {!device && <p className="muted">导入本地文件，或查询公开 CMSIS-SVD 索引。点击代码中的外设或寄存器符号，即可查看位域。</p>}
      {device && peripheral && <>
        <div className="svd-row">
          <label>外设<select value={peripheralIndex} onChange={(e) => {
            setPeripheralIndex(Number(e.target.value)); setRegisterIndex(0); setMissing('');
          }}>
            {device.peripherals.map((item, i) => <option key={i} value={i}>{item.name}</option>)}
          </select></label>
          <label>寄存器<select value={registerIndex} onChange={(e) => {setRegisterIndex(Number(e.target.value)); setMissing('');}}>
            {!register && <option value={registerIndex} disabled>{peripheral.registers.length ? '选择寄存器' : '未定义'}</option>}
            {peripheral.registers.map((item, i) => <option key={i} value={i}>{item.name}</option>)}
          </select></label>
        </div>
        {missing && <p className="error-text">{missing}</p>}
        {register ? <Snapshot key={`${revision}-${peripheralIndex}-${registerIndex}`} register={register} base={peripheral.base} />
          : <div className="sub">基址 {peripheral.base} · {peripheral.description}</div>}
      </>}
    </div>
  );
}
