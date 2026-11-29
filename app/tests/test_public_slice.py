"""The public slice AI tools read from: allow-listed, read-only, no people."""
import json
import re

import pytest

from app.public_slice import TOOLS_SPEC, PublicSlice


def _everything(slice_):
    """Every tool output the slice can produce for the seed town, as one string."""
    town = slice_._town
    out = [slice_.call_tool("get_town_info"), slice_.slice_manifest()]
    out.append(slice_.call_tool("search_businesses", {"limit": 25}))
    out += [slice_.call_tool("get_business", {"business_id": bid}) for bid in town.businesses]
    out.append(slice_.call_tool("list_upcoming_events", {"days": 90, "limit": 25}))
    out.append(slice_.call_tool("list_town_notices", {"active_only": False, "limit": 25}))
    out.append(slice_.call_tool("search_community_board", {"limit": 25}))
    out += [slice_.call_tool("get_board_post", {"post_id": p["id"]}) for p in town.approved_posts()]
    return json.dumps(out, ensure_ascii=False)


def test_no_user_ids_emails_or_poster_names(runtime_db):
    blob = _everything(PublicSlice(runtime_db))
    assert not re.search(r"\bu_[a-z0-9_]+\b", blob), "a user id leaked"
    assert not re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", blob), "an email leaked"
    for user in runtime_db.users.values():
        name = (user.get("display_name") or "").strip()
        if " " in name:  # full names only; single words collide with ordinary text
            assert name not in blob, f"a resident's name leaked: {name}"


def test_owner_edit_provenance_drops_the_user_id(runtime_db):
    runtime_db.apply_verified_owner_edit("bannock-bakehouse", "u_demo_owner", {"description": "Fresh bread daily."})
    b = PublicSlice(runtime_db).call_tool("get_business", {"business_id": "bannock-bakehouse"})
    assert b["description"] == "Fresh bread daily."
    assert {"fact": "description", "source": "Verified owner"}.items() <= next(
        s for s in b["sources"] if s["fact"] == "description").items()
    assert "u_demo_owner" not in json.dumps(b)


def test_only_moderator_approved_board_content(runtime_db):
    slice_ = PublicSlice(runtime_db)
    pending = next(p for p in runtime_db.all_board_posts() if p.get("status") != "approved")
    with pytest.raises(ValueError):
        slice_.call_tool("get_board_post", {"post_id": pending["id"]})
    listed = {p["id"] for p in slice_.call_tool("search_community_board", {"limit": 25})["posts"]}
    assert pending["id"] not in listed
    # rep_0001 was removed for personal info; rep_0088 is hidden pending review.
    blob = _everything(slice_)
    assert "Removed by a moderator" not in blob
    assert "Hidden while a moderator reviews" not in blob


def test_runtime_pending_comment_stays_out(runtime_db):
    runtime_db.create_business_comment("bannock-bakehouse", "u_demo_resident", "Pending words here")
    b = PublicSlice(runtime_db).call_tool("get_business", {"business_id": "bannock-bakehouse"})
    assert "Pending words here" not in json.dumps(b)


def test_bad_calls_raise_value_error(runtime_db):
    slice_ = PublicSlice(runtime_db)
    for name, args in [
        ("drop_tables", {}),
        ("get_business", {"business_id": "nope"}),
        ("search_businesses", {"limit": "5"}),
        ("search_businesses", {"sql": "1"}),
        ("search_businesses", {"category": "spaceships"}),
        ("list_town_notices", {"kind": "alien_landing"}),
    ]:
        with pytest.raises(ValueError):
            slice_.call_tool(name, args)


def test_search_finds_and_orders_fairly(runtime_db):
    slice_ = PublicSlice(runtime_db, base_url="https://fergie.example")
    hits = slice_.call_tool("search_businesses", {"query": "bakeries"})["businesses"]
    assert hits[0]["id"] == "bannock-bakehouse"
    assert hits[0]["url"] == "https://fergie.example/business/bannock-bakehouse"
    every = slice_.call_tool("search_businesses", {"limit": 25})["businesses"]
    names = [b["name"].lower() for b in every]
    assert names == sorted(names), "with no query, order is alphabetical, nothing promoted"


def test_tools_spec_is_valid_json_schema_shape():
    names = [t["name"] for t in TOOLS_SPEC]
    assert len(names) == len(set(names)) == 7
    for t in TOOLS_SPEC:
        assert t["description"] and t["inputSchema"]["type"] == "object"
