"""Local provider configuration and the OpenAI-compatible chat completions boundary."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .errors import CodeLensError
from .paths import APP_ROOT

APP_ENV = APP_ROOT / ".env"
MAX_RESPONSE = 512 * 1024


class Settings(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True, frozen=True)
    base_url: str = Field(default="", max_length=1500)
    model: str = Field(default="", max_length=200)
    format: Literal["json_schema", "json_object", "prompt"] = "json_schema"
    local: bool = False
    api_key: SecretStr = SecretStr("")

    @property
    def key(self) -> str:
        return self.api_key.get_secret_value()

    def public(self) -> dict:
        return {
            **self.model_dump(exclude={"api_key"}),
            "has_key": bool(self.key),
            "ready": bool(self.base_url and self.model and (self.key or self.local)),
        }

    def check(self, previous: str = "") -> None:
        try:
            url = urlsplit(self.base_url)
            port = url.port
            host = url.hostname
        except ValueError:
            raise CodeLensError("端点地址格式有误。") from None
        if (
            not host
            or port == 0
            or url.scheme not in ("http", "https")
            or url.username is not None
            or any(ch in self.base_url for ch in "?\\#")
            or not self.base_url.isascii()
            or any(ord(ch) <= 32 or ord(ch) == 127 for ch in self.base_url)
        ):
            raise CodeLensError("请填写 HTTP(S) 接口地址，凭据、查询参数和片段不能写在地址中。")
        if self.local and host not in ("127.0.0.1", "localhost", "::1"):
            raise CodeLensError("免密模式仅支持本机回环地址（127.0.0.1、localhost 或 ::1）。")
        if self.local and self.key:
            raise CodeLensError("免密模式不需要 API 密钥，请清空密钥栏。")
        if not self.model or any(ord(ch) < 32 for ch in self.model):
            raise CodeLensError("请填写服务端提供的模型名。")
        if len(self.key) > 4096 or any(not 33 <= ord(ch) <= 126 for ch in self.key):
            raise CodeLensError("密钥长度或格式有误。")
        if any(key and (key in unquote(self.base_url) or key in self.model) for key in (self.key, previous)):
            raise CodeLensError("凭据只能填在密钥栏中。")


def _env_file(path: Path) -> dict[str, str]:
    values = {}
    if path.is_file():
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = raw.strip().partition("=")
            if sep and name.strip().startswith("CODELENS_AI_"):
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                    value = value[1:-1]
                values[name.strip()] = value
    return values


class Preferences:
    def __init__(self, home: Path):
        self.path = home / "ai.json"
        self.lock = threading.RLock()

    def read(self) -> Settings:
        with self.lock:
            try:
                if self.path.exists():
                    settings = Settings.model_validate_json(self.path.read_bytes())
                else:
                    env = _env_file(APP_ENV)
                    for source in (_env_file(self.path.parent / ".env"), os.environ):
                        endpoint = source.get("CODELENS_AI_BASE_URL")
                        if endpoint is not None and endpoint != env.get("CODELENS_AI_BASE_URL"):
                            env.pop("CODELENS_AI_API_KEY", None)
                        env.update({k: v for k, v in source.items() if k.startswith("CODELENS_AI_")})
                    if not any(
                        env.get("CODELENS_AI_" + k) for k in ("BASE_URL", "MODEL", "API_KEY", "LOCAL")
                    ):
                        return Settings()
                    settings = Settings(
                        base_url=env.get("CODELENS_AI_BASE_URL", ""),
                        model=env.get("CODELENS_AI_MODEL", ""),
                        api_key=env.get("CODELENS_AI_API_KEY", ""),
                        local=env.get("CODELENS_AI_LOCAL") == "1",
                        format=env.get("CODELENS_AI_FORMAT", "json_schema"),
                    )
                settings.check()
                return settings
            except (ValueError, OSError, CodeLensError):
                raise CodeLensError("AI 配置无效，请重新保存或检查本机环境变量和 .env。") from None

    def save(self, incoming: Settings) -> Settings:
        with self.lock:
            try:
                old = self.read()
            except CodeLensError:
                old = Settings()
            if (
                "api_key" not in incoming.model_fields_set
                and not incoming.local
                and incoming.base_url == old.base_url
            ):
                incoming = incoming.model_copy(update={"api_key": old.api_key})
            incoming.check(old.key)
            data = {**incoming.model_dump(exclude={"api_key"}), "api_key": incoming.key}
            try:
                with tempfile.TemporaryDirectory(dir=self.path.parent) as folder:
                    with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w", encoding="utf8") as out:
                        json.dump(data, out, ensure_ascii=False)
                    os.replace(out.name, self.path)
            except OSError:
                raise CodeLensError("无法写入本机 AI 设置，请检查数据目录权限。") from None
            return incoming

    def reset(self) -> Settings:
        with self.lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                raise CodeLensError("无法移除本机 AI 设置。") from None
            return self.read()


def complete(settings: Settings, messages: list[dict], schema: dict) -> str:
    payload = {"model": settings.model, "messages": messages, "stream": False}
    if settings.format == "json_schema":
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": schema["title"],
                "strict": True,
                "schema": schema,
            },
        }
    elif settings.format == "json_object":
        payload["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if settings.key:
        headers["Authorization"] = "Bearer " + settings.key
    url = urlsplit(settings.base_url)
    path = url.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    # Send a single request, without redirect forwarding or HTTP client debug logs.
    connection = HTTPSConnection if url.scheme == "https" else HTTPConnection
    client = connection(url.hostname, url.port, timeout=180)
    client.set_debuglevel(0)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf8")
        client.request("POST", path, body=body, headers=headers)
        with client.getresponse() as response:
            if response.status in (401, 403):
                raise CodeLensError("模型服务拒绝了凭据，请检查密钥与模型权限。", 502)
            if response.status == 429:
                raise CodeLensError("模型服务暂时限流，请稍后再试。", 503)
            if response.status != 200:
                raise CodeLensError("模型请求失败，请检查端点、模型名和输出格式兼容性。", 502)
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise CodeLensError("模型响应过大，请缩小切片。", 502)
            content = json.loads(raw)["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError
            return content
    except (TimeoutError, OSError, HTTPException):
        raise CodeLensError("无法连接模型服务或等待超时，请检查网络与端点。", 502) from None
    except (ValueError, KeyError, TypeError, IndexError, RecursionError):
        raise CodeLensError("模型服务没有返回有效的 Chat Completions 响应。", 502) from None
    finally:
        client.close()
