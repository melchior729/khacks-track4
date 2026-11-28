"""Business claims & owner edits: verify gate, live overlay, provenance.

Access rules under test:
- Claim requires a signed-in user; verifying happens only in /queue (admin).
- ONLY a verified owner's edits to their OWN business apply live (overlay
  with provenance). Everyone else's suggestions wait in the queue.
"""
import re
import sys

sys.path.insert(0, ".")

from app.db import Town, today_iso  # noqa: E402

UNCLAIMED = "bannock-river-dental"
NOT_OWNED = "bannock-gorge-campground"
OWNED = "bannock-bakehouse"  # u_demo_owner's per seed business_roles


def _assert_queue_has(admin_client, needle):
    """Assert the admin's queue mentions this business (by name or id)."""
    html = admin_client.get("/queue").get_data(as_text=True)
    name = (Town().businesses.get(needle) or {}).get("name") or needle
    assert needle in html or name in html, "queue does not mention %r" % needle
    return html


def test_claim_requires_signin(anon_client):
    r = anon_client.post("/claim/" + UNCLAIMED, data={"note": "mine"})
    assert r.status_code == 302
    assert "/login" in (r.headers.get("Location") or "")


def test_claim_flow_creates_queue_item(
    base_env, fresh_app, resident_client, admin_client
):
    r = resident_client.post("/claim/" + UNCLAIMED, data={"note": "I chair the dental corp."})
    assert r.status_code == 302

    # Business still unclaimed until the admin verifies.
    t = Town()
    assert t.get_business(UNCLAIMED)["claim"]["status"] == "unclaimed"
    _assert_queue_has(admin_client, UNCLAIMED)


def test_verified_owner_edit_applies_live_with_provenance(
    base_env, fresh_app, owner_client
):
    """demo_owner owns bannock-bakehouse per seed -> edits go LIVE."""
    new_desc = "Fresh bread daily; butter tarts sell out by ten."
    r = owner_client.post(
        "/edit/" + OWNED,
        data={
            "field_description": new_desc,
            "new_value_owner_content.text": "Ask about the rye.",
        },
    )
    assert r.status_code == 302

    b = Town().get_business(OWNED)
    assert b["description"] == new_desc  # live
    assert b["owner_content"]["text"] == "Ask about the rye."
    prov = {p["field"]: p for p in b["provenance"]}
    assert prov["description"]["source"].startswith("verified owner")
    assert prov["description"]["as_of"] == today_iso()

    # And the page says where it came from.
    html = owner_client.get("/business/" + OWNED).get_data(as_text=True)
    assert "verified owner" in html
    assert new_desc in html


def test_non_owner_edit_waits_in_queue_never_goes_live(
    base_env, fresh_app, resident_client, admin_client
):
    original = Town().get_business(NOT_OWNED)["description"]
    vandal = "TOTALLY NOT MY BUSINESS NOW"
    r = resident_client.post(
        "/edit/" + NOT_OWNED,
        data={"field_description": vandal, "note": "vandal test"},
    )
    assert r.status_code == 302  # queued + redirected, not an error

    assert Town().get_business(NOT_OWNED)["description"] == original
    _assert_queue_has(admin_client, "vandal test")


def test_claim_then_verified_owner_edits_live(base_env, fresh_app, resident_client, admin_client):
    """resident claims -> admin verifies -> the same resident now edits live."""
    r = resident_client.post("/claim/" + UNCLAIMED, data={"note": "the dentist is me"})
    assert r.status_code == 302
    html = _assert_queue_has(admin_client, UNCLAIMED)

    m = re.search(r"/queue/(q_[0-9a-f]+)/approve", html)
    assert m, "claim not actionable in queue"
    assert admin_client.post("/queue/%s/approve" % m.group(1)).status_code in (200, 302)

    t = Town()
    assert t.is_verified_owner("u_demo_resident", UNCLAIMED)
    assert t.get_business(UNCLAIMED)["claim"]["status"] == "verified"

    r = resident_client.post(
        "/edit/" + UNCLAIMED, data={"field_description": "Family dentistry, Saturdays now."}
    )
    assert r.status_code == 302
    b = t.get_business(UNCLAIMED)
    assert b["description"] == "Family dentistry, Saturdays now."
    prov = {p["field"]: p for p in b["provenance"]}
    assert prov["description"]["source"].startswith("verified owner")


def test_owner_cannot_live_edit_someone_elses_page(
    base_env, fresh_app, owner_client, admin_client
):
    """Verified ownership is per-business, not a superpower."""
    original = Town().get_business(NOT_OWNED)["description"]
    r = owner_client.post("/edit/" + NOT_OWNED, data={"field_description": "not mine"})
    assert r.status_code == 302  # queued as a suggestion, never live
    assert Town().get_business(NOT_OWNED)["description"] == original
