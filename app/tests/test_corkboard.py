"""Tests for The Corkboard at the General Store: QR SVG, printable sheets, and QR analytics loop."""
import app.analytics as analytics_mod
from app.qr import qr_matrix, qr_svg


def test_qr_generator_produces_valid_svg():
    m = qr_matrix("https://fergie.example/business/bannock-bakehouse?ref=qr")
    assert len(m) == len(m[0]) >= 21
    svg = qr_svg("https://fergie.example/business/bannock-bakehouse?ref=qr", label="Test QR")
    assert svg.startswith("<svg ") and "</svg>" in svg
    assert 'aria-label="Test QR"' in svg and "<path d=" in svg


def test_qr_svg_endpoint_local_paths_only(anon_client):
    ok = anon_client.get("/qr.svg?path=/business/bannock-bakehouse")
    assert ok.status_code == 200
    assert ok.mimetype == "image/svg+xml"
    assert b"<svg " in ok.data

    for bad in ("https://evil.example", "//evil.example", "javascript:alert(1)", ""):
        r = anon_client.get(f"/qr.svg?path={bad}")
        assert r.status_code == 400, bad


def test_all_four_printable_sheets_render_with_qr_and_links(anon_client):
    # 1. Business shop-window QR sign
    biz = anon_client.get("/business/bannock-bakehouse").get_data(as_text=True)
    assert 'href="/business/bannock-bakehouse/poster"' in biz
    poster = anon_client.get("/business/bannock-bakehouse/poster")
    assert poster.status_code == 200
    p_html = poster.get_data(as_text=True)
    assert "Bannock Bakehouse" in p_html and "Scan for Live Hours" in p_html
    assert "<svg " in p_html and "/static/css/print_sheet.css" in p_html

    # 2. Approved community board flyer with tear-off tabs
    post_page = anon_client.get("/board/post_001").get_data(as_text=True)
    assert 'href="/board/post_001/flyer"' in post_page
    flyer = anon_client.get("/board/post_001/flyer")
    assert flyer.status_code == 200
    f_html = flyer.get_data(as_text=True)
    assert "Corkboard Flyer" in f_html and "tear-off tabs" in f_html and "<svg " in f_html

    # 3. Event poster
    ev_page = anon_client.get("/events/evt_001").get_data(as_text=True)
    assert 'href="/events/evt_001/poster"' in ev_page
    ev_poster = anon_client.get("/events/evt_001/poster")
    assert ev_poster.status_code == 200
    assert "<svg " in ev_poster.get_data(as_text=True)

    # 4. Weekly offline town bulletin
    explore = anon_client.get("/explore").get_data(as_text=True)
    assert 'href="/bulletin"' in explore
    bull = anon_client.get("/bulletin")
    assert bull.status_code == 200
    b_html = bull.get_data(as_text=True)
    assert "This Week in Fergie" in b_html and "Upcoming Events" in b_html and "<svg " in b_html


def test_board_flyer_blocks_unapproved_posts(resident_client, anon_client, runtime_db):
    pid = runtime_db.create_board_post(
        author_user_id="u_demo_resident",
        kind="lost_found",
        title="Unapproved Lost Cat",
        body="Not yet approved by a moderator.",
        neighbourhood="downtown",
    )
    assert anon_client.get(f"/board/{pid}/flyer").status_code == 404
    assert resident_client.get(f"/board/{pid}/flyer").status_code == 404


def test_qr_scan_activity_increments_owner_qr_analytics(anon_client, runtime_db):
    before = analytics_mod.business_insights(runtime_db, "bannock-bakehouse")
    before_qr = next((s["count"] for s in before["sources"] if s["key"] == "qr"), 0)

    # Visitor accepts cookies, then lands via ?ref=qr
    anon_client.post("/api/consent", json={"accepted": True, "visitor_id": "v_qr_test_1"})
    r = anon_client.post(
        "/api/activity",
        json={
            "event_type": "page_view",
            "business_id": "bannock-bakehouse",
            "path": "/business/bannock-bakehouse",
            "referrer": "qr",
            "visitor_id": "v_qr_test_1",
        },
    )
    assert r.status_code == 200 and r.get_json()["data"]["logged"] is True

    after = analytics_mod.business_insights(runtime_db, "bannock-bakehouse")
    after_qr = next((s["count"] for s in after["sources"] if s["key"] == "qr"), 0)
    assert after_qr == before_qr + 1


def test_qr_poster_uses_live_domain_when_deployed(anon_client, monkeypatch):
    # Reverse-proxy headers (Render/Railway/Fly) produce the real domain instead of localhost.
    r = anon_client.get(
        "/business/bannock-bakehouse/poster",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "fergie.ontario.example"},
    )
    assert "fergie.ontario.example/business/bannock-bakehouse" in r.get_data(as_text=True)

    # FERGIE_PUBLIC_URL override takes priority if set.
    monkeypatch.setenv("FERGIE_PUBLIC_URL", "https://townoffergie.ca")
    r2 = anon_client.get("/business/bannock-bakehouse/poster")
    assert "townoffergie.ca/business/bannock-bakehouse" in r2.get_data(as_text=True)

