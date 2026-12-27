"""Uploaded manuals, page text index and source-line anchors."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Annotated

import pymupdf as pdf
from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .errors import CodeLensError
from .store import Store
from .workspace import Studio

_MAX_FILE = 256 * 1024 * 1024
_MAX_RESULTS = 100
# PyMuPDF forbids concurrent calls even for different documents.
_pdf_lock = threading.RLock()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS manuals (
    pid TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
    pages INTEGER NOT NULL, searchable INTEGER NOT NULL,
    PRIMARY KEY(pid,id)
);
CREATE TABLE IF NOT EXISTS manual_pages (
    pid TEXT NOT NULL, manual TEXT NOT NULL, page INTEGER NOT NULL, text TEXT NOT NULL,
    PRIMARY KEY(pid,manual,page)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS anchors (
    id TEXT PRIMARY KEY, pid TEXT NOT NULL, manual TEXT NOT NULL, page INTEGER NOT NULL,
    rect TEXT, excerpt TEXT NOT NULL, file TEXT NOT NULL, line INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS anchors_project ON anchors(pid,manual,page);
"""

Coord = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Pin(BaseModel):
    manual: str
    page: int = Field(ge=1)
    rect: tuple[Coord, Coord, Coord, Coord] | None = None
    file: str
    line: int = Field(ge=1)
    excerpt: str = Field(default="", max_length=1000)


def _index(path: Path) -> list[str]:
    try:
        # A failed file-backed open can hold a Windows handle until the traceback is collected.
        with pdf.open(stream=path.read_bytes(), filetype="pdf") as doc:
            if not doc.is_pdf or doc.needs_pass or not doc.page_count:
                raise CodeLensError("请选择已解密且包含页面的 PDF 手册。")
            pages = []
            length = 0
            for page in doc:
                text = page.get_text("text", flags=pdf.TEXTFLAGS_SEARCH)
                length += len(text)
                if length > 80_000_000:
                    raise CodeLensError("手册文字过多，请按章节拆分后挂载。", 413)
                pages.append(" ".join(text.split()))
            return pages
    except (ValueError, RuntimeError, OSError) as error:
        raise CodeLensError("无法解析 PDF，请检查文件是否完整或已加密。") from error


def _normalised(page: pdf.Page, box: pdf.Rect) -> list[float]:
    rect = box * page.rotation_matrix
    w, h = page.rect.width or 1.0, page.rect.height or 1.0
    return [max(0, min(1, v)) for v in (rect.x0 / w, rect.y0 / h, rect.x1 / w, rect.y1 / h)]


def _extract(page: pdf.Page, rect: tuple[float, ...]) -> str:
    x0, y0, x1, y1 = rect
    w, h = page.rect.width or 1.0, page.rect.height or 1.0
    box = pdf.Rect(x0 * w, y0 * h, x1 * w, y1 * h) * page.derotation_matrix
    return " ".join(page.get_textbox(box).split())[:1000]


def register(app: FastAPI, studio: Studio, store: Store) -> None:
    prefix = "/api/projects/{pid}/manuals"
    folder = store.home / "manuals"
    folder.mkdir(exist_ok=True)
    with store.transaction() as db:
        db.executescript(_SCHEMA)

    def document(pid: str, mid: str) -> tuple[Path, int]:
        studio.workspace(pid)
        with store.transaction() as db:
            item = db.execute("SELECT pages,id FROM manuals WHERE pid=? AND id=?", (pid, mid)).fetchone()
        if item:
            path = folder / f"{pid}-{item['id']}.pdf"
            if path.is_file() and not path.is_symlink():
                return path, item["pages"]
        raise CodeLensError("当前项目未挂载该手册，或手册缓存已被移除。", 404)

    @app.get(prefix)
    def library(pid: str) -> dict:
        studio.workspace(pid)
        with store.transaction() as db:
            items = db.execute(
                "SELECT id,name,pages,searchable FROM manuals WHERE pid=? ORDER BY rowid", (pid,)
            )
            pins = db.execute(
                "SELECT id,manual,page,rect,excerpt,file,line FROM anchors WHERE pid=? ORDER BY file,line,page",
                (pid,),
            )
            return {
                "manuals": [dict(row) for row in items],
                "anchors": [{**dict(row), "rect": json.loads(row["rect"])} for row in pins],
            }

    def attach(pid: str, name: str, path: Path, digest: str) -> dict:
        destination = folder / f"{pid}-{digest}.pdf"
        with _pdf_lock:
            with store.transaction() as db:
                item = db.execute(
                    "SELECT id,name,pages,searchable FROM manuals WHERE pid=? AND id=?", (pid, digest)
                ).fetchone()
                if item and destination.is_file():
                    return dict(item)
            pages = _index(path)
            searchable = sum(bool(text) for text in pages)
            with store.transaction() as db:
                store.project(pid)
                path.replace(destination)
                db.execute(
                    "INSERT OR REPLACE INTO manuals VALUES (?,?,?,?,?)",
                    (pid, digest, name, len(pages), searchable),
                )
                db.executemany(
                    "INSERT OR REPLACE INTO manual_pages VALUES (?,?,?,?)",
                    ((pid, digest, i, text) for i, text in enumerate(pages, 1)),
                )
        return {"id": digest, "name": name, "pages": len(pages), "searchable": searchable}

    @app.post(prefix, status_code=201)
    async def upload(
        pid: str, request: Request, name: Annotated[str, Query(min_length=1, max_length=255)]
    ) -> dict:
        studio.workspace(pid)
        name = re.split(r"[/\\]", name)[-1]
        if not name.lower().endswith(".pdf"):
            raise CodeLensError("请选择 .pdf 文件。")
        digest = hashlib.sha256()
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            path = Path(temp) / "manual.pdf"
            with path.open("wb") as stream:
                async for chunk in request.stream():
                    if stream.tell() + len(chunk) > _MAX_FILE:
                        raise CodeLensError("每份手册不能超过 256 MiB。", 413)
                    digest.update(chunk)
                    stream.write(chunk)
            with path.open("rb") as stream:
                if b"%PDF-" not in stream.read(1024):
                    raise CodeLensError("没有找到有效的 PDF 文件头。")
            return await run_in_threadpool(attach, pid, name, path, digest.hexdigest())

    @app.get(prefix + "/{mid}/content")
    def content(pid: str, mid: str) -> FileResponse:
        path, _ = document(pid, mid)
        return FileResponse(
            path,
            media_type="application/pdf",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get(prefix + "/{mid}/search")
    def search(
        pid: str,
        mid: str,
        q: Annotated[str, Query(min_length=1, max_length=200)],
        start: int = Query(1, ge=1, le=1_000_000),
    ) -> dict:
        query = " ".join(q.split())
        if not query:
            raise CodeLensError("请输入搜索词。")
        with _pdf_lock:
            path, _ = document(pid, mid)
            with store.transaction() as db:
                candidates = db.execute(
                    "SELECT page,text FROM manual_pages WHERE pid=? AND manual=? AND page>=? AND instr(lower(text),lower(?))>0 ORDER BY page LIMIT ?",
                    (pid, mid, start, query, _MAX_RESULTS + 1),
                ).fetchall()
            results = []
            try:
                with pdf.open(str(path)) as doc:
                    for row in candidates[:_MAX_RESULTS]:
                        page = doc[row["page"] - 1]
                        text = row["text"]
                        pos = text.lower().find(query.lower())
                        boxes = page.search_for(query)
                        results.append(
                            {
                                "page": row["page"],
                                "snippet": text[max(0, pos - 36) : pos + len(query) + 55],
                                "rects": [_normalised(page, rect) for rect in boxes[:200]],
                            }
                        )
            except (ValueError, RuntimeError, OSError) as error:
                raise CodeLensError("无法读取 PDF 手册页面。") from error
            return {
                "results": results,
                "next": candidates[-1]["page"] if len(candidates) > _MAX_RESULTS else None,
            }

    @app.post(prefix + "/anchors", status_code=201)
    def link(pid: str, body: Pin) -> dict:
        source = studio.workspace(pid).facts.get(body.file)
        if not source or body.line > source["lines"]:
            raise CodeLensError("请在当前项目中选择有效的源码行。")
        if body.rect and (body.rect[0] >= body.rect[2] or body.rect[1] >= body.rect[3]):
            raise CodeLensError("请在手册上框选有效区域。")
        with _pdf_lock:
            path, pages = document(pid, body.manual)
            if body.page > pages:
                raise CodeLensError("页码超出手册范围。")
            excerpt = body.excerpt.strip()
            if body.rect and not excerpt:
                try:
                    with pdf.open(str(path)) as doc:
                        excerpt = _extract(doc[body.page - 1], body.rect)
                except (ValueError, RuntimeError, OSError) as error:
                    raise CodeLensError("无法读取 PDF 手册页面。") from error
            key = uuid.uuid4().hex
            with store.transaction() as db:
                db.execute(
                    "INSERT INTO anchors VALUES (?,?,?,?,?,?,?,?)",
                    (key, pid, body.manual, body.page, json.dumps(body.rect), excerpt, body.file, body.line),
                )
        return {"id": key, **body.model_dump(), "excerpt": excerpt}

    @app.delete(prefix + "/anchors/{key}", status_code=204)
    def unlink(pid: str, key: str) -> None:
        studio.workspace(pid)
        with store.transaction() as db:
            if not db.execute("DELETE FROM anchors WHERE pid=? AND id=?", (pid, key)).rowcount:
                raise CodeLensError("锚点不存在。", 404)

    @app.delete(prefix + "/{mid}", status_code=204)
    def detach(pid: str, mid: str) -> None:
        with _pdf_lock:
            path, _ = document(pid, mid)
            with store.transaction() as db:
                db.execute("DELETE FROM anchors WHERE pid=? AND manual=?", (pid, mid))
                db.execute("DELETE FROM manual_pages WHERE pid=? AND manual=?", (pid, mid))
                db.execute("DELETE FROM manuals WHERE pid=? AND id=?", (pid, mid))
                try:
                    path.unlink(missing_ok=True)
                except OSError as error:
                    raise CodeLensError("手册文件正在使用，请稍后重试。", 409) from error
