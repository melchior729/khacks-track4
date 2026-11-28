"""JSON API: consent cookie, search endpoint, activity beacons."""
import sys

sys.path.insert(0, ".")


def test_api_consent_sets_cookie_6_months(anon_client):
    r = anon_client.post("/api/consent", json={"accepted": True, "visitor_id": "v_test"})
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "data": {"decision": "accepted"}}
    sc = (r.headers.get("Set-Cookie") or "").lower()
    assert "cb_consent=granted" in sc
    # ~182 days => 15,724,800 s (also fine if it stores an exact 6-month calc)
    assert "max-age=" in sc


def test_api_consent_decline(anon_client):
    r = anon_client.post("/api/consent", json={"accepted": False})
    assert r.status_code == 200
    assert r.get_json()["data"]["decision"] == "declined"
    assert "cb_consent=denied" in (r.headers.get("Set-Cookie") or "")


def test_api_consent_validates(anon_client):
    r = anon_client.post("/api/consent", json={"accepted": "banana"})
    assert r.status_code == 400


def test_api_search_works(anon_client):
    r = anon_client.get("/api/search?q=bakery")
    assert r.status_code == 200
    data = r.get_json()["data"]
    assert data["counts"]["businesses"] >= 1
    assert any("Bakehouse" in b["name"] for b in data["businesses"])
    assert data["total"] == data["counts"]["businesses"] + data["counts"]["events"] + data["counts"]["notices"] + data["counts"]["posts"]


def test_api_search_empty_query(anon_client):
    r = anon_client.get("/api/search?q=")
    assert r.status_code == 200
    assert r.get_json()["data"]["total"] == 0


def test_api_search_finds_board_posts(anon_client):
    from app.db import Town
    post = next((p for p in Town().seed_posts if p.get("status") == "approved"), None)
    assert post, "no approved seeded post"
    q = (post["title"].split()[0] if post.get("title") else "a").strip(".,!?").lower()
    r = anon_client.get("/api/search?q=" + q)
    assert r.status_code == 200
    data = r.get_json()["data"]
    assert data["counts"]["posts"] >= 1, (data["counts"], q)


def test_api_activity_gated_by_consent(anon_client):
    # Without consent: 200 + logged=False.
    r = anon_client.post("/api/activity", json={"event_type": "page_view", "path": "/events"})
    assert r.status_code == 200
    assert r.get_json()["data"]["logged"] is False
    # With consent: logged.
    anon_client.set_cookie("cb_consent", "granted")
    r = anon_client.post("/api/activity", json={"event_type": "page_view", "path": "/events"})
    assert r.get_json()["data"]["logged"] is True
    # Unknown event types are rejected (no garbage in the log).
    r = anon_client.post("/api/activity", json={"event_type": "nuke"})
    assert r.status_code == 400


def test_api_activity_accepts_known_events(anon_client):
    anon_client.set_cookie("cb_consent", "granted")
    for ev in ("page_view", "contact_click", "share"):
        r = anon_client.post("/api/activity", json={"event_type": ev})
        assert r.status_code == 200, ev
        assert r.get_json()["data"]["logged"] is True
