# G9 — Data foundation: unit-centric schema + grounded detail extraction + a raw snapshot archive

**Evolution guidance (pre-implementation spec) for Nest's main program.** In the
[EVOLUTION_LOG.md](../EVOLUTION_LOG.md) §7 discipline; fill the G9 entry (skeleton at the end) on ship.
**This is the supply-side prerequisite that makes the G8 "brain" actually pay off** — G8 reasons over
listing text, and the text is almost entirely missing today (§0). Roadmap re-ordering in §9.

> **⚠ ERRATUM (2026-07-06, post-ship — this spec's §2 pre-build assumption was wrong; kept for lineage per
> I6, corrected here not rewritten).** The RSC financial shape is **NESTED under a `pricing` object**
> (`price` / `securityDeposit` / `netEffectiveRent` / `monthsFree` / `moveInFees[]`; broker fee + `is_no_fee`
> are **derived** from `moveInFees`) plus `propertyHistory[].rentalEventsOfInterest[]` and
> `media.photos[].key`, with top-level scalars `bedroomCount` / `fullBathroomCount`+`halfBathroomCount` /
> `livingAreaSize` / `yearBuilt` / `daysOnMarket` / `onMarketAt` / `listingId` / `geoCenter`. The flat
> `grossRent` / `brokerFee` / `noFee` / `sqft` / `floor` keys named in §2 **do not exist** on the real page.
> The eval corpus was **248 captures / 68 detail pages**, not "213". Tournament winner = **Block-Specialist
> 89 + grafts** (a cross-validating strategy). **Source of truth: `nest/sources/se_detail.py`** and the
> `EVOLUTION_LOG.md` G9 entry; `DATA_COLLECTION_NORTH_STAR.md` §3 was corrected to match.

- **Generation ID:** G9
- **Parent version:** G8 (LLM-assisted feature enrichment + new explainable scoring engine) → committed
  lineage `…→G6→G6.1→G7→G8`.
- **Mode:** **Open overall, with one embedded Pick sub-tournament.** G9 is a *complement* build-out
  (schema, snapshots, migration accumulate — none culls another → a **sequential spine with parallel
  leaves**, §5 v1.3). But the **detail-page parser is a *substitute* choice** — competing designs for the
  *one* problem of extraction — so that single fork runs as a **parallel Pick tournament** (§2.1), judged
  by re-parsing the 213 archived raw pages. This is the governance-correct reading of §5: spine for the
  complements, tournament for the one real substitute.
- **Shape (§5):** complement spine → **(1)** schema evolution + migration → **(2)** extraction upgrade
  *(Pick tournament here)* → **(3)** snapshot persistence. Deferred **parallel leaves:** image pipeline,
  NYC Open-Data enrichment, discovery breadth (§9).
- **Layers (§3):** **M7** (data schema & lineage — the hybrid evolution + raw archive) · **M3** (listing
  sources — the grounded RSC/ld+json extraction upgrade + detail capture) · **M4** (domain — parsed
  property-history / transit signals). **M5** capture-UX and image/enrichment leaves are explicitly
  deferred (§9). **No M1/M2 change** — G9 feeds the brain, it does not re-tune or teach it.
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4** and its data sub-charter
  [DATA_COLLECTION_NORTH_STAR.md](../DATA_COLLECTION_NORTH_STAR.md) (which this spec operationalizes; on
  any data-collection conflict, the sub-charter wins over improvisation).
- **Director's vision (2026-07-05):** the real bottleneck is DATA, not the scorer — a live scan shows the
  G8 brain is starved (§0). Fix the supply side first. **Quality over ease:** *"use whatever method best
  produces high quality — data-quality score weighted higher than collection ease; spawn several children
  to compare; don't skimp on compute or depth."* That directive is encoded as the G9 fitness function
  (§4).
- **Director's G9 decisions:** **(1)** G9 = data collection; the old roadmap's G9 (preference elicitation)
  slides to **G10** (§9). **(2)** Shape = quality-first, multi-child where it raises quality (→ the §2.1
  parser tournament). **(3)** Scope = the **data-foundation spine** (schema + extraction + snapshots +
  migration + the `is_no_fee` honesty fix); images / NYC enrichment / discovery are later leaves.

---

## 0. The one principle that keeps this constitutional — and the reason G9 exists

A live scan of the running store (2026-07-05) is the whole motive:

```
data/nest.db : ~480 listings (477 streeteasy + 3 manual)
  decisive NYC fields (fee / deposit / rent-stabilized) : 3 / 480   (all manual)
  listing descriptions (notes)                          : 18 / 480
  recorded feedback                                     : 1 like / 0 reject
  is_no_fee = False (should be NULL/unknown)            : 462 / 480  ← honesty crack, live
```

G8 built an LLM that extracts grounded features **from listing text** — and there is almost no text to
read. So G9 is not "collect more rows." It is:

> **Capture the DETAIL that carries meaning (descriptions, fees, history, transit), archive the raw
> payload so nothing is ever lost, and store it in a unit-centric schema — so the G8 brain finally has
> fuel, and every field it reads is grounded and auditable.**

**The binding constraint is I2 (honesty), applied to data collection itself.** For G8 the binding
principle was I5 (the LLM must not emit the score); for G9 it is I2 (the pipeline must not fabricate
coverage):

- **No fabricated fields.** Every promoted value is grounded in the captured payload or stays **NULL**
  (the tri-state discipline already in `models.py` / `db.py`). More rows with *guessed* fields is a
  regression, not progress. The live `is_no_fee=False` crack (462/480 — badge-absence read as
  "has fee") is exactly this failure and G9 **must** fix it (§1).
- **No faked coverage / the humility test (§4 "surface vs real optimization").** A generation that
  inflates row count while decisive-field and description coverage stay flat must score **down**. G9's
  fitness (§4) measures *quality*, not volume — this is the director's directive made a gate.
- **Nothing lost, everything auditable (I6 + I3 v1.4).** The raw payload is archived so any later
  parser change re-derives history offline (never by re-visiting StreetEasy); captures POST to the
  Railway hub and are logged (v1.4 floor); migration preserves all 480 rows, ids, and status history.
- **The hard behavioral boundary (above the constitution) is untouched.** Data still enters through a
  real human browsing in their own browser; **no headless scrapers, no request-replay, no anti-bot
  evasion** (DATA_COLLECTION_NORTH_STAR §6). G9 makes capture *richer*, never *automated*.

No amendment needed — v1.4 already permits logged cloud capture; I2/I6 are honored by design, not
weakened.

---

## 1. Spine step 1 — schema evolution + the 480-row migration (M7)

Evolve the **existing** `data/nest.db` into the hybrid, unit-centric model
(DATA_COLLECTION_NORTH_STAR §4) — **additively**. The flat `listings` table is KEPT (the scorer, NYC
rules, dedup, commute cache, and web layer all depend on it); the entity/versioning tables are added
around it.

- **Add tables** (CREATE IF NOT EXISTS, mirroring `db.py`'s `SCHEMA`): `buildings`, `units`,
  `listing_snapshots`, `listing_media`, `property_history`, `transit_proximity` (definitions in the
  sub-charter §4).
- **Evolve `listings`:** add `unit_id` (FK → units, NULLABLE until backfilled), `first_seen_at`,
  `last_seen_at`. Keep every current column + the `attributes` JSON bag. Follow the idempotent pattern
  already in `db.py._migrate_fee_columns_nullable` (detect → rebuild/alter → preserve every row and id).
- **Migrate the ~480 rows (one-time, offline — never re-visits StreetEasy):**
  - Derive each listing's `unit` + `building` from the building-slug + unit in its URL. **Reuse the
    normalization already proven in `data_test/capture_db.py._building_slug`** (URL `/building/<slug>/<unit>`
    → slug); create/link `buildings` + `units`; set `listings.unit_id`.
  - **One canonical address formatter, applied everywhere** before building the `(building, unit)` key —
    the sub-charter's named failure point (unit-identity collisions: "1277 E 14th St" vs "…East 14th Street").
  - **Fold in the `is_no_fee` honesty fix:** backfill the 462 search-card rows whose no-fee was recorded
    `False` from mere tag-container presence back to **NULL** (unknown). Only a real "no fee" badge or a
    detail capture may set a non-null value (I2). Log the backfill to `decision_log`.
- **Reversible / safe:** additive DDL; take a DB backup before the migration; the migration is idempotent
  (re-running is a no-op). If anything looks wrong, the old flat table is untouched in structure.

This is the base every later step and generation rebases onto — so it goes first (§5 sequential spine).

---

## 2. Spine step 2 — the grounded detail-extraction upgrade (M3) · **Pick tournament**

Extraction is where data quality is won or lost, and it is a **substitute** choice (competing designs
for one problem) — so this fork, and only this fork, runs as a parallel Pick tournament (§2.1). The
target behavior follows the *revised* DATA_COLLECTION_NORTH_STAR §3 chain (corrected 2026-07-05 to match
reality — **213/213 archived pages use RSC flight chunks + ld+json; 0 have `__NEXT_DATA__`**):

1. **RSC flight chunks** (`self.__next_f.push`) — primary for financial/market/meta scalars
   (`grossRent`, `netEffectiveRent`, `securityDeposit`, `brokerFee`, `monthsFree`, `daysOnMarket`,
   `onMarketAt`, `yearBuilt`, `listingId`, `noFee`, beds/baths/sqft/floor).
2. **ld+json `@graph`** — primary for canonical entities: `Apartment` (address, Monthly Rent, amenities,
   photo), `ApartmentComplex` (geo, building amenities), `SubwayStation` (name + routes + distance).
3. **`__NEXT_DATA__`** — historical fallback only (older pages); keep a parser so archived captures still
   re-parse.
4. **DOM selectors** (`data-testid`) — last resort.

Beyond the scalars the current `nest/sources/se_parser.py` already reads, G9 must also parse the
**high-value blocks the sub-charter §2 names and today drops:**

- **Property-history table** → rows into `property_history` (unit-level price/event timeline; feeds
  rent-stabilization and negotiation signals). ALWAYS parse.
- **Transit table** → rows into `transit_proximity` (precomputed lines + distances; feeds commute scoring,
  saves Google calls).
- **Geo from page meta** (`geo.position`) when present — no geocoding call needed.
- **Photo URLs** (current gallery + past-listing photos + floor plan) → captured into `listing_media` rows
  as URLs (the *download* is a deferred leaf, §9); URLs cost nothing to record now.

**Honesty gate (I2), identical for every candidate:** token-matched keys, range-checked values, quote/
value grounded in the payload — a field that cannot be confidently located stays NULL, never guessed
(this is the discipline already in `se_parser`; every child inherits it).

### 2.1 The parser Pick tournament (director's quality-first, multi-child directive)

A **substitutes** round: competing extraction designs for the same problem → one survivor merged, the
rest fossilized (§5 v1.3 / §6). Run it the way G2/G4/G5/G8 were run, but with a data-native eval:

1. **Many bold, genuinely different parser designs — not timid deltas.** Design the full slate at
   tournament time; candidate directions:
   - *RSC-scalar-first* — trust the flight chunks, ld+json only to fill gaps (leanest).
   - *ld+json-entity-first* — build from the typed `@graph` nodes, RSC only for what they lack.
   - *Cross-validating* — read both, and where they disagree, prefer the higher-confidence source and
     **flag the conflict** rather than silently picking (highest fidelity).
   - *Defensive recursive hunter* — the current token-aware `_walk` approach, hardened, as the
     drift-resilient baseline (the honest control the others must beat).
   - *Block-specialist* — a design that treats property-history / transit / media as first-class parse
     targets, not afterthoughts.
2. **The eval corpus is already on disk: the 213 `data_test/captures/raw-*.json` full-page captures.**
   Re-parse them offline — **no StreetEasy re-visit (I2-clean), reproducible, free** — exactly as G8
   replayed engines over Alyssa's fossil record (§4 dim 2). This is the generation's "fossil record."
3. **Judge on data quality, per the §4 fitness weights:** field-extraction **accuracy** (spot-checked
   against the source text on a labeled subset), **coverage** (how many decisive/description/history/
   transit fields each design recovers across the 213), and **zero fabrication** (a design that emits a
   value not present in the payload is disqualified on the gate). Each child gets a **self-score → an
   independent refuter that tries to prove it fabricated or mis-mapped a field → a head-judge synthesis**
   — no score trusted before the refuter pass.
4. **Keep top-N; winner + GRAFT the best extractors of the runners-up** (as G4/G5/G8 shipped
   "winner + all grafts"). E.g. the cross-validating design may win but graft the block-specialist's
   history parser. The graft list is explicit in the EVOLUTION_LOG entry.
5. **Losers → fossils, never deleted (§6/I6), revivable** — a design weak on today's page shape may win
   after the next StreetEasy redesign.
6. **The human picks.** The AI produces the diversity + honest quality scores + the graft proposal; the
   **director** chooses the survivor and ratifies grafts. Nothing changes the live parser without that Pick.

---

## 3. Spine step 3 — snapshot persistence (close the raw-discard gap) (M3/M7)

Today only the lab path keeps raw (213 HTML files); the **main capture path
`nest/services.ingest_capture` parses then DISCARDS the page** — so "re-parse history after a parser
change" (the whole point of the archive, and of the §2.1 tournament being repeatable on *future* data)
does not yet hold for the main store. G9 closes this:

- **Every capture writes a `listing_snapshots` row** — the raw payload + the parsed result + `captured_at`
  + `parse_status`. The winning §2.1 parser runs server-side over the stored payload, so an extraction
  change never requires re-capturing.
- **Dedup by `content_hash` over a NORMALIZED projection** (strip known-volatile keys — timestamps, view
  counters, ad slots — maintained in ONE place; the sub-charter §4 failure point). Identical hash → skip
  insert, bump `last_seen_at`. Different hash → new snapshot: **price/description changes get versioned
  for free.**
- **Fail-soft (I2/robustness):** an unknown structure logs a warning and stores `parse_status='raw_only'`
  rather than dropping data. A capture never crashes ingest.
- **Small sub-decision (not a full tournament): what `raw_json` holds** — extracted embedded-JSON, full
  page HTML, or both (re-parse fidelity vs. Volume disk cost; sub-charter §5/§8). Recommend: store the
  extracted RSC+ld+json payload as `raw_json` (compact, LLM-consumable, re-parseable for shape drift),
  and retain full HTML only when disk allows. Decide at build time; record the choice.

---

## 4. The fitness function — **data quality > collection ease** (the director's directive, made a gate)

North Star §4 still governs (dim 0 is the constitutional gate). G9 sets the per-round *weights* so that
**quality dominates volume and ease** — the director's explicit instruction. Measured largely on the
213-page offline corpus (§2.1) plus the migrated DB.

- **Dim 0 — Constitutional gate (pass/fail).** I2 no fabricated fields (quote-grounded or NULL) · I6
  history + all 480 rows/ids preserved · I3 v1.4 captures logged · I8 English. Fail = unfit, no matter
  the coverage gain.
- **Highest weight — data quality:**
  - **Extraction fidelity** — accuracy vs. source on the labeled eval subset; conflicts flagged, not
    silently resolved.
  - **Decisive-field coverage lift** — fee / deposit / rent-stabilized, from 3/480 toward real coverage.
  - **Description coverage lift** — the brain fuel, from 18/480 upward (the single metric most tied to G8
    paying off).
  - **Structured-block recovery** — property-history + transit rows parsed where present.
  - **Re-parseability** — % of captures whose fields can be re-derived from the stored snapshot alone.
- **Lowest weight (explicitly de-prioritized):** collection *ease / speed / throughput / capture-UX
  friction*. *"Data-quality score weighted higher than data-collection ease"* — quoted from the director.
- **The humility test (§4 surface-vs-real).** More rows with empty details = surface optimization → scores
  **down**. Filled decisive fields + descriptions + archived raw = real optimization → up.
- **Reuse the G8 eval-harness spirit:** a small Develop/eval page reporting per-parser coverage/accuracy
  over the 213 corpus, and DB-wide coverage before/after migration — so "did it help" is a number, not a
  claim.

---

## 5. Gate check
| Principle | Requirement |
|---|---|
| **I2 Honesty** | No fabricated fields (quote/value grounded in payload or NULL); the live `is_no_fee=False` crack fixed (462→NULL); coverage measured honestly, never inflated by empty rows. |
| **I6 Append-only** | Migration preserves all 480 rows + ids + status; snapshots additive & immutable; culled parser designs fossilized with eval scores; the raw archive is never trimmed. |
| **I3 (v1.4 floor)** | Captures POST to the Railway hub and are logged; the migration/backfill logs to `decision_log`; nothing exfiltrated silently. |
| **I1 Mission fidelity** | Data is captured only to serve her search; no source is added that ranks for anyone but her. |
| **I5 Explainability** | Every promoted field carries provenance (source payload / snapshot); property-history & transit are inspectable, not opaque scores. |
| **I7 Sovereignty** | The parser survivor + grafts change only by the director's Pick; migration is reversible (backup + idempotent + additive). |
| **I8 English** | All code / comments / tests English (this English spec is canonical; the Chinese copy is a review companion). |
| **Hard boundary (above §2)** | Human-in-the-loop browser capture only; no headless scraper / request-replay / anti-bot evasion. Capture gets richer, never automated. |

## 6. Tests
- **Migration:** all 480 rows preserved with ids/status; `unit_id` backfilled; buildings/units created;
  re-running the migration is a no-op (idempotent); a DB with the old flat schema upgrades cleanly.
- **`is_no_fee` fix:** a search-card row with no no-fee badge migrates to NULL (not False); a real "no fee"
  badge stays True; a detail-verified value is untouched; the backfill is logged.
- **Parser (winner):** re-parses the 213 archived pages with zero fabricated fields (every emitted value
  appears in the payload); property-history & transit rows extracted where present; unknown → NULL;
  malformed page → `[]`, never a crash.
- **Snapshot persistence:** every capture writes a `listing_snapshots` row; identical payload → same
  `content_hash` → no dup snapshot but `last_seen_at` advances; changed price/description → new snapshot;
  unknown structure → `parse_status='raw_only'`, data retained.
- **Grounding/honesty:** a value not present in the payload is dropped to NULL; a conflicting RSC vs ld+json
  value is flagged, not silently picked.
- **Regression:** the existing suite stays green; scorer / NYC gates / dedup / commute unaffected by the
  additive schema.

## 7. Fossil / rollback
Additive: new tables + snapshot writes + a new/merged parser; the flat `listings` table and every existing
row are structurally untouched. Rollback = restore the pre-migration DB backup; the parser change reverts
like any code. Culled tournament parsers are recorded as fossils (§6/I6) with their 213-corpus eval scores
and rejection reasons — revivable after a future StreetEasy redesign.

## 8. Handoff checklist for the mainline dev chat
1. Read [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + [DATA_COLLECTION_NORTH_STAR.md](../DATA_COLLECTION_NORTH_STAR.md)
   + this doc. No amendment (I2/I6/I3 honored by design, §0).
2. **Back up `data/nest.db` first.** Build in spine order: **schema + migration (§1)** → **parser upgrade
   via the §2.1 Pick tournament (§2)** → **snapshot persistence (§3)**.
3. Run the **parser tournament per §2.1:** many bold diverse parsers → re-parse the 213
   `data_test/captures/raw-*.json` corpus → self-score → adversarial refuter (tries to prove fabrication /
   mis-mapping) → head-judge, scored under the §4 quality weights; **keep top-N**; present the ranked slate
   to the director; **director picks the survivor + ratifies grafting the best extractors of the runners-up**;
   losers fossilized with scores/reasons. Only the Pick changes the live parser.
4. Fix the `is_no_fee` crack in the migration (462 False→NULL); log it. Fold the address canonical-formatter
   in before the (building, unit) key.
5. English-only; captures logged (I3 floor); honesty gate on every field (§0).
6. Write §6 tests; keep the suite green. **Do NOT build the image download, NYC enrichment, discovery, or
   capture-UX in G9** — those are the deferred leaves (§9).
7. Fill the EVOLUTION_LOG **G9** entry. Nothing merges / no parser swap without the director's explicit Pick (I7).

## 9. Roadmap re-ordering (recorded so the arc stays coherent)
G9's director decision re-orders the G8 §9 "brain" roadmap: **data supply comes before demand-side
learning**, because G8's brain is starved (§0). This supersedes the G9 slot in G8's roadmap.

- **G9 (this) — Data foundation.** Unit-centric hybrid schema + grounded RSC/ld+json extraction (Pick
  tournament) + raw snapshot archive + 480-row migration + the `is_no_fee` honesty fix. *Feeds the brain;
  does not change it.*
- **G9.x / G10 leaves (deferred, decoupled — parallelizable, no selection):**
  - **Image pipeline** — download CDN originals into `/data/media` (rate-limited, capped; sub-charter §5).
  - **NYC Open-Data enrichment (M4)** — load the scaffolded-but-empty `nest/enrichment/rentstab.py`
    (DHCR/nycdb), then HPD violations / PLUTO; building-level joins keyed on the §1 address normalization.
    $0, keyless, offline — the highest value/lowest risk breadth.
  - **Detail-capture UX (M5)** — queue-guided browsing, uncaptured badge, deep-link "open & capture"
    buttons to make the human's detail pass low-friction (low fitness weight, but it drives the coverage §4
    rewards).
- **G10 — Preference elicitation + richer feedback capture** *(the former G8-roadmap G9).* Learn her
  tastes by asking + wire the G7 feedback channel; now sitting on real listing data.
- **G11 — Recommendation surface** · **G12–13 — Learning + eval maturity (M2)**, gated by the G8 eval
  harness (the humility test throughout).

## 10. EVOLUTION_LOG G9 entry — skeleton (fill on ship)
```
### G9 — Data foundation: unit-centric schema + grounded detail extraction + raw snapshot archive

- Generation ID: G9
- Parent version(s): G8
- Child variants: N competing detail-page parser designs (Pick tournament, §2.1); the schema
  migration + snapshot persistence are single-path spine steps (complements).
- Mutation description: §5 new-source/data-schema intelligence — evolve nest.db into the unit-centric
  hybrid model (buildings/units/snapshots/media/property_history/transit); RSC+ld+json grounded
  extraction upgrade won by tournament over the 213-page archive; persist raw snapshots (close the
  main-path raw-discard gap); fix the is_no_fee=False honesty crack (462→NULL). Images / NYC enrichment
  / discovery / capture-UX deferred to leaves (§9). No M1/M2 change.
- Mode: Open complement spine + one embedded Pick tournament (the parser). North Star v1.4 + data
  sub-charter; no amendment (I2 grounding + I6 preservation + I3 logging honored by design).
- Scores (§4): Gate PASS — [I2 no fabrication + is_no_fee fixed; I6 all 480 rows/ids preserved; I3
  logged; I8]. Fitness (quality-weighted): [extraction accuracy on the labeled subset; decisive-field
  coverage 3/480 -> ?; description coverage 18/480 -> ?; property-history/transit rows recovered;
  re-parseability %]. Humility test applied — did quality actually rise, or just row count?
- Selection result: [winning parser] + [grafts harvested from runners-up]; migration + snapshot spine merged.
- Fossil status: living = [winning parser + grafts] + hybrid schema; fossils = [culled parser designs +
  their 213-corpus eval scores + rejection reasons, revivable].
- Dependencies: none new (stdlib + existing bs4). Cost: $0 (offline re-parse; no new API).
- Tests: [N] pass. Coverage report: [before/after decisive-field + description coverage; parser accuracy
  on the 213-page corpus].
- Human notes: [director: data is the bottleneck; quality over ease; spawn children to compare; foundation
  spine, images/enrichment later].
- Next-generation recommendation: G9.x leaves (image pipeline, NYC enrichment, capture UX) → G10
  preference elicitation on real data.
```
