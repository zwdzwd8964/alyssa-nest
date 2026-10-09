# Nest — Evolution Log

**The lineage record of the organism.** Runtime memory (`decision_log`, in the app DB) records what
the *app* does for Alyssa. This log records what the *system's own evolution* does — each generation,
its variants, how they were judged, which survived, and which became fossils.

Keeping this log is **I6 (append-only memory)** applied to Nest itself: entries are appended, never
rewritten or deleted. Git history is the tamper-evident backing store. From these entries an
evolution-history graph can later be generated automatically.

Governed by [NORTH_STAR.md](NORTH_STAR.md) §7. Read the North Star before proposing any change.

---

## Entry format (North Star §7)

Every generation is recorded with these fields:

```
Generation ID              A unique id (G0, G1, …)
Parent version(s)          The generation(s) this one descends from
Child variants             The candidate(s) spawned this generation
Mutation description       Which §5 direction(s) each child pushed
Mode                       Open | Pick   (§5)
Scores                     Per §4 dimension, with this round's weights (gate is dimension 0)
Selection result           survived | culled | frozen
Rejected reason            If culled or frozen
Fossil status              living | fossil | revived-from <id>
Human notes                The sovereign's remarks / decision
Next-generation recommendation
```

Conventions:
- **Living** variants sit on `main` (or a merged branch). **Fossils** are kept — as a git branch/tag,
  a worktree, or (until a variant is branched) a recorded description here — never deleted (**I6**).
- The **constitutional gate (§4 dimension 0)** is pass/fail. A child that fails it is unfit no matter
  what else it improves; it is culled (and fossilized with the reason), never merged.
- Non-trivial variants carry an **adversarial self-review** (an honest attempt to *refute* the claim
  of improvement) before any score is trusted.

---

## Generations

### G0 — Hatching (the root)

- **Generation ID:** G0
- **Parent version(s):** none — hatched from the seed spec `system_prompt.md`
- **Child variants:** Nest **v0** (single hatched organism; the mainline root)
- **Mutation description:** N/A — hatching from a seed spec, not a mutation round
- **Mode:** N/A — predates mode selection; the North Star was ratified at the end of this step
- **Scores:**
  - Gate (§4 dim 0): **PASS** — all immutable principles I1–I8 upheld (local-only data, no runtime
    network, honesty/red-flag surfacing, explainable scoring, append-only memory, English-only).
  - Adversarial self-review: **PASS** at hatching (North Star changelog v1.0).
  - Per-dimension numeric §4 scores were **not** recorded at hatching. (Not invented here — **I2**.)
- **Selection result:** survived
- **Fossil status:** living — the mainline root
- **Human notes:** Locked at hatching (2026-07-02): codename **Nest**; stack FastAPI + SQLite +
  Jinja2/HTMX (HTMX vendored locally); the full heart loop runs end to end; 31 tests pass. See
  `README.md`. North Star drafted (v1.0) and extended to v1.1 (evolution machinery) in this session.
- **Next-generation recommendation:** Establish the evolution substrate (git + this log), then run
  the first evolution round. North Star §10 recommends Open for the first round and reserves Pick for
  the scoring strategy (M1).

### G1 — Substrate: git version control + evolution log

- **Generation ID:** G1
- **Parent version(s):** G0
- **Child variants:** one approved operational graft (no competing children this step)
- **Mutation description:** §5 *Risk-control / robustness* + *evolvability* — install the substrate
  that multi-child evolution and the fossil record depend on:
  - `git init` on branch `main`; G0 committed as the mainline root so future children can branch off
    it and losers can be fossilized as branches/tags (§5, §6).
  - `EVOLUTION_LOG.md` created — the standardized §7 lineage record (M7: data schema & lineage).
  - `.gitignore` already excludes Alyssa's private data (`/data/`), so **I3** holds under version
    control: no listings, feedback, or DB are ever committed.
- **Mode:** Open — a single, human-approved, low-risk soil-tilling step (North Star §10), not a
  competitive round.
- **Scores:**
  - Gate (§4 dim 0): **PASS** — touches no §2 principle; English-only (I8); no runtime behavior or
    network change (I3); append-only and fully reversible (I6, I7).
  - Competitive §4 scoring: N/A for a single-candidate substrate step. Fitness rationale: raises
    *evolvability* (§4 dim 7) and *risk control* (§4 dim 9), and makes §6 fossils and §7 lineage real.
- **Selection result:** survived
- **Fossil status:** living
- **Human notes:** Director chose **Pick** as the mode for the upcoming first real round, with the
  round's target to be **specified by the human** (manual control — the AI produces diversity, the
  human chooses direction; nothing merges to `main` without an explicit pick). This is the human's
  call per I7 and §10 ("the mode is yours to set, per round").
- **Next-generation recommendation:** **G2 — first Pick round.** Await the human's stated need /
  environmental pressure, then spawn several bold, direction-diverse candidates in the mutable layer
  (§3, §5 palette), score each under §4 with an adversarial self-review, present them with a
  recommendation, and let the human pick the survivor; graft the best of the runners-up and fossilize
  the rest.

### G2 — SEARCH / data-source capability (Pick mode)

- **Generation ID:** G2
- **Parent version(s):** G1
- **Child variants:** six research-backed architectures — api-first (RentCast spine), aggregator
  (SearchProvider mesh), **hybrid-capture (discover-then-verify)**, public-first (free public-data
  enrichment), search-first (Brave funnel), minimal (single RentCast). Full dossier (all designs,
  scores, and adversarial findings) in `evolution/G2-search-data-source-tournament.md`.
- **Mutation description:** §5 *New-source / intake-first* (+ UX, domain-intelligence, risk-control).
  Introduce a first-class discovery/search capability answering "where do listings come from?", plus
  shared price/area/beds filters. All six converged on the honest ceiling the verified research forced:
  a lawful, evasion-free (thin) discovery layer yielding blank-but-tagged stubs, the EXISTING
  bookmarklet capture as the sanctioned source of the decisive NYC fee/deposit fields, and free offline
  enrichment. StreetEasy-scraper resellers and SERP resellers were rejected as non-abusive-floor breaches.
- **Mode:** Pick — six designs scored (self-score + independent refuter + head-judge synthesis, a
  31-agent tournament); the human selected the winner; the winner was then implemented (no runnable
  prototypes this round).
- **Scores (self → refuter → head-judge total):** hybrid-capture 8.06 → downgrade → **7.3 (rank 1)**;
  search-first 7.29 → 6.9 (2); public-first 7.65 → 6.8 (3); aggregator 7.10 → 6.7 (4); api-first
  7.18 → 6.4 (5); minimal 7.24 → 6.2 (6). All six PASS every hard gate (I2 honesty, I3 privacy,
  non-abusive floor, I5 explainability, I8 English).
- **Selection result (human, final): SURVIVED — hybrid-capture implemented** with its three required
  honesty fixes, plus the **public-first enrichment registry grafted**. Discovery layer = **Brave**
  (paid, ~$5/mo) + **RentCast** (free tier). Unverified stubs are shown **in-rank with a persistent
  "unverified — capture to confirm" badge** (the director's honesty-policy choice, which made the
  tri-state honesty foundation mandatory and airtight).
- **Fossil status:** living = hybrid-capture (mainline) + public-first (enrichment harvested). Fossils
  (recorded, never deleted — §6): **minimal, api-first, aggregator**; **search-first** retained as the
  documented lean fallback (Brave-only spine). Rationale + refuter findings preserved in the dossier.
- **What shipped:**
  - *Honesty foundation (the #1 required fix):* fee / deposit / no-fee / rent-stabilized are now
    TRI-STATE (None = unknown). `nyc_rules` is unknown-aware (partial move-in cost with
    `complete`/`unknown_components`; new `fees_unverified` flag; None-safe comparisons); the scorer
    already treated None as "unknown", so a stub's blank fee can never earn a fabricated "no-fee"
    credit. DB columns made nullable via an idempotent G2 migration for pre-G2 databases.
  - *Discovery seam (M3):* `DiscoverySource` ABC + `RentCastDiscoverySource` (structured stubs,
    neighborhood→zip, local price filter, address-based find-&-capture link, fee fields left unset) +
    `BraveDiscoverySource` (lead-only URLs, no snippet-fee parsing). Local gitignored API-key handling
    (env var or in-app), graceful degrade with no key.
  - *Filters (M5/M7):* `repository.query_listings` + a `/` filter form (price/area/beds over local
    listings); the same criteria parameterize discovery.
  - *Enrichment scaffold (M4, graft):* `nest/enrichment/` pipeline + a caveated building-level
    rent-stabilization signal (into `attributes`, never flips the unit boolean); a clean no-op until
    its dataset is downloaded — depth deferred to G3.
  - *UX (M5):* `/search` page (filters + provider selection with cost tiers + per-use-consent copy +
    local key entry), "unverified" card badge, "+?" partial-move-in marker, leads shown as
    open-&-capture links (nothing auto-saved silently).
  - *Privacy (I3):* discovery fires only on an explicit user search, carries only generic criteria,
    and never sends Alyssa's preference model / feedback / income; the non-abusive floor holds.
  - *Tests:* 48 pass (honesty guards, the G2 migration, discovery-stub honesty, search/filter web
    routes). End-to-end smoke verified.
- **Human notes:** Director ran this as a Pick round with a human-specified need; chose the in-rank
  "unverified" badge over holding stubs out of ranking, accepting the manual capture step as the honest
  ceiling. Live discovery awaits the director's Brave + RentCast API keys (code degrades gracefully
  until then).
- **Next-generation (G3) recommendation:** deepen the ENRICHMENT differentiator (real per-BBL DHCR
  join, HPD violations/complaints "show-the-bad", PLUTO pre-1974/6-unit prior, dataset refresh); harden
  capture against post-FARE StreetEasy lazy-loaded cost panels (JSON-LD lacks the fee fields; text
  heuristics need updating); consider a preference-learning generation that learns from search / save /
  feedback behavior. Pick mode remains reserved for the scoring-strategy (M1) head-to-head.

### G3 — StreetEasy capture toolkit (direct integration)

- **Generation ID:** G3
- **Parent version(s):** G2
- **Child variants:** none — a direct, human-specified integration, not a competitive round. Target:
  merge the lawful, human-assisted StreetEasy capture toolkit prototyped in `data_test/` into the main
  program. (G2's RentCast/Brave discovery was kept, not deleted — reserved for future use.)
- **Mutation description:** §5 *New-source / intake-first* + a bold restructure of capture. Port the
  LAWFUL half of the `data_test/` toolkit into Nest: the robust `se_parser` (search cards → many stubs;
  detail `__NEXT_DATA__`/ld+json → the FARE-Act fee / deposit / rent-stabilized fields), a browser
  extension, a rewritten html bookmarklet, and a Save-As import — all wired into Nest's own FastAPI
  `/capture` + repository so captures become first-class, scored Nest listings. New dependency:
  beautifulsoup4 + lxml (M8, stated reason: reliable detail-page parsing).
- **Mode:** Open — a single human-approved integration (the design was already settled by the prior
  informed HYBRID decision), not a tournament.
- **The hard boundary (held):** the `data_test/` EVASION half (patchright stealth defeating PerimeterX:
  `scrape_streeteasy.py`, `probe_streeteasy.py`, `discover.py`, `scrape_detail_clickthrough.py`) was
  **NOT productionized** — it stays a local, git-ignored feasibility fossil. The "no CAPTCHA/anti-bot
  evasion" floor (the assistant's hard line above the constitution) holds, faithful to
  `data_test/EVASION_DECISION.md`. The lawful toolkit is in fact STRICTLY BETTER for the goal: because
  a human loads each page, it reaches the DETAIL pages (where the fee/deposit data lives) that the
  evasion path was blocked from.
- **What shipped:**
  - `nest/sources/se_parser.py` (BeautifulSoup): search-card + defensive detail `__NEXT_DATA__`/ld+json
    parsing, token-aware key matching (no fabricated values), unknown → None.
  - `nest/sources/streeteasy.py`: maps se_parser output onto Nest tri-state fields. A search card only
    asserts `is_no_fee` when a "no fee" badge is present (absence = unknown, never "has fee"); the
    decisive fee fields are detail-only.
  - `repository.get_listing_by_url` + `update_listing`; `services.ingest_capture` — a SEARCH page adds
    many unverified stubs; a DETAIL page ENRICHES the matching stub (fill-unknowns-only, never clobber),
    turning it verified. Every new/updated listing is scored.
  - `/capture` route rewritten: accepts `{url,title,kind,html}` (JSON or form), parses + ingests,
    returns `{ok,added,enriched,total}`; CORS scoped to the StreetEasy origins the bookmarklet posts
    from + an OPTIONS / Private-Network preflight. New html bookmarklet; a Save-As `/import` page; the
    ported browser extension (`extension/`, endpoint → 127.0.0.1:8000). Intake page rewritten to explain
    the three lawful capture channels.
  - Composes with the G2 honesty foundation: a captured search stub is "unverified — capture to
    confirm" until a detail capture fills its fees.
- **Scores (§4):** Gate PASS — no evasion; honesty preserved end-to-end (verified on the real saved
  StreetEasy page: 14 stubs, zero fabricated fees); privacy held (captures are human-loaded pages, no
  code fetch; CORS loopback-only); English; explainable. Not a competitive round → no head-to-head
  weighting. Fitness: a large jump in *serves-her-real-interest* (real NYC listings + the detail fee
  data the evasion path couldn't reach) and *evolvability*, at the cost of one new dependency (M8).
- **Selection result:** survived — integrated on `main`.
- **Fossil status:** living = the lawful capture toolkit inside Nest. Fossil (kept local, git-ignored,
  NOT merged): the `data_test/` evasion scrapers.
- **Tests:** 54 pass (se_parser mapping honesty, search→detail enrichment, `/capture` route + CORS).
  End-to-end smoke verified against the real saved StreetEasy search page.
- **Human notes:** Director changed course from G2's RentCast/Brave discovery focus (kept for future)
  to the `data_test/` capture approach; the useful lawful half was merged, the evasion half declined at
  the assistant's hard line.
- **Next-generation recommendation:** smoother in-app review of extension auto-captures; soft-duplicate
  FLAGGING (building + beds + rent, never auto-merge) from capture_db's design; broaden capture parsing
  to other lawful sources. The standing G2/G3 backlog holds: per-BBL DHCR enrichment, capture robustness
  vs. lazy-loaded cost panels, and a preference-learning generation.

### G4 — Filter refinement · Deduplication · Visual polish

- **Generation ID:** G4
- **Parent version(s):** G3
- **Child variants:** Tracks B/C were a human-specified Open-mode integration; **Track A (deduplication,
  the priority) ran a 6-design SCORED TOURNAMENT** (the director's "多子代 + 锦标赛 + 留前一半") —
  full record in `evolution/G4-dedup-tournament.md`.
- **Mutation description:** §5 UX + domain-intelligence + risk-control. Cross-listing / cross-source
  deduplication (confidence-gated fold), extended tri-state-safe filters, and the Listings restyle.
  Touches M5 (presentation), M7 (schema/lineage: `duplicate_links` + `decision_log` dedup events),
  lightly M3. Scoring (M1), preference model (M2), source adapters (M3) unchanged.
- **Mode:** Open overall, with a **Pick tournament for the priority dedup track**: 6 designs
  (side-table+address, columns+address, geo-primary, ingest-first, rescan-review, hybrid-rich) scored
  under §4 + the G4 honesty gate with self-review + an INDEPENDENT honesty refuter; the top half
  survived (sidetable-address, rescan-review, columns-address); the director picked **sidetable-address
  + all 7 grafts**, HIGH-auto-fold, full scope (review screen + geo co-gate).
- **The design tension resolved:** loose detection ("宁多勿漏") + confidence-gated collapse — HIGH
  auto-folds (badged, reversible), MEDIUM/LOW only flags. A missing unit can NEVER reach HIGH, so the
  mandatory adversarial case (two different units, same building, identical rent, no unit number)
  FLAGS, never silently folds.
- **Scores (§4):** Gate PASS. Tournament totals: sidetable-address **8.64 (winner)**, rescan-review
  8.5, columns-address 8.0, ingest-first 8.14→downgrade, hybrid-rich 7.5→downgrade, geo-primary
  7.29→downgrade. The refuters killed three designs on REAL data (a StreetEasy URL's last segment is a
  rental id, not a unit → ingest-first under-folds; geo alone folds adjacent buildings → geo-primary;
  Queens house-number hyphens). Real-data verification: 319 listings → **1 genuine HIGH fold** (417
  Gregory Ave #2 ×2), **88 flag-only** suggestions, **zero listings vanished**, no unknown-unit fold.
- **What shipped:**
  - *Track A dedup (priority):* `nest/domain/dedup.py` (pure, unit-tested like nyc_rules) —
    `normalized_building` with the Queens-hyphen guard, `unit_token` (None = unknown, never a matching
    blank), `dup_signature` / `dup_confidence` (units-unknown-never-HIGH; any known-field conflict
    blocks a fold; a geo co-gate reads lat/lng from the attributes bag to close the borough-agnostic
    edge), `cluster` (union-find honoring dismissed + confirmed pairs), `union_view` (first-known-wins,
    conflicts recorded, red flags unioned). Persistence: a `duplicate_links` materialized-view table
    with `decision_log` (event_type='dedup') as the append-only AUTHORITY (I6). `services.compute_dedup`
    + `ranked_grouped` (folds AFTER filtering, so a filtered-out member is simply absent) +
    `dedup_action`. Web: `/` folds into primary cards (expand members, LOUD `.dup-conflict` showing both
    values, split control); `/duplicates` review screen (folded groups + Possible/Weak suggestions with
    confirm / merge / split / dismiss); nav + CSS.
  - *Track B filters:* `verified_only`, `rent_stabilized_only`, `max_deposit` — all tri-state-safe (NULL
    never passes a positive filter nor a 'false' bucket). (The G4 base commit `ab4e108` shipped the
    q / no_fee / neighborhoods filters + `facets` + the Listings restyle.)
  - *Track C polish:* the G4-base warm image-card grid + left filter sidebar; honesty markers (red
    flags, "unverified", dup-conflict) kept loud / high-contrast.
- **Selection result:** survived — all three tracks integrated on `main`.
- **Fossil status:** living = sidetable-address dedup (grafts 1-7). Fossils (recorded in the dossier,
  not built): geo-primary, ingest-first, hybrid-rich — each with the real-data hazard that sank it.
  rescan-review + columns-address were top-half survivors whose best ideas were grafted in.
- **Deviations (honest):** (1) the geo co-gate reads lat/lng from the `attributes` bag rather than
  promoting them to first-class columns — delivers the co-gate with no model change; column promotion
  deferred to a future map generation. (2) HTMX instant filtering deferred — the GET filter form works
  via normal navigation. (3) the fold layer computes live from `cluster` + `decision_log` each render
  (319 rows, trivial); `duplicate_links` is kept as a forward-compatible materialized-view table.
- **Tests:** 70 pass (13 dedup pure incl. the adversarial case + Queens guard + geo co-gate + union;
  2 dedup integration fold/flag/dismiss/merge; 1 tri-state filter safety; the prior 54). Real-data
  smoke over 319 listings verified.
- **Human notes:** Director changed course to a tournament for the dedup track (keep the top half),
  chose collapse-into-one-card + loose threshold + HIGH-auto-fold + full scope. The debug/ops chat's
  316-listing data sync + filter/restyle base was committed first as `ab4e108`.
- **Next-generation recommendation:** HTMX instant filtering + active-filter chips-with-clear; promote
  lat/lng to first-class columns for a map view; a preference-learning generation (M2) from
  search/save/feedback; the standing G2/G3 backlog (per-BBL DHCR enrichment, capture robustness vs
  lazy-loaded cost panels); and the reserved M1 scoring-strategy Pick round.

### G5 — Map view · Commute estimation

- **Generation ID:** G5
- **Parent version(s):** G4
- **Child variants:** a **6-design full-G5 tournament** (the director's "多子代 + 锦标赛 + 留前一半") —
  editorial-elegant, commute-first, honesty-forward, advanced-showcase, minimal-robust, analytical-dense.
  Kept the top 3 (honesty-forward, commute-first, editorial-elegant); director picked **honesty-forward +
  all grafts**. Full record: `evolution/G5-map-commute-tournament.md`.
- **Constitutional context:** built on **North Star v1.4** (I3 minimized to a transparency floor, ratified
  2026-07-03) — online geocoding/routing/commercial tiles/new deps/metered cost all approved; the surviving
  privacy obligation is that every outbound location call is **logged to decision_log** (auditable, I6).
- **Mutation description:** §5 UX + domain-intelligence (NYC/commute) + new-source. An advanced map over the
  existing lat/lng with per-listing links; commute estimation (online Google routing primary, subway-graph
  local fallback). Touches M5 (map page + commute UI), M7 (commute_cache + anchor coords), M3 (a
  RoutingProvider adapter), M8 (map deps — approved this generation).
- **Mode:** Open overall, with a **Pick tournament of full-G5 DESIGN approaches** — map AND commute are
  COMPLEMENTS (both shipped); the competition was over the design, honoring v1.3 substitute-vs-complement.
- **Scores (§4):** Gate PASS for all 6 (I3 logging, I1 location-only payload, I2 honesty, graceful degrade,
  English). Totals: **honesty-forward 8.79 (winner)**, commute-first 8.36, editorial-elegant 8.29,
  advanced-showcase 8.29 (refuter found a new I3 log-on-success-only bug), minimal-robust 8.21,
  analytical-dense 7.79. The winner makes honesty the PRIMARY visual variable (marker SHAPE = trust state),
  cluster inherits the WORST contained state, and an on-map audit strip exposes decision_log.
- **Director's decisions:** honesty-forward + all 7 grafts; **Google Maps Platform** (two keys — browser
  tile + server routing/geocoding, user-provided); commute departure = **weekday 7:30am ET**; online default
  **ON** (with a visible toggle); **Street View peek IN, isochrone DEFERRED** (fossilized to the showcase sibling).
- **What shipped:**
  - *Offline-FIRST graceful degrade:* `nest/domain/subway_graph.py` (pure, tested) — walk+ride+walk over a
    trimmed NYC station set, transfer penalty, 'rough' floor; EVERY result labelled 'estimated'/'rough' with
    an I5 derivation string, never a bare number.
  - *M3 routing adapter `nest/sources/routing.py`:* Google + Null providers; ONE logged choke-point that
    logs AT SEND TIME (event_type='outbound_geo') so a call is recorded even if it then fails; I1 whitelist
    request builders (coords/address only — a Listing/settings object can't be passed in); the key is never
    in the log or a response; `available()` graceful-degrades without a key.
  - *services:* `commute_for_rows` (cache → online Google → subway fallback; every number source+freshness
    labelled) + `map_rows` (the SAME ranked_grouped fold-after-filter rows the list shows; per-row
    honesty_state; a fold takes its WORST member's state).
  - *M7:* `commute_cache` (anchor_key so a changed anchor invalidates stale rows, append-only) + settings
    (anchor coords, `map_online_enabled` default ON, departure); idempotent additive (auto-created in SCHEMA).
  - *M5 web:* `/map` + `/api/map-data` (same filter params as the list); anchor by geocode (logged) or
    pin-drop (zero network); an online toggle; a **Google Maps JS advanced map** (Advanced Markers,
    honesty-shaped pins, popups with the listing link + labelled commute, anchor pin, Street View peek,
    hover-sync) that ACTIVATES with the browser key; a **pure-client SVG pin-board fallback** (same honesty
    shapes + legend + hover-sync + click-to-drop-anchor) that works with NO key; an **on-map audit strip**
    reading the outbound_geo log (the signature honesty surface); a persistent "N not on map (no coordinates)"
    tray. Four marker SHAPES; blocked renders on top, never hidden; no-coords → tray not a fake pin; no route → "—".
- **Selection result:** survived — both tracks integrated on `main`.
- **Fossil status:** living = honesty-forward "Nest Atlas" (all grafts). Fossils (recorded, not built):
  advanced-showcase (full wow surface — its log-on-success bug + the map-session viewport-log fix were
  grafted NOW), analytical-dense (power-browsing board — revive at larger corpus), minimal-robust
  (ships-first floor — its two best ideas grafted). Isochrone/reachability overlay deferred to the showcase fossil.
- **Dependencies / cost:** Google Maps JS SDK (browser, via the user's referrer-restricted key) — activates
  on demand; NO Python map dep added (routing uses the stdlib `get_json`). Metered Google spend once keyed
  (transparency only; the director waived cost).
- **Tests:** 85 pass (subway-graph pure; routing I3-logging + I1-payload + key-never-logged +
  no-key/network-fail degrade; map honesty_state + no-fabricated-commute + fold-worst-state +
  pin-drop-zero-network). Real-data smoke: 319 listings → 187 pins + 131 honestly not-mapped, states
  {verified 178, unverified 9}, no fabricated commute, subway estimate labelled + explainable.
- **Human notes:** director ran a design tournament (keep top half); chose honesty-forward + all grafts,
  Google Maps, weekday 7:30am departure, online-default-ON, Street View in / isochrone deferred; ratified
  I3→v1.4 transparency floor beforehand; waived cost/dependency limits. **LIVE map/routing needs the
  director's two Google keys** (`NEST_GMAPS_BROWSER_KEY` referrer-restricted + `NEST_GMAPS_ROUTING_KEY`
  server-side).
- **Deviations (honest):** the inline toggleable map panel on the listings page + marker clustering are
  deferred (a dedicated `/map` page + plain markers ship); the subway dataset is a compact representative
  trim (NJ/PATH listings honestly fall to 'rough'/'not mapped', where online Google is the accurate path).
- **Next-generation recommendation:** a commute-based scoring preference (M1/M2 — "commute ≤ X min" reusing
  the new numbers); marker clustering + the inline map toggle; the fossilized isochrone/showcase surface once
  keyed; the standing G2/G3 backlog; and — per the brain-last strategy — the preference-learning brain (M2)
  as the eventual unifying generation, with the feedback-recording schema enriched EARLY.

### G6 — Navigation restructure · Alyssa→maker feedback channel

- **Generation ID:** G6
- **Parent version(s):** G5
- **Two tracks (complements, sequential spine §5 v1.4 — built Track A first, then B):**
  A) **Navigation restructure** (Pick — Variant B "two-tier nav" was already selected by the director in the
  guidance chat); B) **Alyssa→maker feedback channel** (Open, new feature; the input FORM stays deferred).
- **Child variants / tournament:** the director again asked for "多子代 + 锦标赛 + 留前一半", reconciled (as in
  G4/G5) as a **tournament of full-G6 DESIGN languages** (nav look/feel + the whole feedback surface), since the
  nav IA and the Track B architecture were already fixed. A **6→8-agent design tournament** (8 lenses:
  editorial, warm-nest, gallery, paper-pins, power-dense, calm-focus, bold-studio, blueprint) each produced a
  full design dossier, each independently **§4-scored + adversarially refuted**; head-judge kept the **top 4**
  (Bold Studio 8.5, Paper & Pins 8.5, Salon Hang 8.4, Editorial 8.2). Full record:
  `evolution/G6-nav-and-feedback.md` (spec) + the tournament transcript.
- **Mutation description:** §5 UX-first (A: 8 flat links → 4-group two-tier "Layer Bands" nav) + new-feature
  (B: a Suggestion channel — form-agnostic, in-app inbox + email-on-submit, one-way with a reserved reply seam).
  Touches M5 (nav shell + submit UI + maker inbox), M7 (new `suggestions` entity/table), M3-style outbound
  email adapter. NO scoring / preference / listing-schema change.
- **Mode:** A = Pick (resolved: Variant B); B = Open, with a Pick design-tournament over the combined surface.
- **Director's decisions (Pick):** winner **Bold Studio "Layer Bands" + all grafts**; visual register **warm
  base + confident accent colors** (loudness dialed down so honesty ink stays loudest); honesty basis
  **honesty-by-construction** (single delivery-agnostic confirmation; reply seam **schema-only**, no visible
  Reply button; delivery state shown only in the inbox); email transport **built but dormant** (inbox is the
  source of truth); `maker_email` seeded to the director's address.
- **Scores (§4) / gate:** Gate **PASS**. A: M5-only, every honesty marker preserved (the frozen honesty palette
  is untouched; the 4 NEW group swatches are disjoint, WCAG-checked on the #faf6f0 cream, never inherited by
  honesty tokens); reversible, small blast radius; English. B: honest confirmation copy (asserts only the
  always-true storage fact, never delivery — structurally immune to the "dormant vs failed" I2 fabrication the
  refuters flagged in two fossils); every outbound email logged to `decision_log` (I3 floor); only her
  suggestion + its context reaches the maker (I1); suggestions append-only, archive is a status not a delete
  (I6); the maker triages but never rewrites her words (I7); fully isolated from `feedback_events` / scoring /
  the preference model.
- **What shipped:**
  - *Track A — Variant B two-tier "Layer Bands":* `base.html` rebuilt into two constant-height bands — Tier 1 =
    the 4 groups (Places · Add · Develop · Preferences) + a persistent `✎ Tell the maker` action; Tier 2 = the
    active group's sub-pages, ALWAYS drawn (Preferences degrades to a same-height context strip → zero layout
    jump). Places tier-2 = a fused **List↔Map lens toggle** (carries the filter query-string across the swap +
    a live in-view count, the Map lens keeping its own "N on map · M not mapped" disclosure — the honest
    Command-Rail/Schematic graft) + a **Compare action** that arms only at ≥2 selected (reuses the existing
    `#cmp` form; hidden where there are no checkboxes). Add tier-2 = **Capture · Search · Import** (new GET
    `/capture` hub — bookmarklet + extension + Save-As + "add by hand", resolving the spec's open Capture-route
    call). Develop tier-2 = Duplicates · Fossils · Memory · **Inbox** (with a new-count badge). Nav context
    (`_active_group` / `_nav_context`) injected via `_ctx`. Fossil nav variants A & C stay fossils (grafts
    taken). Register grafted calmer (Editorial); footer copy corrected — no longer claims "fully local" (v1.4).
  - *Track B — the Suggestion channel:* new `Suggestion` model + `suggestions` table (idempotent
    `CREATE TABLE IF NOT EXISTS`; **form-agnostic** `kind` + `payload` bag so any future form slots in with no
    migration; `reply`/`replied_at` a reserved one-way→two-way seam) + repository CRUD; a dedicated
    `nest/suggestions.py` (imports neither `feedback` nor scoring) whose `submit_suggestion` **stores FIRST**,
    logs the submission (I6), then **best-effort** emails the maker via a `MakerMailer` (stdlib SMTP, **zero new
    dependency**, ships **dormant** — lights up when SMTP secrets are added); every attempt (sent / dormant /
    failed) logged to `decision_log`, never swallowed, never crashing submit. Routes: `GET /suggestions/new`
    (HTMX modal / no-JS full-page fallback), `POST /suggestions` (store→sent partial with a **verbatim echo** of
    her words — the Still-Water graft), `GET /develop/inbox` (editorial quote-cards; suggestion status badges in
    their OWN quiet palette, never the sacred `.badge.unverified`; honest live/dormant email indicator + maker
    address; NO visible Reply affordance), `POST /develop/inbox/{id}/status` (new→read→archived).
- **Selection result:** implemented on a working branch, **all 98 tests pass**, real-data smoke (319 listings)
  green — awaiting the director's explicit approval to merge to `main` (I7). *(fill on approval: survived)*
- **Fossil status:** living = Bold Studio "Layer Bands" + 5 grafts (Editorial calmer register, Still Water
  verbatim echo, Command Rail honest live count, Paper & Pins schema-only reply seam, Shelf & Feather distinct
  suggestion badges). Fossils (recorded, not built): nav Variants A & C; tournament runners-up Paper & Pins /
  Salon Hang / Editorial (kept top-4) + culled Still Water / Shelf & Feather / Command Rail / Schematic — the
  last two carried **valid high-severity honesty refutes** (fabricating a delivery cause / a fake "QUEUED" state)
  that directly shaped the winning honesty-by-construction copy.
- **Tests:** **98 pass** (13 new in `test_suggestions.py`: store+context+log, verbatim storage, form-agnostic
  seam round-trip, email dormant/sent/failed all logged + always stored, dormant-by-default adapter, reply-seam
  reserved + archive-not-delete, isolation from feedback/preferences + no-coupling source check, two-tier nav,
  honest one-way web flow, archive keeps the row). Smoke: nav regroups correctly on 319 listings, swatches cycle
  per group, Places lens count = 318 (post-fold), a submitted suggestion stores + logs + degrades (dormant).
- **Deviations (honest):** email ships **dormant** (director's choice — inbox is the source of truth; SMTP
  secrets light it up later); the manual **/intake** add-form is reached from the Capture hub rather than being a
  4th Add tab (spec named 3 channels); marker clustering + an inline listings-page map panel remain deferred
  (from G5); the feedback **form** stays a single free-text box by design (deferred).
- **Human notes:** director ran the design tournament (keep top half), picked Bold Studio + all grafts, warm
  register, honesty-by-construction, dormant email. **Live maker email needs SMTP secrets** (`NEST_SMTP_HOST` /
  `NEST_SMTP_USER` / `NEST_SMTP_PASS`, optional `NEST_SMTP_PORT` / `NEST_MAIL_FROM`); `maker_email` is seeded +
  editable in Preferences.
- **Next-generation recommendation:** decide the feedback **FORM** (rating / choice / long-form — the `kind` +
  `payload` seam is ready); consider a two-way reply upgrade (the schema seam exists); surface the in-app
  **evolution dashboard** under Develop (`docs/dashboard.html` + lineage); then the standing backlog — a
  commute-based scoring preference (M1/M2), marker clustering + the inline map toggle, DHCR enrichment — and,
  per the brain-last strategy, the preference-learning brain (M2) with the feedback schema enriched EARLY.

### G6.1 — Transit commute · Marker aesthetics · Cross-device capture & sync

- **Generation ID:** G6.1 (a point generation / patch gen on G6)
- **Parent version(s):** G6
- **Child variants:** none — a human-specified 3-track point generation (complements; all kept). Decisions
  locked with the director via two questionnaire rounds before any code (no tournament this round). Spec:
  `evolution/G6.1-transit-markers-capture-sync.md`.
- **Constitutional context:** North Star **v1.4, NO amendment** (assessed up front, spec §0): v1.4 already
  dropped data locality, so cross-device capture + a hub↔local flow are squarely inside the transparency floor.
  The one real concern is **security of the OPEN write endpoint, not privacy** — mitigated (below), not blocked.
- **Mutation description:** §5 domain-intelligence (T1: transit as a default, selectable commute mode) + UX/polish
  (T2: marker redesign) + new-source/topology (T3: cross-device capture → Railway hub + a local pull-sync).
  Touches M5 (map controls + markers + a Sync page), M7 (settings only — `commute_mode`, `map_id`,
  `capture_endpoint`, `sync_hub_url`, `last_sync_id`; no schema change), M3 (the capture endpoint + an /export feed).
- **Mode:** Open. Sequencing (§5 v1.4): T1 + T2 share `map.html` (done as an in-order pair); T3 a disjoint leaf.
- **Director's decisions:** T1 modes = transit (default) / driving / walking. T2 **size = fit**, **highlight =
  liked + best-fit**, price pills, honesty always loud, both Google + SVG paths, `map_id` wired to a setting
  (DEMO default), **clustering deferred**. T3 **one-way** (Railway hub, local pulls) + **manual "Sync now" +
  optional client-side poll**; capture clients **default the Railway hub, switchable to local**; open-endpoint
  guards = **shape-validate + light per-IP rate-limit** (no token now — a deferred one-liner).
- **Scores (§4) / gate:** Gate **PASS**. I2 honesty: every commute number stays labelled with source + mode +
  the departure assumption, and a fallback is NEVER dressed up as the requested mode (the offline estimate stays
  "estimated · subway"); an honest one-line status says exactly why commute fell back; markers keep red flags
  loud — blocked/unverified can never be the "best" pin and never shrink below a legible floor. I3 floor:
  capture + the outbound sync pull are logged to `decision_log`. I1: only listing data crosses the wire
  (`/export` exposes listing fields only). I6: sync never deletes; the export cursor is append-only. I8 English.
- **What shipped:**
  - *T1 (mostly wiring, per the spec's diagnosis — not a rebuild):* `commute_for_rows(…, mode=)` and
    `map_rows(…, mode=)` parameterized (was hard-coded transit; `commute_cache` was already mode-keyed, so no
    schema change); `_commute_label(…, mode)` labels the live Google number by mode while offline estimates stay
    honestly "subway"/"rough"; a transit-default mode selector on `map.html` → `POST /map/mode` persists
    `commute_mode`; `services.commute_status()` prints the honest reason for any fallback (no anchor / online off
    / no key). Transit remains the guaranteed default.
  - *T2 (marker redesign, both paths):* markers are now **StreetEasy-style price pills** ("$3.2k"); **size scales
    with fit** (a floor keeps blocked/unverified clearly legible — honesty never shrinks to invisibility);
    highlight = liked/saved outline + a best-fit glow (best-fit is chosen only among verified/none pins); honesty
    encoding preserved + prettier (verified solid / unverified dashed / blocked red-ring "!" / folded "▤N"), and
    rendered on top so a red flag is never buried; the Google map now uses a real `mapId` setting (DEMO
    placeholder until the director sets a styled one), `gestureHandling:'greedy'` + `fitBounds`; the no-key SVG
    board mirrors the same pill encoding so it stays dignified.
  - *T3 (cross-device capture + hub sync):* the bookmarklet + the browser extension now post to a **configurable
    endpoint that defaults to the Railway hub** (extension: an Options page + `chrome.storage`, `storage`
    permission + the Railway `host_permissions`; bookmarklet: built from a `capture_endpoint` setting, switchable
    to local on the Capture hub). A server **`GET /export?since=<id>&limit=N`** feed (cursor = the monotonic
    listing id). A local **"Sync now"** page under Develop (`/develop/sync`) + `services.pull_sync` that pulls new
    captures from the hub and upserts them **idempotently** (skip-by-url so nothing is clobbered or duplicated;
    re-pulls advance past the cursor), advances `last_sync_id`, and logs the sync (failures logged too, never
    swallowed); an optional "auto-sync every 3 min while this page is open" poll. The **OPEN** `/capture` endpoint
    is honored with two zero-login guards: a **shape check** (reject anything without a streeteasy.com url + page
    html) and a **generous per-IP rate limit**; a shared-secret token stays the deferred one-line upgrade.
- **Selection result:** implemented on a working branch, **109 tests pass**, real-data smoke green — awaiting the
  director's explicit approval to merge to `main` (I7). *(fill on approval: survived)*
- **Fossil status:** living = all three tracks. Deferred (recorded, not built): marker **clustering** (needs an
  extra library; the pills + fit-size + highlights already deliver the "less plain" ask); a **two-way** sync
  (local-only rows pushed up); an **`updated_at`-based** enrichment-update sync (v1 syncs new captures only); a
  `/capture` **auth token** (kept a drop-in if abuse appears).
- **Dependencies / cost:** none new (routing already Google; sync uses the stdlib `_http.get_json`). Metered
  Google spend only once keyed. The extension gains `storage` permission + a Railway `host_permissions` entry.
- **Tests:** **109 pass** (11 new in `test_g61.py`: mode-label honesty + fallback-not-mislabeled, honest fallback
  status, mode persist + `map_rows` threading + guarded default, per-mode cache no-bleed, exactly-one-best +
  never-blocked/unverified, both-path pill markers, capture shape-reject + accept, rate-limit trips at cap,
  `/export` cursor correctness, idempotent + logged pull-sync, sync-failure-logged-not-swallowed). Real-data
  smoke (319 listings): 187 pill pins, 1 best-fit, honest offline-estimate status, `/export` cursor works.
- **Human notes:** director thought commute used driving — the pipeline already defaulted transit; the real cause
  is the offline subway fallback (or an unset anchor), now diagnosed + labelled honestly. Director chose one-way
  hub sync, manual-plus-poll, Railway-default capture, shape+rate-limit guards, and (T2) size=fit / highlight
  liked+best-fit. **LIVE cross-device needs a deploy:** the director sets the extension endpoint to the Railway
  URL, deploys (`railway up`), and runs the new-device smoke (capture on a device → live Railway → local "Sync
  now" → appears locally; commute reads "Google · transit" once the routing key is active on Railway).
- **Next-generation recommendation:** `updated_at` for enrichment-update sync + an optional two-way push; a
  `/capture` token if abuse appears; a real styled `map_id` + marker clustering; and the standing G6 backlog
  (the feedback FORM, the evolution dashboard under Develop) → the preference-learning brain (M2).

### G7 — Views & visual polish

- **Generation ID:** G7
- **Parent version(s):** G6 / G6.1
- **Child variants:** a **10-design full-experience tournament** (the director's "多子代 + 锦标赛 + 淘汰", no
  token/runtime limit) — editorial, warm-nest, gallery, swiss-grid, zine-collage, calm-zen, tactile-paper,
  bold-studio, soft-modern, ios-native. Each produced a full G7 design dossier, each **§4-scored + adversarially
  refuted**; head judge kept the **top 5** (Calm Zen 8.6, Tactile Paper 8.5, Warm Nest 8.3, Swiss Grid 8.5→8.2,
  Folio 8.2) and picked **Calm Zen "One Breath" + 7 grafts**. The adversarial pass earned its keep — it caught
  three real latent defects that shaped the build (below).
- **Constitutional context:** North Star **v1.4, NO amendment** — pure presentation (M5) + the feedback form's
  flexible payload (M7, no migration). **Explicitly NO AI/LLM/embedding/brain work** (brain stays brain-last;
  feedback tags are hand-picked, compare highlight is plain rule comparison).
- **Mutation description:** §5 UX-first across 5 complement tracks — numbered pagination; filter UI restyle +
  the empty-input 422 fix; a cross-browser/mobile-Safari responsive pass; the feedback MIXED form (G6's deferred
  form resolved) + a creative "you asked → done" loop; and a full compare enhancement.
- **Mode:** Open, with a Pick design-language tournament (complements → all ship; the tournament competed over
  the whole visual/UX design, per the G4/G5/G6 precedent).
- **Director's decisions:** winner **Calm Zen + all grafts**; register **"saturation reserved for truth"**;
  pagination **numbered** ("page X of Y"), **18/page**, mobile = **compact ‹X/Y› + a numbered jump field**;
  feedback = a **mixed form** with the **"you asked → done" shipped loop INCLUDED** (a status, not two-way text);
  compare gets the **full** enhancement with commute **live-routing allowed** (not cache-only); mobile filter
  pattern left to the tournament → the winner's **bottom-sheet**; shipped-ack stored as **payload timestamps**.
- **The three latent defects the refuters caught (and the build fixed):** (1) the `recent`/price/beds re-sort
  used `reverse=True`, so naive blocked-last prefixing would slide blocked rows onto page 1 → fixed with a
  **two-stage stable sort** (chosen sort, then a stable blocked-last pass) so blocked stay last GLOBALLY under
  every sort; (2) `compare.html` rendered an unknown `is_rent_stabilized` as **"no"** (a pre-existing I2 breach)
  → every unknown now renders the **"unknown" token**, never a silent no; (3) the empty-body guard would reject
  a **rating-only** send (breaking the director's "she can send just a rating") → the guard now accepts if ANY
  signal (rating / tags / body) is present.
- **What shipped:**
  - *T1 pagination:* `home` orders the WHOLE folded set then slices (`PER_PAGE=18`); a new `_pager.html` — "page
    X of Y · N places" (honest folded total, tabular numerals), 48px prev/next, a windowed numbered strip on
    desktop, and a compact "X / Y" + numbered jump field on mobile; every page link re-emits all active
    filters/sort/status. `_page_window` builds the ellipsised strip.
  - *T2 filter + 422 fix:* `home` / `map_page` / `api_map_data` numeric params are now `str` coerced through the
    existing `_num()` (a blank field → None, never a 422; tri-state semantics untouched). Restyled filter panel
    (uppercase labels, 16px inputs, pebble facet rows), removable **active-filter chips** with a single-value
    hood drop + "Clear all" (`_active_chips`), all reversible (I5).
  - *T3 mobile/Safari:* `viewport-fit=cover`; `env(safe-area-inset-*)` on the sticky two-tier nav; `-webkit-sticky`
    fallbacks; 16px inputs (no iOS zoom); ≥44px tap targets; the two wide surfaces (compare table, map) scroll in
    their own containers so the PAGE never scrolls sideways; the tier-2 nav scrolls-x internally; the filter panel
    becomes a **pure-CSS `:target` bottom-sheet** (no JS, no second `<dialog>` → sidesteps the focus-trap conflict
    the tournament flagged) opened by a "Filters" button.
  - *T4 feedback (mixed):* `_suggestion_form.html` → three optional tiers (five mood/rating faces + category tag
    pebbles [bug/idea/listing-data/design/other] + an optional long-form), stored via the untouched
    `submit_suggestion(kind="mixed", payload={rating,tags})` — **no migration**; guard relaxed (any signal);
    `_suggestion_sent.html` **echoes verbatim** what was stored; delivery copy asserts only "Saved to the inbox",
    never email (dormant honesty). The **"you asked → done" loop**: the maker writes `payload.shipped_at` (a
    payload timestamp, composes with new/read/archived, no migration, never a delete); a quiet dismissible ribbon
    ("you suggested this — it's live now") shows on `/` for shipped-but-unacked, and Alyssa's "got it" writes
    `payload.ack_seen` (a write, never a delete — I6). Inbox upgrade: rating/tags/context at a glance, filter by
    tag, Mark shipped / read / archive. Still fully isolated from `feedback_events` / scoring / preferences.
  - *T5 compare (full):* server-side best-in-row computed over KNOWN cells ONLY, and only when there is a real
    distinction (≥2 known + not all equal — `_cmp_win` / `_cmp_cat_win`); the winning cell gets a soft sage tint
    PLUS a **▲ + spelled reason** ("lowest rent", "shortest commute" — colour is never the sole signal, I5); every
    unknown (including the tri-state rows) renders the shared **"unknown" token**; richer rows carry the labelled
    **commute** (via `commute_for_rows` — cache → online Google [logged, I3] → subway, per the director's
    live-routing choice), the honesty state, fold info, and red-flag count; the SAME data renders a desktop table
    (dimension rows × listing columns, scrolls in `.compare-wrap`) AND, on phone, one card per listing; remove-a-
    column and clear are plain GET links.
- **Selection result:** implemented on a working branch, **122 tests pass**, real-data smoke green — awaiting the
  director's explicit approval to merge to `main` (I7). *(fill on approval: survived)*
- **Fossil status:** living = Calm Zen "One Breath" + 7 grafts (Warm Nest pebble atom · Swiss ▲+reason+tabular-
  nums · Soft Modern payload timestamps · Tactile relaxed-guard + card flip · The Hang commute-wiring [the
  director upgraded it from cache-only to live-routing] · Bold/Folio composite blocked-last · Cupertino/Bold
  unknown-token on tri-state rows). Fossils (recorded): the 5 culled designs (The Hang, Zine Collage, Cupertino
  Cream, Soft Modern, Bold Studio) — Zine + Bold + Cupertino carried honesty refutes (torn-paper mask eroding
  tokens / unknown-as-no) that directly informed the winner. Deferred: infinite-scroll (rejected for Safari); a
  two-way reply UI (the seam stays schema-only); a removable auto-context chip (shown, not yet removable).
- **Tests:** **122 pass** (13 new in `test_g7.py`: all-blank filter → 200 not 422, map/api blank filters, filled
  filter still works, pagination math + filter-carry, blocked-last GLOBAL, recent-sort blocked-last, mixed-form
  kind+payload no-migration, rating-only-accepted / empty-rejected, shipped loop honest + append-only, isolation
  from feedback_events, `_cmp_win`/`_cmp_cat_win` distinction logic, compare best-in-row + unknown token, single-
  listing no-winner). Real-data smoke (319 listings): 318 places over 18 pages, 422 fixed, chips + mixed form +
  compare render.
- **Deviations (honest):** the responsive/Safari track is mostly-visual — verified by construction + desktop
  render tests, but the **director eyeballs the final pass on mobile Safari / Chrome / Firefox** (the pages to
  check: listings + filter sheet + pager, the two-tier nav, map, /compare, the feedback modal). The mobile filter
  is a pure-CSS `:target` bottom-sheet (not a `<dialog>`); the auto-context chip is visible but not yet removable;
  `/compare` may now fire a logged Google routing call (the director's live-routing choice over cache-only).
- **Human notes:** director asked for a 10-child tournament (keep top half), picked Calm Zen + all grafts, warm
  register, numbered 18/page pagination with a compact mobile pager, the mixed feedback form + the shipped loop,
  a full compare with live commute; no AI/brain of any kind (explicit). **LIVE commute in compare/map still needs
  the Google routing key on Railway; the mixed-form email stays dormant until SMTP is set.**
- **Next-generation recommendation:** per the brain-last strategy, the **preference-learning brain (M2)** is now
  the biggest gap — the body (data, presenting, map, commute, feedback) is polished. Also: HTMX instant-filter;
  a removable auto-context chip; the evolution dashboard under Develop; two-way feedback reply; DHCR enrichment.

### G8 — LLM-assisted feature enrichment + new explainable scoring engine (brain, phase 1)

- **Generation ID:** G8 (the first step of the 3–5 generation "brain" arc)
- **Parent version(s):** G7 (144b7ae)
- **History note:** a first G8 build (winner grounded_vibe_v1) was rolled back by the director because no OpenAI
  key was configured, and preserved on branch `g8-dormant` (b159b9a). This entry is the **fresh re-run** with the
  key configured — run independently of that branch (a different winner emerged).
- **Child variants:** a **10-design engine tournament** (substitutes — competing explainable LLM-augmented
  scoring philosophies): feature_fusion, control_aware, explanation_enriched, evidence_weighted, preference_prior,
  lean_minimal, aspect_card, dual_channel, tradeoff_aware, grounded_alignment. Each self-scored + adversarially
  refuted; head judge kept the **top 5** (lean_minimal 83, evidence_weighted 80, explanation_enriched 71,
  dual_channel 69, aspect_card 68); director picked **lean_minimal_v1 + 4 grafts**. The refuters were decisive:
  they killed every design that scaled points by an ungrounded LLM confidence (aspect_card / control_aware /
  feature_fusion — an I5/I2 breach) or carried a variable-denominator inversion (a grounded cue LOWERING a listing
  below a silent peer), and caught that grounded_alignment's directional thesis literally inverts against the real
  baseline (whose `possible += weight` fires unconditionally). The robust minimal design won on the humility test.
- **Constitutional context:** North Star **v1.4, NO amendment**. The one principle: **the LLM extracts grounded
  features + drafts prose; a transparent function decides the total** (I5 binding — the LLM never emits the score).
  LLMs approved for G8+ (reverses G7's no-LLM lock); M2 preference *learning* stays deferred to G9+.
- **Mode:** Pick (the M1 scoring tournament — §10). Director's decisions: winner **lean_minimal_v1 + all grafts**;
  model **gpt-5-mini** (extraction is a small structured task); a grounded NEGATIVE ("dark / needs work")
  **counts** (ranks a confessed-negative listing below a silent one, with the quote surfaced so she can override,
  I7); ships **DORMANT / non-default** — flip only if the eval shows lift (the humility test).
- **⚠ THE HONEST DATA FINDING (the real result of this generation):** with the key configured and a real full
  backfill run (gpt-5-mini, 319 listings, logged), **302/319 listings have NO description text** — the captures
  stored structured fields + a photo, not the listing prose — so the whole DB yielded only **3 grounded features**
  (distribution: 316 listings × 0, 2 × 1, 1 × 2). And the feedback record is **1 liked, 0 rejected** → the eval has
  **0 comparison pairs** and cannot measure anything. So on the current data the brain is architecturally correct
  but has **almost no fuel**: it degrades to the baseline on ~99% of listings and is unmeasurable. This is a DATA
  bottleneck, not a design flaw — the spec's premise (the LLM reads listing text) does not hold when the captures
  never stored descriptions. **The real next step is DATA: capture listing descriptions + record reactions.**
- **Scores (§4) / gate:** Gate **PASS**. I5: the LLM adapter has NO scoring method; the value is a BOOLEAN bucket
  and confidence is a GATE ONLY (never multiplied into a point — unit-tested: 0.6-conf total == 0.99-conf total);
  the total is `100*earned/possible` from the actual breakdown sums; every point traces to a `DimensionScore`. I2:
  a soft feature scores only if grounded (source_quote re-verified as a substring of the text at score time, fail
  closed to abstain); silence ABSTAINS (never penalized/diluted); NYC gates unchanged. I1: only listing text to
  OpenAI. I3: every call logged (`outbound_llm`, key never echoed). I6: feature cache + scores additive; baseline a
  living fossil. I7: provenance shown, she can override; the default-engine flip is her reversible Pick. I8 English.
- **What shipped:**
  - *LLM adapter* (`nest/sources/llm.py`): mirrors the routing choke-point — ONE send-time logged `outbound_llm`
    entry (logs even on failure; key + full text never in the payload), an I1 whitelist (only text + a JSON schema),
    strict structured outputs, graceful degrade (`available()` False without a key). It cannot emit a score.
  - *Grounded enrichment* (`nest/enrichment/llm_features.py` + `services.enrich_listing_llm` / `backfill_llm`):
    a fixed soft-axis vocab (natural_light / quiet / renovated / outdoor_space / pet_friendly / dishwasher /
    in_unit_laundry), each `{value 0..1, confidence, source_quote}`; the **grounding gate** drops any feature whose
    quote is not in the text. Cached by a text hash (a namespaced `llm_<name>` + an inspectable `llm_features`
    provenance bundle), so extraction runs once per listing and `rescore_all` makes ZERO LLM calls.
  - *The engine* (`nest/scoring/lean_minimal_scorer.py`, `lean_minimal_v1`, composes `WeightedRuleScorer`): the
    baseline byte-for-byte + a soft channel over the 3 highest-signal axes; each axis is decisive-positive
    (value≥0.6 → earns w) / grounded-negative (value≤0.4 → possible+=w, earns 0) / abstain (absent / conf<0.6 /
    dead-band / stale quote → 0 possible). Confidence is a binary GATE, never scaled. `total` from the actual
    breakdown sums; soft-empty → reuse `base.total` (byte-identical degrade). Faithful by construction (templated
    detail + a `_faithfulness_violations` polarity + score-time quote re-verify). Grafts folded: explanation_enriched
    (faithfulness validator + re-check), evidence_weighted ("confidence shown, never spent" + `soft_provenance`),
    aspect_card (always-rendered comparable card — every axis a row, abstainers as info rows), dual_channel (a
    fact-vs-inference metrics ledger — the metric only, not the broken fusion).
  - *Eval harness* (`nest/scoring/evaluation.py` + `/develop/eval` under a new Develop **Eval** tab): replays every
    engine over her liked/saved-vs-rejected fossils, reporting concordance in **two strata** — (a) contentful pairs
    (a listing's text carries a decisive cue → where an LLM engine can beat the blind baseline) and (b) silent pairs
    (must be EXACT parity — a regression check on the byte-identical degrade) — plus an honest verdict
    (lift / ties / below baseline / **insufficient data**). A backfill button + the `outbound_llm` audit strip.
    `POST /develop/engine` is the director's reversible Pick (flips the `engine` setting). The page shows the
    data-gap note honestly.
- **Selection result:** implemented on a working branch, **138 tests pass**, real-data smoke green — awaiting the
  director's explicit approval to merge to `main` (I7). Ships DORMANT: default engine stays `weighted_rule_v0`; the
  eval honestly reports "insufficient data" on the current DB (1 like / 0 rejects, 3 features). *(fill on approval:
  survived — lean_minimal_v1 registered, available but non-default until the data + eval earn it.)*
- **Fossil status:** living = lean_minimal_v1 + 4 grafts + the `weighted_rule_v0` baseline. Fossils (recorded,
  revivable): the 6 culled designs (control_aware / feature_fusion / grounded_alignment / preference_prior /
  tradeoff_aware + the runners-up not merged) with their scores + rejection reasons; and the earlier
  grounded_vibe_v1 build on branch `g8-dormant`.
- **Dependencies / cost:** OpenAI SDK (`openai>=1.40`) added (M8). Model **gpt-5-mini**. The full backfill cost was
  small (319 short calls, gpt-5-mini). The key lives ONLY in the gitignored local DB (`secret_openai_api_key`) /
  env `NEST_OPENAI_API_KEY` — never committed; for Railway, set it as a service variable.
- **Tests:** **138 pass** (16 new in `test_g8.py`: adapter dormant + no-scoring-method + logged choke-point +
  no-key-leak + logs-on-failure; grounding gate; cache + rescore-zero-LLM + text-change re-extract; backfill dormant;
  engine registered + degrades byte-identical + directional (dark<silent<bright) + confidence-gate-only + abstain on
  dead-band + always-rendered card + faithful + score-time quote re-verify fail-closed + deal-breaker blocks +
  scoring zero-LLM; eval honest-when-sparse + silent-pairs-exact-parity). Real-data smoke: byte-identical degrade on
  the live DB; eval "insufficient data" with silent parity True.
- **Human notes:** first G8 (grounded_vibe) rolled back for want of a key → key now configured (local DB), fresh
  re-run picked lean_minimal_v1 + grafts, gpt-5-mini, grounded-negative counts, ships dormant. **The honest verdict:
  the brain can't yet add measurable value because the captured listings have no description text and there is
  almost no feedback — a DATA problem, surfaced plainly. Ship the correct foundation now; the real unlock is the
  data.**
- **Next-generation recommendation:** **the DATA, not more brain** — (1) capture the listing DESCRIPTION prose (the
  parser stores structured fields + photo but drops the blurb) + re-enrich, and (2) gather reactions (like/reject a
  set) so the eval has signal. THEN G9 preference elicitation (learn by asking) + value-calibration become
  meaningful, over this foundation. The eval harness is the gate throughout (keep only learning that provably helps).

---

### G9 — Data foundation: unit-centric schema + grounded RSC/ld+json detail extraction + raw snapshot archive

- **Generation ID:** G9
- **Parent version(s):** G8 → committed lineage `…→G6→G6.1→G7→G8→G9`.
- **Child variants:** 5 competing detail-page parser designs in a Pick tournament (§2.1) — *RSC-Prime
  (structured-object-first)* · *Entity-Spine (ld+json-entity-first)* · *Tribunal (cross-validating / conflict-
  flagging)* · *Defensive Recursive Hunter (hardened control)* · **Block-Specialist (RSC master-object + 6 dedicated
  block extractors)**. The schema migration + snapshot persistence are single-path spine steps (complements).
- **Mutation description (§5 new-source / data-schema intelligence):** the G8 brain was *starved* — a live scan
  showed decisive NYC fields on **3 / 482** listings, descriptions on **18**, and a live `is_no_fee=False` crack on
  **464** rows (False read from mere search-card tag-absence). G9 fixes the supply side:
  - *Hybrid schema (M7,* `nest/db.py` *+* `nest/normalize.py`*).* The flat `listings` table is KEPT and evolved
    additively (`unit_id` / `first_seen_at` / `last_seen_at`); six entity/versioning tables added around it
    (`buildings`, `units`, `listing_snapshots`, `listing_media`, `property_history`, `transit_proximity`). One
    canonical address formatter + URL building-slug + a volatile-stripped `content_hash` live in ONE place
    (`normalize.py`) — the sub-charter's two named failure points (address collisions, hash instability) owned once.
  - *Migration (offline, one-time,* `data_foundation.run_migration`*).* Backed up the live DB, then linked **481 /
    482** rows to **465 units in 409 buildings** (the 1 gap = a homepage stub with no address — honest, unlinked);
    seeded first/last-seen; and applied the **is_no_fee honesty fix — 463 False→NULL**, logged to `decision_log`.
    Additive + idempotent (re-run is a no-op) + reversible (the pre-run backup).
  - *Grounded detail parser (M3,* `nest/sources/se_detail.py`*, the tournament winner + grafts).* RSC flight chunks
    are primary for financials/counts/history; the ld+json `@graph` is primary for address/geo/amenities/transit/
    description; conflicts are FLAGGED, never silently resolved. Corrects the sub-charter's *assumed* flat keys
    (`grossRent`/`brokerFee`/`noFee` do NOT exist) with the VERIFIED shape: `pricing.{price,securityDeposit,
    netEffectiveRent,monthsFree,moveInFees[]}` + `propertyHistory[].rentalEventsOfInterest[]` + `media.photos[].key`
    + ld+json `SubwayStation`/`ApartmentComplex.geo` + `about.description`. Recovers the high-value blocks the old
    parser DROPPED (property-history, transit, media). **The binding honesty call:** `is_no_fee` is left **NULL** on
    a broker-less move-in schedule (absence is not proof, the crack we just fixed) — only a real broker-fee line sets
    False; the captured description prose ("No brokers fee") is the grounded signal the G8 brain reads instead.
  - *Snapshot persistence (M3/M7,* `data_foundation.write_snapshot` *+* `ingest_detail`*, wired into
    `services.ingest_capture`).* Every DETAIL capture now writes an immutable `listing_snapshots` row (the extracted
    RSC+ld+json payload as `raw_json` — the director's choice: compact, LLM-consumable, re-parseable), dedup by
    `content_hash` over a normalized projection (price/description change → new snapshot; identical → bump
    `last_seen_at`), fail-soft to `parse_status='raw_only'`. Closes the main-path raw-discard gap. The capture
    URL-gate now overrides an unreliable `kind` (the tournament verified true detail pages arrive tagged
    `kind='search'`).
  - *Coverage report (§4,* `/develop/coverage` *under a new Develop **Data** tab).* Store-wide coverage + the hybrid
    entity/snapshot/history/transit/media counts + the migration/backfill log + an idempotent "Backfill from archive"
    action — "did it help" is a measured number, not a claim. Deferred leaves (§9): image download, NYC Open-Data
    enrichment, discovery breadth, capture-UX. **No M1/M2 change** — G9 feeds the brain, it does not re-tune it.
- **Mode:** Open complement spine + one embedded **Pick tournament** (the parser). North Star v1.4 + the data
  sub-charter; no amendment (I2 grounding + I6 preservation + I3 logging honored by design).
- **Scores (§4, quality-weighted):** Gate **PASS** — I2 no fabricated fields (0 fabrications across the 68-page
  corpus — every promoted description/deposit re-verified present in the payload); I6 all 482 rows + ids preserved,
  snapshots additive; I3 migration/backfill logged; I8 English. Parser fidelity on the corpus: rent / beds / baths /
  **description** / amenities / listing_id **100%**, security_deposit **89%**, year_built **94%**, sqft 14% (honestly
  frequently-missing), 0 raw_only. **Humility test applied** — quality rose, not just row count: real backfill lifted
  **descriptions 18→65 (+47 brain fuel)**, **security_deposit 3→44 (+41)**, and recovered **158 property-history +
  199 transit + 708 media rows** across **48 snapshots** (the 68 detail captures cover ~48 unique units). `is_no_fee`
  known deliberately **held at 3** — the honest choice (no false coverage from absence).
- **Selection result:** *(pending the director's Pick — I7).* Tournament ranking: **Block-Specialist 89** (winner) ·
  RSC-Prime 87 · Tribunal 80 · Entity-Spine 79 · Defensive Hunter 74. Grafts folded into the winner: RSC `geoCenter`
  geo-fallback + typed price-timeline reads (RSC-Prime); machine-readable `_conflict` records that retain both values
  (Tribunal); the URL-detection gate over `kind` + `@type`-indexed ld+json spine (Entity-Spine); ancestor/range
  fallback gates + description decoy-rejection (Defensive Hunter). Migration ran on live (backup taken, before/after
  shown); the backfill + any live-parser adoption await the Pick. **One open honesty decision surfaced for the
  director:** whether `is_no_fee` should stay NULL on a broker-less schedule (current default) or be inferred True.
- **Fossil status:** living = the winning parser + grafts + the hybrid schema. Fossils (recorded, revivable): the 4
  culled parser designs (Entity-Spine / Defensive Hunter / and the un-merged parts of Tribunal / RSC-Prime) with
  their 68-corpus eval scores + rejection reasons — a design weak on today's page shape may win after the next
  StreetEasy redesign.
- **Dependencies / cost:** none new (stdlib + existing bs4). **$0** — offline re-parse of the on-disk archive; no
  StreetEasy re-visit, no new API.
- **Tests:** **150 pass** (12 new in `test_g9.py`: address-collision normalization + URL-first slug + volatile-
  stripped content_hash; migration links-units-preserves-rows-and-idempotent + is_no_fee-fix-resets-only-the-crack;
  parser grounded-and-recovers-blocks + malformed-never-crashes + conflict-flagged; snapshot dedup-versioning-and-
  last-seen + ingest-detail-fills-nulls-seeds-blocks-snapshots + backfill-never-clobbers-existing-notes; detail-
  capture-URL-gate-overrides-kind). Existing suite unaffected by the additive schema.
- **Human notes:** *(director: data is the bottleneck; quality over ease; spawn children to compare; foundation
  spine, images/enrichment later; four build decisions — raw_json=extracted payload, plumbing+real backfill, keep
  the lab store as staging, backup+run-migration-on-live.)* The honest headline: the fuel the brain needs **already
  existed on disk** — 68 detail pages the human had captured, carrying descriptions + fees + history + transit that
  the old `__NEXT_DATA__`-only parser silently dropped. G9 parses it in, grounded and auditable.
- **Next-generation recommendation:** the deferred leaves (image download, NYC Open-Data enrichment, capture-UX) →
  then **G10 preference elicitation** (learn her tastes by asking) + richer feedback capture, now sitting on real
  listing data. The G8 eval harness stays the gate throughout.

---

### G10 — Vision engine: read / understand / evaluate listing photos (module + Vision Lab)

- **Generation ID:** G10
- **Parent version(s):** G9 (+ the working-tree G9.1 local-media pipeline: ~2221 photos downloaded to `data/media/`,
  1721 `listing_media` rows with `local_path`) → lineage `…→G8→G9→(G9.1)→G10`.
- **Child variants:** 8 competing GPT-5-vision engine designs in a Pick tournament (§2) — single-pass / two-stage /
  schema-first / evidence-cited / whole-listing / prefilter-hybrid / self-critique / calibration-forward. The AI
  narrowed to **3 finalists the director tests hands-on** (the G10 correction — AI does NOT auto-pick one).
- **Mutation description (§5 domain / data-intelligence):** a self-contained `nest/vision/` module that turns the
  local photo archive into GROUNDED per-image caption + structured features (each `{value, basis: observed|inferred,
  confidence, cue}`) + a labelled subjective appeal, rolled up to a listing visual profile with honest coverage gaps.
  - *Provider (`nest/vision/provider.py`):* OpenAI GPT-5 vision, ONE logged `outbound_vision` choke-point (logs at
    send time; key + image bytes never echoed), gpt-5 default / gpt-5-mini switchable, graceful degrade, a text-only
    caption path (the image-blind graft). *Store:* a new `media_vision` table (cached by image content-hash — each
    image analyzed once per engine+model) + a `listings.attributes.vision_profile.<engine>` rollup (namespaced).
  - *The 3 finalists* (`nest/vision/finalists.py`), the head-judge's 3 orthogonal grounding philosophies — because
    (verified in code) pixels have NO exogenous ground truth like G8's broker prose, so a gate must do something
    genuinely different: **`vision_refuter_v1`** (propose → independent pixel RE-LOOK that can only demote → default
    REFUTE), **`vision_ledger_v1`** (judgment-free evidence registry → cite-only extraction with no field to invent
    an object), **`vision_atlas_v1`** (whole-listing council: native cross-photo dedupe / conflict / coverage +
    single-photo vision re-checks). All share the universal grafts: inherently-inferential axes (condition /
    natural_light / view_quality / layout) FORCED to `basis='inferred'`; confidence capped at 0.7 on inferred +
    fine material/appliance observed; the image-blind caption (prose rendered from surviving features, image
    withheld); a labelled non-ranking appeal. The honest single-pass `vision_baseline_v1` stays as the control.
  - *Vision Lab (`/develop/vision`, Develop **Vision** tab):* an engine workbench (NOT a product surface) — a
    photo × engine matrix with observed (green) / inferred (amber) / red-flag (red) chips + cues on hover, an
    engine + model selector, on-demand cached analysis, and the corpus report. GET makes zero vision calls.
- **Mode:** Pick tournament (8 → **3 finalists → the DIRECTOR tests hands-on → the director picks**). North Star v1.4
  + data sub-charter §5 (images = personal-use archive, never redistributed); no amendment (I2/I5/I1/I3 by design).
- **Scores (§5, quality-weighted):** Gate **PASS** — I2 observed-vs-inferred split + unseen→NULL + red flags surfaced
  + provenance to the source photo; I5 appeal explainable + **not wired to ranking** (asserting test); I3 every vision
  call logged (`outbound_vision`); I8 English. Fitness (grounded accuracy > coverage + calibration > cost): measured
  in the Vision Lab corpus report over the hand-labeled (14 photos, a human inspected them) + sampled = 60 photos,
  gpt-5-mini. All three: **grounded accuracy 100%** on the labeled subset + **calibration 100%** (the forced-inferred
  axes hold). **`vision_refuter_v1`** — room acc **100%**, fabrication **3.9%**, 13.2 features/photo (the skeptic
  trims). **`vision_ledger_v1`** — room acc 91%, fabrication **2.98%** (lowest) + **17.3 features/photo** (most
  coverage). **`vision_atlas_v1`** — room acc 91%, fabrication 4.7% (highest), 12.5 features/photo, best listing-level
  reasoning. **Humility test:** the report + the director's hands-on read decide; the AI does not declare a winner.
- **Selection result:** *(pending the director's hands-on test + Pick — I7).* 3 finalists shipped behind the module
  interface, switchable in the Vision Lab. Graft menu (fold in after the pick): free CPU prefilter (pHash dedupe +
  blur + floorplan detect), verbal confidence ladder + rewarded abstention, strict structural separation, caption-
  first ordering, monotonic-demote discipline. **The boundary held:** vision changes NO score or ranking this gen.
- **Fossil status:** living = the 3 finalists + baseline + the module + Vision Lab. Fossils (recorded, revivable):
  the 5 culled designs with corpus reasons — notably the single-pass Caption-as-Anchor (its caption-vs-features gate
  is circular: same call, so it verifies self-consistency not the image) and the schema-first cue-or-drop validator
  (anti-correlated with truth — rewards articulate hallucinations).
- **Dependencies / cost:** OpenAI GPT-5 vision (approved; key in the gitignored local DB, never committed). Offline
  over the local archive — no scraping / no StreetEasy contact. Cost is real per image (2-3 calls for the multi-pass
  finalists) but bounded by the content-hash cache (each image once) and waived by the director.
- **Tests:** **160 pass** (10 new `test_g10.py`: provider dormant-without-key + logged choke-point + no-key-leak +
  API-error-caught-no-crash; normalize drops-malformed + humble-default; apply_corrections forces-inferred + caps;
  cache analyze-once + rescan-zero-calls; aggregation honest-coverage-gaps; engines registered incl per_listing;
  **the HARD BOUNDARY — vision data never changes a score + no scorer references vision_/appeal**). Full suite
  unaffected by the additive module + `media_vision` table.
- **Human notes:** *(director: engine-first not the full frontend; modular; GPT-5 vision; caption + structured
  features + appeal; a separate Vision Lab; I narrow to 3, the director tests + picks. Build decisions: both models
  selectable, self-labeled subset + adversarial check, ~80-photo corpus, on-demand live+cached Lab.)* The fuel was
  already on disk — the photos were captured (G9.1); G10 makes them legible, grounded, and auditable.
- **Next-generation recommendation:** after the director's pick, graft the runners-up + integrate the visual profile
  into product surfaces (detail-gallery insights, list/map badges) as a G10.x leaf → then **G11 preference
  elicitation** on real text + vision data → the recommendation surface + the brain that finally consumes it all,
  gated by the eval harness throughout.

---

### G11 — Welcome screen + honest fit-score calibration

- **Generation ID:** G11 (small — the vision line is G10.x; these two changes are a new topic, and the
  fit recalibration changes the default engine's output for every listing, so it earns its own lineage entry, I6).
- **Parent version(s):** G10.1 (`1196042`) → lineage `…→G9→G9.1→G10→G10.1→G11`.
- **Child variants:** a small 5-child presentation tournament (director asked to keep the tournament + elimination
  even though the doc said Open). Winner **Coverage-meter / data-transparent (87)** · Warm-minimal 85 · Classic-pill
  82 · Comic-cohesive 81 · Confidence-forward 79 (fossilized: it made the warm band the headline and demoted the
  honest number — the exact anti-pattern the refuters converged on).
- **Mutation description (§5 UX + a scoring-normalization fix):**
  - *Track A — welcome/splash (M5,* `/welcome` *+* `welcome.html`*).* A no-auth branded greeting ("Hi, Alyssa.") +
    a randomized looping comic carousel that **auto-discovers** every image in `nest/web/static/welcome/` at request
    time (drop files in, no code change), fits each whole (`object-fit: contain`, mixed 16:9 / 9:16), gentle
    auto-advance + prev/next/dots/pause + swipe, respects `prefers-reduced-motion`, and degrades to a plain greeting
    when the folder is empty (never a broken image). "Enter Nest" → `/`; a first-visit greeting is a tiny
    client-side redirect in the shell (`nest_welcomed` in localStorage) so server routes + tests are unchanged and
    it never nags; a footer link makes it re-viewable. The director supplies the comics.
  - *Track B — honest fit calibration (M1,* `weighted_rule_scorer.py` *+ mirrored in* `lean_minimal_scorer.py`*).*
    Root cause: `possible += pref.weight` ran unconditionally, so UNKNOWN dimensions inflated the denominator and
    dragged the fit down by what we DON'T know. Fix: mask unknowns — `fit = 100·earned/known_possible` (only
    dimensions with data). Added metrics `known_possible` · `coverage` (known/active) · `known_dims` · `active_dims`
    · `low_coverage` · a three-tier `confidence` (**muted** <MIN_COVERAGE=1 known / **thin** / **confident**
    ≥MIN_CONFIDENT=5) · a `band` label. The `fit_pill` macro (used on card + detail) became the winner's design:
    the honest NUMBER stays loudest, a band word beside it (Strong/Good/Fair/Weak; "· thin" qualifier in the thin
    tier), a **9-segment coverage meter**, and an always-visible "N of 9 factors — capture more to sharpen" caption;
    the muted tier shows grey "Limited info"; **blocked overrides everything** (red, still sinks last, number never
    rescues it). `rescore_all` + log.
  - **THE honest reality surfaced (and the director's call):** a live scan showed ~99% of listings KNOW only ~1 of 9
    factors (mostly just within-budget) — the denominator bug had been *masking* this by making everything look
    uniformly low. The director chose floor **K=1** (mute only when we know nothing) + the loud inviting caveat, so
    the 616 thin-tier listings read e.g. "Strong · thin · based on 1 of 9 factors — capture more to sharpen" (an
    honest, hedged band) rather than all-muted. The deeper unlock (feeding vision/transit signals into coverage) is
    recorded for a later generation — G11 stays small.
- **Mode:** the doc specced Open; the director kept a small Pick tournament + elimination. North Star v1.4, no
  amendment.
- **Scores (§4):** Gate **PASS** — I2: the fit rises ONLY by removing a missing-data penalty (masking), never by
  flattering (a known-miss listing tested to stay low + weak band; no constant multiply / curve); blocked still
  sinks last regardless of number; coverage always shown; breakdown + unknown flags intact; nothing fabricated. I5:
  fit still traces to the breakdown, the band is a label over the honest number, coverage is exposed. I8 English.
  Rescored 619 live listings → 478 Strong / 139 Weak / 2 partial, all honestly tier-tagged (616 thin, 3 confident).
- **Selection result:** *(pending the director's Pick + visual check — I7).* Winner Coverage-meter + grafts
  (number-loudest from Warm-minimal; inline coverage from Confidence-forward; welcome warmth from Comic-cohesive;
  safest-delta reuse of the single macro + committed metrics from Classic-pill; the three-tier treatment from the
  head-judge synthesis). Reversible: revert the denominator rule (one flag) + the macro; no schema change.
- **Fossil status:** living. The pre-mask denominator behavior is the recorded prior; the culled tournament designs
  keep their scores + reasons.
- **Dependencies / cost:** none. $0. No schema change.
- **Tests:** **170 pass** (10 new `test_g11.py`: confidence-tier + band helpers; unknowns-don't-dilute; a-known-miss-
  still-lowers; no-inflation-poor-fit-stays-low; blocked-sinks-last-regardless-of-fit; coverage-metric-exposed;
  lean-mirrors-the-masked-denominator; rescore-logs; welcome-renders-greeting-Enter-no-auth; shell-has-first-visit-
  redirect-+-footer-link). One G8 directional test updated for the honest ceiling (a positive soft can't exceed 100
  when the base is already perfect on its known dims). **Visual check pending** (it's for showing Alyssa).
- **Human notes:** *(director: a small presentation gen to show Alyssa tomorrow; welcome not login; fix the scores
  honestly, not fake-inflated; keep a small tournament; K=1 + loud caveat; keep G11 small — the data unlock is
  later.)* The honest twist: fixing the fit MATH exposed that the scores were low because we genuinely know ~1
  factor per listing — the real lever for "nicer scores" is more captured data, not the presentation.
- **Next-generation recommendation:** feed the signals we already have into coverage (transit → near_subway,
  walkup_or_elevator → elevator; then the G10 vision profile → natural_light/renovated) so the honest fit gets real
  breadth → then preference elicitation + the recommendation surface, gated by the eval harness.

---

### G12 — Cost-controlled vision at scale + an API spend monitor

- **Generation ID:** G12
- **Parent version(s):** G11 (`04b3934`) + the vision CDN hotfix (`e11308f`) → lineage `…→G10.1→G11→G12`.
- **Child variants:** a fierce 10-child tournament (director's call: keep 4, archive each's pros/cons), each a
  cohesive pre-filter + cost-monitor design; adversarial refuter (coverage loss + estimate honesty) → head-judge.
  **The 4 kept (archived for the record):**
  - **Two-tier model routing (WINNER, 86).** *Strengths:* the ONLY entrant that refuses to buy savings by hiding
    photos — the cost lever is the MODEL (gpt-5-mini floor + optional selective gpt-5), which is the brief's own
    dominant cost factor (~18x), so it keeps FULL coverage. *Weaknesses:* its "every survivor analyzed = full
    coverage" claim rests on gpt-5-mini's red-flag recall (unvalidated). *Best for:* mining the whole library at
    max coverage.
  - **Conservative coverage-first (82).** *Strengths:* cleanest pass of the coverage-honesty gate (highest
    refuter-corrected total); drops only true dupes + blank/corrupt; deferred-never-forbidden. *Weaknesses:*
    weakest savings (~14%). *Best for:* when coverage is paramount and cost secondary (the honest control).
  - **Ledger + Coverage-FPS (80).** *Strengths:* the best cost-MONITOR — a dedicated append-only api_usage table
    with a decision_log back-link, per-row pricing_version, a live RE-PRICE toggle, an unpriced counter.
    *Weaknesses:* its cap-K=8 FPS drops genuinely-distinct photos on this corpus. *Best for:* when Track B is the
    priority.
  - **Beacon — novelty-gated info-content (79).** *Strengths:* the strongest drop-based coverage mechanism
    (novelty-primary; a low-info-but-distinct red-flag frame is protected). *Weaknesses:* rests on a one-listing
    Hamming measurement. *Best for:* a drop-based single-model filter with max coverage.
- **Mutation description (§5 data-intelligence):** the doc specced Open (no tournament); the director ran the
  tournament anyway. Its verified lesson reshaped the build: on this corpus StreetEasy photos are genuinely
  DISTINCT rooms (a 28-photo listing had ZERO near-dupes; min pairwise Hamming 23), so any aggressive photo-drop
  discards a distinct space — **so the pre-filter drops almost nothing and the cost lever is the MODEL.**
  - *Track A — pre-filter (`nest/vision/prefilter.py`, wired into `analyze_listing` + `mine_library`):* a
    hand-rolled Pillow dHash (persisted in a new `media_phash` table, decoded once ever) → **lossless byte-identical
    dedup only** (default) → **soft cap-K=8 via farthest-point sampling** (keep the K most-different; every drop is
    DEFERRED, logged with reason + the nearest kept photo, and "analyze remaining" recovers it) → coverage guard (an
    undecodable photo is NEVER dropped; a listing never goes below its one photo). Perceptual near-dedup + low-info
    drop are opt-in, OFF by default. The listing profile records **"analyzed K of N"**. Cache-first + resumable via
    the G10.1 background runner; a "Mine whole library" button with a spend-confirm (survivor count + estimate).
    Director's run params: engine **Ledger-Cited**, model **gpt-5-mini**, **K=8** (a build+verify gen — the big paid
    run is the director's to trigger, I7). **Honest savings headline: the photo-drop is ~0% by default (~17% with
    K=8, but those are distinct photos → soft/reversible); the real lever is gpt-5-mini + the image-hash cache.**
  - *Track B — spend monitor (`nest/costs.py` + the 3 choke-points + `/develop/costs`):* usage captured at RESPONSE
    time into an append-only **`api_usage` ledger** (provider/step/model/tokens_in/out/images/google_calls/
    estimated_cost/pricing_version/status) at `llm.py`, `vision/provider.py`, `routing.py` (a billed-but-failed call
    is still recorded). A one-place **PRICING** table (labelled ESTIMATE, overridable via a `pricing_overrides`
    setting) + a **RE-PRICE** that recomputes estimates from stored raw tokens without rewriting history (I6). A
    **Costs** dashboard: total estimated spend + by provider/step/day + call/token totals + an unpriced counter,
    "estimated — not the provider's bill" everywhere, linked to the `/memory` send-time audit.
- **Mode:** Open per the doc; the director ran a Pick tournament + kept 4. North Star v1.4 + data sub-charter; no
  amendment.
- **Scores (§4):** Gate **PASS** — I2 coverage-aware (never drops a distinct/red-flag photo by default; over-cap is
  deferred + logged; "K of N" shown), costs labelled ESTIMATE (never the real bill), vision grounding unchanged;
  I3 every call usage-captured; I6 ledger + phash append-only/rebuildable; boundary: vision NOT wired to scoring
  (tested). Verified end-to-end on a real listing (pre-filter 28→8 with deferred logging; a 2-photo analysis wrote
  6 `api_usage` rows with estimated cost; the dashboard renders).
- **Selection result:** *(pending the director's Pick from the 4 + the big-run trigger — I7).* Built = winner's
  discipline (model-lever + near-lossless pre-filter) + the Ledger cost-monitor graft + Conservative's deferred-
  never-forbidden + Beacon's coverage-floor spirit, reconciled to the director's engine/model/K choices.
- **Fossil status:** living; the pre-filter is a revertible pure stage in front of the untouched engine (revert =
  pass all media). The culled tournament designs keep their scores + reasons.
- **Dependencies / cost:** **Pillow** added (M8, soft — the pre-filter degrades to keep-all if absent). Cost: $0 for
  the build; the mining run's real spend will show on the new dashboard (the whole point).
- **Tests:** **181 pass** (11 new `test_g12.py`: byte-dedup collapse; soft cap-K keeps the most-different + deferred
  with nearest_kept; 1-photo kept + undecodable never dropped; perceptual dedup opt-in; estimate math; ledger write
  + failed-billed capture; dashboard aggregate + re-price; vision choke-point records usage; the boundary — pre-
  filter/usage never change a score). One G11 welcome test relaxed (the director added comics, so the stage now
  renders) + the welcome route now URL-encodes filenames (a comic had spaces).
- **Human notes:** *(director: mine the library but pre-filter for cost; K-diverse per listing; estimated $ + token
  dashboard across LLM/vision/Google; a fiercer 8-12 child tournament, keep 4, archive pros/cons.)* The verified
  reframe: on genuinely-distinct photos, dropping = losing coverage, so cost control belongs on the model, not the
  photo count — the pre-filter's honest job is dedup + a soft, visible, reversible cap.
- **Next-generation recommendation:** integrate the vision profile into product surfaces + NYC Open-Data enrichment
  → G13 preference elicitation on the now-rich text + vision data.

---

### G13 — Top Picks recommendation surface + honest score recalibration (kill the fake 100s)

- **Generation ID:** G13 (a new topic — recommendation surface + a recalibration that changes every listing's
  displayed number → its own lineage entry, I6).
- **Parent version(s):** G12 (`eef5568`) → lineage `…→G11→G12→G13`.
- **Child variants:** a 7-child tournament (director's call: keep 3, archive pros/cons) for the recommendation
  surface; adversarial honesty refuter → head-judge. **The 3 kept (archived for the record):**
  - **Confidence-Weighted "Picks you can trust more, first" (WINNER, 86).** *Strengths:* the most honest ordering
    on thin data — the few listings we KNOW MORE about lead within a near-tie band, so a thin pick reads
    promising-not-proven; answers the judge's top two axes at once. *Weaknesses:* a bug where near-tie clusters
    keyed on rec_score (which folds in boost) instead of the honest shrunk_fit — fixed in the build by keying the
    stratum + near-tie window on shrunk_fit. *Best for:* an honest ranking on sparse data.
  - **"The Spread" (diversity-forward, 85).** *Strengths:* maximizes usefulness on the data that ACTUALLY exists —
    with ~478 near-identical 80s, spreading neighborhood/price/beds turns 12 near-clones into a browsable
    cross-section. *Weaknesses:* its "boost < one band width" bound proof was vacuous (the Strong band 75-100 holds
    the whole cluster + the confident 96s). *Best for:* browse when scores are clustered — grafted as the diversify
    spine.
  - **"Why These" (explanation-first, 84).** *Strengths:* every pick leads with 1-2 grounded reasons drawn from the
    SAME breakdown that produced the rank, so the ranking argues its own case, nothing invented. *Weaknesses:* its
    teaser stripped the mandatory downside/flag on the highest-visibility surface (an I2 breach ALL seven designs
    shared). *Best for:* a self-justifying surface — grafted as the reasons-are-the-score-components why-block.
- **Mutation description:** two coupled tracks (sequential spine: scoring first).
  - *Track B — honest recalibration (M1,* `weighted_rule_scorer.py::shrink_fit` *+ mirrored in* `lean_minimal_v1`*).*
    G11's raw masking over-corrected: with ~99% of listings knowing only 1 factor, `1 satisfied / 1 known` read a
    fake 100 (77% of listings). Replaced with **weak Bayesian shrinkage** toward a neutral prior:
    `fit = 100·(earned + m·p·w)/(known_possible + m·w)`, p=0.60, m=1 (in dimension units, weight-scaled so m=1
    matches the per-dimension examples under varied weights). Now thin+satisfied → ~80 ("promising but barely
    known"), thin+failed → ~30, nothing-known → the ~60 prior (shown muted), well-documented 9/9 → 96, and **a
    literal 100 is structurally unreachable** (only as evidence→∞). Monotonic in earned; blocked still sinks; the
    G11 coverage meter/caveat/tiers stay. Rescored 619 live listings + logged. Reversible (revert the formula).
  - *Track A — Top Picks surface (M5 + a transparent behavior boost,* `nest/recommend.py` *+* `/top-picks` *+ a
    welcome teaser).* `top_picks()` ranks recommendable listings (a hard eligibility gate: never blocked / rejected
    / unmet-must / over-budget / nothing-known) with **confidence as a HARD stratum the boost can never cross** (a
    thin 1-of-9 is never lifted above a confident 6-of-9 — trust-first), then the honest shrunk fit, then a
    **bounded transparent behavior boost** (liked/saved + light freshness, capped at 5 pts so it only reshuffles
    near-ties; shown on the card with its arithmetic "fit 80 + 4 = 84"), then **diversify near-ties** (facet penalty
    3·hood + 2·price + 1·beds). Each pick carries grounded "why" reasons (from the same breakdown), always-shown
    downsides + a coverage caveat, and BOTH links (Nest detail + the external listing). A `/top-picks` page (nav tab
    under Places) with a "sort by fit only" honest toggle + an honest-empty state; a `/welcome` "Your top picks"
    teaser strip that drops red-flagged listings (the universal graft). The behavior boost is a transparent rule,
    NOT the M2 learning brain.
- **Mode:** Open per the doc; the director ran a Pick tournament + kept 3. North Star v1.4, no amendment. The
  vision-not-scored boundary HELD (the director chose pure shrinkage; wiring vision→coverage is a later gen, gated
  by the eval harness).
- **Scores (§4):** Gate **PASS** — I2: no fake 100s (verified: 0 listings at ≥100, was 478) + no fake lows (thin
  miss ~30, not 0); blocked/rejected/unmet-must never recommended + blocked still sinks; every pick shows downsides
  + coverage; the boost is bounded + transparent + can't cross the confidence stratum. I5: fit traces to the
  breakdown, "why recommended" shown, coverage visible. I8 English. The honest reality is surfaced (top-N is an
  early-clustered ~80 band, diversified across 9 neighborhoods, sharpening as coverage grows), not faked into false
  precision.
- **Selection result:** *(pending the director's Pick from the 3 — I7).* Built = Confidence-Weighted winner + grafts
  (Spread's diversify spine, Why-These's grounded why-block, Fit-purist's boost-decomposition line + deterministic
  tiebreakers, Two-Tiers' hard confidence stratum, the warm teaser voice, and the universal teaser-flag fix).
- **Fossil status:** living; G11's raw-masking formula is the recorded prior; the culled tournament designs keep
  their scores + reasons.
- **Dependencies / cost:** none. $0. No schema change.
- **Tests:** **190 pass** (9 new `test_g13.py`: shrinkage properties + no-literal-100 + monotonic + blocked-sinks;
  top-picks excludes blocked/rejected/unmet-must/over-budget; confidence is a hard stratum the boost can't cross;
  boost bounded + transparent; reasons + caveat + both links on every pick; diversify spreads neighborhoods;
  honest-empty; the surfaces render). Two prior tests updated for the honest ceiling (a "perfect" listing now
  scores high-but-never-100).
- **Human notes:** *(director: a recommendation page + a welcome teaser; the 100s read too fake → weak shrinkage
  (thin ~80); rank by fit + behavior weighting; diversify ties; keep pure-shrinkage (vision stays out of the score
  this gen); a fiercer 6-8 child tournament, keep 3, archive pros/cons.)* The honest twist: killing the fake 100s
  exposes that the top-N is a thin ~80 band today — the surface says so ("more detail sharpens these") and the
  diversify makes it browsable; it sharpens as vision/transit feed coverage (a later gen, gated by the eval harness).
- **Next-generation recommendation:** wire the now-mined vision (natural_light/renovated) + G9 transit into the
  fit's COVERAGE — carefully, via the G8 eval-harness humility test — so the honest fit gains real breadth and the
  top-N genuinely sharpens → then G14 preference elicitation → the recommendation brain (M1/M2) that plugs into this
  G13 seam.

---

### G14 — Vision → product surfaces: honest photo discernment (read-side only)

- **Generation ID:** G14
- **Parent version(s):** G13 (`8faad6a`) → lineage `…→G12→G13→G14`. Committed `68f2970`.
- **Child variants:** none as a scored tournament — an **Open / complement-leaf**. The design (merged from 3
  architect forks) is `evolution/G14-vision-to-product.md`; the honesty mechanics were **fixed by CODE REALITY,
  not chosen**. Independently verified by a tester pass (`evolution/G14-tester-verdict.md`, a 7-lens / 39-agent
  adversarial sweep, every finding re-verified against the shipped code and the live DB).
- **Mutation description (§5 UX + domain-intelligence, READ-SIDE only):** connect the ALREADY-MINED vision data
  (the G10 Vision Lab, mined at scale in G12) into the main product surfaces with **photo discernment (去伪存真)** —
  prioritize the unit's real interior over broker-curated marketing photos — **without touching the fit score**.
  **$0**: derives from the existing `vision_profile` rollup + `media_vision` rows; no GPT-5 re-mine; writes nothing.
  New module `nest/vision/present.py`. Touches M5 only (detail hero + per-photo panel + card chips + top-picks
  footnote + welcome note). **No M1/M2 change.**
- **Mode:** Open / complement-leaf. North Star **v1.4** + `DATA_COLLECTION_NORTH_STAR.md`; no amendment.
- **THE BINDING RED-LINE (held, and independently verified):** vision must NEVER influence the fit score or the
  recommendation ranking (the G10/G13 line the Human has held every generation). `present.py` imports NOTHING from
  `nest.scoring` / `nest.recommend` and is imported by neither (**INV-1**); every key it emits is namespaced
  (`rooms_`/`photo_`/`vision_`) and never reuses `coverage`/`confidence`/`known_dims`/`total` — the live metrics keys
  `recommend.conf_rank` sorts on (**INV-2**, closing the back-door). Tester, on live data: across all **619 scored
  listings, no vision/room/appeal key appears in any `ScoreResult.metrics`**; app.py attaches vision AFTER the
  ranking is frozen.
- **⚠ THE HONEST DEVIATION — the design's centrepiece was CUT before ship.** §2 of the design specified a **soft
  reliability-aware relevance-weight model** (`weight = NEUTRAL + trust·(anchor − NEUTRAL)`) with anchors "the Human
  calibrates on the corpus". **It does not exist in the running product.** Production runs a SINGLE engine
  (`vision_ledger_v1`, the Human's G12 Pick) whose `room_type` carries **no per-photo confidence** → `trust` had no
  input, degenerated to a constant (0.5) → the "weight" became a static category lookup — and **no surface consumed
  it** (`grep room_weight nest/` → only the definition). The independent tester put it plainly: *"The Human is asked
  to 'calibrate the §2 anchors' — calibrating them changes nothing."* With the Human's explicit **"cut + disclose"**,
  it was cut before ship; the design doc now carries a post-ship **ERRATUM banner** (corrected, never rewritten — I6).
  **The gate to reintroduce it:** a **confidenced / multi-engine** vision setup, so `trust` has a real signal behind it.
  Until then, do not calibrate the anchors — there is nothing on the other end.
- **What shipped** (§2's intent expressed as honest COVERAGE rather than an active weight model):
  - A coverage **hero** ("Real interior seen" / "Not clearly shown") + per-photo **room labels + grounded captions**
    on the detail page; **card chips**; a **top-picks footnote**; a **welcome note**.
  - The **去伪存真 marker is COVERAGE-based, not category-based**, and heavily SUPPRESSED: silent unless we analyzed
    the WHOLE available gallery (the K=8 prefilter dropped none), `raw_only` is small, `other` does not dominate, and
    at most one core room could be placed. Its claim is about **OUR label confidence** — never the listing's coverage
    or the broker's intent — because `other` (~31% of the corpus) is often a REAL room, so a marker that treated
    `other` as "not interior" would **falsely accuse studios**.
  - `raw_only` is a first-class "we could not read this photo" state — EXCLUDED from weighting AND from the coverage
    arithmetic; never swept into a low weight, never given a fabricated label. Missing/empty vision degrades to
    NOTHING on every surface (never a fabricated label).
- **Scores (§4):** Gate **PASS** (independently verified). I2: no fabricated room label on live data; absences hedged
  to our read; `raw_only` never labelled. I5: the marker's claim is scoped to our label confidence. I1/I3: $0, no
  outbound call. I8 English. **No numeric head-to-head total is recorded — this was not a scored tournament** (not
  invented here, I2).
- **Selection result:** **survived** — committed `68f2970`. Tester verdict: **CONDITIONAL PASS** — "functionally
  sound and the load-bearing constitutional red-line HOLDS under independent verification. No crash, no ranking
  breach, no live fabrication of a room label."
- **Honest findings recorded at ship (from the independent tester — open unless noted):**
  - **The headline oversells what shipped.** The 去伪存真 marker fires on **0.9% (1 of 112 vision listings)** — silent
    by honest design, because the engine cannot reliably separate an interior room from `other`. What was delivered is
    a coverage HERO + per-photo labels, **not an active detector**. Name it for what it is.
  - **ROI is lopsided.** Of 84 welcome-eligible vision listings **0 are confident** → the /welcome positive note is
    structurally unreachable (0/8 teaser picks); top-picks vision reaches only 2/12 picks. The value lives on the
    **detail page (112)** and the **listing cards (95)**.
  - **76 of 112 live captions render a fabricated "…"** — `_tidy_caption`'s `len < 280` heuristic vs. the engine's
    exact 300-char cut, so a COMPLETE 280–299-char caption gains a false truncation marker, implying hidden content
    (an I2 over-claim).
  - A latent mixed-source false "Not clearly shown" (stored rollup vs. live rows; 0 cases today), and several honesty
    guards **unpinned by tests** — a regression would ship green.
- **Fossil status:** living. Fossil (recorded, never deleted — I6): the **soft-weight model**
  (`room_weight` / `ROOM_ANCHORS` / `DEFAULT_TRUST`), cut but preserved with the exact condition that would revive it.
- **Dependencies / cost:** none. **$0** — no vision API call, no re-mine.
- **Tests:** `tests/test_g14.py` **18/18**. Full suite **207 passed / 1 failed** — the single failure is
  `test_routing.py::test_available_requires_key`, an **environmental test-isolation gap** (`NEST_GMAPS_ROUTING_KEY`
  set in the ambient env), **pre-existing and unrelated to G14** (`present.py` references `routing` zero times).
- **Human notes:** the Human **redirected the roadmap** — G13's recommendation had pointed at "G14 preference
  elicitation", but the Human chose to first cash in the vision data already on disk, at $0, and to hold the
  vision↛score red-line for another generation. On the tester's finding 1 the Human's disposition was
  **cut + disclose** (not "wire it").
- **Next-generation recommendation:** fix the caption-ellipsis over-claim + single-source `shown`/`gaps`; pin the
  unpinned honesty guards with regression tests; then either (a) reintroduce the weight model behind a
  **confidenced / multi-engine** vision setup, or (b) resume the standing arc — wire vision/transit into the fit's
  COVERAGE via the G8 eval-harness humility test, then preference elicitation (M2).

---

### G14.1 — Vision on a host without the local media archive · a live-refreshing mine

- **Generation ID:** G14.1 (a point generation on G14)
- **Parent version(s):** G14 (`68f2970`)
- **Child variants:** none — two human-specified fixes (Open).
- **What shipped:**
  - **`6163e65` — the photo SELECTOR and the CACHE KEY are now host-independent.** The vision path had assumed a
    LOCAL image archive: **9 `local_path IS NOT NULL` filters across 5 files**. On a host without that archive
    (Railway), the selector SKIPPED CDN-only photos and the cache key missed already-analyzed images (which would
    have **re-billed** them). **The critical miss was `present.py`'s G14 marker DENOMINATOR** — fixing the selector
    alone would have rendered a fabricated **"Read 27 of 0"** (an I2 violation). Fix: ONE shared
    `store.readable_gallery()` predicate at all 9 sites + a host-independent `get_cached` fallback on
    `(media_id, engine, model)` — safe because the CDN URLs are content-addressed, so `media_id` is a stable image
    identity. New `tests/test_vision_cdn.py`; plus `scripts/dedup_media_vision.py` (**REPORT-ONLY by default**).
  - **`e0a58ca` — the mine live-refreshes its listing list**, so a run keeps up with in-flight captures instead of
    working from a stale snapshot. New `tests/test_mine_live_refresh.py`.
- **Selection result:** survived — committed.
- **Fossil status:** living.
- **Human notes / OPEN (I7):** `scripts/dedup_media_vision.py` reports **265 redundant `media_vision` rows**. The
  standing recommendation is **DON'T delete** — deletion would contradict `store.py`'s own append-only (I6) note, and
  the duplicates are harmless (every reader takes the newest row). The script therefore reports and does not act.

---

> **Process-layer note (not a product generation).** Between G13 and G14 a **coordination bylaw ("orchestra")** was
> installed as a dormant subordinate layer under NORTH_STAR §8 (`c2ef2ec`, Rung R1) and then **removed** (`f7e1e60`,
> "return to NORTH_STAR §8"). Per §6 the variant is **not deleted** — it is preserved on the branch
> `orchestra-dormant`, and its useful residue was kept: `docs/OPERATIONS.md` and the G14 tester verdict, which were
> lifted out of the bylaw's artifact tree into `evolution/`. NORTH_STAR §8 (the four ecological niches) is once again
> the operating model. Recorded here because §6/I6 apply to the system's own record, not only to product variants.

---

### G15 — See it & know it: list-page photos + honest tri-state chips (with G15.1 and G15.2)

- **Generation ID:** G15, with its point releases **G15.1** (hover-rotate photos, design superseded) and
  **G15.2** (the photo-forward card). The three landed together in one commit, so they share this entry.
- **Parent version(s):** G14 (`68f2970`) + G14.1 (`6163e65`, the CDN render fix — a deploy prerequisite,
  without which most cards have no gallery to show) → lineage `…→G14→G14.1→G15`. **Committed `545aec8`
  on 2026-07-19** on `feat/g15-see-and-know`, at the Human's instruction.
- **Child variants:**
  - **G15** — Open / complement-leaf, no tournament. Design: `evolution/G15-see-and-know.md`.
  - **G15.1** — two variants designed (V1 button / V2 hover); its interaction design (rotate the top 3
    photos in the photo slot only) was **superseded by G15.2** on 2026-07-15. The doc is kept with a
    banner (I6): `evolution/G15.1-hover-rotate-photos.md`.
  - **G15.2** — build both, the Human Picks one: **V1** (a button toggle) vs **V2** (hover on desktop,
    tap on touch). Design: `evolution/G15.2-photo-forward-card.md`.
- **Mutation description (§5 UX + domain data, read-side only):**
  - *G15 — R1:* list-card photo carousels with a truthful `n / N` count, swipe and lazy load; vision-
    profiled listings reordered interior-first in two coarse buckets (order only — `room_type` is ~42%
    noisy, so no finer ranking); a single-photo listing shows no fake arrows.
  - *G15 — R3:* four **tri-state chips** — Elevator, Laundry, Pet, Rent-stabilized — each yes / no / "?"
    (plus "unclear" for pet and "likely (building)" for rent-stab). A "?" is never shown as "no" (the G9
    `is_no_fee=False` lesson). `nest/web/chips.py` is a pure view helper attached after the ranking is
    frozen.
  - *G15 — DHCR:* `nest/enrichment/rentstab.py` gets a $0 offline loader for the DHCR "Rent Stabilized
    Building List", joined on the canonical street address, attaching a **building-level** signal with a
    caveat and an as-of date. It **never** writes the unit-level `is_rent_stabilized` the scorer reads.
    The tracked `nest/enrichment/dhcr_sample.csv` is an **illustrative sample** with no real buildings;
    the real list is dropped in locally (gitignored) and rebuilt.
  - *G15 — pet:* the chip reads the grounded `llm_features.pet_friendly` (value, confidence, verbatim
    quote) the G8 pipeline stores; an ambiguous or low-confidence reading shows "mentioned, unclear",
    never "No pets".
  - *G15.2:* activating a card with at least 2 real photos re-proportions it **in place** to ~80/20
    (photo / essentials strip; ~70/30 narrow). The strip always carries the honesty marker, rent, address,
    area, the link and the `n / N` counter. The card rotates **all** photos interior-first, looping;
    progressive load on activation; `prefers-reduced-motion` honored; no grid reflow. After the Pick, V2
    became the unconditional default: the `?preview=` parameter, the try-each toggle and V1's `.rotbtn`
    were removed.
- **Mode:** G15 Open / leaf; G15.2 Open, build-both-Pick-one. North Star v1.4, no amendment.
  **Boundary:** no fit-score or ranking change; vision still does not score.
- **Scores (§4):** Gate **PASS**.
  - *I2:* tri-state chips, a "?" never reads "no", a DHCR match is only "likely (building)" with a caveat;
    fewer than 2 real photos never activates and no frame is fabricated; the red flag persists through
    the photo-forward state (the Human's own correction).
  - *I5:* chip evidence (pet quote, DHCR source and as-of) is shown.
  - *Boundary:* `ScoreResult.metrics` and the `top_picks` order are unchanged.
  - **No numeric tournament total is recorded** — the V1/V2 Pick was the Human's hands-on choice, not a
    scored contest (not invented here, I2).
- **Review record:**
  - *Deploy gate (2026-07-17):* 78 tests green; the tree booted against an 82 MB read-only copy of the
    live DB, 60 pages/routes with 0 non-200 and 0 tracebacks; a 6-agent adversarial diff review found 8
    findings, 0 confirmed defects (perf nits: uncapped gallery fetch, an N+1 `room_by_media` query per
    profiled home card).
  - *Pre-commit review of the V2 bake-in:* 12 confirmed findings (1 refuted), all test-quality or
    fossil-doc — removing `.rotbtn` had made several assertions vacuous, and the `<2`-photo I2 gate briefly
    had no rendered coverage. All fixed before the commit.
- **Selection result:** **G15 survived. G15.2 V2 survived** (the Human's Pick, 2026-07-16). **G15.2 V1
  culled** (Picked against, not failed). Its pros/cons are archived: V1 is explicit, discoverable and
  keyboard-trivial, but adds a control to every multi-photo card and makes the preview a deliberate click.
- **Fossil status:** living.
  - **Fossil — G15.2 V1:** it existed only in the uncommitted working tree at Pick time, so it is
    preserved verbatim in `evolution/G15.2-fossil-V1-button.md`. No fossil branch exists; git never held
    V1 as code.
  - **Fossil — G15.1's slot-only top-3 design:** kept with its superseded banner.
- **Deployed before it was committed (recorded honestly).** G15.2 **v1** went live first (Railway deploy
  `024b0187`), then **G15.2 v2 on 2026-07-17** (deploy `2ac1c739`), both shipped by `railway up` from the
  **uncommitted** working tree. For two days production ran code that no commit held; `545aec8`
  (2026-07-19) then preserved "the landed work". The recorder has **not** verified that the deployed tree
  and the committed tree are byte-identical.
- **Dependencies / cost:** none new. No `db.py` or `requirements` change, no DB writes. DHCR is a $0
  offline file. $0 read-side.
- **Tests:** G15 family 43 pass (`tests/test_g15.py`, `test_g15_1.py`, `test_g15_2.py`). Full suite
  **267 pass / 1 fail** — `test_routing::test_available_requires_key`, the known environmental leak
  (fixed in G15.3).
- **Honest coverage at ship (local DB copy, 619 listings):** elevator known on 4, laundry on 3, rent-stab
  unit-level on 3, pet 0, DHCR building signals 0. The chips read "?" almost everywhere — the correct
  reading of the data, and the gap G15.3 went after. Production coverage was not re-measured for this
  record.
- **Human notes:**
  - *Origin:* Alyssa's **first maker-inbox note, 2026-07-14** — (R1) photo previews on the list cards
    without clicking in, and (R3) at-a-glance elevator / laundry / pet / rent-stabilized. The G15 design
    doc dates the review 2026-07-15; the note lives in the production inbox, so this record keeps both
    dates rather than resolving the difference.
  - *Parked:* R2 ("other sites to pull more apartments from") is a later, larger project.
  - *G15 decisions:* tri-state always; DHCR in G15 as a building-level chip only; pet = grounded LLM
    extraction; coarse photo reorder.
  - *G15.2 decisions:* rotate **all** photos, not the top 3; activate at 2 or more; the Human
    **overturned their own full-card takeover** so a pretty photo can never cover the red flag; the 80/20
    ratio was delegated to the architect.
  - *Pick:* V2 on 2026-07-16, then "bake V2 as the default now".
  - *Landing (2026-09-29):* the Human had G15 pushed, `main` fast-forwarded to `545aec8`, and GitHub's
    default branch switched to `main`.
- **Next-generation recommendation:** the chips and photos are honest gap markers; the lever is depth.
  First derive what the store already holds (→ G15.3), then broaden detail capture (it fills both chips
  and galleries), then preference elicitation on the richer data.

---

### G15.3 — Hygiene patch: lock the maker's tools, feed stored evidence to the scorer, hermetic tests

- **Generation ID:** G15.3 (a point-release on G15: hygiene across the existing product, no new surface)
- **Parent version(s):** G15 (`545aec8`) → lineage `…→G14.1→G15→G15.3`. Branch `fix/g15.3-hygiene`
  (lanes `03bda23` / `8cea9fe` / `ac5018e`, integration `394ce63`–`d19cfbd`, review fixes
  `0d770d7`–`9d1c689`, the Human's 2026-09-30 follow-ups `7bb6c01` and `5996dfe`).
- **Child variants:** none competing — a **complement-type** patch, no tournament (§5 v1.3: complements
  accumulate). Three parallel lanes in separate worktrees, then an integration pass, an adversarial review
  and a fixer pass:
  - **A** — access control, import, compare;
  - **B** — derived signals, the unit fix, the startup migration;
  - **C** — hermetic tests and honest polish.
  - Design/record: `evolution/G15.3-hygiene.md`.
- **Mutation description:**
  - *Lane A (security + capture, M5/M6).*
    - One shared `NEST_ACCESS_TOKEN` (`nest/web/auth.py`); unset → everything open as before.
    - Locks only the maker/admin tools and money/key endpoints: `/develop/*` (except Alyssa's
      `POST /develop/inbox/{sid}/ack`), `/dev/*`, `/export`, `POST /search`, `/search/keys`,
      `POST /duplicates/*`, `/capture/endpoint`, `POST /capture`, and the API docs. Every route is listed
      in `ROUTE_POLICY`, and a test holds every route to it.
    - Credentials: an HMAC session cookie, `X-Nest-Token` or Bearer; `/login` + `/logout`.
    - Extension 1.2.0 sends the token; `pull_sync` sends `NEST_HUB_TOKEN`.
    - Import derives the StreetEasy address from the saved HTML (`nest/sources/se_url.py`).
    - A partial move-in total never wins Compare, and reads "+?" on cards and the listing page too.
  - *Lane B (data, M3/M1 inputs).*
    - Fill-only derived signals from positive evidence, with provenance in `attributes.derived`:
      amenities → elevator / laundry / dishwasher; transit distance → `subway_walk_min =
      ceil(ft*1.25/264)` (labelled an estimate); `attributes.application_fee` → the column.
    - `normalize.unit_number` no longer reads route keywords ("rental") as units; listings are re-linked
      off the fake units.
    - A one-time startup migration (`run_g15_3_migration`, gated by the settings marker
      `g15_3_signals_derived`) runs from `services.run_g15_3_startup`. It first takes a verified safety
      backup to `<DATA_DIR>/backups/nest.pre-g15.3-*.db`, defers itself if the backup fails, and is
      followed by a rescore.
  - *Lane C (tests + copy).*
    - Hermetic `tests/conftest.py`: forces a temp `NEST_DATA_DIR`/`NEST_DB_PATH`, pops `NEST_*`, and
      refuses to delete a DB outside the temp dir.
    - Data page em dash; Top Picks "fit under 55" (key `over_budget` → `below_floor`); an honest feedback
      toast; a one-line phone nav.
  - *Review fixes:*
    - a daily cap on Google routing calls;
    - cross-site POSTs to locked routes refused;
    - a valid credential never throttled;
    - a capture-only bookmarklet key;
    - an attribute-safe map-popup link;
    - every required move-in fee line counted;
    - a search page never becomes a listing;
    - extension fixes, an I8 guard over the code tree, and tests pinning the unguarded guarantees.
  - *The Human's 2026-09-30 follow-ups:*
    - the daily Google call cap defaults to **1000** (was 100; ~777 production listings make one fresh
      anchor ~31 matrix calls per travel mode); `NEST_GOOGLE_DAILY_CALL_CAP` still overrides it
      (`7bb6c01`);
    - the pre-existing (since G0) reason-mention false attribution is fixed (`5996dfe`): each seeded
      preference has an explicit keyword list matched as whole words, generic words ("building", "unit",
      "good", "no") never match, a custom preference falls back to its label's distinctive words, and the
      multipliers are unchanged — "laundry in the building" no longer credits "Elevator building".
- **Mode:** Open / complement. North Star v1.4, no amendment. **Boundary:** the scorer's formula and
  weights are unchanged. The fit moves only because stored evidence now reaches it where the target was
  unknown. Vision still does not score.
- **Scores (§4):** Gate **PASS**.
  - *I2:* fill-only, so a known value (even a known "no") is never overwritten; a missing amenity is
    unknown, never "no"; the walk is labelled an estimate; a partial move-in reads "+?" and never wins;
    the over-claiming copy (toast, "over budget") now says what is true.
  - *I5:* every fill has provenance; the reason text marks the derived walk.
  - *I6:* no row deleted — the fake unit rows are kept, history is copied rather than moved, and the
    migration and its backup are logged in `decision_log`.
  - *I7:* nine items were sent to the Human rather than decided by an agent. On 2026-09-30 the Human
    decided the capture prompts, the Google budget default and the reason-mention fix, and set the token
    to be switched on at deploy time (see Human notes).
  - *I8:* a CJK guard test over `nest/`, `extension/` and `tests/`.
  - No numeric tournament total (there was no tournament).
- **Measured (local DB copy, 619 listings; re-measured by the recorder at `9d1c689`):**
  - `known_dims`: `{1:615, 2:1, 9:3}` → `{1:514, 2:57, 3:22, 4:17, 5:6, 9:3}`.
  - Distinct fit values **6 → 18**; largest tie (fit 80) **477 → 377**.
  - **102 listings** gained signals.
  - **11 listings** re-linked off **7 fake units**.
  - A verified 30 MB safety backup; a second start is a gated no-op.
- **Selection result:** survived on `fix/g15.3-hygiene`. **Not yet merged to `main` and not yet
  deployed** — both are the Human's call.
- **Fossil status:** living.
  - The lane branches `wip/g15.3-access`, `wip/g15.3-data` and `wip/g15.3-polish` are kept (I6).
  - The first-build designs the review replaced are recorded in the design doc §10: the master token in
    the bookmarklet, and a per-address limiter that throttled everyone.
- **Dependencies / cost:** no new dependency, no schema change, $0 (no outbound call).
  - New environment variables: `NEST_ACCESS_TOKEN`, `NEST_HUB_TOKEN`, and `NEST_GOOGLE_DAILY_CALL_CAP`
    (default 1000, the Human's 2026-09-30 choice; 100 before `7bb6c01`).
  - The Human's token is a random value the agent generated, kept out of git.
  - Extension **1.2.0**: a device still on 1.1.x stops capturing silently once the token is set.
  - **Rollout order (OPERATIONS §7):** 1.2.0 + the token on every capturing device first, then the token
    on Railway.
- **Tests:**
  - **267 pass + 1 environmental fail (≈254 s)** → **340 all green (≈56 s)** once machine secrets stopped
    leaking into tests.
  - 356 after the integration pass.
  - **400 passed, 0 failed** after the review fixes (recorder's own run: 128 s, 1 deprecation warning).
  - **467 passed, 0 failed** after the Human's 2026-09-30 follow-ups (117 s, the same warning).
  - 132 G15.3 test items at `9d1c689`, 199 after the follow-ups (`test_g15_3_feedback_reason.py` adds
    66, `test_g15_3_hardening.py` one). The fixer's mutation checks (B2–B7, K1, K4, K5, the old
    extension, the pre-fix CJK) each turned the suite red.
- **Review:** 30 verified finding ids — 28 fixed (one forward-only), 2 sent to the Human, who decided both
  on 2026-09-30: the capture prompts stay as they are; the reason-mention fix landed in this patch
  (`5996dfe`). Full table in the design doc §6.
- **Incident (closed 2026-09-30):** a review agent deleted the main tree's local `data/nest.db`; the path
  then held an empty DB with the G15.3 marker set.
  - It came from an agent's command, not `pytest` — the hermetic conftest closes that path for the suite.
  - The lead agent restored `data/nest.db` from `data/nest.db.pre-g15.3.bak` (sha256 prefix
    `234c48d8e1c15124`, 619 listings; identical to the pristine copy).
  - The empty file was kept aside as `data/nest.db.empty-incident-20260929`, not deleted (the
    append-only spirit of I6).
  - Two leftover review servers on ports 8971 and 8972 were stopped.
- **Human notes (2026-09-29 questionnaire):**
  - *Scope:* P0 + P1 at once, plus test isolation, a small bug batch and honest feedback copy.
  - *Access:* lock only maker/admin + money/key endpoints; `/capture` requires the token when one is set.
  - *Git:* G15 pushed, `main` fast-forwarded, GitHub default branch → `main`; this work goes on a new
    branch, then merges to `main`.
  - *Deploy:* deploy with a DB backup first.
  - *Data:* a one-time startup migration; walk minutes = `ceil(ft*1.25/264)`; a code + data fix for the
    fake units; the amenity mapping by conventional meaning.
  - *Naming and token:* record as G15.3; a random token kept out of git.
- **Human notes (2026-09-30 final decisions):**
  - *Capture prompts for a logged-out viewer:* stay as they are.
  - *Google budget:* a default of 1000 calls/day (`7bb6c01`).
  - *Reason-mention false attribution:* fixed in this patch (`5996dfe`).
  - *Access token:* switched on at deploy time; Alyssa's 1.1.x extension must be updated to 1.2.0 with
    the token (before the token is set on Railway, OPERATIONS §7).
  - *Open for the Human (design doc §9):*
    - rate-limit keying behind Railway's proxy;
    - whether to rate-limit the public `POST /map/anchor`;
    - pinning the hub token to one host;
    - re-ingest of 4 listings' full move-in lines;
    - the 15 junk `/for-rent/` rows;
    - CJK text left under `docs/`;
    - the merge and the deploy.
- **Next-generation recommendation:**
  - Land and deploy G15.3 in the rollout order above.
  - Then **capture depth**: 514 listings still know one factor and 124 search stubs have no unit link,
    and derivation has used up what the store holds.
  - Then the standing arc: vision/transit into the fit's coverage via the G8 eval harness, then
    preference elicitation (M2).
  - Deliberately left for later: the roadmap's P2/P3 items, the pseudo `rental-<id>` buildings, and
    proxy-header rate limiting.
- **Erratum and review follow-up (2026-09-30, appended after `4a57b7a`; I6 — the lines above are not
  rewritten):**
  - *Erratum, Google budget:* "~777 production listings make one fresh anchor ~31 matrix calls per
    travel mode" (the Human's 2026-09-30 follow-ups above) counted every listing. Only listings with
    coordinates are routed: 390 of 778 in the 2026-09-30 production snapshot (375 not rejected), so one
    fresh anchor is ~16 matrix calls per travel mode, ~48 across all three; the busiest Google day in the
    production ledger is 15 calls. The 1000 default is unchanged; the comment, `.env.example` and
    OPERATIONS §7 are corrected (`eb88ca0`).
  - *Reason-mention follow-up (`be9beea`):* an independent review found that `5996dfe`'s keyword lists
    added new false "(you mentioned it)" credits through bare words with other meanings ("amenity fee" →
    broker fee, "gas station" → subway, "pet peeve" / "cat-calling" → cat, "lift-and-shift" → elevator,
    "cheap finishes" → budget). Bare "fee", "station", "pet" and "cheap" are gone, a few idioms name
    nothing, common inflections and "rent-stabilised" are listed, English words next to Chinese text
    match again, the longest-match rule is an O(n log n) sweep (it was quadratic: ~10 s for an
    80,000-character reason on the public route), and a reason is cut to 500 characters at a word
    boundary before it is stored or read (the form carries the same `maxlength`). The tests now pin the
    keyword table term for term: at `5996dfe`, 8 of 46 terms were untested although the record said
    "every seeded keyword".
  - *Tests:* **550 passed, 0 failed** (87 s, the same deprecation warning);
    `test_g15_3_feedback_reason.py` 66 → 149 items.
  - *Newly open for the Human (design doc §9, items 7–8):* a negated mention ("no elevator but I don't
    mind the stairs") still credits the preference, as since G0; and an unrecorded 83 MB production DB
    copy, `data/backups/nest.prod-pre-g15.3.20260930.db` (sha256 `edeb3eb29d504301...`), pulled
    read-only over `railway ssh` just before `7bb6c01` — keep it as the off-box rollback copy or decide
    otherwise. Agents have not moved or deleted it.
  - *Lead-agent notes (2026-09-30):* the 83 MB production copy above was intended - it is the off-box
    pre-deploy backup from the Human's 2026-09-29 "both" decision (in-volume copy by the migration + an
    off-box copy over `railway ssh`; sha256 matches the container, integrity ok, 778 listings, no G15.3
    marker); see design doc §11. **Second incident:** the live end-to-end reviewer wrote one listing into
    PRODUCTION - #778 "186 Ocean Avenue #APT", 2026-09-29 20:31:19 UTC - when a fresh-profile copy of the
    1.2.0 extension fell back to its built-in hub endpoint while replaying the archived July capture
    `raw-00441` (the hub had no token yet). Real data, but it entered as a fresh find. Human decision:
    retire it as a data-hygiene rejection (status + reason + `decision_log`) without `apply_feedback`, so
    no preference weight moves; the row stays (I6). Lesson: reviewer prompts must forbid any request to
    the hub host, not only `railway` commands. Design doc §7.2.
  - *Deployed (2026-10-01):* `main` = `0b5fbea` (code), uploaded from a clean worktree with the access
    token set first (`--skip-deploys`). First start: in-volume backup, 120 listings gained data, 12 re-linked
    off fake units, 778 re-scored; smoke test green (Alyssa's pages open, maker tools and `/export` locked,
    untokened captures refused). Retiring #778 is pending: the lead agent's remote write was refused by
    the session's safety classifier, so the Human runs it (design doc §7.2).

---

### G16 — Unit identity: one key per apartment, newest wins per field, history kept

- **Generation ID:** G16
- **Parent version(s):** G15.3 (`cee1da6`) → lineage `…→G15→G15.3→G16`. Built 2026-10-01 in a temporary
  worktree; **committed `f91caab` on 2026-10-05** on `feat/g16-unit-identity`, at the Human's instruction.
- **Child variants:** none competing. **Open / complement**, no tournament (§5 v1.3): the pieces fix one
  data layer and accumulate on one spine. The design was reviewed as a Claude Docs page, "Nest Data Model
  Review" (private; the Human holds the link), with diagrams of the tables, the capture flow and the
  duplicate ladder; the Human approved all eight decisions there. Record: `evolution/G16-unit-identity.md`.
- **Mutation description (§5 data + domain; M7 additive schema, M3 capture, M5 two pages):**
  - *Identity (`normalize.py`, `data_foundation.py`).* `address_key = '<identity address>|<locality>'`,
    empty when either part is unknown; the integer id stays the primary key. `identity_address` collapses
    unit words and ordinals; `canonical_address` is unchanged because the DHCR dataset is keyed on it.
    `locality` reads an address slug, else the neighborhood, and is `''` (never a guess) when unknown. A
    listing with no unit number gets its own provisional unit (`~<listing id>`), never the building's
    shared blank unit.
  - *Schema (additive only):* `buildings.locality` / `address_key` (partial unique index over live rows) /
    `merged_into`, `units.provisional` / `merged_into`, `listings.se_listing_id`, new tables
    `building_aliases` and `listing_observations`. The G15.3 code runs on a G16 database.
  - *Capture:* a row is matched by URL, then by StreetEasy listing ID. Every live capture stamps seen times
    and writes one observation row (held rent, an unapplied card price as `seen_rent`, old → new values).
    **Newest wins by source strength** for market fields (rent, no-fee, fees, deposit); a search card may
    replace only a rent a search card set. Physical facts (beds, size, baths, floor, stabilization) are
    fill-only; a newer disagreeing value goes to `attributes.conflicts` and is shown.
  - *Duplicates (`domain/dedup.py`):* a ladder — same listing ID → one ad (the only automatic fold); a
    different locality or a different known unit → different; same unit in the same building → one
    apartment, newest leads; everything else (relist, cross-post, twin units) is a **suggestion a person
    confirms**. Every pair is judged before anything folds; a fold never holds two known-different listings.
  - *Pages:* an evidence table per pair on the Duplicates page; "How this listing changed" on the detail page.
  - *One-time migration* (`run_g16_migration`, marker `g16_unit_identity`): a safety backup first, one
    transaction, a `dry_run` mode; the 16 not-a-listing rows retired the Human's G15.3 way (status
    `rejected` + a `reject` event + `decision_log`, no `apply_feedback`, so no preference weight moves).
- **Mode:** Open / complement. North Star v1.4, no amendment. **Boundary:** the scorer is untouched; a fit
  moves only where a newer rent replaced an older one.
- **Scores (§4):** Gate **PASS**.
  - *I2:* nothing possibly real is hidden. Without a unit number only a shared StreetEasy listing ID folds
    on its own, and a fold is presentation only (every member is still listed under its card). A
    disagreeing physical fact is shown as a conflict, never overwritten.
  - *I6:* nothing deleted. Merged buildings and units keep their rows (`merged_into`), price history is
    copied rather than moved, the emptied blank units are kept, the junk rows are retired by status.
  - *I7:* the eight design decisions are the Human's; every non-ID match waits for a person.
  - No numeric tournament total (there was no tournament).
- **Measured (fresh copy of the local DB, 649 listings, 2026-10-01; design doc §4):**
  - Seen times seeded 150; listing IDs filled 165.
  - Buildings keyed 410; split buildings merged 8.
  - 43 listings moved off shared blank units (17 history rows copied, 0 unattributable).
  - Unlinked listings linked 150 (0 left); not-a-listing rows retired 16; backfill observations 633.
  - Folds / medium / low suggestions **4 / 6 / 107** (before: 4 / 60 / 107).
  - Every active listing still displayed (633 in 628 rows); `integrity_check` ok, 0 foreign-key violations.
  - The four cases named in the review landed as predicted (relist, twin units, cross-post, and "two
    apartments; a person decides" for two ads posted together at $1,550 and $1,730).
- **Review:** one independent adversarial reviewer (no network, scratch databases only) reproduced **10
  findings — 1 high, 1 medium-high, 4 medium, 1 low-medium, 3 low** — all closed, each with a regression
  test that fails on the unfixed path. The high one: a listing of unknown locality bridged "100 Broadway #2"
  in Manhattan and in Brooklyn into one fold (fix: a same-unit fold needs the same building, and pairs are
  judged before folding). Full table in the design doc §6.
- **Tests:** `tests/test_g16.py` **32**. Full suite **577 passed, 5 skipped** (baseline 545).
- **Selection result:** **survived.** Applied to the local `data/nest.db` on 2026-10-01 (its
  `decision_log` migration entry, 21:39 UTC, matches the counts above; backups `data/nest.db.pre-g16.bak`
  and `data/backups/nest.pre-g16-20261001-213908.db`). Landed on `main` and deployed with G17 and G18 on
  2026-10-08 — see the landing note after G18.
- **Fossil status:** living. No variant lost, so no fossil.
- **Dependencies / cost:** no new dependency; additive schema only; $0 (no outbound call).
- **Left open at ship (design doc §6–§7):**
  - Whether a search card can show a net-effective price where the detail page shows the gross rent; if
    so, card-over-card newest-wins could flip between the two (a detail-set rent is never replaced).
  - `recommend.py`'s "new this week" boost reads `listing.first_seen_at`, which the `Listing` dataclass never
    carries, so the boost **has never fired**; fixing it would change Top Picks, which G16 does not touch.
  - Locality coverage is a hand-kept name list; a new area resolves to unknown (which never merges by key).
- **Human notes:**
  - *Origin (2026-10-01):* after capturing again into a local instance, the Human asked that apartments stop
    repeating: "use the address (including the unit number) as each entity's key, and for repeats take the
    newest"; for same-address rows with no unit number, compare capture time, price, size and the like.
  - *The eight decisions (2026-10-01):* the key = canonical address + unit + locality; only a shared listing
    ID merges on its own; relist = seen times do not overlap and rent within 15%; cross-post = live together,
    different brokers, rent within 3.5%; newest wins for market fields, physical conflicts shown; retire the
    16 junk rows by status; local first, production in a separate approval; ship as G16, not a G15.x patch.
- **Next-generation recommendation:** *as recorded at build:* land on `main`, then production in a separate
  approval. *What actually came next* was G17, from a new need (Alyssa's budget), not from this list.

---

### G17 — Several databases: one global active dataset, chosen in the app

- **Generation ID:** G17
- **Parent version(s):** G16 (`f91caab`) → lineage `…→G15.3→G16→G17`. Branch `feat/g17-multi-database`:
  feature `08a455f`, then three review rounds `963a685` → `f4dbb5a` → **`b207097`** (all 2026-10-05).
- **Child variants:** none competing. **Open / complement**, one new capability on one spine, no tournament
  (§5 v1.3). Design + record: `evolution/G17-multi-database.md` (§1–§5 the approved design, kept as
  approved; §6–§10 the record).
- **Mutation description (§5 data + UX; M7 storage, M5, M3 capture):**
  - *Storage:* a registry `data/databases.json` (`[{id, label, file, …}]` + `active`); new databases under
    `data/databases/`; `nest.db` becomes the archive **in place** (no copy, no move). No registry = one
    database, exactly the old behaviour; `NEST_DB_PATH` pins one database and turns switching off (tests,
    demos). Photos, the DHCR dataset, backups and keys stay shared.
  - *One choke point:* `db.connect()` resolves `db.active_path()`; `pinned()` fixes the database per request
    (`pin_dataset` middleware) and per vision job, so a request in flight finishes where it started.
  - *Lifecycle:* create (preferences + settings copied from the active database, per-database markers and
    cursors never copied), rename, switch (job guard + the G15.3/G16 migrations with dataset-named backups +
    a `decision_log` entry in **both** databases), and one-click "Archive and start new". **No delete path.**
  - *Id hygiene:* the `listings` / `suggestions` / `listing_media` sequences of a dataset that becomes active
    are raised to at least 1,000 above every other dataset's highest id, so ids never meet across datasets
    (they climb ~1,000 per switch, as designed).
  - *Stale-page safety:* every page stamps its writes with its dataset (`?_ds=` / `X-Nest-Dataset`); a write
    from another dataset's page gets **409 "reload"**; a listing outside the active dataset gets a 404 page
    that says so. A route inventory test fails when a new write route is neither guarded nor exempted by name.
  - *Captures:* the `/capture` response names the dataset; extension **1.3.0** shows it in the toast (1.2.0
    keeps working and ignores the field); the bookmarklet and Save-As import name it too.
  - *Pages:* Preferences → **Datasets** (open to Alyssa); a "Dataset: <label>" chip in the top navigation
    on every page; Costs per dataset + total; Sync names its target. Hub sync pauses when the hub serves
    another (or an unnamed) dataset until a person follows it. The Google daily cap is summed over datasets.
  - *Runbook:* `docs/OPERATIONS.md` §9 (first use, rollback).
- **Mode:** Open / complement. North Star v1.4, no amendment. **Boundary:** no scoring change.
- **Scores (§4):** Gate **PASS**.
  - *I6:* none of the July–October listings (677 when archived) is deleted — they become an archive in
    place; there is no delete action, only relabelling; every lifecycle step takes a safety backup.
  - *I2:* every page says which dataset it shows; a page from another dataset cannot write into the active
    one; a missing or unreadable registry falls back to `nest.db` with a warning banner, and a moved
    registry is reported rather than silently replaced.
  - *I7:* every switch is logged in both databases with who switched (the maker or a visitor).
  - *I3:* no new outbound call. *I8:* English.
  - No numeric tournament total (there was no tournament).
- **Review:** the Human asked for **more adversarial self-testing than usual**. Three rounds, 60 findings
  closed, each with a regression test (`test_g17_review.py`, `test_g17_round2.py`, `test_g17_round3.py`):

  | Round | Agents | Raised / survived two verifiers | Fixed | Highest |
  | --- | --- | --- | --- | --- |
  | 1 (concurrency, data safety, security, integration, UX, tests) | 103 | 48 / 47 | 20 | high: a page left open across a switch could reject a different apartment (ids restarted at 1) |
  | 2 (mutation-check of round 1, regressions, real browser, real-data rehearsal + rollback) | 84 | 39 / 38 | 20 | 5 medium: a stale Datasets page could archive the wrong dataset; `form.submit()` skipped the stamp |
  | 3 (closing pass) | 50 | 23 / 23 | 20 | all low; round 3's 18 fixes mutation-checked, 18/18 killed |

  One more race closed while testing round 3: a vision job queued behind an archive could start between the
  archive's create and its activation; a job now never starts while a switch or archive is under way.
- **Tests:** **703 passed, 5 skipped** (G16 baseline 577; G17 adds 126).
- **Selection result:** **survived.** Applied locally on 2026-10-05 at 20:52 UTC (the `decision_log` of both
  databases records it): `nest.db` relabelled **"Archive · Jul–Oct 2026"** (677 listings); a new **"Working
  · from Oct 2026"** created with 12 preferences and 27 settings copied, and made active. Backups
  `data/nest.db.pre-g17-apply-20261005-165230.bak` and the archive's own safety backup. Landed on `main` and
  deployed with G16 and G18 on 2026-10-08 — see the landing note after G18.
- **Fossil status:** living. The Human's rejected option — a **read-only archive** — is recorded here as a
  design fossil: they chose labels only, every database writable, roles swappable (R4).
- **Dependencies / cost:** no new dependency; $0. Extension 1.3.0 (a reload of the unpacked extension).
- **Left out deliberately (design doc §9):** sharing vision readings across datasets (a listing captured
  again into a new dataset is analysed again, a cost); a delete action (I6); real-browser runs of extension
  1.3.0 and of the 1.2.0 Alyssa still has installed (node harness only); `sources/paste.py` raises
  OverflowError on a 400-digit "bed" count (found in round 3, older than G17).
- **Observed after ship (recorder, read-only, from the local `decision_log` and registry):** on
  **2026-10-06 at 15:00:59 UTC** "Archive and start new" was pressed on the working dataset — it was
  relabelled **"Archive · until Oct 2026"** and an empty **"Working · from Oct 2026 (2)"** was created and
  made active — and **6 seconds later** the active dataset was switched back. The rename was not undone. So
  on 2026-10-09 the dataset Nest uses and captures land in (109 listings, the G18 working set) carries an
  **archive label**, and the empty third dataset remains. The log says "the local user" and not who. Nothing
  is wrong with the data; the label now misdescribes the active dataset on every page's chip (an I2
  presentation issue), and the one-click archive has no confirmation step. **For the Human:** relabel, and
  whether "Archive and start new" should ask first.
- **Human notes (2026-10-05):**
  - *Origin:* Alyssa's budget may have changed, so the 649 listings captured July–October under the old
    criteria may no longer be useful; they must not be deleted. Archive them, start fresh, choose in the app.
  - *Decisions (questionnaire):* ONE global active database (a switch changes it for everyone); captures
    write into the active database and the toast names it; "archive" / "working" are labels only; Alyssa can
    switch too; the navigation always shows the active name; a new database copies preferences + settings,
    then the Human edits the budget.
  - *Left open at ship (design doc §10):* before a production deploy, decide whether anonymous switching on
    the public hub needs the token or a rate limit, and check disk headroom for archive backups. The first is
    not recorded as decided. On production today there is one database, and creating a second needs the
    token (§3.4), so a visitor has nothing to switch to; the question returns if a second dataset is ever
    made there.
- **Next-generation recommendation:** *as recorded:* land, then production in a separate approval. *What
  actually came next* was G18, from the Human's 2026-10-06 observation that the Notes already state what
  the scorer reads as unknown.

---

### G18 — Read the listing: grounded evidence from the description into the scored fields

- **Generation ID:** G18
- **Parent version(s):** G17 (`b207097`) → lineage `…→G16→G17→G18`. Branch `feat/g18-note-evidence`: 14
  code commits on `b207097` (S2 `e7c15d0` … V6 `7ce345f`, 2026-10-07/08), then the record **`ca9739f`**.
  Built in a separate worktree; every development run pinned to scratch copies, never `data/`.
- **Child variants:** none competing. **Open / complement**, one new capability on the spine, no tournament
  (§5 v1.3). The extraction *method* was a substitute choice (rules vs. LLM vs. hybrid) that the Human
  **picked directly** in a questionnaire (D1: hybrid) instead of running a tournament — recorded as such, no
  scores invented. Design + record: `evolution/G18-note-evidence.md` (local Chinese companion, gitignored).
- **Mutation description (§5 data + domain; M3, M4, M5; brain-adjacent, the scorer untouched):**
  - *The rule half, $0* (`enrichment/note_evidence.py`, stdlib only): a specified segmenter, a per-target
    lexicon (positive / negative / hedge / scope / false-friend cues), a polarity guard, typed coercion.
    Targets: elevator + floor, laundry, subway, broker / application fee, deposit, cats, natural light,
    dishwasher, rent-stabilized, bedroom window, ground floor on a busy street; utilities and other move-in
    fees for display only.
  - *The LLM half* (`note_llm.py`, `note_jobs.py`): `gpt-5-mini` through the `sources/llm.py` choke point,
    six gates, a cache on `(text_hash, PROMPT_VERSION, model)`, a durable per-row state, a background job
    after each live detail capture (≤ 4,000 characters, ≤ 50 per day per dataset) and a confirmed maker
    button. **Never** on deploy, start-up, dataset switch, backfill or sync (tested: zero calls).
  - *The reconciler (D1):* rule and LLM agree → adopted; they disagree → a recorded conflict, **neither
    adopted**; a deal-breaker inference (the bedroom window) needs the rule reading.
  - *The write path* (`data_foundation.apply_note_evidence`): fills only with a verbatim quote; a more
    specific Note may upgrade a *derived* value (old value kept); a real contradiction keeps the existing
    value and shows a conflict; a compare-and-swap write; a **human value always wins in every writer**
    (G15.3 derivation, G16 capture merges and search-card merges gained the same guard).
  - *Subway from coordinates* (`enrichment/mta.py` + a vendored 475-station MTA table, checksum pinned):
    the G15.3 walk rule, a one-mile and a five-borough guard.
  - *Two domain-rule corrections, both I2 fixes the Human approved:* `is_high_walkup` is tri-state — the
    high walk-up deal-breaker no longer reads "Clear" when nothing is known (it did on 79/80 working and
    634/677 archive listings); NYC-law flags fire only inside the five boroughs (29% of archive descriptions
    are New Jersey, where a 1.5-month deposit is lawful).
  - *Negation-aware intake* (`sources/intake_reader.py`, used by `paste.py`, `streeteasy.py`, `capture.py`):
    "No elevator" no longer reads as an elevator, "not rent stabilized" no longer as stabilized.
  - *What Alyssa sees:* the evidence ("from the listing text: '…'") on the breakdown, chips, Top Picks and
    Compare; a "What we read in the description" panel with highlighted spans; a correction control (yes /
    no / unknown) on every read fact, logged and undoable. Routes `/develop/notes` (+ `read`, `stop`,
    `status`, locked) and `POST /listings/{id}/facts` (+ `undo`, public, same-origin checked).
  - *Versions and rollback:* `RULES_VERSION = 4` (a bump re-runs the one-time pass and re-gates cached LLM
    output at $0), `PROMPT_VERSION = 1` (a bump never re-reads on its own);
    `scripts/retract_note_evidence.py` (dry run by default) and the `note_evidence_llm` switch.
- **Mode:** Open / complement. North Star v1.4 + `DATA_COLLECTION_NORTH_STAR.md`, no amendment.
  **Boundary:** `shrink_fit`, `MIN_COVERAGE`, `MIN_CONFIDENT` and the preference specs are unchanged; a fit
  moves only because stored evidence now reaches a dimension that read unknown. **Vision still does not
  score** (INV-1/INV-2 untouched — this generation reads text only).
- **Scores (§4):** Gate **PASS**.
  - *I2:* every value carries a verbatim quote from the listing's own text; a missing mention stays
    unknown, never "no"; explicit negatives count (D2); the high walk-up "Clear" over-claim is gone; a
    keyless Nest says "AI reading not available here" rather than promising a pending read.
  - *I3:* every LLM attempt, failed ones included, is logged and ledgered; spend is bounded per day.
  - *I5:* the quote is shown next to the value on every surface that shows the value.
  - *I6:* `decision_log` is the one history of every fill, upgrade, retraction and correction; rollback is a
    logged retraction, not a file restore.
  - *I7:* a value Alyssa sets is never refilled by any writer.
  - *Measured fidelity — the gold set (D17, D22; real set local in `data_test/g18/`, never committed;
    held-out sealed until the lexicon froze at `2e6b51b`, seed 18):* held-out precision **rules 97.4%
    (38/39), hybrid 100% (41/41)**, recall 88.4% / 95.3%; dev rules and hybrid 100%. Zero wrong values on
    walk-up/elevator, laundry, cats and floor in every mode. The one held-out rule error (A431's application
    fee) was recorded, not tuned; the hybrid turns it into a conflict.
  - No numeric tournament total (there was no tournament).
- **Review:**
  - *Of the plan (2026-10-06, design doc Appendix A):* five independent lenses, each finding attacked by a
    separate skeptic — **75 findings: 42 confirmed, 32 partly confirmed, 1 refuted**; all 74 upheld were
    folded into the design (among them: the human lock lived only in G18 and other writers would have
    refilled her corrections; 29% New Jersey; a gold set that leaked into rule design).
  - *Of the build:* the Human asked for a **light** check ("enough to confirm it runs") instead of D19's
    until-dry rounds. It ran as verification stages on scratch copies: INTEGRATE, V1 (the spot-check rulings,
    lexicon frozen), V2 (hybrid gate), **V3 a rehearsal with real LLM readings** — LLM-only values written to
    scored fields were right **7 of 14**; the worst finding, all 6 LLM-only bedroom windows wrong, each a false
    "Clear" on the no-window deal-breaker — **V4 a light review** (20 listings spot-read, 0 wrong facts; one
    must-fix: negation *after* the cue), then fixes V5 (`c5b95fe`, `0412c5c`, mutation checks 16/16) and V6
    (`7ce345f`, RULES_VERSION 4, mutation checks 10/10). After V6, **LLM-only values written: 7 of 7 right.**
  - *Left open by design:* utilities strings (unscored); an LLM dissent can turn a right rule reading into
    unknown (#71 laundry — D1's recall cost); two pre-existing items outside G18.
- **Tests:** baseline 708 on `b207097` → **1,394 passed, 5 skipped, 0 failed** on `7ce345f` (286 s). G18
  adds **691** tests in seven files (`test_g18_rules.py` 447 with 259 committed synthetic cases,
  `test_g18_domain.py` 89, `test_g18_ui.py` 45, `test_g18_mta.py` 38, `test_g18_apply.py` 36,
  `test_g18_llm.py` 26, `test_g18_gold.py` 10). No pre-G18 assertion weakened. Pins: rules, gold rules,
  gold hybrid, prompt and the MTA checksum. `test_g18_gold.py` **fails** without the private gold set
  (`NEST_SKIP_PRIVATE_GOLD=1` elsewhere). *Recorder's own run* (2026-10-09, `main` = `ca9739f`, the main
  tree): **1,399 passed, 0 failed, 0 skipped** (596 s, the same deprecation warning) — the five the build
  worktree skipped for lack of on-disk captures ran and passed here.
- **Measured — the real run (2026-10-08 06:20–06:34 UTC, after the commit; `decision_log` + `api_usage` of the
  local databases):**
  - *Working (109 listings):* **19 listings gained or changed data**; LLM read all 13 descriptions.
  - *Archive (677):* **194 listings changed**; LLM read 117 descriptions; 9 commercial ads skipped.
  - Both match the rehearsal exactly. Rehearsal detail (design doc §4): #4013 ("6th floor walk up. No
    elevator.") is now **blocked** with the quote on the deal-breaker line; #4070 drops from 86.7 "Strong"
    to 50.4 "Fair" (laundry "1.5 blocks away") and leaves Top Picks; #4071 becomes Top Pick #4 with "confidence
    includes an inferred fact: cats, from 'pet friendly'"; archive 184 score changes (20 thin → confident), 90
    subway fills, red-flag listings 7 → 7 (no NYC flag on New Jersey fees). "Could not verify" now reads on
    the high walk-up for 103 of 109 working and 621 of 677 archive listings — the honest state of the data.
  - **LLM spend ≈ $0.44 of the Human's $20 budget**, 0 failed calls: gold evaluation $0.0910 (65 calls),
    rehearsal $0.1745 (133), real run $0.1742 (130: archive 117 at $0.1541, working 13 at $0.0201). An
    ESTIMATE at the price table.
- **Selection result:** **survived** — and became the local `main` at the Human's word ("make it local
  main"); landed, pushed and deployed with G16 and G17 on 2026-10-08 (the landing note below).
- **Fossil status:** living. Recorded design fossils: the first draft's 74 upheld plan findings (Appendix A,
  what the draft got wrong); the LLM-only bedroom-window adoption (rehearsal R1, replaced by
  "confirmation only"). No branch fossil.
- **Dependencies / cost:** no new package; a vendored MTA table (source, date, licence and sha256 in its
  header). LLM ≈ $0.005 per future detail capture, capped at 50 automatic reads per day per dataset.
- **Human notes:**
  - *Origin (2026-10-06):* many scored dimensions still read unknown — elevator, subway, laundry — although
    the listing's Note often states them; the system stored the Note and never read it.
  - *Decisions D1–D24 (questionnaires, 2026-10-06):* hybrid extraction with conflicts adopting neither (D1);
    stated negatives count (D2); full weight with the source shown (D3); "bright" / "sunny" count for light
    (D4); "pet friendly" → cats, labelled inferred (D6); laundry "nearby" → none (D7); a Note's "rent
    stabilized" scored as "listing says — verify with DHCR" (D8); fix the high walk-up bug (D13); a correction
    control (D14); NYC-law flags only in the five boroughs (D21); the real gold set stays local (D22). Full
    table in the design doc §2.
  - *Spot-check (2026-10-07, 20 items, one overturn per batch):* **D25** — a text floor that conflicts with a
    `3A`-style unit is unknown; **D26** — several application-type fees → their sum.
  - *Approval (2026-10-07):* a **$20** LLM budget, a light build check, and "make it the local `main`".
  - *After the build (2026-10-08):* New Jersey listings **stay in Top Picks** (the archive's Top Picks #1 and
    #3 are Jersey City; rehearsal R8 had raised it as a scope question, not a defect).
- **Open for the Human (design doc §10, as of this record):** the D15 audit report (whether to correct any
  old value written without provenance); whether a weight change made on a later-retracted reading should be
  reverted; production's **177 descriptions not yet LLM-read** (the locked maker button, ≈ $0.25).
- **Next-generation recommendation:**
  - **Capture depth is now the binding constraint.** 72 of the 80 working listings G18 planned on had no
    description — search-card stubs — and the Notes cannot move them until their detail pages are captured
    (the Human's `tools/link-opener`, untracked in the tree today). G18 makes each such capture count at once.
  - Then the standing arc: vision/transit into the fit's coverage via the G8 eval harness, then preference
    elicitation (M2). Deliberately left for later: room shares and other listing-type gaps, merging
    `subway_graph`'s commute table with the MTA table, sharing vision readings across datasets.

---

> **Landing and deploy — G16 + G17 + G18 together (2026-10-08).** The three generations stack on one line
> (`cee1da6 → f91caab → b207097 → ca9739f`), so they landed as one.
> - **`main` fast-forwarded to `ca9739f`** and was pushed to GitHub with the three feature branches; the
>   recorder confirmed on 2026-10-09 that `origin/main` = `main` = `feat/g18-note-evidence` = `ca9739f`,
>   `origin/feat/g16-unit-identity` = `f91caab`, `origin/feat/g17-multi-database` = `b207097`.
> - **Production:** `railway up` from a clean detached worktree of `main`. Railway deployment
>   **`ba869965` — SUCCESS, 2026-10-08 15:11 UTC** (verified by the recorder in Railway's deployment list; it
>   replaced the G15.3 deployment `c29582e6`). Its log shows a ~20 s start-up, then 200s on
>   `/`, `/top-picks`, `/map`, `/compare`, `/preferences`, `/fossils`, `/welcome`, a listing page and
>   `/memory`, and a 401 on `/develop/memory` (the G15.3 token lock holds).
> - **Reported by the deploy session (the start-up passes log to `decision_log`, not to stdout, so the
>   recorder did not re-read them):** G16 keyed 415 buildings and linked 274 listings; the G18 pass (rules +
>   MTA, $0) gave 204 listings data. In-volume backups `/data/backups/nest.pre-g16-20261008-151235.db` and
>   `nest.pre-g18-20261008-151239.db`; an off-box copy of the pre-deploy production DB at
>   `data/backups/nest.prod-pre-g18.20261008.db` (86.9 MB, 778 listings; present locally). To make room on the
>   volume the G15.3 in-volume backup was copied off-box (`data/backups/nest.prod-volume-pre-g15.3-20261001-
>   155319.db`, present locally) and deleted from the volume by the Human.
> - **Not verified by the recorder:** that the deployed tree is byte-identical to `ca9739f` (`railway up`
>   carries no commit). G17's start-up creates no registry (`databases.startup`), so production runs as one
>   database unless someone with the token has created a second; the recorder did not inspect the volume.
> - **Rollback:** G18 — `scripts/retract_note_evidence.py` (+ `--method llm`) and the `note_evidence_llm`
>   switch, keeping every capture; G17 — `docs/OPERATIONS.md` §9; G16 — additive schema, the previous code
>   runs on a migrated database. The backups above are a last resort: restoring one drops every capture made
>   after it.
> - **Ops follow-ups (not lineage; for the ops niche):** the deploy session reported Railway's warning that
>   `railway.toml` config-as-code is deprecated and works until **2026-12-01** (`railway config migrate`);
>   the recorder found that `docs/OPERATIONS.md` §9 still says "G17 is not deployed there".
