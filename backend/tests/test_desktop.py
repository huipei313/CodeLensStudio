import http.client
import http.server
import io
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from unittest.mock import MagicMock, Mock

import pytest
import uvicorn
from fastapi.testclient import TestClient

from codelens import __main__ as launcher
from codelens import desktop, gitclone, paths, system
from codelens.api import create_app

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop integration")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def serve():
    """Run a real uvicorn server in a thread."""
    running = []

    def start(app):
        port = free_port()
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run)
        thread.start()
        running.append((server, thread))
        while not server.started:
            time.sleep(0.02)
        return port

    yield start
    for server, thread in running:
        server.should_exit = True
        thread.join(10)


def test_second_launch_opens_the_running_service(monkeypatch, tmp_path, capsys, serve):
    port = serve(create_app(tmp_path / "home", tmp_path / "dist"))
    opened = Mock()
    monkeypatch.setattr(launcher, "_open_window", opened)
    monkeypatch.setattr(uvicorn.Server, "run", lambda _: pytest.fail("a second service must not start"))
    monkeypatch.setattr(sys, "argv", ["codelens", "--port", str(port), "--home", str(tmp_path / "home")])
    assert launcher.main() == 0
    opened.assert_called_once_with(f"http://127.0.0.1:{port}")
    assert "已在运行" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--no-browser"])
    assert launcher.main() == 0
    opened.assert_called_once()


def test_token_protected_service_is_recognised_before_login(tmp_path, serve):
    port = serve(create_app(tmp_path / "home", tmp_path / "dist", access_token=secrets.token_urlsafe(32)))
    assert launcher._already_running(port)


def test_token_protected_service_control_and_handover(tmp_path, serve, monkeypatch):
    access_token = secrets.token_urlsafe(32)
    control_token = secrets.token_urlsafe(32)
    home = tmp_path / "home"
    home.mkdir()
    app = create_app(home, tmp_path / "dist", access_token=access_token, control_token=control_token)
    window = FakeWindow(lambda _: None)
    app.state.window = window
    app.state.quit = Mock()
    port = serve(app)
    (home / "service.json").write_text(json.dumps({"port": port, "control": control_token}), encoding="utf-8")

    # Without any token, both endpoints are refused.
    assert not launcher._hand_over(port, "C:/work/a")
    assert not launcher._stop_running(port)
    app.state.quit.assert_not_called()

    # Using service.json control token (no CODELENS_ACCESS_TOKEN needed).
    tokens = launcher._resolve_auth(home, port, None)
    assert tokens == (control_token,)
    assert launcher._hand_over(port, "C:/work/b", tokens)
    assert window.activated == [True]

    # Using CODELENS_ACCESS_TOKEN when service.json has no control token.
    env_tokens = launcher._resolve_auth(tmp_path / "other", port, access_token)
    assert env_tokens == (access_token,)
    assert launcher._hand_over(port, None, env_tokens)
    assert window.activated == [True, False]

    # Remote request cannot use control token.
    with TestClient(app, base_url="http://192.0.2.1", client=("192.0.2.7", 1)) as remote:
        headers = {"Authorization": f"Bearer {control_token}"}
        assert remote.post("/api/system/quit", headers=headers).status_code == 401
        assert remote.post("/api/system/activate", json={"path": None}, headers=headers).status_code == 401
    app.state.quit.assert_not_called()

    # Local control token can quit even without access_token (simulate port closing after 202).
    monkeypatch.setattr(launcher, "_port_in_use", lambda _p: False)
    assert launcher._stop_running(port, tokens)
    app.state.quit.assert_called_once()


def test_broken_window_does_not_open_browser_when_server_fails(monkeypatch):
    opened = Mock()
    monkeypatch.setattr(launcher, "_open_window", opened)

    class BrokenServer:
        started = False

        def __init__(self):
            self.config = type("Cfg", (), {"app": type("App", (), {"state": type("S", (), {"window": None, "ends_with_window": True})()})()})()

        def run(self):
            raise SystemExit(1)

    def create(_ready):
        return BrokenServer()

    def fail_window(window):
        window.broken = True

    assert launcher._run_in_window(FakeWindow(fail_window), create, "http://127.0.0.1:1") == 1
    opened.assert_not_called()


def test_port_used_by_another_program(monkeypatch, tmp_path, capsys):
    server = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_port
        monkeypatch.setattr(launcher, "_open_window", lambda *_: pytest.fail("not our service"))
        monkeypatch.setattr(sys, "argv", ["codelens", "--port", str(port), "--home", str(tmp_path)])
        assert launcher.main() == 1
        assert str(port) in capsys.readouterr().err
    finally:
        server.shutdown()
        server.server_close()


def test_closing_the_last_window_ends_the_service(tmp_path, monkeypatch):
    monkeypatch.setattr(system, "CLOSE_DELAY", 0.3)
    app = create_app(tmp_path / "home", tmp_path / "dist")
    app.state.quit = Mock()
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    app.state.stopping = lambda: server.should_exit
    thread = threading.Thread(target=server.run)
    thread.start()

    def window():
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", "/api/system/page")
        response = connection.getresponse()
        assert response.status == 200 and response.readline() == b": open\n"
        return response

    def close(response):
        response.close()
        time.sleep(1.5)

    try:
        while not server.started:
            assert thread.is_alive()
            time.sleep(0.02)
        close(window())
        app.state.quit.assert_not_called()  # A service started without a window keeps running.
        app.state.ends_with_window = True
        first, second = window(), window()
        close(first)
        app.state.quit.assert_not_called()
        second.close()
        reloaded = window()
        time.sleep(1.5)
        app.state.quit.assert_not_called()
        close(reloaded)
        app.state.quit.assert_called_once()
        remaining = window()
    finally:
        server.should_exit = True
        thread.join(3)
    assert not thread.is_alive(), "an open window must not delay stopping"
    remaining.close()


def test_start_without_a_console_logs_to_the_data_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    launcher._redirect_output(tmp_path)
    print("started")
    sys.stdout.close()
    assert (tmp_path / "logs" / "codelens.log").read_text(encoding="utf-8") == "started\n"


def test_system_information_and_quit(tmp_path):
    app = create_app(tmp_path / "home", tmp_path / "dist")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        info = client.get("/api/system").json()
        assert info["local"] and info["home"] == str(tmp_path / "home") and not info["can_quit"]
        assert client.post("/api/system/quit").status_code == 409
        app.state.quit = Mock()
        assert client.get("/api/system").json()["can_quit"]
        assert client.post("/api/system/quit", headers={"origin": "http://example.invalid"}).status_code == 403
        app.state.quit.assert_not_called()
        assert client.post("/api/system/quit").status_code == 202
        app.state.quit.assert_called_once()


def test_desktop_actions_are_refused_remotely(tmp_path, monkeypatch):
    token = secrets.token_urlsafe(32)
    app = create_app(tmp_path / "home", tmp_path / "dist", access_token=token)
    app.state.quit = Mock()
    monkeypatch.setattr(system.subprocess, "Popen", lambda *_a, **_k: pytest.fail("must not start"))
    monkeypatch.setattr(system.subprocess, "run", lambda *_a, **_k: pytest.fail("must not start"))
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app, base_url="http://192.0.2.1", client=("192.0.2.7", 1), headers=headers) as client:
        info = client.get("/api/system").json()
        assert not info["local"] and info["home"] == ""
        assert not (info["can_quit"] or info["can_pick"] or info["can_reveal"])
        for url in ("/api/system/quit", "/api/system/pick-directory", "/api/system/reveal"):
            assert client.post(url).status_code == 403
        assert client.get("/api/system/storage").status_code == 403
        assert client.delete("/api/system/storage/assembly").status_code == 403
        assert client.post("/api/projects/x/reveal", json={}).status_code == 403
        assert client.get("/api/system/page").status_code == 403
        assert client.post("/api/system/activate", json={"path": "C:/work"}).status_code == 403
        look = {"dark": True, "back": "#000000", "text": "#ffffff", "zoom": 1}
        assert client.put("/api/system/window", json=look).status_code == 403
        app.state.launch_path = "C:/private"
        assert client.post("/api/system/launch").json() == {"path": None}
    app.state.quit.assert_not_called()


@windows
def test_reveal_only_opens_scanned_files(client, firmware_id, monkeypatch):
    started = Mock()
    monkeypatch.setattr(system.subprocess, "Popen", started)
    base = f"/api/projects/{firmware_id}/reveal"
    assert client.post(base, json={"path": "../m2/timer.c"}).status_code == 404
    assert client.post(base, json={"path": 'x" & calc'}).status_code == 404
    started.assert_not_called()
    assert client.post(base, json={"path": "Core/main.c"}).status_code == 204
    command = started.call_args.args[0]
    assert command.startswith('explorer.exe /select,"') and command.endswith('Core\\main.c"')
    assert client.post(base, json={}).status_code == 204
    assert "/select" not in started.call_args.args[0]


@windows
def test_folder_picker(client, monkeypatch):
    answers = iter(["C:/work/示例", ""])

    def run(command, **options):
        assert "CODELENS_AI_API_KEY" not in options["env"]
        return subprocess.CompletedProcess(command, 0, json.dumps(next(answers)).encode())

    monkeypatch.setenv("CODELENS_AI_API_KEY", "not-a-real-credential")
    monkeypatch.setattr(system.subprocess, "run", run)
    assert client.post("/api/system/pick-directory").json() == {"path": "C:\\work\\示例"}
    assert client.post("/api/system/pick-directory").json() == {"path": None}

    def broken(command, **_options):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(system.subprocess, "run", broken)
    for _ in range(2):  # A failure releases the lock.
        assert client.post("/api/system/pick-directory").status_code == 500


def test_storage_overview_and_clearing_compile_results(client, firmware_id):
    home = client.app.state.studio.store.home
    (home / "assembly").mkdir()
    (home / "assembly" / "a.json").write_text("{}", encoding="utf-8")
    client.post(f"/api/projects/{firmware_id}/notes", json={"file": "Core/main.c", "line": 1, "text": "n"})
    usage = {item["id"]: item for item in client.get("/api/system/storage").json()}
    assert usage["codelens.db"]["bytes"] > 0 and usage["notes"]["files"] == 1
    assert usage["assembly"] == {**usage["assembly"], "files": 1, "bytes": 2, "clearable": True}
    assert [i for i, item in usage.items() if item["clearable"]] == ["assembly"]
    assert client.delete("/api/system/storage/assembly").json() == {"removed": 1}
    assert client.delete("/api/system/storage/notes").status_code in (404, 405)
    assert len(client.get(f"/api/projects/{firmware_id}/notes").json()) == 1


def test_quit_ends_a_real_process(tmp_path):
    port = free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "codelens", "--no-browser", "--port", str(port), "--home", str(tmp_path / "home")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 30
        while not launcher._already_running(port):
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(0.1)
        connection = launcher.http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("POST", "/api/system/quit", body=io.BytesIO(b""), headers={"Content-Length": "0"})
        assert connection.getresponse().status == 202
        connection.close()
        assert process.wait(15) == 0
    finally:
        process.kill()
        process.communicate()


# ---- the native window and the packaged program ----------------------------------------------------


class FakeWindow:
    """Stands in for WebView2. ``during`` is what happens while the window is open."""

    def __init__(self, during):
        self.broken = False
        self.during = during
        self.loaded, self.closed = threading.Event(), threading.Event()
        self.messages, self.activated = [], []

    def run(self, start):
        start()
        self.during(self)

    def load(self, url):
        self.loaded.set()

    def close(self):
        self.closed.set()

    def fail(self, message):
        self.messages.append(message)
        self.closed.set()

    def activate(self, notify):
        self.activated.append(notify)


@pytest.fixture
def run_in_window(tmp_path):
    def run(window, *arguments):
        port = free_port()
        options = launcher._arguments().parse_args([*arguments, "--port", str(port)])
        home = tmp_path / "home"
        url = f"http://127.0.0.1:{port}"
        code = launcher._run_in_window(
            window, lambda ready: launcher._create_server(options, home, port, None, ready), url
        )
        assert not launcher._port_in_use(port) and not (home / "service.json").exists()
        return code, port

    return run


def test_closing_the_native_window_ends_the_service(run_in_window, tmp_path):
    def during(window):
        assert window.loaded.wait(20)
        port = json.loads((tmp_path / "home" / "service.json").read_text(encoding="utf-8"))["port"]
        assert launcher._already_running(port)

    assert run_in_window(FakeWindow(during))[0] == 0


def test_quitting_the_service_closes_the_native_window(run_in_window, tmp_path):
    def during(window):
        assert window.loaded.wait(20)
        home = tmp_path / "home"
        assert launcher._stop_running(launcher._find_running(home, None))
        assert window.closed.wait(10)

    assert run_in_window(FakeWindow(during))[0] == 0


def test_second_start_hands_its_folder_to_the_window(run_in_window, tmp_path):
    window = FakeWindow(lambda _: None)

    def during(_):
        assert window.loaded.wait(20)
        port = launcher._find_running(tmp_path / "home", None)
        assert launcher._request(port, "POST", "/api/system/launch")[1] == {"path": str(tmp_path)}
        assert launcher._hand_over(port, "C:/work/other")
        assert launcher._hand_over(port, None)
        assert window.activated == [True, False]
        for expected in ("C:/work/other", None):  # Only one page may collect the folder.
            assert launcher._request(port, "POST", "/api/system/launch")[1] == {"path": expected}

    window.during = during
    assert run_in_window(window, str(tmp_path))[0] == 0


def test_browser_replaces_a_window_that_does_not_open(run_in_window, tmp_path, monkeypatch):
    opened = []

    def browser(url):
        opened.append(url)
        assert launcher._stop_running(int(url.rsplit(":", 1)[1]))

    monkeypatch.setattr(launcher, "_open_window", browser)

    def initialisation_fails(window):  # sooner than the service has started
        window.broken = True

    code, port = run_in_window(FakeWindow(initialisation_fails))
    assert code == 0 and opened == [f"http://127.0.0.1:{port}"]

    class Unusable(FakeWindow):
        def run(self, start):
            raise FileNotFoundError("a component is missing")

    code, port = run_in_window(Unusable(None))
    assert code == 0 and opened[1:] == [f"http://127.0.0.1:{port}"]


def test_failed_service_is_reported_in_the_window():
    def create(_ready):
        raise OSError("disk full")

    window = FakeWindow(lambda window: window.closed.wait(10))
    assert launcher._run_in_window(window, create, "http://127.0.0.1:1") == 1
    assert "codelens.log" in window.messages[0]


def test_port_is_chosen_unless_given(monkeypatch):
    monkeypatch.setattr(launcher, "_can_bind", lambda port: port not in (8765, 8766))
    assert launcher._choose_port(None) == 8767
    assert launcher._choose_port(8765) is None
    assert launcher._choose_port(9000) == 9000


def test_stale_record_of_a_service_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "_port_in_use", lambda _port: False)
    record = tmp_path / "service.json"
    for content in ('{"port": 8770}', '{"port": 70000}', '{"port": -1}', '{"port": "x"}', "[]", ""):
        record.write_text(content, encoding="utf-8")
        assert launcher._find_running(tmp_path, None) is None
    assert not launcher._can_bind(70000) and not launcher._can_bind(-1)
    assert not launcher._port_in_use(70000) and not launcher._port_in_use(-1)


@windows
def test_folder_argument_as_explorer_passes_it(tmp_path):
    file = tmp_path / "main.c"
    file.touch()
    assert launcher._folder('D:"') == launcher._folder("D:\\") == "D:\\"
    assert launcher._folder(f'{tmp_path}"') == str(tmp_path)
    assert launcher._folder(str(file)) == str(tmp_path)


def test_window_state_survives_a_damaged_file(tmp_path):
    state = {"dark": False, "back": "#ffffff", "text": "#111111", "zoom": 1.25}
    file = tmp_path / "window.json"
    file.write_text(json.dumps({**state, "x": 10, "y": 20, "width": 900, "height": 700, "maximized": True}))
    window = desktop.DesktopWindow(tmp_path)
    assert window._look == state
    assert window._bounds == {"x": 10, "y": 20, "width": 900, "height": 700, "maximized": True}
    good = json.loads(file.read_text())
    for bad in ({"x": None}, {"width": float("nan")}):
        file.write_text(json.dumps({**good, **bad}))
        window = desktop.DesktopWindow(tmp_path)
        assert window._look == state and window._bounds == {}
    for bad in ({"zoom": "large"}, {"back": "white"}, {"back": "x112233"}, {"back": "#112233;color:red"}, {"text": 7}):
        file.write_text(json.dumps({**good, **bad}))
        window = desktop.DesktopWindow(tmp_path)
        assert window._look["dark"] is True and window._look["zoom"] == 1 and window._bounds == {}
    for damaged in ("", "[]", "{}"):
        file.write_text(damaged)
        assert desktop.DesktopWindow(tmp_path)._bounds == {}


@windows
def test_window_needs_a_recent_browser_engine(monkeypatch):
    import winreg

    values = {"pv": "126.0.2592.81", "Release": 533320}
    monkeypatch.setattr(winreg, "QueryValueEx", lambda _key, name: (values[name], 0))
    monkeypatch.setattr(winreg, "OpenKey", lambda *_: MagicMock())
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: object())
    assert desktop.available()
    for change in ({"pv": "109.0.1518.140"}, {"pv": "0.0.0.0"}, {"pv": ""}, {"Release": 378389}):
        monkeypatch.setattr(winreg, "QueryValueEx", lambda _key, name, c=change: ({**values, **c}[name], 0))
        assert not desktop.available()

    # HKLM sentinel "0.0.0.0" must fall back to a valid HKCU per-user runtime.
    class FakeKey:
        def __init__(self, root, path):
            self.root = root
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(winreg, "OpenKey", FakeKey)

    def per_user(key, name):
        if name == "Release":
            return 533320, 0
        if key.root == winreg.HKEY_LOCAL_MACHINE:
            return "0.0.0.0", 0
        return "126.0.2592.81", 0

    monkeypatch.setattr(winreg, "QueryValueEx", per_user)
    assert desktop.available()


def test_helper_programs_of_the_packaged_version(monkeypatch):
    assert paths.module_command("text_search")[1:] == ["-I", "-m", "codelens.text_search"]
    monkeypatch.setattr(paths, "FROZEN", True)
    assert paths.module_command("text_search") == [sys.executable, "--module", "text_search"]


def test_abandoned_clones_are_removed(tmp_path):
    old, recent, project = tmp_path / ".tmp-0001", tmp_path / ".tmp-0002", tmp_path / "owner__repo"
    for folder in (old, recent, project):
        folder.mkdir()
        (folder / "a.c").touch()
    for folder in (old, project):
        os.utime(folder, (0, 0))
    gitclone.remove_abandoned(tmp_path)
    assert not old.exists() and recent.exists() and project.exists()


def test_webview_ready_disables_browser_ui_leakages(tmp_path):
    window = desktop.DesktopWindow(tmp_path)
    settings = type(
        "Settings",
        (),
        {
            "AreDefaultContextMenusEnabled": False,
            "IsZoomControlEnabled": True,
            "IsStatusBarEnabled": True,
            "AreDefaultScriptDialogsEnabled": True,
            "IsGeneralAutofillEnabled": True,
            "IsPasswordAutosaveEnabled": True,
            "IsPinchZoomEnabled": True,
            "IsSwipeNavigationEnabled": True,
            "IsNonClientRegionSupportEnabled": False,
        },
    )()

    class FakeEvent:
        def __iadd__(self, _handler):
            return self

    core = type(
        "Core",
        (),
        {
            "Settings": settings,
            "ContextMenuRequested": FakeEvent(),
            "ProcessFailed": FakeEvent(),
            "DocumentTitleChanged": FakeEvent(),
        },
    )()
    sender = type("Sender", (), {"CoreWebView2": core})()
    args = type("Args", (), {"IsSuccess": True})()
    native = type("Native", (), {"webview": type("WV", (), {"ZoomFactor": 1.0})()})()
    window._window = type("Win", (), {"native": native})()

    window._ready(sender, args)

    assert settings.AreDefaultContextMenusEnabled is True
    assert settings.IsZoomControlEnabled is False
    assert settings.IsStatusBarEnabled is False
    assert settings.AreDefaultScriptDialogsEnabled is False
    assert settings.IsGeneralAutofillEnabled is False
    assert settings.IsPasswordAutosaveEnabled is False
    assert settings.IsPinchZoomEnabled is False
    assert settings.IsSwipeNavigationEnabled is False
    assert settings.IsNonClientRegionSupportEnabled is True


def test_window_control_and_frameless_system_info(tmp_path):
    app = create_app(tmp_path / "home", tmp_path / "dist")

    class ControllableWindow:
        frameless = True

        def __init__(self):
            self.actions = []
            self._max = False

        def is_maximized(self):
            return self._max

        def control(self, action):
            self.actions.append(action)
            if action == "maximize":
                self._max = not self._max
            return {"maximized": self._max}

    win = ControllableWindow()
    app.state.window = win
    with TestClient(app, base_url="http://127.0.0.1") as client:
        info = client.get("/api/system").json()
        assert info["frameless"] is True and info["maximized"] is False
        assert client.post("/api/system/window/control", json={"action": "minimize"}).status_code == 200
        assert client.post("/api/system/window/control", json={"action": "maximize"}).json() == {"maximized": True}
        assert client.get("/api/system").json()["maximized"] is True
        assert client.post("/api/system/window/control", json={"action": "close"}).status_code == 200
        assert client.post("/api/system/window/control", json={"action": "invalid"}).status_code == 422
        assert win.actions == ["minimize", "maximize", "close"]

    token = secrets.token_urlsafe(32)
    remote_app = create_app(tmp_path / "home2", tmp_path / "dist", access_token=token)
    remote_app.state.window = win
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(remote_app, base_url="http://192.0.2.1", client=("192.0.2.7", 1), headers=headers) as remote:
        assert remote.get("/api/system").json()["frameless"] is False
        assert remote.post("/api/system/window/control", json={"action": "close"}).status_code == 403


def test_startup_lock_serializes_and_releases_across_threads(tmp_path):
    first = launcher._StartupLock(tmp_path, timeout=2.0)
    second = launcher._StartupLock(tmp_path, timeout=2.0)
    short = launcher._StartupLock(tmp_path, timeout=0.15)
    assert first.acquire() is True
    try:
        # While held by the first acquirer, a short timeout fails cleanly.
        assert short.acquire() is False
        acquired = threading.Event()
        result: list[bool] = []

        def waiter() -> None:
            ok = second.acquire()
            result.append(ok)
            acquired.set()

        wait_thread = threading.Thread(target=waiter)
        wait_thread.start()
        time.sleep(0.1)
        assert not acquired.is_set()

        # Releasing from a worker thread (just like uvicorn's ready callback) must unblock the waiter.
        releaser = threading.Thread(target=first.release)
        releaser.start()
        releaser.join(2)
        wait_thread.join(2)
        assert result == [True]
        # Double release must be safe and idempotent.
        first.release()
    finally:
        first.release()
        second.release()
