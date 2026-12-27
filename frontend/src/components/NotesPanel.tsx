import { useMemo, useState } from 'react';
import { api, download } from '../api';
import { formatAge } from '../labels';
import type { Note, Place } from '../types';

interface Props {
  pid: string;
  notes: Note[];
  onOpen: (place: Place) => void;
}

/** Every note of the project, grouped by file. Editing happens next to the code. */
export function NotesPanel({ pid, notes, onOpen }: Props) {
  const [filter, setFilter] = useState('');
  const groups = useMemo(() => {
    const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
    const found = new Map<string, Note[]>();
    for (const note of notes) {
      const text = `${note.file} ${note.function} ${note.text}`.toLowerCase();
      if (words.every((word) => text.includes(word))) found.set(note.file, [...(found.get(note.file) ?? []), note]);
    }
    return [...found];
  }, [notes, filter]);
  if (notes.length === 0) {
    return <p className="empty">还没有笔记。打开一个文件，在右侧“上下文”里记录当前行的理解或疑问。</p>;
  }
  return (
    <>
      <div className="notes-tools">
        <input value={filter} placeholder="筛选笔记" aria-label="筛选笔记" onChange={(e) => setFilter(e.target.value)} />
        <button type="button" className="button" onClick={() => download(api.reportUrl(pid))} title="导出笔记、手册锚点与安全审计">导出报告</button>
      </div>
      <div className="scroll">
        {groups.length === 0 && <p className="empty">没有匹配的笔记。</p>}
        {groups.map(([file, items]) => (
          <section key={file}>
            <h3 className="group"><span className="clip">{file}</span><span>{items.length}</span></h3>
            {items.map((note) => (
              <button type="button" className="row note-row" key={note.id} onClick={() => onOpen({ file, line: note.line })}>
                <span className="count">{note.line}</span>
                <span className="grow">
                  <span className="note-excerpt">{note.text}</span>
                  <span className="sub clip">
                    {note.function && `${note.function}，`}{formatAge(note.updated)}
                  </span>
                </span>
              </button>
            ))}
          </section>
        ))}
      </div>
    </>
  );
}
