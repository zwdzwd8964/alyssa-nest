# G16 — Unit identity: one key per apartment, newest wins per field, history kept

**Record doc (generation, complement-type).** Written by the builder after the build, against the branch
`feat/g16-unit-identity` (based on `main` = `cee1da6`). It records what the Human approved, what was built,
what was measured and what is still open. The design choices were the Human's (§2).

- **Generation ID:** G16
- **Parent version:** G15.3 (`cee1da6`) → lineage `…→G15→G15.3→G16`.
- **Mode:** **Open / complement.** No tournament: the pieces fix one data layer and accumulate on one spine
  (NORTH_STAR §5 v1.3).
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + [DATA_COLLECTION_NORTH_STAR.md](../DATA_COLLECTION_NORTH_STAR.md).
  No amendment.
- **Origin (2026-10-01):** after the Human started capturing again into a local instance, they asked for the
  data structure to stop repeating apartments: "use the address (including the unit number) as each entity's
  key, and for repeats take the newest". For same-address rows with no unit number they asked to compare
  capture time, price, size and the like to tell a re-capture from a different apartment.
- **Review document:** the data-model review the Human approved, with diagrams of the tables, the capture
  flow and the duplicate ladder, is the Claude Docs page "Nest Data Model Review" (private; the Human holds
  the link). §2 restates its decisions so this record stands alone.

---

## 0. Boundary and the honesty spine (read first)

- **The scorer is untouched.** No score input, weight or formula changes. Fit values move only where a
  newer rent replaced an older one (newest wins), which is the point.
- **Nothing is deleted (I6).** Merged buildings and units keep their rows (`merged_into`); listings are
  re-pointed, price history is copied, not moved. The shared blank units are kept, emptied. The 16
  not-a-listing rows are retired by status. Every capture adds an observation row.
- **Nothing possibly real is hidden (I2).** With a unit number missing, only a shared StreetEasy listing ID
  folds two rows on its own; every other match is a suggestion a person confirms. A fold is presentation
  only: every member is still listed under its card.
- **Facts are never overwritten by a disagreeing fact.** Beds, size, baths, floor and stabilization are
  fill-only; a newer disagreeing value is recorded in `attributes.conflicts` and shown.

## 1. What was wrong (measured on the local database, 649 listings, 2026-10-01)

| Finding | Count | Effect |
| --- | --- | --- |
| Duplicate URLs | 0 | Re-capturing a page never added a row (the URL rule worked) |
| Listings linked to no unit | 151 | Search-page captures skipped the unit layer |
| Buildings split across two or more slugs | 8 | A `/rental/<id>` URL minted a new building |
| Blank-unit rows holding two or more listings | 3 rows, 15 listings | Different apartments shared one unit and its price history |
| Rows that are not listings | 16 | Pre-G15.3 bug: a search page stored as a $0 place |
| Listings with no first/last-seen time | 150 | The search path never stamped them |
| A known rent was never replaced | all | A price change on a later capture was dropped |

## 2. The Human's decisions (approved 2026-10-01, all eight)

1. Identity key = canonical address + unit number + locality; the integer id stays the primary key.
2. Only a shared StreetEasy listing ID merges on its own; every other match is a suggestion a person confirms.
3. Relist rule: seen times do not overlap and rent is within 15%.
4. Cross-post rule: live at the same time, different brokers, rent within 3.5%.
5. Newest value wins for market fields; physical-fact conflicts are shown, not overwritten.
6. Retire the 16 non-listing rows by status change, with no delete.
7. Local database first; production in a separate approval.
8. Ship as generation G16 rather than a G15.x patch.

## 3. What changed

### 3.1 Identity (`nest/normalize.py`, `nest/data_foundation.py`)
- `identity_address` = `canonical_address` plus two collapses: unit words cut (`Apt 4B`) and ordinals
  stripped (`64th` → `64`, `Fifth` → `5`). `canonical_address` itself is unchanged because the DHCR
  rent-stabilization dataset is persisted under its keys.
- `locality(url, neighborhood)`: the last word of an ADDRESS slug first (`992-broadway-bayonne`; a
  building-name slug such as `one-madison` never names a place), else the neighborhood; NYC resolves to its
  borough, New Jersey to its municipality; unknown is `''`, never a guess.
- `address_key` = `'<identity address>|<locality>'`, empty when either part is unknown.
- `se_listing_id(url, attributes)`: from `/rental/<id>` (also `/building/<slug>/rental/<id>`) or a detail
  page's `listing_id`.
- `ensure_building_unit` finds a building by natural key, then by a StreetEasy URL slug it was seen under,
  then — locality unknown — by the same address within 30 m. An address alone never joins a building.
  Every URL slug is kept in `building_aliases`. A listing with no unit number gets its own provisional unit
  (`~<listing id>`), never the building's shared `''` unit. Re-capturing a linked listing mints nothing.

### 3.2 Schema (`nest/db.py`, additive only)
`buildings.locality`, `buildings.address_key` (partial unique index over live rows), `buildings.merged_into`,
`units.provisional`, `units.merged_into`, `listings.se_listing_id`, tables `building_aliases` and
`listing_observations`. Nothing dropped; the G15.3 code runs on a G16 database.

### 3.3 Capture (`nest/services.py` `ingest_capture`, `data_foundation.ingest_detail` / `record_capture`)
- A stored row is matched by URL, then by StreetEasy listing ID.
- Every live capture, search cards included, stamps seen times, fills the listing ID, links a unit and
  writes one `listing_observations` row: the rent the listing holds after the capture, a card price that
  was not applied (`seen_rent`), and the old → new values it replaced. A replayed archive page does not
  move the seen times.
- Newest wins by source strength: a live detail page replaces rent, no-fee, broker fee, deposit and
  application fee; a search card may replace only a rent a search card set; a rent from a manual or paste
  source is never replaced by a card. The archive backfill replays old pages and stays fill-only.

### 3.4 Duplicates (`nest/domain/dedup.py`, `services.compute_dedup` / `ranked_grouped`)
The ladder runs top to bottom: same listing ID → one ad (fold); localities differ → different; known units
differ → different. The rest needs both listings filed under a building (otherwise the G4 rules judge the
pair, as before): the same unit in the same building → one apartment (fold, newest leads) unless two ads
live at the same time disagree (a person decides); the same unit number in two buildings is a question,
not a fold; no unit → a different physical fact (beds, full baths, size more than 5% apart) means different
apartments, else the seen times pick the question: twin units, cross-post or relist. Every pair is judged
before anything folds, and a fold never contains two listings judged known-different (a listing of unknown
locality cannot bridge two boroughs). "Live at the same
time" = windows within an hour of each other, or listing IDs posted together (within 20). Without facts the
G4 rules run unchanged. Listings are bucketed by address as before and also by their building, so two
spellings of one building meet. A folded card is led by its newest listing; older market values are shown
as history ("now $1,750, was $1,900"), other disagreements as conflicts.

### 3.5 Pages
- Duplicates page: an evidence table per pair and per fold (unit, rent, beds, baths, size, broker, seen,
  listing ID) and the ladder's reason.
- Listing detail: "How this listing changed" — the rent history from observations and the recorded
  physical-fact conflicts.

### 3.6 The one-time migration (`run_g16_migration`, started by `services.run_g16_startup`)
Marker-gated (`g16_unit_identity`), a safety backup first (`<DATA_DIR>/backups/nest.pre-g16-*.db`), one
transaction, rolled back on failure and retried next start; a `dry_run` runs every step and rolls back. The
16 not-a-listing rows are retired the Human's G15.3 way: status `rejected`, a `reject` feedback event with
the reason, a `decision_log` entry, and no `apply_feedback`, so no preference weight moves.

## 4. Measured (fresh copy of the local database, 649 listings)

| Step | Result |
| --- | --- |
| Seen times seeded / listing IDs filled | 150 / 165 |
| Buildings keyed / split buildings merged | 410 / 8 |
| Listings moved off shared blank units | 43 (17 history rows copied, 0 unattributable) |
| Unlinked listings linked | 150 (0 left) |
| Not-a-listing rows retired | 16 |
| Backfill observations | 633 |
| Folds / medium suggestions / low suggestions | 4 / 6 / 107 (before: 4 / 60 / 107) |
| Every active listing still displayed | yes (633 listings in 628 rows) |
| `integrity_check` / foreign-key violations | ok / 0 |

The four cases named in the review land as it predicted: 226 70th Street → "maybe relisted"; 4317 Bergen
Turnpike → "maybe twin units"; 207 39th Street → "maybe cross-posted"; 7004 Broadway #1 (two ads posted
together at $1,550 and $1,730) → "maybe two apartments; a person decides".

## 5. Tests
`tests/test_g16.py` (32 tests) covers the normalizers, building and unit keying, capture newest-wins and its
locks, the ladder on the real cases (including 1 Mallory Avenue #423/#410, which share 32 photos and stay
apart), the newest-led fold, the dry run, the migration, the startup hook, and one regression per review finding
(§6). `tests/test_g15_3_backup.py` now counts only G15.3's own backup files. Full suite: 577 passed,
5 skipped (baseline before G16: 545 passed).

## 6. Adversarial review — findings and how each closed
An independent reviewer (no network, scratch databases only) reproduced ten findings. All are closed, each
with a regression test that fails on the unfixed code path.

| # | Severity | Finding | Fix |
| --- | --- | --- | --- |
| 1 | High | A listing of unknown locality bridged "100 Broadway #2" in Manhattan and in Brooklyn into one fold; an address-made slug joined a keyed building by address alone | Same-unit fold needs the same building; pairs judged before folding, no fold holds two known-different listings; address-made slugs never find a building |
| 2 | Medium-high | Two address-less listings with unit 1 in two buildings folded | Same as #1 (same building required) |
| 3 | Medium | Migration failed on a building already keyed before G16 (UNIQUE on `address_key`) | A held key is kept; groups include its holder |
| 4 | Medium | A rejected card rent was shown as "now" | Observations store the held rent; the card price is `seen_rent` |
| 5 | Medium | Search cards read "1.5 baths" as 1, then baths split one apartment | Parser reads 1.5; only full baths are compared |
| 6 | Medium | Archive replay moved `last_seen_at` | Only a live capture (or a new row) stamps seen times |
| 7 | Low-medium | Building-name slugs were read as places (`one-madison` → Brooklyn) | Only an address slug names a place |
| 8 | Low | "different brokers" when brokers were unknown | Reason says "broker not known" |
| 9 | Low | Re-capturing a linked no-unit listing minted a stray `''` unit | A linked row only fills its building |
| 10 | Low | Merging before splitting blank units lost history attribution | Blank units split before buildings merge |

Not settled: whether a search card ever shows a net-effective price for a listing whose detail page shows the
gross rent. Card-over-card newest-wins could then flip between the two; a detail-set rent is never replaced.

## 7. Found on the way, deliberately left out
- `recommend.py`'s "new this week" boost reads `listing.first_seen_at`, which the `Listing` dataclass never
  carries, so the boost has never fired. Fixing it would change Top Picks ordering, which G16 does not touch.
- Locality coverage is a hand-kept name list; a new area resolves to unknown until it is added (conservative:
  an unknown locality never merges by key).

- Every failed start of the G16 migration writes a fresh safety backup (as G15.3 does); the free-space guard
  refuses a copy that would leave too little room.

## 8. Open for the Human (I7)
- Land on `main` and record the generation in EVOLUTION_LOG (the version-control niche).
- Production: a separate approval. The startup migration runs on the next deploy with its own safety backup.
- Local: applied 2026-10-01 to `data/nest.db` (backups `data/nest.db.pre-g16.bak` and
  `data/backups/nest.pre-g16-20261001-213908.db`); the counts matched the dry run.

## 9. Rollback
Restore `data/nest.db` from the pre-G16 backup and check out `cee1da6`. The schema change is additive, so the
previous code also runs on a migrated database.

## 10. Landed (appended 2026-10-09 by the record niche; §8 above is kept as written, I6)
- **Main and production, 2026-10-08:** `main` fast-forwarded to `ca9739f` (G16 + G17 + G18 on one line) and
  pushed; deployed to Railway (deployment `ba869965`, SUCCESS 15:11 UTC). The deploy session reported the
  start-up migration on production: 415 buildings keyed, 274 listings linked; in-volume backup
  `/data/backups/nest.pre-g16-20261008-151235.db`.
- **Recorded:** EVOLUTION_LOG "G16" and the shared landing note after G18.
