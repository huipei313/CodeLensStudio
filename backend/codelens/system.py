"""Desktop integration: about, storage, folder picker, file manager and quitting.

Everything that acts on the desktop is limited to the computer running the service.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from . import __version__, updater
from .errors import CodeLensError
from .paths import FROZEN
from .process import HIDDEN, clean_env
from .store import Store
from .workspace import Studio

PICKER_TIMEOUT = 600
# Reloading a page also closes it, so the service waits for a new one before it ends.
CLOSE_DELAY = 6.0

_PICKER = """
import json, sys, tkinter
from tkinter import filedialog
root = tkinter.Tk()
root.withdraw()
root.attributes("-topmost", True)
path = filedialog.askdirectory(parent=root, title=sys.argv[1], mustexist=True)
sys.stdout.buffer.write(json.dumps(path or "").encode())
"""

_STORAGE = (
    ("codelens.db", "项目、解析缓存与学习结果"),
    ("notes", "读码笔记"),
    ("manuals", "手册副本"),
    ("repos", "GitHub 克隆"),
    ("svd", "芯片寄存器定义"),
    ("assembly", "汇编结果缓存"),
    ("webview", "应用窗口数据"),
    ("logs", "运行日志"),
)


class Launch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str | None = Field(default=None, max_length=4000)


class Look(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dark: bool
    back: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    text: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    zoom: float = Field(ge=0.5, le=3)


class Reveal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(default="", max_length=4000)


class WindowControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["minimize", "maximize", "close"]


def _require_local(request: Request) -> None:
    if not request.state.local:
        raise CodeLensError("这个操作只能在服务所在电脑上使用。", 403)


def _usage(path: Path) -> tuple[int, int]:
    """Bytes and files below a path. Files can disappear while other requests run."""
    if path.is_file():
        related = [path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")]
        total = 0
        for p in related:
            try:
                if p.exists():
                    total += p.stat().st_size
            except OSError:
                continue
        return total, 1
    size = files = 0
    for folder, _, names in os.walk(path):
        for name in names:
            try:
                size += os.stat(os.path.join(folder, name)).st_size
                files += 1
            except OSError:
                continue
    return size, files


def _reveal(path: Path) -> None:
    if sys.platform != "win32":
        raise CodeLensError("当前系统不支持在文件管理器中显示。", 501)
    if not path.exists():
        raise CodeLensError("文件或目录已不存在。", 410)
    target = f'"{path}"' if path.is_dir() else f'/select,"{path}"'
    subprocess.Popen(f"explorer.exe {target}", env=clean_env())


def register(app: FastAPI, studio: Studio, store: Store) -> None:
    app.state.quit = None
    app.state.window = None
    app.state.launch_path = None
    app.state.ends_with_window = False
    app.state.stopping = lambda: False
    pages = 0
    closing: asyncio.Task | None = None
    picking = threading.Lock()
    helper = sys.platform == "win32" and not FROZEN and importlib.util.find_spec("tkinter") is not None

    def can_pick() -> bool:
        return app.state.window is not None or helper

    @app.get("/api/system")
    def system(request: Request) -> dict:
        local = request.state.local
        window = app.state.window
        return {
            "version": __version__,
            "local": local,
            "home": str(store.home) if local else "",
            "can_quit": local and app.state.quit is not None,
            "ends_with_window": local and app.state.ends_with_window and window is None,
            "native": local and window is not None,
            "frameless": bool(local and window is not None and getattr(window, "frameless", False)),
            "maximized": bool(local and window is not None and getattr(window, "is_maximized", lambda: False)()),
            "can_pick": local and can_pick(),
            "can_reveal": local and sys.platform == "win32",
        }

    @app.get("/api/system/storage")
    def storage(request: Request) -> list[dict]:
        _require_local(request)
        found = []
        for name, label in _STORAGE:
            size, files = _usage(store.home / name)
            found.append({"id": name, "label": label, "bytes": size, "files": files, "clearable": name == "assembly"})
        return found

    @app.delete("/api/system/storage/assembly")
    def clear_assembly(request: Request) -> dict:
        """Compile results are the only store that can be rebuilt offline at any time."""
        _require_local(request)
        removed = 0
        for path in (store.home / "assembly").glob("*.json"):
            try:
                path.unlink(missing_ok=True)
                removed += 1
            except OSError:
                continue
        return {"removed": removed}

    @app.post("/api/system/pick-directory")
    def pick_directory(request: Request) -> dict:
        _require_local(request)
        if not can_pick():
            raise CodeLensError("当前环境没有系统目录选择窗口，请直接输入路径。", 501)
        if not picking.acquire(blocking=False):
            raise CodeLensError("目录选择窗口已经打开，请先在其中选择或取消。", 409)
        title = "选择要阅读的项目目录"
        try:
            if window := app.state.window:
                return {"path": window.pick_folder(title)}
            result = subprocess.run(
                [sys.executable, "-I", "-c", _PICKER, title],
                capture_output=True,
                timeout=PICKER_TIMEOUT,
                check=True,
                env=clean_env(),
                creationflags=HIDDEN,
            )
            path = json.loads(result.stdout)
        except subprocess.TimeoutExpired:
            path = ""
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            raise CodeLensError("系统目录选择窗口没有打开，请直接输入路径。", 500) from error
        finally:
            picking.release()
        return {"path": os.path.normpath(path) if path else None}

    @app.post("/api/system/reveal", status_code=204)
    def reveal_home(request: Request) -> None:
        _require_local(request)
        _reveal(store.home)

    @app.post("/api/projects/{pid}/reveal", status_code=204)
    def reveal(pid: str, body: Reveal, request: Request) -> None:
        _require_local(request)
        workspace = studio.workspace(pid)
        if body.path and body.path not in workspace.graph.files:
            raise CodeLensError("文件不在项目的源文件列表中。", 404)
        _reveal((workspace.root / body.path) if body.path else workspace.root)

    async def end_if_unused() -> None:
        await asyncio.sleep(CLOSE_DELAY)
        if not pages and app.state.quit is not None:
            app.state.quit()

    @app.post("/api/system/activate")
    def activate(body: Launch, request: Request) -> dict:
        """A second start hands over to this service. Pages collect the folder with the next request."""
        _require_local(request)
        if body.path:
            app.state.launch_path = body.path
        window = app.state.window
        if window is not None:
            window.activate(notify=bool(body.path))
        return {"shown": window is not None}

    @app.post("/api/system/launch")
    def launch(request: Request) -> dict:
        """The folder the application was started with. Only one page gets it."""
        if not request.state.local:
            return {"path": None}
        path, app.state.launch_path = app.state.launch_path, None
        return {"path": path}

    @app.put("/api/system/window", status_code=204)
    def look(body: Look, request: Request) -> None:
        _require_local(request)
        if window := app.state.window:
            window.set_look(**body.model_dump())

    @app.post("/api/system/window/control")
    def window_control(body: WindowControl, request: Request) -> dict:
        _require_local(request)
        window = app.state.window
        if window is None or not hasattr(window, "control"):
            return {"maximized": False}
        return window.control(body.action)

    @app.get("/api/system/page")
    async def page(request: Request) -> StreamingResponse:
        """An open window holds this response. Losing the last one ends a desktop session.

        The dropped connection is the signal, because a browser that closes its last window
        discards requests the page sends at that moment.
        """
        _require_local(request)
        if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            raise CodeLensError("拒绝来自其他网站的请求。", 403)

        async def hold():
            nonlocal pages, closing
            pages += 1
            if closing is not None:
                closing.cancel()
                closing = None
            try:
                yield ": open\n\n"
                while not app.state.stopping() and not await request.is_disconnected():
                    await asyncio.sleep(0.5)
            finally:
                pages -= 1
                if not pages and app.state.ends_with_window and app.state.window is None:
                    closing = asyncio.create_task(end_if_unused())

        return StreamingResponse(hold(), media_type="text/event-stream")

    @app.post("/api/system/quit", status_code=202)
    def quit_service(request: Request) -> dict:
        _require_local(request)
        if app.state.quit is None:
            raise CodeLensError("当前由终端管理服务，请在启动它的终端按 Ctrl+C。", 409)
        app.state.quit()
        return {"stopping": True}

    updater.register(app, store, _reveal)
