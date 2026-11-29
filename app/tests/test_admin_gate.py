"""Admin gate: /queue + admin actions are 403 for non-admins, 200 for admin.

The contract is explicit: hiding UI is not enough; the server must refuse.
"""
import re
import sys

sys.path.insert(0, ".")


def _first_queue_id(admin_client):
    html = admin_client.get("/queue").get_data(as_text=True)
    m = re.search(r"/queue/(q_[0-9a-f]+)/approve", html)
    return m.group(1) if m else None


def test_queue_redirects_anonymous(anon_client):
    r = anon_client.get("/queue")
    assert r.status_code == 302  # to login, not a leak of the page


def test_queue_403_for_resident_and_owner(resident_client, owner_client):
    r = resident_client.get("/queue")
    assert r.status_code == 403, r.status_code
    r = owner_client.get("/queue")
    assert r.status_code == 403, r.status_code


def test_queue_200_for_admin(admin_client):
    r = admin_client.get("/queue")
    assert r.status_code == 200
    assert "Review Queue" in r.get_data(as_text=True)


def test_admin_route_403_for_non_admins(resident_client):
    r = resident_client.get("/admin")
    assert r.status_code == 403


def test_admin_route_200_for_admin(admin_client):
    assert admin_client.get("/admin").status_code == 200


def test_owner_dashboard_403_for_resident(base_env, resident_client):
    r = resident_client.get("/dashboard/owner/bannock-bakehouse")
    assert r.status_code == 403


def test_owner_dashboard_200_for_owner_of_that_business(base_env, owner_client):
    r = owner_client.get("/dashboard/owner/bannock-bakehouse")
    assert r.status_code == 200, r.status_code


def test_moderate_actions_403_for_non_admin(base_env, fresh_app, resident_client, admin_client):
    """A signed-in resident cannot approve/reject queue items."""
    resident_client.post(
        "/board/post",
        data={"kind": "general", "title": "mod gate test", "body": "x"},
    )
    qid = _first_queue_id(admin_client)
    assert qid, "no queue item to test with"
    r = resident_client.post("/queue/%s/approve" % qid)
    assert r.status_code == 403, r.status_code
    r = resident_client.post("/queue/%s/reject" % qid)
    assert r.status_code == 403, r.status_code
    # still pending, still not public
    anon = fresh_app.test_client()
    assert "mod gate test" not in anon.get("/board").get_data(as_text=True)
