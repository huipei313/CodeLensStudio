"""Project register definitions and the public CMSIS-SVD data cache."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
import zlib
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .errors import CodeLensError
from .store import Store, pack, unpack
from .svd_parser import MAX_BYTES, parse_svd
from .workspace import Studio

INDEX = "https://api.github.com/repos/cmsis-svd/cmsis-svd-data/git/trees/HEAD?recursive=1"
RAW = "https://raw.githubusercontent.com/cmsis-svd/cmsis-svd-data/HEAD/"


def _download(url: str) -> bytes:
    for attempt in range(3):
        try:
            with httpx.stream("GET", url, timeout=10, headers={"User-Agent": "SVD-reader"}) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_BYTES:
                        raise CodeLensError("远端数据超过 32 MB，请改用本地 SVD。")
                return bytes(data)
        except httpx.HTTPError as exc:
            if attempt == 2 or (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500):
                raise CodeLensError("无法连接公开 SVD 数据源，请检查网络或导入本地文件。", 503) from exc
            time.sleep(0.25 * (attempt + 1))


def _save(path: Path, data: bytes) -> None:
    temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        temp.write_bytes(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _cached_index(path: Path) -> list[str]:
    try:
        names = json.loads(path.read_bytes())
    except (ValueError, OSError):
        return []
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        return []
    return names


def _index(folder: Path, refresh: bool) -> tuple[list[str], str]:
    path = folder / "index.json"
    cached = _cached_index(path)
    if cached and not refresh and time.time() - path.stat().st_mtime < 86400:
        return cached, "使用本地索引"
    try:
        tree = json.loads(_download(INDEX))["tree"]
        names = [entry["path"] for entry in tree if entry["type"] == "blob"]
        names = [name for name in names if name.startswith("data/") and name.lower().endswith(".svd")]
        if not names:
            raise ValueError
    except (CodeLensError, ValueError, TypeError, KeyError, AttributeError) as error:
        if cached:
            return cached, "无法更新索引，已使用离线缓存。"
        raise CodeLensError("无法获取 SVD 索引，请检查网络或导入本地文件。", 503) from error
    _save(path, json.dumps(names).encode())
    return names, "索引已更新"


def _cache(folder: Path, path: str) -> Path:
    return folder / (hashlib.sha256(path.encode()).hexdigest() + ".svd")


def load_device(store: Store, pid: str) -> dict | None:
    path = store.home / "svd" / f"{pid}.device"
    try:
        return unpack(path.read_bytes()) if path.exists() else None
    except (OSError, ValueError, zlib.error) as error:
        raise CodeLensError("无法读取缓存的设备定义，请重新导入 SVD。") from error


class Selection(BaseModel):
    path: str = Field(min_length=1, max_length=500)


def register(app: FastAPI, studio: Studio, store: Store) -> None:
    folder = store.home / "svd"
    folder.mkdir(exist_ok=True)
    prefix = "/api/projects/{pid}/svd"

    def active(pid: str) -> Path:
        studio.workspace(pid)
        return folder / f"{pid}.device"

    def activate(path: Path, data: bytes, cache: Path | None = None) -> dict:
        device = parse_svd(data)
        if cache is not None:
            _save(cache, data)
        _save(path, pack(device))
        return device

    @app.get(prefix)
    def device(pid: str) -> dict | None:
        studio.workspace(pid)
        return load_device(store, pid)

    @app.post(prefix)
    async def upload(pid: str, request: Request) -> dict:
        target = active(pid)
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise CodeLensError("SVD 文件不能超过 32 MB。", 413)
        return await run_in_threadpool(activate, target, bytes(data))

    @app.get(prefix + "/index")
    def search(pid: str, q: str = Query(min_length=1, max_length=100), refresh: bool = False) -> dict:
        studio.workspace(pid)
        names, message = _index(folder, refresh)
        matches = [name for name in names if q.strip().casefold() in name.casefold()]
        matches.sort(key=lambda name: (not _cache(folder, name).exists(), name.lower()))
        return {
            "total": len(matches),
            "message": message,
            "results": [{"path": name, "cached": _cache(folder, name).exists()} for name in matches[:100]],
        }

    @app.post(prefix + "/online")
    def online(pid: str, body: Selection) -> dict:
        target = active(pid)
        path = body.path
        index = folder / "index.json"
        if path not in _cached_index(index):
            raise CodeLensError("请从公开索引的搜索结果中选择设备。")
        cached = _cache(folder, path)
        if cached.exists():
            return activate(target, cached.read_bytes())
        return activate(target, _download(RAW + quote(path)), cached)
