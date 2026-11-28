"""Search layer: businesses/events/notices/board, case-insensitive, empty-safe."""
import sys

sys.path.insert(0, ".")

from app.db import Town  # noqa: E402
from app.search import search  # noqa: E402


def _town():
    return Town()


def test_search_finds_business_by_name():
    r = search(_town(), "bakehouse")
    assert any(b["id"] == "bannock-bakehouse" for b in r["businesses"])
    assert r["counts"]["businesses"] >= 1


def test_search_business_by_keyword_in_description():
    r = search(_town(), "butter tarts")
    assert any(b["id"] == "bannock-bakehouse" for b in r["businesses"])


def test_search_events():
    r = search(_town(), "parade")
    assert isinstance(r["events"], list)
    assert all("id" in e for e in r["events"])


def test_search_notices_and_posts():
    r = search(_town(), "outage")
    assert isinstance(r["notices"], list)
    # A live search must surface an APPROVED board post.
    from app.db import Town
    t = Town()
    post = next((p for p in t.seed_posts if p.get("status") == "approved"), None)
    assert post, "seed has no approved post to search for"
    title_word = (post["title"].split()[0] if post.get("title") else "a").strip(".,!?")
    r2 = search(t, title_word.lower())
    assert r2["counts"]["posts"] >= 1, (r2["counts"], title_word)


def test_search_case_insensitive():
    up = search(_town(), "BAKEHOUSE")["counts"]["businesses"]
    low = search(_town(), "bakehouse")["counts"]["businesses"]
    assert up == low >= 1


def test_search_empty_query_is_empty():
    r = search(_town(), "")
    assert r["total"] == 0
    assert r["businesses"] == [] and r["events"] == []


def test_search_no_match_is_safe():
    r = search(_town(), "zzzznotathing")
    assert r["total"] == 0
    assert all(isinstance(r[k], list) for k in ("businesses", "events", "notices", "posts"))


def test_search_counts_sum_to_total():
    t = _town()
    r = search(t, "bannock")
    assert r["total"] == sum(r["counts"].values())
