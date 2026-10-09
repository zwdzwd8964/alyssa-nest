# G17 — Several databases: choose which dataset Nest uses

**Design doc, then record.** §1–§5 are the design the Human approved on 2026-10-05 (kept as approved);
§6–§10 record what was built, the three adversarial review rounds and what is still open. Parent: G16
(`f91caab`, branch `feat/g16-unit-identity`). Mode: **Open / complement** — one new capability on one spine, no tournament
(NORTH_STAR §5 v1.3). Governed by NORTH_STAR v1.4; no amendment.

## 1. Origin (2026-10-05)
Alyssa's budget may have changed, so the 649 listings captured July–October 2026 under the old criteria may
no longer be useful. They must not be deleted (I6). The Human asked to archive them into an "old" database,
start a fresh database for new captures, and choose in the app which database Nest uses.

## 2. Requirements (the Human's decisions, 2026-10-05)
| # | Requirement |
| --- | --- |
| R1 | Several databases live side by side; none is ever deleted. |
| R2 | ONE global active database. Every page, score, ranking, capture and maker tool uses it; a switch changes it for everyone. |
| R3 | Captures (extension, bookmarklet, Save-As import, hub sync) write into the active database, and the capture confirmation names it. |
| R4 | "Archive" and "working" are labels only: every database is readable and writable, and the labels can be swapped at any time. |
| R5 | Alyssa can switch too, so the switch lives on a page she can open. |
| R6 | The top navigation always shows the active database's name; clicking it opens the switch page. |
| R7 | A new database starts with a copy of the active database's preferences and settings (budget, commute anchor, weights, …); each database keeps its own from then on. The Human then edits the budget. |
| R8 | First use: today's data becomes "Archive · Jul–Oct 2026", and a new empty "Working · from Oct 2026" becomes active. |

Constraints carried over: nothing deleted (I6); the page always says which dataset it shows (I2); English
artifacts (I8); with a single database Nest behaves exactly as today (fresh installs, tests, Railway).

## 3. Design

### 3.1 Storage
```
data/
  nest.db                  stays where it is; becomes the archive in place (no copy, no move)
  databases/
    working-2026-10.db     new databases live here
  databases.json           registry: [{id, label, file, created_at, note}] + "active"
  backups/  media/  enrichment/    shared by every database
```
No `databases.json` = one database, `nest.db`, exactly today's behaviour. `NEST_DB_PATH` (tests, demos)
pins one database and turns switching off, so the test suite stays hermetic.

### 3.2 One choke point
Every query in Nest opens its connection through `db.connect()`. It will resolve the active database from
the registry on each call (cached by the registry file's modification time), so a switch reaches every
page, the scorer, captures and sync with no other code change.

### 3.3 Switching
`POST /preferences/databases/switch` (open page, R5):
1. Refused while a background vision job runs (that job is writing to the current database).
2. The target is brought up to date first: schema init plus the marker-gated G15.3 / G16 migrations, each
   with its own safety backup, so an older database upgrades the same way the live one did.
3. The registry is rewritten atomically (temporary file + rename); the next request uses the new database.
4. A `decision_log` entry is written in both databases (from, to, and whether the maker or a visitor
   switched), so each database's memory records when it was active.

### 3.4 Creating, renaming, archiving
- **New database**: a label; preferences and settings copied from the active database (R7), including the
  hub-sync position, so a sync does not re-pull old hub listings into the new database; no listings.
  Optionally made active at once.
- **Rename / relabel**: change the label (for example "Archive" ↔ "Working", R4).
- **Archive and start new** (one click, R8): a safety backup, the current database labelled as an archive,
  a new database created with the copied settings, and the new one made active.
- **No delete** in G17 (I6). A database can only be relabelled.
- Who may do what: switching is open to everyone (R5). Creating, renaming and archiving are open locally;
  where an access token is set (production) they need it, like the other maker tools.

### 3.5 Pages
- `/preferences/databases` (under the Preferences tab, which Alyssa can open): one row per database —
  label, listing count, last capture, created, file size, "active" marker — with Switch, Rename, New
  database and Archive-and-start-new.
- A chip in the top navigation on every page: "Dataset: <label>", linking to that page (R6).

### 3.6 Captures
The `/capture` response adds the database's label. The extension (1.2.0 → 1.3.0) shows it in its toast:
"Nest captured ✓ +14 (37 total) · Working · from Oct 2026". The 1.2.0 extension keeps working (it ignores
the new field); updating it is one click on the extension's reload button. The bookmarklet message names
it too.

### 3.7 Per database vs shared
| Per database (moves with a switch) | Shared by all databases |
| --- | --- |
| Listings, units, buildings, scores, observations | Photo files (`data/media`, content-addressed) |
| Preferences and settings (copied at creation) | DHCR rent-stabilization dataset |
| Feedback, decisions, duplicate decisions | Backups folder, `.env` keys |
| Vision readings, commute cache, API spend ledger | The registry itself |

The Costs page will show the active database's spend plus a total across all databases.

### 3.8 Guards and edge cases
- A request already in flight finishes on the database it opened; the next request uses the new one.
- A missing or unreadable registry falls back to `nest.db` and shows a warning banner; nothing is removed.
- A registered file that is missing is shown as "missing" and cannot be switched to.
- Two people switching: the last switch wins, and both switches are logged.

## 4. Development plan
| Step | Work |
| --- | --- |
| 0 | Branch `feat/g17-multi-database` from G16 `f91caab`, checked out in the main working tree (durable), and retire the temporary G16 worktree. |
| 1 | `nest/databases.py`: registry load / atomic save, list, active, create, rename, register; `db.connect()` resolution; env override. |
| 2 | Lifecycle: create with copied settings, switch with the job guard + migrations + logging, archive-and-start-new. |
| 3 | Pages: `/preferences/databases`, the navigation chip, messages. |
| 4 | Captures: response field, extension 1.3.0 toast, bookmarklet message; Costs totals. |
| 5 | Tests: single-database behaviour unchanged, registry, switch isolation (a capture lands only in the active database), settings copy, job guard, migrations on switch, env override, no delete path. |
| 6 | Independent adversarial review, then fixes, each with a regression test. |
| 7 | Rehearsal on a copy of the real data, then the real switch locally: backup, label `nest.db` "Archive · Jul–Oct 2026", create "Working · from Oct 2026", switch, restart :8964 from the main tree. |
| 8 | Record the generation (this file becomes the record). Production stays untouched: a separate approval. |

After step 7 the Human edits Alyssa's new budget in Preferences and starts capturing.

## 5. Left open (defaults chosen; say if you want otherwise)
- Vision readings are per database: a listing captured again into the new database is analysed again
  (a cost) instead of reusing the archive's reading. Sharing that cache is a later step.
- Default labels: "Archive · Jul–Oct 2026" and "Working · from Oct 2026".

---

## 6. What was built (branch `feat/g17-multi-database`)
- `nest/databases.py`: the registry (`data/databases.json`, atomic save with retries, an immutable
  snapshot read lock-free, the last good copy kept for a read that collides with a save, a BOM accepted
  and a non-UTF-8 file reported), the active path, create / rename / switch / archive, `prepare()` (schema,
  G15.3/G16 migrations with dataset-named backups, identity, id alignment), `startup()`.
- `nest/db.py`: `connect()` resolves `active_path()`; `pinned()` fixes the database for a request
  (`pin_dataset` middleware) or a vision job.
- Ids never meet across datasets: the `listings`, `suggestions` and `listing_media` sequences of a dataset
  that becomes active are raised to at least 1,000 above every other dataset's highest id or reserved
  sequence, whichever is higher (again just before the switch is saved, and at start-up). Ids therefore
  climb by about 1,000 per switch; that is expected.
- Every page tags its writes with the dataset it was rendered from (`?_ds=` on POST forms, including
  `form.submit()`; `X-Nest-Dataset` on htmx and same-origin fetch). A write from another dataset's page
  gets 409 "reload"; exact exempt paths: `/capture`, switch, rename, login/logout, a note to the maker
  (filed with the page's dataset) and the paste parser. A listing not in the active dataset gets a 404
  page that says so. The Datasets forms also send `expect_active`.
- One registry save per switch; the archive's switch and rename are the SAME save (both or neither).
  Each switch records the outgoing dataset's highest ids; later writes into it are reported (a capture
  still being saved within two minutes of the switch is expected and not counted).
- Per-database settings never copied (migration markers, vision report, `dataset_uid`,
  `sync_not_before`, hub-dataset cursors). Hub sync: a new dataset only pulls rows captured after it was
  created; a G17 hub names its dataset; a change (including a hub that stops naming one) pauses the
  sync until a person follows it, and Follow follows exactly the dataset its button names; cursors are
  kept per hub dataset; a url-less hub row is remembered by its hub id.
- The Google daily call cap is summed over all datasets. A vision job cannot start from a stale page
  or while a switch or archive is under way, and it names its dataset.
- The registry: every save also writes `databases.json.bak`; a missing registry while dataset files sit
  in `data/databases/` is reported (never silently replaced by a new one).
- Pages: Preferences -> Datasets; the navigation chip on every page (its own row below 960 px); the
  capture response, extension 1.3.0 toast, bookmarklet and import name the dataset and warn when the
  registry is unreadable; Costs per dataset + total; Sync names its target, its floor and a pause.
- `docs/OPERATIONS.md` §9: the first-use runbook and the rollback procedure.

## 7. Adversarial review
| Round | Agents | Raised / survived two verifiers | Final findings | Highest |
| --- | --- | --- | --- | --- |
| 1 (6 lenses: concurrency, data safety, security, integration, UX, test adequacy) | 103 | 48 / 47 | 20 | 1 high: a page left open across a switch could reject a different apartment (ids restarted at 1) |
| 2 (mutation-check of every fix, regressions, real browser, real-data rehearsal + rollback, concurrency) | 84 | 39 / 38 | 20 | 5 medium: stale Datasets page could archive the wrong dataset; `form.submit()` skipped the stamp; an older build writing into the archive went unseen; phone layout; a reorder without a test |
| 3 (closing pass: mutation-check of round 2, regressions, in-flight writes, sync, registry handling) | 50 | 23 / 23 | 20 | all low: in-flight writes could share an id block; `requestSubmit` without a fallback; Rename hidden on phones; Follow and an unnamed hub; a moved registry went unnoticed; 9 test gaps |

All 60 are closed, each with a regression test (`tests/test_g17_review.py`, `tests/test_g17_round2.py`,
`tests/test_g17_round3.py`), plus a route inventory that fails when a new write route is neither guarded
nor exempt by name. Round 3's fixes were mutation-checked: each of 18 fixes, re-broken on purpose, fails
its test. While testing round 3, one more race was closed: a vision job queued behind an archive could
start between the archive's create and its activation (the archive then stopped half done); a job now
never starts while a switch or archive is under way.

## 8. Tests
703 passed, 5 skipped (G16 baseline 577; G17 adds 126).

## 9. Deliberately left out
- Sharing vision readings across datasets (a listing captured again into a new dataset is analysed again).
- A delete action (I6).
- Real-browser runs of extension 1.3.0 and of Alyssa's still-installed 1.2.0 (node harness only).
- `sources/paste.py` raises OverflowError on a 400-digit "bed" count (found in round 3; older than G17,
  left for its own fix).

## 10. Open for the Human (I7)
- Land on `main` and record the generation in EVOLUTION_LOG (the version-control niche).
- Production: a separate approval. Before any deploy: decide whether anonymous switching on the public
  hub needs the token or a rate limit, and check disk headroom for archive backups on the 345 MB volume.

## 11. Landed (appended 2026-10-09 by the record niche; §10 above is kept as written, I6)
- **Main and production, 2026-10-08:** `main` fast-forwarded to `ca9739f` (G16 + G17 + G18) and pushed;
  deployed to Railway (deployment `ba869965`, SUCCESS 15:11 UTC). `databases.startup` creates no registry, so
  production runs as one database unless someone with the token creates a second; the anonymous-switching
  question is not recorded as decided and returns only then. The G15.3 in-volume backup was moved off-box to
  free room for the new migration backups (deploy session).
- **Observed after ship (local `decision_log`):** on 2026-10-06 15:00:59 UTC "Archive and start new" was
  pressed on "Working · from Oct 2026" — it became "Archive · until Oct 2026" and an empty "Working · from
  Oct 2026 (2)" was created and made active — and 6 seconds later the switch went back. The rename stayed, so
  the active dataset carries an archive label. Open for the Human: relabel, and whether the one-click archive
  should ask first.
- **Recorded:** EVOLUTION_LOG "G17" and the shared landing note after G18.
