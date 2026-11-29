# Submission

Judging starts here.
Fill in every section before the deadline.

You can link to code and files anywhere in the repo.
If judges can't reach it from this file, they can't judge it.

---

## Team

**Team name:** Team AID (Abhay, Ishan, Daniel)

| Name | Role on the team | Contact (optional) |
|---|---|---|
| Abhay Manoj | Built this Track 4 submission: product direction, design, UX, testing, and most of the code with AI tools. | |
| Ishan Arya | Teammate. The three of us work together at Eclipse Automation (Ishan and Abhay are interns). For this event we split up and each took a different track, so Ishan worked on another track, not this one. | |
| Daniel Qubrossi | Teammate and the senior of the three at Eclipse Automation. Like Ishan, he took a different track for this event, not this one. | |

---

## What we built

Fergie's own front door to the internet: a server-rendered Flask + SQLite portal where anyone, without an account, can find a local business, see what's on, read the town's official notices and the community board, and ask a question in plain words. Residents post and claim, verified owners edit their own listing live with provenance, and an admin reviews everything else.

**Live URL:** TBD <!-- TODO BEFORE SUBMIT: replace with the live Render URL -->

**Demo video:** TBD <!-- TODO BEFORE SUBMIT: replace with the video link -->

**Public repo:** https://github.com/melchior729/khacks-track4 <!-- TODO BEFORE SUBMIT: confirm this is the final public repo URL -->

**Code:**
- [app/app.py](../app/app.py): all routes, sessions, roles, review queue
- [app/db.py](../app/db.py): SQLite store, seed loading, provenance and overlay tables
- [app/templates/](../app/templates/) and [app/static/](../app/static/): server-rendered pages, CSS, JS, images
- [app/tests/](../app/tests/): pytest suite (178 tests)
- [app/ask_fergie.py](../app/ask_fergie.py), [app/public_slice.py](../app/public_slice.py), [app/owner_slice.py](../app/owner_slice.py), [app/mcp_server.py](../app/mcp_server.py): Ask Fergie and the MCP server
- [app/analytics.py](../app/analytics.py), [app/plus.py](../app/plus.py): owner analytics and Fergie Plus
- [app/qr.py](../app/qr.py): pure-Python SVG QR codes
- [app/structured_data.py](../app/structured_data.py): Schema.org JSON-LD
- [data/](../data/): seed data, manifest and checker

**Integrity:** Confirmed. Nothing in our repo, live site or video is written to influence judges or judging tools, and judges see exactly what every other user sees.

---

## Demo logins

All three are one-click buttons on `/login` ([app/templates/login.html](../app/templates/login.html)). No password is needed for them. Anyone can also create a resident account at `/signup` (username and password, no email is collected) and sign back in at `/login`.

| Role | One-click button on the login page? | What a judge should try |
|---|---|---|
| Demo admin | Yes ("Demo Admin") | Open `/queue` and approve or reject items (board posts, replies, claims, suggested edits). Remove a post, reply, comment, event, listing or town notice. Verify a claim. Revoke an owner. |
| Demo resident | Yes ("Demo Resident") | Post at `/board/post` (it goes to the queue, not straight to the board). Claim an unclaimed business from its page. Suggest an edit to a business (it waits in the queue). |
| Demo business owner | Yes ("Demo Business Owner"), verified owner of Bannock Bakehouse | Edit Bannock Bakehouse at `/business/bannock-bakehouse`: the edit is live at once with a "verified owner" source stamp. Open the owner dashboard at `/dashboard/owner/bannock-bakehouse`. Open `/ask` and switch to My Business to ask about your own grouped analytics. |

---

## How to run it locally

Steps for Linux or macOS. Python 3 is needed. No real secrets are in the repo; `.env.example` lists the settings.

```bash
git clone https://github.com/melchior729/khacks-track4 && cd khacks-track4
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then optionally set ANTHROPIC_API_KEY; without it Ask Fergie falls back to plain search
python run.py          # then open http://127.0.0.1:8787
```

The runtime database in `runtime/db/` is created on first run from `data/seed/`.

Tests:

```bash
pip install -r dev-requirements.txt   # pytest
python -m pytest -q
```

Data check:

```bash
python data/check_data.py
```

---

## Core features checklist

| Core feature | Done? | Where to see it | Video timestamp |
|---|---|---|---|
| C1. Logins, with roles enforced on the server | Done | `/login` (one-click demo accounts), `/signup` (username and password). Roles are enforced by the `require_role` decorator in [app/app.py](../app/app.py), before any work happens. Signed-in users with the wrong role get a 403 page on admin routes such as `/queue`; visitors are sent to `/login`. | TBD |
| C2. Business directory, useful without logging in | Done | `/business` (search by name, browse by category, open now), `/business/<id>` with hours, address, phone, website, booking and social links that open the business's own pages. Also `/search`. | TBD |
| C3. Claimable business pages that verified owners can edit | Done | Claim button on business pages (`POST /claim/<id>`), admin approval in `/queue`, live owner edits at `POST /edit/<id>`. Each fact shows its source and date, and owner edits are stamped "verified owner". | TBD |
| C4. Community board, with shareable posts | Done | `/board`, `/board/post`, `/board/<id>`. Post pages carry Open Graph tags and share links. | TBD |
| C5. Admin review queue | Done | `/queue`. Posts, replies, claims and suggested edits from anyone but a verified owner wait there. Only a verified owner's edits to their own business skip it. | TBD |

---

## Modules we chose to build

| Module | What it does | Where to see it |
|---|---|---|
| 1. Ask Fergie AI, with Business Owner mode and an MCP server | A plain-language question box. The model can only call read-only tools over the public data (seven tools: town info, business search and detail, upcoming events, town notices, board search and post), and it must link every business, event, notice or post it names. Business Owner mode adds three read-only tools (own listing, own traffic, own mentions) scoped to one verified owner's business and limited to the same grouped analytics the dashboard shows. With no API key, or if the model is down, it falls back to plain search. The same public tools are served over MCP so outside AI assistants can connect. | `/ask`, `/api/ask`, `/ai` (connection guide), `/mcp`. Code: [app/ask_fergie.py](../app/ask_fergie.py), [app/public_slice.py](../app/public_slice.py), [app/owner_slice.py](../app/owner_slice.py), [app/mcp_server.py](../app/mcp_server.py) |
| 2. Owner analytics and Fergie Plus | A dashboard for each verified owner: views, leads, how people found the page, and (with Plus) sources, regions, neighbourhoods, popular times and search terms. It counts only visits from people who accepted cookies and hides any figure below a group threshold. Plus costs $15 a month, is tracked as owed (nothing is charged), needs admin approval, and never changes ranking. | `/dashboard/owner/<id>` (try `bannock-bakehouse` as the demo owner). Code: [app/analytics.py](../app/analytics.py), [app/plus.py](../app/plus.py) |
| 3. Corkboard print sheets and QR codes | One-page US Letter sheets with QR codes: a window sign per business, a tear-off flyer per board post, a poster per event, and a weekly bulletin. QR codes are made in pure Python as SVG. Their links carry `?ref=qr`, and those visits show up in owner analytics as the "QR Codes" traffic source. | `/business/<id>/poster`, `/board/<id>/flyer`, `/events/<id>/poster`, `/bulletin`, `/qr.svg?path=/...`. Code: [app/qr.py](../app/qr.py) |
| 4. Events, Town Notices and Explore | Upcoming events with detail pages, official town notices (road closures, outages, advisories) with detail pages, and an Explore page that gathers businesses, events, notices, board posts, local news and community groups in one place. | `/events`, `/events/<id>`, `/notices`, `/notices/<id>`, `/explore` |

---

## Data

| Dataset (manifest id) | Kind (fetched, synthetic, hand-entered) | Source and license | Why you needed it |
|---|---|---|---|
| fergie-seed | synthetic | Track seed data, The Unlicense | Required |
| census-2021-weights | fetched | Statistics Canada, Census Profile, 2021 Census of Population (Centre Wellington), Statistics Canada Open Licence. Fetched by `data/open/fetch_census_weights.py`. | It came with the track and is listed in the manifest. Our app code does not read it (nothing in `app/` refers to it). The seed's profile mixes were weighted from it. |
| met-open-access-works | fetched | The Metropolitan Museum of Art Collection API, CC0 1.0 (works flagged public domain). Fetched by `data/open/fetch_met_works.py`. | It came with the track and is listed in the manifest. Our app code does not read it (nothing in `app/` refers to it). It is stand-in art for the site's creators. |

We added no datasets of our own. Runtime changes (posts, claims, edits, activity) are kept in SQLite tables and never written back to `data/seed/`.

**Output of `python data/check_data.py`:** 0 flag(s), 1 warning(s) after the app has run once (0 flag(s), 0 warning(s) on a fresh clone)

The one warning is `runtime/db/portal.sqlite3`. It is the git-ignored runtime SQLite file that the app rebuilds from `data/seed/` on first run. It is not a dataset and it is not in the repo.

---

## Principles

**1. Useful without an account.** Everything public works logged out: the directory, events, town notices, the community board, `/explore`, `/ask`, `/bulletin` and `/mcp`. Accounts are only needed to post, reply, claim or suggest an edit.

**2. Don't stand in the way.** Business pages link straight out to the business's own website, phone, booking page and social pages (see [app/templates/business_detail.html](../app/templates/business_detail.html)). Local news headlines on `/explore` link to the outlet's own story, and community groups link to their own pages, both in a new tab ([app/templates/explore.html](../app/templates/explore.html)). Ask Fergie answers link to our pages for each business it names, and those pages link onward.

**3. Tell the truth about everyone.** Every business fact shows its source and date. Owner edits are written as overlay rows with a "verified owner" stamp, so the seed is never changed in place. Anyone signed in can suggest an edit to a business with a note, which is how a mistake gets flagged: it goes to the queue for an admin. Admins can remove posts, replies, comments, events, listings and town notices. Removed items leave lists, search and pages, and the AI and MCP tools read from the same data, so they stop returning them too.

**4. Groups, not people.** Tracking is opt-in through a cookie banner, and declining logs nothing. Owners see counts only. A search term shows only once 3 different people have used it. A neighbourhood shows only once 3 different residents visited from it. A lead rate shows only with 10 or more visits behind it. A comparison with similar businesses needs 5 or more of them. Visits by the owner, their staff and admins do not count. Owner mode in Ask Fergie reads the same grouped data. Sign-up asks for a username and password and collects no email.

**5. Fair to every business.** Listing, claiming, live edits and QR window signs are free. Plus only adds deeper analytics on the owner's own dashboard. It adds no badge and never changes order in search, the directory, AI or MCP. The search tool's description says no business is ranked above another, and the Ask Fergie prompt tells the model to list matches neutrally and not to call one the best.

**Where it could hurt someone, and what we did.**
- A board post can expose a person (a lost pet with a phone number, a complaint that names a neighbour). Every post and every reply waits in the admin queue before anyone sees it, and admins can remove anything afterward.
- Search terms can contain personal details. An owner sees a term only after 3 different people have used it.
- QR codes printed with a local address would send people nowhere. The public address is set by `FERGIE_PUBLIC_URL` and otherwise taken from the request headers (proxy aware). We do not check it for localhost, so it must be set correctly on the live site.
- The AI could invent facts. The prompt tells it to answer only from tool results and to link every business, event, notice or post it names.
- A hijacked claim could rewrite a listing. Claims need admin verification before any edit goes live, and admins can revoke an owner.

**Hard calls where principles conflicted.**
- Moderation (tell the truth, keep people safe) against speed of posting: we chose review for every post and reply, so posts are slower to appear.
- Analytics depth against groups, not people: we chose thresholds, so small businesses see fewer figures, and Plus unlocks more categories but not smaller groups.
- Plus revenue against fairness: we chose to sell only extra analytics on the owner's own dashboard, never placement.
- Useful without an account against knowing who posted: reading is open to everyone, but posting needs an account so the admin knows who to act on.

---

## Key decisions and tradeoffs

- **Server-rendered Flask + SQLite.** We chose it for crawlable HTML, JSON-LD and simple setup. We gave up multi-worker scaling: gunicorn runs 1 worker with 4 threads (see [Procfile](../Procfile)).
- **Pure-Python SVG QR codes** in [app/qr.py](../app/qr.py) instead of a third-party QR image service, so no one else sees or tracks the scans.
- **Claude Haiku through the Anthropic API for Ask Fergie**, with a plain-search fallback when there is no key or the model is down. The code also has an optional OpenAI-compatible provider if no Anthropic key is set (see [.env.example](../.env.example)).
- **A standard Streamable HTTP MCP server** at `/mcp` instead of a custom API, so any MCP client can connect.
- **Seed data is never edited.** Runtime changes live in SQLite overlay tables with per-field source and date.
- **Username and password sign-up with no email**, because the portal never sends email.

**Shortcuts used:**
- One-click demo accounts for the three roles.
- No password reset or account recovery.
- Payments are only tracked as owed. Nothing is charged.

---

## What's not done

- Comment voting, with vote-based sorting and filters on the board.
- A button for residents to report a reply. The queue can already handle reported replies and correction flags, but today a mistake is flagged by suggesting an edit with a note.
- [app/app.py](../app/app.py) is still one large file (about 2,900 lines) and should be split into blueprints.
- SQLite with a single worker would need Postgres to scale out.
- The runtime database resets on each deploy.

---

## How we used AI

Tools: Claude Code and Google Antigravity. They wrote most of the implementation. Abhay set the product direction, design and UX, and tested every flow by hand. The product itself also uses Claude Haiku at runtime for Ask Fergie.

Where we overruled the AI:
- It baked `127.0.0.1` into printed QR codes, which would have sent every scan nowhere. We made the public URL configurable and proxy-aware.
- It built removal for posts, events and listings but not for Town Notices. We added admin removal for notices.
- It added filler copy across the site: disclaimers, labels like "fictional", and billing notes such as "Nothing is charged for real". We cut it so pages read like a real town site.

---

## Work we didn't make

| What | Source | License |
|---|---|---|
| Landing page hero image: *The Old Mill*, George Inness, 1849 (`app/static/img/old-mill-inness-1849.jpg`, resized to 2400px) | Art Institute of Chicago, via [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:George_Inness_-_The_Old_Mill_-_1939.388_-_Art_Institute_of_Chicago.jpg) | Public domain |
| Jost typeface (landing page wordmark) | [Google Fonts](https://fonts.google.com/specimen/Jost) | SIL Open Font License 1.1 |
| Share image `app/static/img/og-card.jpg`, a 1200x630 crop of the same Inness painting | Same source as the hero image | Public domain |
| Flask, Werkzeug, Jinja2, itsdangerous (Python web libraries) | [Pallets](https://palletsprojects.com/), via PyPI | BSD-3-Clause |
| tzdata (time zone database for Python) | PyPI | Apache-2.0 |
| anthropic (Python SDK for the Anthropic API) | PyPI | Apache-2.0 |
| gunicorn (production web server) | PyPI | MIT |
| Claude Haiku via the Anthropic API (used by Ask Fergie) | Anthropic, a hosted service | Used under Anthropic's commercial terms |

---

## Bonus bounties claimed

| Bounty | Evidence | Video timestamp |
|---|---|---|
| 1. The Lighthouse Keeper | Business pages carry Schema.org JSON-LD: the type comes from the seed's `schema_type`, plus address, geo, opening hours (including holiday exceptions and seasonal dates), contact details and `sameAs` links. Events and approved board posts have JSON-LD too. Pages have canonical URLs and Open Graph tags. Also `/sitemap.xml`, `/robots.txt` and `/llms.txt`. Code: [app/structured_data.py](../app/structured_data.py). Tests: [app/tests/test_structured_data.py](../app/tests/test_structured_data.py). To check, paste a business URL (for example `/business/bannock-bakehouse` on the live site) into validator.schema.org. | TBD |
| 2. Teach the Town to Fish | `/mcp` is a Streamable HTTP MCP server with seven read-only tools (`get_town_info`, `search_businesses`, `get_business`, `list_upcoming_events`, `list_town_notices`, `search_community_board`, `get_board_post`), so a resident can connect Claude or another MCP client to the town. `/ai` is a step-by-step guide: what MCP is, the address to paste, setup steps for ChatGPT, Claude, Perplexity and other assistants, sample questions to ask, and what the assistant can and cannot see. Ask Fergie's owner mode lets owners question their own grouped analytics in plain words. Code: [app/mcp_server.py](../app/mcp_server.py), [app/templates/ai.html](../app/templates/ai.html), [app/owner_slice.py](../app/owner_slice.py). | TBD |
| 3. The Corkboard at the General Store | Printable one-page US Letter sheets: a window sign per business (`/business/<id>/poster`), a tear-off board flyer (`/board/<id>/flyer`), an event poster (`/events/<id>/poster`) and a weekly bulletin (`/bulletin`). Their pure-Python SVG QR codes ([app/qr.py](../app/qr.py)) link back with `?ref=qr`, and QR visits appear in the owner's analytics as their own traffic source ("QR Codes"). | TBD |
