"""Sessions + roles: demo one-click logins and server-side gating."""
import sys

sys.path.insert(0, ".")


def _me(client):
    return client.get("/me").get_json()["data"]["user"]


def test_me_anonymous(anon_client):
    r = anon_client.get("/me")
    assert r.status_code == 200
    assert r.get_json()["data"]["user"] is None


def test_one_click_demo_logins(fresh_app, anon_client):
    """All three demo buttons sign in the exact seed users."""
    expected = {
        "demo_admin": "u_demo_admin",
        "demo_resident": "u_demo_resident",
        "demo_owner": "u_demo_owner",
    }
    for demo, uid in expected.items():
        r = anon_client.post("/login", data={"demo": demo})
        assert r.status_code == 302, (demo, r.status_code)
        # /login redirects; read the session back via /me.
        user = _me(anon_client)
        assert user["id"] == uid, (demo, user)
        anon_client.post("/logout")
        assert anon_client.get("/me").get_json()["data"]["user"] is None


def test_demo_roles_from_seed(fresh_app, anon_client):
    roles = {}
    for demo in ("demo_admin", "demo_resident", "demo_owner"):
        anon_client.post("/login", data={"demo": demo})
        roles[demo] = _me(anon_client)["roles"]
        anon_client.post("/logout")
    assert "admin" in roles["demo_admin"]
    assert "resident" in roles["demo_resident"]
    assert "business_owner" in roles["demo_owner"]


def test_login_page_lists_three_buttons(anon_client):
    html = anon_client.get("/login").get_data(as_text=True)
    assert 'value="demo_admin"' in html
    assert 'value="demo_resident"' in html
    assert 'value="demo_owner"' in html


def test_signup_creates_resident_account(fresh_app, anon_client):
    anon_client.post(
        "/signup",
        data={"display_name": "Tess Neighbor", "neighbourhood": "north-ward"},
    )
    user = _me(anon_client)
    assert user["display_name"] == "Tess Neighbor"
    assert "resident" in user["roles"]
    # The new resident exists in the runtime store (a fresh Town reads it).
    from app.db import Town
    u = Town().lookup_user(user["id"])
    assert u["display_name"] == "Tess Neighbor"


def test_bad_demo_value_redirects_to_login(fresh_app, anon_client):
    r = anon_client.post("/login", data={"demo": "demo_hacker"})
    assert r.status_code == 302
    assert anon_client.get("/me").get_json()["data"]["user"] is None
