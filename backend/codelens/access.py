"""Local access controls and optional token-authenticated browser sessions."""

from __future__ import annotations

import secrets
from ipaddress import ip_address
from time import monotonic

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import APP_HEADER, APP_NAME

_LOCAL_HOSTS = ("127.0.0.1", "localhost")
_COOKIE = "codelens_session"
_LIFETIME = 8 * 60 * 60


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr = Field(max_length=512)


def validate_token(token: str) -> None:
    if not (
        32 <= len(token) <= 512
        and token.isascii()
        and token.isprintable()
        and " " not in token
        and len(set(token)) >= 8
    ):
        raise ValueError(
            "请将 CODELENS_ACCESS_TOKEN 设为 32 至 512 位随机可打印 ASCII 字符，不含空格，至少 8 种不同字符。"
        )


def register(app: FastAPI, access_token: str | None, *, control_token: str | None = None) -> None:
    required = access_token is not None
    if required:
        validate_token(access_token)
    sessions: dict[str, float] = {}

    def matches(value: str, expected: str | None = access_token) -> bool:
        return expected is not None and value.isascii() and secrets.compare_digest(value, expected)

    def bearer(request: Request) -> str | None:
        if "authorization" not in request.headers:
            return None
        scheme, _, value = request.headers["authorization"].partition(" ")
        return value if scheme.lower() == "bearer" else None

    def authorized(request: Request) -> bool:
        if not required:
            return True
        if "authorization" in request.headers:
            value = bearer(request)
            return value is not None and matches(value)
        return sessions.get(request.cookies.get(_COOKIE, ""), 0) > monotonic()

    def local_control(request: Request) -> bool:
        if control_token is None or not request.state.local or request.method != "POST":
            return False
        if request.scope["path"] not in {"/api/system/quit", "/api/system/activate"}:
            return False
        value = bearer(request)
        return value is not None and matches(value, control_token)

    @app.middleware("http")
    async def check_access(request: Request, call_next):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        path = request.scope["path"]
        read = request.method in {"GET", "HEAD"}
        if origin and not read and origin != f"{request.scope['scheme']}://{host}":
            return JSONResponse({"detail": "拒绝来自其他网站的请求。"}, status_code=403)
        try:
            loopback = request.client is not None and ip_address(request.client.host).is_loopback
        except ValueError:
            # ASGI in-process clients can have a non-IP name. Network peers have a numeric address.
            loopback = not required
        if not required and not loopback:
            return JSONResponse({"detail": "本机模式拒绝远程连接。"}, status_code=403)
        request.state.local = loopback and host.partition(":")[0].lower() in _LOCAL_HOSTS
        public_file = read and (
            path in {"/", "/index.html", "/icon.svg"} or path.startswith(("/assets/", "/pdfjs/"))
        )
        if not public_file and path != "/api/session" and not (authorized(request) or local_control(request)):
            return JSONResponse(
                {"detail": "请先使用访问令牌登录。"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
        if not read and path.rstrip("/") == "/api/ai/settings" and not request.state.local:
            return JSONResponse({"detail": "请在服务所在电脑的本机地址修改 AI 设置。"}, status_code=403)
        response = await call_next(request)
        if not public_file:
            response.headers["Cache-Control"] = "no-store"
        response.headers[APP_HEADER] = APP_NAME
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    if not required:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=_LOCAL_HOSTS)

    @app.get("/api/session")
    async def session(request: Request) -> dict:
        return {"required": required, "authenticated": authorized(request)}

    @app.post("/api/session")
    async def login(request: Request, body: Login, response: Response):
        if required:
            if not matches(body.token.get_secret_value()):
                return JSONResponse({"detail": "访问令牌不正确。"}, status_code=401)
            sessions.pop(request.cookies.get(_COOKIE, ""), None)
            now = monotonic()
            while sessions and (len(sessions) >= 32 or next(iter(sessions.values())) <= now):
                del sessions[next(iter(sessions))]
            sid = secrets.token_urlsafe(32)
            sessions[sid] = now + _LIFETIME
            response.set_cookie(
                _COOKIE,
                sid,
                max_age=_LIFETIME,
                httponly=True,
                samesite="strict",
                secure=request.scope["scheme"] == "https",
            )
        return {"required": required, "authenticated": True}

    @app.delete("/api/session")
    async def logout(request: Request, response: Response) -> dict:
        sessions.pop(request.cookies.get(_COOKIE, ""), None)
        response.delete_cookie(
            _COOKIE, httponly=True, samesite="strict", secure=request.scope["scheme"] == "https"
        )
        return {"required": required, "authenticated": not required}
