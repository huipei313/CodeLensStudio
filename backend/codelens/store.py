"""Persistent state: SQLite for projects and cached facts, JSON files for reading notes.

Everything lives under CODELENS_HOME. Opened project directories are never written to.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import threading
import time
import uuid
import zlib
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .errors import CodeLensError
from .parsing import PARSER_VERSION

MAX_NOTE_LENGTH = 20_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    root TEXT NOT NULL,
    kind TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT '',
    revision TEXT NOT NULL DEFAULT '',
    settings TEXT NOT NULL DEFAULT '',
    opened_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    project_id TEXT NOT NULL,
    path TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    hash TEXT NOT NULL,
    language TEXT NOT NULL,
    PRIMARY KEY (project_id, path)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS facts (
    hash TEXT NOT NULL,
    language TEXT NOT NULL,
    version INTEGER NOT NULL,
    data BLOB NOT NULL,
    PRIMARY KEY (hash, language)
);
"""


def default_home() -> Path:
    configured = os.environ.get("CODELENS_HOME")
    return Path(configured) if configured else Path.home() / ".codelens-studio"


def project_id(root: str) -> str:
    return hashlib.sha1(os.path.normcase(os.path.abspath(root)).encode("utf-8", "surrogatepass")).hexdigest()[:12]


def pack(facts: dict) -> bytes:
    return zlib.compress(json.dumps(facts, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 3)


def unpack(blob: bytes) -> dict:
    return json.loads(zlib.decompress(blob))


class Store:
    def __init__(self, home: Path | None = None):
        self.home = Path(home or default_home()).absolute()
        self.repos = self.home / "repos"
        self.notes_dir = self.home / "notes"
        self.repos.mkdir(parents=True, exist_ok=True)
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._notes_lock = threading.RLock()
        self._db = sqlite3.connect(self.home / "codelens.db", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.execute("PRAGMA temp_store=MEMORY")
            self._db.execute("PRAGMA cache_size=-32000")
            self._db.execute("PRAGMA mmap_size=268435456")
            self._db.executescript(_SCHEMA)
            self._db.execute("DELETE FROM facts WHERE version != ?", (PARSER_VERSION,))

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._db:
            yield self._db

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- projects --------------------------------------------------------------------------------

    def projects(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM projects ORDER BY opened_at DESC").fetchall()
        return [self._project(row) for row in rows]

    def project(self, pid: str) -> dict:
        with self._lock:
            row = self._db.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
        if row is None:
            raise CodeLensError("项目不存在，可能已从列表移除。", 404)
        return self._project(row)

    @staticmethod
    def _project(row: sqlite3.Row) -> dict:
        record = dict(row)
        record["settings"] = json.loads(record["settings"]) if record["settings"] else None
        return record

    def save_project(self, name: str, root: str, kind: str, origin: str = "", revision: str = "") -> dict:
        pid = project_id(root)
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO projects (id, name, root, kind, origin, revision, opened_at) VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(id) DO UPDATE SET origin = excluded.origin, revision = excluded.revision,"
                " opened_at = excluded.opened_at",
                (pid, name, root, kind, origin, revision, time.time()),
            )
        return self.project(pid)

    def touch_project(self, pid: str) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE projects SET opened_at = ? WHERE id = ?", (time.time(), pid))

    def save_settings(self, pid: str, settings: dict) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE projects SET settings = ? WHERE id = ?", (json.dumps(settings), pid))

    def delete_project(self, pid: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM projects WHERE id = ?", (pid,))
            self._db.execute("DELETE FROM files WHERE project_id = ?", (pid,))
            self._db.execute("DELETE FROM facts WHERE hash NOT IN (SELECT hash FROM files)")

    # ---- file index and facts --------------------------------------------------------------------

    def file_index(self, pid: str) -> dict[str, dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM files WHERE project_id = ?", (pid,)).fetchall()
        return {row["path"]: dict(row) for row in rows}

    def replace_file_index(self, pid: str, rows: Iterable[tuple[str, int, int, str, str]]) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM files WHERE project_id = ?", (pid,))
            self._db.executemany("INSERT INTO files VALUES (?,?,?,?,?,?)", ((pid, *row) for row in rows))

    def load_facts(self, digest: str, language: str) -> bytes | None:
        with self._lock:
            row = self._db.execute(
                "SELECT data FROM facts WHERE hash = ? AND language = ? AND version = ?",
                (digest, language, PARSER_VERSION),
            ).fetchone()
        return row["data"] if row else None

    def save_facts(self, rows: Iterable[tuple[str, str, bytes]]) -> None:
        with self._lock, self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO facts VALUES (?,?,?,?)",
                ((digest, language, PARSER_VERSION, data) for digest, language, data in rows),
            )

    # ---- notes -----------------------------------------------------------------------------------

    def _notes_file(self, pid: str) -> Path:
        return self.notes_dir / f"{pid}.json"

    def notes(self, pid: str) -> list[dict]:
        with self._notes_lock:
            path = self._notes_file(pid)
            if not path.exists():
                return []
            try:
                return json.loads(path.read_text(encoding="utf-8"))["notes"]
            except (ValueError, KeyError, TypeError) as error:
                raise CodeLensError(f"笔记文件已损坏，未做任何改动：{path.name}", 500) from error

    def _write_notes(self, pid: str, notes: list[dict]) -> None:
        notes.sort(key=lambda n: (n["file"], n["line"], n["created"]))
        path = self._notes_file(pid)
        temporary = path.with_suffix(".tmp")
        document = {"format": "codelens-notes", "version": 1, "notes": notes}
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    def add_note(self, pid: str, file: str, function: str, line: int, text: str) -> dict:
        now = time.time()
        note = {
            "id": uuid.uuid4().hex[:12],
            "file": file,
            "function": function,
            "line": line,
            "text": text,
            "created": now,
            "updated": now,
        }
        with self._notes_lock:
            self._write_notes(pid, [*self.notes(pid), note])
        return note

    def update_note(self, pid: str, note_id: str, text: str) -> dict:
        with self._notes_lock:
            notes = self.notes(pid)
            for note in notes:
                if note["id"] == note_id:
                    note.update(text=text, updated=time.time())
                    self._write_notes(pid, notes)
                    return note
        raise CodeLensError("笔记不存在。", 404)

    def delete_note(self, pid: str, note_id: str) -> None:
        with self._notes_lock:
            notes = self.notes(pid)
            kept = [n for n in notes if n["id"] != note_id]
            if len(kept) == len(notes):
                raise CodeLensError("笔记不存在。", 404)
            self._write_notes(pid, kept)

    def import_notes(self, pid: str, document: object) -> dict:
        """Merge notes from an exported document; for the same id the most recently updated one wins."""
        items = document.get("notes") if isinstance(document, dict) else None
        if not isinstance(items, list):
            raise CodeLensError("不是有效的笔记文件：缺少 notes 列表。")
        if len(items) > 10_000:
            raise CodeLensError("单次导入的笔记不能超过 10000 条。")
        incoming = [_clean_note(item, index) for index, item in enumerate(items)]
        with self._notes_lock:
            merged = {n["id"]: n for n in self.notes(pid)}
            changed = 0
            for note in incoming:
                current = merged.get(note["id"])
                if current is None or note["updated"] > current["updated"]:
                    merged[note["id"]] = note
                    changed += 1
            self._write_notes(pid, list(merged.values()))
        return {"imported": changed, "unchanged": len(incoming) - changed, "total": len(merged)}


def _clean_note(item: object, index: int) -> dict:
    if not isinstance(item, dict):
        raise CodeLensError(f"第 {index + 1} 条笔记格式有误，未导入任何内容。")
    for required in ("file", "line", "text"):
        if required not in item:
            raise CodeLensError(f"第 {index + 1} 条笔记缺少必要字段（{required}），未导入任何内容。")
    now = time.time()
    try:
        raw_id = item.get("id")
        note_id = str(raw_id).strip()[:64] if raw_id is not None and str(raw_id).strip() else uuid.uuid4().hex[:12]
        note = {
            "id": note_id,
            "file": str(item["file"]),
            "function": str(item.get("function", "")),
            "line": int(item["line"]),
            "text": str(item["text"])[:MAX_NOTE_LENGTH],
            "created": float(item.get("created", now)),
            "updated": float(item.get("updated", now)),
        }
    except (TypeError, ValueError) as error:
        raise CodeLensError(f"第 {index + 1} 条笔记字段类型无效，未导入任何内容。") from error
    if not (math.isfinite(note["created"]) and math.isfinite(note["updated"])):
        raise CodeLensError(f"第 {index + 1} 条笔记的时间戳无效，未导入任何内容。")
    if note["line"] < 1 or not note["id"] or not note["file"]:
        raise CodeLensError(f"第 {index + 1} 条笔记的位置无效，未导入任何内容。")
    return note
