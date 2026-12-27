"""Start the application: ``python -m codelens``."""

from __future__ import annotations

import argparse
import logging
import socket
import sys
import threading
import webbrowser
from pathlib import Path

HOST = "127.0.0.1"


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((HOST, port)) == 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="codelens", description="CodeLens Studio 本地服务")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--home", type=Path, help="数据目录，默认为 CODELENS_HOME 或用户目录下的 .codelens-studio")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    options = parser.parse_args()

    if _port_in_use(options.port):
        print(f"端口 {options.port} 已被占用，请关闭占用它的程序，或用 --port 指定其他端口。", file=sys.stderr)
        return 1

    import uvicorn

    from .api import create_app

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    url = f"http://{HOST}:{options.port}"
    print(f"CodeLens Studio: {url}")
    if not options.no_browser:
        timer = threading.Timer(1.2, webbrowser.open, (url,))
        timer.daemon = True
        timer.start()
    uvicorn.run(create_app(options.home), host=HOST, port=options.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
