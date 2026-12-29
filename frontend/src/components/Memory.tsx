import { useEffect, useRef, useState } from 'react';
import { request, send } from '../api';
import '../memory.css';

interface Props {
  pid: string;
  selection: { text: string; start: number; end: number } | null;
}

interface Region {
  name: string;
  origin: string | null;
  used: number;
  capacity: number | null;
  sections: { name: string; address: string; size: number; load: boolean }[];
}

interface Report {
  format: 'MAP' | 'ELF';
  regions: Region[];
  modules: { name: string; size: number }[];
  functions: { name: string; size: number; module: string }[];
  notes: string[];
  tools: string[];
  totals: { text: number; data: number; bss: number } | null;
}

interface Layout {
  size: number;
  align: number;
  padding: number;
  tail: number;
  fields: { name: string; offset: number; size: number; align: number; gap: number }[];
}

interface BitValue {
  hex: string;
  decimal: string;
  bits: string;
  sign: number;
  kind?: string;
  exponent?: number;
  bias?: number;
  fraction?: string;
  signed?: number;
  scale?: number;
}

const bytes = (value: number) => `${value.toLocaleString('zh-CN')} B`;

function Bar({ value, total, label }: { value: number; total: number; label: string }) {
  return (
    <span className="mem-bar" tabIndex={0} role="img" aria-label={label}>
      <span className="mem-track">
        <span style={{ width: `${total ? Math.min(100, (value / total) * 100) : 0}%` }} />
      </span>
      <span role="tooltip">{label}</span>
    </span>
  );
}

function Breakdown({ report }: { report: Report }) {
  const [group, setGroup] = useState<'modules' | 'functions'>('modules');
  const [limit, setLimit] = useState(10);
  const maxUsed = Math.max(0, ...report.regions.map((r) => r.used));
  const ranked = report[group].slice(0, limit);
  const { totals } = report;
  return (
    <>
      {totals && (
        <p className="mem-summary mono">
          text {bytes(totals.text)} · data {bytes(totals.data)} · bss {bytes(totals.bss)}
        </p>
      )}
      <section aria-label="分区占用">
        <h3>分区占用</h3>
        {report.regions.map((region) => {
          const { name, used, capacity, origin } = region;
          const ratio = capacity ? `${((used / capacity) * 100).toFixed(1)}%` : '容量未知';
          const value = bytes(used) + (capacity ? ` / ${bytes(capacity)}` : '');
          return (
            <div key={name} className="mem-region">
              <div className="mem-row">
                <strong className="mono grow wrap">{name}</strong>
                <span>{value}</span>
                <span className={capacity && used > capacity ? 'error-text' : 'muted'}>{ratio}</span>
              </div>
              <Bar value={used} total={capacity ?? maxUsed} label={`${name} · ${value} · ${ratio}`} />
              <details>
                <summary>
                  {origin ? `${origin} · ` : ''}{region.sections.length} 个段
                  {capacity ? ` · ${used <= capacity ? '剩余' : '超出'} ${bytes(Math.abs(capacity - used))}` : ''}
                </summary>
                <table>
                  <thead><tr><th>段名</th><th>起址</th><th>字节</th></tr></thead>
                  <tbody>
                    {region.sections.map((s, i) => (
                      <tr key={i}>
                        <td className="mono wrap">{s.name} {s.load && <span className="tag">LMA</span>}</td>
                        <td className="mono">{s.address}</td><td>{s.size}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            </div>
          );
        })}
      </section>
      <section>
        <div className="mem-row">
          <h3 className="grow">体积排行</h3>
          <button type="button" aria-pressed={group === 'modules'} onClick={() => setGroup('modules')}>模块</button>
          <button type="button" aria-pressed={group === 'functions'} onClick={() => setGroup('functions')}>函数</button>
          <select aria-label="排行数量" value={limit} onChange={(e) => setLimit(Number(e.target.value))}>
            {[10, 25, 100].map((n) => <option value={n} key={n}>Top {n}</option>)}
          </select>
        </div>
        {ranked.length === 0 ? (
          <p className="muted">未找到可归属的{group === 'modules' ? '模块' : '函数'}记录。</p>
        ) : (
          <table className="mem-rank">
            <thead><tr><th>{group === 'modules' ? '模块' : '函数'}</th><th>相对最大值</th><th>字节</th></tr></thead>
            <tbody>
              {ranked.map((row, i) => (
                <tr key={i}>
                  <td className="wrap mono">
                    {row.name}
                    {'module' in row && !!row.module && <small className="sub">{String(row.module)}</small>}
                  </td>
                  <td><Bar value={row.size} total={ranked[0].size} label={`${row.name} · ${bytes(row.size)}`} /></td>
                  <td>{row.size.toLocaleString('zh-CN')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      <div className="mem-notes sub">
        {report.tools.length > 0 && <p>本机工具 · {report.tools.join(' / ')}</p>}
        {report.notes.map((note) => <p key={note}>{note}</p>)}
      </div>
    </>
  );
}

function ImportMemory({ url }: { url: string }) {
  const [file, setFile] = useState<{ name: string; data: Report } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const load = async (image: File) => {
    setBusy(true);
    setError('');
    try {
      const data = await request<Report>(url, {
        method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: image,
      });
      if (mounted.current) setFile({ name: image.name, data });
    } catch (reason) {
      if (mounted.current) setError((reason as Error).message);
    } finally {
      if (mounted.current) setBusy(false);
    }
  };
  return (
    <>
      <div className="mem-row">
        <label className="button mem-upload">
          {busy ? '分析中…' : '导入 MAP / ELF'}
          <input
            type="file" accept=".map,.elf" disabled={busy} aria-label="导入 MAP 或 ELF"
            onChange={(e) => {
              const image = e.target.files?.[0];
              e.target.value = '';
              if (image) void load(image);
            }}
          />
        </label>
        <span className="mono wrap grow">{file?.name ?? 'GNU ld · ≤ 64 MiB'}</span>
      </div>
      {error && <p role="alert" className="error-text">{error}</p>}
      {file ? (
        <div aria-busy={busy}><Breakdown report={file.data} /></div>
      ) : (
        <div className="mem-notes muted">
          <p>导入链接映射查看各分区用量、剩余空间和目标模块体积。导入 ELF 可按符号长度查看函数排行。</p>
          <p>在链接选项中加入 <code>-Wl,-Map,firmware.map</code> 即可生成 MAP。保留调试信息可帮助定位 ELF 中的源文件。</p>
        </div>
      )}
    </>
  );
}

function Structure({ url, selection }: { url: string; selection: Props['selection'] }) {
  const [source, setSource] = useState(() => selection?.text || 'uint8_t tag;\nuint32_t sequence;\nint16_t samples[3];');
  const [abi, setAbi] = useState('ILP32');
  const [pack, setPack] = useState(8);
  const [data, setData] = useState<Layout | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    const timer = setTimeout(() => {
      send<Layout>('POST', url, { source, abi, pack }).then(
        (d) => { if (current) { setData(d); setError(''); } },
        (e) => { if (current) { setError(e.message); setData(null); } },
      );
    }, 180);
    return () => { current = false; clearTimeout(timer); };
  }, [source, abi, pack, url]);
  return (
    <>
      <div className="mem-row">
        <h3 className="grow">结构体对齐与填充</h3>
        <button type="button" className="button" disabled={!selection} onClick={() => selection && setSource(selection.text)}>
          使用选区
        </button>
      </div>
      <textarea aria-label="C 结构体或字段列表" className="mono" value={source} rows={6} spellCheck={false}
        maxLength={24000} onChange={(e) => setSource(e.target.value)} />
      <div className="mem-row">
        <select aria-label="数据模型" value={abi} onChange={(e) => setAbi(e.target.value)}>
          <option value="ILP32">ILP32 · 32 位</option><option value="LP64">LP64 · 64 位</option>
          <option value="LLP64">LLP64 · Windows</option>
        </select>
        <select aria-label="最大对齐" value={pack} onChange={(e) => setPack(Number(e.target.value))}>
          {[8, 4, 2, 1].map((n) => <option key={n} value={n}>pack({n})</option>)}
        </select>
      </div>
      {error && <p role="alert" className="error-text">{error}</p>}
      {data && (
        <>
          <p className="mem-summary">大小 {bytes(data.size)} · 对齐 {bytes(data.align)} · 填充 {bytes(data.padding)}</p>
          <table>
            <thead><tr><th>字段</th><th>偏移</th><th>大小</th><th>对齐</th><th>前置填充</th></tr></thead>
            <tbody>
              {data.fields.map((f, i) => (
                <tr key={i}>
                  <td className="mono wrap">{f.name}</td><td>{f.offset}</td><td>{f.size}</td><td>{f.align}</td><td>{f.gap || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted">尾部填充 {bytes(data.tail)}</p>
        </>
      )}
      <p className="sub">按基础类型大小自然对齐，由 pack 限制上限。仅估算常用 C 字段、指针和定长数组，具体布局以目标编译器为准。</p>
    </>
  );
}

function Bits({ url }: { url: string }) {
  const [format, setFormat] = useState('float32');
  const [input, setInput] = useState({ mode: 'decimal', value: '0.5' });
  const [result, setResult] = useState<BitValue | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    const timer = setTimeout(() => {
      if (!input.value.trim()) { setResult(null); setError(''); return; }
      send<BitValue>('POST', url, { format, ...input }).then(
        (d) => { if (current) { setResult(d); setError(''); } },
        (e) => { if (current) { setError(e.message); setResult(null); } },
      );
    }, 75);
    return () => { current = false; clearTimeout(timer); };
  }, [format, input, url]);
  const changeBit = (index: number) => {
    if (!result) return;
    setInput((previous) => {
      const active = previous.mode === 'hex' && /^0x[\da-f]+$/i.test(previous.value) ? previous.value : result.hex;
      const raw = BigInt(active) ^ (1n << BigInt(index));
      return { mode: 'hex', value: `0x${raw.toString(16).toUpperCase().padStart(result.bits.length / 4, '0')}` };
    });
  };
  return (
    <>
      <div className="mem-row">
        <h3 className="grow">位级解析</h3>
        <select
          aria-label="数值格式"
          value={format}
          onChange={(e) => {
            const next = e.target.value;
            setFormat(next);
            setInput((prev) => (prev.mode === 'hex' ? { mode: 'decimal', value: result?.decimal ?? '0.5' } : prev));
          }}
        >
          <option value="float32">IEEE 754 · float32</option><option value="float64">IEEE 754 · float64</option>
          <option>Q15</option><option>Q31</option>
        </select>
      </div>
      {(['decimal', 'hex'] as const).map((mode) => (
        <label key={mode} className="mem-row">
          {mode === 'hex' ? '十六进制' : '十进制值'}
          <input className="mono grow" value={input.mode === mode ? input.value : result?.[mode] ?? ''} spellCheck={false}
            maxLength={128} onChange={(e) => setInput({ mode, value: e.target.value })} />
        </label>
      ))}
      {error && <p role="alert" className="error-text">{error}</p>}
      {result && (
        <>
          <p className="mem-summary mono wrap">{result.hex} = {result.decimal}</p>
          <div className="mem-bits">
            {[...result.bits].map((bit, i) => {
              const index = result.bits.length - i - 1;
              const field = !i ? '符号' : !result.fraction ? '小数' : index >= result.fraction.length ? '指数' : '尾数';
              return (
                <button type="button" key={index} title={`${field}位 ${index}`} aria-label={`${field}位 ${index}，值 ${bit}`}
                  onClick={() => changeBit(index)}>
                  <small>{index}</small>{bit}
                </button>
              );
            })}
          </div>
          <p className="sub">点击任意位切换 0 / 1，高位在左。</p>
          {result.kind ? (
            <>
              <p>{result.kind} · 符号 {result.sign} · 指数 {result.exponent} · 偏置 {result.bias}</p>
              <p className="mono wrap">尾数 {result.fraction}</p>
            </>
          ) : (
            <p>补码 {result.signed} ÷ {result.scale} = {result.decimal}</p>
          )}
        </>
      )}
      {format.startsWith('Q') && <p className="sub">有符号定点数，量化到最近的可表示值，中间值取偶数。</p>}
    </>
  );
}

export function Memory({ pid, selection }: Props) {
  const [page, setPage] = useState(0);
  const url = `/api/projects/${pid}/memory`;
  const [opened, setOpened] = useState([0]);
  return (
    <div className="mem-panel" key={pid}>
      <nav className="mem-row" aria-label="内存工具">
        {['分区与排行', '结构体', '位级解析'].map((name, i) => (
          <button type="button" key={name} aria-pressed={page === i}
            onClick={() => { setPage(i); if (!opened.includes(i)) setOpened([...opened, i]); }}>
            {name}
          </button>
        ))}
      </nav>
      <div className="mem-page" hidden={page !== 0}><ImportMemory url={url} /></div>
      <div className="mem-page" hidden={page !== 1}>
        {opened.includes(1) && <Structure url={`${url}/layout`} selection={selection} />}
      </div>
      <div className="mem-page" hidden={page !== 2}>{opened.includes(2) && <Bits url={`${url}/bits`} />}</div>
    </div>
  );
}
