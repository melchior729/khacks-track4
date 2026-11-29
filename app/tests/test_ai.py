"""The MCP server at /mcp and Ask Fergie at /api/ask (no network: Spur key unset)."""
import pytest

import app.app as app_mod
from app.ask_fergie import render_answer


def rpc(client, method, params=None, req_id=1):
    body = {"jsonrpc": "2.0", "method": method}
    if req_id is not None:
        body["id"] = req_id
    if params is not None:
        body["params"] = params
    return client.post("/mcp", json=body)


def test_mcp_handshake_and_tool_list(anon_client):
    r = rpc(anon_client, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "1"}})
    assert r.status_code == 200
    result = r.get_json()["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert result["serverInfo"]["name"] == "fergie-town-portal"
    assert rpc(anon_client, "notifications/initialized", req_id=None).status_code == 202

    tools = rpc(anon_client, "tools/list").get_json()["result"]["tools"]
    assert len(tools) == 7
    assert all(t["annotations"]["readOnlyHint"] for t in tools)


def test_mcp_tool_call_returns_absolute_links(anon_client):
    r = rpc(anon_client, "tools/call", {"name": "search_businesses", "arguments": {"query": "bakery"}})
    result = r.get_json()["result"]
    assert result["isError"] is False
    first = result["structuredContent"]["businesses"][0]
    assert first["id"] == "bannock-bakehouse"
    assert first["url"] == "http://localhost/business/bannock-bakehouse"
    assert "bannock-bakehouse" in result["content"][0]["text"]


def test_mcp_rejects_bad_calls(anon_client):
    err = rpc(anon_client, "tools/call", {"name": "delete_everything", "arguments": {}}).get_json()["error"]
    assert err["code"] == -32602
    assert rpc(anon_client, "no/such/method").get_json()["error"]["code"] == -32601
    assert anon_client.post("/mcp", data="not json", content_type="application/json").status_code == 400


def test_mcp_get_is_not_a_stream(anon_client):
    assert anon_client.get("/mcp", headers={"Accept": "text/event-stream"}).status_code == 405
    r = anon_client.get("/mcp", headers={"Accept": "text/html"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/ai")


@pytest.fixture()
def no_ai(monkeypatch):
    monkeypatch.delenv("SPUR_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    app_mod._ASK_HITS.clear()
    yield
    app_mod._ASK_HITS.clear()


def test_ask_without_a_key_falls_back_to_search(anon_client, no_ai):
    r = anon_client.post("/api/ask", json={"question": "Where can I buy butter tarts?"})
    data = r.get_json()["data"]
    assert data["mode"] == "search"
    assert 'href="/business/bannock-bakehouse"' in data["answer_html"]


def test_ask_validates_and_rate_limits(anon_client, no_ai):
    assert anon_client.post("/api/ask", json={"question": "  "}).status_code == 400
    assert anon_client.post("/api/ask", json={"question": "x" * 501}).status_code == 400
    # Every attempt counts toward the 6-a-minute cap, bad ones included.
    codes = [anon_client.post("/api/ask", json={"question": "bakery"}).status_code for _ in range(5)]
    assert codes == [200] * 4 + [429]


def test_answer_rendering_is_escaped_and_only_links_known_pages():
    seen = [{"title": "Bannock Bakehouse", "url": "/business/bannock-bakehouse"}]
    out = render_answer(
        "Try [Bannock Bakehouse](/business/bannock-bakehouse) or [this](https://evil.example).\n"
        "- <script>alert(1)</script> **fresh**", seen)
    assert '<a href="/business/bannock-bakehouse">Bannock Bakehouse</a>' in out
    assert "evil.example" not in out and ">this<" not in out
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert "<li>" in out and "<strong>fresh</strong>" in out


def test_chat_page_and_home_button(anon_client):
    page = anon_client.get("/ask").get_data(as_text=True)
    assert "Ask Fergie" in page and "data-chat-form" in page
    assert 'action="/search"' in page, "without JS the box still searches"
    assert "Connect Your AI" in page and 'href="/ai"' in page
    home = anon_client.get("/").get_data(as_text=True)
    assert 'href="/ask"' in home and "Ask AI" in home


def test_model_failure_falls_back_fast_and_honestly(runtime_db, monkeypatch):
    import time as _time
    import urllib.error

    import app.ask_fergie as af
    from app.public_slice import PublicSlice

    calls = []

    def stalled(*a, **k):
        calls.append(1)
        raise urllib.error.URLError("timed out")

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("SPUR_API_KEY", "test-key")
    monkeypatch.setattr(af, "_post_json", stalled)
    monkeypatch.setattr(af, "_model_down_until", 0.0)
    slice_ = PublicSlice(runtime_db)
    first = af.ask_fergie(slice_, "Who sells butter tarts?")
    assert first["mode"] == "search" and "isn't answering" in first["answer_html"]
    assert "bannock-bakehouse" in first["answer_html"]
    tried = len(calls)
    second = af.ask_fergie(slice_, "Is there a plumber?")
    assert second["mode"] == "search" and len(calls) == tried, "cooldown skips the model"
    assert af._model_down_until > _time.monotonic()


def _fixed_now(monkeypatch):
    """Pin Fergie's clock to Sunday 2026-11-29, 4:30 am."""
    from datetime import datetime

    import app.ask_fergie as af
    from app.db import TZ

    monkeypatch.setattr(af, "now_tz", lambda: datetime(2026, 11, 29, 4, 30, tzinfo=TZ))


def test_prompt_tells_the_model_today_on_the_spur_path(runtime_db, monkeypatch):
    import app.ask_fergie as af
    from app.public_slice import PublicSlice

    sent = []

    def fake_post(url, key, payload, timeout=0):
        sent.append(payload["messages"][0]["content"])
        return {"choices": [{"message": {"content": "Open Sunday."}}]}

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("SPUR_API_KEY", "test-key")
    monkeypatch.setattr(af, "_post_json", fake_post)
    monkeypatch.setattr(af, "_model_down_until", 0.0)
    _fixed_now(monkeypatch)
    assert af.ask_fergie(PublicSlice(runtime_db), "Who sells butter tarts?")["mode"] == "ai"
    assert sent and af.SYSTEM_PROMPT in sent[0]
    assert "Right now in Fergie it is Sunday, November 29, 2026, 4:30 am." in sent[0]


def test_prompt_tells_the_model_today_on_the_claude_path(runtime_db, monkeypatch):
    import sys
    import types

    import app.ask_fergie as af
    from app.public_slice import PublicSlice

    sent = []

    class FakeMessages:
        def create(self, **kwargs):
            sent.append(kwargs["system"])
            block = types.SimpleNamespace(type="text", text="Open Sunday.")
            return types.SimpleNamespace(stop_reason="end_turn", content=[block])

    fake_sdk = types.SimpleNamespace(
        Anthropic=lambda **kw: types.SimpleNamespace(messages=FakeMessages()))
    monkeypatch.setitem(sys.modules, "anthropic", fake_sdk)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(af, "_model_down_until", 0.0)
    _fixed_now(monkeypatch)
    assert af.ask_fergie(PublicSlice(runtime_db), "Who sells butter tarts?")["mode"] == "ai"
    assert sent and "Right now in Fergie it is Sunday, November 29, 2026, 4:30 am." in sent[0]


def test_now_line_has_no_padding_and_names_the_weekday(monkeypatch):
    from datetime import datetime

    import app.ask_fergie as af
    from app.db import TZ

    monkeypatch.setattr(af, "now_tz", lambda: datetime(2026, 12, 5, 15, 7, tzinfo=TZ))
    assert af._now_line() == "Right now in Fergie it is Saturday, December 5, 2026, 3:07 pm."
    monkeypatch.setattr(af, "now_tz", lambda: datetime(2026, 12, 6, 0, 5, tzinfo=TZ))
    assert "Sunday, December 6, 2026, 12:05 am" in af._now_line()
