import { type PointerEvent, useEffect, useRef, useState } from 'react';
// The standard build relies on functions that WebView2 runtimes of the last years do not have yet. There it
// waits forever instead of reporting an error. The legacy build brings them along.
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy, type RenderTask } from 'pdfjs-dist/legacy/build/pdf.mjs';
import worker from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url';
import type { Anchor, PageRect, Place } from '../types';

GlobalWorkerOptions.workerSrc = worker;

interface Props {
  url: string;
  page: number;
  zoom: number;
  pins: Anchor[];
  hits: PageRect[];
  rect: PageRect | null;
  active: Anchor | null;
  select: (rect: PageRect | null) => void;
  go: (place: Place) => void;
}

function bounds([x0, y0, x1, y1]: PageRect) {
  return { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1-x0) * 100}%`, height: `${(y1-y0) * 100}%` };
}

function point(event: PointerEvent<HTMLDivElement>) {
  const box = event.currentTarget.getBoundingClientRect();
  const unit = (n: number) => Math.max(0, Math.min(1, n));
  return [unit((event.clientX-box.left) / box.width), unit((event.clientY-box.top) / box.height)];
}

export default function PdfPage({ url, page, zoom, pins, hits, rect, active, select, go }: Props) {
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null);
  const [width, setWidth] = useState(0);
  const [error, setError] = useState('');
  const [rendered, setRendered] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<number[] | null>(null);

  useEffect(() => {
    const resources = new URL('/pdfjs/', location.origin).href;
    const task = getDocument({
      url, cMapUrl: `${resources}cmaps/`, cMapPacked: true, standardFontDataUrl: `${resources}standard_fonts/`,
      wasmUrl: `${resources}wasm/`, iccUrl: `${resources}iccs/`, disableAutoFetch: true, disableStream: true,
    });
    let current = true;
    task.promise.then((file) => current && setDoc(file), () => current && setError('手册加载失败，请检查本地缓存。'));
    return () => { current = false; void task.destroy(); };
  }, [url]);

  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!doc || width < 1) return;
    let current = true;
    let task: RenderTask | undefined;
    setError('');
    const draw = async () => {
      const pdfPage = await doc.getPage(page);
      if (!current) return;
      const unit = pdfPage.getViewport({ scale: 1 });
      const scale = Math.min(width * zoom * Math.min(2, devicePixelRatio) / unit.width, 4096 / Math.max(unit.width, unit.height));
      const viewport = pdfPage.getViewport({ scale });
      const buffer = document.createElement('canvas');
      buffer.width = Math.ceil(viewport.width);
      buffer.height = Math.ceil(viewport.height);
      task = pdfPage.render({ canvas: buffer, viewport });
      await task.promise;
      if (!current || !canvas.current) return;
      canvas.current.width = buffer.width;
      canvas.current.height = buffer.height;
      canvas.current.getContext('2d')!.drawImage(buffer, 0, 0);
      setRendered(page);
    };
    draw().catch(() => { if (current) setError('无法渲染此页，请尝试其他页。'); });
    return () => { current = false; task?.cancel(); };
  }, [doc, page, width, zoom]);

  useEffect(() => {
    if (!box.current || rendered !== page) return;
    const next = active?.rect ?? hits[0];
    const view = box.current;
    view.scrollTop = next ? next[1] * canvas.current!.offsetHeight - view.clientHeight / 3 : 0;
    view.scrollLeft = next ? next[0] * canvas.current!.offsetWidth - view.clientWidth / 3 : 0;
  }, [rendered, page, zoom, active, hits]);

  const move = (event: PointerEvent<HTMLDivElement>) => {
    if (!drag.current) return;
    const [x0, y0] = drag.current;
    const [x, y] = point(event);
    select(Math.abs(x - x0) < 0.004 || Math.abs(y - y0) < 0.004 ? null :
      [Math.min(x0, x), Math.min(y0, y), Math.max(x0, x), Math.max(y0, y)]);
  };
  return (
    <div className="pdf-viewport" ref={box}>
      {error ? <p role="alert" className="error-text pad">{error}</p> : rendered !== page && <p className="empty">正在渲染第 {page} 页…</p>}
      <div className="pdf-sheet" style={{ width: `${zoom*100}%` }} hidden={!!error || rendered !== page}
        onPointerDown={(event) => {
          if (event.button || (event.target as Element).closest('button')) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          drag.current = point(event);
          select(null);
        }} onPointerMove={move} onPointerUp={(e) => { move(e); drag.current = null; }} onPointerCancel={() => { drag.current = null; }}>
        <canvas ref={canvas} aria-label={`手册第 ${page} 页`} />
        {hits.map((hit, i) => <span key={i} className="pdf-hit" style={bounds(hit)} />)}
        {pins.map((pin, i) => (
          <button type="button" className={`pdf-pin${active?.id === pin.id ? ' focused' : ''}${pin.rect ? '' : ' page-pin'}`}
            key={pin.id} title={`${pin.file}:${pin.line} ${pin.excerpt}`} aria-label={`返回 ${pin.file} 第 ${pin.line} 行`}
            style={pin.rect ? bounds(pin.rect) : { top: `${8 + i * 24}px` }} onClick={() => go({ file: pin.file, line: pin.line })}>
            <span style={pin.rect ? {left:`${-pin.rect[0] * 100}cqw`,right:'auto'} : undefined}>{pin.line}</span>
          </button>
        ))}
        {rect && <span className="pdf-box" style={bounds(rect)} />}
      </div>
    </div>
  );
}
