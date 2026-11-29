"""The public slice: the read-only view of Fergie that AI tools may see.

Both the MCP server (``app/mcp_server.py``) and Ask Fergie (``app/ask_fergie.py``)
read the town only through this module. It never writes, and it builds every
answer from an explicit allow-list of fields, so private data cannot leak by
accident when the underlying records grow new fields.

What it leaves out, on purpose:
- people: no user ids, emails, names of posters or commenters (groups, not people)
- anything a moderator hasn't approved: pending/rejected posts, hidden or removed
  replies, pending comments, unapproved events
- the back office: claims, suggested edits, the review queue, reports, and the
  activity, search and consent logs
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from app.db import Town, hours_week_table, now_tz, open_now, parse_seed_ts, today_local

MAX_LIMIT = 25

_BOARD_KINDS = {
    "general": "General",
    "lost_found": "Lost & Found",
    "road_closure": "Road Closure",
    "event": "Event Notice",
    "help_offered": "Help Offered",
    "looking_for": "Looking For",
}

_NOTICE_KINDS = {
    "road_closure": "Road Closure",
    "water_main_break": "Water Main Break",
    "power_outage": "Power Outage",
    "boil_water": "Boil Water",
    "tree_down": "Tree Down",
    "snow_clearing": "Snow Clearing",
    "garbage_schedule": "Garbage Schedule",
}

_STOPWORDS = frozenset(
    "a about an and any anyone anything are at be can could do does for find from get "
    "got has have how i i'm im in is it it's its know me my near need now of on open "
    "or place places please right some something tell the there this to today tonight "
    "week weekend what what's whats when where which who will with would you your "
    "time times hours close closed closes opens opening tomorrow".split()
)


def _schema(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        out["required"] = required
    return out


_LIMIT = {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "description": "Most results to return (default 10)."}

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "get_town_info",
        "description": "Overview of Fergie, Ontario: summary, population, neighbourhoods, business categories and what this data covers.",
        "inputSchema": _schema({}),
    },
    {
        "name": "search_businesses",
        "description": "Find local businesses by keyword (name, type, products), category or open-right-now. Results are ordered by match, then alphabetically; no business is ranked above another for any other reason.",
        "inputSchema": _schema({
            "query": {"type": "string", "description": "Words to match, e.g. 'bakery', 'plumber', 'gluten-free'."},
            "category": {"type": "string", "description": "Category id or name, e.g. 'food-drink' or 'Food & Drink'. See get_town_info."},
            "open_now": {"type": "boolean", "description": "Only businesses open at this moment (Fergie local time)."},
            "limit": _LIMIT,
        }),
    },
    {
        "name": "get_business",
        "description": "Everything public about one business: live open status, weekly hours and holiday exceptions, contact, deals, owner updates, approved comments, accessibility, and where each fact came from (source and date).",
        "inputSchema": _schema({"business_id": {"type": "string", "description": "Id from search_businesses, e.g. 'bannock-bakehouse'."}}, ["business_id"]),
    },
    {
        "name": "list_upcoming_events",
        "description": "Approved upcoming events in Fergie, soonest first.",
        "inputSchema": _schema({
            "days": {"type": "integer", "minimum": 1, "maximum": 90, "description": "How many days ahead to look (default 14)."},
            "free_only": {"type": "boolean", "description": "Only free events."},
            "query": {"type": "string", "description": "Words to match in the title or description."},
            "limit": _LIMIT,
        }),
    },
    {
        "name": "list_town_notices",
        "description": "Official Town of Fergie notices: road closures, outages, boil-water advisories, snow clearing. Newest first.",
        "inputSchema": _schema({
            "active_only": {"type": "boolean", "description": "Only notices not yet resolved (default true)."},
            "kind": {"type": "string", "enum": list(_NOTICE_KINDS), "description": "Notice type."},
            "query": {"type": "string", "description": "Words to match in the notice or street."},
            "limit": _LIMIT,
        }),
    },
    {
        "name": "search_community_board",
        "description": "Moderator-approved posts on the community board (lost & found, help offered, looking for, local news). Newest first. Posters are not named.",
        "inputSchema": _schema({
            "query": {"type": "string", "description": "Words to match in the title or body."},
            "kind": {"type": "string", "enum": list(_BOARD_KINDS), "description": "Post type."},
            "limit": _LIMIT,
        }),
    },
    {
        "name": "get_board_post",
        "description": "One approved community board post and its visible replies (reply authors are not named).",
        "inputSchema": _schema({"post_id": {"type": "string", "description": "Id from search_community_board, e.g. 'post_001'."}}, ["post_id"]),
    },
]

_TOOL_ARGS = {t["name"]: set(t["inputSchema"]["properties"]) for t in TOOLS_SPEC}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9'&-]+", (text or "").lower()) if w not in _STOPWORDS]


def _match_score(words: list[str], weighted: list[tuple[str, int]]) -> int:
    """Sum of field weights for each query word found (plural-tolerant)."""
    score = 0
    for w in words:
        forms = {w}
        if len(w) > 3 and w.endswith("s"):
            forms |= {w[:-1], w[:-2] if w.endswith("es") else w, w[:-3] + "y" if w.endswith("ies") else w}
        # Whole words, plurals allowed: "pho" is not "phone", "tarts" is not "Tartan".
        pattern = re.compile(r"\b(?:" + "|".join(re.escape(f) for f in forms) + r")(?:e?s)?\b", re.I)
        for text, weight in weighted:
            if pattern.search(text or ""):
                score += weight
                break
    return score


def _limit(args: dict[str, Any], default: int = 10) -> int:
    value = args.get("limit", default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("'limit' must be an integer")
    return max(1, min(MAX_LIMIT, value))


def _text_arg(args: dict[str, Any], name: str) -> str:
    value = args.get(name) or ""
    if not isinstance(value, str):
        raise ValueError(f"'{name}' must be a string")
    return value.strip()[:200]


def _bool_arg(args: dict[str, Any], name: str, default: bool = False) -> bool:
    value = args.get(name, default)
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be true or false")
    return value


def _source_label(source: str | None) -> str:
    s = str(source or "")
    if s.lower().startswith("verified owner"):
        return "Verified owner"  # drops the "· <user id>" suffix owner edits carry
    if s.startswith("Fergie admin") or s.startswith("admin verification"):
        return "Fergie admin"
    if s == "seed import":
        return "Original listing"
    return s.replace(" (fictional)", "")


# ---------------------------------------------------------------------------
# The slice
# ---------------------------------------------------------------------------


class PublicSlice:
    """Read-only, allow-listed view over a ``Town``. Safe to build per request."""

    TOOLS_SPEC = TOOLS_SPEC

    def __init__(self, town: Town, base_url: str = "") -> None:
        self._town = town
        self._base = (base_url or "").rstrip("/")

    # -- dispatch ------------------------------------------------------------

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run one tool. Raises ValueError for an unknown tool or bad arguments."""
        if name not in _TOOL_ARGS:
            raise ValueError(f"Unknown tool: {name}")
        args = arguments or {}
        if not isinstance(args, dict):
            raise ValueError("Arguments must be an object")
        unknown = set(args) - _TOOL_ARGS[name]
        if unknown:
            raise ValueError(f"Unknown argument(s) for {name}: {', '.join(sorted(unknown))}")
        return getattr(self, name)(**args) if name == "get_town_info" else getattr(self, f"_{name}")(args)

    # -- shared shapes ---------------------------------------------------------

    def _url(self, path: str) -> str:
        return f"{self._base}{path}"

    def _neighbourhood(self, nid: str | None) -> str | None:
        for n in self._town.town.get("neighbourhoods") or []:
            if n.get("id") == nid:
                return n.get("name")
        return nid.replace("-", " ").title() if nid else None

    def _category(self, cid: str | None) -> str | None:
        cat = self._town.categories_index().get(cid or "")
        return cat.get("name") if cat else cid

    def _place_name(self, ref: dict | None) -> str | None:
        if not isinstance(ref, dict) or not ref.get("id"):
            return None
        if ref.get("kind") == "business":
            b = self._town.businesses.get(ref["id"])
            return b.get("name") if b else None
        for p in self._town.town.get("places") or []:
            if p.get("id") == ref["id"]:
                return p.get("name")
        return None

    def _business_summary(self, b: dict) -> dict[str, Any]:
        status = open_now(b)
        address = b.get("address") or {}
        out = {
            "id": b["id"],
            "name": b.get("name"),
            "category": self._category(b.get("category")),
            "type": b.get("subcategory"),
            "street": address.get("street"),
            "neighbourhood": self._neighbourhood(address.get("neighbourhood")),
            "open_now": status.get("open"),
            "status": status.get("status_line"),
            "phone": b.get("phone"),
            "url": self._url(f"/business/{b['id']}"),
        }
        if (b.get("status") or "open") != "open":
            out["business_status"] = b.get("status")
        return out

    # -- tools -------------------------------------------------------------------

    def get_town_info(self) -> dict[str, Any]:
        t = self._town.town
        return {
            "name": t.get("name"),
            "province": t.get("province"),
            "country": t.get("country"),
            "nickname": t.get("nickname"),
            "summary": t.get("summary"),
            "population": t.get("population"),
            "founded": t.get("founded"),
            "timezone": t.get("timezone"),
            "local_time_now": now_tz().replace(microsecond=0).isoformat(),
            "neighbourhoods": [n.get("name") for n in t.get("neighbourhoods") or []],
            "categories": [{"id": c["id"], "name": c.get("name")} for c in self._town.categories],
            "business_count": len(self._town.businesses),
            "annual_events": t.get("annual_events"),
            "url": self._url("/"),
            "about_this_data": "Public, moderator-approved portal data only. See slice_manifest for what is left out.",
        }

    def _search_businesses(self, args: dict[str, Any]) -> dict[str, Any]:
        query = _text_arg(args, "query")
        category = _text_arg(args, "category").lower()
        only_open = _bool_arg(args, "open_now")
        limit = _limit(args)
        cat_ids = {c["id"] for c in self._town.categories
                   if category in (c["id"].lower(), (c.get("name") or "").lower())}
        if category and not cat_ids:
            raise ValueError(f"Unknown category: {category}. Call get_town_info for the list.")
        words = _words(query)
        scored = []
        for bid in self._town.businesses:
            b = self._town.get_business(bid)
            if cat_ids and b.get("category") not in cat_ids:
                continue
            if words:
                score = _match_score(words, [
                    (b.get("name"), 5),
                    (" ".join([b.get("subcategory") or "", " ".join(b.get("tags") or []),
                               " ".join(b.get("cuisine") or [])]), 4),
                    (b.get("description"), 2),
                    ((b.get("address") or {}).get("street"), 1),
                ])
                if score == 0:
                    continue
            else:
                score = 0
            summary = self._business_summary(b)
            if only_open and summary["open_now"] is not True:
                continue
            scored.append((-score, (b.get("name") or "").lower(), summary))
        scored.sort(key=lambda row: row[:2])
        results = [row[2] for row in scored]
        return {"count": len(results), "businesses": results[:limit]}

    def _get_business(self, args: dict[str, Any]) -> dict[str, Any]:
        bid = _text_arg(args, "business_id")
        b = self._town.get_business(bid) if bid else None
        if not b:
            raise ValueError(f"No business with id '{bid}'")
        today = now_tz().date()
        out = self._business_summary(b)
        out.update({
            "description": b.get("description"),
            "website": b.get("website"),
            "booking_url": b.get("booking_url"),
            "social": {k: v for k, v in (b.get("social") or {}).items() if v},
            "this_week_hours": [
                {"day": row["display"], "date": row["date"],
                 "hours": ", ".join(f"{s[0]}-{s[1]}" for s in row["spans"]) or "Closed",
                 **({"note": row["exception_note"]} if row.get("exception_note") else {})}
                for row in hours_week_table(b, today)
            ] if b.get("hours") and (b.get("status") or "open") == "open" else None,
            "closure_note": b.get("data_note") if (b.get("status") or "open") != "open" else None,
            "hours_note": b.get("hours_note"),
            "upcoming_exceptions": [
                {k: e.get(k) for k in ("date", "closed", "hours", "note")}
                for e in b.get("hours_exceptions") or []
                if (e.get("date") or "") >= today.isoformat()
            ],
            "seasonal": b.get("seasonal"),
            "price_level": b.get("price_level"),
            "payment": b.get("payment"),
            "languages": b.get("languages"),
            "tags": b.get("tags"),
            "accessibility_and_amenities": {
                k: v for k, v in (b.get("attributes") or {}).items()
                if k not in ("attributes_source",) and v not in (None, "unknown", [])
            },
            "verified_owner": (b.get("claim") or {}).get("status") == "verified",
            "from_the_owner": ({
                "text": (b.get("owner_content") or {}).get("text"),
                "updated": (b.get("owner_content") or {}).get("edited"),
            } if (b.get("owner_content") or {}).get("text") else None),
            "deals": [
                {k: d.get(k) for k in ("text", "starts", "ends", "url")}
                for d in self._town.deals_for(bid, seed_deals=b.get("deals"))
                if not d.get("ends") or d["ends"] >= today.isoformat()
            ],
            "owner_updates": sorted(
                ({"text": u.get("text"), "posted": u.get("created")}
                 for u in self._town.updates_for(bid)
                 if not u.get("expires") or u["expires"] >= today.isoformat()),
                key=lambda u: u["posted"] or "", reverse=True,
            )[:10],
            "comments": sorted(
                ({"text": s.get("text"), "posted": s.get("created")}
                 for s in self._town.shoutouts_for(bid)),
                key=lambda s: s["posted"] or "", reverse=True,
            )[:10],
            "sources": [
                {"fact": p["field"], "source": _source_label(p.get("source")), "as_of": p.get("as_of")}
                for p in b.get("provenance") or []
            ],
        })
        return out

    def _list_upcoming_events(self, args: dict[str, Any]) -> dict[str, Any]:
        days = args.get("days", 14)
        if isinstance(days, bool) or not isinstance(days, int):
            raise ValueError("'days' must be an integer")
        days = max(1, min(90, days))
        free_only = _bool_arg(args, "free_only")
        words = _words(_text_arg(args, "query"))
        limit = _limit(args)
        today = today_local()
        horizon = today + timedelta(days=days)
        events = []
        for e in self._town.events_on_or_after(today):
            if parse_seed_ts(e["starts"]).date() > horizon:
                break
            if free_only and not e.get("is_free"):
                continue
            if words and not _match_score(words, [(e.get("title"), 2), (e.get("description"), 1)]):
                continue
            events.append(self._event(e))
        return {"from": today.isoformat(), "to": horizon.isoformat(),
                "count": len(events), "events": events[:limit]}

    def _event(self, e: dict) -> dict[str, Any]:
        return {
            "id": e["id"],
            "title": e.get("title"),
            "type": e.get("type"),
            "starts": e.get("starts"),
            "ends": e.get("ends"),
            "venue": self._place_name(e.get("venue")),
            "location": e.get("location_text"),
            "organizer": self._place_name(e.get("organizer")) or (e.get("organizer") or {}).get("id"),
            "description": e.get("description"),
            "is_free": e.get("is_free"),
            "tickets": [{k: t.get(k) for k in ("name", "price", "currency")} for t in e.get("tickets") or []],
            "attendance": e.get("attendance_mode"),
            "online_url": e.get("online_url"),
            "status": e.get("event_status"),
            "url": self._url(f"/events/{e['id']}"),
        }

    def _list_town_notices(self, args: dict[str, Any]) -> dict[str, Any]:
        active_only = _bool_arg(args, "active_only", default=True)
        kind = _text_arg(args, "kind")
        if kind and kind not in _NOTICE_KINDS:
            raise ValueError(f"Unknown notice kind: {kind}")
        words = _words(_text_arg(args, "query"))
        limit = _limit(args)
        notices = []
        for n in self._town.all_notices_sorted():
            if active_only and n.get("resolved"):
                continue
            if kind and n.get("kind") != kind:
                continue
            if words and not _match_score(words, [
                    (n.get("text"), 2), (n.get("street"), 2), (_NOTICE_KINDS.get(n.get("kind") or ""), 2)]):
                continue
            notices.append({
                "id": n.get("id"),
                "kind": _NOTICE_KINDS.get(n.get("kind") or "", n.get("kind")),
                "severity": n.get("severity"),
                "street": n.get("street"),
                "neighbourhood": self._neighbourhood(n.get("neighbourhood")),
                "text": n.get("text"),
                "issued": n.get("issued"),
                "expires": n.get("expires"),
                "resolved": n.get("resolved"),
                "source": _source_label(n.get("source")),
                "url": self._url(f"/notices/{n.get('id')}"),
            })
        return {"count": len(notices), "notices": notices[:limit]}

    def _post(self, p: dict, replies: int) -> dict[str, Any]:
        return {
            "id": p["id"],
            "kind": _BOARD_KINDS.get(p.get("kind") or "", p.get("kind")),
            "title": p.get("title"),
            "body": p.get("body"),
            "neighbourhood": self._neighbourhood(p.get("neighbourhood")),
            "posted": p.get("created"),
            "replies": replies,
            "url": self._url(f"/board/{p['id']}"),
        }

    def _search_community_board(self, args: dict[str, Any]) -> dict[str, Any]:
        kind = _text_arg(args, "kind")
        if kind and kind not in _BOARD_KINDS:
            raise ValueError(f"Unknown board kind: {kind}")
        words = _words(_text_arg(args, "query"))
        limit = _limit(args)
        scored = []
        for p in self._town.approved_posts():  # newest first
            if kind and p.get("kind") != kind:
                continue
            score = _match_score(words, [(p.get("title"), 2), (p.get("body"), 1)]) if words else 0
            if words and not score:
                continue
            scored.append((-score, len(scored), p))
        scored.sort(key=lambda row: row[:2])  # best match, then newest
        hits = [row[2] for row in scored]
        posts = [self._post(p, len(self._town.replies_for(p["id"]))) for p in hits[:limit]]
        return {"count": len(hits), "posts": posts}

    def _get_board_post(self, args: dict[str, Any]) -> dict[str, Any]:
        pid = _text_arg(args, "post_id")
        p = self._town.get_post(pid) if pid else None
        if not p or p.get("status") != "approved":
            raise ValueError(f"No approved post with id '{pid}'")
        replies = self._town.replies_for(pid)  # visible/approved only
        out = self._post(p, len(replies))
        out["reply_list"] = [
            {"text": r.get("text"), "posted": r.get("created"), "is_nested_reply": (r.get("depth") or 1) > 1}
            for r in replies
        ]
        return out

    # -- privacy manifest ------------------------------------------------------

    def slice_manifest(self) -> dict[str, Any]:
        return {
            "read_only": True,
            "exposed": [
                "Town overview, neighbourhoods and business categories",
                "Business listings: hours, live open status, contact links, deals, owner updates, approved comments, accessibility, and the source and date of each fact",
                "Approved upcoming events",
                "Official town notices",
                "Approved community board posts and their visible replies",
            ],
            "never_exposed": [
                "Names, emails or ids of residents, posters and commenters",
                "Posts, replies, comments and events still waiting for or rejected by a moderator",
                "Ownership claims, suggested edits, the review queue and reports",
                "Activity, search and cookie-consent logs",
            ],
            "fairness": "Businesses are ordered by how well they match a search, then alphabetically. Nothing is promoted.",
        }
