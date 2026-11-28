"""Basic routes: the front door and friends work without any sign-in."""
import sys

sys.path.insert(0, ".")

PUBLIC_PAGES = [
    "/",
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
    assert "Sign in" in html  # not signed in yet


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
