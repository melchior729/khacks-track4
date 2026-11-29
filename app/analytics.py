"""Owner analytics: how people found and contacted one business.

Two sources, read the same way:
  - data/seed/activity.csv: 90 days of tracked visits (to Nov 20, 2026)
  - the activity_log table: live visits since

Only visits from people who accepted cookies count. The site logs nothing
else (/api/activity checks consent), so the seed is held to the same rule.
Owners see totals only, never who anyone was, and a search term shows only
once at least two separate visits used it. A Fergie neighbourhood shows
only once three or more different signed-in residents visited from it.
"""
from __future__ import annotations

import csv
import os
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import lru_cache

from app.db import SEED_DIR, today_local

WINDOW_DAYS = 90
MIN_SEARCH_VISITS = 2  # a search term needs this many visits before it shows
MIN_NEIGHBOURS = 3  # a neighbourhood needs this many different residents before it shows

LEAD_LABELS = {
    "call": "Calls",
    "directions": "Directions",
    "website": "Website Visits",
    "booking": "Bookings",
    "social": "Social Pages",
    "deal": "Deal Links",
}
SOURCE_LABELS = {
    "search_engine": "Search Engines",
    "direct": "Direct",
    "social": "Social Media",
    "ai_assistant": "AI Assistants",
    "qr": "QR Codes",
}
REGION_LABELS = {"fergie": "In Fergie", "nearby": "Nearby Towns", "elsewhere": "Farther Away"}
DEVICE_LABELS = {"mobile": "Phone", "desktop": "Computer", "tablet": "Tablet"}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _day(ts: str) -> date | None:
    try:
        return date.fromisoformat(str(ts)[:10])
    except ValueError:
        return None


@lru_cache(maxsize=1)
def _seed() -> tuple[dict, dict, date | None]:
    """Seed rows by business, the searches that led to each business, and the
    last day the seed covers. Read once; the file never changes at runtime."""
    by_business: dict[str, list[dict]] = defaultdict(list)
    sessions: dict[str, list[dict]] = defaultdict(list)
    last: date | None = None
    path = os.path.join(SEED_DIR, "activity.csv")
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r.get("consent") != "accepted":
                continue
            day = _day(r.get("timestamp") or "")
            if not day:
                continue
            last = max(last, day) if last else day
            row = {"ts": r["timestamp"], "day": day, "event": r.get("event"),
                   "action": r.get("action") or None, "referrer": r.get("referrer") or None,
                   "device": r.get("device") or None, "region": r.get("visitor_region") or None,
                   "query": (r.get("query") or "").strip().lower(), "business_id": r.get("business_id") or None,
                   "user_id": r.get("user_id") or None}
            if row["business_id"]:
                by_business[row["business_id"]].append(row)
            if r.get("session_id"):
                sessions[r["session_id"]].append(row)

    # A search followed by a visit to a business page in the same session:
    # that search led there.
    led_to: dict[str, list[tuple[date, str, str]]] = defaultdict(list)
    for sid, rows in sessions.items():
        rows.sort(key=lambda x: x["ts"])
        query = None
        for x in rows:
            if x["event"] == "search" and x["query"]:
                query = x["query"]
            elif x["event"] == "page_view" and x["business_id"] and query:
                led_to[x["business_id"]].append((x["day"], query, sid))
    return dict(by_business), dict(led_to), last


def _live_rows(town, business_id: str) -> list[dict]:
    with town._lock:
        rows = town._dbh.execute(
            "SELECT ts, event_type, action, user_id FROM activity_log WHERE business_id = ?",
            (business_id,),
        ).fetchall()
    out = []
    for r in rows:
        day = _day(r["ts"])
        if day:
            out.append({"day": day, "event": r["event_type"], "action": r["action"],
                        "referrer": None, "device": None, "region": None, "user_id": r["user_id"]})
    return out


def _breakdown(counter: Counter, labels: dict[str, str]) -> list[dict]:
    """[{label, count, share}] largest first, share as a whole percent."""
    total = sum(counter.values())
    rows = [{"label": labels.get(k, str(k).replace("_", " ").title()), "count": n,
             "share": round(100 * n / total) if total else 0}
            for k, n in counter.most_common() if n]
    return rows


def _neighbourhoods(town, signed_in_views: list[dict]) -> list[dict]:
    """Views from signed-in residents by their Fergie neighbourhood. Groups of
    fewer than MIN_NEIGHBOURS different people fold into "Other", and that is
    left out too if it's still too small to hide anyone."""
    people: dict[str, set] = defaultdict(set)
    views: Counter = Counter()
    for r in signed_in_views:
        hood = ((town.lookup_user(r["user_id"]) or {}).get("profile") or {}).get("neighbourhood")
        if hood:
            people[hood].add(r["user_id"])
            views[hood] += 1
    shown: Counter = Counter()
    other_people: set = set()
    other_views = 0
    for hood, who in people.items():
        if len(who) >= MIN_NEIGHBOURS:
            shown[hood] = views[hood]
        else:
            other_people |= who
            other_views += views[hood]
    if len(other_people) >= MIN_NEIGHBOURS:
        shown["_other"] = other_views
    names = {n["id"]: n["name"] for n in town.town.get("neighbourhoods") or []}
    return _breakdown(shown, {**names, "_other": "Other Neighbourhoods"})


def business_insights(town, business_id: str, today: date | None = None) -> dict:
    today = today or today_local()
    start = today - timedelta(days=WINDOW_DAYS - 1)
    seed_rows, led_to, seed_last = _seed()
    # The owner or staff checking their own page, or an admin reviewing it,
    # isn't traffic.
    insiders = set(town.verified_owner_ids(business_id)) | {
        r["user_id"] for r in town.business_roles if r.get("business_id") == business_id}

    def counts(uid: str | None) -> bool:
        if not uid:
            return True
        if uid in insiders:
            return False
        return "admin" not in ((town.lookup_user(uid) or {}).get("roles") or [])

    rows = [r for r in seed_rows.get(business_id, []) + _live_rows(town, business_id)
            if start <= r["day"] <= today and counts(r.get("user_id"))]

    views = [r for r in rows if r["event"] == "page_view"]
    leads = [r for r in rows if r["event"] == "contact_click"]
    shares = [r for r in rows if r["event"] == "share"]

    def between(items, first: date, last: date) -> int:
        return sum(1 for r in items if first <= r["day"] <= last)

    weeks = []
    for i in range(13):
        first = today - timedelta(days=7 * (12 - i) + 6)
        last = first + timedelta(days=6)
        weeks.append({"start": first, "end": last, "views": between(views, first, last),
                      "leads": between(leads, first, last)})
    peak = max((w["views"] for w in weeks), default=0)
    for w in weeks:
        w["height"] = round(100 * w["views"] / peak) if peak else 0

    weekday = Counter(r["day"].weekday() for r in views)
    busiest = max(weekday, key=weekday.get) if weekday else None

    searched = defaultdict(set)
    for day, query, sid in led_to.get(business_id, []):
        if start <= day <= today:
            searched[query].add(sid)
    searches = sorted(({"term": q, "count": len(s)} for q, s in searched.items() if len(s) >= MIN_SEARCH_VISITS),
                      key=lambda x: (-x["count"], x["term"]))[:8]

    return {
        "start": start,
        "end": today,
        "seed_through": seed_last,
        "views": len(views),
        "leads": len(leads),
        "shares": len(shares),
        "lead_rate": round(100 * len(leads) / len(views)) if views else 0,
        "weeks": weeks,
        "lead_types": _breakdown(Counter(r["action"] for r in leads if r["action"]), LEAD_LABELS),
        "sources": _breakdown(Counter(r["referrer"] for r in views if r["referrer"]), SOURCE_LABELS),
        "regions": _breakdown(Counter(r["region"] for r in views if r["region"] in REGION_LABELS), REGION_LABELS),
        "devices": _breakdown(Counter(r["device"] for r in views if r["device"]), DEVICE_LABELS),
        "signed_in": _breakdown(Counter({"in": sum(1 for r in views if r.get("user_id")),
                                         "out": sum(1 for r in views if not r.get("user_id"))}),
                                {"in": "Signed-In Residents", "out": "Not Signed In"}),
        "neighbourhoods": _neighbourhoods(town, [r for r in views if r.get("user_id")]),
        "busiest_day": WEEKDAYS[busiest] if busiest is not None else None,
        "searches": searches,
    }
