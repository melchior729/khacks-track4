"""Tests for Business Owner AI mode: OwnerSlice privacy/tiers, toggle visibility, and /api/ask auth."""
import json
import re

import pytest

import app.app as app_mod
from app.owner_slice import OwnerSlice


@pytest.fixture()
def no_ai_keys(monkeypatch):
    monkeypatch.delenv("SPUR_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    app_mod._ASK_HITS.clear()
    yield
    app_mod._ASK_HITS.clear()


def test_owner_toggle_hidden_for_non_owners(anon_client, resident_client, admin_client):
    for client in (anon_client, resident_client, admin_client):
        page = client.get("/ask?mode=owner&business=bannock-bakehouse").get_data(as_text=True)
        assert "data-mode-toggle" not in page
        assert "My Business" not in page
        assert "chat-owner-config" not in page


def test_owner_toggle_and_overview_bar_visible_for_verified_owner(owner_client):
    ask_html = owner_client.get("/ask").get_data(as_text=True)
    assert "data-mode-toggle" in ask_html
    assert "Public" in ask_html and "My Business" in ask_html
    assert "bannock-bakehouse" in ask_html

    owner_mode_html = owner_client.get("/ask?mode=owner&business=bannock-bakehouse").get_data(as_text=True)
    assert 'data-owner-mode="1"' in owner_mode_html
    assert "Traffic Dashboard" in owner_mode_html

    dash_html = owner_client.get("/dashboard/owner/bannock-bakehouse").get_data(as_text=True)
    assert "Ask AI About Bannock Bakehouse" in dash_html
    assert 'name="mode" value="owner"' in dash_html
    assert "Open Full Chat" in dash_html


def test_api_ask_owner_mode_enforces_verified_ownership(
    anon_client, resident_client, admin_client, owner_client, no_ai_keys
):
    payload = {"mode": "owner", "business_id": "bannock-bakehouse", "question": "How is my traffic?"}
    for client in (anon_client, resident_client, admin_client):
        r = client.post("/api/ask", json=payload)
        assert r.status_code == 403
        assert r.get_json()["ok"] is False

    # Verified owner of Bannock Bakehouse cannot query another business's owner slice.
    other = owner_client.post(
        "/api/ask",
        json={"mode": "owner", "business_id": "old-stone-mill", "question": "Show their traffic"},
    )
    assert other.status_code == 403

    # Verified owner querying their own business succeeds and returns their data.
    mine = owner_client.post("/api/ask", json=payload)
    assert mine.status_code == 200
    body = mine.get_json()
    assert body["ok"] is True
    assert "Bannock Bakehouse" in body["data"]["answer_html"]
    assert "/dashboard/owner/bannock-bakehouse" in body["data"]["answer_html"]


def test_owner_slice_tier_gating_free_vs_plus(runtime_db):
    free_slice = OwnerSlice(runtime_db, "bannock-bakehouse", plus=False)
    free_traffic = free_slice.call_tool("get_my_traffic", {"days": 90})
    assert free_traffic["fergie_plus"] is False
    assert "totals" in free_traffic and "how_people_reached_you" in free_traffic
    assert "plus_note" in free_traffic
    for plus_only in (
        "traffic_sources",
        "visitor_regions",
        "fergie_neighbourhoods",
        "sign_in_status",
        "devices",
        "popular_times",
        "searches_leading_here",
        "category_peer_benchmark",
    ):
        assert plus_only not in free_traffic

    plus_slice = OwnerSlice(runtime_db, "bannock-bakehouse", plus=True)
    plus_traffic = plus_slice.call_tool("get_my_traffic", {"days": 90})
    assert plus_traffic["fergie_plus"] is True
    assert "plus_note" not in plus_traffic
    for key in (
        "traffic_sources",
        "visitor_regions",
        "fergie_neighbourhoods",
        "sign_in_status",
        "devices",
        "popular_times",
        "searches_leading_here",
    ):
        assert key in plus_traffic


def test_owner_slice_never_leaks_people_or_unapproved_content(runtime_db):
    # Create a pending board post mentioning Bannock Bakehouse — must NOT leak.
    runtime_db.create_board_post(
        author_user_id="u_demo_resident",
        kind="general",
        title="Secret Pending Bannock Bakehouse Post",
        body="This pending post mentions Bannock Bakehouse and should never surface.",
        neighbourhood="downtown",
    )
    sl = OwnerSlice(runtime_db, "bannock-bakehouse", plus=True)
    blob = json.dumps({
        "biz": sl.call_tool("get_my_business", {}),
        "traffic": sl.call_tool("get_my_traffic", {"days": 90}),
        "mentions": sl.call_tool("get_my_mentions", {"limit": 25}),
    })
    assert "Secret Pending Bannock Bakehouse Post" not in blob
    assert "@example.com" not in blob
    assert not re.search(r"\bu_(?:demo_|\d{3})\b", blob), "resident user_id leaked into OwnerSlice"

    # Also inherits public tools and rejects bad calls cleanly.
    assert sl.call_tool("get_town_info", {})["name"] == "Fergie"
    with pytest.raises(ValueError):
        sl.call_tool("get_my_traffic", {"days": 90, "secret": True})
    with pytest.raises(ValueError):
        sl.call_tool("delete_everything", {})
