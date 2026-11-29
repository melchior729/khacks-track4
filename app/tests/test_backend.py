"""The backend behind every form and admin button on the site: roles as
REQUIREMENTS.md defines them, every kind of queue item, admin removals, owner
revocation, the owner dashboard, and events counted from the real date."""
import csv
from datetime import date

import pytest

import app.app as app_mod
import app.db as db_mod
from app.analytics import MIN_SEARCH_PEOPLE, business_insights, pick_range
from app.public_slice import PublicSlice
from app.tests.conftest import sign_in


def _pending(town, kind, target=None, business_id=None):
    for it in town.pending_queue_items():
        if it["kind"] == kind and (target is None or it["target_id"] == target) \
                and (business_id is None or it["business_id"] == business_id):
            return it
    raise AssertionError(f"no pending {kind} {target or business_id}")


def _unclaimed(town):
    return next(b for b in town.businesses.values()
                if (b.get("claim") or {}).get("status") in (None, "unclaimed"))


# --- roles ------------------------------------------------------------------

def test_resident_comment_is_queued_not_a_crash(resident_client, runtime_db):
    r = resident_client.post("/business/bannock-bakehouse/comment", data={"text": "Best tarts in town."})
    assert r.status_code == 302
    item = _pending(runtime_db, "comment", business_id="bannock-bakehouse")
    assert item["note"] == "Best tarts in town."


def test_owner_keeps_resident_abilities(owner_client, runtime_db):
    """An owner is a resident who claimed a business: they can comment and
    claim a second business, and both still wait for review."""
    assert owner_client.post("/business/pizza-corners/comment", data={"text": "Great slices."}).status_code == 302
    _pending(runtime_db, "comment", business_id="pizza-corners")
    other = _unclaimed(runtime_db)
    assert owner_client.post(f"/claim/{other['id']}", data={"note": "I bought it in October."}).status_code == 302
    _pending(runtime_db, "claim", business_id=other["id"])


def test_admin_edits_go_live_and_never_show_an_account_id(admin_client, runtime_db):
    r = admin_client.post("/edit/pizza-corners", data={"field_hours_note": "Open late Fridays"})
    assert r.status_code == 302
    b = runtime_db.get_business("pizza-corners")
    assert b["hours_note"] == "Open late Fridays"
    page = admin_client.get("/business/pizza-corners").get_data(as_text=True)
    assert "Fergie admin" in page and "u_demo_admin" not in page
    assert admin_client.post("/business/pizza-corners/update", data={"text": "New oven."}).status_code == 302


def test_owner_edit_source_hides_the_owner_id(owner_client):
    owner_client.post("/edit/bannock-bakehouse", data={"field_hours_note": "Tarts out at 9"})
    page = owner_client.get("/business/bannock-bakehouse").get_data(as_text=True)
    assert "Verified owner" in page and "u_demo_owner" not in page


# --- the review queue: every kind does what its button says ---------------------

def test_seed_edit_approval_applies_the_proposed_change(admin_client, runtime_db):
    item = _pending(runtime_db, "edit", business_id="lucky-dragon")
    assert item["payload"]["fields"] == {"website": "https://lucky-dragon.example"}
    admin_client.post(f"/queue/{item['id']}/approve")
    assert runtime_db.get_business("lucky-dragon")["website"] == "https://lucky-dragon.example"


def test_reported_reply_remove_and_keep(admin_client, runtime_db):
    reports = [i for i in runtime_db.pending_queue_items() if i["kind"] == "reported_reply" and i["target_id"]]
    keep, remove = reports[0], reports[1]
    for it in (keep, remove):
        post = runtime_db.find_reply(it["target_id"])["post_id"]
        assert it["target_id"] in {r["id"] for r in runtime_db.replies_for(post)}
    page = admin_client.get("/queue").get_data(as_text=True)
    assert "Remove Reply" in page and "Keep Reply" in page
    admin_client.post(f"/queue/{keep['id']}/reject")
    admin_client.post(f"/queue/{remove['id']}/approve")
    kept_post = runtime_db.find_reply(keep["target_id"])["post_id"]
    gone_post = runtime_db.find_reply(remove["target_id"])["post_id"]
    assert keep["target_id"] in {r["id"] for r in runtime_db.replies_for(kept_post)}
    assert remove["target_id"] not in {r["id"] for r in runtime_db.replies_for(gone_post)}


def test_seed_pending_post_and_comment_wait_then_publish(admin_client, anon_client, runtime_db):
    assert anon_client.get("/board/post_027").status_code == 404
    admin_client.post(f"/queue/{_pending(runtime_db, 'post', 'post_027')['id']}/approve")
    assert anon_client.get("/board/post_027").status_code == 200

    comment = _pending(runtime_db, "comment", "so_089")
    bid = comment["business_id"]
    assert "so_089" not in {c["id"] for c in runtime_db.shoutouts_for(bid)}
    admin_client.post(f"/queue/{comment['id']}/approve")
    assert "so_089" in {c["id"] for c in runtime_db.shoutouts_for(bid)}


def test_events_moderate_and_hidden_ones_stay_hidden(admin_client, anon_client, runtime_db):
    assert anon_client.get("/events/evt_044").status_code == 404  # rejected
    assert admin_client.get("/events/evt_044").status_code == 200
    assert "evt_044" not in {e["id"] for e in runtime_db.search_events("crypto")}
    assert anon_client.get("/events/evt_042").status_code == 404  # pending
    admin_client.post(f"/queue/{_pending(runtime_db, 'event', 'evt_042')['id']}/approve")
    assert anon_client.get("/events/evt_042").status_code == 200


def test_removal_request_takes_the_listing_down(admin_client, anon_client, runtime_db):
    item = _pending(runtime_db, "removal_request", business_id="second-look-vintage")
    admin_client.post(f"/queue/{item['id']}/approve")
    assert anon_client.get("/business/second-look-vintage").status_code == 404


# --- admin removals ----------------------------------------------------------------

def test_admin_removes_posts_replies_comments_and_events(admin_client, anon_client, runtime_db):
    post = runtime_db.approved_posts()[0]["id"]
    reply = next(p for p in runtime_db.approved_posts() if runtime_db.replies_for(p["id"]))
    reply_id = runtime_db.replies_for(reply["id"])[0]["id"]
    comment = runtime_db.shoutouts_for("bannock-bakehouse")[0]
    event = runtime_db.events_on_or_after(date(2026, 1, 1))[0]["id"]
    notice = runtime_db.all_notices_sorted()[0]["id"]

    admin_client.post(f"/board/{post}/remove")
    admin_client.post(f"/board/{reply['id']}/replies/{reply_id}/remove")
    admin_client.post("/business/bannock-bakehouse/comments/remove", data={"key": comment["text"]})
    admin_client.post(f"/events/{event}/remove")
    admin_client.post(f"/notices/{notice}/remove")

    assert anon_client.get(f"/board/{post}").status_code == 404
    assert reply_id not in {r["id"] for r in runtime_db.replies_for(reply["id"])}
    assert comment["id"] not in {c["id"] for c in runtime_db.shoutouts_for("bannock-bakehouse")}
    assert anon_client.get(f"/events/{event}").status_code == 404
    assert anon_client.get(f"/notices/{notice}").status_code == 404
    assert notice not in {n["id"] for n in runtime_db.all_notices_sorted()}
    ai_notices = PublicSlice(runtime_db).call_tool("list_town_notices", {"active_only": False})["notices"]
    assert all(not n["url"].endswith(f"/notices/{notice}") for n in ai_notices)


@pytest.mark.parametrize("who", ["demo_resident", "demo_owner"])
def test_removal_routes_refuse_non_admins(fresh_app, runtime_db, who):
    c = fresh_app.test_client()
    sign_in(c, who)
    post = runtime_db.approved_posts()[0]["id"]
    notice = runtime_db.all_notices_sorted()[0]["id"]
    for path in (f"/board/{post}/remove", "/events/evt_001/remove", f"/notices/{notice}/remove",
                 "/business/bannock-bakehouse/remove", "/business/bannock-bakehouse/revoke",
                 "/business/bannock-bakehouse/restore"):
        assert c.post(path).status_code == 403, path
    assert runtime_db.get_post(post)["status"] == "approved"
    assert runtime_db.get_notice(notice)
    assert runtime_db.get_business("bannock-bakehouse")


def test_remove_and_restore_a_listing(admin_client, anon_client, runtime_db):
    admin_client.post("/business/pizza-corners/remove")
    assert anon_client.get("/business/pizza-corners").status_code == 404
    assert "Pizza Corners" not in anon_client.get("/business?q=pizza").get_data(as_text=True)
    names = [b["name"] for b in PublicSlice(runtime_db).call_tool("search_businesses", {"query": "pizza"})["businesses"]]
    assert "Pizza Corners" not in names
    assert "pizza-corners" not in db_mod.Town().businesses  # survives a restart
    assert "Pizza Corners" in admin_client.get("/admin").get_data(as_text=True)

    admin_client.post("/business/pizza-corners/restore")
    assert anon_client.get("/business/pizza-corners").status_code == 200


def test_revoked_owner_loses_live_edits(admin_client, fresh_app, runtime_db):
    admin_client.post("/business/bannock-bakehouse/revoke")
    assert not runtime_db.is_verified_owner("u_demo_owner", "bannock-bakehouse")
    owner = fresh_app.test_client()
    sign_in(owner, "demo_owner")
    owner.post("/edit/bannock-bakehouse", data={"field_hours_note": "Should wait for review"})
    assert runtime_db.get_business("bannock-bakehouse").get("hours_note") != "Should wait for review"
    _pending(runtime_db, "edit", business_id="bannock-bakehouse")
    assert owner.get("/dashboard/owner/bannock-bakehouse").status_code == 302


# --- owner dashboard -------------------------------------------------------------------

def test_owner_dashboard_access(owner_client, resident_client, admin_client):
    page = owner_client.get("/dashboard/owner/bannock-bakehouse")
    assert page.status_code == 200 and "Page Views" in page.get_data(as_text=True)
    assert owner_client.get("/dashboard/owner/pizza-corners").status_code == 302  # not theirs
    assert resident_client.get("/dashboard/owner/bannock-bakehouse").status_code == 403
    assert admin_client.get("/dashboard/owner/pizza-corners").status_code == 200


def test_insights_count_only_visitors_who_accepted_cookies(runtime_db):
    today = date(2026, 11, 20)
    i = business_insights(runtime_db, "bannock-bakehouse", today=today)
    with open(db_mod.SEED_DIR + "/activity.csv", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["business_id"] == "bannock-bakehouse"
                and r["event"] == "page_view" and "2026-08-23" <= r["timestamp"][:10] <= "2026-11-20"]
    insiders = set(runtime_db.verified_owner_ids("bannock-bakehouse")) | {
        r["user_id"] for r in runtime_db.business_roles if r.get("business_id") == "bannock-bakehouse"}
    rows = [r for r in rows if r["user_id"] not in insiders]  # the bakery's own people aren't traffic
    accepted = sum(1 for r in rows if r["consent"] == "accepted")
    assert 0 < i["views"] == accepted < len(rows)
    assert sum(b["views"] for b in i["series"]["buckets"]) == i["views"]
    assert all(s["count"] >= MIN_SEARCH_PEOPLE and s["total"] >= s["count"] for s in i["searches"])


def test_search_terms_need_three_different_people(monkeypatch):
    import app.analytics as an

    d = date(2026, 11, 1)
    led = [(d, "butter tarts", "v1"), (d, "butter tarts", "v1"),  # one person, two sessions
           (d, "butter tarts", "v2"),
           (d, "sourdough", "v1"), (d, "sourdough", "v2"), (d, "sourdough", "v3")]
    searches = led + [(d, "sourdough", "v4"), (d, "butter tarts", "v9")]
    fake = {"led_to": {"b1": led}, "searches": searches, "by_business": {}, "first": d, "last": d}
    monkeypatch.setattr(an, "_seed", lambda: fake)
    rows = an._searches("b1", d, d)
    assert MIN_SEARCH_PEOPLE == 3
    assert [r["term"] for r in rows] == ["sourdough"], "two people never show a term"
    assert rows[0]["count"] == 3 and rows[0]["total"] == 4 and rows[0]["share"] == 75


def test_seed_counts_people_not_sessions():
    import app.analytics as an

    seed = an._seed()
    for entries in seed["led_to"].values():
        assert all(isinstance(who, str) and who for _, _, who in entries)
    assert any(who.startswith("v_") for _, _, who in seed["searches"])


def test_pick_range_presets_custom_and_fallback():
    today = date(2026, 11, 29)
    assert pick_range({"range": "30"}, today) == (date(2026, 10, 31), today, "30")
    assert pick_range({"range": "nonsense"}, today)[2] == "90"
    assert pick_range({"from": "2026-09-01", "to": "2026-09-30"}, today) == (date(2026, 9, 1), date(2026, 9, 30), "custom")
    start, end, key = pick_range({"from": "2026-12-05", "to": "2027-01-01"}, today)  # future end is cut to today
    assert end == today and start <= end and key == "custom"
    assert pick_range({"from": "bad", "to": "2026-09-30"}, today)[2] == "90"


def test_insights_follow_the_chosen_dates(runtime_db):
    today = date(2026, 11, 29)
    wide = business_insights(runtime_db, "bannock-bakehouse", today=today)
    month = business_insights(runtime_db, "bannock-bakehouse", today=today, start=date(2026, 10, 31))
    assert month["views"] < wide["views"]
    assert month["series"]["step"] == "day" and len(month["series"]["buckets"]) == 30
    # The 30 days before were tracked, so there's a comparison; before Aug 23 nothing was.
    assert month["prev"] and month["change"]["views"] is not None
    assert wide["prev"] is None and wide["change"]["views"] is None
    # A lead rate only shows with 10 or more visits behind it.
    assert all(r["rate"] is None or r["count"] >= 10 for r in wide["sources"] + wide["regions"])
    assert wide["findings"] and all(f["head"] and f["text"] for f in wide["findings"])
    assert sum(c["count"] for row in wide["popular"]["rows"] for c in row["cells"]) == wide["views"]


def test_owner_dashboard_tabs_and_ranges(owner_client, admin_client):
    page = admin_client.get("/dashboard/owner/bannock-bakehouse?range=30&tab=timing").get_data(as_text=True)
    assert "Popular Times" in page and 'aria-current="true">30 Days' in page
    assert 'id="od-panel-timing" aria-labelledby="od-tab-timing">' in page  # the chosen tab is the open one
    assert "Counts only, from visitors who accepted cookies." in page
    assert "Fergie never shows you who anyone was" not in page and "A lead is a tap" not in page
    # Without Plus, the deeper tabs offer Plus instead of the data.
    page = owner_client.get("/dashboard/owner/bannock-bakehouse?tab=visitors").get_data(as_text=True)
    assert "See More With Fergie Plus" in page and "How They Found Your Page" not in page


def test_live_page_views_count_for_the_owner(runtime_db, anon_client, monkeypatch):
    before = business_insights(runtime_db, "bannock-bakehouse")["views"]
    monkeypatch.setattr(app_mod, "_consent_ok", lambda: True)  # this visitor accepted cookies
    anon_client.post("/api/activity", json={"event_type": "page_view", "business_id": "bannock-bakehouse"})
    after = business_insights(runtime_db, "bannock-bakehouse")["views"]
    assert after == before + 1


# --- events count from the real date ----------------------------------------------------

def test_upcoming_events_start_today(runtime_db, monkeypatch):
    monkeypatch.setattr(db_mod, "today_local", lambda: date(2026, 12, 7))
    days = [e["starts"][:10] for e in runtime_db.upcoming_events(days=30)]
    assert days and min(days) >= "2026-12-07"


# --- Fergie Plus ------------------------------------------------------------------------

def test_fergie_plus_request_approve_cancel(owner_client, admin_client, runtime_db):
    page = owner_client.get("/business/bannock-bakehouse").get_data(as_text=True)
    assert "Get Fergie Plus" in page
    dash = owner_client.get("/dashboard/owner/bannock-bakehouse").get_data(as_text=True)
    assert "See More With Fergie Plus" in dash and "Fergie Neighbourhoods" not in dash

    owner_client.post("/business/bannock-bakehouse/plus", data={"contact_name": "Jo", "contact_phone": "519-555-0100"})
    assert runtime_db.plus_state("bannock-bakehouse") is None  # didn't agree to the price
    owner_client.post("/business/bannock-bakehouse/plus",
                      data={"contact_name": "Jo", "contact_phone": "519-555-0100", "agree": "1"})
    assert runtime_db.plus_state("bannock-bakehouse") == "pending"
    assert "Waiting for Approval" in owner_client.get("/business/bannock-bakehouse").get_data(as_text=True)

    admin_client.post(f"/queue/{_pending(runtime_db, 'plus_request', business_id='bannock-bakehouse')['id']}/approve")
    assert runtime_db.plus_state("bannock-bakehouse") == "active"
    assert "You're on Fergie Plus" in owner_client.get("/business/bannock-bakehouse").get_data(as_text=True)
    dash = owner_client.get("/dashboard/owner/bannock-bakehouse").get_data(as_text=True)
    assert "Fergie Neighbourhoods" in dash and "Sign-In Status" in dash
    admin = admin_client.get("/admin").get_data(as_text=True)
    assert "Bannock Bakehouse" in admin and "$15" in admin

    owner_client.post("/business/bannock-bakehouse/plus/cancel")
    assert runtime_db.plus_state("bannock-bakehouse") is None
    assert "Fergie Neighbourhoods" not in owner_client.get("/dashboard/owner/bannock-bakehouse").get_data(as_text=True)
    assert runtime_db.plus_billing()[0]["status"] == "cancelled"  # what's owed stays on record


def test_withdrawn_plus_request_leaves_the_queue(owner_client, runtime_db):
    owner_client.post("/business/bannock-bakehouse/plus",
                      data={"contact_name": "Jo", "contact_phone": "519-555-0100", "agree": "1"})
    _pending(runtime_db, "plus_request", business_id="bannock-bakehouse")
    owner_client.post("/business/bannock-bakehouse/plus/cancel")
    assert not [i for i in runtime_db.pending_queue_items() if i["kind"] == "plus_request"]


def test_only_the_verified_owner_can_request_plus(resident_client, owner_client, runtime_db):
    data = {"contact_name": "Jo", "contact_phone": "519-555-0100", "agree": "1"}
    assert resident_client.post("/business/bannock-bakehouse/plus", data=data).status_code == 403
    assert owner_client.post("/business/pizza-corners/plus", data=data).status_code == 403
    assert runtime_db.plus_state("pizza-corners") is None


def test_plus_never_changes_order(owner_client, admin_client, runtime_db):
    def order():
        return [b["name"] for b in PublicSlice(runtime_db).call_tool("search_businesses", {"query": "bakery"})["businesses"]]
    before = order()
    owner_client.post("/business/bannock-bakehouse/plus",
                      data={"contact_name": "Jo", "contact_phone": "519-555-0100", "agree": "1"})
    admin_client.post(f"/queue/{_pending(runtime_db, 'plus_request')['id']}/approve")
    assert order() == before
    visitor = app_mod.app.test_client()  # no badge or label anywhere a visitor looks
    assert "Plus" not in visitor.get("/business?q=bakery").get_data(as_text=True)
    assert "Plus" not in visitor.get("/business/bannock-bakehouse").get_data(as_text=True)


def test_months_billed():
    from app.plus import months_billed, owed
    assert months_billed(date(2026, 11, 29), date(2026, 11, 29)) == 1
    assert months_billed(date(2026, 11, 29), date(2026, 12, 28)) == 1
    assert months_billed(date(2026, 11, 29), date(2026, 12, 29)) == 2
    assert owed({"started_on": "2026-11-29", "ended_on": "2027-01-05"}, date(2027, 3, 1)) == 30


def test_owner_and_admin_visits_are_not_traffic(runtime_db, monkeypatch):
    before = business_insights(runtime_db, "bannock-bakehouse")["views"]
    for uid in ("u_demo_owner", "u_demo_admin", "u_demo_resident"):
        runtime_db.log_activity("page_view", user_id=uid, business_id="bannock-bakehouse")
    assert business_insights(runtime_db, "bannock-bakehouse")["views"] == before + 1  # only the resident


def test_owner_cannot_comment_on_own_business(owner_client, runtime_db):
    owner_client.post("/business/bannock-bakehouse/comment", data={"text": "Best bakery in town!"})
    assert not [i for i in runtime_db.pending_queue_items()
                if i["kind"] == "comment" and i["submitted_by"] == "u_demo_owner"]
    page = owner_client.get("/business/bannock-bakehouse").get_data(as_text=True)
    assert "comment on your own business." in page


def test_one_comment_per_person_per_business(resident_client, runtime_db):
    assert resident_client.post("/business/pizza-corners/comment", data={"text": "Great slices."}).status_code == 302
    resident_client.post("/business/pizza-corners/comment", data={"text": "Still great."})
    mine = [i for i in runtime_db.pending_queue_items() if i["kind"] == "comment"
            and i["business_id"] == "pizza-corners" and i["submitted_by"] == "u_demo_resident"]
    assert len(mine) == 1
    assert "already commented" in resident_client.get("/business/pizza-corners").get_data(as_text=True)


def test_suspended_account_is_signed_out(fresh_app):
    c = fresh_app.test_client()
    c.set_cookie(app_mod.SESSION_COOKIE_NAME, app_mod._make_session_token({"id": "u_spam"}))
    assert c.post("/business/pizza-corners/comment", data={"text": "BUY NOW"}).status_code in (302, 401, 403)
    assert not [i for i in app_mod.town.pending_queue_items() if i.get("submitted_by") == "u_spam"]
