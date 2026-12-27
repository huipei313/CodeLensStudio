import { type ReactNode, useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import { createPortal } from 'react-dom';
import { LINE_HEIGHT, type monaco } from '../monaco';

interface Props {
  editor: monaco.editor.IStandaloneCodeEditor;
  line: number;
  children: ReactNode;
}

/** Renders React content between two lines of the editor and keeps the gap as tall as the content. */
export function ZonePortal({ editor, line, children }: Props) {
  const host = useMemo(() => {
    const element = document.createElement('div');
    element.className = 'zone-host';
    return element;
  }, []);
  const content = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const zone: monaco.editor.IViewZone = {
      afterLineNumber: line,
      heightInPx: LINE_HEIGHT * 3,
      domNode: host,
      suppressMouseDown: false,
    };
    let id = '';
    editor.changeViewZones((accessor) => {
      id = accessor.addZone(zone);
    });
    // Monaco hides its zones from assistive technology, but these contain code and buttons.
    host.closest('.view-zones')?.removeAttribute('aria-hidden');
    const measure = () => {
      const height = content.current?.offsetHeight ?? 0;
      if (height > 0 && height !== zone.heightInPx) {
        zone.heightInPx = height;
        editor.changeViewZones((accessor) => accessor.layoutZone(id));
      }
    };
    const observer = new ResizeObserver(measure);
    if (content.current) observer.observe(content.current);
    return () => {
      observer.disconnect();
      editor.changeViewZones((accessor) => accessor.removeZone(id));
    };
  }, [editor, host, line]);

  useEffect(() => {
    const fit = () => {
      const layout = editor.getLayoutInfo();
      host.style.setProperty('--zone-width', `${layout.contentWidth - layout.verticalScrollbarWidth - 12}px`);
    };
    fit();
    const subscription = editor.onDidLayoutChange(fit);
    return () => subscription.dispose();
  }, [editor, host]);

  return createPortal(
    <div ref={content} className="zone-content">
      {children}
    </div>,
    host,
  );
}
