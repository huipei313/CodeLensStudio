import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { request, send } from '../api';
import { baseName } from '../labels';
import type { Anchor, PageRect, Place } from '../types';
import { confirmAction } from './Overlays';
import '../manuals.css';

const PdfPage = lazy(() => import('./PdfPage'));
const noHits: PageRect[] = [];
type Manual = { id: string; name: string; pages: number; searchable: number };
type Hit = { page: number; snippet: string; rects: PageRect[] };
type Results = { results: Hit[]; next: number | null };

interface Props {
  pid: string;
  visible: boolean;
  target: Place | null;
  anchors: Anchor[];
  onAnchors: (pins: Anchor[]) => void;
  jump: Anchor | null;
  go: (place: Place) => void;
}

export function Manuals({ pid, visible, target, anchors, onAnchors, jump, go }: Props) {
  const base = `/api/projects/${pid}/manuals`;
  const [library, setLibrary] = useState<Manual[]>([]);
  const [id, setId] = useState('');
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Results | null>(null);
  const [open, setOpen] = useState(false);
  const [rect, setRect] = useState<PageRect | null>(null);
  const [active, setActive] = useState<Anchor | null>(null);
  const [excerpt, setExcerpt] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [ready, setReady] = useState(false);
  const [everVisible, setEverVisible] = useState(visible);
  const ticket = useRef(0);
  useEffect(() => {
    if (visible) setEverVisible(true);
  }, [visible]);
  const doc = library.find((m) => m.id === id);
  const pins = anchors.filter((pin) => pin.manual === id);
  const pagePins = pins.filter((pin) => pin.page === page);
  const hits = results?.results.find((hit) => hit.page === page)?.rects ?? noHits;
  const report = (reason: unknown) => setError((reason as Error).message);

  useEffect(() => {
    const controller = new AbortController();
    request<{manuals: Manual[]; anchors: Anchor[]}>(base, { signal: controller.signal }).then((lib) => {
      setLibrary(lib.manuals);
      setId(lib.manuals[0]?.id ?? '');
      onAnchors(lib.anchors);
    }, (reason) => { if (!controller.signal.aborted) report(reason); }).finally(() => setReady(true));
    return () => controller.abort();
  }, [base, onAnchors]);

  const show = (number: number, pin: Anchor | null = null, box: PageRect | null = null) => {
    setPage(number);
    setActive(pin);
    setRect(box);
    setOpen(false);
    setExcerpt('');
  };
  const choose = (mid: string, pin: Anchor | null = null) => {
    ticket.current++;
    setId(mid);
    setResults(null);
    setQuery('');
    setError('');
    show(pin?.page ?? 1, pin);
  };
  useEffect(() => {
    if (jump) choose(jump.manual, jump);
  }, [jump]);

  const upload = async (files: File[]) => {
    const list = [...library];
    try {
      for (const file of files) {
        setBusy(`正在索引 ${file.name}…`);
        const added = await request<Manual>(`${base}?name=${encodeURIComponent(file.name)}`, {
          method: 'POST', body: file, headers: { 'Content-Type': 'application/pdf' },
        });
        if (!list.some((m) => m.id === added.id)) list.push(added);
        setLibrary([...list]);
        choose(added.id);
      }
    } catch (reason) { report(reason); } finally { setBusy(''); }
  };
  const detach = async () => {
    if (!doc) return;
    const yes = await confirmAction({
      title: `卸载 ${doc.name}`,
      message: `卸载 ${doc.name} 并删除它的 ${pins.length} 个锚点？原 PDF 保持不变。`,
      action: '卸载',
      danger: true,
    });
    if (!yes) return;
    setError('');
    setBusy('正在卸载…');
    try {
      await send('DELETE', `${base}/${id}`);
      const kept = library.filter((m) => m.id !== id);
      setLibrary(kept);
      onAnchors(anchors.filter((pin) => pin.manual !== id));
      choose(kept[0]?.id ?? '');
    } catch (reason) { report(reason); } finally { setBusy(''); }
  };
  const search = async (start = 1) => {
    const requestId = ++ticket.current;
    setError('');
    setBusy('正在检索…');
    try {
      const data = await request<Results>(`${base}/${id}/search?q=${encodeURIComponent(query.trim())}&start=${start}`);
      if (requestId !== ticket.current) return;
      setResults(data);
      if (data.results.length) show(data.results[0].page, null, data.results[0].rects[0]);
      setOpen(true);
    } catch (reason) {
      if (requestId === ticket.current) report(reason);
    } finally {
      if (requestId === ticket.current) setBusy('');
    }
  };
  const add = async () => {
    if (!target) return;
    setBusy('保存锚点…');
    setError('');
    try {
      const pin = await send<Anchor>('POST', `${base}/anchors`, { ...target, manual: id, page, rect, excerpt });
      onAnchors([...anchors, pin]);
      show(page, pin);
    } catch (reason) { report(reason); } finally { setBusy(''); }
  };
  const remove = async (key: string) => {
    const yes = await confirmAction({
      title: '移除锚点',
      message: '移除此锚点及其摘录？',
      action: '移除',
      danger: true,
    });
    if (!yes) return;
    setError('');
    setBusy('正在移除…');
    try {
      await send('DELETE', `${base}/anchors/${key}`);
      onAnchors(anchors.filter((a) => a.id !== key));
      if (active?.id === key) setActive(null);
    } catch (reason) { report(reason); } finally { setBusy(''); }
  };
  return (
    <section className="manuals" aria-label="手册联读">
      <div className="manual-tools">
        <div className="manual-row">
          {doc ? <select className="grow" value={id} aria-label="当前手册" disabled={!!busy} onChange={(e) => choose(e.target.value)}>
            {library.map((m) => <option key={m.id} value={m.id}>{m.name} · {m.pages} 页</option>)}
          </select> : <strong className="grow">项目手册</strong>}
          <label className="button manual-upload">挂载 PDF
            <input type="file" accept="application/pdf,.pdf" multiple disabled={!!busy || !ready} onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              e.target.value = '';
              void upload(files);
            }} />
          </label>
          {doc && <button type="button" className="text-button" disabled={!!busy} onClick={() => void detach()}>卸载</button>}
        </div>
        {busy && <p className="muted" role="status">{busy}</p>}
        {error && <p className="error-text" role="alert">{error}</p>}
        {!doc && !busy && <p className="muted">可同时选择多份本地手册。文件副本和搜索索引仅保存在本机。</p>}
        {doc && <>
          {doc.searchable ? <form className="manual-row" onSubmit={(e) => {e.preventDefault(); void search();}}>
            <input aria-label="手册关键词" className="grow" maxLength={200} placeholder="搜索当前手册" value={query} onChange={(e) => {
              ticket.current++; setResults(null); setQuery(e.target.value); setOpen(false);
            }} />
            {results && <button type="button" className="text-button" onClick={() => setOpen(!open)}>{open ? '收起' : `命中 ${results.results.length} 页`}</button>}
            <button className="button" disabled={!query.trim() || !!busy}>搜索</button>
          </form> : <p className="muted">未检测到文字层，可翻页并框选锚点。</p>}
          {results && open && <div className="pdf-results">
            {!results.results.length && <p className="empty">没有匹配的文字。</p>}
            {results.results.map((hit) => <button type="button" key={hit.page} className="row" onClick={() => show(hit.page, null, hit.rects[0])}>
              <span className="link">第 {hit.page} 页</span><span className="mono grow clip">{hit.snippet}</span>
            </button>)}
            {results.next && <button type="button" className="link" onClick={() => void search(results.next!)}>下一组命中</button>}
          </div>}
          <div className="manual-row">
            <button className="button" disabled={page <= 1} onClick={() => show(page-1)}>上页</button>
            <input type="number" key={`${id}:${page}`} min={1} max={doc.pages} aria-label="页码" defaultValue={page}
              onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); }} onBlur={(e) => {
                const n = e.target.valueAsNumber;
                if (Number.isInteger(n) && n > 0 && n <= doc.pages && n !== page) show(n);
                else e.target.value = String(page);
              }}/>
            <span className="sub">/ {doc.pages}</span>
            <button className="button" disabled={page >= doc.pages} onClick={() => show(page+1)}>下页</button>
            <span className="grow" />
            <select value={zoom} aria-label="手册缩放" onChange={(e) => setZoom(Number(e.target.value))}>
              <option value={1}>适宽</option>{[1.25,1.5,2,3].map((z) => <option key={z} value={z}>{z*100}%</option>)}
            </select>
          </div>
        </>}
      </div>
      {doc && <>
        {everVisible && <Suspense fallback={<p className="empty">加载阅读器…</p>}>
          <PdfPage key={doc.id} url={`${base}/${doc.id}/content`} page={page} zoom={zoom} pins={pagePins} hits={hits}
            rect={rect} active={active} select={(box) => {setRect(box); setActive(null);}} go={go} />
        </Suspense>}
        <div className="manual-tools anchor-tools">
          <div className="manual-row">
            <span className="sub grow clip" title={target?.file}>{target ? `${baseName(target.file)}:${target.line} ↔ 第 ${page} 页` : '请先在编辑器中选择一行'}</span>
            {rect && <button className="text-button" onClick={() => setRect(null)}>取消框选</button>}
            <button className="button primary" disabled={!target || !!busy} onClick={() => void add()}>{rect ? '关联高亮' : '关联整页'}</button>
          </div>
          <input aria-label="锚点摘录" value={excerpt} maxLength={1000} placeholder={rect ? '留空自动摘录框内文字' : '可填写说明，或在页面拖动框选摘录'} onChange={(e) => setExcerpt(e.target.value)} />
          {pins.length > 0 && <div className="pin-list">
            {pins.map((pin) => <div key={pin.id} className={`manual-row${active?.id === pin.id ? ' active' : ''}`}>
              <button className="link" onClick={() => show(pin.page, pin)}>第 {pin.page} 页</button>
              <button className="mono clip grow" title={`${pin.file}:${pin.line} ${pin.excerpt}`} onClick={() => go({file:pin.file,line:pin.line})}>{baseName(pin.file)}:{pin.line} {pin.excerpt}</button>
              <button className="text-button" disabled={!!busy} onClick={() => void remove(pin.id)}>移除</button>
            </div>)}
          </div>}
        </div>
      </>}
    </section>
  );
}
