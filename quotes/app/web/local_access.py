"""Single-process desktop access. Site credentials and sessions stay in the Worker."""

import json
import os
from pathlib import Path
import secrets
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

WEB = Path(__file__).parent
LOGIN = WEB / "login"
# Public demo values for the two loopback launchers only. Never copied to the Site.
DEMO_USER = "demo"
DEMO_PASS = "QuoteIntel2026"
SESSION_SECONDS = 12 * 60 * 60
HEADERS = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}
router = APIRouter(include_in_schema=False)


class LocalAccess:
    def __init__(self, mode, username="", password=""):
        self.demo_account = not username and not password
        if self.demo_account:
            username, password = DEMO_USER, DEMO_PASS
        username = username.strip()
        if not (0 < len(username) <= 64 and password.strip() and len(password) <= 200):
            raise ValueError("请同时配置 QUOTES_LOGIN_USERNAME（最多 64 字）和 QUOTES_LOGIN_PASSWORD（最多 200 字）")
        self._username = username.encode()
        self._password = password.encode()
        # Cookies are shared between ports on the same host. Keep the two desktops independent.
        self.cookie = f"qi_{mode}_session"
        self._sessions: dict[str, float] = {}

    @classmethod
    def from_environment(cls, mode):
        return cls(mode, os.getenv("QUOTES_LOGIN_USERNAME", ""), os.getenv("QUOTES_LOGIN_PASSWORD", ""))

    def check(self, data):
        user, password = data.get("username"), data.get("password")
        if not (isinstance(user, str) and len(user) <= 64 and isinstance(password, str) and len(password) <= 200):
            return False
        valid_name = secrets.compare_digest(user.strip().encode(), self._username)
        valid_password = secrets.compare_digest(password.encode(), self._password)
        return valid_name and valid_password

    def signed_in(self, request):
        return self._sessions.get(request.cookies.get(self.cookie), 0) > time.monotonic()

    def update(self, request, *, login):
        self._sessions.pop(request.cookies.get(self.cookie), None)
        response = JSONResponse({"ok": True}, headers=HEADERS)
        if login:
            now = time.monotonic()
            # Insertion order is expiry order. Bound memory even with abandoned browsers.
            while self._sessions:
                first = next(iter(self._sessions))
                if len(self._sessions) < 128 and self._sessions[first] > now:
                    break
                del self._sessions[first]
            token = secrets.token_urlsafe(32)
            self._sessions[token] = now + SESSION_SECONDS
            response.set_cookie(self.cookie, token, max_age=SESSION_SECONDS, httponly=True,
                                samesite="lax", secure=request.url.scheme == "https")
        else:
            response.delete_cookie(self.cookie, httponly=True, secure=request.url.scheme == "https")
        return response


def welcome(access, demo):
    mode = "demo" if demo else "live"
    kind = "local" if access.demo_account else "password"
    hint = f' data-demo-user="{DEMO_USER}" data-demo-pass="{DEMO_PASS}"' if access.demo_account else ""
    html = (LOGIN / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("<body>", f'<body data-login="{kind}" data-mode="{mode}"{hint}>', 1),
                        headers=HEADERS)


@router.get("/login-assets/{name}")
def asset(name: str):
    if name in {"logo-mark.png", "logo-word.png", "favicon.png"}:
        path = WEB / "static" / "assets" / name
    elif name in {"login.css", "login.js", "tunnel.js", "sculpture.js", "weld.min.js", "still.webp"}:
        path = LOGIN / name
    else:
        raise HTTPException(404)
    if not path.is_file():
        raise HTTPException(404)
    mime = {".js": "text/javascript", ".css": "text/css"}.get(path.suffix)
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "no-cache"})


@router.post("/api/login")
@router.post("/api/logout")
async def session(request: Request):
    headers = request.headers
    origin = headers.get("origin")
    if (headers.get("x-quoteintel") != "roadshow" or
            headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json" or
            headers.get("sec-fetch-site") == "cross-site" or
            (origin and origin != f"{request.url.scheme}://{request.url.netloc}")):
        raise HTTPException(403, "请从本机页面操作。", headers=HEADERS)
    access = request.app.state.access
    if request.url.path == "/api/logout":
        return access.update(request, login=False)
    # Avoid validation errors echoing the submitted credentials.
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > 8192:
            raise HTTPException(413, "登录信息过长。", headers=HEADERS)
        buf.extend(chunk)
    try:
        data = json.loads(buf)
        valid = isinstance(data, dict) and access.check(data)
    except (ValueError, RecursionError):
        raise HTTPException(400, "请填写账号和密码。", headers=HEADERS) from None
    if not valid:
        raise HTTPException(401, "账号或密码不正确。", headers=HEADERS)
    return access.update(request, login=True)


class LoginGate:
    """Check before FastAPI parses uploads, without buffering streaming answers."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope["path"]
            access = scope["app"].state.access
            if (path not in {"/", "/static/index.html", "/favicon.ico", "/api/environment",
                             "/api/login", "/api/logout"}
                    and not path.startswith("/login-assets/") and not access.signed_in(Request(scope))):
                error = JSONResponse({"detail": "请先登录。"}, status_code=401, headers=HEADERS)
                return await error(scope, receive, send)
        await self.app(scope, receive, send)
