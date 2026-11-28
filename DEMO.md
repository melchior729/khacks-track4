# DEMO — Fergie, the town portal (K-Dub Hacks 2026 · Track 4)

**The pitch.** Ask how things work in a small town and you hear "check the Facebook group" — the town's front door to the internet belongs to someone else. Fergie is a small town's own front door: a server-rendered Flask portal where neighbours find a plumber, see what's on this weekend, and read what the Town itself is saying — and where **every business fact carries provenance**. Every field on a business page shows a little chip: *where the fact came from* (Fergie Business Registry, seed import, verified owner) and *how old it is* ("as of 2026-11-02"). Residents post to a moderated community board, claim unclaimed businesses, and admin-verified owners can edit their own page live, with the edit stamped `verified owner · <who>` on the public page the moment it's saved. Nothing goes public without an admin approving it, activity logging only runs if the visitor consents, and the whole thing is built to be judged on what a five-minute visit actually does for the town.

---

## Run it (PowerShell)

```powershell
cd D:\hackathon\track4
& 'D:\hackathon\track4\.venv\Scripts\python.exe' run.py
```

* Serves on **http://127.0.0.1:8787** (debug off). `run.py` has no port argument; to pick a port, set the environment variable first, e.g.:

  ```powershell
  $env:FERGIE_PORT = '8791'
  & 'D:\hackathon\track4\.venv\Scripts\python.exe' run.py   # now on http://127.0.0.1:8791
  ```

* Set `FERGIE_SECRET` in production; a dev fallback is used if unset.

Open **http://127.0.0.1:8787/** (or the port you set). No account is needed to browse.

## Demo logins (one click each)

On `/login`, press one button — no passwords; the form POSTs `demo=demo_admin|demo_resident|demo_owner` and signs a session cookie:

| Button | Signed in as | What this account can do |
|---|---|---|
| **Demo admin** | Demo Admin | Sees the Review queue (/queue) and admin dashboard; approves/rejects posts, replies, edit suggestions, and ownership claims |
| **Demo resident** | Demo Resident | Posts to the board, replies, claims unclaimed businesses, suggests edits |
| **Demo business owner** | Demo Owner | Verified owner of the Bannock Bakehouse — edits that page **live** |

* Private pages enforce roles **server-side**: `/queue` and `/admin` redirect anonymous visitors to `/login?next=…` and return a clean 403 page for signed-in users without the role.

---

## 5-minute judge walkthrough

### 0 · The front door (30 s) — http://127.0.0.1:8787/

* The landing page mixes today's highlights: upcoming events, latest Town notices, and recent approved board posts.
* Notice the site footer promise: *"every fact on this site says where it came from and when."* The rest of the tour is that promise, made visible.

### 1 · Directory with provenance chips (~1 min)

* **Directory → http://127.0.0.1:8787/business** — works logged-out, 90+ seeded businesses, `?q=`/category filters, "Open now" badges computed from each business's declared hours (America/Toronto).
* Query **`?q=bakery`** (or type in the search box) → **Bannock Bakehouse**.
* On the business page, scroll to **"Where this page's facts come from"**. It's a provenance table: each field (name, address, phone, hours, attributes, …) shows its **source** and an **as-of date**, e.g.

  * name / address / phone → *Fergie Business Registry (fictional)* · *as of 2025-03-01*
  * hours → *seed import* · *as of 2025-03-01*
  * on owner-edited pages: `verified owner · u_demo_owner` · *as of 2026-11-02*
* The search side is clean too: **&/search?q=bannock** lists business, event, notice and board hits with one search box.

### 2 · Board post → moderation queue → public (~1.5 min)

1. **Sign in as Demo resident** (one click).
2. **Board → Post** (`/board/post`). Pick a kind (e.g. *Lost & found* — a grey tabby on Alder Street), give it a title and body, submit.
3. The post is **held for review**: your board still shows it only as pending (visible to you and admins, `status=pending`).
4. **Sign out → sign in as Demo admin** → **Queue** (`/queue`). The new post sits there with author, snippet, and Approve / Reject buttons (next to anything else waiting: replies, suggested edits, claims).
5. Click **Approve** → the post is immediately on the public **/board**, shareable at a stable link like `/board/p_<id>`, with threaded replies.
6. Show the server-side gate: signed out, **/queue** bounces anonymous visitors to the login page rather than leaking the list.

### 3 · Claim → admin verify → owner live edit (~2 min)

Worked example with **Lucky Dragon Restaurant** (seeded `unclaimed`; Bannock Bakehouse is demo_owner's page if you'd rather start from the verified side):

1. **Sign in as Demo resident** → open **/business/lucky-dragon** → **"Claim this page"**: add a one-line note ("We run the kitchen — can verify hours and menu") and submit. The claim pages stay unchanged; only an admin can flip the switch.
2. The claim lands in the **Review queue**. **Sign in as Demo admin → /queue → Approve** the claim. The queue item records who verified; the business page now shows *claim status: verified* — with provenance, and the seed file itself is never modified (runtime overlay).
3. **Still signed in as the (now verified) owner**, on the same business page, use the edit form: change **Hours note** to something like *"Confirmed by the kitchen: open to 9 on hockey nights."* → **Save**.
4. **Live**, not queued: the flash says *"Saved live"*, and the public page immediately shows the new value, stamped `verified owner · u_demo_resident` with today's **as-of** date in the provenance table. Refresh — it's there for everyone, attributed. (Any resident without ownership who tries the same edit only queues a *suggestion* for the admin.)
5. Check the seed file lives: `data/seed/businesses.json` is untouched — every live change is an attributed overlay row, so provenance always reads through.

### 4 · Events & notices (~45 s)

* **Events → /events**: upcoming events (default 7 days, `?days=N` to widen) with venue links and organizer attribution; each event has its own detail page.
* **Notices → /notices**: the Town's official feed — road closures, water main breaks, snow clearing — each item tagged with severity badge, street/neighbourhood, issued/resolved timestamps, and the issuing source (*Town of Fergie (fictional)*).
* Search ties it together: **/search?q=** finds across businesses, events, notices and the board in one result list.

### 5 · The receipts (30 s)

* **/data/manifest** — the data manifest ("Where our facts come from" in the footer): datasets, kinds, sources, licenses.
* **/privacy** — the consent banner decision, what activity logging records and when (only after "Accept"; declining or ignoring logs nothing).
* **/health** — `{"status": "ok"}`.

---

## Real vs simulated

| Real | Simulated |
|---|---|
| Flask SSR app, signed-cookie sessions, server-side role gates, SQLite runtime store (`runtime/db/portal.sqlite3`, feed says nothing about sessions; runtime is git-ignored) | The **town and all 90+ businesses, users, events, notices and posts are fictional seed data**, loaded read-only from `data/seed/` |
| Moderation, claims, ownership verification, live owner edits, provenance rows, open-now, consent-gated logging all run against the real store | "Fergie Business Registry", "Town of Fergie" and similar *sources* are fictional names standing in for the real data suppliers a deployed town would have |

Nothing in the demo steps above is faked for judges: the same pages, queues and provenance rows are produced on every fresh boot. Try it — delete `runtime/db/portal.sqlite3`, restart, and the whole story resets cleanly.

---

## Odds and ends for a detached copy

* Clone this repo and the branch carries the same five demo roles; `git branch --show-current` will print whichever branch you're on (e.g. `demo-docs-judge-walkthrough` in the working copy this doc was verified from; `main` from a fresh clone).
* Searches with an empty `?q=` return the full listings rather than an error — by design.
* POST bodies are capped at 1 MB.
