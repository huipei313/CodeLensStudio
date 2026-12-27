import asyncio
import os
import secrets
import sys
from threading import Event
from unittest.mock import Mock

import pytest
import uvicorn
from fastapi.testclient import TestClient

from codelens import __main__ as launcher
from codelens import access
from codelens.api import create_app

from .conftest import FIXTURES, wait

_REMOTE = "192.0.2.7"
_SERVER = "http://192.0.2.1:8765"


@pytest.fixture
def token():
    return secrets.token_urlsafe(32)


@pytest.fixture
def lan(tmp_path, token):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>ui</title>")
    (dist / "assets" / "app.js").write_text("1")
    app = create_app(tmp_path / "home", dist, access_token=token)
    with TestClient(app, base_url=_SERVER, client=(_REMOTE, 2345)) as client:
        yield client


def test_local_access_does_not_require_a_token(client):
    assert client.get("/api/session").json() == {"required": False, "authenticated": True}
    assert client.get("/api/projects").status_code == 200
    assert client.get("/api/projects", headers={"host": "example.invalid"}).status_code == 400
    assert client.post("/api/session", headers={"origin": "null"}).status_code == 403


def test_local_mode_refuses_remote_peer_with_local_host_header(tmp_path):
    app = create_app(tmp_path / "home", tmp_path / "dist")
    with TestClient(app, base_url="http://127.0.0.1", client=(_REMOTE, 4321)) as client:
        assert client.get("/api/projects").status_code == 403
        assert client.put("/api/ai/settings", json={}).status_code == 403


def test_lan_private_endpoints_require_authentication(lan, token):
    assert lan.get("/").status_code == 200
    assert lan.get("/assets/app.js").text == "1"
    assert lan.get("/api/session").json() == {"required": True, "authenticated": False}
    for url in (
        "/api/projects",
        "/api/fs",
        "/api/ai/settings",
        "/api/health",
        "/docs",
        "/openapi.json",
        "/redoc",
        "/api/projects/x/manuals/y/content",
        "/api/projects/x/notes/export",
        "/api/projects/x/report",
    ):
        assert lan.get(url).status_code == 401
    assert lan.post("/api/projects/local", json={}).status_code == 401
    assert lan.get("/api/fs?token=ignored").status_code == 401
    assert lan.get("/api/fs", headers={"Authorization": f"Basic {token}"}).status_code == 401
    headers = {"Authorization": f"Bearer {token}"}
    assert lan.get("/api/projects", headers=headers).status_code == 200
    assert lan.get("/api/session", headers=headers).json()["authenticated"]
    assert lan.get("/api/projects").status_code == 401
    assert (
        lan.post("/api/projects/local", headers={**headers, "origin": "https://example.invalid"}).status_code
        == 403
    )


def test_cookie_login_download_and_logout(lan, token, caplog):
    for data, status in (
        ({"token": token[::-1]}, 401),
        ({"token": [token]}, 422),
        ({"token": token, "unexpected": token}, 422),
    ):
        response = lan.post("/api/session", json=data)
        assert response.status_code == status
        assert token not in response.text and token[::-1] not in response.text
    request = {"token": token}
    assert (
        lan.post("/api/session", headers={"origin": "http://example.invalid"}, json=request).status_code
        == 403
    )
    assert lan.get("/api/projects").status_code == 401
    login = lan.post("/api/session", headers={"origin": _SERVER}, json=request)
    assert login.json() == {"required": True, "authenticated": True}
    cookie = login.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "max-age=" in cookie
    assert token not in str(login.headers) + login.text
    assert lan.get("/api/session").json()["authenticated"]
    assert lan.get("/api/projects").headers["cache-control"] == "no-store"
    pid = wait(lan, lan.post("/api/projects/local", json={"path": str(FIXTURES / "m2")}))["project_id"]
    base = f"/api/projects/{pid}"
    assert lan.get(f"{base}/notes/export").status_code == 200
    mid = lan.post(
        f"{base}/manuals?name=manual.pdf", content=(FIXTURES / "m2" / "manual.pdf").read_bytes()
    ).json()["id"]
    url = f"{base}/manuals/{mid}/content"
    assert lan.get(url, headers={"Range": "bytes=0-3"}).content == b"%PDF"
    previous = login.headers["set-cookie"].split(";", 1)[0]
    assert not lan.delete("/api/session").json()["authenticated"]
    assert lan.get(url).status_code == 401
    assert lan.get(url, headers={"Cookie": previous}).status_code == 401
    assert token not in caplog.text and token[::-1] not in caplog.text


def test_session_expires_on_server(lan, token, monkeypatch):
    assert lan.post("/api/session", json={"token": token}).status_code == 200
    expired = access.monotonic() + 8 * 3600 + 1
    monkeypatch.setattr(access, "monotonic", lambda: expired)
    assert lan.get("/api/projects").status_code == 401
    assert not lan.get("/api/session").json()["authenticated"]


def test_lan_cannot_edit_ai_settings(lan, token):
    for host in ("127.0.0.1", "localhost", "192.0.2.1"):
        headers = {"Authorization": f"Bearer {token}", "host": host, "X-Forwarded-For": "127.0.0.1"}
        assert lan.put("/api/ai/settings", json={}, headers=headers).status_code == 403
        assert lan.delete("/api/ai/settings", headers=headers).status_code == 403


def test_local_settings_require_local_host_and_peer(tmp_path, token):
    app = create_app(tmp_path / "home", tmp_path / "dist", access_token=token)
    with TestClient(app, base_url="https://localhost", client=("127.0.0.1", 4321)) as client:
        response = client.post("/api/session", json={"token": token})
        assert "secure" in response.headers["set-cookie"].lower()
        assert client.put("/api/ai/settings", json={}, headers={"host": "192.0.2.1"}).status_code == 403
        assert client.put("/api/ai/settings", json={}).status_code != 403


def test_refuse_lan_without_a_strong_token(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["codelens", "--host", "0.0.0.0"])
    monkeypatch.setattr(uvicorn.Server, "run", lambda _: pytest.fail("server must not start"))
    for value in (None, secrets.token_urlsafe(8), "x" * 40, secrets.token_urlsafe(32) + " "):
        monkeypatch.delenv("CODELENS_ACCESS_TOKEN", raising=False)
        if value is not None:
            monkeypatch.setenv("CODELENS_ACCESS_TOKEN", value)
        assert launcher.main() == 1
        output = capsys.readouterr()
        assert "CODELENS_ACCESS_TOKEN" in output.err and (not value or value not in output.err + output.out)


@pytest.mark.parametrize("lan_mode", [True, False])
def test_launcher_waits_for_server_without_passing_token_on_command_line(
    monkeypatch, token, tmp_path, lan_mode
):
    args = ["codelens", "--home", str(tmp_path / "home"), "--port", "8766"]
    if lan_mode:
        args.extend(["--host", "0.0.0.0", "--no-browser"])
        monkeypatch.setenv("CODELENS_ACCESS_TOKEN", token)
    else:
        args.append("--browser")
        monkeypatch.delenv("CODELENS_ACCESS_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(launcher, "_port_in_use", lambda port: False)
    opened = Event()
    launch = Mock(side_effect=lambda _: opened.set())
    monkeypatch.setattr(launcher, "_open_window", launch)

    async def mock_startup(server, sockets=None):
        assert not launch.called
        assert "CODELENS_ACCESS_TOKEN" not in os.environ
        assert server.config.host == ("0.0.0.0" if lan_mode else "127.0.0.1")
        assert server.config.proxy_headers is False and server.config.access_log is False
        server.started = True

    def mock_run(server):
        with TestClient(server.config.app, base_url="http://localhost") as client:
            assert client.get("/api/session").json()["required"] is lan_mode
            assert server.config.app.state.ends_with_window is not lan_mode
            asyncio.run(server.startup())

    monkeypatch.setattr(uvicorn.Server, "startup", mock_startup)
    monkeypatch.setattr(uvicorn.Server, "run", mock_run)
    assert launcher.main() == 0
    if lan_mode:
        launch.assert_not_called()
    else:
        assert opened.wait(2)
        launch.assert_called_once_with("http://127.0.0.1:8766")


def test_desktop_window_and_browser_fallback(monkeypatch, tmp_path):
    url = "http://127.0.0.1:8765"
    browser = tmp_path / "Microsoft/Edge/Application/msedge.exe"
    browser.parent.mkdir(parents=True)
    browser.touch()
    popen, fallback = Mock(), Mock()

    def launch(args, *, env):
        if "CODELENS_AI_API_KEY" in env:
            pytest.fail("API key inherited by browser")
        popen(args)

    monkeypatch.setenv("CODELENS_AI_API_KEY", secrets.token_urlsafe(32))
    monkeypatch.setattr(launcher.subprocess, "Popen", launch)
    monkeypatch.setattr(launcher.webbrowser, "open", fallback)
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    launcher._open_window(url)
    popen.assert_called_once_with([str(browser), f"--app={url}"])
    fallback.assert_not_called()
    popen.side_effect = OSError
    launcher._open_window(url)
    fallback.assert_called_once_with(url)
