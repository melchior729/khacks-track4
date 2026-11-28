# Inter-agent work contract (supervisor-authored)

One Flask app, builders working in parallel on `main`. Ownership map prevents conflicts.
The product serves HTML (SSR via Jinja2) plus a small JSON API under `/api/` for JS islands.
Runtime-writable state lives under `runtime/` at repo root (SQLite via stdlib `sqlite3`, or JSON files — Agent A's choice).
**Never write into `data/` — the manifest/checksum checker (`python data/check_data.py`) flags any unlisted file there.**
No external Python deps beyond Flask + itsdangerous. No CDN assets, no build step. Python 3.13, venv at `.venv/` (already created).

## Ownership map (strict — do not edit another agent's files)

| Owner | Files |
|---|---|
| A (backend) | `app/app.py`, `app/db.py`, `app/search.py`, `run.py`, `app/templates/**` (all SSR pages incl. base.html v1), `app/static/js/portal_islands.js` |
| B (design system) | `app/static/css/portal.css` (the whole design system), replaces `app/templates/base.html` (v2), `app/templates/_design_partials.html` |
| C (Lighthouse bounty) | `app/seo.py`, `app/templates/_ldjson.html` partial, `app/templates/sitemap.xml`, plus small edits to `app/app.py` ONLY at `# seo-hook:` comment markers A leaves |
| D (analytics) | `app/analytics.py`, replaces `app/templates/dashboard_admin.html` and `app/templates/dashboard_owner.html` (A's stubs) |

Coordination rules:
- A writes `base.html` v1 with blocks `{% block head_extra %}{% endblock %}` and `{% block content %}{% endblock %}`, plus nav/footer specified below. B rewrites base.html as v2 KEEPING those two blocks and the same nav/footer structure → A's pages must render unchanged under B's v2.
- A leaves `# seo-hook: <what may be added here>` comments in `app/app.py`; C edits only at those markers.
- B and C: if a file you depend on is missing, poll/wait — don't improvise a different structure.
- A stubs `/admin` and the owner dashboard as `dashboard_admin.html` / `dashboard_owner.html` (heading + "module D will fill this" placeholder); D replaces the contents wholesale.
- Never modify anything under `data/` or `submission/`.

## Route contract (final — build exactly this)

HTML (SSR, Jinja2):
- `/` — front door: search box (action=`/search`), welcome intro, notices strip (latest 3), events next 7 days, board highlights (latest 3 approved), category quick links (from categories.json).
- `/login` — page with three one-click buttons POSTing `demo=demo_admin|demo_resident|demo_owner` to `/login` (route accepts POST with that field; other POST fields ignored). Sets signed cookie `session_token`, redirect `/`.
- `/logout` POST, `/me` GET (JSON: user_id, display_name, roles).
- `/search?q=` — results page (businesses, events, notices, board posts) + records a `search` activity event (consent-gated).
- `/business` — directory: search filter `?q=`, category browse `?cat=`.
- `/business/<id>` — full public detail page. Sections: name + category badges, description, open-now logic (from hours + exceptions + seasonal vs America/Toronto local time), address, map links, phone, website, booking_url, socials, full hours table (incl. exceptions + hours_note), seasonal window, price level, payment methods, languages, attributes table (with `attributes_as_of`), owner_content (with edited/edited_by provenance), business_updates, deals, shoutouts, claim status + actions (claim button for residents if unclaimed; edit-suggestion form; verified-owner inline edit form), per-fact provenance (`sources` with as_of dates), data_note.
- `/events` — upcoming events (title, starts/ends, venue, organizer, price/free, rsvp_url if present). Admins additionally see moderation_status.
- `/events/<id>` — event detail.
- `/notices` — official notices feed.
- `/board` — approved posts, newest first; signed-in users also see their own pending posts marked "awaiting review".
- `/board/<id>` — permalink.
- `/board/post` GET (form) + POST — create post (kind, title, body, neighbourhood optional) — resident role required → review queue as pending.
- `/board/<id>/reply` POST — reply (parent_reply_id optional, max depth 2) → pending.
- `/claim/<business_id>` POST — resident+ only → queue item kind=claim. Redirect back with flash.
- `/edit/<business_id>` POST — suggested edits (`field` + `new_value` pairs). If the current user is a VERIFIED owner of this business: apply live (overlay row + provenance line). Otherwise → queue item kind=edit.
- `/queue` GET (admin only) — pending items with approve/reject buttons; POST `/queue/<id>/approve` and `/queue/<id>/reject` (admin only).
- `/admin` GET (admin only) — stub (D replaces).
- `/dashboard/owner/<business_id>` GET (owner of that business only) — stub (D replaces).
- `/privacy` — static page explaining the consent model + link to data manifest.
- `/health` — JSON {status:"ok"}.

JSON API (for islands; responses `{ok:true,data:...}` or `{ok:false,error:...}`):
- `POST /api/consent` body `{accepted: bool, visitor_id: string}` → logs activity row, sets cookie `cb_consent` (max_age 15778476, SameSite=Lax), returns `{ok:true}`.
- `GET /api/search?q=` → results across datasets + records search event (consent-gated).
- `POST /api/activity` body `{event_type: page_view|contact_click|share, business_id?, action?, path?, visitor_id?}` → consent-gated log row.

## Auth & sessions

- Signed cookie via itsdangerous. `app.secret_key` from env `FERGIE_SECRET` with dev fallback constant (no secrets in repo).
- `before_request` resolves `session_token` → `g.user` (user looked up in users.json by id) or None.
- Role gating server-side with decorators (`@require_role("admin")` etc.) on every protected route. UI hiding is never sufficient.
- Demo logins: `demo_admin→u_demo_admin`, `demo_resident→u_demo_resident`, `demo_owner→u_demo_owner`. Signup POST creates a resident in the runtime store.

## Data flow

- Seed JSON loaded read-only from `data/seed/**` at startup into memory, indexed by id.
- Runtime store (SQLite under `runtime/`) holds: user-created residents, board posts, replies, claims, suggested edits, queue items, consent log, activity log, search log, live-edit overlay rows for businesses (business_id+field).
- Overlay rule: surfaced business facts = seed base, or runtime overlay if newer — always shown with provenance (source + as_of). Suggested edits change nothing until approved. Verified-owner edits change values immediately and record provenance.
- Nothing under `runtime/` is committed except `.gitkeep`.

## Design system (B delivers; consumed via base.html v2)

Palette: limestone stone-grey, moss green, river blue, cream paper. Fonts: system serif display + system sans body. `portal-*` class naming, mobile-first single column at phone widths. Print stylesheet: business pages print as one continuous sheet, nav/footer chrome hidden. Include `:focus-visible` outlines. All tokens as CSS custom properties (`--stone-*`, `--moss-*`, `--river-*`, `--paper`, `--ink`).

## JSON-LD / meta hook (C delivers)

- Business pages: `<script type="application/ld+json">` — schema.org LocalBusiness subtype from the `schema_type` field; name, description, url, telephone, address (PostalAddress), geo, priceRange (`$` symbols), paymentAccepted, openingHoursSpecification (from hours + exceptions + seasonal), `@id`, placeholder image allowed.
- Events: Event JSON-LD (name, startDate, endDate with TZ offset, location, organizer, isAccessibleForFree, offers if tickets).
- Board posts: SocialMediaPosting JSON-LD (headline, dateCreated, author display name, sharedContent link).
- All pages: OpenGraph + canonical + meta description from seed fields (no invented facts); `sitemap.xml`; `robots.txt` (allow all).

## base.html spec (B creates from scratch — supervisor's scaffold was scrapped)

B owns `app/templates/base.html` from the start. A's page templates inherit it, so:

- Structure: skip-link → `<header class="site-header">` (wordmark link to `/` + `<nav class="site-nav">`: Directory, Events, Notices, Board; role-aware: if `g.user` and `admin` in `g.user.roles` add Queue + Dashboard links; if `g.user` add Post link + `{{ g.user.display_name }} · Sign out` link to POST-target `/logout`; else Sign-in link to `/login`) → `<main id="main">` with flash-stack rendering (Jinja `get_flashed_messages(with_categories=true)` → `.flash.flash--<category>` divs) → `{% block content %}{% endblock %}` → `<footer class="site-footer">` (Privacy & consent → /privacy, Where our facts come from → /data/manifest, Site status → /health).
- Required Jinja blocks exactly: `{% block title %}{% endblock %}`, `{% block head_extra %}{% endblock %}` (inside `<head>`, after the stylesheet link), `{% block content %}{% endblock %}`.
- Stylesheet `/static/css/portal.css` + script `/static/js/portal_islands.js` (defer) — A's island JS: cookie-consent banner posting `/api/consent`, copy-link buttons, contact-click beacons to `/api/activity`, prompt-free "Copy link" helper.
- `/data/manifest` route: A serves `data/manifest.json` content (read-only, pretty JSON) — no change needed in B's work; just keep the footer link pointing there.

Run instructions

- `python run.py` from repo root → dev server on port 8787, debug off.
- Agents B/C/D may run their own instance on 8788+ while testing.

## Definition of done (per agent)

- Unknown inputs 400/404 cleanly, no stack traces to users; all role checks in server code, never only UI.
- If blocked on another agent's file, poll/wait — don't improvise a different structure.
- Commit to `main` in small commits with clear messages as you go.
- No secrets in repo; no pip deps beyond Flask + itsdangerous.