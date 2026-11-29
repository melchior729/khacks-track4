"""Seed backlog -> runtime queue_items: every Town boot copies review_queue.json.

Who shows up: only pending seed rows appear in pending_queue_items() (decided
seeds keep their decided status so history survives without re-requesting
admin work). The write is INSERT OR IGNORE with deterministic queue_ids
("sq_<seed id>"), so rebooting a live database never duplicates or resurrects
a row — meanwhile runtime rows from real activity use random "q_" ids and
are untouched.
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/..")

from sqlite3 import connect  # noqa: E402

import app.db as db_mod  # from conftest's sys.path bootstrap  # noqa: E402
from app.db import Town  # noqa: E402

# 17 pending items in review_queue.json, plus seed content still waiting on a
# moderator with no queue item of its own: 6 posts, 11 business comments and
# 2 events (the one held reply already has a reported-reply item).
PENDING_SEEDS = 17 + 6 + 11 + 2
DECIDED_SEEDS = 30


def _point_db_at(monkeypatch, tmp_path):
    dbfile = str(tmp_path / "portal.sqlite3")
    monkeypatch.setattr(db_mod, "DB_PATH", dbfile)
    monkeypatch.setenv("FERGIE_RUNTIME_DB", dbfile)
    return dbfile


def test_seed_backlog_fresh_town_queue(monkeypatch, tmp_path):
    """A first boot on a brand-new database ends with the whole 47-item seed
    (17 pending + 30 decided) in queue_items; the pending ones flow through
    pending_queue_items().
    """
    dbfile = _point_db_at(monkeypatch, tmp_path)

    town = Town()
    pending = town.pending_queue_items()

    seed_ids = {it["id"] for it in pending}
    assert all(i.startswith("sq_") for i in seed_ids)
    assert len(seed_ids) == PENDING_SEEDS

    # A decided-approved claim seed is still decided, not a new pending row.
    assert "sq_rq_003" not in seed_ids  # rq_003: approved claim seed

    kinds = {it["kind"] for it in pending}
    assert kinds == {
        "claim", "edit", "correction_flag", "removal_request",
        "event", "creator_work", "reported_reply", "post", "comment",
    }, sorted(kinds)

    # pending_queue_items sorts by created_at ASC: the oldest pending seed
    # (by "submitted", with file order as tie-break) has to come first.
    # The queue now also holds seed posts, comments and events, so check the
    # order itself: oldest first throughout.
    stamps = [it["created_at"] for it in pending]
    assert stamps == sorted(stamps)

    con = connect(dbfile)
    try:
        (total, decided) = con.execute(
            "SELECT COUNT(*), SUM(CASE WHEN status <> 'pending' THEN 1 ELSE 0 END) "
            "FROM queue_items"
        ).fetchone()
    finally:
        con.close()
    assert total == 66 and decided == DECIDED_SEEDS  # 47 seed queue + 19 seed backlog


def test_seed_backlog_reboot_no_duplicates(monkeypatch, tmp_path):
    """A second Town() pointed at the same database file must not duplicate
    the seed rows or resurrect a row the admin already acted on in the
    first instance's lifetime.
    """
    dbfile = _point_db_at(monkeypatch, tmp_path)

    first = Town()
    runtime_ids = []
    for _ in range(5):
        runtime_ids.append(
            first.add_queue_item(
                kind="post",
                target_id="post_seed_x",
                submitted_by="u_demo_resident",
                note="demo runtime",
                payload={"title": "seed x"},
            )
        )
    assert len(first.pending_queue_items()) == PENDING_SEEDS + 5
    for qid in runtime_ids:
        first.resolve_queue_item(qid, "approved", "u_demo_admin")

    second = Town()  # same sqlite file, brand-new instance
    live = second.pending_queue_items()

    runtime_now = [it for it in live if it["id"].startswith("q_")]
    assert runtime_now == []  # admin's decisions on runtime rows persisted
    seed_pending = [it for it in live if it["id"].startswith("sq_")]
    assert len(seed_pending) == PENDING_SEEDS
    assert len({it["id"] for it in seed_pending}) == PENDING_SEEDS

    con = connect(dbfile)
    try:
        (total, decided, seed_rows) = con.execute(
            "SELECT COUNT(*), "
            "SUM(CASE WHEN status <> 'pending' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN queue_id LIKE 'sq_%' THEN 1 ELSE 0 END) "
            "FROM queue_items"
        ).fetchone()
    finally:
        con.close()
    assert total == 71            # 47 seed queue + 19 seed backlog + 5 runtime
    assert decided == DECIDED_SEEDS + 5
    assert seed_rows == 66
