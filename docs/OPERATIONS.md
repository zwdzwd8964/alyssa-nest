# OPERATIONS — running, testing, and debugging Nest

> Hard-won operational knowledge, distilled from the debug/ops chat. This is **not** governance and it
> binds no one — it is the lore you would otherwise have to rediscover by losing an afternoon.
> Whoever is holding the Debug/Diagnose/Present niche (NORTH_STAR §8) should read it.
>
> *Provenance: salvaged 2026-07-14 from `.orchestra/lanes/{tester,diagnostician}.md` when the
> coordination bylaw was removed. The bylaw is preserved on branch `orchestra-dormant`.*

---

## 1. The local test instance (:8964)

```sh
set -a; . ./.env; set +a
python -m uvicorn nest.web.app:app --host 127.0.0.1 --port 8964
```

**The `set -a` matters.** The app does **not** auto-load `.env`. Without `NEST_OPENAI_API_KEY` +
`NEST_GMAPS_BROWSER_KEY` + `NEST_GMAPS_ROUTING_KEY`, maps silently fall back to the SVG pin-board —
**which reads as a FALSE fail.** You will spend an hour debugging a map that is working fine.

**Relaunching:** kill the process on 8964, relaunch. Template (`.html`) and static (`.css`) edits are
hot — Jinja re-reads per request, no restart. Only `app.py` / Python changes need one.

---

## 2. The architectural mental model most bugs live in

**Single uvicorn worker + SQLite.** Any synchronous LLM/vision call **on the event loop blocks the
whole site.** This caused the G10.1 multi-minute freeze; the fix was making vision a background job.

> **Rule: any long / LLM / vision endpoint MUST be a background job.**

**Reproduce first, then hypothesize.** Borrow the :8964 instance.

---

## 3. The regression harness

`tests/` holds the foundational suites (scoring, honesty, dedup, dedup_integration, routing,
subway_graph, map, capture, capture_toolkit, discovery, feedback, search, suggestions, web, nyc_rules)
plus per-generation `test_g61 / g7 / g8 / g9 / g10 / g11 / g12 / g13`.

The green-count baseline has only ever grown: **4 → 140 → … → 190 → 220+**. **Treat the current green
count as a regression tripwire on every new HEAD.** It has never gone down; if it does, something broke.

*(Known exception: `test_routing` fails environmentally — pre-existing, not a regression.)*

**Back up the DB before any migrating or risky run:**

```sh
cp data/nest.db data/nest.db.pre-<tag>.bak
```

Existing tags: `pre-capture-sync` / `pre-g4` / `pre-g5` / `pre-g8` / `pre-g9`. Local `data/nest.db` is
git-ignored and **diverges from Railway by design**.

---

## 4. 🔴 The prod-deploy footgun

> **`railway up` ships the WORKING TREE, not a merged commit.**

This means the deploy tool **structurally bypasses branch protection**. Nothing you did not intend can
be stopped by git. So a deploy to live listings should be: **land it on `main` first → smoke-verify the
running system → then deploy.** Deploying a dirty working tree is how production ends up running code
that is in no commit anywhere.

*(This is exactly how prod came to be running an unmerged G14 preview on 2026-07-13.)*

---

## 5. Evidence style — a PASS means the system was RUN

Cite an actual run, never an impression:

> *"POST 0.007s; GET / ~0.4s during a background job; Stop cancelled a corpus job at 1/144;
> 190 tests green; 0 URLs missing."*

**A PASS means the system was run. Never "it looks right."**

---

## 6. Worked exemplars — the standard for a diagnosis

- **sidebar-scroll** — `.sidebar` was `position: sticky; top: 78px` with **no height bound** → the lower
  filter controls were unreachable.
- **G10.1 freeze** — async vision routes made synchronous, un-timed OpenAI calls on the event loop → the
  single worker blocked → **the whole site froze** during a corpus run.
- **`is_no_fee` data bug** — 462 / 480 rows were `False` purely from the `INFER` default → fixed to
  `NULL` (the honest default: *absence is not proof*).
- **adversarial-review causes** — `.ppslide[hidden]` defeated by an author `display: block`; `esc()`
  missing the double-quote character; degraded / `raw_only` rows wrongly treated as cache HITs.

**A diagnosis is worth its name when it carries:** reproduce → **≥2 hypotheses, each with a stated
confidence** → the cheapest discriminating experiment → confirmed (or most-probable) root cause + a fix
**direction** + a **blast-radius estimate**.

> **The blast-radius estimate is the one people skip, and it is the one that costs money.** The
> `e11308f` vision hotfix named 3 fix points; there were **9, across 5 files**. The three it patched
> shipped as "fixed" for a week while 400 photos stayed invisible and the API was re-billed.

---

## 7. Access control — the shared token (G15.3)

The Human's decision (2026-09-29): the public deploy locks **only the maker's tools** behind one
shared token. Alyssa's everyday pages — list, map, top picks, compare, a listing + its feedback,
intake, preferences, "Tell the maker", Fossils, **Memory** (her outbound-call audit, I3) — never ask
her to log in.

**What is locked** when `NEST_ACCESS_TOKEN` is set: everything under `/develop/` (except her "got it"
on the shipped ribbon, `POST /develop/inbox/{id}/ack`) and `/dev/`; `/export` (the hub sync feed);
`POST /capture` and `/capture/endpoint`; `/search/keys` and `POST /search` (paid discovery); the
`POST /duplicates/*` actions; FastAPI's `/docs`, `/redoc`, `/openapi.json`. The full, explicit table is
`ROUTE_POLICY` in `nest/web/auth.py`; `tests/test_g15_3_access.py` fails if any route is missing from it,
so **a new route must be added to that table** (public or locked, on purpose).

**Local stays open.** With `NEST_ACCESS_TOKEN` unset (local dev, the test suite) the gate is a
pass-through and everything behaves exactly as before G15.3.

- **Set it (Railway):** add `NEST_ACCESS_TOKEN` in the service Variables — a long random value:
  `python -c "import secrets; print(secrets.token_urlsafe(32))"`. It is read from the environment only
  (never from the settings table).
- **Log in:** footer → **Log in** (or `/login`), paste the token. The browser keeps a derived key
  (HMAC of the token), never the token, for a year. A logged-out click on a locked page lands on
  `/login` and returns afterwards; a locked API call gets `401 {"ok": false, ...}`.
- **Scripts / curl:** send `X-Nest-Token: <token>` or `Authorization: Bearer <token>`.
- **Extension:** Options → **Access token** (stored in `chrome.storage.local`, sent as `X-Nest-Token`).
  **Rollout order:** on *every* device that captures (the maker's and Alyssa's), pull, reload the unpacked
  extension so `chrome://extensions` shows **1.2.0**, and paste the token — all *before* setting
  `NEST_ACCESS_TOKEN` on Railway. A 1.2.0 extension that sends a token works against a hub that has none
  yet, so this order is safe. From 1.2.0 on, a missing or wrong token gets a 401 and a red toast (once per
  tab; saving the token in Options then re-captures the page). **A 1.1.x extension shows nothing:** it
  drops every refused capture silently (console only), and the server cannot make it show an error — so
  a device left on 1.1.x just stops capturing.
- **Bookmarklet:** only a logged-in viewer of `/capture` or `/intake` gets one. It carries a
  **capture-only key** derived from the token (`auth.capture_value`, HMAC of the token), never the token:
  it runs inside the StreetEasy page and syncs with the browser's bookmarks, so it can add captures and
  nothing else (no /export, no paid runs, no key writes). Still personal; don't share it. Rotating the
  token revokes it; a refused bookmarklet says to log in and drag a fresh one. Prefer the extension.
- **Local sync from the hub:** set `NEST_HUB_TOKEN` (= the hub's `NEST_ACCESS_TOKEN`) on the local
  machine before launching; Develop → Sync sends it as `X-Nest-Token`. A refusal is logged on the Sync
  page ("the hub needs an access token ...") and nothing changes locally.
- **Cross-site forms are refused, even locally.** A maker-tool POST (any locked route) that the browser
  marks as sent by another site (`Sec-Fetch-Site`, else an `Origin` that is not this host) gets a 403
  whether or not `NEST_ACCESS_TOKEN` is set — otherwise any web page could make an open local instance
  POST to `/develop/sync` with its own hub URL and receive `NEST_HUB_TOKEN`. A hub redirect to another
  host never carries the token either (`nest/sources/_http.py`).
- **Rotate:** change `NEST_ACCESS_TOKEN` on Railway and redeploy/restart. Every browser session ends
  (the cookie is derived from the token); re-paste the token in the extension, re-drag the bookmarklet,
  and update `NEST_HUB_TOKEN` locally.
- **Brute force:** WRONG tokens are limited per client address — 10 wrong `POST /login` tries and 20
  wrong header tokens a minute (in memory, one worker). The right token (or a session cookie) is checked
  first and is never refused: behind Railway's proxy every visitor may share one address, and a
  "block everyone" limit would let any stranger lock the extension, bookmarklet, hub sync and log-in
  out. What resists guessing is the token's length — use the 32-byte value above; the app logs a
  warning at startup if `NEST_ACCESS_TOKEN` is shorter than 24 characters.
- **Google routing has a daily budget.** The map, compare and the commute anchor stay open, so an
  anonymous visitor could otherwise keep moving the anchor and bill Google on every reload. The one
  routing choke point (`nest/sources/routing.py`) refuses to send once today's (UTC) metered Google
  calls in `api_usage` reach `NEST_GOOGLE_DAILY_CALL_CAP` (default 1000, the Human's choice on
  2026-09-30). Only listings with coordinates are routed: ~390 of production's ~778 on 2026-09-30,
  so one fresh anchor is ~16 matrix calls per travel mode, ~48 across all three (the busiest Google
  day so far was 15 calls). Past it, new
  commute lookups use the labelled offline estimate (not cached, so live numbers return after
  midnight UTC) and the map's status line says the budget is used up. Set the variable to change it.
- **Open pages never offer a locked button.** A logged-out viewer sees no maker controls on an open
  page (the duplicate confirm/split/merge/dismiss buttons, running a search, the API-key form, the
  empty-list sample loader) — a quiet "Log in" link instead, or nothing where a link would be noise.
  Everything they act on (fold members, conflicts, duplicate pairs, the sources) stays visible.
  `tests/test_g15_3_open_pages.py` renders every open page logged out and fails on any form / hx-* /
  fetch target that `auth.classify` locks (Import's `POST /capture` is the one allowed, hinted case).

---

## 8. The G15.3 one-time migration and its safety backup

On the first start of a G15.3 build, `services.run_g15_3_startup` (app lifespan) derives scoring
signals from stored evidence and re-links fake route-keyword units — once, gated by the settings
marker `g15_3_signals_derived`, then re-scores. **Before it changes anything** (marker unset and at
least one listing) it writes a consistent copy of the live DB with the SQLite backup API to
`<NEST_DATA_DIR>/backups/nest.pre-g15.3-<UTC YYYYmmdd-HHMMSS>.db` — on Railway, `/data/backups/`.

- **Where it is recorded:** the migration's `decision_log` entry (Develop → Memory, event `migration`)
  names the backup path and its size in bytes.
- **If the backup fails** (disk full, permissions, a copy that does not verify) the migration is
  **deferred**: nothing is changed, a `migration` entry says "DEFERRED ... safety backup failed", the app
  starts normally, and the next start retries. The copy is also refused up front when, after it, less
  free space than the DB's own size (min 32 MiB) would remain — production (83 MB DB, 345 MB free)
  passes; free space first if you ever see the deferral.
- **Never again:** once the marker is set, no further backup is taken on any start.
- **Rolling back** is the Human's call (I7): stop the service, then copy the backup over the live
  `nest.db`. The backup file is never deleted by the app.

---

## 9. G17 datasets: several databases, one active for everyone

`data/databases.json` lists the datasets and names the active one; `nest.db` is registered as `main`,
new datasets live in `data/databases/<id>.db`. With no `databases.json`, Nest runs exactly as before.
`NEST_DB_PATH` pins one file and turns switching off (tests rely on it; it is also the rollback lever
below). Everything else is on the Preferences -> Datasets page. Nothing there deletes anything.

### First use: archive today's data and start a new dataset (local)

1. **Only G17 may run on `data/`.** Stop every older Nest server first (`netstat -ano | grep :8964`,
   then stop that PID). An older build ignores `databases.json`, keeps writing into `nest.db` and
   names no dataset in its capture toast.
2. Start :8964 from a G17 checkout (see §1; `NEST_DB_PATH` must be UNSET).
3. Check that the navigation chip says "Dataset: Main" and that no vision job is running.
4. Preferences -> Datasets -> "Archive and start new" (the suggested names come from the capture
   dates). A safety copy goes to `data/backups/nest.pre-main-archive-<stamp>.db` first.
5. Set the new budget under Preferences. The new dataset only pulls hub listings captured after it
   was created.

If the Datasets page ever reports "N listing(s) were added to '<name>' after it stopped being active",
something other than this server wrote into that dataset: an older build or a second server. Find it.
A capture or note that was still being saved at the moment of the switch lands in the dataset it
started on; that is by design, and rows created within two minutes of the switch are not counted.
If the Datasets page reports `databases.json` damaged or missing, fix it in place or restore
`data/databases.json.bak` (Nest writes that copy on every save). Do not move it out of the way: with
dataset files present, Nest refuses to start a new registry over them.

### Rolling back to a pre-G17 build

1. Confirm no vision job runs. Note `active` and its `file` in `data/databases.json`.
2. Stop every Nest server that uses `data/`.
3. While all are stopped, copy `data/nest.db`, `data/databases/*.db` and `data/databases.json` into
   `data/backups/pre-g17-rollback-<stamp>/` and run `PRAGMA integrity_check` on each copy.
4. Leave `databases.json` and `data/databases/` exactly as they are: the old build never reads them, and
   G17 needs them back. Never copy or rename a dataset file over `nest.db`.
5. Check out the old commit. If the active dataset is NOT `main`, start the old build pinned to it:
   `set -a; . ./.env; set +a; NEST_DB_PATH="$PWD/data/databases/<active file>.db" python -m uvicorn
   nest.web.app:app --host 127.0.0.1 --port 8964`. Without the pin it would serve and capture into the
   archive (`nest.db`).
6. One test capture: the count rises in the pinned file, and `nest.db`'s `max(id)` does not change.
7. Rolling forward: stop the server, check out G17, start with `NEST_DB_PATH` UNSET, and check that the
   chip names the registry's active dataset.

On Railway: G17 has run on the hub since 2026-10-08, and since 2026-10-15 the hub has datasets —
`/data/databases.json` lists `main` ("Archive · Jul–Oct 2026", `/data/nest.db`) and the active
`nyc-under-2000-oct-2026` (`/data/databases/nyc-under-2000-oct-2026.db`, uploaded from the local Nest
with the hub's preferences and settings). Switching back is "Use this one" on the hub's Datasets page.
A rollback to a pre-G17 build first sets the Railway variable `NEST_DB_PATH=/data/databases/<active
file>.db`, then redeploys the previous deployment from Railway's history; without the pin the old
build serves and captures into `nest.db`. Never run `railway up` without `-p/-s/-e` (§4).

## 10. Harvesting a StreetEasy search (Add → Harvest)

Collecting a whole search (borough/neighborhood, rent cap, bedrooms) through the capture extension,
a click per batch of ≤ 5 pages in the maker's own Chrome: **`docs/HARVEST.md`** (the method, the §6
boundary it keeps, and the lessons — above all the Chrome-profile trap: Chrome opens command-line
pages in the last-used profile, which may not have the extension). Local Nest only; runs and logs
live in `data/link-opener/runs/`.
