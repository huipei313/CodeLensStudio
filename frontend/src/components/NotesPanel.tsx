import { useMemo, useState } from 'react';
import { api, download } from '../api';
import { formatAge } from '../labels';
import type { Note, Place } from '../types';
import { Icon } from './Icon';
import { confirmAction } from './Overlays';

interface Props {
  pid: string;
  notes: Note[];
  onOpen: (place: Place) => void;
  onChange: (notes: Note[]) => void;
  onError: (message: string) => void;
}

/** Every note of the project, grouped by file, with inline edit and delete actions. */
export function NotesPanel({ pid, notes, onOpen, onChange, onError }: Props) {
  const [filter, setFilter] = useState('');
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const groups = useMemo(() => {
    const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
    const found = new Map<string, Note[]>();
    for (const note of notes) {
      const text = `${note.file} ${note.function} ${note.text}`.toLowerCase();
      if (words.every((word) => text.includes(word))) found.set(note.file, [...(found.get(note.file) ?? []), note]);
    }
    return [...found];
  }, [notes, filter]);

  const attempt = async (work: () => Promise<unknown>) => {
    try {
      await work();
      onChange(await api.notes(pid));
      return true;
    } catch (error) {
      onError((error as Error).message);
      return false;
    }
  };

  const save = async () => {
    if (editing?.text.trim() && (await attempt(() => api.updateNote(pid, editing.id, editing.text.trim())))) {
      setEditing(null);
    }
  };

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
            {items.map((note) =>
              editing?.id === note.id ? (
                <div key={note.id} className="note note-panel-edit">
                  <textarea
                    value={editing.text}
                    rows={3}
                    maxLength={20000}
                    aria-label="编辑笔记"
                    autoFocus
                    onChange={(event) => setEditing({ id: note.id, text: event.target.value })}
                  />
                  <div className="note-actions">
                    <span className="grow" />
                    <button type="button" className="text-button" onClick={() => setEditing(null)}>取消</button>
                    <button type="button" className="button" disabled={!editing.text.trim()} onClick={() => void save()}>保存</button>
                  </div>
                </div>
              ) : (
                <div className="note-item" key={note.id}>
                  <button type="button" className="row note-row grow" onClick={() => onOpen({ file, line: note.line })}>
                    <span className="count">{note.line}</span>
                    <span className="grow">
                      <span className="note-excerpt">{note.text}</span>
                      <span className="sub clip">
                        {note.function && `${note.function}，`}{formatAge(note.updated)}
                      </span>
                    </span>
                  </button>
                  <div className="note-row-actions">
                    <button
                      type="button"
                      className="icon-button"
                      title="编辑笔记"
                      aria-label="编辑笔记"
                      onClick={() => setEditing({ id: note.id, text: note.text })}
                    >
                      <Icon name="edit" size={13} />
                    </button>
                    <button
                      type="button"
                      className="icon-button"
                      title="删除笔记"
                      aria-label="删除笔记"
                      onClick={() => {
                        void confirmAction({
                          title: '删除笔记',
                          message: `“${note.text.slice(0, 80)}${note.text.length > 80 ? '…' : ''}”会被永久删除。`,
                          action: '删除',
                          danger: true,
                        }).then((yes) => yes && attempt(() => api.deleteNote(pid, note.id)));
                      }}
                    >
                      <Icon name="trash" size={13} />
                    </button>
                  </div>
                </div>
              ),
            )}
          </section>
        ))}
      </div>
    </>
  );
}
