"""The native application window, a WebView2 page in a frame of its own."""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import math
import multiprocessing
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

from .paths import ICON

TITLE = "CodeLens Studio"
MIN_SIZE = (720, 480)
ZOOM = (0.7, 2.0)
# Commands of the browser's own context menu that make sense in an application.
_MENU = {"undo", "redo", "cut", "copy", "paste", "pasteAndMatchStyle", "selectAll"}
_RUNTIME = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_RUNTIME_MAJOR = 120  # older engines lack features the interface uses
_NET_462 = 394802

_SPLASH = """<!doctype html><meta charset="utf-8"><style>
*{{box-sizing:border-box}}
html,body{{height:100%;margin:0;background:{back};color:{text};font:13px 'Segoe UI Variable Text','Segoe UI','Microsoft YaHei UI',sans-serif;user-select:none;-webkit-user-select:none;cursor:default;overflow:hidden}}
body{{display:grid;place-content:center}}
.card{{display:grid;justify-items:center;gap:12px;width:280px;padding:28px 24px 24px;border:1px solid #8884;border-radius:6px;background:rgba(128,128,128,0.06)}}
strong{{font-size:15px;font-weight:600;letter-spacing:0.01em}}
p{{margin:0;font-size:12px;opacity:0.72}}
.bar{{position:relative;width:100%;height:3px;border-radius:2px;background:rgba(128,128,128,0.2);overflow:hidden;margin-top:4px}}
.bar::after{{content:'';position:absolute;inset:0 auto 0 0;width:40%;border-radius:2px;background:#4a86ad;animation:slide 1.2s ease-in-out infinite}}
@keyframes slide{{0%{{transform:translateX(-110%)}}100%{{transform:translateX(260%)}}}}
</style><div class="card"><img src="data:image/x-icon;base64,{icon}" width="48" height="48" alt=""><strong>CodeLens Studio</strong><p>{message}</p><div class="bar"></div></div>"""

log = logging.getLogger(__name__)


def available() -> bool:
    """Whether this computer has the WebView2 runtime and the .NET Framework that hosts it."""
    if sys.platform != "win32":
        return False
    import importlib.util
    import winreg

    def read(root: int, path: str, name: str):
        try:
            with winreg.OpenKey(root, path) as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None

    def parse_major(value) -> int:
        match = re.match(r"\d+", str(value or ""))
        return int(match[0]) if match else 0

    machine, user = winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER
    candidates = (
        read(machine, rf"SOFTWARE\WOW6432Node\{_RUNTIME}", "pv"),
        read(machine, rf"SOFTWARE\{_RUNTIME}", "pv"),
        read(user, rf"SOFTWARE\{_RUNTIME}", "pv"),
    )
    framework = read(machine, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full", "Release") or 0
    return (
        any(parse_major(v) >= _RUNTIME_MAJOR for v in candidates)
        and framework >= _NET_462
        and importlib.util.find_spec("webview") is not None
    )


def _on_a_screen(x: int, y: int, width: int, height: int) -> bool:
    """A monitor can be gone since the last run. The title bar has to stay within reach."""
    title_bar = wintypes.RECT(x + 80, y + 4, x + max(width - 160, 81), y + 28)
    monitor_from_rect = ctypes.windll.user32.MonitorFromRect
    monitor_from_rect.restype = wintypes.HMONITOR
    return bool(monitor_from_rect(ctypes.byref(title_bar), 0))


def _colour(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError(f"invalid colour: {value!r}")
    red, green, blue = (int(value[i : i + 2], 16) for i in (1, 3, 5))
    return red | green << 8 | blue << 16


class DesktopWindow:
    def __init__(self, home: Path):
        self._home = home
        self._file = home / "window.json"
        self._lock = threading.Lock()
        self._window = None
        self.broken = False
        self._crashed = -60.0
        self._look = {"dark": True, "back": "#14181c", "text": "#d5dce2", "zoom": 1.0}
        self._bounds: dict = {}
        try:
            saved = json.loads(self._file.read_text(encoding="utf-8"))
            look = {"dark": saved["dark"] is True, "back": saved["back"], "text": saved["text"]}
            _colour(look["back"]), _colour(look["text"])
            look["zoom"] = min(max(float(saved["zoom"]), ZOOM[0]), ZOOM[1])
            self._look = look
            # The position is missing until a window has been closed for the first time.
            bounds = {k: float(saved[k]) for k in ("x", "y", "width", "height")}
            if all(map(math.isfinite, bounds.values())):
                self._bounds = {**bounds, "maximized": saved["maximized"] is True}
        except (OSError, ValueError, KeyError, TypeError):
            pass  # the first start, or a damaged file

    # ---- life cycle, on the main thread ------------------------------------------------------------

    def run(self, start: Callable[[], None]) -> None:
        """Show the window and handle its events until it is closed. ``start`` runs on another thread."""
        import webview

        # The browser process has no use for the credentials. Python keeps its own copy of the variables.
        for name in ("CODELENS_AI_API_KEY", "CODELENS_ACCESS_TOKEN"):
            os.unsetenv(name)
        ctypes.windll.user32.SetProcessDPIAware()
        if not getattr(sys, "frozen", False):
            # Otherwise the task bar would group the window with every other Python program.
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CodeLensStudio")
        scale = ctypes.windll.user32.GetDpiForSystem() / 96
        bounds = self._bounds
        place = {}
        if bounds and _on_a_screen(*(int(bounds[k] * scale) for k in ("x", "y", "width", "height"))):
            place = {"x": bounds["x"], "y": bounds["y"]}
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["ALLOW_FILE_URLS"] = False
        self._window = webview.create_window(
            TITLE,
            html=self._splash("正在启动…"),
            width=max(bounds.get("width", 1440), MIN_SIZE[0]),
            height=max(bounds.get("height", 900), MIN_SIZE[1]),
            min_size=MIN_SIZE,
            maximized=bounds.get("maximized", False),
            background_color=self._look["back"],
            text_select=True,
            **place,
        )
        self._window.events.before_show += self._attach
        self._window.events.closing += self._save
        try:
            webview.start(
                start,
                private_mode=False,
                storage_path=str(self._home / "webview"),
                icon=str(ICON),
                localization={"windows.fileFilter.allFiles": "所有文件"},
            )
        finally:
            self._window = None

    def load(self, url: str) -> None:
        if window := self._window:
            window.load_url(url)

    def close(self) -> None:
        if window := self._window:
            try:
                window.destroy()
            except Exception:
                log.exception("window close failed")

    def _splash(self, message: str) -> str:
        icon = base64.b64encode(ICON.read_bytes()).decode()
        return _SPLASH.format(back=self._look["back"], text=self._look["text"], icon=icon, message=message)

    def _attach(self) -> None:
        """Runs on the window's thread before the browser is ready."""
        form = self._window.native
        # The library follows the theme of Windows. The title bar belongs to the theme chosen here.
        form.is_dark_theme = lambda: self._look["dark"]
        self._paint(form)
        form.webview.CoreWebView2InitializationCompleted += self._ready

    def _ready(self, sender, args) -> None:
        if not args.IsSuccess:
            log.error("WebView2 did not start: %s", args.InitializationException)
            self.broken = True
            self._window.native.Close()
            return
        form, core = self._window.native, sender.CoreWebView2
        settings = core.Settings
        settings.AreDefaultContextMenusEnabled = True
        settings.IsZoomControlEnabled = False
        for name, value in (
            ("IsStatusBarEnabled", False),
            ("AreDefaultScriptDialogsEnabled", False),
            ("IsGeneralAutofillEnabled", False),
            ("IsPasswordAutosaveEnabled", False),
            ("IsPinchZoomEnabled", False),
            ("IsSwipeNavigationEnabled", False),
        ):
            if hasattr(settings, name):
                setattr(settings, name, value)
        core.ContextMenuRequested += self._context_menu
        core.ProcessFailed += self._process_failed

        def title_changed(*_) -> None:
            form.Text = core.DocumentTitle or TITLE

        core.DocumentTitleChanged += title_changed
        form.webview.ZoomFactor = self._look["zoom"]

    def _context_menu(self, _sender, args) -> None:
        target = args.ContextMenuTarget
        if not (target.IsEditable or target.HasSelection):
            args.Handled = True
            return
        items = args.MenuItems
        for index in reversed(range(items.Count)):
            if items[index].Name not in _MENU:
                items.RemoveAt(index)
        args.Handled = items.Count == 0

    def _process_failed(self, sender, args) -> None:
        kind = str(args.ProcessFailedKind)
        log.error("browser process failed: %s", kind)
        if kind.startswith("RenderProcess"):
            # The page restores its own state, so reading continues where it was. The browser accepts a
            # new navigation only after this event, and a page that keeps crashing must not loop.
            now = time.monotonic()
            if now - self._crashed > 10:
                self._crashed = now
                url = str(sender.Source)
                threading.Timer(0.3, self._invoke, [lambda: sender.Navigate(url)]).start()
        elif kind.startswith("BrowserProcess"):
            self.close()

    def _save(self) -> None:
        form = self._window.native
        scale = ctypes.windll.user32.GetDpiForSystem() / 96
        normal = str(form.WindowState) == "Normal"
        bounds = form.Bounds if normal else form.RestoreBounds

        def logical(pixels: int) -> float:
            # The library multiplies and cuts off the fraction. Half a pixel more keeps the size stable.
            return (pixels + math.copysign(0.5, pixels)) / scale

        self._bounds = {
            "x": logical(bounds.X),
            "y": logical(bounds.Y),
            "width": logical(bounds.Width),
            "height": logical(bounds.Height),
            "maximized": str(form.WindowState) == "Maximized",
        }
        self._write()

    def _write(self) -> None:
        with self._lock:
            try:
                self._home.mkdir(parents=True, exist_ok=True)
                temporary = self._file.with_suffix(".tmp")
                temporary.write_text(json.dumps({**self._bounds, **self._look}), encoding="utf-8")
                os.replace(temporary, self._file)
            except OSError as error:
                log.warning("window position was not saved: %s", error)

    def _paint(self, form) -> None:
        handle = form.Handle.ToInt64()
        look = self._look
        # Immersive dark mode, caption colour and caption text colour. Windows 10 ignores the last two.
        for attribute, value in ((20, int(look["dark"])), (35, _colour(look["back"])), (36, _colour(look["text"]))):
            data = ctypes.c_int(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(handle), attribute, ctypes.byref(data), 4)

    # ---- requests from the service, on other threads --------------------------------------------------

    def _invoke(self, action: Callable[[], object]):
        """Run on the window's thread. Exceptions must not cross the .NET boundary."""
        from System import Func, Object

        form = self._window.native if self._window else None
        if form is None or form.IsDisposed or not getattr(form, "IsHandleCreated", True):
            return None
        result: list = []

        def call() -> None:
            try:
                result.append(action())
            except Exception:
                log.exception("window request failed")

        try:
            form.Invoke(Func[Object](call))
        except Exception:
            log.exception("window invoke failed")
            return None
        return result[0] if result else None

    def set_look(self, dark: bool, back: str, text: str, zoom: float) -> None:
        self._look = {"dark": dark, "back": back, "text": text, "zoom": min(max(zoom, ZOOM[0]), ZOOM[1])}

        def apply() -> None:
            form = self._window.native
            self._paint(form)
            if abs(form.webview.ZoomFactor - self._look["zoom"]) > 0.001:
                form.webview.ZoomFactor = self._look["zoom"]

        self._invoke(apply)
        self._write()

    def pick_folder(self, title: str) -> str | None:
        from webview.platforms.winforms import OpenFolderDialog

        chosen = self._invoke(lambda: OpenFolderDialog.show(self._window.native, title=title))
        return chosen[0] if chosen else None

    def activate(self, notify: bool) -> None:
        """Bring the window to the front, and let the page fetch what it was asked to open."""

        def show() -> None:
            form = self._window.native
            handle = wintypes.HWND(form.Handle.ToInt64())
            if ctypes.windll.user32.IsIconic(handle):
                ctypes.windll.user32.ShowWindow(handle, 9)  # SW_RESTORE keeps a maximized window maximized
            ctypes.windll.user32.SetForegroundWindow(handle)
            if notify:
                form.webview.CoreWebView2.ExecuteScriptAsync("window.dispatchEvent(new Event('codelens-launch'))")

        self._invoke(show)

    def fail(self, message: str) -> None:
        """Startup failed. Tell the user, then close."""
        if self._window is None:
            message_box(message)
            return
        shown = False

        def show() -> None:
            nonlocal shown
            shown = True
            message_box(message, self._window.native.Handle.ToInt64())

        self._invoke(show)
        if not shown:
            message_box(message)
        self.close()


def end_process(code: int) -> None:
    """End at once, when the service has stopped and everything is saved.

    Unloading .NET takes three seconds, in which an update cannot replace the program. Leaving out only
    that step makes .NET fail while the process ends.
    """
    for child in multiprocessing.active_children():  # an import that is still running
        child.terminate()
    logging.shutdown()
    for stream in filter(None, (sys.stdout, sys.stderr)):
        stream.flush()
    ctypes.windll.kernel32.TerminateProcess(wintypes.HANDLE(-1), code)


def message_box(message: str, owner: int = 0) -> None:
    ctypes.windll.user32.MessageBoxW(wintypes.HWND(owner), message, TITLE, 0x10)

