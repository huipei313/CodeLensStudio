"""GitHub Releases update checker, SHA-256 verifier, and manual overwrite launcher."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from pydantic import BaseModel, ConfigDict

from . import __version__
from .errors import CodeLensError
from .paths import APP_ROOT, FROZEN
from .process import HIDDEN, clean_env
from .store import Store

log = logging.getLogger(__name__)

DEFAULT_REPO = "huipei313/CodeLensStudio"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_TRUSTED_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
_SETUP_RE = re.compile(r"^CodeLensStudio-Setup-[A-Za-z0-9._-]+\.exe$")
_PORTABLE_RE = re.compile(r"^CodeLensStudio-[A-Za-z0-9._-]+-portable\.zip$")
_CHECK_INTERVAL = 1800.0
_MAX_META_BYTES = 64 * 1024
_MAX_ASSET_BYTES = 256 * 1024 * 1024
_PACKAGE = Path(__file__).resolve().parent


class UpdateAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["overwrite", "download"]


def _configured_repo() -> str:
    raw = os.environ.get("CODELENS_UPDATE_REPO", "").strip()
    return raw if _REPO_RE.fullmatch(raw) else DEFAULT_REPO


def _version_tuple(value: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", value or "")[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


def _parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _trusted_url(url: str) -> bool:
    if not url:
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "").lower() in _TRUSTED_HOSTS


def _extract_digest(raw: str | None) -> str:
    if not isinstance(raw, str):
        return ""
    value = raw.strip().lower().removeprefix("sha256:")
    return value if re.fullmatch(r"[0-9a-f]{64}", value) else ""


def _magic_ok(path: Path, is_zip: bool) -> bool:
    try:
        with path.open("rb") as stream:
            head = stream.read(4)
    except OSError:
        return False
    return head.startswith(b"PK\x03\x04") if is_zip else head.startswith(b"MZ")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _install_mode() -> str:
    if not FROZEN:
        return "source"
    return "installed" if (APP_ROOT / "install.manifest").is_file() else "portable"


def _local_build() -> dict[str, str]:
    info = {"version": __version__, "commit": "", "built_at": ""}
    meta_file = _PACKAGE / "build.json"
    if meta_file.is_file():
        try:
            loaded = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                info["version"] = str(loaded.get("version") or __version__)
                info["commit"] = str(loaded.get("commit") or "").strip()
                info["built_at"] = str(loaded.get("built_at") or "").strip()
        except (OSError, ValueError, TypeError):
            pass
    if not FROZEN and not info["commit"]:
        try:
            proc = subprocess.run(
                ["git", "-C", str(APP_ROOT), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
                env=clean_env(),
                creationflags=HIDDEN,
            )
            if proc.returncode == 0:
                info["commit"] = proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return info


@dataclass
class _Asset:
    name: str
    url: str
    size: int = 0
    sha256: str = ""


@dataclass
class _Job:
    state: str = "idle"
    action: str = ""
    done_bytes: int = 0
    total_bytes: int = 0
    file_path: str = ""
    error: str = ""

    def as_dict(self) -> dict:
        return {
            "state": self.state,
            "action": self.action,
            "done_bytes": self.done_bytes,
            "total_bytes": self.total_bytes,
            "file_path": self.file_path,
            "error": self.error,
        }


@dataclass
class _Release:
    version: str = ""
    commit: str = ""
    published_at: str = ""
    notes: str = ""
    html_url: str = ""
    setup: _Asset | None = None
    portable: _Asset | None = None


@dataclass
class Updater:
    home: Path
    reveal: Callable[[Path], None]
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    _local: dict[str, str] = field(init=False)
    _checked_at: float = field(default=0.0, init=False)
    _release: _Release | None = field(default=None, init=False)
    _has_update: bool = field(default=False, init=False)
    _reason: str = field(default="", init=False)
    _message: str = field(default="", init=False)
    _error: str = field(default="", init=False)
    _job: _Job = field(default_factory=_Job, init=False)

    def __post_init__(self) -> None:
        self._local = _local_build()

    @property
    def install_mode(self) -> str:
        return _install_mode()

    @property
    def can_overwrite(self) -> bool:
        return sys.platform == "win32" and self.install_mode in ("installed", "portable")

    @property
    def updates_dir(self) -> Path:
        return self.home / "updates"

    def status(self) -> dict:
        with self._lock:
            release = self._release
            return {
                "repo": _configured_repo(),
                "current_version": self._local["version"],
                "current_commit": self._local["commit"],
                "current_built_at": self._local["built_at"],
                "install_mode": self.install_mode,
                "can_overwrite": self.can_overwrite,
                "checked": self._checked_at > 0,
                "checked_at": self._checked_at,
                "has_update": self._has_update,
                "reason": self._reason,
                "latest_version": release.version if release else "",
                "latest_commit": release.commit if release else "",
                "published_at": release.published_at if release else "",
                "notes": release.notes if release else "",
                "html_url": release.html_url if release else "",
                "setup_name": release.setup.name if release and release.setup else "",
                "setup_size": release.setup.size if release and release.setup else 0,
                "portable_name": release.portable.name if release and release.portable else "",
                "portable_size": release.portable.size if release and release.portable else 0,
                "message": self._message,
                "error": self._error,
                "job": self._job.as_dict(),
            }

    def _compare(self, release: _Release) -> tuple[bool, str]:
        local_ver = _version_tuple(self._local["version"])
        remote_ver = _version_tuple(release.version)
        if remote_ver > local_ver:
            return True, "version"
        if remote_ver == local_ver:
            local_commit = self._local["commit"]
            remote_commit = release.commit
            if local_commit and remote_commit and remote_commit != local_commit:
                remote_dt = _parse_iso(release.published_at)
                local_dt = _parse_iso(self._local["built_at"])
                if remote_dt is None or local_dt is None or remote_dt > local_dt:
                    return True, "build"
        return False, ""

    def _fetch_meta(self, client: httpx.Client, url: str) -> dict:
        if not _trusted_url(url):
            return {}
        try:
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                if not _trusted_url(str(resp.url)) or any(not _trusted_url(str(r.url)) for r in resp.history):
                    return {}
                buf = bytearray()
                for chunk in resp.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > _MAX_META_BYTES:
                        return {}
            data = json.loads(buf.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (httpx.HTTPError, ValueError, OSError):
            return {}

    def check(self, force: bool = False) -> dict:
        with self._lock:
            now = time.time()
            if not force and self._checked_at > 0 and now - self._checked_at < _CHECK_INTERVAL:
                return self.status()
        repo = _configured_repo()
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"CodeLens-Studio/{__version__}",
        }
        try:
            with httpx.Client(timeout=10, follow_redirects=True, headers=headers) as client:
                response = client.get(f"https://api.github.com/repos/{repo}/releases/latest")
                if response.status_code == 404:
                    with self._lock:
                        self._checked_at = time.time()
                        self._release = None
                        self._has_update = False
                        self._reason = ""
                        self._message = "远端暂未发布版本。"
                        self._error = ""
                    return self.status()
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    raise TypeError("invalid release payload")
                raw_assets = data.get("assets") or []
                setup: _Asset | None = None
                portable: _Asset | None = None
                meta_url = ""
                for item in raw_assets:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or "")
                    url = str(item.get("browser_download_url") or "")
                    size = int(item.get("size") or 0)
                    digest = _extract_digest(item.get("digest"))
                    if name == "update.json" and _trusted_url(url):
                        meta_url = url
                    elif _SETUP_RE.fullmatch(name) and _trusted_url(url):
                        setup = _Asset(name=name, url=url, size=size, sha256=digest)
                    elif _PORTABLE_RE.fullmatch(name) and _trusted_url(url):
                        portable = _Asset(name=name, url=url, size=size, sha256=digest)
                meta = self._fetch_meta(client, meta_url) if meta_url else {}
        except (httpx.HTTPError, ValueError, TypeError, OSError) as exc:
            log.debug("update check failed: %s", exc)
            with self._lock:
                self._checked_at = time.time()
                self._error = "" if not force else "无法连接 GitHub Releases，请检查网络后重试。"
            if force:
                raise CodeLensError("无法连接 GitHub Releases，请检查网络后重试。", 503) from exc
            return self.status()

        tag = str(data.get("tag_name") or "").lstrip("vV")
        meta_ver = str(meta.get("version") or "").lstrip("vV")
        if setup and not setup.sha256:
            setup.sha256 = _extract_digest(meta.get("setup_sha256"))
        if portable and not portable.sha256:
            portable.sha256 = _extract_digest(meta.get("portable_sha256"))
        html_url = str(data.get("html_url") or "")
        release = _Release(
            version=meta_ver or tag,
            commit=str(meta.get("commit") or "").strip(),
            published_at=str(meta.get("published_at") or data.get("published_at") or "").strip(),
            notes=str(data.get("body") or "").strip()[:8000],
            html_url=html_url if _trusted_url(html_url) else "",
            setup=setup,
            portable=portable,
        )
        has_update, reason = self._compare(release)
        with self._lock:
            self._checked_at = time.time()
            self._release = release
            self._has_update = has_update
            self._reason = reason
            self._message = "" if has_update else "当前已是最新版本。"
            self._error = ""
        return self.status()

    def _select_asset(self, action: str) -> _Asset:
        release = self._release
        if release is None:
            raise CodeLensError("请先检查更新。", 409)
        if self.install_mode == "portable":
            asset = release.portable if action == "overwrite" else (release.portable or release.setup)
        else:
            asset = release.setup
        if asset is None:
            raise CodeLensError("当前远端版本缺少可用的安装包。", 409)
        if not _trusted_url(asset.url):
            raise CodeLensError("拒绝从不受信任的地址下载更新。", 400)
        return asset

    def apply(self, action: Literal["overwrite", "download"], quit_cb: Callable[[], None] | None) -> dict:
        if action == "overwrite" and not self.can_overwrite:
            raise CodeLensError("源码运行模式不支持原地覆盖安装，请下载安装包或执行 git pull。", 409)
        with self._lock:
            if self._job.state in ("downloading", "verifying", "installing"):
                raise CodeLensError("更新任务正在进行中，请稍候。", 409)
            asset = self._select_asset(action)
            self._job = _Job(state="downloading", action=action, total_bytes=asset.size)
            self._error = ""
        threading.Thread(
            target=self._run_job,
            args=(asset, action, quit_cb),
            name="codelens-update",
            daemon=True,
        ).start()
        return self.status()

    def _run_job(self, asset: _Asset, action: str, quit_cb: Callable[[], None] | None) -> None:
        is_zip = asset.name.lower().endswith(".zip")
        try:
            self.updates_dir.mkdir(parents=True, exist_ok=True)
            target = self.updates_dir / asset.name
            reused = (
                target.is_file()
                and bool(asset.sha256)
                and _magic_ok(target, is_zip)
                and _file_sha256(target) == asset.sha256
            )
            if not reused:
                for old in self.updates_dir.iterdir():
                    if old.is_file():
                        old.unlink(missing_ok=True)
                part = self.updates_dir / f"{asset.name}.{uuid.uuid4().hex[:8]}.part"
                hasher = hashlib.sha256()
                done = 0
                headers = {"User-Agent": f"CodeLens-Studio/{__version__}"}
                try:
                    with httpx.stream("GET", asset.url, follow_redirects=True, timeout=30, headers=headers) as r:
                        r.raise_for_status()
                        if not _trusted_url(str(r.url)) or any(not _trusted_url(str(h.url)) for h in r.history):
                            raise CodeLensError("下载重定向到了不受信任的地址，已中止。")
                        total = int(r.headers.get("content-length") or asset.size or 0)
                        with self._lock:
                            self._job.total_bytes = total
                        with part.open("wb") as stream:
                            for chunk in r.iter_bytes(chunk_size=1 << 16):
                                done += len(chunk)
                                if done > _MAX_ASSET_BYTES:
                                    raise CodeLensError("更新包体积超出限制，已中止。")
                                hasher.update(chunk)
                                stream.write(chunk)
                                with self._lock:
                                    self._job.done_bytes = done
                    with self._lock:
                        self._job.state = "verifying"
                    if not _magic_ok(part, is_zip):
                        raise CodeLensError("下载的文件格式无效，已中止更新。")
                    if asset.sha256 and hasher.hexdigest() != asset.sha256:
                        raise CodeLensError("安装包 SHA-256 校验未通过，已中止更新。")
                    os.replace(part, target)
                finally:
                    part.unlink(missing_ok=True)
            else:
                with self._lock:
                    self._job.done_bytes = target.stat().st_size
                    self._job.total_bytes = target.stat().st_size

            with self._lock:
                self._job.file_path = str(target)

            if action == "download":
                with self._lock:
                    self._job.state = "downloaded"
                if sys.platform == "win32":
                    try:
                        self.reveal(target)
                    except CodeLensError:
                        pass
                return

            with self._lock:
                self._job.state = "installing"
            if self.install_mode == "installed":
                self._launch_setup(target)
            else:
                self._launch_portable(target)
            if quit_cb is not None:
                threading.Timer(0.4, quit_cb).start()
        except CodeLensError as exc:
            with self._lock:
                self._job.state = "error"
                self._job.error = exc.message
        except Exception as exc:
            log.exception("update job failed")
            with self._lock:
                self._job.state = "error"
                self._job.error = f"更新失败：{type(exc).__name__}"

    def _launch_setup(self, installer: Path) -> None:
        flags = 0
        if sys.platform == "win32":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        subprocess.Popen(
            [str(installer), "/S", "/AUTORESTART", f"/D={APP_ROOT}"],
            cwd=str(self.updates_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            env=clean_env(),
            creationflags=flags,
        )

    def _launch_portable(self, archive: Path) -> None:
        staging = self.updates_dir / f"stage-{uuid.uuid4().hex[:8]}"
        staging.mkdir(parents=True, exist_ok=True)
        root_abs = staging.resolve()
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                dest = (staging / member.filename).resolve()
                if root_abs != dest and root_abs not in dest.parents:
                    raise CodeLensError("便携更新包内包含非法路径，已中止更新。")
            zf.extractall(staging)
        exe_candidates = list(staging.rglob("CodeLensStudio.exe"))
        if not exe_candidates:
            raise CodeLensError("便携更新包中未找到 CodeLensStudio.exe。")
        src_dir = exe_candidates[0].parent
        script = self.updates_dir / "apply-portable.ps1"
        pid = os.getpid()
        lines = [
            f"$pidToWait = {pid}",
            "$deadline = (Get-Date).AddSeconds(20)",
            "while ((Get-Process -Id $pidToWait -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {",
            "    Start-Sleep -Milliseconds 200",
            "}",
            f"$src = '{str(src_dir).replace(chr(39), chr(39) * 2)}'",
            f"$dst = '{str(APP_ROOT).replace(chr(39), chr(39) * 2)}'",
            f"$stage = '{str(staging).replace(chr(39), chr(39) * 2)}'",
            "$old = Join-Path $dst '_internal.old'",
            "$newInternal = Join-Path $src '_internal'",
            "$dstInternal = Join-Path $dst '_internal'",
            "Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction SilentlyContinue",
            "if (Test-Path -LiteralPath $dstInternal) { Move-Item -LiteralPath $dstInternal -Destination $old -Force }",
            "Move-Item -LiteralPath $newInternal -Destination $dstInternal -Force",
            "Copy-Item -LiteralPath (Join-Path $src 'CodeLensStudio.exe') -Destination (Join-Path $dst 'CodeLensStudio.exe') -Force",
            "Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction SilentlyContinue",
            "Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue",
            "Start-Process -FilePath (Join-Path $dst 'CodeLensStudio.exe') -WorkingDirectory $dst",
        ]
        script.write_text("\n".join(lines) + "\n", encoding="ascii", errors="replace")
        flags = 0
        if sys.platform == "win32":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(script)],
            cwd=str(self.updates_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            env=clean_env(),
            creationflags=flags,
        )


def register(app: FastAPI, store: Store, reveal: Callable[[Path], None]) -> None:
    updater = Updater(store.home, reveal)
    app.state.updater = updater

    def require_local(request: Request) -> None:
        if not request.state.local:
            raise CodeLensError("这个操作只能在服务所在电脑上使用。", 403)

    @app.get("/api/system/update")
    def update_status(request: Request) -> dict:
        require_local(request)
        return updater.status()

    @app.post("/api/system/update/check")
    def update_check(request: Request, force: bool = False) -> dict:
        require_local(request)
        return updater.check(force=force)

    @app.post("/api/system/update/apply")
    def update_apply(body: UpdateAction, request: Request) -> dict:
        require_local(request)
        return updater.apply(body.action, app.state.quit)
