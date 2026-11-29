"""Data layer for the Fergie town portal.

Seed JSON under ``data/seed/`` is loaded READ-ONLY at startup (checksum-
managed; nothing here ever writes to ``data/``). All runtime-writable state
lives in a SQLite database under ``runtime/db/portal.sqlite3``.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED_DIR = os.path.join(BASE_DIR, "data", "seed")
RUNTIME_DB_DIR = os.path.join(BASE_DIR, "runtime", "db")
# FERGIE_RUNTIME_DB (env) overrides the SQLite location (tests use this).
DB_PATH = os.environ.get("FERGIE_RUNTIME_DB") or os.path.join(
    RUNTIME_DB_DIR, "portal.sqlite3"
)

TIMEZONE = "America/Toronto"
TZ = ZoneInfo(TIMEZONE)
WEEKDAY_KEBAB = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _load_json(filename: str) -> Any:
    with open(os.path.join(SEED_DIR, filename), "r", encoding="utf-8") as fh:
        return json.load(fh)




# The seed's "today" (town.json seed_anchor_date) — the demo timeline anchor.
# Used for anything about "upcoming" so seeded events/notices look current.
# Real wall-clock now (America/Toronto) is used for open-now + timestamps.
SEED_TODAY = date(2026, 11, 20)


def seed_anchor_today() -> date:
    try:
        with open(os.path.join(SEED_DIR, "town.json"), "r", encoding="utf-8") as fh:
            raw = json.load(fh).get("seed_anchor_date")
        if raw:
            return date.fromisoformat(str(raw))
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return SEED_TODAY


def now_tz() -> datetime:
    return datetime.now(TZ)


def today_local() -> date:
    """Today in Fergie (America/Toronto). Events count from here, so a past
    event never shows as upcoming."""
    return now_tz().date()


def now_iso() -> str:
    """ISO local time in the town timezone, e.g. 2026-11-27T21:44:03."""
    return now_tz().replace(microsecond=0).isoformat()


def today_iso() -> str:
    return now_tz().strftime("%Y-%m-%d")


def parse_business_time(value: str) -> time:
    """Parse an "HH:MM" string into a time object."""
    return datetime.strptime(value, "%H:%M").time()


def parse_seed_ts(value: str) -> datetime:
    """Parse a seed timestamp; handles '2026-11-19T07:42' (naive local) and
    offset-carrying event times like '2026-11-28T17:00-05:00'."""
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        pass
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except (TypeError, ValueError):
            continue
    raise ValueError(f"unparseable seed timestamp: {value!r}")


def _set_nested(container: dict, dotted: str, value: Any) -> bool:
    """Set ``dotted`` ("hours.mon", "owner_content.text") on a nested dict.

    Only writes through existing dicts onto an existing key — the overlay
    never invents structure the seed didn't have.
    """
    parts = dotted.split(".")
    obj = container
    for p in parts[:-1]:
        if isinstance(obj, dict) and isinstance(obj.get(p), dict):
            obj = obj[p]
        else:
            return False
    if isinstance(obj, dict) and parts[-1] in obj:
        obj[parts[-1]] = value
        return True
    return False


def _apply_overlay(business: dict, overlay: dict) -> dict:
    """Apply runtime overlay rows onto a copy of the seed business record.

    Returns the merged business plus ``_overlay_fields`` (dotted field ->
    {value, source, as_of, updated_at, updated_by}) for fields the overlay
    actually changed. Rows whose base path is absent from the seed surface
    under ``_runtime_fields``.
    """
    out = deepcopy(business)
    applied: dict = {}
    runtime_only: dict = {}
    for field, row in overlay.items():
        value = row["value"]
        if isinstance(value, str) and value[:1] in ('"', "[", "{"):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                pass
        if field.startswith("owner_content.") and not isinstance(out.get("owner_content"), dict):
            # Most seed businesses have no owner's note yet; a newly verified
            # owner still gets to write one.
            out["owner_content"] = {"text": None, "edited": None, "edited_by": None}
        if _set_nested(out, field, value):
            applied[field] = row
            if field == "owner_content.text":
                out["owner_content"]["edited"] = (row.get("as_of") or row.get("updated_at") or "")[:10] or None
                out["owner_content"]["edited_by"] = row.get("updated_by")
        else:
            runtime_only[field] = row
    out["_overlay_fields"] = applied
    out["_runtime_fields"] = runtime_only
    return out



def _queue_payload(raw: str | None) -> dict | None:
    payload = json.loads(raw) if raw else None
    if payload and "proposed" in payload and "fields" not in payload:
        payload["fields"] = payload["proposed"]  # seed edits call it "proposed"
    return payload


class Town:
    """The town of Fergie: read-only seed data + runtime SQLite overlays."""

    def __init__(self) -> None:
        self.businesses: dict[str, dict] = {
            r["id"]: deepcopy(r) for r in _load_json("businesses.json")
        }
        self.categories: list[dict] = _load_json("categories.json")
        self.events: dict[str, dict] = {
            r["id"]: deepcopy(r) for r in _load_json("events.json")
        }
        self.notices: list[dict] = _load_json("notices.json")
        self.seed_posts: list[dict] = _load_json("board_posts.json")
        self.seed_replies: list[dict] = _load_json("replies.json")
        self.users: dict[str, dict] = {r["id"]: r for r in _load_json("users.json")}
        self.business_roles: list[dict] = _load_json("business_roles.json")
        self.business_updates: list[dict] = _load_json("business_updates.json")
        self.shoutouts: list[dict] = _load_json("shoutouts.json")
        self.review_queue_seed: list[dict] = _load_json("review_queue.json")
        news_raw = _load_json("news.json")
        self.news_outlets: dict[str, dict] = {
            o["id"]: o for o in news_raw.get("outlets") or []
        }
        self.news_stories: list[dict] = list(news_raw.get("stories") or [])
        self.groups: list[dict] = _load_json("groups.json")
        self.overlay_cache: dict[str, dict] = {}

        with open(os.path.join(SEED_DIR, "town.json"), "r", encoding="utf-8") as fh:
            self.town = json.load(fh)

        os.makedirs(RUNTIME_DB_DIR, exist_ok=True)
        self._lock = threading.RLock()
        self._dbh = sqlite3.connect(DB_PATH, check_same_thread=False)
        self._dbh.row_factory = sqlite3.Row
        self._dbh.execute("PRAGMA journal_mode=WAL")
        self._init_schema()
        self._seed_review_queue()
        # Listings an admin removed stay out of every list, search and page.
        # The originals are kept so an admin can restore them.
        self.removed_businesses: dict[str, dict] = {}
        for bid, status in self.statuses("business").items():
            if status == "removed" and bid in self.businesses:
                self.removed_businesses[bid] = self.businesses.pop(bid)

    # -- helpers -----------------------------------------------------------

    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._dbh.execute(sql, params)

    def _commit(self) -> None:
        with self._lock:
            self._dbh.commit()

    def _seed_review_queue(self) -> None:
        """Idempotently copy the seed review backlog into queue_items.

        Every seed item gets a deterministic queue_id ("sq_<seed id>") so
        INSERT OR IGNORE keeps this read-only seed from ever duplicating
        rows. Decided seeds keep their decided status, so only the pending
        ones surface in /queue.
        """
        for item in self.review_queue_seed:
            payload = {
                k: v for k, v in item.items()
                if k not in ("id", "submitted", "reviewed_by", "business_id",
                             "status", "submitted_by", "details")
            }
            self._execute(
                "INSERT OR IGNORE INTO queue_items "
                "(queue_id, kind, target_id, business_id, submitted_by, note, "
                "payload_json, status, created_at, reviewed_by) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    f"sq_{item['id']}",
                    item["kind"],
                    item.get("reply_id"),
                    item.get("business_id"),
                    item.get("submitted_by"),
                    item.get("details") or "",
                    json.dumps(payload) if payload else None,
                    item["status"],
                    item.get("submitted") or None,
                    item.get("reviewed_by"),
                ),
            )
        # Seed content still waiting on a moderator gets a queue item too, so
        # nothing pending is out of an admin's reach.
        backlog = []
        covered = {i.get("reply_id") for i in self.review_queue_seed if i.get("reply_id")}
        for p in self.seed_posts:
            if p.get("status") == "pending":
                backlog.append(("post", p["id"], None, p.get("author_user_id"), p.get("title"), p.get("created")))
        for r in self.seed_replies:
            if r.get("status") == "hidden_pending_review" and r.get("id") not in covered:
                backlog.append(("reply", r["id"], None, r.get("author_user_id"), "Reply held for review", r.get("created")))
        for c in self.shoutouts:
            if c.get("status") == "pending":
                backlog.append(("comment", c["id"], c.get("business_id"), c.get("author_user_id"), c.get("text"), c.get("created")))
        for e in self.events.values():
            if e.get("moderation_status") == "pending":
                venue = e.get("venue") or {}
                bid = venue.get("id") if venue.get("kind") == "business" else None
                backlog.append(("event", e["id"], bid, None, e.get("title"), None))
        for kind, target, bid, by, note, created in backlog:
            self._execute(
                "INSERT OR IGNORE INTO queue_items "
                "(queue_id, kind, target_id, business_id, submitted_by, note, status, created_at) "
                "VALUES (?,?,?,?,?,?,'pending',?)",
                (f"sq_{target}", kind, target, bid, by, (note or "")[:200], created or "2026-11-20T09:00"),
            )
        self._commit()

    # -- moderation decisions ------------------------------------------------
    # Seed posts, replies, comments, events and listings are read-only JSON.
    # An admin's decision about any of them is stored here and applied on
    # every read, so seed and site-made content moderate the same way.

    def set_status(self, kind: str, item_id: str, status: str, reviewed_by: str | None = None) -> None:
        self._execute(
            "INSERT INTO status_overrides (kind, item_id, status, reviewed_by, reviewed_at) "
            "VALUES (?,?,?,?,?) ON CONFLICT (kind, item_id) DO UPDATE SET "
            "status = excluded.status, reviewed_by = excluded.reviewed_by, reviewed_at = excluded.reviewed_at",
            (kind, item_id, status, reviewed_by, now_iso()),
        )
        self._commit()

    def clear_status(self, kind: str, item_id: str) -> None:
        self._execute("DELETE FROM status_overrides WHERE kind = ? AND item_id = ?", (kind, item_id))
        self._commit()

    def statuses(self, kind: str) -> dict[str, str]:
        with self._lock:
            rows = self._dbh.execute(
                "SELECT item_id, status FROM status_overrides WHERE kind = ?", (kind,)
            ).fetchall()
        return {r["item_id"]: r["status"] for r in rows}

    def _init_schema(self) -> None:
        schema = {
            "users_signup": """
                CREATE TABLE IF NOT EXISTS users_signup (
                    user_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    email TEXT NOT NULL DEFAULT '',
                    neighbourhood TEXT,
                    roles TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """,
            "board_posts": """
                CREATE TABLE IF NOT EXISTS board_posts (
                    post_id TEXT PRIMARY KEY,
                    author_user_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    neighbourhood TEXT,
                    links TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    reviewed_by TEXT,
                    rejection_reason TEXT,
                    source TEXT NOT NULL DEFAULT 'resident'
                )
            """,
            "replies": """
                CREATE TABLE IF NOT EXISTS replies (
                    reply_id TEXT PRIMARY KEY,
                    post_id TEXT NOT NULL,
                    parent_reply_id TEXT,
                    depth INTEGER NOT NULL DEFAULT 1,
                    author_user_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    reviewed_by TEXT,
                    removal_reason TEXT
                )
            """,
            "business_comments": """
                CREATE TABLE IF NOT EXISTS business_comments (
                    comment_id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL,
                    author_user_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    reviewed_by TEXT
                )
            """,
            "business_updates_rt": """
                CREATE TABLE IF NOT EXISTS business_updates_rt (
                    update_id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL,
                    author_user_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """,
            "business_deals_rt": """
                CREATE TABLE IF NOT EXISTS business_deals_rt (
                    deal_id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL,
                    author_user_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    starts TEXT,
                    ends TEXT,
                    url TEXT,
                    created_at TEXT NOT NULL
                )
            """,
            "business_comment_replies": """
                CREATE TABLE IF NOT EXISTS business_comment_replies (
                    reply_id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL,
                    comment_key TEXT NOT NULL,
                    author_user_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """,
            "claims": """
                CREATE TABLE IF NOT EXISTS claims (
                    claim_id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    reviewed_by TEXT
                )
            """,
            "suggested_edits": """
                CREATE TABLE IF NOT EXISTS suggested_edits (
                    edit_id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL,
                    submitted_by TEXT NOT NULL,
                    fields_json TEXT NOT NULL,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    reviewed_by TEXT
                )
            """,
            "queue_items": """
                CREATE TABLE IF NOT EXISTS queue_items (
                    queue_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    target_id TEXT,
                    business_id TEXT,
                    submitted_by TEXT,
                    note TEXT,
                    payload_json TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    reviewed_by TEXT,
                    reviewed_at TEXT
                )
            """,
            "verified_owners": """
                CREATE TABLE IF NOT EXISTS verified_owners (
                    business_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    verified_at TEXT NOT NULL,
                    PRIMARY KEY (business_id, user_id)
                )
            """,
            "overlay": """
                CREATE TABLE IF NOT EXISTS overlay (
                    business_id TEXT NOT NULL,
                    field TEXT NOT NULL,
                    value TEXT NOT NULL,
                    provenance_source TEXT NOT NULL,
                    provenance_as_of TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT NOT NULL,
                    PRIMARY KEY (business_id, field)
                )
            """,
            "consent_log": """
                CREATE TABLE IF NOT EXISTS consent_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    visitor_id TEXT,
                    accepted INTEGER NOT NULL,
                    decision TEXT NOT NULL
                )
            """,
            "activity_log": """
                CREATE TABLE IF NOT EXISTS activity_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    visitor_id TEXT,
                    user_id TEXT,
                    business_id TEXT,
                    action TEXT,
                    path TEXT,
                    referrer TEXT
                )
            """,
            "search_log": """
                CREATE TABLE IF NOT EXISTS search_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    query TEXT NOT NULL,
                    visitor_id TEXT,
                    user_id TEXT,
                    results_count INTEGER
                )
            """,
            # Fergie Plus requests and subscriptions, one row per request.
            # status: pending, active, rejected, withdrawn or cancelled.
            "plus_subscriptions": """
                CREATE TABLE IF NOT EXISTS plus_subscriptions (
                    sub_id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    contact_name TEXT NOT NULL,
                    contact_phone TEXT NOT NULL,
                    requested_by TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    decided_by TEXT,
                    decided_at TEXT,
                    started_on TEXT,
                    ended_on TEXT
                )
            """,
            # An admin's decision about a seed item (read-only JSON) or a site
            # item: posts, replies, comments, events, listings, owners.
            "status_overrides": """
                CREATE TABLE IF NOT EXISTS status_overrides (
                    kind TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reviewed_by TEXT,
                    reviewed_at TEXT NOT NULL,
                    PRIMARY KEY (kind, item_id)
                )
            """,
            # One row per person per reported reply; the queue item carries
            # the running count and reasons for the admin.
            "reports": """
                CREATE TABLE IF NOT EXISTS reports (
                    report_id TEXT PRIMARY KEY,
                    target_kind TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    post_id TEXT,
                    reporter_user_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (target_kind, target_id, reporter_user_id)
                )
            """,
        }
        for ddl in schema.values():
            self._execute(ddl)
        cols = {r[1] for r in self._execute("PRAGMA table_info(activity_log)").fetchall()}
        if "referrer" not in cols:
            self._execute("ALTER TABLE activity_log ADD COLUMN referrer TEXT")
        signup_cols = {r[1] for r in self._execute("PRAGMA table_info(users_signup)").fetchall()}
        if "username" not in signup_cols:
            self._execute("ALTER TABLE users_signup ADD COLUMN username TEXT")
        if "password_hash" not in signup_cols:
            self._execute("ALTER TABLE users_signup ADD COLUMN password_hash TEXT")
        self._execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_signup_username "
            "ON users_signup (username)"
        )
        self._commit()


    # -- identity ----------------------------------------------------------

    def next_id(self, prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex[:10]}"

    def lookup_user(self, user_id: str | None):
        """Resolve a user id: seed users first, then runtime signups."""
        if not user_id or not isinstance(user_id, str):
            return None
        user_id = user_id.strip()
        if not user_id:
            return None
        user = self.users.get(user_id)
        if user is not None:
            return user
        with self._lock:
            row = self._dbh.execute(
                "SELECT * FROM users_signup WHERE user_id = ?", (user_id,)
            ).fetchone()
        if row:
            return {
                "id": row["user_id"],
                "display_name": row["display_name"],
                "roles": json.loads(row["roles"]),
                "email": row["email"],
                "profile": {"neighbourhood": row["neighbourhood"]},
                "is_runtime": True,
                "account_status": "active",
            }
        return None

    def signup_user(
        self,
        user_id: str,
        display_name: str,
        email: str = "",
        neighbourhood: str | None = None,
        roles: list | None = None,
        created_at: str | None = None,
        username: str | None = None,
        password_hash: str | None = None,
    ) -> dict:
        roles = roles or ["resident"]
        username = username.strip().lower() if username else None
        self._execute(
            "INSERT OR IGNORE INTO users_signup "
            "(user_id, display_name, email, neighbourhood, roles, created_at, "
            "username, password_hash) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                user_id,
                display_name,
                email,
                neighbourhood,
                json.dumps(roles),
                created_at or now_iso(),
                username,
                password_hash,
            ),
        )
        self._commit()
        return self.lookup_user(user_id)

    def find_signup_by_username(self, username: str | None):
        """Signup row (including password_hash) for a username, or None.

        Only the sign-in path should call this; lookup_user never exposes
        the hash.
        """
        if not username or not isinstance(username, str):
            return None
        with self._lock:
            row = self._dbh.execute(
                "SELECT * FROM users_signup WHERE username = ?",
                (username.strip().lower(),),
            ).fetchone()
        return dict(row) if row else None

    # -- board ---------------------------------------------------------------

    def _runtime_posts(self) -> list[dict]:
        with self._lock:
            rows = self._dbh.execute(
                "SELECT * FROM board_posts ORDER BY created_at DESC"
            ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "id": r["post_id"],
                    "author_user_id": r["author_user_id"],
                    "posting_as": None,
                    "kind": r["kind"],
                    "title": r["title"],
                    "body": r["body"],
                    "neighbourhood": r["neighbourhood"],
                    "links": json.loads(r["links"] or "[]"),
                    "created": r["created_at"],
                    "status": r["status"],
                    "hold_reason": None,
                    "reviewed_by": r["reviewed_by"],
                    "rejection_reason": r["rejection_reason"],
                    "reply_count": 0,
                    "reaction_counts": {},
                    "is_runtime": True,
                }
            )
        return out

    def all_board_posts(self) -> list[dict]:
        """All posts (seed + runtime, runtime overriding same id), newest first."""
        merged = {p["id"]: p for p in self.seed_posts}
        for p in self._runtime_posts():
            merged[p["id"]] = p
        for pid, status in self.statuses("post").items():
            if pid in merged:
                merged[pid] = {**merged[pid], "status": status}
        posts = list(merged.values())
        posts.sort(key=lambda p: p.get("created") or "", reverse=True)
        return posts

    def approved_posts(self) -> list[dict]:
        return [p for p in self.all_board_posts() if p.get("status") == "approved"]

    def posts_by_author(self, author_user_id: str) -> list[dict]:
        return [
            p for p in self.all_board_posts()
            if p.get("author_user_id") == author_user_id
        ]

    def get_post(self, post_id: str) -> "dict | None":
        for p in self.all_board_posts():
            if p["id"] == post_id:
                return p
        return None

    def create_board_post(
        self,
        author_user_id: str,
        kind: str,
        title: str,
        body: str,
        neighbourhood: str | None = None,
        links: list | None = None,
        status: str = "pending",
        post_id: str | None = None,
        created_at: str | None = None,
    ) -> str:
        post_id = post_id or self.next_id("post")
        now = created_at or now_iso()
        self._execute(
            "INSERT INTO board_posts (post_id, author_user_id, kind, title, body, "
            "neighbourhood, links, created_at, status, source) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                post_id,
                author_user_id,
                kind,
                title,
                body,
                neighbourhood,
                json.dumps(links or []),
                now,
                status,
                "resident",
            ),
        )
        self._commit()
        return post_id

    def set_post_status(self, post_id: str, status: str, reviewed_by: str | None = None) -> bool:
        cur = self._execute(
            "UPDATE board_posts SET status = ?, reviewed_by = ? WHERE post_id = ?",
            (status, reviewed_by, post_id),
        )
        self.set_status("post", post_id, status, reviewed_by)  # covers seed posts too
        return cur.rowcount > 0 or any(p["id"] == post_id for p in self.seed_posts)

    def set_reply_status(self, reply_id: str, status: str, reviewed_by: str | None = None) -> None:
        self._execute(
            "UPDATE replies SET status = ?, reviewed_by = ? WHERE reply_id = ?",
            (status, reviewed_by, reply_id),
        )
        self.set_status("reply", reply_id, status, reviewed_by)

    def find_reply(self, reply_id: str) -> "dict | None":
        """{"id", "post_id"} for a seed or site reply, whatever its status."""
        for r in self.seed_replies:
            if r.get("id") == reply_id:
                return {"id": reply_id, "post_id": r.get("post_id")}
        with self._lock:
            row = self._dbh.execute(
                "SELECT post_id FROM replies WHERE reply_id = ?", (reply_id,)
            ).fetchone()
        return {"id": reply_id, "post_id": row["post_id"]} if row else None

    # -- reports on replies ----------------------------------------------------

    def reply_detail(self, reply_id: str) -> "dict | None":
        """A seed or site reply with its current status, whatever that is."""
        decided = self.statuses("reply")
        for r in self.seed_replies:
            if r.get("id") == reply_id:
                return {
                    "id": reply_id,
                    "post_id": r.get("post_id"),
                    "author_user_id": r.get("author_user_id"),
                    "text": r.get("text"),
                    "status": decided.get(reply_id) or r.get("status"),
                    "seed": True,
                }
        with self._lock:
            row = self._dbh.execute(
                "SELECT * FROM replies WHERE reply_id = ?", (reply_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "id": reply_id,
            "post_id": row["post_id"],
            "author_user_id": row["author_user_id"],
            "text": row["text"],
            "status": row["status"],
            "seed": False,
        }

    def reported_reply_ids(self, user_id: str | None, post_id: str) -> set[str]:
        """Replies on this post that this person has already reported."""
        if not user_id:
            return set()
        with self._lock:
            rows = self._dbh.execute(
                "SELECT target_id FROM reports WHERE target_kind = 'reply' "
                "AND reporter_user_id = ? AND post_id = ?",
                (user_id, post_id),
            ).fetchall()
        return {r["target_id"] for r in rows}

    def pending_queue_item(self, kind: str, target_id: str) -> "dict | None":
        with self._lock:
            row = self._dbh.execute(
                "SELECT * FROM queue_items WHERE kind = ? AND target_id = ? "
                "AND status = 'pending' ORDER BY created_at ASC LIMIT 1",
                (kind, target_id),
            ).fetchone()
        return self._queue_rows_to_dicts([row])[0] if row else None

    def report_reply(
        self,
        reply: dict,
        reporter_user_id: str,
        reason: str,
        hide_after: int,
        hide_now: "set[str]",
    ) -> dict:
        """Record one person's report of a reply.

        One report per person per reply. Reports gather on a single pending
        "reported_reply" queue item (the seed's own items included), and the
        reply is hidden until an admin decides once ``hide_after`` different
        people report it, or at once for a reason in ``hide_now``.
        Returns {"duplicate", "count", "hidden"}.
        """
        with self._lock:
            cur = self._execute(
                "INSERT OR IGNORE INTO reports (report_id, target_kind, target_id, "
                "post_id, reporter_user_id, reason, created_at) VALUES (?,?,?,?,?,?,?)",
                (self.next_id("rpt"), "reply", reply["id"], reply.get("post_id"),
                 reporter_user_id, reason, now_iso()),
            )
            if cur.rowcount == 0:
                return {"duplicate": True, "count": None, "hidden": False}
            item = self.pending_queue_item("reported_reply", reply["id"])
            payload = dict((item or {}).get("payload") or {}) or {
                "post_id": reply.get("post_id"),
                "reply_id": reply["id"],
                "snapshot": reply.get("text"),
            }
            reasons = dict(payload.get("reasons") or {})
            reasons[reason] = int(reasons.get(reason) or 0) + 1
            payload["reasons"] = reasons
            payload["report_count"] = int(payload.get("report_count") or 0) + 1
            hide = reply.get("status") in ("approved", "visible") and (
                reason in hide_now or payload["report_count"] >= hide_after
            )
            if hide:
                payload["hidden"] = True
            if item:
                self._execute(
                    "UPDATE queue_items SET payload_json = ? WHERE queue_id = ?",
                    (json.dumps(payload), item["id"]),
                )
                self._commit()
            else:
                self.add_queue_item(
                    kind="reported_reply",
                    target_id=reply["id"],
                    submitted_by=reporter_user_id,
                    note="Reply reported by a resident",
                    payload=payload,
                )
            if hide:
                self.set_reply_status(reply["id"], "hidden_pending_review")
            return {"duplicate": False, "count": payload["report_count"], "hidden": hide}

    def create_reply(
        self,
        post_id: str,
        author_user_id: str,
        text: str,
        parent_reply_id: str | None = None,
        depth: int = 1,
        status: str = "pending",
        created_at: str | None = None,
    ) -> str:
        reply_id = self.next_id("rep")
        now = created_at or now_iso()
        self._execute(
            "INSERT INTO replies (reply_id, post_id, parent_reply_id, depth, author_user_id, "
            "text, created_at, status) VALUES (?,?,?,?,?,?,?,?)",
            (reply_id, post_id, parent_reply_id, depth, author_user_id, text, now, status),
        )
        self._commit()
        return reply_id

    def replies_for(self, post_id: str, include_pending: bool = False) -> list[dict]:
        """Approved replies for a post (seed + runtime), oldest first."""
        out: list[dict] = []
        decided = self.statuses("reply")
        for r in self.seed_replies:
            if r.get("post_id") != post_id:
                continue
            status = decided.get(r.get("id")) or r.get("status")
            if not include_pending and status not in ("approved", "visible"):
                continue
            out.append(
                {
                    "id": r.get("id"),
                    "post_id": r.get("post_id"),
                    "parent_reply_id": r.get("parent_reply_id"),
                    "depth": r.get("depth") or 1,
                    "author_user_id": r.get("author_user_id"),
                    "text": r.get("text"),
                    "created": r.get("created"),
                    "status": status,
                }
            )
        sql = "SELECT * FROM replies WHERE post_id = ?"
        if not include_pending:
            sql += " AND status = 'approved'"
        sql += " ORDER BY created_at ASC"
        with self._lock:
            rows = self._dbh.execute(sql, (post_id,)).fetchall()
        for r in rows:
            out.append(
                {
                    "id": r["reply_id"],
                    "post_id": r["post_id"],
                    "parent_reply_id": r["parent_reply_id"],
                    "depth": r["depth"],
                    "author_user_id": r["author_user_id"],
                    "text": r["text"],
                    "created": r["created_at"],
                    "status": r["status"],
                }
            )
        out.sort(key=lambda x: (x.get("created") or ""))
        return out

    # -- claims / suggested edits ---------------------------------------------

    def create_claim(
        self,
        business_id: str,
        user_id: str,
        note: str = "",
        status: str = "pending",
        created_at: str | None = None,
    ) -> str:
        claim_id = self.next_id("claim")
        now = created_at or now_iso()
        self._execute(
            "INSERT INTO claims (claim_id, business_id, user_id, note, created_at, status) "
            "VALUES (?,?,?,?,?,?)",
            (claim_id, business_id, user_id, note, now, status),
        )
        self._commit()
        return claim_id

    def claims_for_business(self, business_id: str) -> list[dict]:
        with self._lock:
            rows = self._dbh.execute(
                "SELECT * FROM claims WHERE business_id = ? ORDER BY created_at DESC",
                (business_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def claims_by_user(self, user_id: str) -> list[dict]:
        with self._lock:
            rows = self._dbh.execute(
                "SELECT * FROM claims WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_claim_status(self, claim_id: str, status: str, reviewed_by: str = "") -> None:
        self._execute(
            "UPDATE claims SET status = ?, reviewed_by = ? WHERE claim_id = ?",
            (status, reviewed_by, claim_id),
        )
        self._commit()

    def create_suggested_edit(
        self,
        business_id: str,
        submitted_by: str,
        fields: dict,
        note: str = "",
        status: str = "pending",
        created_at: str | None = None,
    ) -> str:
        edit_id = self.next_id("edit")
        now = created_at or now_iso()
        self._execute(
            "INSERT INTO suggested_edits (edit_id, business_id, submitted_by, fields_json, "
            "note, created_at, status) VALUES (?,?,?,?,?,?,?)",
            (edit_id, business_id, submitted_by, json.dumps(fields), note, now, status),
        )
        self._commit()
        return edit_id

    def edit_suggestions_for(self, business_id: str) -> list[dict]:
        with self._lock:
            rows = self._dbh.execute(
                "SELECT * FROM suggested_edits WHERE business_id = ? ORDER BY created_at DESC",
                (business_id,),
            ).fetchall()
        return [
            {
                "id": r["edit_id"],
                "business_id": r["business_id"],
                "submitted_by": r["submitted_by"],
                "fields": json.loads(r["fields_json"]),
                "note": r["note"],
                "created_at": r["created_at"],
                "status": r["status"],
            }
            for r in rows
        ]

    # -- review queue --------------------------------------------------------

    def add_queue_item(
        self,
        kind: str,
        target_id: str | None = None,
        business_id: str | None = None,
        submitted_by: str | None = None,
        note: str = "",
        payload: dict | None = None,
        status: str = "pending",
        created_at: str | None = None,
    ) -> str:
        queue_id = self.next_id("q")
        now = created_at or now_iso()
        self._execute(
            "INSERT INTO queue_items (queue_id, kind, target_id, business_id, submitted_by, "
            "note, payload_json, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                queue_id,
                kind,
                target_id,
                business_id,
                submitted_by,
                note,
                json.dumps(payload) if payload else None,
                status,
                now,
            ),
        )
        self._commit()
        return queue_id

    def _queue_rows_to_dicts(self, rows) -> list[dict]:
        return [
            {
                "id": r["queue_id"],
                "kind": r["kind"],
                "target_id": r["target_id"],
                "business_id": r["business_id"],
                "submitted_by": r["submitted_by"],
                "note": r["note"],
                "payload": _queue_payload(r["payload_json"]),
                "status": r["status"],
                "created_at": r["created_at"],
                "reviewed_by": r["reviewed_by"],
                "reviewed_at": r["reviewed_at"],
            }
            for r in rows
        ]

    def pending_queue_items(self) -> list[dict]:
        with self._lock:
            rows = self._dbh.execute(
                "SELECT * FROM queue_items WHERE status = 'pending' ORDER BY created_at ASC"
            ).fetchall()
        return self._queue_rows_to_dicts(rows)

    def get_queue_item(self, queue_id: str) -> "dict | None":
        with self._lock:
            row = self._dbh.execute(
                "SELECT * FROM queue_items WHERE queue_id = ?", (queue_id,)
            ).fetchone()
        if not row:
            return None
        return self._queue_rows_to_dicts([row])[0]

    def resolve_queue_item(
        self, queue_id: str, decision: str, reviewed_by: str
    ) -> "dict | None":
        """Mark a queue item approved/rejected; returns the item, or None."""
        item = self.get_queue_item(queue_id)
        if not item:
            return None
        self._execute(
            "UPDATE queue_items SET status = ?, reviewed_by = ?, reviewed_at = ? "
            "WHERE queue_id = ? AND status = 'pending'",
            (decision, reviewed_by, now_iso(), queue_id),
        )
        self._commit()
        return item

    # -- verified owners ------------------------------------------------------

    def runtime_verified_users(self, business_id: str) -> list[str]:
        with self._lock:
            rows = self._dbh.execute(
                "SELECT user_id FROM verified_owners WHERE business_id = ?",
                (business_id,),
            ).fetchall()
        return [r["user_id"] for r in rows]

    def set_verified_owner(self, business_id: str, user_id: str) -> None:
        self._execute(
            "INSERT OR IGNORE INTO verified_owners (business_id, user_id, verified_at) "
            "VALUES (?,?,?)",
            (business_id, user_id, now_iso()),
        )
        self._commit()
        self.clear_status("owner", f"{business_id}:{user_id}")  # a new verification undoes a revoke

    def revoke_owners(self, business_id: str, revoked_by: str) -> list[str]:
        """Admin clears every owner's verification for one business."""
        ids = self.verified_owner_ids(business_id)
        for uid in ids:
            self.set_status("owner", f"{business_id}:{uid}", "revoked", revoked_by)
        self._execute("DELETE FROM verified_owners WHERE business_id = ?", (business_id,))
        self._commit()
        self.write_overlay(business_id, "claim.status", "unclaimed", source="Fergie admin",
                           as_of=today_iso(), updated_by=revoked_by)
        self.overlay_cache.pop(business_id, None)
        return ids

    def verified_owner_ids(self, business_id: str) -> list[str]:
        """User ids that are verified owners of this business.

        Seed sources: business.claim (status=verified + owner_user_id) and
        business_roles owner rows on that business (seed owners are verified
        when the seed claim status is verified). Runtime claim approvals add
        more via set_verified_owner().
        """
        ids: list[str] = list(self.runtime_verified_users(business_id))
        base = self.businesses.get(business_id) or {}
        claim = base.get("claim") or {}
        if claim.get("status") == "verified" and claim.get("owner_user_id"):
            ids.append(claim["owner_user_id"])
        for r in self.business_roles:
            if r.get("business_id") == business_id and r.get("role") == "owner":
                if claim.get("status") == "verified":
                    ids.append(r["user_id"])
        revoked = {k for k, v in self.statuses("owner").items() if v == "revoked"}
        return sorted({i for i in ids if i and f"{business_id}:{i}" not in revoked})

    def is_verified_owner(self, user_id: str | None, business_id: str) -> bool:
        if not user_id:
            return False
        return user_id in self.verified_owner_ids(business_id)

    # -- business overlay -----------------------------------------------------

    def write_overlay(
        self,
        business_id: str,
        field: str,
        value: str,
        source: str,
        as_of: str,
        updated_by: str,
    ) -> None:
        self._execute(
            """
            INSERT INTO overlay (business_id, field, value, provenance_source,
                                 provenance_as_of, updated_at, updated_by)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT (business_id, field) DO UPDATE SET
                value = excluded.value,
                provenance_source = excluded.provenance_source,
                provenance_as_of = excluded.provenance_as_of,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (business_id, field, value, source, as_of, now_iso(), updated_by),
        )
        self._commit()

    def overlay_for(self, business_id: str) -> dict:
        # Read-through every call: with multiple Town instances sharing one
        # SQLite file (tests, admin scripts), a per-instance cache would serve
        # pre-edit overlays after another instance writes. SQLite is cheap
        # enough at Fergie's scale that caching bought nothing but staleness.
        with self._lock:
            rows = self._dbh.execute(
                "SELECT * FROM overlay WHERE business_id = ?", (business_id,)
            ).fetchall()
        return {
            r["field"]: {
                "value": r["value"],
                "source": r["provenance_source"],
                "as_of": r["provenance_as_of"],
                "updated_at": r["updated_at"],
                "updated_by": r["updated_by"],
            }
            for r in rows
        }

    def apply_verified_owner_edit(
        self, business_id: str, updated_by: str, fields: dict, source: str | None = None
    ) -> list[dict]:
        """Verified-owner live edit: write overlay rows, return provenance.

        Caller (app.py) has already verified the owner relationship and that
        the field names are allowed. Overlay rows carry "verified owner"
        provenance (source + as_of).
        """
        written: list[dict] = []
        as_of = today_iso()
        source = source or f"verified owner · {updated_by}"
        for field, value in (fields or {}).items():
            value_text = value if isinstance(value, str) else json.dumps(value)
            self.write_overlay(
                business_id=business_id,
                field=field,
                value=value_text,
                source=source,
                as_of=as_of,
                updated_by=updated_by,
            )
            written.append({"field": field, "source": source, "as_of": as_of})
        self.overlay_cache.pop(business_id, None)
        return written

    def get_business(self, business_id: str) -> "dict | None":
        base = self.businesses.get(business_id)
        if not base:
            return None
        ov = self.overlay_for(business_id)
        out = deepcopy(base) if not ov else _apply_overlay(base, ov)
        # Provenance travels with the business record (seed sources, with
        # runtime overlay rows taking precedence).
        out["provenance"] = fact_provenance_rows(out)
        return out

    def search_businesses(self, q: str = "", cat: str = "") -> list[dict]:
        """Directory filter by free text + category id, overlay-applied."""
        q = (q or "").lower().strip()
        cat = (cat or "").lower().strip()
        if not q and not cat:
            return []
        out = []
        for b in self.businesses.values():
            if cat and (b.get("category") or "").lower() != cat:
                continue
            if q:
                hay = " ".join(
                    [
                        b.get("name") or "",
                        b.get("description") or "",
                        b.get("subcategory") or "",
                        (b.get("address") or {}).get("street") or "",
                        " ".join(b.get("tags") or []),
                        " ".join(b.get("cuisine") or []),
                    ]
                ).lower()
                if q not in hay:
                    continue
            out.append(self.get_business(b["id"]))
        out.sort(key=lambda b: (b.get("name") or "").lower())
        return out

    def categories_index(self) -> dict:
        return {c["id"]: c for c in self.categories}

    # -- logs ------------------------------------------------------------------

    def log_consent(self, accepted: bool, visitor_id: str | None = None, decision: str = "") -> None:
        self._execute(
            "INSERT INTO consent_log (ts, visitor_id, accepted, decision) VALUES (?,?,?,?)",
            (
                now_iso(),
                visitor_id,
                1 if accepted else 0,
                decision or ("accepted" if accepted else "declined"),
            ),
        )
        self._commit()

    def log_activity(
        self,
        event_type: str,
        visitor_id: str | None = None,
        user_id: str | None = None,
        business_id: str | None = None,
        action: str | None = None,
        path: str | None = None,
        referrer: str | None = None,
    ) -> None:
        self._execute(
            "INSERT INTO activity_log (ts, event_type, visitor_id, user_id, business_id, action, path, referrer) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (now_iso(), event_type, visitor_id, user_id, business_id, action, path, referrer),
        )
        self._commit()

    def log_search(
        self,
        query: str,
        visitor_id: str | None = None,
        user_id: str | None = None,
        results_count: int | None = None,
    ) -> None:
        self._execute(
            "INSERT INTO search_log (ts, query, visitor_id, user_id, results_count) VALUES (?,?,?,?,?)",
            (now_iso(), query, visitor_id, user_id, results_count),
        )
        self._commit()

    def consent_count(self) -> int:
        with self._lock:
            row = self._dbh.execute("SELECT COUNT(*) AS n FROM consent_log").fetchone()
        return row["n"]

    def activity_count(self) -> int:
        with self._lock:
            row = self._dbh.execute("SELECT COUNT(*) AS n FROM activity_log").fetchone()
        return row["n"]

    # -- events / notices ------------------------------------------------------

    def events_on_or_after(self, day: date) -> list[dict]:
        """Approved seed events on/after a date, soonest first."""
        out = []
        decided = self.statuses("event")
        for e in self.events.values():
            try:
                starts = parse_seed_ts(e["starts"])
            except (KeyError, ValueError):
                continue
            if self.event_status(e, decided) != "approved":
                continue
            if starts.date() >= day:
                out.append(e)
        out.sort(key=lambda e: e["starts"])
        return out

    def upcoming_events(self, days: int = 7) -> list[dict]:
        """Approved events from today to today + days."""
        today = today_local()
        horizon = today + timedelta(days=days)
        return [
            e for e in self.events_on_or_after(today)
            if parse_seed_ts(e["starts"]).date() <= horizon
        ]

    def event_status(self, e: dict, decided: dict | None = None) -> str:
        decided = self.statuses("event") if decided is None else decided
        return decided.get(e.get("id")) or e.get("moderation_status") or "approved"

    def set_event_status(self, event_id: str, status: str, reviewed_by: str | None = None) -> None:
        self.set_status("event", event_id, status, reviewed_by)

    def get_event(self, event_id: str, include_hidden: bool = False) -> "dict | None":
        """An approved event; pending, rejected and removed ones only for admins."""
        e = self.events.get(event_id)
        if not e:
            return None
        status = self.event_status(e)
        if status != "approved" and not include_hidden:
            return None
        return {**e, "moderation_status": status}

    def notice_status(self, n: dict, decided: dict | None = None) -> str:
        decided = self.statuses("notice") if decided is None else decided
        return decided.get(n.get("id")) or "approved"

    def set_notice_status(self, notice_id: str, status: str, reviewed_by: str | None = None) -> None:
        self.set_status("notice", notice_id, status, reviewed_by)

    def all_notices_sorted(self) -> list[dict]:
        decided = self.statuses("notice")
        live = [n for n in self.notices if self.notice_status(n, decided) == "approved"]
        return sorted(live, key=lambda x: x.get("issued") or "", reverse=True)

    def latest_notices(self, n: int = 3) -> list[dict]:
        return self.all_notices_sorted()[:n]

    def get_notice(self, notice_id: str, include_hidden: bool = False) -> "dict | None":
        for n in self.notices:
            if n.get("id") == notice_id:
                if self.notice_status(n) != "approved" and not include_hidden:
                    return None
                return n
        return None

    # -- search seam over the seed collections ---------------------------------
    # The seam: app/search.py exposes ``search(repositories, query)`` where
    # ``repositories`` is this Town object. These methods feed it; Agent C/D
    # can extend or replace app/search.py without touching this file.

    def search_events(self, q: str = "") -> list[dict]:
        q = (q or "").lower()
        if not q:
            return []
        decided = self.statuses("event")
        out = [
            e for e in self.events.values()
            if self.event_status(e, decided) == "approved"
            and q in ((e.get("title") or "") + " " + (e.get("description") or "")).lower()
        ]
        out.sort(key=lambda e: e["starts"])
        return out

    def search_notices(self, q: str = "") -> list[dict]:
        q = (q or "").lower()
        if not q:
            return []
        decided = self.statuses("notice")
        out = [
            n for n in self.notices
            if self.notice_status(n, decided) == "approved"
            and q in ((n.get("text") or "") + " " + (n.get("street") or "")).lower()
        ]
        out.sort(key=lambda n: n.get("issued") or "", reverse=True)
        return out

    def search_posts(self, q: str = "", approved_only: bool = True) -> list[dict]:
        q = (q or "").lower()
        if not q:
            return []
        source = self.seed_posts if approved_only else self.all_board_posts()
        out = []
        for p in source:
            hay = ((p.get("title") or "") + " " + (p.get("body") or "")).lower()
            if q in hay and (not approved_only or p.get("status") == "approved"):
                out.append(p)
        out.sort(key=lambda p: p.get("created") or "", reverse=True)
        return out

    # -- business extras ------------------------------------------------------

    def roles_for_user(self, user_id: str) -> list[dict]:
        return [dict(r) for r in self.business_roles if r.get("user_id") == user_id]

    def owned_business_ids(self, user_id: str) -> list[str]:
        ids: list[str] = []
        with self._lock:
            rows = self._dbh.execute(
                "SELECT business_id FROM verified_owners WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        for r in rows:
            if r["business_id"] not in ids:
                ids.append(r["business_id"])
        for r in self.business_roles:
            if r.get("user_id") == user_id and r.get("business_id") not in ids:
                ids.append(r["business_id"])
        return [b for b in ids if b in self.businesses and self.is_verified_owner(user_id, b)]

    # -- Fergie Plus (see app/plus.py) ---------------------------------------

    def plus_latest(self, business_id: str) -> "dict | None":
        with self._lock:
            row = self._dbh.execute(
                "SELECT * FROM plus_subscriptions WHERE business_id = ? "
                "ORDER BY requested_at DESC, rowid DESC LIMIT 1", (business_id,)
            ).fetchone()
        return dict(row) if row else None

    def plus_state(self, business_id: str) -> str | None:
        """"active", "pending", or None (free)."""
        latest = self.plus_latest(business_id)
        return latest["status"] if latest and latest["status"] in ("active", "pending") else None

    def request_plus(self, business_id: str, user_id: str, contact_name: str, contact_phone: str) -> str:
        sub_id = self.next_id("plus")
        self._execute(
            "INSERT INTO plus_subscriptions (sub_id, business_id, status, contact_name, contact_phone, "
            "requested_by, requested_at) VALUES (?,?,?,?,?,?,?)",
            (sub_id, business_id, "pending", contact_name, contact_phone, user_id, now_iso()),
        )
        self._commit()
        name = (self.businesses.get(business_id) or {}).get("name") or business_id
        self.add_queue_item(kind="plus_request", target_id=sub_id, business_id=business_id,
                            submitted_by=user_id, note=f"Fergie Plus for {name}. Contact: {contact_name}, {contact_phone}",
                            payload={"contact_name": contact_name, "contact_phone": contact_phone})
        return sub_id

    def decide_plus(self, sub_id: str, approved: bool, decided_by: str) -> None:
        self._execute(
            "UPDATE plus_subscriptions SET status = ?, decided_by = ?, decided_at = ?, started_on = ? "
            "WHERE sub_id = ? AND status = 'pending'",
            ("active" if approved else "rejected", decided_by, now_iso(),
             today_local().isoformat() if approved else None, sub_id),
        )
        self._commit()

    def end_plus(self, business_id: str, ended_by: str) -> str | None:
        """Cancel an active plan or withdraw a pending request. Returns what ended."""
        latest = self.plus_latest(business_id)
        if not latest or latest["status"] not in ("active", "pending"):
            return None
        if latest["status"] == "active":
            self._execute(
                "UPDATE plus_subscriptions SET status = 'cancelled', ended_on = ?, decided_by = ? WHERE sub_id = ?",
                (today_local().isoformat(), ended_by, latest["sub_id"]),
            )
        else:
            self._execute("UPDATE plus_subscriptions SET status = 'withdrawn' WHERE sub_id = ?", (latest["sub_id"],))
            self._execute(
                "UPDATE queue_items SET status = 'withdrawn', reviewed_at = ? "
                "WHERE kind = 'plus_request' AND target_id = ? AND status = 'pending'",
                (now_iso(), latest["sub_id"]),
            )
        self._commit()
        return latest["status"]

    def plus_billing(self) -> list[dict]:
        """Every subscription that was ever approved, newest first."""
        with self._lock:
            rows = self._dbh.execute(
                "SELECT * FROM plus_subscriptions WHERE started_on IS NOT NULL "
                "ORDER BY started_on DESC, rowid DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    # -- listings an admin removed -------------------------------------------

    def remove_business(self, business_id: str, removed_by: str) -> bool:
        if business_id not in self.businesses:
            return False
        self.set_status("business", business_id, "removed", removed_by)
        self.removed_businesses[business_id] = self.businesses.pop(business_id)
        return True

    def restore_business(self, business_id: str) -> bool:
        b = self.removed_businesses.pop(business_id, None)
        if not b:
            return False
        self.clear_status("business", business_id)
        self.businesses[business_id] = b
        return True

    def create_business_update(self, business_id: str, author_user_id: str, text: str) -> str:
        uid = self.next_id("upd")
        self._execute(
            "INSERT INTO business_updates_rt (update_id, business_id, author_user_id, text, created_at) "
            "VALUES (?,?,?,?,?)",
            (uid, business_id, author_user_id, text, today_iso()),
        )
        self._commit()
        return uid

    def updates_for(self, business_id: str) -> list[dict]:
        out = [
            dict(u) for u in self.business_updates
            if u.get("business_id") == business_id
        ]
        with self._lock:
            rows = self._dbh.execute(
                "SELECT update_id, business_id, author_user_id, text, created_at "
                "FROM business_updates_rt WHERE business_id = ?",
                (business_id,),
            ).fetchall()
        for r in rows:
            out.append({
                "id": r["update_id"],
                "business_id": r["business_id"],
                "author_user_id": r["author_user_id"],
                "text": r["text"],
                "created": r["created_at"],
            })
        return out

    def create_business_deal(
        self,
        business_id: str,
        author_user_id: str,
        text: str,
        starts: str = "",
        ends: str = "",
        url: str = "",
    ) -> str:
        did = self.next_id("deal")
        self._execute(
            "INSERT INTO business_deals_rt (deal_id, business_id, author_user_id, text, starts, ends, url, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (did, business_id, author_user_id, text, starts or None, ends or None, url or None, today_iso()),
        )
        self._commit()
        return did

    def deals_for(self, business_id: str, seed_deals: list | None = None) -> list[dict]:
        out = [dict(d) for d in (seed_deals or [])]
        with self._lock:
            rows = self._dbh.execute(
                "SELECT deal_id, text, starts, ends, url, created_at "
                "FROM business_deals_rt WHERE business_id = ? ORDER BY created_at DESC",
                (business_id,),
            ).fetchall()
        for r in rows:
            out.insert(0, {
                "id": r["deal_id"],
                "text": r["text"],
                "starts": r["starts"],
                "ends": r["ends"],
                "url": r["url"],
            })
        return out

    def create_business_comment_reply(
        self, business_id: str, comment_key: str, author_user_id: str, text: str
    ) -> str:
        rid = self.next_id("crep")
        self._execute(
            "INSERT INTO business_comment_replies (reply_id, business_id, comment_key, author_user_id, text, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (rid, business_id, comment_key, author_user_id, text, today_iso()),
        )
        self._commit()
        return rid

    def comment_replies_for(self, business_id: str) -> dict[str, list[dict]]:
        with self._lock:
            rows = self._dbh.execute(
                "SELECT reply_id, comment_key, author_user_id, text, created_at "
                "FROM business_comment_replies WHERE business_id = ? ORDER BY created_at ASC",
                (business_id,),
            ).fetchall()
        grouped: dict[str, list[dict]] = {}
        for r in rows:
            grouped.setdefault(r["comment_key"], []).append({
                "id": r["reply_id"],
                "author_user_id": r["author_user_id"],
                "text": r["text"],
                "created": r["created_at"],
            })
        return grouped

    def create_business_comment(
        self,
        business_id: str,
        author_user_id: str,
        text: str,
        status: str = "pending",
        created_at: str | None = None,
    ) -> str:
        cid = self.next_id("cmt")
        now = created_at or today_iso()
        self._execute(
            "INSERT INTO business_comments (comment_id, business_id, author_user_id, text, created_at, status) "
            "VALUES (?,?,?,?,?,?)",
            (cid, business_id, author_user_id, text, now, status),
        )
        self._commit()
        return cid

    def set_business_comment_status(self, comment_id: str, status: str, reviewed_by: str = "") -> None:
        self._execute(
            "UPDATE business_comments SET status = ?, reviewed_by = ? WHERE comment_id = ?",
            (status, reviewed_by, comment_id),
        )
        self.set_status("comment", comment_id, status, reviewed_by)  # covers seed comments too

    def is_business_insider(self, user_id: str, business_id: str) -> bool:
        """The verified owner, or anyone listed with a role at the business."""
        return self.is_verified_owner(user_id, business_id) or any(
            r.get("user_id") == user_id and r.get("business_id") == business_id for r in self.business_roles)

    def has_commented(self, user_id: str, business_id: str) -> bool:
        """One comment per person per business (seed README, shoutouts.json).
        A comment an admin turned down doesn't use it up."""
        decided = self.statuses("comment")
        for sh in self.shoutouts:
            if sh.get("business_id") == business_id and sh.get("author_user_id") == user_id \
                    and (decided.get(sh.get("id")) or sh.get("status")) in ("approved", "pending"):
                return True
        with self._lock:
            row = self._dbh.execute(
                "SELECT 1 FROM business_comments WHERE business_id = ? AND author_user_id = ? "
                "AND status IN ('approved', 'pending') LIMIT 1", (business_id, user_id)).fetchone()
        return row is not None

    def shoutouts_for(self, business_id: str) -> list[dict]:
        decided = self.statuses("comment")
        out = [
            dict(s) for s in self.shoutouts
            if s.get("business_id") == business_id
            and (decided.get(s.get("id")) or s.get("status")) == "approved"
        ]
        with self._lock:
            rows = self._dbh.execute(
                "SELECT comment_id, business_id, author_user_id, text, created_at, status "
                "FROM business_comments WHERE business_id = ? AND status = 'approved'",
                (business_id,),
            ).fetchall()
        for r in rows:
            out.append({
                "id": r["comment_id"],
                "business_id": r["business_id"],
                "author_user_id": r["author_user_id"],
                "text": r["text"],
                "created": r["created_at"],
                "status": r["status"],
            })
        return out

    def businesses_by_ids(self, ids: list[str]) -> list[dict]:
        out = []
        for i in ids:
            b = self.get_business(i)
            if b:
                out.append(b)
        return out

# --------------------------------------------------------------------------
# Open-now / hours logic
# --------------------------------------------------------------------------
# All open-now decisions are made in America/Toronto local time (TZ above).
# Weekly hours live at business["hours"][weekday][[start, end], ...] with
# "HH:MM" strings; hours_exceptions override a single calendar date (closed,
# or different hours + note); seasonal windows {"open_from": "MM-DD",
# "open_to": "MM-DD"} bound the year and may wrap New Year.
def hours_for_date(business: dict, d: date) -> list:
    """Effective hour spans for a calendar date.
    Returns a list of [start, end] "HH:MM" pairs ([] = closed that day).
    Raises ValueError when the business publishes no hours block at all.
    Handles single-day hours_exceptions (closed, or different hours).
    """
    hours = business.get("hours")
    if not hours:
        raise ValueError("no published hours")
    iso = d.isoformat()
    for exc in business.get("hours_exceptions") or []:
        if exc.get("date") == iso:
            if exc.get("closed"):
                return []
            if exc.get("hours"):
                return [list(s) for s in exc["hours"] if isinstance(s, (list, tuple)) and len(s) == 2]
            return []
    key = WEEKDAY_KEBAB[d.weekday()]
    return [list(s) for s in (hours.get(key) or []) if isinstance(s, (list, tuple)) and len(s) == 2]
def within_seasonal(business: dict, d: date) -> bool:
    """True unless a seasonal window says the business is closed this date.
    Windows like {"open_from": "05-15", "open_to": "09-15"} bound the year;
    windows that wrap New Year ("11-01" -> "03-31") are handled.
    """
    seasonal = business.get("seasonal")
    if not seasonal:
        return True
    open_from = seasonal.get("open_from")
    open_to = seasonal.get("open_to")
    if not open_from or not open_to:
        return True
    try:
        f_m, f_d = (int(x) for x in str(open_from).split("-"))
        t_m, t_d = (int(x) for x in str(open_to).split("-"))
        start = date(d.year, f_m, f_d)
        end = date(d.year, t_m, t_d)
    except (ValueError, AttributeError):
        return True
    if start <= end:
        return start <= d <= end
    return d >= start or d <= end  # wraps New Year
def _span_bounds(d: date, span) -> "tuple[datetime, datetime] | None":
    """A [start, end] pair -> tz-aware datetimes; handles past-midnight spans."""
    try:
        h_open = parse_business_time(span[0])
        h_close = parse_business_time(span[1])
    except (ValueError, TypeError, IndexError):
        return None
    start_dt = datetime.combine(d, h_open, tzinfo=TZ)
    if h_close <= h_open:  # spans midnight, e.g. 18:00-01:00
        end_dt = datetime.combine(d + timedelta(days=1), h_close, tzinfo=TZ)
    else:
        end_dt = datetime.combine(d, h_close, tzinfo=TZ)
    return start_dt, end_dt
def open_now(business: dict, now: datetime | None = None) -> dict:
    """Is the business open right now (America/Toronto local time)?
    Handles weekly hours, one-day exceptions (closed / different hours) and
    seasonal windows (including NY-wrapping ones), and knows a business-day
    can spill past midnight into the next calendar day (18:00-01:00).
    Returns {"open": True|False|None, "status_line": str, "checked_at": iso}:
    "open" is None when the business publishes no hours to judge.
    """
    if now is None:
        now = now_tz()
    if now.tzinfo is None:
        now = now.replace(tzinfo=TZ)
    else:
        now = now.astimezone(TZ)
    now = now.replace(microsecond=0)
    checked_at = now.isoformat()
    today = now.date()
    base = {"checked_at": checked_at}
    if (business.get("status") or "open") != "open":
        return {**base, "open": False,
                "status_line": "Permanently closed" if business.get("status") == "closed"
                else f"Not open ({business.get('status')})"}
    if not business.get("hours"):
        # No published hours: seasonal still bounds the answer when present.
        if business.get("seasonal") and not within_seasonal(business, today):
            return {**base, "open": False, "status_line": "Closed for the season"}
        return {**base, "open": None, "status_line": "No published hours"}
    # Yesterday's hours first: a business-day can spill past midnight
    # (e.g. 18:00-01:00) and we are still "open" from that window.
    for d in (today - timedelta(days=1), today):
        if not within_seasonal(business, d):
            continue
        for span in hours_for_date(business, d):
            bounds = _span_bounds(d, span)
            if bounds and bounds[0] <= now < bounds[1]:
                label = d.strftime("%a")
                return {**base, "open": True,
                        "status_line": f"Open now (until {bounds[1].strftime('%H:%M')}, {label} hours)"}
    if not within_seasonal(business, today):
        if business.get("seasonal", {}).get("open_from") and business.get("seasonal", {}).get("open_to"):
            of = business["seasonal"]["open_from"]
            ot = business["seasonal"]["open_to"]
            return {**base, "open": False, "status_line": f"Closed for the season ({of} to {ot})"}
        return {**base, "open": False, "status_line": "Closed for the season"}
    # An exception can mark today closed (or with different hours).
    iso = today.isoformat()
    for exc in business.get("hours_exceptions") or []:
        if exc.get("date") == iso:
            if exc.get("closed"):
                note = exc.get("note") or ""
                line = f"Closed today ({note})" if note else "Closed today (exception)"
                return {**base, "open": False, "status_line": line}
    # Not open this minute; report today's picture.
    today_spans = hours_for_date(business, today)
    if today_spans:
        for span in today_spans:
            bounds = _span_bounds(today, span)
            if bounds and now < bounds[0]:
                return {**base, "open": False,
                        "status_line": f"Closed now - opens today at {bounds[0].strftime('%H:%M')}"}
        close_times = [_span_bounds(today, s)[1] for s in today_spans if _span_bounds(today, s)]
        if close_times:
            latest = max(close_times)
            if now >= latest:
                return {**base, "open": False,
                        "status_line": f"Closed now - closed at {latest.strftime('%H:%M')} today"}
        return {**base, "open": False, "status_line": "Closed now"}
    return {**base, "open": False, "status_line": "Closed today"}
def hours_week_table(business: dict, today: date | None = None) -> list[dict]:
    """Weekly hours table rows for the business detail page.
    Highlights today's row and, when an exception date falls in the next
    seven days, shows its note instead of the weekly pattern for that day.
    """
    if today is None:
        today = now_tz().date()
    hours = business.get("hours")
    if not hours:
        return []
    exceptions_by_date = {
        e["date"]: e for e in (business.get("hours_exceptions") or [])
        if e.get("date")
    }
    rows = []
    for i, day_key in enumerate(WEEKDAY_KEBAB):
        d = today + timedelta(days=i - today.weekday())
        exc = exceptions_by_date.get(d.isoformat())
        note = None
        spans = [list(s) for s in (hours.get(day_key) or [])]
        if exc:
            if exc.get("closed"):
                spans, note = [], exc.get("note") or "Closed"
            elif exc.get("hours"):
                spans = [list(s) for s in exc["hours"]]
                note = exc.get("note")
        rows.append(
            {
                "day": day_key,
                "display": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][i],
                "date": d.isoformat(),
                "spans": spans,
                "closed": not spans,
                "exception_note": note,
                "is_today": d == today,
            }
        )
    return rows
def format_hours_span(span) -> str:
    """[\"07:00\", \"17:00\"] -> \"7 am - 5 pm\" for display."""
    try:
        t0 = parse_business_time(span[0])
        t1 = parse_business_time(span[1])
    except (ValueError, TypeError, IndexError):
        return ""
    def fmt(t: time) -> str:
        h = t.hour % 24
        suffix = "am" if h < 12 else "pm"
        twelve = h % 12 or 12
        return f"{twelve} {suffix}"
    return f"{fmt(t0)} - {fmt(t1)}"
def provenance_for_fact(business: dict, field: str) -> "dict | None":
    """Provenance (source + as_of) for a named business fact.
    Matches the field (or its dotted root, e.g. from "owner_content.text")
    against the seed sources list; runtime overlays take precedence over
    the seed provenance.
    """
    ov = business.get("_overlay_fields") or {}
    # An edit to part of a fact ("address.street", "owner_content.text")
    # makes the whole fact the editor's; the newest edit wins.
    rows = [r for k, r in ov.items() if k == field or k.startswith(field + ".")]
    if rows:
        row = max(rows, key=lambda r: (r.get("as_of") or "", r.get("updated_at") or ""))
        return {"source": row["source"], "as_of": row["as_of"], "overlay": True}
    root = field.split(".")[0]
    for src in business.get("sources") or []:
        fields = src.get("fields") or []
        if field in fields or root in fields:
            return {"source": src.get("source"), "as_of": src.get("as_of"), "overlay": False}
    return None
def fact_provenance_rows(business: dict, fields: "list[str] | None" = None) -> list[dict]:
    """Provenance rows for the key page facts, or an explicit field list."""
    if fields is None:
        fields = ["name", "address", "phone", "website", "booking_url", "category", "hours",
                  "hours_note", "description", "owner_content", "attributes"]
    out = []
    for f in fields:
        p = provenance_for_fact(business, f)
        if p:
            out.append({"field": f, **p})
    return out
