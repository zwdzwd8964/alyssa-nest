# G17 — Several databases: choose which dataset Nest uses

**Design doc (for the Human's review; nothing is built yet).** Parent: G16 (`f91caab`, branch
`feat/g16-unit-identity`). Mode: **Open / complement** — one new capability on one spine, no tournament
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
