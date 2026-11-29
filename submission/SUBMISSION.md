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
| Abhay Manoj | Built this Track 4 submission: product direction, design, UX, testing, and the code, written with AI tools. | |
| Ishan Arya | Teammate. Entered a different track this weekend, not this one. | |
| Daniel Qubrossi | Teammate. Entered a different track this weekend, not this one. | |

The three of us work together at Eclipse Automation (Daniel as a senior, Abhay and Ishan as interns). We each took a different track, so this submission is Abhay's work.

---

## What we built

Fergie, Ontario's own front door on the internet. Anyone, with no account, can find a local business and how to reach it, see what's on, read town notices and the community board, or ask a question in plain words, on the site or from their own AI assistant. Residents post and claim their business, verified owners update their own listing live and see honest group-level analytics, and an admin reviews everything else.

**Live URL:** https://fergie-portal-y9pg.onrender.com

**Demo video:** https://youtu.be/MNdxmxIT6GA

**Public repo:** https://github.com/melchior729/khacks-track4

**Pitch deck:** [Google Drive](https://drive.google.com/file/d/1JO1PuhsPKmM0sm-Mvf9m1EsouuTAnduS/view) (also in this folder as [Fergie_Pitch_Deck.pdf](Fergie_Pitch_Deck.pdf))

**Code:**
- [app/app.py](../app/app.py): routes, sessions, roles, review queue, reporting
- [app/db.py](../app/db.py): SQLite store, seed loading, provenance and overlay tables
- [app/templates/](../app/templates/) and [app/static/](../app/static/): server-rendered pages, CSS, JS, images
- [app/tests/](../app/tests/): pytest suite (197 tests)
- [app/ask_fergie.py](../app/ask_fergie.py), [app/public_slice.py](../app/public_slice.py), [app/owner_slice.py](../app/owner_slice.py), [app/mcp_server.py](../app/mcp_server.py): Ask Fergie and the MCP server
- [app/analytics.py](../app/analytics.py), [app/plus.py](../app/plus.py): owner analytics and Fergie Plus
- [app/qr.py](../app/qr.py): QR code encoder
- [app/structured_data.py](../app/structured_data.py): Schema.org JSON-LD
- [data/](../data/): seed data, manifest and checker

**Integrity:** Confirmed. Nothing in our repo, live site or video is written to influence judges or judging tools, and judges see exactly what every other user sees.

---

## Demo logins

All three are one-click buttons on `/login` ([app/templates/login.html](../app/templates/login.html)), with no password. Anyone can also make a resident account at `/signup` (a username and password, no email) and sign back in at `/login`.

| Role | One-click button on the login page? | What a judge should try |
|---|---|---|
| Demo admin | Yes ("Demo Admin") | Open `/queue` and approve or reject posts, replies, claims, suggested edits and Plus requests. Reported replies show how many people reported them and why, and Keep Reply restores a reply the reports hid. Remove any post, reply, comment, event, listing or town notice. Verify a claim or revoke an owner. |
| Demo resident | Yes ("Demo Resident") | Post at `/board/post` (it waits in the queue). Claim a business or suggest an edit from its page. On a board post, click Report next to a reply's author. |
| Demo business owner | Yes ("Demo Business Owner"), the verified owner of Bannock Bakehouse | Edit `/business/bannock-bakehouse`: the change is live at once, stamped "verified owner". Open `/dashboard/owner/bannock-bakehouse`. At `/ask`, switch to My Business and ask about your own traffic. |

### A Five-Minute Tour

1. Signed out, search "bakery" at `/business` and open Bannock Bakehouse. Every fact shows its source and date, and the buttons go straight to the bakery's own phone, website and directions.
2. At `/ask`, ask "What's open right now?" Each business in the answer links to its page.
3. At `/ai`, copy the address into Claude or ChatGPT and ask the same question from your own assistant.
4. As Demo Resident, open any board post and report a reply as Personal Info. It disappears at once.
5. As Demo Admin, open `/queue`. The report shows its reason, and Keep Reply brings the reply back.
6. As Demo Business Owner, edit Bannock Bakehouse, then print its window sign at `/business/bannock-bakehouse/poster`.

---

## How to run it locally

Steps for Linux or macOS with Python 3. No real secrets are in the repo; `.env.example` lists the settings.

```bash
git clone https://github.com/melchior729/khacks-track4 && cd khacks-track4
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optionally set ANTHROPIC_API_KEY; without it Ask Fergie falls back to plain search
python run.py          # then open http://127.0.0.1:8787
```

The runtime database in `runtime/db/` is built from `data/seed/` on first run.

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
| C1. Logins, with roles enforced on the server | Done | `/login` (one-click demo accounts and username sign-in) and `/signup`. Every protected route checks the role on the server through the `require_role` decorator in [app/app.py](../app/app.py) before doing any work. Visitors are sent to `/login`; signed-in users without the role get a 403. Passwords are stored as hashes, repeated wrong sign-ins are blocked for 15 minutes, and cross-site form posts are refused. | 1:06 |
| C2. Business directory, useful without logging in | Done | `/business` (search by name, browse by category, filter to open now) and `/business/<id>` with hours, address and contact. Phone, website, booking and social links go to the business's own pages. Closed and seasonal businesses say so. Also `/search`. | 0:06 |
| C3. Claimable business pages that verified owners can edit | Done | The Claim button on a business page (`POST /claim/<id>`), admin verification in `/queue`, and live owner edits (`POST /edit/<id>`). Each fact shows its source and date, and owner edits are stamped "verified owner". | 1:30 (claim), 2:02 (live edit) |
| C4. Community board, with shareable posts | Done | `/board`, `/board/post` and `/board/<id>`. Post pages carry Open Graph tags and a share image, so links preview well, plus Copy Link and Print Flyer buttons. | 1:06 (post), 2:02 (share) |
| C5. Admin review queue | Done | `/queue`. Posts, replies, claims and suggested edits from anyone but a verified owner wait there, along with reported replies and Plus requests. Only a verified owner's edits to their own business skip it. | 1:44 |

---

## Modules we chose to build

| Module | What it does | Where to see it |
|---|---|---|
| 1. Ask Fergie AI, with Business Owner mode and an MCP server | Ask a question in plain words and get an answer built only from the town's public data, with a link to everything it names. Business Owner mode answers questions about the owner's own business. The same tools are served over MCP, so a resident's own AI assistant can connect to the town. | `/ask`, `/ai` (connection guide), `/mcp`. Code: [app/ask_fergie.py](../app/ask_fergie.py), [app/public_slice.py](../app/public_slice.py), [app/owner_slice.py](../app/owner_slice.py), [app/mcp_server.py](../app/mcp_server.py) |
| 2. Owner analytics and Fergie Plus | A dashboard for each verified owner: views, leads and how people reached them. Fergie Plus ($15 a month) adds how people found the page, where they're from, busy times and search terms. | `/dashboard/owner/bannock-bakehouse` as the demo owner. Code: [app/analytics.py](../app/analytics.py), [app/plus.py](../app/plus.py) |
| 3. Corkboard print sheets and QR codes | One-page US Letter sheets with QR codes: a window sign for every business, a tear-off flyer for a board post, an event poster and a weekly bulletin. Scans come back to the site and show up in the owner's analytics. | `/business/<id>/poster`, `/board/<id>/flyer`, `/events/<id>/poster`, `/bulletin`. Code: [app/qr.py](../app/qr.py) |

Events, town notices and `/explore` are built too, but we left them off this list because they mostly display the seed data.

### What Makes Each One Deep

**Ask Fergie and MCP.** The model never touches the database. It gets seven read-only tools over the same public data a visitor sees, so when an admin removes a post or reports hide a reply, it leaves the AI's answers too. Owner mode adds three tools locked to one verified owner's business that return only the same grouped figures as the dashboard, so no prompt can get an individual visitor out of it. The model is told the current Fergie date and time, must link everything it names, and is told to list businesses neutrally. With no API key or a model outage, it falls back to plain search. The tools are also a standard Streamable HTTP MCP server, so any MCP client gets the same answers.

**Owner analytics.** The hard part is what it refuses to show. Nothing is counted without consent. A search term needs 3 different people, a neighbourhood needs 3 different residents, a lead rate needs 10 visits, and a comparison needs 5 similar businesses. Visits from the owner, their staff and admins don't count. Plus adds categories, never smaller groups and never ranking. It needs admin approval and is tracked as owed, with nothing charged.

**Corkboard.** Every sheet's QR code is made on our own server ([app/qr.py](../app/qr.py)), so no outside QR service sees the links. Every code links back with `?ref=qr`, and those visits show up as "QR Codes" on the owner's Plus dashboard, so a shop can see whether its window sign works.

---

## Data

| Dataset (manifest id) | Kind (fetched, synthetic, hand-entered) | Source and license | Why you needed it |
|---|---|---|---|
| fergie-seed | synthetic | Track seed data, The Unlicense | Required |
| census-2021-weights | fetched | Statistics Canada, Census Profile, 2021 Census of Population (Centre Wellington), Statistics Canada Open Licence. Fetched by `data/open/fetch_census_weights.py`. | It came with the track and is listed in the manifest. Our app code doesn't read it; the seed's profile mixes were weighted from it. |
| met-open-access-works | fetched | The Metropolitan Museum of Art Collection API, CC0 1.0 (works flagged public domain). Fetched by `data/open/fetch_met_works.py`. | It came with the track and is listed in the manifest. Our app code doesn't read it; it is stand-in art for the site's creators. |

We added no datasets of our own. Runtime changes (posts, claims, edits, reports, activity) live in SQLite tables and are never written back to `data/seed/`.

**Output of `python data/check_data.py`:** 0 flag(s), 1 warning(s) after the app has run once (0 flag(s), 0 warning(s) on a fresh clone)

The warning is `runtime/db/portal.sqlite3`: the git-ignored runtime database the app builds from `data/seed/` on first run. It isn't a dataset and isn't in the repo.

---

## Principles

**1. Useful without an account.** Everything public works signed out: the directory, events, town notices, the community board, `/explore`, `/ask`, `/bulletin` and `/mcp`. An account is only needed to post, reply, report, claim or suggest an edit.

**2. Don't stand in the way.** Business pages link straight to the business's own website, phone, booking page and social pages ([app/templates/business_detail.html](../app/templates/business_detail.html)). Local news on `/explore` links to the outlet's own story, and community groups link to their own pages ([app/templates/explore.html](../app/templates/explore.html)). Ask Fergie links to the page of every business it names, and those pages link onward.

**3. Tell the truth about everyone.** Every business fact shows its source and date. Owner edits are stored as overlay rows stamped "verified owner", so the seed is never changed in place. Anyone signed in can flag a mistake by suggesting an edit, and residents can report a reply for spam, being off topic, being unkind, sharing personal info or being wrong. A closed business says so on its page, in its structured data and in AI answers. When an admin removes something, it leaves lists, search, pages and the AI and MCP tools at the same time, because they all read the same data.

**4. Groups, not people.** Tracking starts only after a visitor accepts the cookie banner, and declining logs nothing. Owners see counts, never people, behind the thresholds listed under Modules. Owner mode in Ask Fergie reads the same grouped data. Sign-up asks for a username and password and collects no email.

**5. Fair to every business.** Listing, claiming, live edits and QR window signs are free. Plus only adds deeper analytics on the owner's own dashboard. It adds no badge and never changes order in search, the directory, the AI or MCP. The search tool tells AI assistants that no business is ranked above another, and Ask Fergie is told to list matches neutrally and never call one the best.

**Where it could hurt someone, and what we did.**
- A board post or reply can expose a person (a phone number in a lost-pet post, a complaint naming a neighbour). Every post and reply waits in the admin queue before anyone sees it. Once a reply is up, a Personal Info report hides it at once, and reports from 3 different people hide it, until an admin removes or keeps it ([app/tests/test_reports.py](../app/tests/test_reports.py)).
- Search terms can contain personal details. An owner sees a term only after 3 different people have used it.
- A QR code printed with a local address would send people nowhere. The public address comes from `FERGIE_PUBLIC_URL`, or from the request headers behind a proxy, so it must be set correctly on the live site.
- The AI could invent facts. It answers only from tool results and links everything it names, so a reader can check.
- A stolen claim could rewrite a listing. No owner edit goes live until an admin verifies the claim, and admins can revoke an owner.

**Hard calls where principles conflicted.**
- Keeping people safe against speed: every post and reply is reviewed, so posts take longer to appear.
- Analytics depth against groups, not people: the thresholds mean a small business sees fewer figures, and Plus unlocks more categories but never smaller groups.
- Plus revenue against fairness: we sell only extra analytics on the owner's own dashboard, never placement.
- Protecting people against fairness to the writer: one Personal Info report hides a reply straight away, so one person can hide a fair reply until an admin looks. We accepted that because a phone number left up overnight does more harm than a fair reply hidden for a few hours, and Keep Reply restores it.
- Open reading against knowing who posted: anyone can read, but posting needs an account so an admin knows who to act on.

---

## Key decisions and tradeoffs

- **Server-rendered Flask and SQLite**, for crawlable HTML, structured data and simple setup. We gave up multi-worker scaling: gunicorn runs 1 worker with 4 threads ([Procfile](../Procfile)).
- **Our own QR encoder** instead of a library like segno. It is checked by scanning with a standard decoder (shown in the video), but a maintained library would be the safer choice.
- **Claude Haiku through the Anthropic API for Ask Fergie**, with a plain-search fallback when there is no key or the model is down. The code can also use an OpenAI-compatible provider if no Anthropic key is set ([.env.example](../.env.example)).
- **A standard MCP server** at `/mcp` instead of a custom API, so any MCP client can connect.
- **Seed data is never edited.** Runtime changes live in SQLite overlay tables with a source and date for each field.
- **Consent before counting.** A visitor who hasn't answered the cookie banner isn't counted, so owners see fewer visits than really happened.
- **Username and password with no email**, because the portal never sends email.

**Shortcuts used:**
- One-click demo accounts for the three roles.
- No password reset or account recovery.
- Plus payments are tracked as owed. Nothing is charged.

---

## What's not done

- Recommendations for residents. The tracking section of `REQUIREMENTS.md` describes using what the portal learns for recommendations; today we use it only for owner analytics. Next would be a "People Also Looked At" row on business pages, shown only once 3 or more different people looked at both businesses.
- Comment voting, with vote-based sorting and filters on the board.
- Reporting covers board replies only. Board posts are reviewed before they go up, but once approved, posts and business comments can't be reported yet.
- [app/app.py](../app/app.py) is one large file (about 3,000 lines) and should be split into blueprints.
- Swap the QR encoder for a maintained library.
- SQLite with a single worker would need Postgres to scale out.
- The runtime database resets on each deploy.

---

## How we used AI

Tools: Claude Code and Google Antigravity. They wrote most of the code. Abhay set the product direction, design and UX, and tested every flow by hand. They helped most with work that is slow to get right by hand: the QR encoder, the Schema.org mapping, the MCP protocol and the test suite. The product itself uses Claude Haiku at runtime for Ask Fergie.

Where we overruled the AI:
- It baked `127.0.0.1` into printed QR codes, which would have sent every scan nowhere. We made the public address configurable and proxy-aware.
- It built removal for posts, events and listings but not for town notices. We added admin removal for notices.
- It filled the site with filler copy: disclaimers, "fictional" labels and billing notes. We cut it so pages read like a real town's site.

---

## Work we didn't make

| What | Source | License |
|---|---|---|
| Landing page hero image: *The Old Mill*, George Inness, 1849 (`app/static/img/old-mill-inness-1849.jpg`, resized to 2400px) | Art Institute of Chicago, via [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:George_Inness_-_The_Old_Mill_-_1939.388_-_Art_Institute_of_Chicago.jpg) | Public domain |
| Share image `app/static/img/og-card.jpg`, a 1200x630 crop of the same painting | Same source as the hero image | Public domain |
| Jost typeface (landing page wordmark) | [Google Fonts](https://fonts.google.com/specimen/Jost) | SIL Open Font License 1.1 |
| Flask, Werkzeug, Jinja2, itsdangerous (Python web libraries) | [Pallets](https://palletsprojects.com/), via PyPI | BSD-3-Clause |
| tzdata (time zone database for Python) | PyPI | Apache-2.0 |
| anthropic (Python SDK for the Anthropic API) | PyPI | Apache-2.0 |
| gunicorn (production web server) | PyPI | MIT |
| Claude Haiku via the Anthropic API (used by Ask Fergie) | Anthropic, a hosted service | Used under Anthropic's commercial terms |
| Fergie seed data (`data/seed/`): the town, its businesses, events, notices and board posts | Provided by the track organizers | The Unlicense |
| Interface icons: inline SVGs in the line style of Feather Icons, some (like the moon and printer) closely following Feather's shapes | [Feather Icons](https://feathericons.com/) | MIT |
| pytest (test runner, development only) | PyPI | MIT |
| Used only in the demo video, not part of the product: Schema.org Validator, the qr-scanner demo page by Nimiq, and Claude.ai | [validator.schema.org](https://validator.schema.org/), [nimiq/qr-scanner](https://github.com/nimiq/qr-scanner), [claude.ai](https://claude.ai) | Third-party services and tools; qr-scanner is MIT |

---

## Bonus bounties claimed

| Bounty | Evidence | Video timestamp |
|---|---|---|
| 1. The Lighthouse Keeper | Every business page carries Schema.org JSON-LD: its type from the seed's `schema_type`, address, geo, opening hours with holiday exceptions and seasonal dates, contact details and `sameAs` links. A closed business is marked closed. Events carry Event JSON-LD with the right status (scheduled, cancelled, postponed, rescheduled or moved online), and approved board posts carry it too. Pages have canonical URLs and Open Graph tags, and the site serves `/sitemap.xml`, `/robots.txt` and `/llms.txt`. Code: [app/structured_data.py](../app/structured_data.py). Tests: [app/tests/test_structured_data.py](../app/tests/test_structured_data.py). To check, paste a business URL from the live site into validator.schema.org. | 0:22 |
| 2. Teach the Town to Fish | `/mcp` is a Streamable HTTP MCP server with seven read-only tools (`get_town_info`, `search_businesses`, `get_business`, `list_upcoming_events`, `list_town_notices`, `search_community_board`, `get_board_post`), so a resident can connect Claude or another assistant to the town. `/ai` walks them through it: what MCP is, the address to paste, steps for ChatGPT, Claude, Perplexity and others, questions to try, and what the assistant can and can't see. Owner mode in Ask Fergie lets an owner question their own analytics in plain words. Code: [app/mcp_server.py](../app/mcp_server.py), [app/templates/ai.html](../app/templates/ai.html), [app/owner_slice.py](../app/owner_slice.py). | 0:52 |
| 3. The Corkboard at the General Store | One-page US Letter sheets: a window sign for every business (`/business/<id>/poster`), a tear-off board flyer (`/board/<id>/flyer`), an event poster (`/events/<id>/poster`) and a weekly bulletin (`/bulletin`). Their QR codes are made on our own server ([app/qr.py](../app/qr.py)) and link back with `?ref=qr`, and those visits appear as "QR Codes" on the owner's Plus dashboard. To see it: as Demo Business Owner, click Get Fergie Plus on `/dashboard/owner/bannock-bakehouse` and send the request; as Demo Admin, approve it in `/queue`; then the owner's Visitors tab shows the QR Codes row. A signed-out visit to the sign's link (it ends in `?ref=qr`), with cookies accepted, adds one. The owner's own visits don't count. | 2:20 |
