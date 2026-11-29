"""Reporting a reply: residents report, reports gather in the admin queue,
and a reply is hidden until review after 3 people report it or at once for
personal information."""
from __future__ import annotations

import pytest

from app.tests.conftest import sign_in


def _visible_reply(town, exclude=()):
    """A visible seed reply on an approved post, by someone who isn't a demo
    account, with no seed report already waiting on it."""
    reported = {i.get("reply_id") for i in town.review_queue_seed if i.get("reply_id")}
    for r in town.seed_replies:
        post = town.get_post(r["post_id"]) or {}
        if (r.get("status") == "visible" and post.get("status") == "approved"
                and r["id"] not in reported and r["id"] not in exclude
                and not str(r.get("author_user_id") or "").startswith("u_demo")):
            return r
    raise AssertionError("no visible seed reply to report")


def _report(client, reply, reason="unkind"):
    return client.post(f"/board/{reply['post_id']}/replies/{reply['id']}/report", data={"reason": reason})


def _queue_item(town, reply_id):
    return town.pending_queue_item("reported_reply", reply_id)


def _shown(client, reply):
    page = client.get(f"/board/{reply['post_id']}").get_data(as_text=True)
    return f'id="r-{reply["id"]}"' in page


def _new_resident(app, name):
    c = app.test_client()
    r = c.post("/signup", data={"display_name": name.title(), "username": name, "password": "longenough1"})
    assert r.status_code == 302
    return c


def test_report_goes_to_queue_and_marks_reported(runtime_db, resident_client):
    reply = _visible_reply(runtime_db)
    r = _report(resident_client, reply)
    assert r.status_code == 302
    item = _queue_item(runtime_db, reply["id"])
    assert item and item["payload"]["report_count"] == 1
    assert item["payload"]["reasons"] == {"unkind": 1}
    assert item["payload"]["snapshot"] == reply["text"]
    assert _shown(resident_client, reply), "one report doesn't hide a reply"
    page = resident_client.get(f"/board/{reply['post_id']}").get_data(as_text=True)
    assert "reply-report--done" in page


def test_one_report_per_person(runtime_db, resident_client):
    reply = _visible_reply(runtime_db)
    _report(resident_client, reply)
    r = _report(resident_client, reply, reason="spam")
    assert r.status_code == 302
    item = _queue_item(runtime_db, reply["id"])
    assert item["payload"]["report_count"] == 1
    page = resident_client.get(f"/board/{reply['post_id']}").get_data(as_text=True)
    assert "already reported" in page


def test_three_people_hide_it_and_keep_brings_it_back(runtime_db, fresh_app, resident_client, owner_client, admin_client):
    reply = _visible_reply(runtime_db)
    _report(resident_client, reply, "unkind")
    _report(owner_client, reply, "unkind")
    assert _shown(fresh_app.test_client(), reply), "two reports leave it up"
    _report(_new_resident(fresh_app, "thirdperson"), reply, "spam")
    assert not _shown(fresh_app.test_client(), reply), "three different people hide it"
    item = _queue_item(runtime_db, reply["id"])
    assert item["payload"]["report_count"] == 3
    queue = admin_client.get("/queue").get_data(as_text=True)
    assert "3 reports:" in queue and "Unkind (2), Spam (1)" in queue
    assert "Hidden from the board until you decide" in queue
    r = admin_client.post(f"/queue/{item['id']}/reject")
    assert r.status_code == 302
    assert _shown(fresh_app.test_client(), reply), "Keep Reply puts it back"


def test_personal_info_hides_at_once_and_remove_takes_it_down(runtime_db, fresh_app, resident_client, admin_client):
    reply = _visible_reply(runtime_db)
    _report(resident_client, reply, "personal_info")
    assert not _shown(fresh_app.test_client(), reply)
    item = _queue_item(runtime_db, reply["id"])
    admin_client.post(f"/queue/{item['id']}/approve")
    assert runtime_db.reply_detail(reply["id"])["status"] == "removed"
    assert not _shown(fresh_app.test_client(), reply)


def test_hidden_reply_leaves_ai_and_mcp_answers(runtime_db, resident_client):
    from app.public_slice import PublicSlice

    reply = _visible_reply(runtime_db)
    _report(resident_client, reply, "personal_info")
    ids = [r["id"] for r in runtime_db.replies_for(reply["post_id"])]
    assert reply["id"] not in ids
    before = len(ids) + 1
    out = PublicSlice(runtime_db).call_tool("get_board_post", {"post_id": reply["post_id"]})
    shown = out["reply_list"]
    assert len(shown) == before - 1, "the AI and MCP see one reply fewer"


def test_reports_join_a_seed_report_already_waiting(runtime_db, resident_client):
    seed = next(i for i in runtime_db.review_queue_seed
                if i["kind"] == "reported_reply" and i["status"] == "pending"
                and (runtime_db.reply_detail(i["reply_id"]) or {}).get("status") == "visible")
    reply = runtime_db.reply_detail(seed["reply_id"])
    before = seed["report_count"]
    _report(resident_client, reply, "spam")
    item = _queue_item(runtime_db, reply["id"])
    assert item["id"] == f"sq_{seed['id']}"
    assert item["payload"]["report_count"] == before + 1
    assert item["payload"]["reasons"].get("spam") == 1


def test_cannot_report_own_reply(runtime_db, resident_client, admin_client):
    post = next(p for p in runtime_db.seed_posts if p["status"] == "approved")
    resident_client.post(f"/board/{post['id']}/reply", data={"text": "My own words here"})
    queued = next(i for i in runtime_db.pending_queue_items() if i["kind"] == "reply")
    admin_client.post(f"/queue/{queued['id']}/approve")
    mine = runtime_db.reply_detail(queued["target_id"])
    assert mine["status"] == "approved"
    page = resident_client.get(f"/board/{post['id']}").get_data(as_text=True)
    assert f"/replies/{mine['id']}/report" not in page, "no Report link on your own reply"
    r = _report(resident_client, mine)
    assert r.status_code == 302
    assert _queue_item(runtime_db, mine["id"]) is None


def test_bad_reason_and_wrong_ids(runtime_db, resident_client):
    reply = _visible_reply(runtime_db)
    _report(resident_client, reply, "made_up")
    assert _queue_item(runtime_db, reply["id"]) is None
    other = _visible_reply(runtime_db, exclude={reply["id"]})
    wrong_post = other["post_id"] if other["post_id"] != reply["post_id"] else "post_does_not_exist"
    r = resident_client.post(f"/board/{wrong_post}/replies/{reply['id']}/report", data={"reason": "spam"})
    assert r.status_code == 404
    r = resident_client.post(f"/board/{reply['post_id']}/replies/rep_nope/report", data={"reason": "spam"})
    assert r.status_code == 404


def test_visitors_sign_in_and_admins_remove_instead(runtime_db, anon_client, admin_client):
    reply = _visible_reply(runtime_db)
    r = _report(anon_client, reply)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    r = _report(admin_client, reply)
    assert r.status_code == 403
    page = admin_client.get(f"/board/{reply['post_id']}").get_data(as_text=True)
    assert 'data-report-url' not in page and "report-dialog" not in page


def test_report_link_dialog_and_fallback_page(runtime_db, resident_client):
    reply = _visible_reply(runtime_db)
    page = resident_client.get(f"/board/{reply['post_id']}").get_data(as_text=True)
    assert f'data-report-url="/board/{reply["post_id"]}/replies/{reply["id"]}/report"' in page
    assert 'id="report-dialog"' in page and 'data-swap="#replies"' in page and 'id="replies"' in page
    for label in ("Spam", "Off Topic", "Unkind", "Personal Info", "Wrong Info"):
        assert label in page
    r = resident_client.get(f"/board/{reply['post_id']}/replies/{reply['id']}/report")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Report This Reply" in html and reply["text"] in html and 'name="reason"' in html


def test_queue_buttons_update_in_place(runtime_db, admin_client):
    """Queue and admin dashboard buttons swap their list in place instead of reloading."""
    queue = admin_client.get("/queue").get_data(as_text=True)
    assert 'id="queue-items"' in queue and 'data-swap="#queue-items"' in queue
    admin = admin_client.get("/admin").get_data(as_text=True)
    for sel in ('id="admin-queue-list"', 'id="admin-stats"', 'id="admin-plus"'):
        assert sel in admin
    assert 'data-swap="#admin-queue-list, #admin-stats, #admin-plus"' in admin
    item = runtime_db.pending_queue_items()[0]
    r = admin_client.post(f"/queue/{item['id']}/reject", data={"next": "/admin"})
    assert r.headers["Location"].endswith("/admin")


def test_post_links_render_as_real_links(runtime_db, anon_client):
    """Seed links name an event, business, notice or place; they render as
    links, never as raw data, and typed links must be http(s)."""
    import re as _re
    from app.app import _post_links

    for p in runtime_db.seed_posts:
        if p["status"] != "approved" or not p.get("links"):
            continue
        html = anon_client.get(f"/board/{p['id']}").get_data(as_text=True)
        assert "{'kind'" not in html and "&#39;kind&#39;" not in html, p["id"]
    page = anon_client.get("/board/post_002").get_data(as_text=True)
    assert "River Trail Footbridge" in page and "openstreetmap.org" in page
    ev = next(p for p in runtime_db.seed_posts if p["status"] == "approved"
              and any(isinstance(l, dict) and l.get("kind") == "event" and runtime_db.get_event(l["id"]) for l in p.get("links") or []))
    eid = next(l["id"] for l in ev["links"] if l.get("kind") == "event" and runtime_db.get_event(l["id"]))
    assert f'href="/events/{eid}"' in anon_client.get(f"/board/{ev['id']}").get_data(as_text=True)
    typed = _post_links({"links": ["javascript:alert(1)", "https://example.org/x", "  "]})
    assert [l["href"] for l in typed] == ["https://example.org/x"]


def test_suggested_edit_reads_plainly_in_queue(admin_client):
    """A proposed hours change shows as times, not a raw Python list."""
    from app.app import edit_field, edit_value

    assert edit_field("hours.mon") == "Monday Hours"
    assert edit_value([["11:30", "21:00"]]) == "11:30 am to 9 pm"
    assert edit_value([]) == "Closed"
    assert edit_value({"mon": [["9:00", "17:00"]], "tue": []}) == "Monday 9 am to 5 pm; Tuesday Closed"
    for path in ("/queue", "/admin"):
        page = admin_client.get(path).get_data(as_text=True)
        assert "[[&#39;" not in page and "[['" not in page, path
        assert "Monday Hours: “11:30 am to 9 pm”" in page, path


def test_reject_flash_is_spelled_right(runtime_db, admin_client):
    item = next(i for i in runtime_db.pending_queue_items() if i["kind"] == "comment")
    page = admin_client.post(f"/queue/{item['id']}/reject", follow_redirects=True).get_data(as_text=True)
    assert "Comment rejected." in page and "rejectd" not in page


def test_new_owner_can_add_a_note_when_the_seed_had_none():
    """65 seed businesses have no owner's note; a verified owner's first note
    must still show, dated the day it was written."""
    from app.db import _apply_overlay

    row = {"value": "Fresh fudge every Saturday.", "as_of": "2026-11-29", "updated_by": "u_maya"}
    out = _apply_overlay({"id": "x", "owner_content": None}, {"owner_content.text": row})
    assert out["owner_content"]["text"] == "Fresh fudge every Saturday."
    assert out["owner_content"]["edited"] == "2026-11-29"
    assert "owner_content.text" in out["_overlay_fields"]


def test_pending_reply_shows_its_words_in_the_queue(runtime_db, resident_client, admin_client):
    post = next(p for p in runtime_db.seed_posts if p["status"] == "approved")
    resident_client.post(f"/board/{post['id']}/reply", data={"text": "Words the admin needs to read"})
    for path in ("/queue", "/admin"):
        page = admin_client.get(path).get_data(as_text=True)
        assert "Reply: “Words the admin needs to read”" in page, path
        assert f"Reply on “{post['title'][:80]}”" in page.replace("&#39;", "'").replace("&amp;", "&"), path


def test_owner_save_message_reads_plainly_and_skips_untouched_fields(runtime_db, owner_client):
    """The Edit Page form sends every field; only changed ones are saved, and
    the message names them in words, never as raw field keys."""
    bid = "bannock-bakehouse"
    b = runtime_db.get_business(bid)
    r = owner_client.post(f"/edit/{bid}", data={
        "new_value_owner_content.text": "Fresh fudge every Saturday.",
        "field_phone": b["phone"], "field_description": b["description"],
    }, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "Saved. Live on your page now: From the Owner." in page
    flash_text = page.split("Saved.")[1].split("<")[0]
    assert "owner_content" not in flash_text and "with provenance:" not in page
    rows = runtime_db.overlay_for(bid)
    assert "owner_content.text" in rows and "phone" not in rows and "description" not in rows


def test_post_title_box_is_styled_like_the_others(resident_client):
    page = resident_client.get("/board/post").get_data(as_text=True)
    assert 'id="bp-title" type="text"' in page
