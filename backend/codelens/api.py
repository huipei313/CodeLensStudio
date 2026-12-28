"""HTTP API and single-port static hosting."""

from __future__ import annotations

import mimetypes
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, access, compiler, lessons, manuals, memory, report, svd, system, text_search, views
from .errors import CodeLensError
from .noise import NoiseSettingsError
from .paths import FRONTEND
from .slicer import DEFAULT_DEPTH, build_slice
from .store import MAX_NOTE_LENGTH, Store
from .workspace import Studio

DEFAULT_DIST = FRONTEND

# Windows takes these types from the registry, where other software sometimes maps .js to text/plain.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("text/css", ".css")

_MISSING_FRONTEND = """<!doctype html><meta charset="utf-8"><title>CodeLens Studio</title>
<body style="font:15px/1.7 system-ui;margin:15vh auto;max-width:34em">
<h1 style="font-size:20px">前端尚未构建</h1>
<p>在仓库的 <code>frontend</code> 目录运行 <code>npm install</code> 和 <code>npm run build</code>，然后刷新本页。</p>
<p>接口已经可用，文档在 <a href="/docs">/docs</a>。</p>"""


class LocalImport(BaseModel):
    path: str = Field(max_length=4000)


class GithubImport(BaseModel):
    url: str = Field(max_length=500)
    refresh: bool = False


class NoiseUpdate(BaseModel):
    hidden_categories: list[str]
    disabled_rules: list[str] = []
    custom_rules: list[dict] = []


class NoteCreate(BaseModel):
    file: str
    function: str = ""
    line: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=MAX_NOTE_LENGTH)


class NoteUpdate(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_NOTE_LENGTH)


def create_app(
    home: Path | None = None,
    dist: Path | None = None,
    *,
    access_token: str | None = None,
    control_token: str | None = None,
) -> FastAPI:
    store = Store(home)
    studio = Studio(store)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        store.close()

    app = FastAPI(title="CodeLens Studio", version=__version__, lifespan=lifespan)
    app.state.studio = studio
    app.add_middleware(GZipMiddleware, minimum_size=2048)

    access.register(app, access_token, control_token=control_token)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError):
        # FastAPI's default error includes the original input, which may contain credentials.
        return JSONResponse({"detail": "参数格式或范围有误，请检查输入。"}, status_code=422)

    @app.exception_handler(CodeLensError)
    async def known_error(_request: Request, error: CodeLensError):
        return JSONResponse({"detail": error.message}, status_code=error.status)

    @app.exception_handler(NoiseSettingsError)
    async def noise_error(_request: Request, error: NoiseSettingsError):
        return JSONResponse({"detail": str(error)}, status_code=400)

    # ---- service and importing ---------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/api/fs")
    def browse(path: str = "") -> dict:
        """List sub-directories so a project folder can be picked. File names are not exposed."""
        if not path:
            roots = os.listdrives() if sys.platform == "win32" else ["/"]
            home_dir = Path.home()
            return {
                "path": "",
                "parent": None,
                "dirs": [{"name": "用户目录", "path": str(home_dir)}, *({"name": r, "path": r} for r in roots)],
            }
        current = Path(path)
        if not current.is_absolute() or not current.is_dir():
            raise CodeLensError(f"目录不存在：{path}", 404)
        try:
            with os.scandir(current) as iterator:
                found = [e for e in iterator if not e.name.startswith((".", "$")) and _is_dir(e)]
        except OSError as error:
            raise CodeLensError(f"没有权限读取该目录：{path}", 403) from error
        parent = "" if current.parent == current else str(current.parent)
        dirs = [{"name": e.name, "path": e.path} for e in sorted(found, key=lambda e: e.name.lower())]
        return {"path": str(current), "parent": parent, "dirs": dirs}

    @app.get("/api/projects")
    def projects() -> list[dict]:
        return [
            {**{k: v for k, v in p.items() if k != "settings"}, "loaded": p["id"] in studio.workspaces}
            for p in store.projects()
        ]

    @app.post("/api/projects/local", status_code=202)
    def import_local(body: LocalImport) -> dict:
        return studio.import_local(body.path).as_dict()

    @app.post("/api/projects/github", status_code=202)
    def import_github(body: GithubImport) -> dict:
        return studio.import_github(body.url, body.refresh).as_dict()

    @app.post("/api/projects/{pid}/open", status_code=202)
    def reopen(pid: str, refresh: bool = False) -> dict:
        return studio.reopen(pid, refresh).as_dict()

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict:
        return studio.job(job_id).as_dict()

    @app.delete("/api/projects/{pid}", status_code=204)
    def delete_project(pid: str) -> None:
        studio.delete(pid)

    # ---- analysis ----------------------------------------------------------------------------------

    @app.get("/api/projects/{pid}")
    def project(pid: str) -> dict:
        return views.overview(studio.workspace(pid))

    @app.get("/api/projects/{pid}/tree")
    def tree(pid: str) -> dict:
        return views.tree(studio.workspace(pid))

    @app.get("/api/projects/{pid}/file")
    def file(pid: str, path: str) -> dict:
        return views.file_view(studio.workspace(pid), path)

    @app.get("/api/projects/{pid}/includes")
    def includes(pid: str) -> dict:
        return views.includes_graph(studio.workspace(pid))

    @app.get("/api/projects/{pid}/function")
    def function(pid: str, id: str) -> dict:
        return views.function_view(studio.workspace(pid), id)

    @app.get("/api/projects/{pid}/variable")
    def variable(pid: str, id: str) -> dict:
        return views.variable_view(studio.workspace(pid), id)

    @app.get("/api/projects/{pid}/slice")
    def execution_slice(
        pid: str,
        function: str,
        depth: Annotated[int, Query(ge=1, le=20)] = DEFAULT_DEPTH,
        expand: Annotated[list[str] | None, Query()] = None,
    ) -> dict:
        workspace = studio.workspace(pid)
        views.get_function(workspace.graph, function)
        return build_slice(workspace.graph, function, workspace.hidden, depth, expand=frozenset(expand or ()))

    @app.get("/api/projects/{pid}/audit")
    def audit(pid: str) -> dict:
        return studio.workspace(pid).audit()

    @app.get("/api/projects/{pid}/search")
    def search(pid: str, q: Annotated[str, Query(max_length=200)]) -> list[dict]:
        return views.search(studio.workspace(pid), q)

    @app.get("/api/projects/{pid}/text")
    def full_text(
        pid: str,
        q: Annotated[str, Query(max_length=300)],
        regex: bool = False,
        case: bool = False,
        word: bool = False,
        include: Annotated[str, Query(max_length=300)] = "",
    ) -> dict:
        workspace = studio.workspace(pid)
        noise, hidden = workspace.graph.file_noise, workspace.hidden
        visible = [p for p in workspace.graph.files if not (noise[p] and noise[p].category in hidden)]
        paths = sorted((p for p in visible if text_search.matches_filter(p, include)), key=str.lower)
        found = text_search.search(str(workspace.root), paths, q, regex=regex, case=case, word=word)
        return {**found, "hidden_files": len(workspace.graph.files) - len(visible)}

    @app.put("/api/projects/{pid}/noise")
    def update_noise(pid: str, body: NoiseUpdate) -> dict:
        studio.update_settings(pid, body.model_dump())
        return views.overview(studio.workspace(pid))

    # ---- notes -------------------------------------------------------------------------------------

    @app.get("/api/projects/{pid}/notes")
    def notes(pid: str) -> list[dict]:
        store.project(pid)
        return store.notes(pid)

    @app.post("/api/projects/{pid}/notes", status_code=201)
    def add_note(pid: str, body: NoteCreate) -> dict:
        if body.file not in studio.workspace(pid).graph.files:
            raise CodeLensError("文件不在项目的源文件列表中。", 404)
        return store.add_note(pid, body.file, body.function, body.line, body.text)

    @app.put("/api/projects/{pid}/notes/{note_id}")
    def update_note(pid: str, note_id: str, body: NoteUpdate) -> dict:
        store.project(pid)
        return store.update_note(pid, note_id, body.text)

    @app.delete("/api/projects/{pid}/notes/{note_id}", status_code=204)
    def delete_note(pid: str, note_id: str) -> None:
        store.project(pid)
        store.delete_note(pid, note_id)

    @app.get("/api/projects/{pid}/notes/export")
    def export_notes(pid: str) -> Response:
        project = store.project(pid)
        document = {"format": "codelens-notes", "version": 1, "notes": store.notes(pid)}
        return JSONResponse(document, headers=views.attachment(project, "读码笔记.json"))

    @app.post("/api/projects/{pid}/notes/import")
    def import_notes(pid: str, document: dict) -> dict:
        store.project(pid)
        return store.import_notes(pid, document)

    compiler.register(app, studio, store)
    memory.register(app, studio, store)
    manuals.register(app, studio, store)
    svd.register(app, studio, store)
    lessons.register(app, studio, store)
    report.register(app, studio, store)
    system.register(app, studio, store)

    # ---- frontend ----------------------------------------------------------------------------------

    @app.get("/api/{rest:path}", include_in_schema=False)
    def unknown_api(rest: str) -> None:
        raise CodeLensError(f"接口不存在：/api/{rest}", 404)

    static = dist or DEFAULT_DIST
    if (static / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static, html=True), name="frontend")
    else:

        @app.get("/", include_in_schema=False)
        def missing_frontend() -> HTMLResponse:
            return HTMLResponse(_MISSING_FRONTEND)

    return app


def _is_dir(entry: os.DirEntry) -> bool:
    try:
        return entry.is_dir()
    except OSError:
        return False
