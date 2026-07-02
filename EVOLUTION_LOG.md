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
