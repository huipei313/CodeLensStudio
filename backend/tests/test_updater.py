import hashlib
import json
import secrets
import time
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from codelens import updater
from codelens.api import create_app


class _FakeResponse:
    def __init__(self, status_code=200, json_data=None, content=b"", url="", headers=None, history=()):
        self.status_code = status_code
        self._json = json_data
        self._content = content
        self.url = url
        self.headers = headers or {"content-length": str(len(content))}
        self.history = list(history)

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("GET", self.url or "https://api.github.com/")
            raise httpx.HTTPStatusError("err", request=req, response=httpx.Response(self.status_code, request=req))

    def json(self):
        return self._json

    def iter_bytes(self, chunk_size=65536):
        for i in range(0, len(self._content), chunk_size):
            yield self._content[i : i + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _release_payload(tag="v0.5.1", published="2026-12-27T12:00:00Z", setup_digest="", meta_url=""):
    assets = [
        {
            "name": "CodeLensStudio-Setup-0.5.1.exe",
            "browser_download_url": "https://github.com/huipei313/CodeLensStudio/releases/download/v0.5.1/CodeLensStudio-Setup-0.5.1.exe",
            "size": 100,
            "digest": f"sha256:{setup_digest}" if setup_digest else "",
        }
    ]
    if meta_url:
        assets.append({"name": "update.json", "browser_download_url": meta_url, "size": 120})
    return {
        "tag_name": tag,
        "published_at": published,
        "body": "Bug fixes and improvements",
        "html_url": "https://github.com/huipei313/CodeLensStudio/releases/tag/v0.5.1",
        "assets": assets,
    }


def _patch_client(monkeypatch, release_resp, meta_resp=None):
    class FakeClient:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get(self, url):
            if isinstance(release_resp, Exception):
                raise release_resp
            return release_resp

        def stream(self, _method, url):
            if meta_resp is not None:
                return meta_resp
            return _FakeResponse(status_code=404, url=url)

    monkeypatch.setattr(updater.httpx, "Client", FakeClient)


def test_version_and_build_comparison(tmp_path, monkeypatch):
    u = updater.Updater(tmp_path, lambda _p: None)
    u._local = {"version": "0.5.0", "commit": "a" * 40, "built_at": "2026-12-27T10:00:00Z"}

    # Higher version -> has_update=True, reason="version"
    _patch_client(monkeypatch, _FakeResponse(json_data=_release_payload(tag="v0.5.1")))
    status = u.check(force=True)
    assert status["has_update"] is True and status["reason"] == "version"
    assert status["latest_version"] == "0.5.1"

    # Same version, newer commit -> has_update=True, reason="build"
    meta_url = "https://github.com/huipei313/CodeLensStudio/releases/download/v0.5.0/update.json"
    meta = {
        "version": "0.5.0",
        "commit": "b" * 40,
        "published_at": "2026-12-27T12:00:00Z",
        "setup_sha256": "c" * 64,
    }
    _patch_client(
        monkeypatch,
        _FakeResponse(json_data=_release_payload(tag="v0.5.0", meta_url=meta_url)),
        meta_resp=_FakeResponse(content=json.dumps(meta).encode(), url=meta_url),
    )
    status = u.check(force=True)
    assert status["has_update"] is True and status["reason"] == "build"
    assert status["latest_commit"] == "b" * 40

    # Same version, same commit -> has_update=False
    meta["commit"] = "a" * 40
    _patch_client(
        monkeypatch,
        _FakeResponse(json_data=_release_payload(tag="v0.5.0", meta_url=meta_url)),
        meta_resp=_FakeResponse(content=json.dumps(meta).encode(), url=meta_url),
    )
    status = u.check(force=True)
    assert status["has_update"] is False and status["reason"] == ""


def test_silent_check_swallows_network_errors_and_manual_raises(tmp_path, monkeypatch):
    u = updater.Updater(tmp_path, lambda _p: None)
    _patch_client(monkeypatch, httpx.ConnectError("offline"))

    status = u.check(force=False)
    assert status["checked"] is True and status["error"] == "" and status["has_update"] is False

    with pytest.raises(updater.CodeLensError) as err:
        u.check(force=True)
    assert err.value.status == 503


def test_sha256_verification_and_tamper_rejection(tmp_path, monkeypatch):
    good_bytes = b"MZ" + b"payload-ok" * 20
    good_sha = hashlib.sha256(good_bytes).hexdigest()
    u = updater.Updater(tmp_path, Mock())
    u._local = {"version": "0.5.0", "commit": "", "built_at": ""}

    # Tampered payload must fail verification and clean up .part file.
    _patch_client(monkeypatch, _FakeResponse(json_data=_release_payload(setup_digest=good_sha)))
    u.check(force=True)
    tampered = b"MZ" + b"tampered!!" * 20
    monkeypatch.setattr(
        updater.httpx,
        "stream",
        lambda *_a, **_k: _FakeResponse(
            content=tampered,
            url="https://objects.githubusercontent.com/pkg/CodeLensStudio-Setup-0.5.1.exe",
        ),
    )
    u.apply("download", None)
    deadline = time.monotonic() + 5
    while u.status()["job"]["state"] in ("downloading", "verifying") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert u.status()["job"]["state"] == "error"
    assert "SHA-256" in u.status()["job"]["error"]
    assert not list((tmp_path / "updates").glob("*.part"))
    assert not (tmp_path / "updates" / "CodeLensStudio-Setup-0.5.1.exe").exists()

    # Valid payload succeeds and reveals file.
    monkeypatch.setattr(
        updater.httpx,
        "stream",
        lambda *_a, **_k: _FakeResponse(
            content=good_bytes,
            url="https://objects.githubusercontent.com/pkg/CodeLensStudio-Setup-0.5.1.exe",
        ),
    )
    u.apply("download", None)
    deadline = time.monotonic() + 5
    while u.status()["job"]["state"] in ("downloading", "verifying") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert u.status()["job"]["state"] == "downloaded"
    assert (tmp_path / "updates" / "CodeLensStudio-Setup-0.5.1.exe").read_bytes() == good_bytes


def test_untrusted_host_rejected(tmp_path, monkeypatch):
    u = updater.Updater(tmp_path, Mock())
    assert not updater._trusted_url("http://github.com/a")
    assert not updater._trusted_url("https://evil.example/CodeLensStudio-Setup-0.5.1.exe")
    payload = b"MZ" + b"ok" * 10
    _patch_client(monkeypatch, _FakeResponse(json_data=_release_payload()))
    u.check(force=True)
    monkeypatch.setattr(
        updater.httpx,
        "stream",
        lambda *_a, **_k: _FakeResponse(content=payload, url="https://evil.example/bad.exe"),
    )
    u.apply("download", None)
    deadline = time.monotonic() + 5
    while u.status()["job"]["state"] in ("downloading", "verifying") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert u.status()["job"]["state"] == "error"
    assert "不受信任" in u.status()["job"]["error"]


def test_installed_overwrite_launches_detached_setup_and_quits(tmp_path, monkeypatch):
    app_root = tmp_path / "app"
    app_root.mkdir()
    (app_root / "install.manifest").write_text("CodeLensStudio.exe\n", encoding="utf-8")
    payload = b"MZ" + b"real-setup" * 10
    sha = hashlib.sha256(payload).hexdigest()

    monkeypatch.setattr(updater, "FROZEN", True)
    monkeypatch.setattr(updater, "APP_ROOT", app_root)
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setenv("CODELENS_AI_API_KEY", "secret-should-not-leak")

    popen = Mock()
    quit_cb = Mock()
    monkeypatch.setattr(updater.subprocess, "Popen", popen)
    monkeypatch.setattr(
        updater.httpx,
        "stream",
        lambda *_a, **_k: _FakeResponse(
            content=payload,
            url="https://release-assets.githubusercontent.com/pkg/CodeLensStudio-Setup-0.5.1.exe",
        ),
    )

    u = updater.Updater(tmp_path / "home", Mock())
    _patch_client(monkeypatch, _FakeResponse(json_data=_release_payload(setup_digest=sha)))
    u.check(force=True)
    assert u.can_overwrite and u.install_mode == "installed"

    u.apply("overwrite", quit_cb)
    deadline = time.monotonic() + 5
    while u.status()["job"]["state"] in ("downloading", "verifying") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert u.status()["job"]["state"] == "installing"
    popen.assert_called_once()
    cmd = popen.call_args.args[0]
    kwargs = popen.call_args.kwargs
    assert cmd[1:4] == ["/S", "/AUTORESTART", f"/D={app_root}"]
    assert Path(kwargs["cwd"]) == tmp_path / "home" / "updates"
    assert "CODELENS_AI_API_KEY" not in kwargs["env"]
    time.sleep(0.6)
    quit_cb.assert_called_once()


def test_update_endpoints_refused_remotely(tmp_path):
    token = secrets.token_urlsafe(32)
    app = create_app(tmp_path / "home", tmp_path / "dist", access_token=token)
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app, base_url="http://192.0.2.1", client=("192.0.2.7", 1), headers=headers) as client:
        assert client.get("/api/system/update").status_code == 403
        assert client.post("/api/system/update/check").status_code == 403
        assert client.post("/api/system/update/apply", json={"action": "download"}).status_code == 403
