"""The Fergie town portal: a Flask SSR app with a small JSON API.

Routes follow the team contract in app/CONTRACT.md. Runtime state lives in
the SQLite store owned by app/db.py. Seed data is loaded read-only at
startup and every surfaced business fact carries provenance (source + as_of).

Role checks are enforced server-side via decorators; hiding links in the UI
is never sufficient.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date
from urllib.parse import urlsplit

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
import itsdangerous
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from app import plus as fergie_plus
from app.analytics import business_insights, pick_range, tracked_since, RANGES as TRAFFIC_RANGES
from app.ask_fergie import ask_fergie, load_dotenv_if_present
from app.db import Town, now_iso, today_iso, today_local, parse_seed_ts
from app.mcp_server import handle_mcp_request
from app.owner_slice import OwnerSlice
from app.public_slice import PublicSlice
from app.qr import qr_svg
import app.search as search_mod
from app.structured_data import (
    board_post_jsonld,
    business_jsonld,
    event_jsonld,
    to_jsonld_script,
    website_jsonld,
)

load_dotenv_if_present()  # local .env (git-ignored); real env vars win

# ---------------------------------------------------------------------------
# App + config (no secrets in the repo: FERGIE_SECRET env, dev fallback)
# ---------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET_FALLBACK = "fergie-dev-secret-not-for-prod"

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("FERGIE_SECRET") or SECRET_FALLBACK
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024  # 1 MB posts max
# Behind one hosting proxy: trust its X-Forwarded-* so absolute URLs are https.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

DATA_DIR = os.path.join(BASE_DIR, "data")
MANIFEST_PATH = os.path.join(DATA_DIR, "manifest.json")

town = Town()


# The demo board kinds the post form offers (from the seed's own kinds).
BOARD_KINDS = [
    ("general", "General"),
    ("lost_found", "Lost & found"),
    ("road_closure", "Road closure"),
    ("event", "Event notice"),
    ("help_offered", "Help offered"),
    ("looking_for", "Looking for"),
]

# Editable business facts (the field -> editable path map for /edit/<bid>.
EDITABLE_FIELDS = [
    ("description", "Description"),
    ("phone", "Phone"),
    ("website", "Website"),
    ("booking_url", "Booking link"),
    ("address.street", "Street address"),
    ("owner_content.text", "Your own words on the page"),
    ("hours_note", "Hours note"),
]

PRICE_LEVELS = ["$", "$$", "$$$", "$$$$"]

# Per-endpoint error pages for role refusals (fall back to the generic one).
ERROR_TEMPLATES = {
    "board_post_submit": "board_post_form.html",
}


def _rebind_town(new_town: Town) -> None:
    """Swap the runtime store for a fresh one (tests, data reload).

    Raises TypeError if handed anything that is not a Town instance — that's
    the same type check the routes below rely on for store calls.
    """
    global town
    if not isinstance(new_town, Town):
        raise TypeError("_rebind_town expects a Town instance")
    town = new_town


def _manifest_json() -> dict:
    with open(MANIFEST_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _consent_decision() -> str:
    """'accepted' | 'declined' | None-pending ('unset') from cb_consent."""
    raw = request.cookies.get("cb_consent")
    if raw == "granted":
        return "accepted"
    if raw == "denied":
        return "declined"
    return "unset"


def _consent_ok() -> bool:
    """True when the current visitor consented to activity logging."""
    return _consent_decision() == "accepted"


# ---------------------------------------------------------------------------
# Sessions (itsdangerous-signed cookies), demo logins, role gating
# ---------------------------------------------------------------------------

SIGNER = itsdangerous.URLSafeSerializer(app.config["SECRET_KEY"], salt="fergie-session")


def _make_session_token(user: dict) -> str:
    return SIGNER.dumps({"uid": user["id"], "t": today_iso()})


def _read_session_token(token: str):
    try:
        data = SIGNER.loads(token, max_age=60 * 60 * 24 * 14)
    except Exception:
        return None
    if not isinstance(data, dict) or "uid" not in data:
        return None
    return town.lookup_user(data["uid"])


DEMO_LOGIN_MAP = {
    "demo_admin": "u_demo_admin",
    "demo_resident": "u_demo_resident",
    "demo_owner": "u_demo_owner",
}


def _safe_next(value: str | None) -> str:
    """Return ``value`` only if it is a local path, else the home page."""
    if (
        isinstance(value, str)
        and value.startswith("/")
        and not value.startswith("//")
        and not value.startswith("/\\")
        and "\n" not in value
        and "\r" not in value
    ):
        parts = urlsplit(value)
        if not parts.scheme and not parts.netloc:
            return value
    return url_for("home")


def _secure_cookie() -> bool:
    """Secure flag for cookies: true behind HTTPS (ProxyFix reads the proto)."""
    return request.is_secure


def _origin_host(value: str) -> str | None:
    """netloc of an Origin or Referer value, or None when it has none."""
    try:
        return urlsplit(value).netloc.lower() or None
    except ValueError:
        return None


@app.before_request
def check_request_origin():
    """CSRF defence: verify Origin (or Referer) on state-changing requests.

    Requests that send neither header (curl, MCP clients, the test client)
    are allowed; SameSite=Lax cookies still cover browsers.
    """
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    origin = request.headers.get("Origin")
    if origin is None:
        origin = request.headers.get("Referer")
    if origin is None:
        return None
    allowed = {request.host.lower()}
    public = _origin_host((os.environ.get("FERGIE_PUBLIC_URL") or "").strip())
    if public:
        allowed.add(public)
    if origin.strip() != "null" and _origin_host(origin.strip()) in allowed:
        return None
    message = "This request came from a different site, so it was blocked."
    if request.path.startswith("/api/") or request.path.startswith("/mcp"):
        return jsonify({"ok": False, "error": message}), 403
    g.user = None  # runs before load_session_user; templates read g.user
    return render_template(
        "error.html", code=403, title="Request Blocked", message=message
    ), 403


@app.before_request
def load_session_user() -> None:
    g.user = None
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if token:
        user = _read_session_token(token)
        live = town.lookup_user(user["id"]) if user else None
        if live and live.get("account_status") in ("suspended", "erased"):
            user = None  # a suspended or erased account is signed out
        if user:
            # Sessions resolve roles from the live store, so they follow the
            # current seed even if the runtime store was rebound (tests,
            # data reload) after the cookie was minted.
            roles = set((town.lookup_user(user["id"]) or {}).get("roles") or user["roles"])
            # REQUIREMENTS.md: a business owner is a resident who has claimed
            # a business, so owners keep every resident ability, and a
            # resident an admin verifies becomes an owner.
            if town.owned_business_ids(user["id"]):
                roles.add("business_owner")
            if "business_owner" in roles:
                roles.add("resident")
            user["roles"] = sorted(roles)
            g.user = user


SESSION_COOKIE_NAME = "session_token"


def current_roles() -> list[str]:
    return list((g.user or {}).get("roles") or [])


def has_role(role: str) -> bool:
    return role in current_roles()


def role_ok(roles: str | list[str]) -> bool:
    """Visitor role is implicit; anything beyond needs the real role."""
    have = set(current_roles())
    want = [roles] if isinstance(roles, str) else roles
    return all(r in have for r in want)


def require_role(
    roles: str | list[str],
    friendly: bool = False,
    not_exempted: bool = True,
    any_of: bool = False,
):
    """Server-side gate: reject without the role, before any work happens.

    Strict: the signed-in account must genuinely hold the listed role(s) —
    ALL of them by default, or ANY of them with ``any_of=True`` (used where
    two distinct account kinds are both legitimate, e.g. /edit). Roles are
    resolved once per request in load_session_user, where a business owner
    also counts as a resident.

    ``friendly=True`` returns an explanatory 403 for signed-in users with the
    wrong role instead of bouncing them to /login. Anonymous visitors always
    get the login redirect (they *can* sign in to gain the role).
    """

    def decorator(fn):
        from functools import wraps

        @wraps(fn)
        def wrapper(*args, **kwargs):
            want = list(roles) if isinstance(roles, (list, tuple)) else [roles]
            check = any if any_of else all
            if not check(has_role(r) for r in want):
                if friendly and g.user:
                    template = ERROR_TEMPLATES.get(request.endpoint) or "error.html"
                    if template == "board_post_form.html":
                        return render_template(
                            template, kinds=BOARD_KINDS, errors=[friendly]
                        ), 403
                    return render_template(
                        template,
                        code=403,
                        title="Not for your account",
                        message=friendly,
                    ), 403
                if g.user:
                    return render_template(
                        "error.html",
                        code=403,
                        title="Not for your account",
                        message="Your account doesn't have the role this action needs.",
                    ), 403
                flash("Sign in with the right role to do that.", "error")
                next_url = request.full_path if request.query_string else request.path
                return redirect(url_for("login", next=next_url))
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def api_require_role(roles: str | list[str]):
    """Same gate for /api/ endpoints (JSON errors, not redirects)."""

    def decorator(fn):
        from functools import wraps

        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not role_ok(roles):
                return jsonify({"ok": False, "error": "forbidden"}), 403
            return fn(*args, **kwargs)

        return wrapper

    return decorator


# ---------------------------------------------------------------------------
# Consent-gated logging helpers
# ---------------------------------------------------------------------------


def log_activity_now(event_type: str, **fields) -> None:
    """Log an activity row only when the current visitor consented."""
    if _consent_ok():
        town.log_activity(
            event_type,
            visitor_id=request.cookies.get("cb_visit") or None,
            user_id=(g.user or {}).get("id"),
            **fields,
        )


def log_search_now(query: str, results_count: int) -> None:
    if _consent_ok():
        town.log_search(
            query,
            visitor_id=request.cookies.get("cb_visit") or None,
            user_id=(g.user or {}).get("id"),
            results_count=results_count,
        )


# ---------------------------------------------------------------------------
# Front door / shared page data
# ---------------------------------------------------------------------------


def _events_webcontext(events: list[dict]) -> list[dict]:
    out = []
    for e in events:
        try:
            s = parse_seed_ts(e["starts"])
            en = parse_seed_ts(e["ends"]) if e.get("ends") else None
        except (ValueError, KeyError, TypeError):
            continue
        venue_name = None
        venue = e.get("venue") or {}
        if venue.get("id"):
            if venue.get("kind") == "place":
                place = next((p for p in town.town.get("places", []) if p.get("id") == venue["id"]), None)
                venue_name = place.get("name") if place else None
            elif venue.get("kind") == "business":
                business = town.businesses.get(venue["id"])
                venue_name = business.get("name") if business else None
        out.append(
            {
                **e,
                "starts_dt": s,
                "ends_dt": en,
                "venue_name": venue_name,
                "venue_is_business": (venue.get("kind") == "business"),
                "organizer_name": _resolve_ref(e.get("organizer")),
                "organizer_is_business": (e.get("organizer") or {}).get("kind") == "business",
            }
        )
    return out


def _resolve_ref(ref) -> str | None:
    """{kind: business|place, id: ...} -> a display name, or the raw text."""
    if not ref:
        return None
    if isinstance(ref, dict):
        rid = ref.get("id")
        if ref.get("kind") == "business" and rid in town.businesses:
            return town.businesses[rid]["name"]
        if ref.get("kind") == "place":
            place = next((p for p in town.town.get("places", []) if p.get("id") == rid), None)
            if place:
                return place["name"]
        return rid
    return ref


# Landing page calendar: one headline + one secondary event per month, by
# season. Ids point at data/seed/events.json; titles are display names
# (Title Case, shortened) for the same seed events.
SEASON_CALENDAR = [
    ("Winter", [
        ("December", ("evt_030", "Bardsley Christmas Market"), ("evt_005", "Community Christmas Dinner")),
        ("January", ("evt_045", "Burns Night Supper"), ("evt_007", "New Year's Day Polar Dip")),
        # Public Skate repeats every Sunday Nov–Mar, so it is on in February too.
        ("February", ("evt_008", "Pond Skate Day"), ("evt_036", "Sunday Public Skate")),
    ]),
    ("Spring", [
        ("March", ("evt_009", "Maple Weekend"), ("evt_047", "Lions Pancake Breakfast")),
        ("April", ("evt_010", "Swan Return Parade"), ("evt_013", "River Cleanup")),
        ("May", ("evt_011", "Antique Row Days"), ("evt_048", "Spring Plant Sale")),
    ]),
    ("Summer", [
        ("June", ("evt_012", "Players Opening Night"), ("evt_049", "Fergie Dance Academy Recital")),
        ("July", ("evt_051", "Canada Day in the Park"), ("evt_052", "A Midsummer Night's Dream")),
        ("August", ("evt_014", "Fergie Highland Gathering"), ("evt_054", "Highland Massed Bands")),
    ]),
    ("Fall", [
        ("September", ("evt_018", "Township Fall Fair"), ("evt_016", "Players Closing Night")),
        ("October", ("evt_023", "Thanksgiving Market"), ("evt_024", "Bardsley Pumpkin Walk")),
        ("November", ("evt_001", "Santa Claus Parade"), ("evt_025", "Remembrance Day Ceremony")),
    ]),
]

ABOUT_THEATRE_SEED = "a summer theatre company that punches above its weight"
ABOUT_THEATRE_COPY = "the Riverside Players, whose summer theatre season is a highlight of the year"


def _calendar_event(ref):
    """(event_id, display title) -> {id, title}, or None if the seed lacks it."""
    event_id, title = ref
    ev = town.get_event(event_id)
    if not ev or (ev.get("moderation_status") or "approved") != "approved":
        return None
    return {"id": event_id, "title": title}


def _season_calendar_cells() -> list[dict]:
    """Flatten SEASON_CALENDAR into one grid, row by row, so months line up
    across the four season columns. `order` regroups by season on narrow screens."""
    cells = []
    for row in range(4):
        for si, (season, months) in enumerate(SEASON_CALENDAR):
            order = si * 4 + row
            if row == 0:
                cells.append({"kind": "season", "name": season, "order": order})
                continue
            month, main, also = months[row - 1]
            cells.append({
                "kind": "month",
                "month": month,
                "main": _calendar_event(main) or {"id": main[0], "title": main[1]},
                "also": _calendar_event(also),
                "order": order,
            })
    return cells


@app.get("/")
def home():
    t = town.town
    summary = (
        (t.get("summary") or "")
        .replace("a fictional small town", "a small town")
        .replace(ABOUT_THEATRE_SEED, ABOUT_THEATRE_COPY)
    )
    facts = [
        {"label": "people", "value": f"{t['population']:,}" if t.get("population") else "—"},
        {"label": "founded", "value": t.get("founded") or "—"},
        {"label": "businesses", "value": len(town.businesses)},
        {"label": "neighbourhoods", "value": len(t.get("neighbourhoods") or [])},
    ]
    return render_template(
        "index.html",
        town_name=t.get("name", "Fergie"),
        about_text=summary,
        facts=facts,
        calendar_cells=_season_calendar_cells(),
        jsonld=to_jsonld_script(website_jsonld(t.get("name", "Fergie"), request.url_root)),
    )


@app.get("/explore")
def explore():
    from app.db import open_now

    q = (request.args.get("q") or "").strip()
    open_count = sum(
        1 for bid in town.businesses
        if open_now(town.get_business(bid)).get("open") is True
    )

    upcoming = _events_webcontext(town.upcoming_events(7))
    if len(upcoming) < 4:
        upcoming = _events_webcontext(town.upcoming_events(30))
    upcoming = upcoming[:4]

    kinds_map = dict(NOTICE_KINDS)
    raw_notices = sorted(
        town.all_notices_sorted(),
        key=lambda n: (1 if n.get("resolved") else 0),
    )[:4]
    notices = [_format_notice(n, kinds_map) for n in raw_notices]

    board_kinds_map = {k: titlecase(label) for k, label in BOARD_KINDS}
    board = [
        {
            **p,
            "author_name": _author_name(p),
            "kind_label": board_kinds_map.get(p.get("kind"), titlecase(str(p.get("kind") or ""))),
            "reply_count": len(town.replies_for(p["id"])),
        }
        for p in town.approved_posts()[:3]
    ]

    news = []
    for story in sorted(
        town.news_stories,
        key=lambda s: s.get("published") or "",
        reverse=True,
    )[:4]:
        outlet = town.news_outlets.get(story.get("outlet_id") or "") or {}
        news.append({
            **story,
            "outlet_name": outlet.get("name") or "Local News",
            "published_nice": nicedate(story.get("published")),
        })

    groups = []
    for grp in sorted(
        town.groups,
        key=lambda g: (0 if g.get("verification") == "verified" else 1, g.get("name") or ""),
    )[:5]:
        meets = grp.get("meets") or {}
        groups.append({
            "name": grp.get("name"),
            "description": grp.get("description"),
            "schedule": meets.get("schedule"),
            "url": grp.get("website") or grp.get("external_url"),
            "verified": grp.get("verification") == "verified",
        })

    return render_template(
        "explore.html",
        q=q,
        categories=town.categories,
        business_count=len(town.businesses),
        open_count=open_count,
        notices=notices,
        events=upcoming,
        board=board,
        news=news,
        groups=groups,
        town_name=town.town.get("name", "Fergie"),
    )


@app.get("/login")
def login():
    if g.user:
        return redirect(url_for("home"))
    return render_template("login.html")


# Failed sign-in attempts per client address: 10 per 15 minutes.
_LOGIN_FAILS: dict[str, list[float]] = {}
_LOGIN_WINDOW = 15 * 60
_LOGIN_MAX_FAILS = 10
# Verified against when a username is unknown, so timing does not leak it.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _login_blocked(key: str) -> bool:
    import time

    now = time.time()
    recent = [t for t in _LOGIN_FAILS.get(key, []) if now - t < _LOGIN_WINDOW]
    _LOGIN_FAILS[key] = recent
    return len(recent) >= _LOGIN_MAX_FAILS


def _login_failed(key: str) -> None:
    import time

    _LOGIN_FAILS.setdefault(key, []).append(time.time())


def _session_response(user: dict, dest: str):
    resp = redirect(dest)
    resp.set_cookie(
        SESSION_COOKIE_NAME,
        _make_session_token(user),
        max_age=60 * 60 * 24 * 14,
        httponly=True,
        samesite="Lax",
        secure=_secure_cookie(),
    )
    return resp


@app.post("/login")
def login_post():
    dest = _safe_next(request.args.get("next"))
    demo = request.form.get("demo", "")
    if not demo and "username" in request.form:
        return _credentials_login(dest)
    uid = DEMO_LOGIN_MAP.get(demo)
    if uid:
        user = town.lookup_user(uid)
        # Only the seed demo accounts may be signed in; runtime users can't
        # be one-click demo-logins.
        if user and user.get("is_demo"):
            resp = _session_response(user, dest)
            log_activity_now("login", action=demo)
            return resp
    flash("Unknown demo account.", "error")
    return redirect(url_for("login"))


def _credentials_login(dest: str):
    key = request.remote_addr or "?"
    username = (request.form.get("username") or "").strip().lower()
    password = request.form.get("password") or ""
    if _login_blocked(key):
        return render_template(
            "login.html",
            error="Too many sign-in attempts. Try again in a few minutes.",
            username=username,
        ), 429
    row = town.find_signup_by_username(username) if username and len(password) <= 128 else None
    stored = (row or {}).get("password_hash") or _DUMMY_HASH
    ok = check_password_hash(stored, password)
    user = town.lookup_user(row["user_id"]) if row and ok else None
    if not user or user.get("account_status") in ("suspended", "erased"):
        _login_failed(key)
        return render_template(
            "login.html",
            error="That username and password don't match.",
            username=username,
        ), 401
    resp = _session_response(user, dest)
    log_activity_now("login", action="password")
    return resp


@app.post("/logout")
def logout():
    resp = redirect(url_for("home"))
    resp.delete_cookie(
        SESSION_COOKIE_NAME, httponly=True, samesite="Lax", secure=_secure_cookie()
    )
    flash("Signed out.", "ok")
    return resp


@app.get("/me")
def me():
    if not g.user:
        return jsonify({"ok": True, "data": {"user": None}})
    return jsonify(
        {
            "ok": True,
            "data": {
                "user": {
                    "id": g.user["id"],
                    "display_name": g.user["display_name"],
                    "roles": g.user.get("roles") or [],
                }
            },
        }
    )


# --- signup -----------------------------------------------------------------


@app.get("/signup")
def signup():
    if g.user:
        return redirect(url_for("home"))
    return render_template("signup.html")


_USERNAME_RE = re.compile(r"^[a-z0-9_-]+$")


@app.post("/signup")
def signup_post():
    display_name = (request.form.get("display_name") or "").strip()
    username = (request.form.get("username") or "").strip().lower()
    password = request.form.get("password") or ""
    neighbourhood = (request.form.get("neighbourhood") or "").strip() or None

    def fail(message: str):
        return render_template(
            "signup.html",
            error=message,
            display_name=display_name,
            username=username,
            neighbourhood=neighbourhood,
        ), 400

    if not display_name:
        return fail("Pick a display name to sign up.")
    if len(display_name) > 60:
        return fail("Display names can be up to 60 characters.")
    if not 3 <= len(username) <= 24 or not _USERNAME_RE.match(username):
        return fail("Usernames are 3 to 24 characters: lowercase letters, numbers, hyphens and underscores.")
    if not 8 <= len(password) <= 128:
        return fail("Passwords are 8 to 128 characters.")
    taken = (
        username.startswith("demo")
        or username in {k.lower() for k in town.users}
        or ("u_" + username) in {k.lower() for k in town.users}
        or town.find_signup_by_username(username)
    )
    if taken:
        return fail("That username is taken. Try another.")

    uid = "u_" + display_name.lower().replace(" ", "-")[:24] + "-" + town.next_id("n").split("_")[1][:6]
    user = town.signup_user(
        uid,
        display_name,
        email="",
        neighbourhood=neighbourhood,
        roles=["resident"],
        username=username,
        password_hash=generate_password_hash(password),
    )
    if not user:
        return fail("That username is taken. Try another.")
    resp = _session_response(user, url_for("home"))
    flash("Welcome to the board. You're signed in as a resident.", "ok")
    return resp


# ---------------------------------------------------------------------------
# Search (HTML + JSON API)
# ---------------------------------------------------------------------------


@app.get("/search")
def search_page():
    q = (request.args.get("q") or "").strip()
    results = search_mod.search(town, q)
    log_search_now(q, results["total"])
    return render_template(
        "search.html",
        q=q,
        results=results,
        categories=town.categories,
    )


@app.get("/api/search")
def api_search():
    q = (request.args.get("q") or "").strip()
    results = search_mod.search(town, q)
    log_search_now(q, results["total"])
    return jsonify({"ok": True, "data": results})


# ---------------------------------------------------------------------------
# Business directory + detail
# ---------------------------------------------------------------------------


_SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to"}


@app.template_filter("titlecase")
def titlecase(text):
    """Title Case for display: capitalise each word's first letter but keep the
    rest as written (so "HVAC", "McKay" and "Farmers'" survive), and leave
    short joining words lowercase unless they come first."""
    if not text:
        return text
    words = str(text).split(" ")
    out = []
    for i, w in enumerate(words):
        if i and w.lower() in _SMALL_WORDS:
            out.append(w.lower())
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


# ---------- display helpers for business pages (plain English, no raw data words) ----------
import re as _re

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


@app.template_filter("daterange")
def daterange(start, end):
    """Two dates as 'Sep 1 – Nov 29, 2026' (the year once when they share it)."""
    if start == end:
        return nicedate(str(end))
    head = f"{_MONTHS[start.month - 1]} {start.day}" + ("" if start.year == end.year else f", {start.year}")
    return f"{head} – {nicedate(str(end))}"


@app.template_filter("nicedate")
def nicedate(value):
    """'2026-11-02' or '2026-09-14T15:19' -> 'Nov 2, 2026'. Anything else is left alone."""
    m = _re.match(r"(\d{4})-(\d{2})-(\d{2})", str(value or ""))
    if not m:
        return value
    y, mo, d = (int(x) for x in m.groups())
    return f"{_MONTHS[mo - 1]} {d}, {y}"


@app.template_filter("monthday")
def monthday(value):
    """'05-01' -> 'May 1' (seasonal open/close dates)."""
    m = _re.match(r"(\d{2})-(\d{2})$", str(value or ""))
    return f"{_MONTHS[int(m.group(1)) - 1]} {int(m.group(2))}" if m else value


def _clock(hhmm: str) -> str:
    h, m = (int(x) for x in hhmm.split(":"))
    if (h, m) in ((0, 0), (24, 0)):
        return "midnight"
    if (h, m) == (12, 0):
        return "noon"
    suffix = "am" if h % 24 < 12 else "pm"
    h12 = h % 12 or 12
    return f"{h12}{':%02d' % m if m else ''} {suffix}"


@app.template_filter("time12")
def time12(value):
    """Every HH:MM in the text becomes a 12-hour time: '07:00' -> '7 am', '17:30' -> '5:30 pm'."""
    return _re.sub(r"\b(\d{1,2}:\d{2})\b", lambda m: _clock(m.group(1)), str(value or ""))


@app.template_filter("phone")
def phone_display(value):
    """'+1-519-555-0102' -> '(519) 555-0102' (North American numbers); others unchanged."""
    digits = _re.sub(r"\D", "", str(value or ""))
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return value


@app.template_filter("domain")
def domain(value):
    """'https://www.bannock-bakehouse.example/menu' -> 'bannock-bakehouse.example'."""
    m = _re.match(r"^[a-z]+://(?:www\.)?([^/?#]+)", str(value or ""), _re.I)
    return m.group(1) if m else value


@app.template_filter("sentence")
def sentence(value):
    """Capitalise the first letter only: 'seed import' -> 'Seed import'."""
    v = str(value or "")
    return v[:1].upper() + v[1:]


_DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def next_opening(business: dict, now=None):
    """'Opens 7 am Tuesday' / 'Opens 7 am tomorrow' / 'Opens 9 am today', looking
    up to two weeks ahead (exceptions and seasons included); None if unknown."""
    from datetime import timedelta
    from app.db import hours_for_date, within_seasonal, _span_bounds, now_tz

    if not business.get("hours") or (business.get("status") or "open") != "open":
        return None
    now = now or now_tz()
    today = now.date()
    for offset in range(0, 15):
        d = today + timedelta(days=offset)
        if not within_seasonal(business, d):
            continue
        starts = [bd[0] for bd in (_span_bounds(d, s) for s in hours_for_date(business, d)) if bd and bd[0] > now]
        if starts:
            when = "today" if offset == 0 else "tomorrow" if offset == 1 else _DAY_NAMES[d.weekday()] if offset < 7 else f"{_DAY_NAMES[d.weekday()]}, {nicedate(d.isoformat())}"
            return f"Opens {_clock(min(starts).strftime('%H:%M'))} {when}"
    return None


def status_detail(open_now: dict, business: dict | None = None) -> str:
    """The short line beside the Open/Closed badge, in plain English."""
    line = (open_now or {}).get("status_line") or ""
    if business is not None and open_now.get("open") is False and not line.startswith("Closed for the season"):
        nxt = next_opening(business)
        if nxt:
            return nxt
    m = _re.search(r"until (\d{1,2}:\d{2})", line)
    if open_now.get("open") and m:
        # A closing time before 6 am is after midnight, so not "today".
        h = int(m.group(1).split(":")[0])
        return f"Until {_clock(m.group(1))}" + ("" if h < 6 else " today")
    m = _re.search(r"opens today at (\d{1,2}:\d{2})", line)
    if m:
        return f"Opens at {_clock(m.group(1))} today"
    m = _re.search(r"closed at (\d{1,2}:\d{2}) today", line)
    if m:
        return f"Closed at {_clock(m.group(1))} today"
    m = _re.search(r"Closed for the season \((\d{2}-\d{2}) to (\d{2}-\d{2})\)", line)
    if m:
        return f"For the season · reopens {monthday(m.group(1))}"
    m = _re.match(r"Closed today \((.+)\)$", line)
    if m:
        return "Closed today" if m.group(1) == "exception" else f"Closed today · {m.group(1)}"
    if line in ("Closed now", "Closed today"):
        return "Closed today" if line == "Closed today" else ""
    return line


# "Know before you go": each attribute as a short phrase with a yes/no mark,
# grouped the way a visitor plans a trip. "unknown" values are left out.
_ATTR_GROUPS = [
    ("Accessibility", ["wheelchair", "toilets_wheelchair", "changing_table"]),
    ("Service Options", ["takeaway", "delivery", "drive_through", "indoor_seating", "outdoor_seating"]),
    ("Food", ["diet", "organic"]),
    ("Planning", ["reservation", "parking", "kid_friendly"]),
    ("Amenities", ["internet_access", "air_conditioning", "second_hand"]),
    ("Pets & Smoking", ["dog", "smoking"]),
]
# key -> {value: (phrase, is_yes)}
_ATTR_PHRASES = {
    "wheelchair": {"yes": ("Wheelchair accessible", True), "limited": ("Limited wheelchair access", True), "no": ("Not wheelchair accessible", False)},
    "toilets_wheelchair": {"yes": ("Accessible washroom", True), "no": ("No accessible washroom", False)},
    "changing_table": {"yes": ("Baby changing table", True), "no": ("No baby changing table", False)},
    "takeaway": {"yes": ("Takeout", True), "only": ("Takeout only", True), "no": ("No takeout", False)},
    "delivery": {"yes": ("Delivery", True), "no": ("No delivery", False)},
    "drive_through": {"yes": ("Drive-through", True), "no": ("No drive-through", False)},
    "indoor_seating": {"yes": ("Indoor seating", True), "no": ("No indoor seating", False)},
    "outdoor_seating": {"patio": ("Patio seating", True), "garden": ("Garden seating", True), "sidewalk": ("Sidewalk seating", True), "yes": ("Outdoor seating", True), "no": ("No outdoor seating", False)},
    "organic": {"yes": ("Organic products", True), "only": ("Organic only", True)},
    "reservation": {"yes": ("Takes reservations", True), "recommended": ("Reservations recommended", True), "required": ("Reservations required", True), "no": ("No reservation needed", True)},
    "parking": {"street_side": ("Street parking", True), "lot": ("Parking lot", True), "customer_lot": ("Customer parking lot", True), "none": ("No parking nearby", False)},
    "kid_friendly": {"yes": ("Good for kids", True), "no": ("Not suited to kids", False)},
    "internet_access": {"wlan": ("Wi-Fi", True), "yes": ("Wi-Fi", True), "no": ("No Wi-Fi", False)},
    "air_conditioning": {"yes": ("Air conditioning", True), "no": ("No air conditioning", False)},
    "second_hand": {"only": ("Second-hand goods only", True), "yes": ("Second-hand goods", True)},
    "dog": {"yes": ("Dogs welcome", True), "leashed": ("Dogs welcome on a leash", True), "outside": ("Dogs welcome outside", True), "no": ("No dogs", False)},
    "smoking": {"no": ("No smoking", False), "outside": ("Smoking outside only", False)},
}
_DIET_LABELS = {"vegetarian": "vegetarian", "vegan": "vegan", "gluten_free": "gluten-free",
                "halal": "halal", "kosher": "kosher", "lactose_free": "lactose-free"}
# Shown first as Overview highlights when they apply.
_HIGHLIGHT_ORDER = ["takeaway", "wheelchair", "toilets_wheelchair", "outdoor_seating", "indoor_seating",
                    "delivery", "diet", "internet_access", "kid_friendly", "dog", "air_conditioning"]


def _attr_items(key, val, attrs):
    """[(phrase, is_yes, note), ...] for one attribute."""
    if val in ("unknown", None, "", []):
        return []
    if key == "diet" and isinstance(val, dict):
        out = []
        for k, v in val.items():
            word = _DIET_LABELS.get(k) or k.replace("_", " ")
            if v == "yes":
                out.append((f"{sentence(word)} options", True, None))
            elif v == "limited":
                out.append((f"Some {word} options", True, None))
            elif v == "only":
                out.append((f"{sentence(word)} only", True, None))
            elif v == "no":
                out.append((f"No {word} options", False, None))
        return out
    if isinstance(val, list):
        return [i for v in val for i in _attr_items(key, v, attrs)]
    if isinstance(val, dict):
        return []
    phrase = _ATTR_PHRASES.get(key, {}).get(str(val))
    if not phrase:
        label = sentence(key.replace("_", " "))
        phrase = (f"{label}: {str(val).replace('_', ' ')}", str(val) != "no")
    note = None
    if key == "wheelchair":
        note = attrs.get("wheelchair_note")
    if key == "outdoor_seating" and phrase[1] and isinstance(attrs.get("outdoor_seating_seasonal"), dict):
        season = attrs["outdoor_seating_seasonal"]
        note = f"{monthday(season.get('open_from'))} to {monthday(season.get('open_to'))}"
    return [(phrase[0], phrase[1], note)]


@app.template_filter("attribute_groups")
def attribute_groups(attrs):
    """[(group title, [(phrase, is_yes, note), ...]), ...] — empty groups dropped."""
    attrs = attrs or {}
    skip = {"attributes_as_of", "attributes_source", "wheelchair_note", "outdoor_seating_seasonal"}
    known = {k for _, keys in _ATTR_GROUPS for k in keys}
    groups = []
    for title, keys in _ATTR_GROUPS:
        items = [i for k in keys if k in attrs for i in _attr_items(k, attrs[k], attrs)]
        items.sort(key=lambda i: not i[1])  # what the place has first, the "no"s last
        if items:
            groups.append((title, items))
    other = [i for k in sorted(attrs) if k not in known and k not in skip for i in _attr_items(k, attrs[k], attrs)]
    if other:
        groups.append(("Other", other))
    return groups


@app.template_filter("attribute_highlights")
def attribute_highlights(attrs, limit=5):
    """A few positive facts for the Overview, e.g. Takeout · Accessible washroom."""
    attrs = attrs or {}
    out = []
    for k in _HIGHLIGHT_ORDER:
        if k in attrs:
            out += [p for p, yes, _ in _attr_items(k, attrs[k], attrs) if yes]
    return out[:limit]


# Field names in the "where the facts come from" table.
_FIELD_LABELS = {"owner_content": "Owner's words", "attributes": "Know before you go", "website": "Website",
                 "social": "Social media", "hours": "Hours", "name": "Name", "address": "Address",
                 "phone": "Phone", "category": "Category", "description": "Description",
                 "booking_url": "Booking link", "hours_note": "Hours note"}


# Source names as a visitor should read them. The data keeps the originals
# ("(fictional)" marks the made-up registry; "seed import" = the starter data).
_SOURCE_LABELS = {
    "Fergie Business Registry (fictional)": "Fergie Business Registry",
    "seed import": "Original listing",
    "verified owner": "Verified owner",
    "admin verification": "Fergie admin",
    "Fergie admin": "Fergie admin",
}


@app.template_filter("source_label")
def source_label(value):
    v = str(value or "")
    head = v.split(" · ", 1)[0]  # owner and admin edits carry "· <account id>": never shown
    return _SOURCE_LABELS.get(v) or _SOURCE_LABELS.get(head) or sentence(head.replace(" (fictional)", ""))


@app.template_filter("source_groups")
def source_groups(provenance):
    """Merge provenance rows that share a source and date:
    [{"source", "as_of", "fields": [labels], "overlay": bool}, ...], newest first."""
    groups = {}
    for p in provenance or []:
        key = (source_label(p.get("source")), p.get("as_of") or "")
        g = groups.setdefault(key, {"source": key[0], "as_of": key[1], "fields": [], "overlay": False})
        g["fields"].append(field_label(p.get("field")))
        g["overlay"] = g["overlay"] or bool(p.get("overlay"))
    return sorted(groups.values(), key=lambda g: g["as_of"], reverse=True)


@app.template_filter("neighbourhood")
def neighbourhood_name(value):
    """'mill-flats' -> 'Mill Flats', using the names in town.json."""
    for n in town.town.get("neighbourhoods") or []:
        if n.get("id") == value:
            return n.get("name") or value
    return titlecase(str(value or "").replace("-", " "))


@app.template_filter("merge_notes")
def merge_notes(notes):
    """Comments with the same words, said by several people, shown once:
    [{"text", "created" (latest), "count", "author", "author_line", "initial"}, ...], newest first."""
    merged = {}
    for n in notes or []:
        key = " ".join(str(n.get("text") or "").split()).lower()
        created = n.get("created") or ""
        uid = n.get("author_user_id") or ""
        user = town.lookup_user(uid) if uid else None
        name = (user or {}).get("display_name") or "Resident"
        m = merged.get(key)
        if m is None:
            merged[key] = {"key": key, "text": n.get("text"), "created": created, "count": 1, "author": name}
        else:
            m["count"] += 1
            if created >= m["created"]:
                m["created"] = created
                m["author"] = name
    out = sorted(merged.values(), key=lambda m: m["created"], reverse=True)
    for m in out:
        m["initial"] = (m["author"][:1] or "?").upper()
        if m["count"] > 1:
            others = m["count"] - 1
            m["author_line"] = f"{m['author']} and {others} {'other' if others == 1 else 'others'}"
        else:
            m["author_line"] = m["author"]
    return out


_SUBCAT_ICONS = {
    "bakery": "bakery",
    "café": "cafe",
    "tea room": "cafe",
    "brewery": "pint",
    "cidery": "pint",
    "pub": "pint",
    "bookshop": "book",
    "library": "book",
    "florist": "flower",
    "music lessons": "music",
    "dance school": "music",
}

_CAT_ICONS = {
    "food-drink": "utensils",
    "shopping": "bag",
    "home-trades": "wrench",
    "health": "health",
    "professional": "briefcase",
    "farms-markets": "sprout",
    "arts-culture": "palette",
    "personal-care": "scissors",
    "lodging-tourism": "bed",
    "community": "community",
    "auto-transport": "car",
    "pets": "paw",
}


@app.template_filter("biz_icon")
def biz_icon(business):
    sub = (business.get("subcategory") or "").strip().lower()
    if sub in _SUBCAT_ICONS:
        return _SUBCAT_ICONS[sub]
    return _CAT_ICONS.get(business.get("category") or "", "bag")


@app.template_filter("field_label")
def field_label(value):
    return _FIELD_LABELS.get(value) or sentence(str(value).replace("_", " "))


_DAY_KEY_NAMES = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
              "fri": "Friday", "sat": "Saturday", "sun": "Sunday"}


@app.template_filter("edit_field")
def edit_field(value):
    """A suggested edit's field as an admin should read it: 'hours.mon' -> 'Monday Hours'."""
    head, _, tail = str(value).partition(".")
    if head == "hours" and tail in _DAY_KEY_NAMES:
        return f"{_DAY_KEY_NAMES[tail]} Hours"
    label = titlecase(field_label(head))
    return f"{label}: {titlecase(tail.replace('_', ' '))}" if tail else label


@app.template_filter("edit_value")
def edit_value(value):
    """A proposed value the way the site shows it: hours spans as '11:30 am to 9 pm',
    no spans as 'Closed', a week of hours day by day. Never raw lists or dicts."""
    if isinstance(value, dict):
        return "; ".join(f"{_DAY_KEY_NAMES.get(k, titlecase(str(k)))} {edit_value(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        if not value:
            return "Closed"
        if all(isinstance(s, (list, tuple)) and len(s) == 2 for s in value):
            return ", ".join(f"{_clock(str(a))} to {_clock(str(b))}" for a, b in value)
        return ", ".join(edit_value(v) for v in value)
    if value is None or value == "":
        return "Left blank"
    return str(value)


DIRECTORY_PAGE_SIZES = (20, 50, 100)


def _int_arg(name: str, default: int) -> int:
    try:
        return int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default


def _page_numbers(page: int, pages: int) -> list:
    """Page buttons to show: all of them when there are few, otherwise the
    first, the last and a window around the current page, with None for '…'."""
    if pages <= 7:
        return list(range(1, pages + 1))
    keep = {1, pages, page - 1, page, page + 1}
    out, last = [], 0
    for n in range(1, pages + 1):
        if n in keep:
            if n - last > 1:
                out.append(None)
            out.append(n)
            last = n
    return out


DIRECTORY_SORTS = {
    "open": "Open first",
    "name": "A to Z",
}


@app.get("/business")
def business_directory():
    q = (request.args.get("q") or "").strip()
    cat = (request.args.get("cat") or "").strip()
    only_open = request.args.get("open") == "1"
    # Search results keep their best-match order unless a sort is picked.
    sort = request.args.get("sort") or ("match" if q else "open")
    if sort not in DIRECTORY_SORTS and not (q and sort == "match"):
        sort = "open"
    if not q and not cat:
        # No search and no category: list the whole town, A to Z.
        businesses = sorted(
            (town.get_business(bid) for bid in town.businesses),
            key=lambda b: b["name"].lower(),
        )
    else:
        businesses = town.search_businesses(q=q, cat=cat)
    # Decorate with open-now for the badges (computed from America/Toronto).
    from app.db import open_now
    for b in businesses:
        b["open_now"] = open_now(b)
    def gone(b):  # no longer trading (e.g. "closed" for good)
        return (b.get("status") or "open") != "open"

    if only_open:
        # Open right now, plus those with no listed hours (they may still be
        # open); the unknowns go after every open one, whatever the sort.
        businesses = [b for b in businesses if b["open_now"].get("open") is not False and not gone(b)]

    def name_key(b):
        return b["name"].lower()

    if sort == "name":
        businesses.sort(key=name_key)
    elif sort == "open":
        # Open now, then unknown hours, then closed; A to Z within each.
        rank = {True: 0, None: 1, False: 2}
        businesses.sort(key=lambda b: (rank[b["open_now"].get("open")], name_key(b)))
    # Stable sorts: businesses no longer trading always go last, and with
    # "Open only" the no-listed-hours ones go after the open ones.
    businesses.sort(key=gone)
    if only_open:
        businesses.sort(key=lambda b: b["open_now"].get("open") is None)
    sort_options = dict(DIRECTORY_SORTS)
    if q:
        sort_options = {"match": "Best match", **sort_options}
    # Paging: 20 a page by default; 50 or 100 on request.
    per = _int_arg("per", DIRECTORY_PAGE_SIZES[0])
    if per not in DIRECTORY_PAGE_SIZES:
        per = DIRECTORY_PAGE_SIZES[0]
    total = len(businesses)
    pages = max(1, -(-total // per))
    page = min(max(1, _int_arg("page", 1)), pages)
    start = (page - 1) * per
    shown = businesses[start:start + per]
    cats_index = town.categories_index()
    active_cat = cats_index.get(cat) if cat else None
    return render_template(
        "business_directory.html",
        q=q,
        cat=cat,
        only_open=only_open,
        sort=sort,
        sort_options=sort_options,
        active_cat=active_cat,
        businesses=shown,
        categories=town.categories,
        total=total,
        page=page,
        pages=pages,
        per=per,
        page_sizes=DIRECTORY_PAGE_SIZES,
        page_numbers=_page_numbers(page, pages),
        first_shown=start + 1 if total else 0,
        last_shown=start + len(shown),
        all_count=len(town.businesses),
    )


def _plus_context(business_id: str) -> dict:
    latest = town.plus_latest(business_id)
    state = latest["status"] if latest and latest["status"] in ("active", "pending") else None
    return {
        "state": state,
        "latest": latest,
        "price": fergie_plus.PRICE_PER_MONTH,
        "benefits": fergie_plus.BENEFITS,
        "owed": fergie_plus.owed(latest, today_local()) if state == "active" else 0,
    }


def _business_context(b: dict) -> dict:
    """Everything the business detail template needs, computed once."""
    from app.db import (
        hours_week_table,
        open_now,
        fact_provenance_rows,
        format_hours_span,
    )

    ov = b.get("_overlay_fields") or {}
    claim = b.get("claim") or {}
    viewer_is_verified_owner = bool(g.user) and town.is_verified_owner(g.user["id"], b["id"])
    viewer_is_admin = has_role("admin")
    viewer_is_resident = has_role("resident") or viewer_is_verified_owner

    claim_status_row = None
    if viewer_is_resident and viewer_is_admin is False and claim.get("status") == "unclaimed":
        claim_status_row = "unclaimed"

    provenance = fact_provenance_rows(b)
    return {
        **b,
        "hours_week": hours_week_table(b),
        "open_now": open_now(b),
        "status_detail": status_detail(open_now(b), b),
        "category_name": (town.categories_index().get(b.get("category")) or {}).get("name"),
        "claim_status": claim.get("status") or "unclaimed",
        "claim_owner_id": claim.get("owner_user_id"),
        "can_claim": viewer_is_resident and claim.get("status") == "unclaimed" and not viewer_is_verified_owner,
        "can_suggest_edit": viewer_is_resident and not viewer_is_verified_owner,
        "viewer_is_verified_owner": viewer_is_verified_owner,
        "comment_block": _comment_block(b["id"]),
        "viewer_is_admin": viewer_is_admin,
        "plus": _plus_context(b["id"]) if (viewer_is_verified_owner or viewer_is_admin) else None,
        "edit_fields": EDITABLE_FIELDS,
        "overlay_fields": ov,
        "provenance": provenance,
        "updates": town.updates_for(b["id"]),
        "deals": town.deals_for(b["id"], b.get("deals")),
        "shoutouts": town.shoutouts_for(b["id"]),
        "comment_replies": town.comment_replies_for(b["id"]),
        "price_level_symbols": (b.get("price_level") or ""),
        "map_link": (
            "https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=17/{lat}/{lon}".format(
                lat=b["geo"]["lat"], lon=b["geo"]["lon"]
            )
            if b.get("geo")
            else None
        ),
    }


def _display_value(value: str) -> str:
    """Overlay/list values are stored as JSON text — show them plainly."""
    if isinstance(value, str) and value[:1] == "[":
        try:
            return ", ".join(str(v) for v in json.loads(value))
        except (ValueError, json.JSONDecodeError):
            return value
    return value


@app.get("/business/<business_id>")
def business_detail(business_id: str):
    b = town.get_business(business_id)
    if not b:
        abort(404)
    ctx = _business_context(b)
    # JSON-stored overlay values (e.g. an edited list field) read plainly.
    ctx = {
        **ctx,
        "overlay_display": {
            f: _display_value(r["value"]) for f, r in ctx.get("_overlay_fields", {}).items()
        },
    }
    return render_template(
        "business_detail.html",
        b=ctx,
        categories=town.categories,
        jsonld=to_jsonld_script(business_jsonld(ctx, request.base_url)),
    )


# --------------------------- ------------------------------------------------
# Events / notices
# ---------------------------------------------------------------------------


@app.get("/events")
def events_page():
    evs = _events_webcontext(town.events_on_or_after(today_local()))
    is_admin = has_role("admin")
    mod = [(e, (e.get("moderation_status") or "approved") if is_admin else None) for e in evs]
    events_payload = []
    for e, m in mod:
        dt = e.get("starts_dt")
        if not dt:
            continue
        end = e.get("ends_dt")
        events_payload.append({
            "id": e["id"],
            "title": e["title"],
            "date": dt.strftime("%Y-%m-%d"),
            "start_time": dt.strftime("%I:%M %p").lstrip("0"),
            "end_time": end.strftime("%I:%M %p").lstrip("0") if end else "",
            "venue": e.get("venue_name") or e.get("location_text") or "",
            "is_free": bool(e.get("is_free")),
            "description": (e.get("description") or "")[:160],
            "mod": m,
        })
    return render_template(
        "events.html",
        events=evs,
        moderation=mod,
        events_payload=events_payload,
        today_iso=today_local().isoformat(),
    )


@app.get("/events/<event_id>")
def event_detail(event_id: str):
    e = town.get_event(event_id, include_hidden=has_role("admin"))
    if not e:
        abort(404)
    ctx = _events_webcontext([e])[0]
    return render_template(
        "event_detail.html",
        e=ctx,
        jsonld=to_jsonld_script(event_jsonld(ctx, request.base_url)),
    )


NOTICE_KINDS = [
    ("road_closure", "Road Closure"),
    ("water_main_break", "Water Main Break"),
    ("power_outage", "Power Outage"),
    ("boil_water", "Boil Water"),
    ("tree_down", "Tree Down"),
    ("snow_clearing", "Snow Clearing"),
    ("garbage_schedule", "Garbage Schedule"),
]

NOTICE_SORTS = {
    "newest": "Newest",
    "urgent": "Most urgent",
}

_NOTICE_SEVERITY_LABELS = {
    "full": "Full",
    "major": "Major",
    "multi-block": "Multi-Block",
    "block": "Block",
    "moderate": "Moderate",
    "partial": "Partial",
    "lane": "Single Lane",
    "advisory": "Advisory",
    "parking_ban": "Parking Ban",
    "limb": "Limb",
    "localized": "Localized",
    "minor": "Minor",
    "routine": "Routine",
    "info": "Info",
}

_NOTICE_SEVERITY_RANK = {
    "full": 0, "major": 0, "multi-block": 0, "block": 0,
    "moderate": 1, "partial": 1, "lane": 1, "advisory": 1, "parking_ban": 1,
    "limb": 2, "localized": 2, "minor": 2, "routine": 3, "info": 3,
}


@app.template_filter("nicedatetime")
def _nicedatetime(value) -> str:
    """'2026-11-17T09:00' -> 'Nov 17, 2026, 9 am'."""
    s = str(value or "")
    date_part = nicedate(s)
    m = _re.search(r"T(\d{1,2}:\d{2})", s)
    if m:
        return f"{date_part}, {_clock(m.group(1))}"
    return str(date_part)


def _format_notice(n: dict, kinds_map: dict) -> dict:
    kind = n.get("kind") or ""
    kind_label = kinds_map.get(kind) or titlecase(kind.replace("_", " "))
    street = titlecase(n.get("street") or "") if n.get("street") else ""
    area = neighbourhood_name(n.get("neighbourhood")) if n.get("neighbourhood") else ""
    sev = n.get("severity") or "info"
    sev_label = _NOTICE_SEVERITY_LABELS.get(sev) or titlecase(sev.replace("_", " ").replace("-", " "))
    return {
        **n,
        "title": street or kind_label,
        "kind_label": kind_label,
        "street_label": street,
        "area_label": area,
        "severity_label": sev_label,
        "is_active": not n.get("resolved"),
        "is_alert": sev in ("full", "major", "block", "multi-block"),
        "issued_nice": _nicedatetime(n.get("issued")),
        "expires_nice": _nicedatetime(n.get("expires")) if n.get("expires") else "",
        "resolved_nice": _nicedatetime(n.get("resolved")) if n.get("resolved") else "",
        "source_clean": source_label(n.get("source") or "Town of Fergie"),
    }


def _notice_match_rank(n: dict, q_lower: str, terms: list[str]):
    """Rank a notice for keyword search: street/kind/area hits first, then text."""
    head = " ".join([
        n.get("street_label") or "",
        n.get("area_label") or "",
        n.get("kind_label") or "",
        n.get("severity_label") or "",
    ]).lower()
    body = (n.get("text") or "").lower()
    combined = head + "\n" + body
    if not all(t in combined for t in terms):
        return None
    if q_lower in head:
        return 0
    if all(t in head for t in terms):
        return 1
    if any(t in head for t in terms):
        return 2
    return 3


@app.get("/notices")
def notices_page():
    q = (request.args.get("q") or "").strip()
    kind = (request.args.get("kind") or "").strip()
    only_active = request.args.get("active") == "1"
    kinds_map = dict(NOTICE_KINDS)
    all_raw = town.all_notices_sorted()
    for n in all_raw:
        k = n.get("kind") or ""
        if k and k not in kinds_map:
            kinds_map[k] = titlecase(k.replace("_", " "))
    if kind not in kinds_map:
        kind = ""

    sort = request.args.get("sort") or ("match" if q else "newest")
    if sort not in NOTICE_SORTS and not (q and sort == "match"):
        sort = "newest"

    all_formatted = [_format_notice(n, kinds_map) for n in all_raw]
    all_count = len(all_formatted)
    notices = [n for n in all_formatted if not kind or n.get("kind") == kind]
    if only_active:
        notices = [n for n in notices if n["is_active"]]

    ranks = {}
    if q:
        q_lower = q.lower()
        terms = q_lower.split()
        matched = []
        for n in notices:
            r = _notice_match_rank(n, q_lower, terms)
            if r is not None:
                ranks[n["id"]] = r
                matched.append(n)
        notices = matched

    # Default order from town.all_notices_sorted() is newest first; keep as tie-breaker.
    if sort == "match" and q:
        notices.sort(key=lambda n: ranks.get(n["id"], 9))
    elif sort == "urgent":
        notices.sort(key=lambda n: (
            0 if n["is_active"] else 1,
            _NOTICE_SEVERITY_RANK.get(n.get("severity") or "", 4),
        ))

    sort_options = dict(NOTICE_SORTS)
    if q:
        sort_options = {"match": "Best match", **sort_options}

    per = _int_arg("per", DIRECTORY_PAGE_SIZES[0])
    if per not in DIRECTORY_PAGE_SIZES:
        per = DIRECTORY_PAGE_SIZES[0]
    total = len(notices)
    pages = max(1, -(-total // per))
    page = min(max(1, _int_arg("page", 1)), pages)
    start = (page - 1) * per
    shown = notices[start:start + per]

    present_kinds = {n.get("kind") for n in all_raw}
    kind_chips = [
        {"id": k, "name": label}
        for k, label in kinds_map.items()
        if k in present_kinds
    ]
    return render_template(
        "notices.html",
        notices=shown,
        q=q,
        kind=kind,
        only_active=only_active,
        active_kind=kinds_map.get(kind) if kind else None,
        kinds=kind_chips,
        all_count=all_count,
        total=total,
        sort=sort,
        sort_options=sort_options,
        page=page,
        pages=pages,
        per=per,
        page_sizes=DIRECTORY_PAGE_SIZES,
        page_numbers=_page_numbers(page, pages),
    )


@app.get("/notices/<notice_id>")
def notice_detail(notice_id: str):
    raw = town.get_notice(notice_id)
    if not raw:
        abort(404)
    kinds_map = dict(NOTICE_KINDS)
    n = _format_notice(raw, kinds_map)
    return render_template("notice_detail.html", n=n)


# ---------------------------------------------------------------------------
# Board (C4: post, review queue, share links)
# ---------------------------------------------------------------------------


BOARD_SORTS = {
    "newest": "Newest",
    "replies": "Most replies",
}


def _board_match_rank(post: dict, q_lower: str, terms: list[str]):
    """Rank a post for a title+body keyword search: title hits first, then body."""
    title = (post.get("title") or "").lower()
    body = (post.get("body") or "").lower()
    combined = title + "\n" + body
    if not all(t in combined for t in terms):
        return None
    if q_lower in title:
        return 0
    if all(t in title for t in terms):
        return 1
    if any(t in title for t in terms):
        return 2
    return 3


@app.get("/board")
def board_page():
    q = (request.args.get("q") or "").strip()
    kind = (request.args.get("kind") or "").strip()
    kinds_map = {k: titlecase(label) for k, label in BOARD_KINDS}
    if kind not in kinds_map:
        kind = ""
    sort = request.args.get("sort") or ("match" if q else "newest")
    if sort not in BOARD_SORTS and not (q and sort == "match"):
        sort = "newest"

    all_approved = [p for p in town.approved_posts() if p.get("status") == "approved"]
    all_count = len(all_approved)
    posts = [p for p in all_approved if not kind or p.get("kind") == kind]

    ranks = {}
    if q:
        q_lower = q.lower()
        terms = q_lower.split()
        matched = []
        for p in posts:
            r = _board_match_rank(p, q_lower, terms)
            if r is not None:
                ranks[p["id"]] = r
                matched.append(p)
        posts = matched

    # Default order from town.approved_posts() is newest first; keep it as tie-breaker.
    if sort == "match" and q:
        posts.sort(key=lambda p: ranks.get(p["id"], 9))
    elif sort == "replies":
        posts.sort(key=lambda p: -(p.get("reply_count") or 0))

    sort_options = dict(BOARD_SORTS)
    if q:
        sort_options = {"match": "Best match", **sort_options}

    per = _int_arg("per", DIRECTORY_PAGE_SIZES[0])
    if per not in DIRECTORY_PAGE_SIZES:
        per = DIRECTORY_PAGE_SIZES[0]
    total = len(posts)
    pages = max(1, -(-total // per))
    page = min(max(1, _int_arg("page", 1)), pages)
    start = (page - 1) * per
    shown = posts[start:start + per]

    mine = []
    if g.user:
        mine = [
            p for p in town.posts_by_author(g.user["id"])
            if p.get("status") != "approved"
        ]
    context_posts = [
        {
            **p,
            "author_name": _author_name(p),
            "kind_label": kinds_map.get(p.get("kind"), titlecase(str(p.get("kind") or ""))),
        }
        for p in shown
    ]
    kind_counts = {}
    for p in all_approved:
        k = p.get("kind") or ""
        kind_counts[k] = kind_counts.get(k, 0) + 1
    kind_chips = [{"id": k, "name": kinds_map[k], "count": kind_counts.get(k, 0)} for k, _ in BOARD_KINDS]
    return render_template(
        "board.html",
        posts=context_posts,
        mine=mine,
        q=q,
        kind=kind,
        active_kind=kinds_map.get(kind) if kind else None,
        kinds=kind_chips,
        all_count=all_count,
        total=total,
        sort=sort,
        sort_options=sort_options,
        page=page,
        pages=pages,
        per=per,
        page_sizes=DIRECTORY_PAGE_SIZES,
        page_numbers=_page_numbers(page, pages),
    )


def _author_name(post: dict) -> str:
    uid = post.get("author_user_id") or post.get("posting_as")
    user = town.lookup_user(uid) if uid else None
    return (user or {}).get("display_name") or "A neighbour"


def _post_links(post: dict) -> list[dict]:
    """Turn a post's links into {kind, label, href, external}. Seed links name
    an event, business, notice or place; links typed by a resident are web
    addresses, and only http(s) ones are shown."""
    out = []
    for link in post.get("links") or []:
        if isinstance(link, str):
            url = link.strip()
            if url.lower().startswith(("http://", "https://")):
                out.append({"kind": "Link", "label": url, "href": url, "external": True})
            continue
        if not isinstance(link, dict):
            continue
        kind, lid = link.get("kind"), str(link.get("id") or "")
        if kind == "event" and (e := town.get_event(lid)):
            out.append({"kind": "Event", "label": e.get("title") or e.get("name"), "href": f"/events/{lid}", "external": False})
        elif kind == "business" and (b := town.get_business(lid)):
            out.append({"kind": "Business", "label": b.get("name"), "href": f"/business/{lid}", "external": False})
        elif kind == "notice" and (n := town.get_notice(lid)):
            out.append({"kind": "Town Notice", "label": n.get("title"), "href": f"/notices/{lid}", "external": False})
        elif kind == "place":
            place = next((p for p in (town.town or {}).get("places") or [] if p.get("id") == lid), None)
            geo = (place or {}).get("geo") or {}
            if place and geo.get("lat") is not None:
                out.append({"kind": "Place", "label": place.get("name"), "external": True,
                            "href": f"https://www.openstreetmap.org/?mlat={geo['lat']}&mlon={geo['lon']}#map=17/{geo['lat']}/{geo['lon']}"})
    return [l for l in out if l["label"]]


@app.get("/board/<post_id>")
def board_post_page(post_id: str):
    post = town.get_post(post_id)
    if not post:
        abort(404)
    if post.get("status") != "approved":
        # Unapproved posts are visible only to their author and admins.
        uid = (g.user or {}).get("id")
        if uid != post.get("author_user_id") and not has_role("admin"):
            abort(404)
    replies = town.replies_for(post_id)
    reply_by_id = {r["id"]: r for r in replies}
    children: dict = {}
    roots = []
    for r in replies:
        parent = r.get("parent_reply_id")
        if parent and parent in reply_by_id:
            children.setdefault(parent, []).append(r)
        else:
            roots.append(r)
    mine_pending = (
        g.user and post.get("author_user_id") == g.user["id"] and post.get("status") == "pending"
    )
    kinds_map = {k: titlecase(label) for k, label in BOARD_KINDS}
    author_name = _author_name(post)
    post_ctx = {
        **post,
        "author_name": author_name,
        "kind_label": kinds_map.get(post.get("kind"), titlecase(str(post.get("kind") or "").replace("_", " "))),
        "link_items": _post_links(post),
    }
    post_jsonld = (
        to_jsonld_script(board_post_jsonld(post_ctx, request.base_url, author_name=author_name))
        if post.get("status") == "approved"
        else None
    )
    return render_template(
        "board_post.html",
        post=post_ctx,
        reply_tree=roots,
        reply_children=children,
        reply_author={rid: _author_name(r) for rid, r in reply_by_id.items()},
        jsonld=post_jsonld,
        mine_pending=mine_pending,
        my_reports=town.reported_reply_ids((g.user or {}).get("id"), post_id),
        can_report=_can_report(),
        report_reasons=REPORT_REASONS,
    )


# -- reporting a reply ----------------------------------------------------------
# Any signed-in resident can report a reply once. Reports gather on one queue
# item for the admin. A reply is hidden until an admin decides once three
# different people report it, or at once when someone says it exposes
# personal information: a wrong hide for an hour costs less than a phone
# number left up overnight.

REPORT_REASONS = [
    ("spam", "Spam", "Ads, scams or junk"),
    ("off_topic", "Off Topic", "Not about this post"),
    ("unkind", "Unkind", "Rude, hurtful or a personal attack"),
    ("personal_info", "Personal Info", "Someone's phone, address or private details. Hidden right away."),
    ("wrong_info", "Wrong Info", "Something that isn't true"),
]
REPORT_HIDE_AFTER = 3
REPORT_HIDE_NOW = {"personal_info"}


def _can_report() -> bool:
    """Residents report; admins remove directly instead."""
    return bool(g.user) and has_role("resident") and not has_role("admin")


@app.template_filter("report_reasons")
def report_reasons_label(reasons) -> str:
    """{"unkind": 2, "spam": 1} as "Unkind (2), Spam (1)"."""
    names = {value: label for value, label, _ in REPORT_REASONS}
    if isinstance(reasons, dict):
        items = sorted(reasons.items(), key=lambda kv: -int(kv[1] or 0))
        return ", ".join(f"{names.get(k, titlecase(k.replace('_', ' ')))} ({v})" for k, v in items)
    if isinstance(reasons, (list, tuple)):
        return ", ".join(names.get(k, titlecase(str(k).replace("_", " "))) for k in reasons)
    return ""


def _reportable_reply(post_id: str, reply_id: str) -> dict:
    """The reply if it is up on an approved post, else 404."""
    post = town.get_post(post_id)
    reply = town.reply_detail(reply_id)
    if (not post or post.get("status") != "approved" or not reply
            or reply["post_id"] != post_id or reply["status"] not in ("approved", "visible")):
        abort(404)
    return reply


@app.get("/board/<post_id>/replies/<reply_id>/report")
@require_role("resident", friendly="Only resident accounts can report replies.")
def board_reply_report_form(post_id: str, reply_id: str):
    """Report form without JavaScript; with it, the post page opens a dialog."""
    reply = _reportable_reply(post_id, reply_id)
    return render_template(
        "report_reply.html",
        post=town.get_post(post_id),
        reply=reply,
        reply_author=_author_name(reply),
        report_reasons=REPORT_REASONS,
        already=reply_id in town.reported_reply_ids(g.user["id"], post_id),
    )


@app.post("/board/<post_id>/replies/<reply_id>/report")
@require_role("resident", friendly="Only resident accounts can report replies.")
def board_reply_report(post_id: str, reply_id: str):
    reply = _reportable_reply(post_id, reply_id)
    back = url_for("board_post_page", post_id=post_id) + "#replies"
    if reply.get("author_user_id") == g.user["id"]:
        flash("You can't report your own reply.", "error")
        return redirect(back)
    reason = request.form.get("reason") or ""
    if reason not in {value for value, _, _ in REPORT_REASONS}:
        flash("Pick a reason for the report.", "error")
        return redirect(back)
    result = town.report_reply(reply, g.user["id"], reason,
                               hide_after=REPORT_HIDE_AFTER, hide_now=REPORT_HIDE_NOW)
    if result["duplicate"]:
        flash("You've already reported this reply. A moderator will look at it.", "ok")
    elif result["hidden"]:
        flash("Thanks. The reply is hidden until a moderator reviews it.", "ok")
    else:
        flash("Thanks. A moderator will look at this reply.", "ok")
    return redirect(back)


@app.get("/board/post")
@require_role("resident")
def board_post_form():
    return render_template("board_post_form.html", kinds=BOARD_KINDS)


@app.post("/board/post")
@require_role("resident", friendly="Only resident accounts can post to the board.")
def board_post_submit():
    kind = request.form.get("kind") or "general"
    title = (request.form.get("title") or "").strip()
    body = (request.form.get("body") or "").strip()
    neighbourhood = (request.form.get("neighbourhood") or "").strip() or None

    errors = []
    if kind not in dict(BOARD_KINDS):
        errors.append("Pick a valid kind.")
    if not title:
        errors.append("Give the post a title.")
    if not body:
        errors.append("Write some text for the post.")
    if errors:
        return render_template("board_post_form.html", kinds=BOARD_KINDS, errors=errors, form=request.form), 400

    post_id = town.create_board_post(
        author_user_id=g.user["id"],
        kind=kind,
        title=title[:200],
        body=body[:2000],
        neighbourhood=neighbourhood,
        links=[l for l in request.form.get("links", "").split(",") if l.strip()][:3],
    )
    town.add_queue_item(
        kind="post",
        target_id=post_id,
        submitted_by=g.user["id"],
        note=f"Board post: {title[:80]}",
        payload={"kind": kind, "title": title[:200], "body-snippet": body[:120]},
    )
    flash("Posted. Your post is awaiting review by a moderator.", "ok")
    return redirect(url_for("board_page"))


@app.post("/board/<post_id>/reply")
@require_role("resident", friendly="Only resident accounts can reply to posts.")
def board_reply_submit(post_id: str):
    post = town.get_post(post_id)
    if not post:
        abort(404)
    if post.get("status") != "approved":
        abort(400)
    text = (request.form.get("text") or "").strip()
    if not text:
        flash("Write something to reply.", "error")
        return redirect(url_for("board_post_page", post_id=post_id))
    parent_id = request.form.get("parent_reply_id") or None
    depth = 1
    if parent_id:
        parent = next((r for r in town.replies_for(post_id) if r["id"] == parent_id), None)
        if not parent or (parent.get("depth") or 1) >= 2:
            flash("Replies can only go two levels deep.", "error")
            return redirect(url_for("board_post_page", post_id=post_id))
        depth = parent["depth"] + 1
    reply_id = town.create_reply(
        post_id=post_id,
        author_user_id=g.user["id"],
        text=text[:1000],
        parent_reply_id=parent_id,
        depth=depth,
    )
    town.add_queue_item(
        kind="reply",
        target_id=reply_id,
        business_id=None,
        submitted_by=g.user["id"],
        note=f"Reply on “{((town.get_post(post_id) or {}).get('title') or 'a board post')[:80]}”",
        payload={"post_id": post_id, "text-snippet": text[:120]},
    )
    flash("Reply sent. It'll appear once a moderator approves it.", "ok")
    return redirect(url_for("board_post_page", post_id=post_id))


# ---------------------------------------------------------------------------
# Claim / edit / queue (C3 + C5)
# ---------------------------------------------------------------------------


@app.context_processor
def _inject_owner_links():
    if not g.user:
        return {"owner_businesses": []}
    ids = town.owned_business_ids(g.user["id"])
    return {
        "owner_businesses": [
            {"id": bid, "name": (town.businesses.get(bid) or {}).get("name") or bid}
            for bid in ids
            if bid in town.businesses
        ]
    }


def _is_verified_owner(business_id: str) -> bool:
    return bool(g.user) and town.is_verified_owner(g.user["id"], business_id)


def _can_manage(business_id: str) -> bool:
    """Its verified owner, or an admin (who can edit anything)."""
    return has_role("admin") or _is_verified_owner(business_id)


@app.post("/business/<business_id>/update")
@require_role(["resident", "business_owner", "admin"], any_of=True)
def business_update_submit(business_id: str):
    if not town.get_business(business_id):
        abort(404)
    if not _can_manage(business_id):
        return render_template("error.html", code=403, message="Only the verified owner or an admin can post updates for this business."), 403
    text = (request.form.get("text") or "").strip()
    if not text or len(text) > 1000:
        flash("Update must be between 1 and 1,000 characters.", "error")
        return redirect(url_for("business_detail", business_id=business_id) + "#manage")
    town.create_business_update(business_id, g.user["id"], text)
    flash("Update posted live.", "ok")
    return redirect(url_for("business_detail", business_id=business_id) + "#updates")


@app.post("/business/<business_id>/deal")
@require_role(["resident", "business_owner", "admin"], any_of=True)
def business_deal_submit(business_id: str):
    if not town.get_business(business_id):
        abort(404)
    if not _can_manage(business_id):
        return render_template("error.html", code=403, message="Only the verified owner or an admin can add deals for this business."), 403
    text = (request.form.get("text") or "").strip()
    starts = (request.form.get("starts") or "").strip()
    ends = (request.form.get("ends") or "").strip()
    if not text or len(text) > 300:
        flash("Deal description must be between 1 and 300 characters.", "error")
        return redirect(url_for("business_detail", business_id=business_id) + "#manage")
    town.create_business_deal(business_id, g.user["id"], text, starts=starts, ends=ends)
    flash("Deal added live.", "ok")
    return redirect(url_for("business_detail", business_id=business_id) + "#overview")


@app.post("/business/<business_id>/comment/reply")
@require_role(["resident", "business_owner", "admin"], any_of=True)
def business_comment_reply_submit(business_id: str):
    if not town.get_business(business_id):
        abort(404)
    if not _can_manage(business_id):
        return render_template("error.html", code=403, message="Only the verified owner or an admin can reply to comments on this business."), 403
    comment_key = (request.form.get("comment_key") or "").strip()
    text = (request.form.get("text") or "").strip()
    if not comment_key or not text or len(text) > 600:
        flash("Reply must be between 1 and 600 characters.", "error")
        return redirect(url_for("business_detail", business_id=business_id) + "#comments")
    town.create_business_comment_reply(business_id, comment_key, g.user["id"], text)
    flash("Reply posted live.", "ok")
    return redirect(url_for("business_detail", business_id=business_id) + "#comments")


def _comment_block(business_id: str) -> "str | None":
    """Why the signed-in person can't comment here, or None if they can.
    Seed rule: one per person per business, and never for your own."""
    if not g.user:
        return None
    if town.is_business_insider(g.user["id"], business_id):
        return "You can't comment on your own business."
    if town.has_commented(g.user["id"], business_id):
        return "You've already commented on this business."
    return None


@app.post("/business/<business_id>/comment")
@require_role("resident", friendly="Only resident accounts can comment on businesses.")
def business_comment_submit(business_id: str):
    business = town.get_business(business_id)
    if not business:
        abort(404)
    back = url_for("business_detail", business_id=business_id) + "#comments"
    block = _comment_block(business_id)
    if block:
        flash(block, "error")
        return redirect(back)
    text = (request.form.get("text") or "").strip()
    if not text or len(text) > 600:
        flash("Comment must be between 1 and 600 characters.", "error")
        return redirect(back)
    cid = town.create_business_comment(
        business_id=business_id,
        author_user_id=g.user["id"],
        text=text,
        status="pending",
    )
    town.add_queue_item(
        kind="comment",
        target_id=cid,
        business_id=business_id,
        submitted_by=g.user["id"],
        note=text[:140],
        payload={"text": text},
    )
    flash("Comment submitted. An admin will review it before it appears.", "ok")
    return redirect(url_for("business_detail", business_id=business_id) + "#comments")


@app.post("/claim/<business_id>")
@require_role("resident", friendly="Only resident accounts can claim a business.")
def claim_business(business_id: str):
    business = town.get_business(business_id)
    if not business:
        abort(404)
    claim = business.get("claim") or {}
    if claim.get("status") not in (None, "unclaimed"):
        flash("This business is already claimed.", "error")
        return redirect(url_for("business_detail", business_id=business_id))
    note = (request.form.get("note") or "").strip()
    claim_id = town.create_claim(
        business_id=business_id,
        user_id=g.user["id"],
        note=note[:500],
    )
    town.add_queue_item(
        kind="claim",
        target_id=claim_id,
        business_id=business_id,
        submitted_by=g.user["id"],
        note=note[:200] or f"Claim of {business['name']}",
        payload={"claim_id": claim_id},
    )
    flash("Claim sent. An admin will check you're the owner, then flip the verified switch.", "ok")
    return redirect(url_for("business_detail", business_id=business_id))


def _apply_edit_fields(business_id: str, fields: dict, user_id: str, source: str | None = None) -> list[dict]:
    """Apply a dict of dotted-field -> value; only known, existing fields.

    Delegates to Town.apply_verified_owner_edit, which writes provenanced
    overlay rows and invalidates the per-business overlay cache (so the edit
    is live on the very next read).
    """
    allowed_roots = {ef[0].split(".")[0] for ef in EDITABLE_FIELDS}
    allowed = {f: v for f, v in fields.items() if f.split(".")[0] in allowed_roots}
    if not allowed:
        return []
    return town.apply_verified_owner_edit(business_id, user_id, allowed, source=source)


_SAVED_NAMES = {"owner_content.text": "From the Owner", "address.street": "Street Address",
                "hours_note": "Hours Note", "booking_url": "Booking Link"}


def _dotted_get(obj, dotted: str):
    for part in dotted.split("."):
        obj = obj.get(part) if isinstance(obj, dict) else None
    return obj


@app.post("/edit/<business_id>")
@require_role(
    ["resident", "business_owner", "admin"],
    friendly="Only residents or verified business owners can suggest edits.",
    any_of=True,
)
def edit_business(business_id: str):
    business = town.get_business(business_id)
    if not business:
        abort(404)

    # Accept field/new_value pairs from the form (multiple fields allowed).
    # A field may arrive as field_<name>=<value>, new_value_<name>=<value>,
    # or both; the first non-empty of the two wins.
    fields = {}
    candidates: dict[str, list[str]] = {}
    for key in request.form:
        if key.startswith("new_value_"):
            f = key[len("new_value_"):]
            candidates.setdefault(f, []).insert(0, request.form.get(key))
        elif key.startswith("field_"):
            f = key[6:]
            candidates.setdefault(f, []).append(request.form.get(key))
    for f, values in candidates.items():
        value = next((v for v in values if v not in (None, "")), None)
        if value is not None:
            fields[f] = value
    if not fields:
        f = (request.form.get("field") or "").strip()
        v = (request.form.get("new_value") or "").strip()
        if f and v:
            fields[f] = v

    note = (request.form.get("note") or "").strip()
    is_owner = _can_manage(business_id)
    if not fields and (is_owner or not note):
        return render_template("business_detail.html", b=_business_context(business),
                               categories=town.categories, edit_error="Nothing to change."), 400

    # A verified owner's edits to their OWN business go LIVE now (also
    # recognises legacy seed business_roles; still own-business only).
    if is_owner:
        # C3: a verified owner's edits to their own business go LIVE now.
        # The Edit Page form sends every field; only the ones that changed
        # are written, so untouched facts keep their original source.
        fields = {f: v for f, v in fields.items() if str(v).strip() != str(_dotted_get(business, f) or "").strip()}
        if not fields:
            flash("Nothing changed.", "ok")
            return redirect(url_for("business_detail", business_id=business_id))
        written = _apply_edit_fields(business_id, fields, g.user["id"],
                                     source=None if _is_verified_owner(business_id) else "Fergie admin")
        log_activity_now(event_type="business_edit_live", business_id=business_id)
        names = [_SAVED_NAMES.get(w["field"]) or edit_field(w["field"]) for w in written]
        flash("Saved. Live on your page now: " + ", ".join(names) + ".", "ok")
        return redirect(url_for("business_detail", business_id=business_id))

    # Everyone else: queue a suggestion for an admin to review.
    edit_id = town.create_suggested_edit(
        business_id=business_id,
        submitted_by=g.user["id"],
        fields=fields,
        note=(request.form.get("note") or "").strip()[:300],
    )
    town.add_queue_item(
        kind="edit",
        target_id=edit_id,
        business_id=business_id,
        submitted_by=g.user["id"],
        note=(request.form.get("note") or "")[:200] or f"Suggested edit to {business['name']}",
        payload={"edit_id": edit_id, "fields": fields},
    )
    flash("Edit suggested. An admin will review it before it changes the page.", "ok")
    return redirect(url_for("business_detail", business_id=business_id))


def _author_display(uid: str) -> str:
    user = town.lookup_user(uid)
    return (user or {}).get("display_name") or uid


def _queue_post_id(item: dict) -> str | None:
    """The board post a queue item is about, for its View Post link."""
    kind, target = item.get("kind"), item.get("target_id") or ""
    if kind == "post":
        return target
    if kind in ("reply", "reported_reply"):
        return ((item.get("payload") or {}).get("post_id")
                or (town.find_reply(target) or {}).get("post_id"))
    return None


def _reply_hidden(reply_id: str | None) -> bool:
    reply = town.reply_detail(reply_id) if reply_id else None
    return bool(reply) and reply["status"] == "hidden_pending_review"


def _decorated_queue_items() -> list[dict]:
    items = town.pending_queue_items()
    return [
        {
            **it,
            "submitted_by_name": _author_display(it.get("submitted_by") or ""),
            "business_name": (town.businesses.get(it.get("business_id")) or {}).get("name"),
            "post_id": _queue_post_id(it),
            "group": QUEUE_GROUPS.get(it.get("kind"), it.get("kind")),
            "user_from_token": None,
            "reply_hidden": it.get("kind") == "reported_reply" and _reply_hidden(it.get("target_id")),
        }
        for it in items
    ]


@app.get("/queue")
@require_role("admin", friendly="The review queue is for admin accounts only.")
def queue_page():
    return render_template("queue.html", items=_decorated_queue_items())


@app.post("/queue/<queue_id>/<decision>")
@require_role("admin")
def queue_decide(queue_id: str, decision: str):
    if decision not in ("approve", "reject"):
        abort(400)
    dest = url_for("admin_stub") if request.form.get("next") == "/admin" else url_for("queue_page")
    item = town.get_queue_item(queue_id)
    if not item:
        abort(404)
    status = "approved" if decision == "approve" else "rejected"
    updated = town.resolve_queue_item(queue_id, status, g.user["id"])
    if not updated:
        flash("That item isn't pending anymore.", "error")
        return redirect(dest)
    _apply_queue_decision(updated, status, g.user["id"])
    flash(QUEUE_DONE.get((updated["kind"], decision)) or f"{queue_kind_label(updated['kind'])} {status}.", "ok")
    return redirect(dest)


# What Approve and Reject mean for each kind of queue item, as the buttons
# and the confirmation say it. Anything not listed is plain Approve / Reject.
QUEUE_LABELS = {
    "reported_reply": ("Remove Reply", "Keep Reply"),
    "removal_request": ("Remove Listing", "Keep Listing"),
    "correction_flag": ("Mark Fixed", "Dismiss"),
    "plus_request": ("Approve", "Decline"),
}
QUEUE_DONE = {
    ("reported_reply", "approve"): "Reply removed.",
    ("reported_reply", "reject"): "Report dismissed. The reply stays up.",
    ("removal_request", "approve"): "Listing removed. Restore it from the admin dashboard if needed.",
    ("removal_request", "reject"): "Request declined. The listing stays up.",
    ("correction_flag", "approve"): "Marked fixed.",
    ("correction_flag", "reject"): "Flag dismissed.",
    ("edit", "approve"): "Edit approved. It's live on the page.",
    ("claim", "approve"): "Claim approved. They're now the verified owner.",
    ("plus_request", "approve"): f"Fergie Plus is on. ${fergie_plus.PRICE_PER_MONTH} a month is now owed.",
    ("plus_request", "reject"): "Fergie Plus request declined.",
}
QUEUE_GROUPS = {"correction_flag": "edit", "removal_request": "edit", "reported_reply": "reply",
                "plus_request": "plus"}


@app.template_filter("queue_kind")
def queue_kind_label(kind):
    return {"reported_reply": "Reported Reply", "correction_flag": "Correction",
            "removal_request": "Removal Request", "creator_work": "Creator Work",
            "plus_request": "Fergie Plus"}.get(
        kind, titlecase(str(kind or "").replace("_", " ")))


@app.template_filter("queue_labels")
def queue_labels(kind):
    return QUEUE_LABELS.get(kind, ("Approve", "Reject"))


def _apply_queue_decision(item: dict, status: str, reviewer_id: str) -> None:
    """Side effects when the admin approves or rejects a queue item."""
    kind = item.get("kind")
    target = item.get("target_id")
    approved = status == "approved"
    if kind == "post":
        town.set_post_status(target, status, reviewer_id)
    elif kind == "reply":
        town.set_reply_status(target, "approved" if approved else "removed", reviewer_id)
    elif kind == "reported_reply":
        if approved and target:  # the report is upheld: the reply comes down
            town.set_reply_status(target, "removed", reviewer_id)
        elif target and town.statuses("reply").get(target) == "hidden_pending_review":
            # Kept: a reply that reports hid comes back up.
            reply = town.reply_detail(target)
            if reply:
                town.set_reply_status(target, "visible" if reply["seed"] else "approved", reviewer_id)
    elif kind == "comment":
        town.set_business_comment_status(target, status, reviewer_id)
    elif kind == "event":
        if target:  # seed items that only describe an event have nothing to publish
            town.set_event_status(target, status, reviewer_id)
    elif kind == "removal_request":
        if approved and item.get("business_id"):
            town.remove_business(item["business_id"], reviewer_id)
    elif kind == "plus_request":
        if target:
            town.decide_plus(target, approved, reviewer_id)
    elif kind == "claim" and status == "approved":
        town.set_verified_owner(item.get("business_id"), item.get("submitted_by"))
        with town._lock:
            town._dbh.execute(
                "UPDATE claims SET status='approved', reviewed_by=? WHERE user_id=? AND business_id=?",
                (reviewer_id, item.get("submitted_by"), item.get("business_id")),
            )
            town._dbh.commit()
        # Make the verified status visible on the business page too (overlay,
        # with provenance, so the seed file itself stays untouched).
        if item.get("business_id"):
            town.write_overlay(
                item["business_id"],
                "claim.status",
                "verified",
                source="Fergie admin",
                as_of=today_iso(),
                updated_by=reviewer_id,
            )
            town.overlay_cache.pop(item["business_id"], None)
    elif kind == "edit" and status == "approved":
        fields = (item.get("payload") or {}).get("fields") or {}
        _apply_edit_fields(item.get("business_id"), fields, item.get("submitted_by") or reviewer_id)
    # correction flags and creator work: the admin fixes the page itself;
    # the queue records the decision. Rejected claims and edits change nothing.


@app.get("/admin")
@require_role("admin", friendly="The admin dashboard is for admin accounts only.")
def admin_stub():
    removed = sorted(town.removed_businesses.values(), key=lambda b: (b.get("name") or "").lower())
    today = today_local()
    billing = [{**sub, "business_name": (town.businesses.get(sub["business_id"]) or {}).get("name") or sub["business_id"],
                "owed": fergie_plus.owed(sub, today)} for sub in town.plus_billing()]
    return render_template("dashboard_admin.html", items=_decorated_queue_items(), removed=removed,
                           billing=billing, billing_total=sum(b["owed"] for b in billing),
                           plus_active=sum(1 for b in billing if b["status"] == "active"),
                           plus_price=fergie_plus.PRICE_PER_MONTH)


# ---------------------------------------------------------------------------
# Admin removals: an admin can take down anything (REQUIREMENTS.md, Roles).
# Seed content is read-only JSON, so these record a decision that every read
# applies (Town.set_status); nothing is deleted, and listings can be restored.
# ---------------------------------------------------------------------------


@app.post("/board/<post_id>/remove")
@require_role("admin")
def board_post_remove(post_id: str):
    if not town.get_post(post_id):
        abort(404)
    town.set_post_status(post_id, "removed", g.user["id"])
    flash("Post removed.", "ok")
    return redirect(url_for("board_page"))


@app.post("/board/<post_id>/replies/<reply_id>/remove")
@require_role("admin")
def board_reply_remove(post_id: str, reply_id: str):
    reply = town.find_reply(reply_id)
    if not reply or reply["post_id"] != post_id:
        abort(404)
    town.set_reply_status(reply_id, "removed", g.user["id"])
    flash("Reply removed.", "ok")
    return redirect(url_for("board_post_page", post_id=post_id) + "#replies")


@app.post("/business/<business_id>/comments/remove")
@require_role("admin")
def business_comment_remove(business_id: str):
    """Comments with the same words show once (merge_notes), so this removes
    every comment on the business with those words."""
    if not town.get_business(business_id):
        abort(404)
    key = " ".join(str(request.form.get("key") or "").split()).lower()
    ids = [c["id"] for c in town.shoutouts_for(business_id)
           if key and " ".join(str(c.get("text") or "").split()).lower() == key]
    if not ids:
        abort(404)
    for cid in ids:
        town.set_business_comment_status(cid, "removed", g.user["id"])
    flash("Comment removed.", "ok")
    return redirect(url_for("business_detail", business_id=business_id) + "#comments")


@app.post("/events/<event_id>/remove")
@require_role("admin")
def event_remove(event_id: str):
    if not town.get_event(event_id, include_hidden=True):
        abort(404)
    town.set_event_status(event_id, "removed", g.user["id"])
    flash("Event removed.", "ok")
    return redirect(url_for("events_page"))


@app.post("/notices/<notice_id>/remove")
@require_role("admin")
def notice_remove(notice_id: str):
    if not town.get_notice(notice_id, include_hidden=True):
        abort(404)
    town.set_notice_status(notice_id, "removed", g.user["id"])
    flash("Notice removed.", "ok")
    return redirect(url_for("notices_page"))


@app.post("/business/<business_id>/revoke")
@require_role("admin")
def business_revoke_owner(business_id: str):
    if not town.get_business(business_id):
        abort(404)
    if not town.revoke_owners(business_id, g.user["id"]):
        flash("This business has no verified owner.", "error")
    else:
        flash("Owner verification revoked. Their edits now go through review.", "ok")
    return redirect(url_for("business_detail", business_id=business_id))


@app.post("/business/<business_id>/remove")
@require_role("admin")
def business_remove(business_id: str):
    if not town.remove_business(business_id, g.user["id"]):
        abort(404)
    flash("Listing removed. Restore it from the admin dashboard if needed.", "ok")
    return redirect(url_for("business_directory"))


@app.post("/business/<business_id>/restore")
@require_role("admin")
def business_restore(business_id: str):
    if not town.restore_business(business_id):
        abort(404)
    flash("Listing restored.", "ok")
    return redirect(url_for("business_detail", business_id=business_id))


@app.get("/dashboard/owner/<business_id>")
@require_role(["business_owner", "admin"], any_of=True,
              friendly="Owner dashboards are for verified business owners.")
def owner_dashboard(business_id: str):
    business = town.get_business(business_id)
    if not business:
        abort(404)
    # Beyond the role: only the VERIFIED owner of THIS business, or an admin.
    if not _can_manage(business_id):
        flash("You're not the verified owner of that business.", "error")
        return redirect(url_for("business_detail", business_id=business_id))
    state = town.plus_state(business_id)
    start, end, key = pick_range(request.args)
    tab = request.args.get("tab") if request.args.get("tab") in OWNER_TABS else "overview"
    range_args = {"from": start.isoformat(), "to": end.isoformat()} if key == "custom" else {"range": key}
    is_plus = state == "active" or has_role("admin")
    verified_owner = _is_verified_owner(business_id)
    owner_ask_suggestions = OWNER_ASK_SUGGESTIONS_PLUS if state == "active" else OWNER_ASK_SUGGESTIONS_FREE
    return render_template("dashboard_owner.html", business_id=business_id,
                           business_name=business["name"],
                           i=business_insights(town, business_id, start=start, end=end),
                           range_key=key, range_args=range_args, ranges=TRAFFIC_RANGES,
                           tab=tab, tabs=OWNER_TABS, tracked_since=tracked_since(), today=today_local(),
                           plus=is_plus, plus_state=state,
                           plus_price=fergie_plus.PRICE_PER_MONTH, plus_benefits=fergie_plus.BENEFITS,
                           is_verified_owner=verified_owner,
                           owner_ask_suggestions=owner_ask_suggestions)


OWNER_TABS = {"overview": "Overview", "visitors": "Visitors", "timing": "Timing", "searches": "Searches"}


# ---------------------------------------------------------------------------
# Fergie Plus requests (app/plus.py): the verified owner asks, an admin
# approves in the queue, and the owner can cancel any time.
# ---------------------------------------------------------------------------


@app.post("/business/<business_id>/plus")
@require_role("business_owner", friendly="Fergie Plus is for verified business owners.")
def plus_request(business_id: str):
    if not town.get_business(business_id):
        abort(404)
    if not _is_verified_owner(business_id):
        return render_template("error.html", code=403, message="Only the verified owner can request Fergie Plus."), 403
    back = url_for("business_detail", business_id=business_id) + "#manage"
    if town.plus_state(business_id):
        flash("This business already has Fergie Plus or a request waiting.", "error")
        return redirect(back)
    name = " ".join((request.form.get("contact_name") or "").split())[:80]
    phone = " ".join((request.form.get("contact_phone") or "").split())[:40]
    if not name or not phone or request.form.get("agree") != "1":
        flash(f"Add a contact name and phone, and tick the box to agree to ${fergie_plus.PRICE_PER_MONTH} a month.", "error")
        return redirect(back)
    town.request_plus(business_id, g.user["id"], name, phone)
    flash("Request sent. An admin will approve it soon.", "ok")
    return redirect(back)


@app.post("/business/<business_id>/plus/cancel")
@require_role(["business_owner", "admin"], any_of=True)
def plus_cancel(business_id: str):
    if not town.get_business(business_id):
        abort(404)
    if not _can_manage(business_id):
        return render_template("error.html", code=403, message="Only the verified owner or an admin can change Fergie Plus."), 403
    ended = town.end_plus(business_id, g.user["id"])
    flash({"active": "Fergie Plus cancelled. Nothing more is owed from today.",
           "pending": "Request withdrawn."}.get(ended, "This business doesn't have Fergie Plus."),
          "ok" if ended else "error")
    return redirect(url_for("business_detail", business_id=business_id) + "#manage")


# ---------------------------------------------------------------------------
# Privacy / health / data manifest
# ---------------------------------------------------------------------------


@app.get("/privacy")
def privacy():
    return render_template("privacy.html", manifest=_manifest_json())


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.get("/data/manifest")
def data_manifest():
    return app.response_class(
        json.dumps(_manifest_json(), indent=2, ensure_ascii=False) + "\n",
        mimetype="application/json",
    )


@app.get("/robots.txt")
def robots_txt():
    root = request.url_root.rstrip("/")
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /admin\n"
        "Disallow: /queue\n"
        "Disallow: /login\n"
        "Disallow: /signup\n"
        f"Sitemap: {root}/sitemap.xml\n"
    )
    return Response(body, mimetype="text/plain")


@app.get("/sitemap.xml")
def sitemap_xml():
    from xml.sax.saxutils import escape as xml_escape

    root = request.url_root.rstrip("/")
    urls = [
        f"{root}/",
        f"{root}/business",
        f"{root}/events",
        f"{root}/board",
        f"{root}/notices",
        f"{root}/explore",
        f"{root}/ask",
        f"{root}/ai",
        f"{root}/bulletin",
    ]
    for bid in sorted(town.businesses):
        urls.append(f"{root}/business/{bid}")
    for e in town.events_on_or_after(today_local()):
        urls.append(f"{root}/events/{e['id']}")
    for p in town.approved_posts():
        urls.append(f"{root}/board/{p['id']}")
    entries = "\n".join(f"  <url><loc>{xml_escape(u)}</loc></url>" for u in urls)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}\n"
        "</urlset>\n"
    )
    return Response(xml, mimetype="application/xml")


@app.get("/llms.txt")
def llms_txt():
    root = request.url_root.rstrip("/")
    t = town.town
    name = t.get("name", "Fergie")
    lines = [
        f"# {name}, Ontario — Town Portal",
        "",
        f"> Official front door for {name}, Ontario: local businesses (with verified hours, addresses, contact links, and provenance), upcoming events, town notices, and community board.",
        "",
        "## Key Pages",
        f"- [Home]({root}/)",
        f"- [Business Directory]({root}/business): {len(town.businesses)} local businesses across {len(town.categories)} categories",
        f"- [Upcoming Events]({root}/events)",
        f"- [Town Notices]({root}/notices)",
        f"- [Community Board]({root}/board)",
        f"- [Search API (JSON)]({root}/api/search?q=): Search businesses, events, notices, and board posts",
        f"- [MCP Server]({root}/mcp): Model Context Protocol over HTTP (POST, stateless JSON-RPC). Read-only tools for businesses, live hours, events, notices and approved board posts",
        f"- [Connect Your AI]({root}/ai): How residents add Fergie to ChatGPT, Claude, Perplexity or another assistant",
        f"- [Ask Fergie]({root}/ask): Anonymous chat that answers from the same read-only data",
        f"- [Weekly Print Bulletin]({root}/bulletin): One-page printable corkboard sheet of active notices, upcoming events, and board posts",
        f"- [Sitemap (XML)]({root}/sitemap.xml)",
        f"- [Data Manifest (JSON)]({root}/data/manifest)",
        "",
        "## Business Categories",
    ]
    for c in town.categories:
        lines.append(f"- [{c['name']}]({root}/business?cat={c['id']})")
    lines.append("")
    lines.append("## Structured Data")
    lines.append("Every business page embeds Schema.org JSON-LD (`LocalBusiness` subtypes with `OpeningHoursSpecification` incl. seasonal bounds & holiday exceptions, `PostalAddress`, `GeoCoordinates`, `paymentAccepted`, and `Offer` deals). Event pages embed Schema.org `Event` JSON-LD and approved board posts embed `SocialMediaPosting` JSON-LD.")
    return Response("\n".join(lines) + "\n", mimetype="text/plain; charset=utf-8")


# ---------------------------------------------------------------------------
# The Corkboard: printable flyers, shop-window QR signs, event posters,
# and the weekly offline town bulletin (zero external QR services).
# ---------------------------------------------------------------------------


def _public_root() -> str:
    """Canonical public origin: FERGIE_PUBLIC_URL env var if set, else the
    live request origin respecting X-Forwarded-Proto/Host behind proxies."""
    env_url = (os.environ.get("FERGIE_PUBLIC_URL") or "").strip().rstrip("/")
    if env_url:
        return env_url
    proto = (request.headers.get("X-Forwarded-Proto") or request.scheme or "http").split(",")[0].strip()
    host = (request.headers.get("X-Forwarded-Host") or request.host or "").split(",")[0].strip()
    if host:
        return f"{proto}://{host}"
    return request.url_root.rstrip("/")


def _qr_target(path: str) -> tuple[str, str, str]:
    """Build (full_qr_url_with_ref, clean_display_url, short_display_url)."""
    root = _public_root()
    clean_path = "/" + path.lstrip("/")
    sep = "&" if "?" in clean_path else "?"
    full_url = f"{root}{clean_path}{sep}ref=qr"
    display = f"{root}{clean_path}".replace("https://", "").replace("http://", "")
    host_only = root.replace("https://", "").replace("http://", "")
    short = f"{host_only}{clean_path}"
    return full_url, display, short


@app.get("/qr.svg")
def qr_svg_endpoint():
    """Return a vector SVG QR code for a local relative path on this portal."""
    raw = (request.args.get("path") or "").strip()
    if not raw.startswith("/") or raw.startswith("//") or "://" in raw or len(raw) > 160:
        return Response("path must be a relative portal path", status=400, mimetype="text/plain")
    full_url, _, _ = _qr_target(raw)
    try:
        svg = qr_svg(full_url, label=f"QR code for {raw}")
    except ValueError as exc:
        return Response(str(exc), status=400, mimetype="text/plain")
    return Response(svg, mimetype="image/svg+xml; charset=utf-8")


@app.get("/business/<business_id>/poster")
def business_poster(business_id: str):
    b = town.get_business(business_id)
    if not b:
        abort(404)
    ctx = _business_context(b)
    full_url, display_url, _ = _qr_target(f"/business/{business_id}")
    return render_template(
        "print_business.html",
        b=ctx,
        qr_svg=qr_svg(full_url, label=f"QR code for {ctx['name']}"),
        qr_display_url=display_url,
        printed_date=nicedate(today_local().isoformat()),
        back_url=url_for("business_detail", business_id=business_id),
        back_label=f"Back to {titlecase(ctx['name'])}",
    )


@app.get("/board/<post_id>/flyer")
def board_post_flyer(post_id: str):
    post = town.get_post(post_id)
    if not post or post.get("status") != "approved":
        abort(404)
    kinds_map = {k: titlecase(label) for k, label in BOARD_KINDS}
    post_ctx = {
        **post,
        "author_name": _author_name(post),
        "kind_label": kinds_map.get(post.get("kind"), titlecase(str(post.get("kind") or "").replace("_", " "))),
    }
    full_url, display_url, short_url = _qr_target(f"/board/{post_id}")
    return render_template(
        "print_board.html",
        post=post_ctx,
        qr_svg=qr_svg(full_url, label=f"QR code for {post_ctx['title']}"),
        qr_display_url=display_url,
        short_url=short_url,
        printed_date=nicedate(today_local().isoformat()),
        back_url=url_for("board_post_page", post_id=post_id),
        back_label="Back to Post",
    )


@app.get("/events/<event_id>/poster")
def event_poster(event_id: str):
    e = town.get_event(event_id, include_hidden=False)
    if not e:
        abort(404)
    ctx = _events_webcontext([e])[0]
    full_url, display_url, _ = _qr_target(f"/events/{event_id}")
    return render_template(
        "print_event.html",
        e=ctx,
        qr_svg=qr_svg(full_url, label=f"QR code for {ctx['title']}"),
        qr_display_url=display_url,
        printed_date=nicedate(today_local().isoformat()),
        back_url=url_for("event_detail", event_id=event_id),
        back_label="Back to Event",
    )


@app.get("/bulletin")
def weekly_bulletin():
    from datetime import timedelta

    today = today_local()
    week_end = today + timedelta(days=6)
    upcoming = _events_webcontext(town.upcoming_events(7))
    if len(upcoming) < 5:
        upcoming = _events_webcontext(town.upcoming_events(30))
    upcoming = upcoming[:5]

    kinds_map = dict(NOTICE_KINDS)
    active_notices = [
        _format_notice(n, kinds_map)
        for n in town.all_notices_sorted()
        if not n.get("resolved")
    ][:3]

    board_kinds_map = {k: titlecase(label) for k, label in BOARD_KINDS}
    board = [
        {
            **p,
            "kind_label": board_kinds_map.get(p.get("kind"), titlecase(str(p.get("kind") or ""))),
        }
        for p in town.approved_posts()[:4]
    ]

    news = []
    for story in sorted(town.news_stories, key=lambda s: s.get("published") or "", reverse=True)[:3]:
        outlet = town.news_outlets.get(story.get("outlet_id") or "") or {}
        news.append({
            **story,
            "outlet_name": outlet.get("name") or "Local News",
            "published_nice": nicedate(story.get("published")),
        })

    full_url, display_url, _ = _qr_target("/")
    return render_template(
        "print_bulletin.html",
        week_label=f"Week of {daterange(today, week_end)}",
        active_notices=active_notices,
        events=upcoming,
        board=board,
        news=news,
        qr_svg=qr_svg(full_url, label="QR code for Fergie town portal"),
        site_display_url=display_url.rstrip("/"),
        back_url=url_for("explore"),
        back_label="Back to Explore Fergie",
    )


# ---------------------------------------------------------------------------
# AI access: an MCP server and Ask Fergie, both over the read-only public slice
# ---------------------------------------------------------------------------


@app.post("/mcp")
def mcp_endpoint():
    payload = request.get_json(force=True, silent=True)
    if payload is None:
        return jsonify({"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "Parse error"}}), 400
    body, status = handle_mcp_request(PublicSlice(town, base_url=request.url_root), payload)
    if body is None:
        return Response(status=status)
    return jsonify(body), status


@app.route("/mcp", methods=["GET", "DELETE"])
def mcp_no_stream():
    """Stateless server: no SSE stream or sessions. People in a browser get the guide."""
    if request.method == "GET" and "text/html" in (request.headers.get("Accept") or ""):
        return redirect(url_for("ai_guide"))
    return Response(status=405, headers={"Allow": "POST"})


@app.get("/ai")
def ai_guide():
    return render_template(
        "ai.html",
        mcp_url=_public_root() + "/mcp",
        manifest=PublicSlice(town).slice_manifest(),
    )


ASK_SUGGESTIONS = [
    "What's open right now?",
    "What free events are on this week?",
    "Are any roads closed?",
    "Where can I get butter tarts?",
]

OWNER_ASK_SUGGESTIONS_PLUS = [
    "How is my traffic doing over the last 90 days?",
    "When are people looking up my business most?",
    "What searches are bringing visitors to my page?",
    "Has anyone mentioned my business on the community board?",
]

OWNER_ASK_SUGGESTIONS_FREE = [
    "How many views and leads did my page get recently?",
    "How are people contacting my business most?",
    "Has anyone mentioned my business on the community board?",
    "Are neighbours looking for anything in my category?",
]


def _verified_owner_businesses() -> list[dict]:
    if not g.user:
        return []
    out = []
    for bid in town.owned_business_ids(g.user["id"]):
        b = town.businesses.get(bid)
        if b:
            plus_active = town.plus_state(bid) == "active"
            out.append({
                "id": bid,
                "name": b.get("name") or bid,
                "plus": plus_active,
                "suggestions": OWNER_ASK_SUGGESTIONS_PLUS if plus_active else OWNER_ASK_SUGGESTIONS_FREE,
            })
    return out


@app.get("/ask")
def ask_page():
    owned = _verified_owner_businesses()
    req_mode = (request.args.get("mode") or "").strip().lower()
    req_biz = (request.args.get("business") or "").strip()
    active_biz = None
    if owned:
        active_biz = next((b for b in owned if b["id"] == req_biz), owned[0])
    owner_mode = bool(owned) and req_mode == "owner"
    return render_template(
        "ask.html",
        suggestions=ASK_SUGGESTIONS,
        owner_ai_businesses=owned,
        active_owner_biz=active_biz,
        owner_mode=owner_mode,
    )


# Ask Fergie is public, so cap it: per visitor and across the whole site.
_ASK_HITS: dict[str, list[float]] = {}
_ASK_LIMITS = ((60, 6), (3600, 40))  # (window seconds, max asks) per visitor
_ASK_SITE_PER_HOUR = 600


def _ask_allowed(key: str) -> bool:
    import time

    now = time.time()
    site = [t for t in _ASK_HITS.get("*", []) if now - t < 3600]
    mine = [t for t in _ASK_HITS.get(key, []) if now - t < 3600]
    if len(site) >= _ASK_SITE_PER_HOUR or any(
        sum(1 for t in mine if now - t < window) >= cap for window, cap in _ASK_LIMITS
    ):
        return False
    _ASK_HITS["*"] = site + [now]
    _ASK_HITS[key] = mine + [now]
    return True


@app.post("/api/ask")
def api_ask():
    """Questions are answered, never stored."""
    data = request.get_json(silent=True) or {}
    if not _ask_allowed(request.remote_addr or "?"):
        return jsonify({"ok": False, "error": "That's a lot of questions at once. Try again in a minute."}), 429

    req_mode = (data.get("mode") or "public").strip().lower()
    if req_mode == "owner":
        owned = _verified_owner_businesses()
        if not owned:
            return jsonify({"ok": False, "error": "Business owner mode is only available to verified business owners."}), 403
        req_bid = (data.get("business_id") or "").strip()
        target = next((b for b in owned if b["id"] == req_bid), None) if req_bid else owned[0]
        if not target:
            return jsonify({"ok": False, "error": "You're not the verified owner of that business."}), 403
        slice_obj = OwnerSlice(town, target["id"], plus=target["plus"])
    else:
        slice_obj = PublicSlice(town)

    try:
        result = ask_fergie(slice_obj, data.get("question"), data.get("history"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "data": result})


# ---------------------------------------------------------------------------
# JSON API: consent + activity
# ---------------------------------------------------------------------------


@app.post("/api/consent")
def api_consent():
    body = request.get_json(silent=True) or {}
    accepted = body.get("accepted")
    if not isinstance(accepted, bool):
        return jsonify({"ok": False, "error": "accepted must be true or false"}), 400
    visitor_id = body.get("visitor_id")
    if visitor_id is not None and not isinstance(visitor_id, str):
        return jsonify({"ok": False, "error": "visitor_id must be a string"}), 400
    decision = "accepted" if accepted else "declined"
    town.log_consent(accepted=accepted, visitor_id=visitor_id, decision=decision)
    resp = jsonify({"ok": True, "data": {"decision": decision}})
    resp.set_cookie(
        "cb_consent",
        "granted" if accepted else "denied",
        max_age=15778476,  # six months, rolling
        httponly=False,    # read by the island JS
        samesite="Lax",
        secure=_secure_cookie(),
    )
    session_cookie = request.cookies.get("cb_visit")
    if not session_cookie and visitor_id:
        resp.set_cookie("cb_visit", visitor_id, max_age=15778476, httponly=False, samesite="Lax", secure=_secure_cookie())
    return resp


@app.post("/api/activity")
def api_activity():
    body = request.get_json(silent=True) or {}
    event_type = body.get("event_type")
    if event_type not in ("page_view", "contact_click", "share"):
        return jsonify({"ok": False, "error": "unknown event_type"}), 400
    visitor_id = body.get("visitor_id") or request.cookies.get("cb_visit")
    if visitor_id is not None and not isinstance(visitor_id, str):
        return jsonify({"ok": False, "error": "visitor_id must be a string"}), 400
    if _consent_ok():
        raw_ref = body.get("referrer")
        ref = raw_ref if raw_ref in ("qr", "direct", "search_engine", "social", "ai_assistant") else None
        town.log_activity(
            event_type,
            visitor_id=visitor_id,
            user_id=(g.user or {}).get("id"),
            business_id=body.get("business_id") if isinstance(body.get("business_id"), str) else None,
            action=body.get("action") if isinstance(body.get("action"), str) else None,
            path=body.get("path") if isinstance(body.get("path"), str) else None,
            referrer=ref,
        )
        return jsonify({"ok": True, "data": {"logged": True}})
    return jsonify({"ok": True, "data": {"logged": False}})


# seo-hook: C may register a template filter here for JSON-LD generation.
# seo-hook: C may add a context processor injecting meta description helpers.
# seo-hook: C may add after_request hooks to append og/canonical headers.


# ---------------------------------------------------------------------------
# Errors: clean 404/403/400, no stack traces to users
# ---------------------------------------------------------------------------


@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "not found"}), 404
    return render_template("error.html", code=404, message="That page isn't on the board."), 404


@app.errorhandler(403)
def forbidden(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "forbidden"}), 403
    return render_template("error.html", code=403,
                           message="You don't have the role for that."), 403


@app.errorhandler(400)
def bad_request(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "bad request"}), 400
    return render_template("error.html", code=400, message="The portal couldn't read that request."), 400


@app.errorhandler(500)
def server_error(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "server error"}), 500
    return render_template("error.html", code=500,
                           message="Something broke on our side. Try again."), 500

