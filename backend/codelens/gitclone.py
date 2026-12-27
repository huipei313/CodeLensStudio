"""Shallow clone of public GitHub repositories into the application cache."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .errors import CodeLensError
from .process import HIDDEN, clean_env

CLONE_TIMEOUT = 300
ATTEMPTS = 3

_URL = re.compile(
    r"^(?:https?://)?(?:www\.)?github\.com/(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/(?P<repo>[A-Za-z0-9._-]{1,100}?)"
    r"(?:\.git)?(?:/tree/(?P<branch>[A-Za-z0-9._/-]{1,200}?))?/?(?:[?#].*)?$"
)


@dataclass(frozen=True, slots=True)
class RepoRef:
    owner: str
    repo: str
    branch: str = ""

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}.git"

    @property
    def label(self) -> str:
        return f"{self.owner}/{self.repo}" + (f"@{self.branch}" if self.branch else "")

    @property
    def directory(self) -> str:
        branch = ""
        if self.branch:
            if "/" in self.branch:
                digest = hashlib.sha1(self.branch.encode("utf-8")).hexdigest()[:6]
                branch = f"{self.branch.replace('/', '-')}-{digest}"
            else:
                branch = self.branch
        parts = [self.owner, self.repo, *([branch] if branch else [])]
        return "__".join(parts)


def parse_url(url: str) -> RepoRef:
    match = _URL.match(url.strip())
    if match is None or match["repo"] in (".", ".."):
        raise CodeLensError("请粘贴公开 GitHub 仓库地址，例如 https://github.com/owner/repo")
    branch = match["branch"] or ""
    if branch.startswith("-") or ".." in branch:
        raise CodeLensError("分支名无效。")
    return RepoRef(match["owner"], match["repo"], branch)


def remove_tree(path: Path, inside: Path) -> None:
    """Delete a cache directory; refuses anything outside the given cache root."""
    path, inside = path.absolute(), inside.absolute()
    if inside not in path.parents:
        raise ValueError(f"refusing to delete outside the cache: {path}")

    def make_writable(function, target, _error) -> None:
        os.chmod(target, stat.S_IWRITE)
        function(target)

    if path.exists():
        shutil.rmtree(path, onexc=make_writable)


def remove_abandoned(cache: Path) -> None:
    """Closing the application during a clone leaves an incomplete copy. A clone never takes a day."""
    for pattern in (".tmp-*", ".old-*"):
        for path in cache.glob(pattern):
            with contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > 86400:
                    remove_tree(path, cache)


def _run(arguments: list[str], timeout: float) -> tuple[int, str]:
    environment = clean_env(
        GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_LFS_SKIP_SMUDGE="1", LC_ALL="C"
    )
    process = subprocess.Popen(
        ["git", *arguments],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=environment,
        creationflags=HIDDEN,
    )
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        # git starts a separate transfer process, which would keep the target directory locked.
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                capture_output=True,
                check=False,
                creationflags=HIDDEN,
            )
        process.kill()
        process.communicate()
        raise
    return process.returncode, output.decode("utf-8", "replace")


def _explain(output: str, ref: RepoRef) -> tuple[str, bool]:
    """Readable message for a failed clone, and whether trying again could help."""
    text = output.lower()
    if "remote branch" in text and "not found" in text:
        return f"仓库 {ref.owner}/{ref.repo} 中没有分支 {ref.branch}。", False
    if any(s in text for s in ("not found", "could not read username", "authentication failed", "terminal prompts")):
        return f"找不到公开仓库 {ref.owner}/{ref.repo}。请检查地址；私有仓库暂不支持。", False
    if "no space left" in text:
        return "磁盘空间不足，无法克隆仓库。", False
    if "could not resolve" in text:
        return "无法解析 github.com，请检查网络或代理设置。", True
    network = ("timed out", "failed to connect", "connection", "early eof", "rpc failed", "ssl", "recv failure")
    if any(s in text for s in network):
        return "连接 GitHub 失败，请检查网络或代理设置后重试。", True
    last = next((line for line in reversed(output.strip().splitlines()) if line.strip()), "未知错误")
    return f"克隆失败：{last[:200]}", True


def clone(
    ref: RepoRef,
    cache: Path,
    report: Callable[[str], None] = lambda _message: None,
    *,
    source: str | None = None,
    timeout: float = CLONE_TIMEOUT,
    attempts: int = ATTEMPTS,
    backoff: float = 2.0,
) -> tuple[Path, str]:
    """Clone into the cache and return (directory, commit). An existing copy is replaced only on success."""
    if shutil.which("git") is None:
        raise CodeLensError("没有找到 git，请先安装 Git 并确认它在 PATH 中。")
    target = cache / ref.directory
    message = ""
    for attempt in range(1, attempts + 1):
        report(f"正在克隆 {ref.label}" + (f"（第 {attempt} 次尝试）" if attempt > 1 else ""))
        staging = cache / f".tmp-{uuid.uuid4().hex[:8]}"
        command = [
            "-c", "core.longpaths=true", "-c", "core.symlinks=false", "-c", "core.autocrlf=false",
            "-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=30",
            "clone", "--depth", "1", "--single-branch", "--no-tags",
            *(["--branch", ref.branch] if ref.branch else []),
            "--", source or ref.url, str(staging),
        ]  # fmt: skip
        try:
            code, output = _run(command, timeout)
            if code == 0:
                rev_code, revision = _run(["-C", str(staging), "rev-parse", "HEAD"], 30)
                if rev_code != 0 or not revision.strip():
                    message, retry = "仓库中没有任何提交，无法导入。", False
                else:
                    remove_tree(staging / ".git", cache)
                    backup: Path | None = None
                    try:
                        if target.exists():
                            backup = cache / f".old-{uuid.uuid4().hex[:8]}"
                            os.replace(target, backup)
                        os.replace(staging, target)
                    except OSError as error:
                        if backup is not None and backup.exists() and not target.exists():
                            with contextlib.suppress(OSError):
                                os.replace(backup, target)
                        raise CodeLensError("无法更新本地克隆缓存，请确认文件未被其他程序占用。", 500) from error
                    if backup is not None:
                        with contextlib.suppress(OSError):
                            remove_tree(backup, cache)
                    return target, revision.strip()
            else:
                message, retry = _explain(output, ref)
        except subprocess.TimeoutExpired:
            message, retry = f"克隆超过 {timeout:.0f} 秒仍未完成，请检查网络或改用本地目录。", True
        finally:
            with contextlib.suppress(OSError):
                remove_tree(staging, cache)
        if not retry:
            break
        if attempt < attempts:
            time.sleep(backoff * attempt)
    raise CodeLensError(message, 502)
