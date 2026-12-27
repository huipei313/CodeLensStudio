"""Start the application: ``python -m codelens`` or the packaged ``CodeLensStudio.exe``."""

from __future__ import annotations

import argparse
import http.client
import json
import logging
import multiprocessing
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path

from . import APP_HEADER, APP_NAME
from .paths import FROZEN

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
_LOG_LIMIT = 1024 * 1024

log = logging.getLogger(__name__)


def _can_bind(port: int) -> bool:
    """A service in LAN mode holds the wildcard address, which leaves the loopback address free to bind."""
    if not 1 <= port <= 65535:
        return False
    for host in (HOST, "0.0.0.0"):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((host, port))
            except (OSError, OverflowError):
                return False
    return True


def _port_in_use(port: int) -> bool:
    if not 1 <= port <= 65535:
        return False
    # Windows takes half a second to refuse a connection, so the quick answer comes first.
    if _can_bind(port):
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((HOST, port)) == 0


def _request(
    port: int, method: str, path: str, body: dict | None = None, *, token: str | None = None
) -> tuple[int, dict, http.client.HTTPMessage]:
    connection = http.client.HTTPConnection(HOST, port, timeout=5)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        connection.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        content = response.read()
        return response.status, json.loads(content) if content else {}, response.headers
    finally:
        connection.close()


def _read_record(home: Path) -> tuple[int | None, str | None]:
    try:
        data = json.loads((home / "service.json").read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None, None
        raw_port = data.get("port")
        port = int(raw_port) if isinstance(raw_port, (int, str)) and not isinstance(raw_port, bool) else None
        if port is not None and not 1 <= port <= 65535:
            port = None
        control = data.get("control")
        return port, control if isinstance(control, str) and control else None
    except (OSError, ValueError, TypeError):
        return None, None


def _resolve_auth(home: Path, port: int, env_token: str | None) -> tuple[str | None, ...]:
    record_port, record_control = _read_record(home)
    candidates: list[str | None] = []
    if record_port == port and record_control:
        candidates.append(record_control)
    if env_token and env_token not in candidates:
        candidates.append(env_token)
    return tuple(candidates) if candidates else (None,)


def _already_running(port: int) -> bool:
    """Whether the program on this port is CodeLens Studio. The header is sent before any login."""
    try:
        return _request(port, "GET", "/api/session")[2].get(APP_HEADER) == APP_NAME
    except (OSError, ValueError, http.client.HTTPException):
        return False


def _find_running(home: Path, port: int | None) -> int | None:
    """The port of a service that already runs, preferring the one that uses the same data directory."""
    ports = [port or DEFAULT_PORT]
    if port is None:
        record_port, _ = _read_record(home)
        if record_port is not None:
            ports.insert(0, record_port)
    return next((p for p in dict.fromkeys(ports) if _port_in_use(p) and _already_running(p)), None)


def _choose_port(port: int | None) -> int | None:
    """The requested port, or the first usable one when the user did not ask for a specific port."""
    # Windows also reserves port ranges that no program is listening on. Binding fails there too.
    return next(filter(_can_bind, [port] if port else range(DEFAULT_PORT, DEFAULT_PORT + 20)), None)


def _hand_over(port: int, path: str | None, tokens: tuple[str | None, ...] = (None,)) -> bool:
    """Ask the running service to show its window. False when it has none."""
    if sys.platform == "win32":
        import ctypes

        # Only the program the user has just started may pass on the right to come to the front.
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    for token in tokens:
        try:
            status, answer, _ = _request(port, "POST", "/api/system/activate", {"path": path}, token=token)
            if status == 401:
                continue
            return status == 200 and answer["shown"]
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            return False
    return False


class _StartupLock:
    """Serialize concurrent launches against the same data directory.

    Uses an exclusive OS file handle on Windows (and flock elsewhere) so the lock can safely be
    released from the uvicorn startup thread and is automatically freed by the kernel on crash.
    """

    def __init__(self, home: Path, timeout: float = 15.0):
        self._path = home / ".startup.lock"
        self._timeout = timeout
        self._guard = threading.Lock()
        self._handle: int | None = None
        self._fd: int | None = None

    def acquire(self) -> bool:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self._timeout
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            kernel32.CreateFileW.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.c_void_p,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.HANDLE,
            ]
            kernel32.CreateFileW.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            generic_rw = 0xC0000000
            open_always = 4
            file_attr_hidden = 0x2
            invalid = ctypes.c_void_p(-1).value
            while True:
                handle = kernel32.CreateFileW(
                    str(self._path), generic_rw, 0, None, open_always, file_attr_hidden, None
                )
                if handle and handle != invalid:
                    with self._guard:
                        self._handle = handle
                    return True
                err = ctypes.GetLastError()
                if err not in (32, 5) or time.monotonic() >= deadline:
                    return False
                time.sleep(0.05)
        import fcntl

        fd = os.open(self._path, os.O_CREAT | os.O_RDWR, 0o600)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self._guard:
                    self._fd = fd
                return True
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    return False
                time.sleep(0.05)

    def release(self) -> None:
        with self._guard:
            handle, self._handle = self._handle, None
            fd, self._fd = self._fd, None
        if handle is not None and sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.CloseHandle(wintypes.HANDLE(handle))
        if fd is not None:
            os.close(fd)


def _stop_running(port: int, tokens: tuple[str | None, ...] = (None,)) -> bool:
    accepted = False
    for token in tokens:
        try:
            status = _request(port, "POST", "/api/system/quit", token=token)[0]
            if status == 401:
                continue
            accepted = status == 202
            break
        except (OSError, ValueError, http.client.HTTPException):
            return False
    if not accepted:
        return False
    deadline = time.monotonic() + 15
    while _port_in_use(port):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.2)
    return True


def _open_window(url: str) -> None:
    """Without WebView2: a browser window without controls, or a normal tab when that is not possible."""
    from .process import clean_env

    if sys.platform == "win32":
        for app in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                root = os.getenv(base)
                if not root or not (browser := Path(root) / app).is_file():
                    continue
                try:
                    subprocess.Popen([str(browser), f"--app={url}"], env=clean_env())
                    return
                except OSError:
                    continue
    webbrowser.open(url)


def _redirect_output(home: Path) -> None:
    """The packaged program and pythonw have no console and no standard streams."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    folder = home / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "codelens.log"
    mode = "w" if path.exists() and path.stat().st_size > _LOG_LIMIT else "a"
    sys.stdout = sys.stderr = open(path, mode, encoding="utf-8", buffering=1)  # noqa: SIM115


def _fail(message: str, windowless: bool) -> int:
    print(message, file=sys.stderr)
    if windowless and sys.platform == "win32":
        from .desktop import message_box

        message_box(message)
    return 1


def _folder(text: str) -> str:
    # Explorer passes a drive as "D:\\", whose last backslash escapes the closing quote.
    text = text.strip().rstrip('"')
    path = Path(f"{text}\\" if re.fullmatch("[A-Za-z]:", text) else text or ".").absolute()
    return str(path.parent if path.is_file() else path)


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codelens", description="CodeLens Studio")
    parser.add_argument("path", nargs="?", type=_folder, help="启动后打开的项目目录")
    parser.add_argument(
        "--host", choices=(HOST, "0.0.0.0"), default=HOST, help="局域网模式需设置 CODELENS_ACCESS_TOKEN"
    )
    parser.add_argument("--port", type=int, help=f"默认 {DEFAULT_PORT}，被其他程序占用时自动换用后面的端口")
    parser.add_argument(
        "--home", type=Path, help="数据目录，默认为 CODELENS_HOME 或用户目录下的 .codelens-studio"
    )
    parser.add_argument("--no-browser", action="store_true", help="只启动服务，不打开窗口")
    parser.add_argument("--browser", action="store_true", help="用浏览器代替应用窗口")
    parser.add_argument("--keep-running", action="store_true", help="关闭窗口后服务继续运行")
    parser.add_argument("--quit", action="store_true", help="结束正在运行的服务")
    return parser


def _create_server(options: argparse.Namespace, home: Path, port: int, token: str | None, ready: Callable[[], None]):
    import uvicorn

    from .api import create_app

    record = home / "service.json"
    control = secrets.token_urlsafe(32)

    class DesktopServer(uvicorn.Server):
        def quit(self) -> None:
            self.should_exit = True

        async def startup(self, sockets=None):
            await super().startup(sockets)
            if self.started:
                print(f"CodeLens Studio: http://{HOST}:{port}", flush=True)
                record.write_text(json.dumps({"port": port, "control": control}), encoding="utf-8")
                ready()

        async def shutdown(self, sockets=None):
            record_port, _ = _read_record(home)
            if record_port is None or record_port == port:
                record.unlink(missing_ok=True)
            await super().shutdown(sockets)

    app = create_app(home, access_token=token, control_token=control)
    config = uvicorn.Config(
        app,
        host=options.host,
        port=port,
        proxy_headers=False,
        access_log=False,
        log_level="warning",
        timeout_graceful_shutdown=3,
    )
    server = DesktopServer(config)
    app.state.quit = server.quit
    app.state.stopping = lambda: server.should_exit
    app.state.launch_path = options.path
    # Other devices rely on the service in LAN mode, so closing the local window must not stop it.
    app.state.ends_with_window = not (options.no_browser or options.keep_running) and options.host == HOST
    return server


def _run_in_window(window, create: Callable[[Callable[[], None]], object], url: str) -> int:
    """The window needs the main thread, so the service runs beside it. Either one ends the other."""
    closed, created = threading.Event(), threading.Event()
    servers: list = []

    def serve() -> None:
        started = False
        try:
            server = create(lambda: window.load(url))
            server.config.app.state.window = window
            servers.append(server)
            created.set()
            if not closed.is_set():
                server.run()
            started = server.started
        except SystemExit:  # uvicorn gives up this way when it cannot listen.
            pass
        except Exception:
            log.exception("the service stopped unexpectedly")
        created.set()
        if closed.is_set():
            return
        if started:
            window.close()
        else:
            window.fail("CodeLens Studio 的本机服务没有启动。\n\n详情见数据目录中的 logs\\codelens.log。")

    service = threading.Thread(target=serve, name="service")
    try:
        window.run(service.start)
    except Exception:
        log.exception("the application window did not open")
        window.broken = True
    if not window.broken:
        closed.set()
    elif service.ident is None:
        service.start()
    signal.signal(signal.SIGINT, signal.default_int_handler)
    created.wait()
    if not servers:
        return 1
    (server,) = servers
    server.config.app.state.window = None
    try:
        if window.broken:
            while service.is_alive() and not server.started:
                time.sleep(0.05)
            if server.started:
                _open_window(url)
        elif server.config.app.state.ends_with_window:
            server.quit()
        while service.is_alive():
            service.join(0.5)
    except KeyboardInterrupt:
        server.quit()
        service.join(10)
    return 0 if server.started else 1


def main() -> int:
    parser = _arguments()
    options = parser.parse_args()

    from . import desktop
    from .store import default_home

    home = Path(options.home or default_home()).absolute()
    windowless = sys.stderr is None
    _redirect_output(home)
    if FROZEN:
        # Explorer starts the program inside the folder to open. Windows does not let anyone rename or
        # delete the working directory of a running program.
        home.mkdir(parents=True, exist_ok=True)
        os.chdir(home)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    token = os.environ.pop("CODELENS_ACCESS_TOKEN", None)
    if token is not None or options.host != HOST:
        from .access import validate_token

        try:
            validate_token(token or "")
        except ValueError as error:
            return _fail(str(error), windowless)
    if options.port is not None and not 1 <= options.port <= 65535:
        parser.error("端口号必须在 1 至 65535 之间。")

    if options.quit:
        running = _find_running(home, options.port)
        return 0 if running is None or _stop_running(running, _resolve_auth(home, running, token)) else 1

    startup_lock = _StartupLock(home)
    startup_lock.acquire()
    try:
        running = _find_running(home, options.port)
        if running is not None:
            url = f"http://{HOST}:{running}"
            print(f"CodeLens Studio 已在运行：{url}", flush=True)
            if not options.no_browser and not _hand_over(running, options.path, _resolve_auth(home, running, token)):
                _open_window(url)
            return 0
        port = _choose_port(options.port)
        if port is None:
            wanted = options.port or DEFAULT_PORT
            return _fail(f"端口 {wanted} 已被其他程序占用，请关闭该程序，或用 --port 指定其他端口。", windowless)

        url = f"http://{HOST}:{port}"
        if not options.no_browser and not options.browser and desktop.available():
            window = desktop.DesktopWindow(home)

            def create_with_unlock(ready_cb: Callable[[], None]):
                def on_ready() -> None:
                    startup_lock.release()
                    ready_cb()

                return _create_server(options, home, port, token, on_ready)

            code = _run_in_window(window, create_with_unlock, url)
            startup_lock.release()
            desktop.end_process(code)

        def ready() -> None:
            startup_lock.release()
            if not options.no_browser:
                threading.Thread(target=_open_window, args=(url,), daemon=True).start()

        server = _create_server(options, home, port, token, ready)
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        return 0 if server.started else 1
    finally:
        startup_lock.release()


def start() -> int:
    """The real entry point. The packaged program also starts its helper processes through it."""
    multiprocessing.freeze_support()
    if sys.argv[1:] == ["--module", "text_search"]:
        from .text_search import main as search

        search()
        return 0
    if FROZEN:
        import ctypes

        # The packaged program looks for libraries in its own folder. Tools it starts, such as gcc, must not.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    windowless = sys.stderr is None
    try:
        return main()
    except Exception as error:
        if not windowless:
            raise
        logging.getLogger(__name__).exception("the application stopped")
        return _fail(f"CodeLens Studio 没有启动：{error}", True)


if __name__ == "__main__":
    sys.exit(start())
