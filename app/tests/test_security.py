"""Open redirect, cross-site request origin checks and Secure cookies."""
import sys

sys.path.insert(0, ".")

import pytest


@pytest.mark.parametrize(
    "bad", ["https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)"]
)
def test_login_next_open_redirect_blocked(anon_client, bad):
    r = anon_client.post("/login", data={"demo": "demo_resident"}, query_string={"next": bad})
    assert r.status_code == 302
    loc = r.headers["Location"]
    assert "evil.example" not in loc
    assert loc in ("/", "http://localhost/")


def test_login_next_local_path_honoured(anon_client):
    r = anon_client.post("/login", data={"demo": "demo_resident"}, query_string={"next": "/board"})
    assert r.status_code == 302
    assert r.headers["Location"].endswith("/board")
    assert "evil" not in r.headers["Location"]


def test_signup_then_login_next_is_safe(anon_client):
    anon_client.post(
        "/signup", data={"display_name": "Nia", "username": "nia_x", "password": "longenough1"}
    )
    anon_client.post("/logout")
    r = anon_client.post(
        "/login?next=//evil.example",
        data={"username": "nia_x", "password": "longenough1"},
    )
    assert r.status_code == 302
    assert "evil.example" not in r.headers["Location"]


def test_safe_next_helper(fresh_app):
    import app.app as app_mod

    with fresh_app.test_request_context("/"):
        assert app_mod._safe_next("/board") == "/board"
        assert app_mod._safe_next("/board?x=1") == "/board?x=1"
        for bad in ("", None, "//e.example", "/\\e.example", "https://e.example", "e.example", "/\r\nX: y"):
            assert app_mod._safe_next(bad) == "/"


def test_cross_origin_post_blocked(anon_client):
    r = anon_client.post(
        "/login", data={"demo": "demo_resident"}, headers={"Origin": "https://evil.example"}
    )
    assert r.status_code == 403
    assert anon_client.get("/me").get_json()["data"]["user"] is None


def test_cross_origin_api_post_returns_json(anon_client):
    r = anon_client.post(
        "/api/consent", json={"accepted": True}, headers={"Origin": "https://evil.example"}
    )
    assert r.status_code == 403
    assert r.get_json()["ok"] is False


def test_cross_origin_mcp_blocked(anon_client):
    r = anon_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403
    assert r.get_json()["ok"] is False


def test_null_origin_blocked(anon_client):
    r = anon_client.post("/login", data={"demo": "demo_resident"}, headers={"Origin": "null"})
    assert r.status_code == 403


def test_cross_origin_referer_blocked(anon_client):
    r = anon_client.post(
        "/login",
        data={"demo": "demo_resident"},
        headers={"Referer": "https://evil.example/page"},
    )
    assert r.status_code == 403


def test_same_origin_post_allowed(anon_client):
    r = anon_client.post(
        "/login", data={"demo": "demo_resident"}, headers={"Origin": "http://localhost"}
    )
    assert r.status_code == 302
    r = anon_client.post(
        "/api/consent", json={"accepted": True}, headers={"Origin": "http://localhost"}
    )
    assert r.status_code == 200


def test_same_origin_referer_allowed(anon_client):
    r = anon_client.post(
        "/login",
        data={"demo": "demo_resident"},
        headers={"Referer": "http://localhost/login"},
    )
    assert r.status_code == 302


def test_public_url_origin_allowed(anon_client, monkeypatch):
    monkeypatch.setenv("FERGIE_PUBLIC_URL", "https://fergie.example")
    r = anon_client.post(
        "/login", data={"demo": "demo_resident"}, headers={"Origin": "https://fergie.example"}
    )
    assert r.status_code == 302


def test_post_without_origin_or_referer_allowed(anon_client):
    r = anon_client.post("/login", data={"demo": "demo_resident"})
    assert r.status_code == 302


def test_get_ignores_origin(anon_client):
    r = anon_client.get("/", headers={"Origin": "https://evil.example"})
    assert r.status_code == 200


def _set_cookie_headers(resp):
    return resp.headers.getlist("Set-Cookie")


def test_session_cookie_secure_on_https(fresh_app):
    c = fresh_app.test_client()
    r = c.post("/login", data={"demo": "demo_resident"}, base_url="https://localhost")
    cookies = [h for h in _set_cookie_headers(r) if h.startswith("session_token=")]
    assert cookies and all("Secure" in h and "HttpOnly" in h for h in cookies)


def test_session_cookie_not_secure_on_http(anon_client):
    r = anon_client.post("/login", data={"demo": "demo_resident"})
    cookies = [h for h in _set_cookie_headers(r) if h.startswith("session_token=")]
    assert cookies and all("Secure" not in h for h in cookies)


def test_signup_and_consent_cookies_secure_on_https(fresh_app):
    c = fresh_app.test_client()
    r = c.post(
        "/signup",
        data={"display_name": "Sec User", "username": "sec_user", "password": "longenough1"},
        base_url="https://localhost",
    )
    assert any("Secure" in h for h in _set_cookie_headers(r) if h.startswith("session_token="))
    r = c.post(
        "/api/consent",
        json={"accepted": True, "visitor_id": "v1"},
        base_url="https://localhost",
    )
    cookies = [h for h in _set_cookie_headers(r) if h.startswith(("cb_consent=", "cb_visit="))]
    assert len(cookies) == 2 and all("Secure" in h for h in cookies)


def test_consent_cookies_not_secure_on_http(anon_client):
    r = anon_client.post("/api/consent", json={"accepted": True, "visitor_id": "v1"})
    cookies = [h for h in _set_cookie_headers(r) if h.startswith(("cb_consent=", "cb_visit="))]
    assert cookies and all("Secure" not in h for h in cookies)


def test_logout_cookie_secure_on_https(fresh_app):
    c = fresh_app.test_client()
    r = c.post("/logout", base_url="https://localhost")
    cookies = [h for h in _set_cookie_headers(r) if h.startswith("session_token=")]
    assert cookies and all("Secure" in h for h in cookies)
