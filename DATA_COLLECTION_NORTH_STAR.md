# Data Collection North Star

> Scope: this document governs everything related to acquiring, structuring, and storing listing data from StreetEasy. It is a sub-charter of the main project north star. When in doubt on data collection matters, this document wins over improvisation.
>
> Language discipline: all code, comments, and working notes derived from this document must be in English.

---

## 0. Baseline: the current system this document evolves from (verified 2026-07-05)

This document is NOT greenfield — it governs the EVOLUTION of the system that already runs. Ground truth from a live scan of the running stores:

- **Volume & coverage:** main store `data/nest.db` holds ~480 listings (477 `streeteasy` + 3 `manual`). Decisive NYC fields (broker fee / deposit / rent-stabilized) exist on only **3** of them (all manual); listing descriptions on ~**18**; recorded feedback = **1 like / 0 reject**. The G8 LLM "brain" is architecturally sound but starved — feeding it is this document's whole purpose.
- **Storage today = two flat single-table stores**, not the hybrid model in §4:
  - main `data/nest.db` — one `listings` table (NYC-domain columns + a flexible `attributes` JSON bag). **This is the store this document evolves.**
  - lab `data_test/capture.db` — one `listings` table (+ a merged `raw_json` column), plus **213 `data_test/captures/raw-*.json` full-page HTML files on disk — currently the ONLY raw archive.**
- **Raw payloads are mostly NOT persisted:** the main capture path (`nest/services.ingest_capture`) parses then DISCARDS the page; only the lab path keeps raw HTML. So "re-parse history after a shape change" (a core promise below) does not yet hold for the main store.
- **Embedded-JSON shape:** modern StreetEasy detail pages carry their data in **Next.js RSC flight chunks (`self.__next_f.push`) + ld+json `@graph`** — verified on **213/213** archived pages. `__NEXT_DATA__` appears on **0** of them; it belongs to an older page generation. (This inverts a v1 assumption — corrected in §3.)
- **Capture lands in the cloud by default:** the browser extension POSTs to the Railway hub (`.../capture`), not localhost, since G6.1 (cross-device capture). Privacy posture is the project's v1.4 "transparency floor," not data-locality — see §1 and §5.

Three reconciliation decisions were locked with the maker on 2026-07-05 and are folded into §1/§3/§4/§5: **(1)** RSC + ld+json are the PRIMARY extractors; **(2)** the hybrid schema is an ADDITIVE evolution of `data/nest.db` (migrate the ~480 rows), not a new store; **(3)** the cloud hub is intentional.

> **Post-G9 corrections (2026-07-06, folded into §3 above).** After G9 shipped (`b3293a0`), two authoring-time details were corrected against the running parser: **(a) the RSC financial shape is NESTED under a `pricing` object** (`price` / `securityDeposit` / `netEffectiveRent` / `monthsFree` / `moveInFees[]`) plus `propertyHistory[]` and `media.photos[].key` — **not** the flat `grossRent` / `brokerFee` / `noFee` scalars this doc first assumed (§3 now reflects reality; `nest/sources/se_detail.py` is the source of truth). **(b) The archive/eval corpus** is now **248 captures / 68 detail pages** (the earlier "213" was the raw-file count at authoring); the RSC-primary / zero-`__NEXT_DATA__` finding held across that detail corpus. Where §0/§3/§4 still say "213", read it as "the archived detail corpus".

---

## 1. Core Principles (non-negotiable)

1. **Human-in-the-loop browsing is the foundation.** Data enters the system through real human browsing sessions on StreetEasy, captured passively by a Chrome extension. We do NOT build headless scrapers, unattended tab-cycling loops, or anything that automates access to StreetEasy itself — with one bounded exception the maker added on 2026-10-14: the human-started timed queue of §6. StreetEasy is Zillow-owned, protected by HUMAN Security, and its terms prohibit automated access. The email-alert parser (already in production) remains the only fully automated ingestion path, because parsing our own inbox is unambiguously compliant. Captured pages POST to the shared Railway hub by default (not localhost), since G6.1 — browsing on any device feeds one store; the privacy posture is the project's v1.4 transparency floor (be honest about what is stored and why), not a data-locality guarantee. The hard behavioral boundary is §6.
2. **Capture everything, promote selectively.** Detail pages have highly variable fields across listings. We never try to enumerate every possible field as a SQL column. Raw captured payloads are stored whole; only stable, query-critical fields are promoted to columns.
3. **The unit is the entity, not the listing.** A physical unit (building + unit number) gets relisted repeatedly with different listing IDs. All history, media, and analysis attach to the unit; listings are events in a unit's timeline.
4. **Prefer embedded JSON over DOM scraping.** StreetEasy detail pages are Next.js apps. The full page data exists as JSON inside the HTML. Extract that; CSS selectors are fallback only.
5. **Archive images by downloading CDN originals, never by screenshotting.** Screenshots are the fallback of last resort (e.g., canvas-rendered floor plans).

---

## 2. What a Detail Page Contains (field inventory, verified July 2026)

Observed structure from live listing pages (example: 1277 East 14th St #708A, "The Vitagraph", Midwood). Treat this as the extraction target, but assume any field can be absent on any given listing.

### Unit / listing level
- Pricing: base rent, net effective rent, concession (e.g., "1 month free"), lease term
- Size: ft² (FREQUENTLY MISSING — must be nullable), $/ft², room count, beds, baths
- Full free-text description ("About" section) — critical LLM input
- Market signals: days on market, last price change, status (active / rented / delisted) with dates
- Policies: pets, etc.
- Home features: dishwasher, washer/dryer, private outdoor space (type), etc.
- Brokerage listing ID, listing agent / team / company
- Media flags: photo count, video, 3D tour, floor plan

### Building level (separate entity, shared across units)
- Building name, address, unit count, stories, year built, building type
- Amenities in three groups: "Services and facilities" (bike room, concierge, doorman, elevator, laundry, live-in super, parking, storage), "Wellness and recreation" (gym, playroom), "Shared outdoor space" (courtyard, deck, roof deck)

### High-value blocks that are easy to miss
- **Property history table**: full price/event timeline for the unit across all past listings (dates, prices, listed/rented/price-change events). Feeds rent-stabilization scoring and negotiation analysis. ALWAYS parse and persist this.
- **Transit table**: precomputed subway lines + distances (e.g., "B, Q at Avenue M — under 500 feet"). Feeds commute scoring directly and saves Google Maps API calls.
- **Geo coordinates**: present in page meta tags (`geo.position`). No geocoding call needed when this is present.
- **Past listing photos**: photos from previous listings of the same unit appear on the current page. Capture their URLs too.

---

## 3. Extraction Strategy (priority chain)

The extension ships the full rendered page to the backend; ALL parsing happens server-side (this is already how `se_parser` works). Extraction is a strict fallback chain, ordered to match what modern StreetEasy pages actually expose (verified 2026-07-05, §0):

1. **RSC flight chunks** — `<script>self.__next_f.push([1,"…escaped json…"])</script>`. Concatenate all push chunks and JSON-unescape into one blob (`se_detail.rsc_blob`). **The financial/market data is NESTED, not flat scalars** — the verified shape (ground truth = `nest/sources/se_detail.py`, the shipped G9 parser):
   - **`pricing` object** (decode the balanced structure after `"pricing":`): `price` (the rent), `securityDeposit`, `netEffectiveRent`, `monthsFree`, `leaseTermMonths`, and **`moveInFees[]`** — each `{typeLabel, calculation:{calculationType:'FLAT_FEE', feeQuantifier}}`. **Broker fee is DERIVED** from a `moveInFees` entry whose `typeLabel` contains "broker" (its `feeQuantifier` is the amount; a broker line ⇒ `is_no_fee=False`). Deposit / application fee fall back to `moveInFees` when the scalar is null.
   - **`propertyHistory` array** (balanced after `"propertyHistory":`): entries with `listingId` + `rentalEventsOfInterest[]` (`{date, status, price}`) + `photos[].key` (past-listing photos).
   - **`media` object**: `photos[].key` (current-gallery photo keys → CDN url).
   - **Top-level scalars** (`scalar_after` — the value right after the key): `bedroomCount`, `fullBathroomCount` + `halfBathroomCount` (baths = full + ½·half), `livingAreaSize` (sqft), `yearBuilt`, `daysOnMarket`, `onMarketAt`, `listingId`, plus `geoCenter{latitude,longitude}` (geo fallback), and the RSC `description.content` object (description fallback).
   - **There is NO flat `grossRent` / `brokerFee` / `noFee` / `sqft` / `floor` / `dueUpFront` key** — those were a pre-build assumption; the real page nests everything under `pricing` (verified across the detail corpus). `is_no_fee` is never fabricated from a broker-less schedule (`INFER_NO_FEE_FROM_SCHEDULE=False`, I2).
2. **ld+json `@graph`** — `<script type="application/ld+json">`. **Primary source for canonical structured entities:** the `Apartment` node (address, "Monthly Rent" in `additionalProperty`, **`about.description` — the primary description / brain-fuel source, present on the full detail corpus**, amenityFeature, photo, geo), the `ApartmentComplex` node (geo lat/lng, building amenities), and `SubwayStation` nodes (name + `additionalProperty` routes + distance → feeds the §2 transit table).
3. **`__NEXT_DATA__`** — `<script id="__NEXT_DATA__">`. **Historical fallback only.** It carried the full payload on an older page generation and appears on 0/213 current pages; keep a parser for it so archived/older captures still re-parse, but do not rely on it for live pages.
4. **DOM selectors** — last resort, only for fields verifiably absent from 1–3. Prefer `data-testid` attributes over CSS classes (StreetEasy's hashed module class names churn).

Always persist the FULL captured payload to the backend (see §4 `listing_snapshots`); do not filter fields client-side. Field promotion happens server-side, so extraction-logic changes never require re-capturing — they re-parse stored snapshots.

**FAILURE POINT — embedded-JSON structure drift:** none of the RSC, ld+json, or `__NEXT_DATA__` shapes are public APIs; all change without notice (the `__NEXT_DATA__` → RSC migration is exactly this having happened once already). Mitigations: (a) store the raw payload regardless, so re-parsing after a shape change recovers everything already captured; (b) the server-side parser must fail soft — unknown structure logs a warning and stores the snapshot as `parse_status='raw_only'` rather than dropping data; (c) add a canary that alerts when the promoted-field extraction rate drops sharply; (d) honesty (I2): a field the parser cannot confidently locate stays NULL, never guessed (this is why the current `se_parser` token-matches keys and range-checks values).

---

## 4. Database Schema (hybrid model — an ADDITIVE evolution of the existing `data/nest.db`)

Target store: the **existing** main `data/nest.db` (SQLite on the Railway Volume at `/data`, JSON1 extension) — NOT a new database and NOT the lab `capture.db`. The current single flat `listings` table (NYC-domain columns + an `attributes` JSON bag, ~480 rows) is KEPT and evolved: the scorer, NYC rules, dedup, commute cache and web layer all depend on it. We ADD the entity/versioning tables around it and link them in.

```
buildings
  id, name, address, neighborhood, borough, lat, lng,
  unit_count, stories, year_built, building_type,
  amenities_json, created_at, updated_at

units                          -- first-class entity
  id, building_id, unit_number,
  UNIQUE(building_id, unit_number)

listings                       -- EXISTING flat table — KEPT and evolved, do NOT recreate.
  (keep all current columns + the attributes JSON bag.)
  ADD ONLY:  unit_id (FK -> units, NULLABLE until backfilled), first_seen_at, last_seen_at
  -- "promoted" fields map to what already exists: price=rent, description=notes;
  --  sqft / beds / baths / security_deposit / tenant_broker_fee / is_rent_stabilized are columns;
  --  net_effective_rent / concession / days_on_market / year_built / listing_id / rooms
  --  stay in attributes until a query or scorer need justifies promoting them (§7).

listing_snapshots              -- immutable capture log
  id, listing_id, captured_at, content_hash,
  raw_json,                    -- full payload, LLM consumes this
  parse_status                 -- 'parsed' | 'raw_only'

listing_media
  id, listing_id, source_url, variant, position,
  local_path (NULLABLE), downloaded_at, download_status

property_history               -- parsed from the detail-page history table
  id, unit_id, event_date, event_type, price, source_listing_ref

transit_proximity              -- parsed from the detail-page transit table
  id, building_id, lines, station, distance_text, distance_feet
```

**Migration of the ~480 existing rows (one-time, offline — never re-visits StreetEasy):**
- Derive each listing's `unit` and `building` from the building-slug + unit in its URL (reuse the normalization `capture_db._building_slug` already applies); create/link `buildings` + `units`; set `listings.unit_id`.
- Seed `listing_snapshots` from the existing raw archive: the 213 `data_test/captures/raw-*.json` full-page HTMLs (plus `capture.db.raw_json`) are the recoverable source — re-parse them into snapshots so history exists for already-captured pages. A row with no archived raw simply gets no snapshot (an honest gap, never a fabricated one).
- Fold in the **`is_no_fee` honesty fix**: backfill search-card rows whose no-fee was recorded `False` merely because a tag container was present, back to NULL/unknown (462/480 rows today, §0). Only a real "no fee" badge or a detail capture may set a non-null value (I2).
- Converge the two stores: after this, main `data/nest.db` is the single source of truth; the lab `capture.db` becomes a capture/staging front-end (or is retired, §8). No third parallel store is introduced.

Rules:
- Snapshot dedup: compute `content_hash` over the normalized raw payload; identical hash within the same listing → skip insert (but update `last_seen_at`). Different hash → new snapshot (this is how price/description changes are versioned for free).
- **FAILURE POINT — hash instability:** raw payloads contain volatile noise (timestamps, view counters, ad slots). Hash a NORMALIZED projection (strip known-volatile keys) or dedup will never fire. Maintain the volatile-key strip list in one place.
- Email-parsed listings create stub rows (`listings` with minimal fields, no snapshot). A detail-page capture upgrades the stub. Match stubs to captures by URL, falling back to (address + unit number) normalization.
- **FAILURE POINT — unit identity collisions:** address strings vary ("1277 E 14th St" vs "1277 East 14th Street"). Normalize addresses aggressively (single canonical formatter, applied everywhere) before building the (building, unit) key.

---

## 5. Image Pipeline

1. Extension extracts ALL photo URLs from the page (current listing gallery + past-listing photos + floor plan). Photos live on `photos.zillowstatic.com` with size-variant filename suffixes (`-full`, `-se_extra_large_1500_800.webp`, `-se_large_800_400`, `-se_medium_500_250`).
2. Extension POSTs URLs with the capture payload. It does NOT download images itself.
3. Backend queues downloads (prefer `-full`, fall back to largest available variant) into `/data/media/{unit_id}/{listing_id}/{position}.{ext}`.
4. Downloads are rate-limited (e.g., 1 req/sec, jittered) with retry + exponential backoff; status tracked in `listing_media.download_status`.

Why download instead of hotlinking: CDN URLs die after listings are removed, and post-removal access is a core value of this system.

Usage boundary: these photos are broker-copyrighted. Personal-use archive for one apartment search only. Never expose them publicly, never redistribute. Storage is the Railway Volume (`/data/media`, shared across the maker's devices per §0's cloud hub), not the local machine; the posture is the v1.4 transparency floor — the archive is private to the maker's single-user instance and served to no one else.

Screenshots: only as fallback when an asset is not URL-addressable (e.g., canvas-rendered floor plan). Use full-page capture via the extension, store under the same media path with `variant='screenshot'`.

**FAILURE POINT — Railway Volume disk growth:** ~50-70 images per listing at full resolution adds up fast. Enforce a per-listing cap or downscale-on-save policy, and add a disk-usage check to the scheduler with an alert threshold.

---

## 6. Capture Automation (allowed forms, and the hard boundary)

### Allowed
- **Passive capture:** content script auto-runs on every `streeteasy.com/building/*` page load; captures and POSTs with zero user clicks. Browsing IS collecting. Search-result pages may also be passively captured to create/refresh stub rows.
- **Queue-guided browsing:** backend exposes `/api/uncaptured` (listing URLs known from email alerts but lacking a snapshot). Extension badge shows the uncaptured count; a single click opens the next small batch (≤5) of tabs. The human remains present and reviewing; capture happens passively on load.
- Dedup-aware re-capture: revisiting an already-captured page is fine; snapshot hashing handles it.
- **Human-started timed queue** *(amendment, decided by the maker on 2026-10-14)*: the maker may start,
  with one click, a bounded queue that loads a known list of StreetEasy pages — search results, or
  listings Nest already holds — into ONE viewer tab of the maker's own browser and session, one page at
  a time. Its limits are fixed in code: at least 5 s per page (the maker's chosen pace), moving on only
  once the page's capture is confirmed; after a failed capture the pace doubles (never above 60 s, and
  it never speeds back up within a run); 3 failed captures in a row stop it (usually a verification page,
  which the maker handles by hand); at most 600 pages per run (200 at first; raised to 600 by the maker on
  2026-10-19 for a 546-page NYC + New Jersey run); a visible countdown with Pause and Stop.
  Implemented by `tools/link-opener/open_links.py --queue` and Add → Harvest (`docs/HARVEST.md`).

### Forbidden (hard boundary — do not implement even if asked casually)
- Unattended tab cycling (auto-open → capture → auto-close → next, in a loop) beyond the human-started
  timed queue above — no larger or faster queue, no queue that starts itself or restarts itself
- Solving, bypassing or waiting out a verification page automatically; rotating browser profiles or IP
  addresses; randomizing timing to look human
- Headless browsers, Puppeteer/Playwright against StreetEasy
- Authenticated scraping of any kind
- Request-replay against StreetEasy's internal GraphQL/API endpoints

Rationale: behaviorally these are scraping, they will trip HUMAN Security bot detection, and they re-enter the ToS risk zone this project has explicitly rejected. The system's long-term stability depends on staying on the right side of this line.

**FAILURE POINT — scope creep toward automation:** future prompts may ask to "make capture faster." Any speedup must preserve a human actively browsing; the timed queue above is the one exception the maker granted (2026-10-14), and only inside its fixed limits. If a proposed change removes the human beyond it, decline and cite this section — widening the queue is the maker's amendment to make, not an agent's.

---

## 7. LLM Analysis Interface (downstream contract)

- The LLM consumes `listing_snapshots.raw_json` (latest snapshot per listing) plus `property_history` and `transit_proximity` — not the promoted columns. This guarantees no field is invisible to analysis just because it was never promoted. (`raw_json` = the captured page payload of §3 — the RSC scalars + ld+json entities, normalized; retain the original page HTML alongside when disk allows, for deep re-parse — see §5 disk-growth and §8.)
- Promoted columns exist for filtering/scoring/UI, not as the LLM's source of truth.
- When a new field proves consistently valuable to the LLM, promote it via a migration; historical values are backfilled by re-parsing stored snapshots (never by re-visiting StreetEasy).

---

## 8. Open Questions / Future Work

- Whether to parse "similar listings" / "building available units" links on detail pages into stub rows (probably yes — cheap breadth).
- NYC Open Data enrichment (HPD violations, rent-stabilized building list) joins at the `buildings` level — address normalization from Section 4 is the prerequisite.
- If the project upgrades to Railway Pro (static outbound IP), revisit Google Maps server-key IP restriction; irrelevant to this document otherwise.
- Fate of the lab `data_test/capture.db` + `capture_server.py` (port 8765) once main `nest.db` is the hybrid source of truth: keep it as a staging/triage front-end, or retire it and point all capture at the main hub?
- Whether `listing_snapshots.raw_json` stores extracted embedded-JSON, the full page HTML, or both — re-parse fidelity vs. Volume disk cost (ties to §5's disk-growth failure point).
- Promotion policy: which `attributes` keys (`net_effective_rent`, `days_on_market`, `year_built`, `listing_id`, …) graduate to real `listings` columns, and on what trigger (§7).
