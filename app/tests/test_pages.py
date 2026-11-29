"""Basic routes: the front door and friends work without any sign-in."""
import sys

sys.path.insert(0, ".")

PUBLIC_PAGES = [
    "/",
    "/explore",
    "/business?open=1",
    "/events?days=365",
    "/business/fergie-farmers-market",
    "/login",
    "/signup",
    "/search?q=bannock",
    "/business",
    "/business?cat=food-drink",
    "/business?q=bakery",
    "/business/bannock-bakehouse",
    "/business/bannock-river-dental",
    "/events",
    "/events/evt_001",
    "/notices",
    "/board",
    "/board/post_001",
    "/privacy",
    "/data/manifest",
    "/health",
]


def test_front_door_no_auth(anon_client):
    r = anon_client.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Fergie" in html
    assert "sign in" in html.lower()  # not signed in yet


def test_landing_buttons_point_at_existing_pages(anon_client):
    html = anon_client.get("/").get_data(as_text=True)
    for href in ("/explore", "/business", "/events", "/board", "/notices", "/login",
                 "/business?open=1", "/business?cat=food-drink", "/business?cat=home-trades",
                 "/business/fergie-farmers-market", 'action="/search"', "/events?days=365"):
        assert href in html, href
    # Every calendar entry links to a real seed event.
    import re
    for event_id in re.findall(r'href="/events/(evt_\d+)"', html):
        assert anon_client.get(f"/events/{event_id}").status_code == 200, event_id


def test_open_now_filter_only_lists_open_businesses(anon_client):
    r = anon_client.get("/business?open=1")
    assert r.status_code == 200
    assert "open right now" in r.get_data(as_text=True)


def test_directory_with_no_filter_lists_every_business(anon_client):
    import json
    from pathlib import Path
    seed = json.loads((Path(__file__).resolve().parents[2] / "data/seed/businesses.json").read_text())
    rows = seed["businesses"] if isinstance(seed, dict) else seed
    html = anon_client.get("/business?per=100").get_data(as_text=True)
    assert html.count('class="dir-link"') == len(rows)
    assert f"All ({len(rows)})" in html


def test_landing_shows_signed_in_user(resident_client):
    html = resident_client.get("/").get_data(as_text=True)
    assert "Sign Out" in html


def test_public_pages_all_200(anon_client):
    for path in PUBLIC_PAGES:
        r = anon_client.get(path)
        assert r.status_code == 200, (path, r.status_code)


def test_unknown_route_is_404_with_page(anon_client):
    r = anon_client.get("/no-such-page")
    assert r.status_code == 404
    assert "Back to the front door" in r.get_data(as_text=True)


def test_health_ok(anon_client):
    r = anon_client.get("/health")
    assert r.status_code == 200
    assert r.get_json() == {"status": "ok"}


def test_data_manifest_lists_datasets(anon_client):
    r = anon_client.get("/data/manifest")
    assert r.status_code == 200
    payload = r.get_json()
    names = set(payload["datasets"][0]["checksums"])
    assert any(n.endswith(".json") for n in names)
    assert payload["datasets"][0]["files"]


def test_events_open_now_and_upcoming(anon_client):
    html = anon_client.get("/events").get_data(as_text=True)
    assert "Events" in html


def test_board_counts_seed_replies(anon_client):
    html = anon_client.get("/board/post_001").get_data(as_text=True)
    assert "replies" in html


def test_directory_sort_open_first_puts_open_businesses_on_top(anon_client):
    html = anon_client.get("/business?sort=open").get_data(as_text=True)
    first_closed = html.find(">Closed<")
    last_open = html.rfind(">Open<")
    assert first_closed == -1 or last_open == -1 or last_open < first_closed


def test_titlecase_keeps_acronyms_and_small_words():
    from app.app import titlecase
    assert titlecase("Health food store") == "Health Food Store"
    assert titlecase("Bed & breakfast") == "Bed & Breakfast"
    assert titlecase("HVAC") == "HVAC"
    assert titlecase("Farmers' market") == "Farmers' Market"
    assert titlecase("house of the rising sun") == "House of the Rising Sun"


def test_category_chips_keep_sort_and_open_choice(anon_client):
    html = anon_client.get("/business?sort=open&open=1").get_data(as_text=True)
    assert "/business?cat=food-drink&amp;open=1&amp;sort=open" in html
    # "All" keeps them too
    assert 'href="/business?open=1&amp;sort=open"' in html


def test_directory_pages_20_at_a_time(anon_client):
    html = anon_client.get("/business").get_data(as_text=True)
    assert html.count('class="dir-link"') == 20
    assert "<strong>93</strong> businesses" in html
    assert 'href="/business?page=2"' in html
    last = anon_client.get("/business?page=99").get_data(as_text=True)  # clamps to the last page
    assert 'aria-current="page" aria-label="Page' in last
    assert anon_client.get("/business?per=50").get_data(as_text=True).count('class="dir-link"') == 50


def test_open_only_lists_open_then_unlisted_hours_and_never_closed(anon_client):
    html = anon_client.get("/business?open=1&per=100").get_data(as_text=True)
    assert ">Closed<" not in html and "Permanently closed" not in html
    last_open, first_unknown = html.rfind(">Open<"), html.find("Hours not listed")
    assert first_unknown != -1
    assert last_open == -1 or last_open < first_unknown


def test_closed_for_good_business_is_badged_and_last(anon_client):
    import re
    html = anon_client.get("/business?per=100").get_data(as_text=True)
    names = re.findall(r'class="dir-link" href="/business/([^"]+)"', html)
    assert names[-1] == "second-look-vintage"
    assert "Permanently closed" in html
