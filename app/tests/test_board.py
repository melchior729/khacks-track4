"""Board flows: post -> queue -> approve -> public; replies gate on resident.

Access rule under test: writing to the board requires a signed-in resident;
admins moderate via /queue; nothing publishes unapproved.
"""
import re
import sys

sys.path.insert(0, ".")


def _approval_ids(html, action="approve"):
    return re.findall(r"/queue/(q_[0-9a-f]+)/" + action, html)


def test_board_requires_resident_to_post(anon_client):
    # Visitors are bounced to login, never published.
    r = anon_client.post(
        "/board/post",
        data={"kind": "general", "title": "anon spam", "body": "buy stuff"},
    )
    assert r.status_code == 302
    assert "/login" in (r.headers.get("Location") or "")
    assert "anon spam" not in anon_client.get("/board").get_data(as_text=True)


def test_owner_posts_still_go_through_review(owner_client, runtime_db):
    """REQUIREMENTS.md: an owner is a resident who claimed a business, and
    "their board posts and anything else they submit still go through review"."""
    r = owner_client.post(
        "/board/post",
        data={"kind": "general", "title": "Owner's notice", "body": "We're hiring for the holidays."},
    )
    assert r.status_code == 302
    mine = [p for p in runtime_db.posts_by_author("u_demo_owner") if p["title"] == "Owner's notice"]
    assert mine and mine[0]["status"] == "pending"
    assert any(i["kind"] == "post" and i["target_id"] == mine[0]["id"] for i in runtime_db.pending_queue_items())


def test_post_goes_to_queue_then_public(base_env, fresh_app, resident_client, admin_client):
    """Post -> awaiting review -> admin approves -> public on /board."""
    title = "Lost mitten near the rink"
    r = resident_client.post(
        "/board/post",
        data={
            "kind": "lost_found",
            "title": title,
            "body": "Grey mitten, small, found by the arena door.",
            "neighbourhood": "north-ward",
        },
    )
    assert r.status_code == 302, (r.status_code, r.headers.get("Location"))

    board_html = resident_client.get("/board").get_data(as_text=True)
    # The author sees it under 'Your posts awaiting review'...
    assert "Your posts awaiting review" in board_html
    assert title in board_html
    # ...but an anonymous visitor does NOT see it yet.
    assert title not in fresh_app.test_client().get("/board").get_data(as_text=True)

    # A resident cannot open the moderation queue (signed-in miss -> 403).
    assert resident_client.get("/queue").status_code == 403

    # Admin sees it and approves.
    qhtml = admin_client.get("/queue").get_data(as_text=True)
    assert title in qhtml
    ids = _approval_ids(qhtml)
    assert ids, "no approve action for the pending post"
    assert admin_client.post("/queue/%s/approve" % ids[0]).status_code in (302, 200)

    # Now public for everyone (fresh anonymous visit).
    anon_html = fresh_app.test_client().get("/board").get_data(as_text=True)
    assert title in anon_html
    pid = re.search(r"/board/(post_r[0-9a-f]+)", anon_html)
    if pid:
        detail = fresh_app.test_client().get("/board/%s" % pid.group(1))
        assert detail.status_code == 200
        assert "Grey mitten" in detail.get_data(as_text=True)


def test_reject_keeps_post_hidden(base_env, fresh_app, resident_client, admin_client):
    title = "Junk mail scam warning"
    resident_client.post(
        "/board/post",
        data={"kind": "general", "title": title, "body": "never mind"},
    )
    qhtml = admin_client.get("/queue").get_data(as_text=True)
    ids = _approval_ids(qhtml, "reject")
    assert ids
    admin_client.post("/queue/%s/reject" % ids[0])
    assert title not in fresh_app.test_client().get("/board").get_data(as_text=True)


def test_reply_requires_resident_and_goes_to_queue(
    base_env, fresh_app, resident_client, admin_client
):
    text = "I have that mitten's twin!"
    post_id = "post_001"  # seeded approved post
    r = resident_client.post("/board/%s/reply" % post_id, data={"text": text})
    assert r.status_code == 302, (r.status_code, r.headers.get("Location"))

    # Reply must not be visible before approval. Jinja escapes the text, so
    # match on an apostrophe-free snippet of the reply.
    snippet = "have that mitten"
    assert snippet not in fresh_app.test_client().get("/board/%s" % post_id).get_data(as_text=True)

    # Admin approves the reply from the queue.
    qhtml = admin_client.get("/queue").get_data(as_text=True)
    assert "reply" in qhtml
    ids = _approval_ids(qhtml)
    assert ids
    admin_client.post("/queue/%s/approve" % ids[0])

    html = fresh_app.test_client().get("/board/%s" % post_id).get_data(as_text=True)
    assert snippet in html, "reply never made it through the queue"


def test_anon_reply_redirects_to_login(anon_client):
    r = anon_client.post("/board/post_001/reply", data={"text": "hi"})
    assert r.status_code == 302
    assert "/login" in (r.headers.get("Location") or "")
