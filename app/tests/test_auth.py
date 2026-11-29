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


def _signup(client, name="Tess Neighbor", username="tess", password="correct horse", **extra):
    data = {"display_name": name, "username": username, "password": password}
    data.update(extra)
    return client.post("/signup", data=data)


def test_signup_creates_resident_account(fresh_app, anon_client):
    r = _signup(anon_client, neighbourhood="north-ward")
    assert r.status_code == 302
    user = _me(anon_client)
    assert user["display_name"] == "Tess Neighbor"
    assert "resident" in user["roles"]
    # The new resident exists in the runtime store (a fresh Town reads it).
    from app.db import Town
    town = Town()
    u = town.lookup_user(user["id"])
    assert u["display_name"] == "Tess Neighbor"
    assert u["email"] == ""
    assert "password_hash" not in u
    row = town.find_signup_by_username("TESS")
    assert row["username"] == "tess"
    assert row["password_hash"] and row["password_hash"] != "correct horse"


def test_signup_page_has_no_email_field(anon_client):
    html = anon_client.get("/signup").get_data(as_text=True)
    assert 'name="email"' not in html
    assert 'name="username"' in html
    assert 'name="password"' in html and 'autocomplete="new-password"' in html


def test_signup_then_sign_out_then_sign_back_in(fresh_app, anon_client):
    _signup(anon_client, username="Tess_1")
    first = _me(anon_client)
    anon_client.post("/logout")
    assert anon_client.get("/me").get_json()["data"]["user"] is None
    r = anon_client.post("/login", data={"username": "tess_1", "password": "correct horse"})
    assert r.status_code == 302
    again = _me(anon_client)
    assert again["id"] == first["id"]
    assert again["display_name"] == "Tess Neighbor"
    assert again["roles"] == ["resident"]


def test_login_page_has_account_form(anon_client):
    html = anon_client.get("/login").get_data(as_text=True)
    assert "Sign In With Your Account" in html
    assert 'name="username"' in html and 'type="password"' in html


def test_wrong_password_rejected_generically(fresh_app, anon_client):
    _signup(anon_client)
    anon_client.post("/logout")
    bad_pw = anon_client.post("/login", data={"username": "tess", "password": "wrong password"})
    no_user = anon_client.post("/login", data={"username": "nobody", "password": "wrong password"})
    for r in (bad_pw, no_user):
        assert r.status_code == 401
        assert "That username and password don&#39;t match." in r.get_data(as_text=True)
    assert anon_client.get("/me").get_json()["data"]["user"] is None


def test_duplicate_username_rejected(fresh_app, anon_client):
    _signup(anon_client)
    anon_client.post("/logout")
    r = _signup(anon_client, name="Someone Else", username="TESS")
    assert r.status_code == 400
    assert "taken" in r.get_data(as_text=True)
    assert anon_client.get("/me").get_json()["data"]["user"] is None


def test_reserved_usernames_rejected(anon_client):
    for name in ("demo_admin", "demoman", "u_demo_resident"):
        assert _signup(anon_client, username=name).status_code == 400


def test_bad_usernames_and_passwords_rejected(anon_client):
    cases = [
        {"username": "ab"},
        {"username": "x" * 25},
        {"username": "has space"},
        {"username": "bad!char"},
        {"username": ""},
        {"password": "short"},
        {"password": "x" * 129},
        {"password": ""},
        {"name": ""},
        {"name": "n" * 61},
    ]
    for case in cases:
        kwargs = {}
        if "name" in case:
            kwargs["name"] = case["name"]
        if "username" in case:
            kwargs["username"] = case["username"]
        if "password" in case:
            kwargs["password"] = case["password"]
        r = _signup(anon_client, **kwargs)
        assert r.status_code == 400, case
        assert anon_client.get("/me").get_json()["data"]["user"] is None


def test_signup_error_keeps_input_but_not_password(anon_client):
    r = _signup(anon_client, name="Keep Me", username="keepme", password="short")
    html = r.get_data(as_text=True)
    assert r.status_code == 400
    assert 'value="Keep Me"' in html and 'value="keepme"' in html
    assert "short" not in html.replace("shortcut", "")


def test_login_limiter_returns_429(fresh_app, anon_client):
    import app.app as app_mod

    app_mod._LOGIN_FAILS.clear()
    _signup(anon_client)
    anon_client.post("/logout")
    for _ in range(10):
        r = anon_client.post("/login", data={"username": "tess", "password": "nope nope nope"})
        assert r.status_code == 401
    r = anon_client.post("/login", data={"username": "tess", "password": "nope nope nope"})
    assert r.status_code == 429
    # Even the right password is held back while the limit stands.
    r = anon_client.post("/login", data={"username": "tess", "password": "correct horse"})
    assert r.status_code == 429
    app_mod._LOGIN_FAILS.clear()


def test_successful_logins_do_not_count_toward_limit(fresh_app, anon_client):
    import app.app as app_mod

    app_mod._LOGIN_FAILS.clear()
    _signup(anon_client)
    for _ in range(12):
        anon_client.post("/logout")
        r = anon_client.post("/login", data={"username": "tess", "password": "correct horse"})
        assert r.status_code == 302
    app_mod._LOGIN_FAILS.clear()


def test_bad_demo_value_redirects_to_login(fresh_app, anon_client):
    r = anon_client.post("/login", data={"demo": "demo_hacker"})
    assert r.status_code == 302
    assert anon_client.get("/me").get_json()["data"]["user"] is None
