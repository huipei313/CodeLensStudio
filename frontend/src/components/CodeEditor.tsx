import { useEffect, useMemo, useRef, useState } from 'react';
import { type InlineCall, openKey } from '../inline';
import { editorLanguage, FONT_FAMILY, FONT_SIZE, LINE_HEIGHT, monaco, THEME } from '../monaco';
import type { Anchor, FileView, Finding, Note, Place, SourceSelection } from '../types';
import { type CodeSource, InlineCallee } from './InlineCallee';
import { ZonePortal } from './ZonePortal';

interface Props {
  view: FileView;
  place: Place;
  calls: InlineCall[];
  /** Identifies the function whose calls are shown, so open callees are remembered per function. */
  scope: string;
  source: CodeSource;
  notes: Note[];
  findings: Finding[];
  anchors: Anchor[];
  highlights: number[];
  onAnchor: (id: string) => void;
  onInspect: (text: string, column: number) => void;
  onSelection: (selection: SourceSelection | null) => void;
  onCursor: (line: number) => void;
  onDefinition: (word: string, line: number) => void;
}

export function CodeEditor({
  view, place, calls, scope, source, notes, findings, anchors, highlights,
  onCursor, onDefinition, onAnchor, onInspect, onSelection,
}: Props) {
  const container = useRef<HTMLDivElement>(null);
  const [editor, setEditor] = useState<monaco.editor.IStandaloneCodeEditor | null>(null);
  const [shown, setShown] = useState<FileView | null>(null);
  const [openByScope, setOpenByScope] = useState<Record<string, string[]>>({});
  const decorations = useRef<monaco.editor.IEditorDecorationsCollection | null>(null);
  const handlers = useRef({ onCursor, onDefinition, onAnchor, onInspect, onSelection, toggleLine: (_line: number) => {} });

  const open = openByScope[scope] ?? [];
  const byLine = useMemo(() => {
    const map = new Map<number, InlineCall[]>();
    for (const call of calls) {
      for (const line of new Set(call.lines)) map.set(line, [...(map.get(line) ?? []), call]);
    }
    return map;
  }, [calls]);

  const toggle = (keys: string[]) =>
    setOpenByScope((previous) => {
      const current = previous[scope] ?? [];
      const closing = keys.every((key) => current.includes(key));
      const rest = current.filter((key) => !keys.includes(key));
      return { ...previous, [scope]: closing ? rest : [...rest, ...keys] };
    });

  handlers.current = {
    onCursor,
    onDefinition,
    onAnchor,
    onInspect,
    onSelection,
    toggleLine: (line) => {
      const here = byLine.get(line);
      if (here) toggle(here.map((call) => openKey(call, line)));
    },
  };

  useEffect(() => {
    if (!container.current) return;
    const created = monaco.editor.create(container.current, {
      model: null,
      theme: THEME,
      readOnly: true,
      domReadOnly: true,
      automaticLayout: true,
      fontFamily: FONT_FAMILY,
      fontSize: FONT_SIZE,
      lineHeight: LINE_HEIGHT,
      glyphMargin: true,
      folding: true,
      lineDecorationsWidth: 12,
      minimap: { enabled: false },
      scrollBeyondLastLine: true,
      renderLineHighlight: 'line',
      renderLineHighlightOnlyWhenFocus: false,
      smoothScrolling: true,
      stickyScroll: { enabled: false },
      unicodeHighlight: { ambiguousCharacters: false },
      occurrencesHighlight: 'singleFile',
      padding: { top: 8 },
      fixedOverflowWidgets: true,
      ariaLabel: '源代码（只读）',
    });
    decorations.current = created.createDecorationsCollection();
    created.onDidChangeCursorPosition((event) => handlers.current.onCursor(event.position.lineNumber));
    created.onDidChangeCursorSelection(({ selection, source }) => {
      const model = created.getModel();
      if (!model) return;
      handlers.current.onSelection(selection.isEmpty() ? null : {
        text: model.getValueInRange(selection), start: selection.startLineNumber,
        end: selection.endLineNumber - Number(selection.endColumn === 1),
      });
      if (source === 'keyboard' && !selection.isEmpty() && selection.startLineNumber === selection.endLineNumber) {
        handlers.current.onInspect(model.getLineContent(selection.startLineNumber), selection.startColumn);
      }
    });
    created.onMouseUp(({ target, event }) => {
      const model = created.getModel();
      const selection = created.getSelection();
      if (!model || !target.position || event.ctrlKey || event.metaKey ||
          target.type !== monaco.editor.MouseTargetType.CONTENT_TEXT ||
          target.element?.closest('.manual-link, .call-toggle') ||
          selection?.isEmpty() === false && selection.startLineNumber !== selection.endLineNumber) return;
      const position = selection && !selection.isEmpty() ? selection.getStartPosition() : target.position;
      handlers.current.onInspect(model.getLineContent(position.lineNumber), position.column);
    });
    created.onMouseDown((event) => {
      const line = event.target.position?.lineNumber;
      if (!line) return;
      const element = event.target.element;
      const link = element?.closest('.manual-link');
      const id = link?.className.match(/manual-id-([a-f0-9]+)/)?.[1];
      if (id) {
        event.event.preventDefault();
        handlers.current.onAnchor(id);
      } else if (
        event.target.type === monaco.editor.MouseTargetType.GUTTER_GLYPH_MARGIN ||
        element?.classList.contains('call-toggle')
      ) {
        event.event.preventDefault();
        handlers.current.toggleLine(line);
      } else if (event.event.ctrlKey || event.event.metaKey) {
        const word = created.getModel()?.getWordAtPosition(event.target.position!);
        if (word) handlers.current.onDefinition(word.word, line);
      }
    });
    setEditor(created);
    return () => {
      created.getModel()?.dispose();
      created.dispose();
    };
  }, []);

  useEffect(() => {
    if (!editor) return;
    const previous = editor.getModel();
    handlers.current.onSelection(null);
    editor.setModel(monaco.editor.createModel(view.text, editorLanguage(view.language)));
    previous?.dispose();
    setShown(view);
  }, [editor, view]);

  useEffect(() => {
    if (!editor || shown !== view) return;
    const position = { lineNumber: place.line, column: 1 };
    editor.setPosition(position);
    const { focus } = place;
    if (focus && place.line === focus.start) {
      // Put the start of the function near the top so that as much of its body as possible is visible.
      editor.setScrollTop(Math.max(0, editor.getTopForLineNumber(focus.start) - LINE_HEIGHT * 2));
    } else {
      editor.revealLineInCenter(place.line);
    }
  }, [editor, shown, view, place]);

  useEffect(() => {
    const model = editor?.getModel();
    if (!editor || !model || shown !== view) return;
    const last = model.getLineCount();
    const items: monaco.editor.IModelDeltaDecoration[] = [];
    const add = (start: number, end: number, options: monaco.editor.IModelDecorationOptions) => {
      if (start <= end && start <= last) {
        const stop = Math.min(end, last);
        items.push({ range: new monaco.Range(start, 1, stop, model.getLineMaxColumn(stop)), options });
      }
    };
    const { focus } = place;
    if (focus) {
      add(1, focus.start - 1, { inlineClassName: 'dimmed' });
      add(focus.end + 1, last, { inlineClassName: 'dimmed' });
      add(focus.start, focus.end, { isWholeLine: true, linesDecorationsClassName: 'focus-bar' });
    }
    if (place.line !== focus?.start) add(place.line, place.line, { isWholeLine: true, className: 'target-line' });
    for (const [line, here] of byLine) {
      const expanded = here.every((call) => open.includes(openKey(call, line)));
      const names = here.map((call) => call.name).join('、');
      add(line, line, {
        glyphMarginClassName: expanded ? 'call-glyph expanded' : 'call-glyph',
        glyphMarginHoverMessage: { value: `${expanded ? '收起' : '原地展开'} ${names}` },
        after: {
          content: expanded ? ' ▾ 收起' : ' ▸ 展开',
          inlineClassName: 'call-toggle',
          cursorStops: monaco.editor.InjectedTextCursorStops.None,
        },
        showIfCollapsed: true,
      });
    }
    for (const finding of findings) {
      const accesses = [...(finding.isr_accesses ?? []), ...(finding.thread_accesses ?? [])];
      const lines = new Set([
        ...(finding.file === view.path ? [finding.line] : []),
        ...accesses.filter((a) => a.file === view.path).map((a) => a.line),
      ]);
      for (const line of lines) {
        add(line, line, {
          isWholeLine: true,
          marginClassName: 'risk-line',
          hoverMessage: { value: `**${finding.title}**\n\n${finding.message}` },
          overviewRuler: { color: '#e3a54a90', position: monaco.editor.OverviewRulerLane.Right },
        });
      }
    }
    for (const note of notes) {
      add(note.line, note.line, {
        isWholeLine: true,
        lineNumberClassName: 'note-line',
        overviewRuler: { color: '#7cc08a', position: monaco.editor.OverviewRulerLane.Left },
      });
    }
    for (const line of highlights) add(line, line, { isWholeLine: true, className: 'asm-mark' });
    for (const anchor of anchors) {
      add(anchor.line, anchor.line, {
        after: {
          content: `  手册 · p.${anchor.page} `,
          inlineClassName: `manual-link manual-id-${anchor.id}`,
          cursorStops: monaco.editor.InjectedTextCursorStops.None,
        },
        showIfCollapsed: true,
      });
    }
    decorations.current?.set(items);
  }, [editor, shown, view, place, byLine, open, notes, findings, highlights, anchors]);

  return (
    <div className="editor" ref={container}>
      {editor &&
        shown === view &&
        [...byLine].flatMap(([line, here]) =>
          here
            .filter((call) => open.includes(openKey(call, line)))
            .map((call) => (
              <ZonePortal key={`${view.path}|${scope}|${openKey(call, line)}`} editor={editor} line={line}>
                <InlineCallee
                  call={call}
                  source={source}
                  ancestors={[scope]}
                  onClose={() => toggle([openKey(call, line)])}
                />
              </ZonePortal>
            )),
        )}
    </div>
  );
}
