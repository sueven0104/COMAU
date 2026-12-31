"""Local login tests use only temporary, in-memory credentials."""

import secrets

import pytest
from fastapi.testclient import TestClient

from app.web import local_access, server

HEADERS = {"X-QuoteIntel": "roadshow", "Origin": "http://testserver"}


@pytest.fixture()
def secured(monkeypatch):
    user = "核价员"
    password = secrets.token_urlsafe(30)
    monkeypatch.setenv("QUOTES_LOGIN_USERNAME", user)
    monkeypatch.setenv("QUOTES_LOGIN_PASSWORD", password)
    access = local_access.LocalAccess.from_environment("production")
    original = server.app.state.access
    server.app.state.access = access
    try:
        with TestClient(server.app) as client:
            yield client, {"username": user, "password": password}, access
    finally:
        server.app.state.access = original


def test_incomplete_login_settings_do_not_enable_anonymous_access():
    for username, password in [("abc", ""), ("", "x"), ("abc", "   "), ("x" * 65, "abc")]:
        with pytest.raises(ValueError, match="QUOTES_LOGIN_USERNAME"):
            local_access.LocalAccess("production", username, password)


def test_public_routes_and_existing_launcher_probe(secured):
    client, data, _ = secured
    assert client.get("/api/environment").json() == {"app": "QuoteIntel", "mode": server.MODE}
    for path in ("/", "/static/index.html"):
        page = client.get(path)
        assert 'data-login="password"' in page.text and 'id="view-chat"' not in page.text
        assert 'data-demo-pass' not in page.text and 'data-demo-user' not in page.text
        assert all(value not in page.text for value in data.values())
        assert "no-store" in page.headers["cache-control"]
    for name in ["logo-mark.png", "logo-word.png", "favicon.png", "login.css", "login.js",
                 "tunnel.js", "sculpture.js", "weld.min.js", "still.webp"]:
        response = client.get("/login-assets/" + name)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"
    for name in ["index.html", "app.js", "server.py"]:
        assert client.get("/login-assets/" + name).status_code == 404
    for path in ["/static/assets/logo-mark.png", "/static/app.js", "/api/files", "/api/meta",
                 "/api/source", "/api/cost/plans", "/api/demo/inquiry/1", "/docs", "/openapi.json"]:
        assert client.get(path).status_code == 401
    for path in ["/api/chat/stream", "/api/inquiry/upload", "/api/cost/export-v13", "/api/masking"]:
        assert client.post(path).status_code == 401


def test_local_login_logout_and_expiry(secured):
    client, data, access = secured
    for endpoint in ("/api/login", "/api/logout"):
        assert client.post(endpoint, json=data).status_code == 403
        other = {**HEADERS, "Origin": "http://testserver:9001"}
        assert client.post(endpoint, json=data, headers=other).status_code == 403
        assert client.post(endpoint, data=data, headers=HEADERS).status_code == 403
    demo = {"username": local_access.DEMO_USER, "password": local_access.DEMO_PASS}
    for bad in [[], {}, demo, {**data, "username": "other"}, {**data, "password": 123},
                {**data, "password": data["password"] + "x"}]:
        response = client.post("/api/login", json=bad, headers=HEADERS)
        assert response.status_code == 401 and data["password"] not in response.text
        assert access.cookie not in client.cookies
    first = client.post("/api/login", json=data, headers=HEADERS)
    assert first.json() == {"ok": True}
    cookie = first.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=43200" in cookie
    token = client.cookies[access.cookie]
    assert 'id="view-chat"' in client.get("/").text
    assert client.get("/api/masking").status_code == 200
    assert client.post("/api/logout", json={}, headers=HEADERS).json() == {"ok": True}
    assert access.cookie not in client.cookies
    assert client.get("/api/masking", headers={"Cookie": f"{access.cookie}={token}"}).status_code == 401

    client.post("/api/login", json=data, headers=HEADERS)
    assert client.cookies[access.cookie] != token
    access._sessions[client.cookies[access.cookie]] = 0
    assert client.get("/api/masking").status_code == 401


def test_mode_and_restart_isolation(secured):
    client, data, access = secured
    client.post("/api/login", json=data, headers=HEADERS)
    for mode in ["demo", "production"]:
        fresh = local_access.LocalAccess.from_environment(mode)
        assert (fresh.cookie == access.cookie) == (mode == "production")
        server.app.state.access = fresh
        assert client.get("/api/masking").status_code == 401
