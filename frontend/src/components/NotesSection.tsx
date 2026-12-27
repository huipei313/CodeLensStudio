import { type ChangeEvent, useState } from 'react';
import { api, download } from '../api';
import { baseName } from '../labels';
import type { Note, Place } from '../types';
import { Icon } from './Icon';
import { confirmAction, toast } from './Overlays';

interface Props {
  pid: string;
  notes: Note[];
  target: { file: string; function: string; line: number } | null;
  go: (place: Place) => void;
  onChange: (notes: Note[]) => void;
  onError: (message: string) => void;
}

export function NotesSection({ pid, notes, target, go, onChange, onError }: Props) {
  const [draft, setDraft] = useState('');
  const [everything, setEverything] = useState(false);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [message, setMessage] = useState('');
  const shown = everything ? notes : notes.filter((note) => note.file === target?.file);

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

  const add = async () => {
    if (target && draft.trim() && (await attempt(() => api.addNote(pid, { ...target, text: draft.trim() })))) {
      setDraft('');
      toast('笔记已添加');
    }
  };
  const save = async () => {
    if (editing?.text.trim() && (await attempt(() => api.updateNote(pid, editing.id, editing.text.trim())))) {
      setEditing(null);
    }
  };
  const load = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    await attempt(async () => {
      let document: unknown;
      try {
        document = JSON.parse(await file.text());
      } catch {
        throw new Error('不是有效的 JSON 文件。');
      }
      const result = await api.importNotes(pid, document);
      setMessage(`已载入 ${result.imported} 条，${result.unchanged} 条没有变化。`);
    });
  };

  return (
    <section className="section notes">
      <div className="section-head static">
        <span className="grow">读码笔记</span>
        <span className="count">{shown.length}</span>
      </div>
      <div className="pad">
        <textarea
          value={draft}
          rows={3}
          maxLength={20000}
          placeholder="记录这一行的理解或疑问"
          aria-label="新笔记"
          id="new-note"
          disabled={!target}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) void add();
          }}
        />
        <div className="note-actions">
          <span className="sub clip grow">
            {target && `${target.function ? `${target.function} · ` : ''}${baseName(target.file)}:${target.line}`}
          </span>
          <button type="button" className="button" disabled={!target || !draft.trim()} onClick={() => void add()}>
            添加笔记
          </button>
        </div>
      </div>
      {shown.map((note) => (
        <article className="note" key={note.id}>
          <div className="note-head">
            <button type="button" className="link clip grow" onClick={() => go({ file: note.file, line: note.line })}>
              {note.function ? `${note.function} · ` : ''}
              {baseName(note.file)}:{note.line}
            </button>
            <button
              type="button"
              className="icon-button"
              title="编辑"
              onClick={() => setEditing({ id: note.id, text: note.text })}
            >
              <Icon name="edit" size={14} />
            </button>
            <button
              type="button"
              className="icon-button"
              title="删除"
              onClick={() => {
                void confirmAction({
                  title: '删除笔记',
                  message: `“${note.text.slice(0, 80)}${note.text.length > 80 ? '…' : ''}”会被永久删除。`,
                  action: '删除',
                  danger: true,
                }).then((yes) => yes && attempt(() => api.deleteNote(pid, note.id)));
              }}
            >
              <Icon name="trash" size={14} />
            </button>
          </div>
          {editing?.id === note.id ? (
            <>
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
                <button type="button" className="text-button" onClick={() => setEditing(null)}>
                  取消
                </button>
                <button type="button" className="button" disabled={!editing.text.trim()} onClick={() => void save()}>
                  保存
                </button>
              </div>
            </>
          ) : (
            <p className="note-text">{note.text}</p>
          )}
        </article>
      ))}
      <div className="note-tools">
        <button type="button" className="text-button" onClick={() => setEverything(!everything)}>
          {everything ? '只看当前文件' : `查看全部 ${notes.length} 条`}
        </button>
        <span className="grow" />
        <label className="text-button file-button">
          载入 JSON
          <input type="file" accept="application/json,.json" onChange={(event) => void load(event)} />
        </label>
        <button type="button" className="text-button" onClick={() => download(api.reportUrl(pid))} title="导出笔记、手册锚点与安全审计">学习报告</button>
        <button type="button" className="text-button" onClick={() => download(api.exportNotesUrl(pid))}>
          导出 JSON
        </button>
      </div>
      {message && <p className="empty">{message}</p>}
    </section>
  );
}
