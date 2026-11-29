"""Owner analytics: how people found and contacted one business.

Two sources, read the same way:
  - data/seed/activity.csv: tracked demo visits (Aug 23 to Nov 20, 2026)
  - the activity_log table: live visits since

Only visits from people who accepted cookies count. The site logs nothing
else (/api/activity checks consent), so the seed is held to the same rule.
Owners see counts only, never who anyone was:
  - a search term shows only once at least three different people used it
  - a Fergie neighbourhood shows only once three or more different
    signed-in residents visited from it
  - a lead rate shows only once at least ten visits are behind it
  - a comparison with similar businesses needs five or more of them
The owner's own visits, their staff's and admins' don't count as traffic.
"""
from __future__ import annotations

import csv
import math
import os
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import lru_cache

from app.db import SEED_DIR, today_local

RANGES = {"7": 7, "30": 30, "90": 90}  # the preset ranges, in days
DEFAULT_RANGE = "90"
MAX_DAYS = 366
MIN_SEARCH_PEOPLE = 3  # a search term needs this many different people before it shows
MIN_NEIGHBOURS = 3  # a neighbourhood needs this many different residents before it shows
MIN_RATE_VISITS = 10  # a lead rate needs this many visits behind it
MIN_PEERS = 5  # a "similar businesses" figure needs this many of them
MIN_PEER_VIEWS = 20  # ...each with at least this many views in the range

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
# How each group reads in a sentence.
SOURCE_PHRASES = {"search_engine": "search engines", "direct": "people coming straight to Fergie",
                  "social": "social media", "ai_assistant": "AI assistants", "qr": "QR codes"}
REGION_PHRASES = {"fergie": "in Fergie", "nearby": "from nearby towns", "elsewhere": "from farther away"}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
# Parts of the day for Popular Times: (label, first hour, last hour).
PARTS = [("6–11 am", 6, 10), ("11 am–2 pm", 11, 13), ("2–5 pm", 14, 16), ("5–9 pm", 17, 20), ("9 pm–6 am", 21, 29)]
HEAT_LEVELS = 4


def _day(ts: str) -> date | None:
    try:
        return date.fromisoformat(str(ts)[:10])
    except ValueError:
        return None


def _hour(ts: str) -> int | None:
    try:
        return int(str(ts)[11:13])
    except ValueError:
        return None


def _part(hour: int) -> int:
    h = hour if hour >= 6 else hour + 24  # after midnight is still night
    return next(i for i, (_, first, last) in enumerate(PARTS) if first <= h <= last)


@lru_cache(maxsize=1)
def _seed() -> dict:
    """Seed rows by business, the searches that led to each business, every
    search by day, and the days the seed covers. Read once; the file never
    changes at runtime."""
    by_business: dict[str, list[dict]] = defaultdict(list)
    sessions: dict[str, list[dict]] = defaultdict(list)
    searches: list[tuple[date, str, str]] = []
    first = last = None
    path = os.path.join(SEED_DIR, "activity.csv")
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r.get("consent") != "accepted":
                continue
            day = _day(r.get("timestamp") or "")
            if not day:
                continue
            first = min(first, day) if first else day
            last = max(last, day) if last else day
            row = {"ts": r["timestamp"], "day": day, "hour": _hour(r["timestamp"]), "event": r.get("event"),
                   "sid": r.get("session_id") or None, "action": r.get("action") or None,
                   "referrer": r.get("referrer") or None, "device": r.get("device") or None,
                   "region": r.get("visitor_region") or None,
                   "query": (r.get("query") or "").strip().lower(), "business_id": r.get("business_id") or None,
                   "user_id": r.get("user_id") or None, "visitor": r.get("visitor_id") or None}
            if row["business_id"]:
                by_business[row["business_id"]].append(row)
            if row["sid"]:
                sessions[row["sid"]].append(row)
            if row["event"] == "search" and row["query"] and row["sid"]:
                searches.append((day, row["query"], row["visitor"] or row["sid"]))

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
                led_to[x["business_id"]].append((x["day"], query, x["visitor"] or sid))
    return {"by_business": dict(by_business), "led_to": dict(led_to), "searches": searches,
            "first": first, "last": last}


def tracked_since() -> date | None:
    """The first day any visit was tracked."""
    return _seed()["first"]


def pick_range(args, today: date | None = None) -> tuple[date, date, str]:
    """(start, end, key) from ?range=7|30|90 or ?from=&to= (YYYY-MM-DD).
    Anything missing or unreadable falls back to the default range."""
    today = today or today_local()
    start = _day(args.get("from") or "")
    end = _day(args.get("to") or "")
    if start and end:
        end = min(end, today)
        start = min(start, end)
        start = max(start, end - timedelta(days=MAX_DAYS - 1))
        return start, end, "custom"
    key = args.get("range") if args.get("range") in RANGES else DEFAULT_RANGE
    return today - timedelta(days=RANGES[key] - 1), today, key


def _live_rows(town, business_id: str) -> list[dict]:
    with town._lock:
        rows = town._dbh.execute(
            "SELECT ts, event_type, action, user_id, visitor_id, referrer FROM activity_log WHERE business_id = ?",
            (business_id,),
        ).fetchall()
    out = []
    for r in rows:
        day = _day(r["ts"])
        if day:
            who = r["visitor_id"] or r["user_id"]
            out.append({"day": day, "hour": _hour(r["ts"]), "event": r["event_type"], "action": r["action"],
                        "sid": f"live:{who}:{day}" if who else None,
                        "referrer": r["referrer"] or None, "device": None, "region": None, "user_id": r["user_id"]})
    return out


def _traffic(town, business_id: str) -> list[dict]:
    """Every counted row for one business: seed plus live, without the
    owner's, staff's or admins' own visits."""
    insiders = set(town.verified_owner_ids(business_id)) | {
        r["user_id"] for r in town.business_roles if r.get("business_id") == business_id}

    def counts(uid: str | None) -> bool:
        if not uid:
            return True
        if uid in insiders:
            return False
        return "admin" not in ((town.lookup_user(uid) or {}).get("roles") or [])

    return [r for r in _seed()["by_business"].get(business_id, []) + _live_rows(town, business_id)
            if counts(r.get("user_id"))]


def _within(rows: list[dict], start: date, end: date) -> list[dict]:
    return [r for r in rows if start <= r["day"] <= end]


def _split(rows: list[dict]) -> tuple[list, list, list]:
    return ([r for r in rows if r["event"] == "page_view"],
            [r for r in rows if r["event"] == "contact_click"],
            [r for r in rows if r["event"] == "share"])


def _lead_rate(views: list[dict], leads: list[dict]) -> int | None:
    """Share of visits that ended in a lead, as a whole percent."""
    if not views:
        return None
    won = {r["sid"] for r in leads if r.get("sid")}
    return round(100 * sum(1 for r in views if r.get("sid") in won) / len(views))


def _breakdown(counter: Counter, labels: dict[str, str]) -> list[dict]:
    """[{key, label, count, share}] largest first, share as a whole percent."""
    total = sum(counter.values())
    return [{"key": k, "label": labels.get(k, str(k).replace("_", " ").title()), "count": n,
             "share": round(100 * n / total) if total else 0}
            for k, n in counter.most_common() if n]


def _with_rates(views: list[dict], leads: list[dict], field: str, labels: dict[str, str]) -> list[dict]:
    """A breakdown of views by `field`, each with the share of those visits
    that became a lead (None until MIN_RATE_VISITS visits are behind it)."""
    rows = _breakdown(Counter(r[field] for r in views if r[field] in labels), labels)
    for row in rows:
        mine = [r for r in views if r[field] == row["key"]]
        row["rate"] = _lead_rate(mine, leads) if len(mine) >= MIN_RATE_VISITS else None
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


def _series(views: list[dict], leads: list[dict], start: date, end: date) -> dict:
    """Views and leads per day (up to a month), week (up to 20 weeks) or
    calendar month, with a rounded scale for the chart."""
    days = (end - start).days + 1
    step = "day" if days <= 31 else "week" if days <= 140 else "month"
    buckets = []
    first = start
    while first <= end:
        if step == "day":
            last = first
        elif step == "week":
            last = first + timedelta(days=6)
        else:
            nxt = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
            last = nxt - timedelta(days=1)
        last = min(last, end)
        if step == "day":
            label, tick = f"{first:%a}, {first:%b} {first.day}", f"{first:%b} {first.day}"
        elif step == "week":
            label, tick = f"Week of {first:%b} {first.day}", f"{first:%b} {first.day}"
        else:
            label, tick = f"{first:%B %Y}", f"{first:%b}"
        buckets.append({"start": first, "end": last, "label": label, "tick_label": tick,
                        "views": sum(1 for r in views if first <= r["day"] <= last),
                        "leads": sum(1 for r in leads if first <= r["day"] <= last)})
        first = last + timedelta(days=1)

    peak = max([max(b["views"], b["leads"]) for b in buckets] + [1])
    # A round top for the scale: 1, 2, 5 or 10 times a power of ten.
    mag = 10 ** int(math.log10(peak))
    top = next(m * mag for m in (1, 2, 5, 10) if m * mag >= peak)
    every = max(1, math.ceil(len(buckets) / 6))
    for i, b in enumerate(buckets):
        b["views_h"] = round(100 * b["views"] / top, 1)
        b["leads_h"] = round(100 * b["leads"] / top, 1)
        b["tick"] = i % every == 0
        b["odd_tick"] = b["tick"] and (i // every) % 2 == 1  # hidden on narrow screens
    return {"step": step, "buckets": buckets, "top": top, "mid": top / 2 if top % 2 == 0 else None}


def _popular_times(views: list[dict]) -> dict:
    grid = [[0] * 7 for _ in PARTS]
    for r in views:
        if r.get("hour") is not None:
            grid[_part(r["hour"])][r["day"].weekday()] += 1
    peak = max((n for row in grid for n in row), default=0)
    rows = []
    for p, (label, _, _) in enumerate(PARTS):
        rows.append({"label": label, "cells": [
            {"day": WEEKDAY_NAMES[d], "count": n,
             "level": math.ceil(HEAT_LEVELS * n / peak) if peak and n else 0}
            for d, n in enumerate(grid[p])]})
    busiest = None
    if peak:
        p, d = max(((p, d) for p in range(len(PARTS)) for d in range(7)), key=lambda x: grid[x[0]][x[1]])
        busiest = {"day": WEEKDAY_NAMES[d], "part": PARTS[p][0].lower(), "count": grid[p][d]}
    by_day = Counter(r["day"].weekday() for r in views)
    return {"rows": rows, "days": [(d, d[:2]) for d in WEEKDAYS], "busiest": busiest,
            "by_day": [(WEEKDAY_NAMES[d], by_day[d]) for d in range(7)]}


def _searches(business_id: str, start: date, end: date) -> list[dict]:
    """Searches on Fergie that led to this page, with how many different
    people in town searched the same thing. A term shows only once
    MIN_SEARCH_PEOPLE different people used it."""
    seed = _seed()
    led: dict[str, set] = defaultdict(set)
    for day, query, who in seed["led_to"].get(business_id, []):
        if start <= day <= end:
            led[query].add(who)
    terms = {q for q, s in led.items() if len(s) >= MIN_SEARCH_PEOPLE}
    town_wide: dict[str, set] = defaultdict(set)
    for day, query, who in seed["searches"]:
        if query in terms and start <= day <= end:
            town_wide[query].add(who)
    rows = [{"term": q, "count": len(led[q]), "total": max(len(town_wide[q]), len(led[q]))} for q in terms]
    for r in rows:
        r["share"] = round(100 * r["count"] / r["total"]) if r["total"] else 0
    return sorted(rows, key=lambda x: (-x["count"], x["term"]))[:8]


def _peers(town, business_id: str, start: date, end: date) -> dict | None:
    """The typical (median) lead rate of other businesses in the same
    category, when enough of them have enough views to say."""
    me = town.get_business(business_id) or {}
    cat = me.get("category")
    if not cat:
        return None
    rates = []
    for bid, b in town.businesses.items():
        if bid == business_id or b.get("category") != cat:
            continue
        views, leads, _ = _split(_within(_traffic(town, bid), start, end))
        if len(views) >= MIN_PEER_VIEWS:
            rates.append(_lead_rate(views, leads))
    if len(rates) < MIN_PEERS:
        return None
    rates.sort()
    mid = len(rates) // 2
    median = rates[mid] if len(rates) % 2 else round((rates[mid - 1] + rates[mid]) / 2)
    name = (town.categories_index().get(cat) or {}).get("name") or cat
    return {"category": name, "rate": median, "count": len(rates)}


def _change(now: int, before: int) -> int | None:
    if not before:
        return None
    return round(100 * (now - before) / before)


def _findings(i: dict) -> list[dict]:
    """Up to four plain-language things worth knowing, each backed by enough
    visits to mean something."""
    out = []
    rated = [s for s in i["sources"] if s["rate"] is not None]
    if len(rated) >= 2:
        best = max(rated, key=lambda s: s["rate"])
        worst = min(rated, key=lambda s: s["rate"])
        if best["rate"] - worst["rate"] >= 10:
            out.append({"head": f"{best['label']} Visitors Contact You Most",
                        "text": f"{best['rate']}% of visits from {SOURCE_PHRASES[best['key']]} became leads, "
                                f"against {worst['rate']}% from {SOURCE_PHRASES[worst['key']]}."})
    pop = i["popular"]
    if pop["busiest"] and i["views"] >= 20:
        days = sorted(pop["by_day"], key=lambda x: -x[1])
        top_day, top_n = days[0]
        low_day, low_n = days[-1]
        d = WEEKDAY_NAMES.index(top_day)
        part = max(pop["rows"], key=lambda row: row["cells"][d]["count"])["label"].lower()
        out.append({"head": f"{top_day}s Are Your Busiest Day",
                    "text": f"{top_day}s bring {round(100 * top_n / i['views'])}% of your views, most "
                            f"{'at' if part in ('midday', 'night') else 'in the'} {part}. {low_day}s are quietest, with {round(100 * low_n / i['views'])}%."})
    if i["searches"]:
        s = max(i["searches"], key=lambda x: x["count"])
        out.append({"head": f"You Win Most “{s['term'].title()}” Searches" if s["share"] >= 50
                    else f"“{s['term'].title()}” Searches Lead to You",
                    "text": f"{s['count']} of {s['total']} Fergie searches for “{s['term']}” "
                            f"went on to open your page."})
    rated = [r for r in i["regions"] if r["rate"] is not None]
    if len(rated) >= 2:
        best = max(rated, key=lambda s: s["rate"])
        worst = min(rated, key=lambda s: s["rate"])
        if best["rate"] - worst["rate"] >= 10:
            out.append({"head": f"Visitors {REGION_PHRASES[best['key']].title()} Contact You More",
                        "text": f"{best['rate']}% of their visits became leads, against {worst['rate']}% "
                                f"for visitors {REGION_PHRASES[worst['key']]}."})
    peers = i["peers"]
    if peers and i["lead_rate"] is not None and len(out) < 4:
        mine, theirs = i["lead_rate"], peers["rate"]
        head = ("Above Similar Businesses" if mine >= theirs + 3 else
                "Below Similar Businesses" if mine <= theirs - 3 else "In Line With Similar Businesses")
        out.append({"head": head, "text": f"Your lead rate is {mine}%. A typical {peers['category']} page "
                                          f"on Fergie gets {theirs}%."})
    phone = next((d for d in i["devices"] if d["key"] == "mobile"), None)
    if phone and phone["share"] >= 60 and len(out) < 4:
        top = i["phone_lead"]
        out.append({"head": "Most People Look You Up on a Phone",
                    "text": f"{phone['share']}% of views came from phones"
                            + (f", and their top lead was {top.lower()}." if top else ".")})
    return out[:4]


def business_insights(town, business_id: str, today: date | None = None,
                      start: date | None = None, end: date | None = None) -> dict:
    today = today or today_local()
    end = end or today
    start = start or end - timedelta(days=int(RANGES[DEFAULT_RANGE]) - 1)
    span = (end - start).days + 1
    seed = _seed()

    every = _traffic(town, business_id)
    views, leads, shares = _split(_within(every, start, end))

    # The same span just before, only when visits were tracked for all of it.
    prev = None
    p_end = start - timedelta(days=1)
    p_start = p_end - timedelta(days=span - 1)
    if seed["first"] and p_start >= seed["first"]:
        pv, pl, ps = _split(_within(every, p_start, p_end))
        prev = {"start": p_start, "end": p_end, "views": len(pv), "leads": len(pl), "shares": len(ps),
                "lead_rate": _lead_rate(pv, pl)}

    lead_rate = _lead_rate(views, leads)
    phone_leads = Counter(r["action"] for r in leads if r.get("device") == "mobile" and r["action"])
    i = {
        "start": start,
        "end": end,
        "days": span,
        "seed_through": seed["last"],
        "views": len(views),
        "leads": len(leads),
        "shares": len(shares),
        "lead_rate": lead_rate,
        "prev": prev,
        "change": {
            "views": _change(len(views), prev["views"]) if prev else None,
            "leads": _change(len(leads), prev["leads"]) if prev else None,
            "shares": _change(len(shares), prev["shares"]) if prev else None,
            "lead_rate": (lead_rate - prev["lead_rate"]) if prev and prev["lead_rate"] is not None
            and lead_rate is not None else None,
        },
        "series": _series(views, leads, start, end),
        "lead_types": _breakdown(Counter(r["action"] for r in leads if r["action"]), LEAD_LABELS),
        "sources": _with_rates(views, leads, "referrer", SOURCE_LABELS),
        "regions": _with_rates(views, leads, "region", REGION_LABELS),
        "devices": _breakdown(Counter(r["device"] for r in views if r["device"] in DEVICE_LABELS), DEVICE_LABELS),
        "phone_lead": LEAD_LABELS.get(phone_leads.most_common(1)[0][0]) if phone_leads else None,
        "signed_in": _breakdown(Counter({"in": sum(1 for r in views if r.get("user_id")),
                                         "out": sum(1 for r in views if not r.get("user_id"))}),
                                {"in": "Signed-In Residents", "out": "Not Signed In"}),
        "neighbourhoods": _neighbourhoods(town, [r for r in views if r.get("user_id")]),
        "popular": _popular_times(views),
        "searches": _searches(business_id, start, end),
        "peers": _peers(town, business_id, start, end),
    }
    i["findings"] = _findings(i)
    return i
