"""Start the application: ``python -m codelens``."""

from __future__ import annotations

import argparse
import logging
import os
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

HOST = "127.0.0.1"


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((HOST, port)) == 0


def _open_window(url: str) -> None:
    if sys.platform == "win32":
        for app in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                root = os.getenv(base)
                if not root or not (browser := Path(root) / app).is_file():
                    continue
                try:
                    env = os.environ.copy()
                    env.pop("CODELENS_AI_API_KEY", None)
                    subprocess.Popen([str(browser), f"--app={url}"], env=env)
                    return
                except OSError:
                    continue
    webbrowser.open(url)


def main() -> int:
    parser = argparse.ArgumentParser(prog="codelens", description="CodeLens Studio 本地服务")
    parser.add_argument(
        "--host", choices=(HOST, "0.0.0.0"), default=HOST, help="局域网模式需设置 CODELENS_ACCESS_TOKEN"
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--home", type=Path, help="数据目录，默认为 CODELENS_HOME 或用户目录下的 .codelens-studio"
    )
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开窗口")
    options = parser.parse_args()

    from .access import validate_token

    token = os.environ.pop("CODELENS_ACCESS_TOKEN", None)
    if token is not None or options.host != HOST:
        try:
            validate_token(token or "")
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
    if not 1 <= options.port <= 65535:
        parser.error("端口号必须在 1 至 65535 之间。")
    if _port_in_use(options.port):
        print(
            f"端口 {options.port} 已被占用，请关闭占用它的程序，或用 --port 指定其他端口。", file=sys.stderr
        )
        return 1

    import uvicorn

    from .api import create_app

    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            if self.started:
                url = f"http://{HOST}:{options.port}"
                print(f"CodeLens Studio: {url}", flush=True)
                if not options.no_browser:
                    threading.Thread(target=_open_window, args=(url,), daemon=True).start()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    config = uvicorn.Config(
        create_app(options.home, access_token=token),
        host=options.host,
        port=options.port,
        proxy_headers=False,
        access_log=False,
        log_level="warning",
    )
    server = DesktopServer(config)
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    return 0 if server.started else 1


if __name__ == "__main__":
    sys.exit(main())
