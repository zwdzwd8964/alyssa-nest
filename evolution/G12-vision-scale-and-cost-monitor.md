# G12 — Mine the whole photo library (cost-controlled vision at scale) + an API spend monitor

**Evolution guidance (pre-implementation spec) for Nest's main program.** In the
[EVOLUTION_LOG.md](../EVOLUTION_LOG.md) §7 discipline; fill the G12 entry (skeleton at the end) on ship.
**Continues "supply before demand":** G10 built a vision *engine* (+ 3–4 Lab finalists); G12 **runs it
across the whole library, cheaply**, and adds the **spend visibility** that a metered, LLM-heavy system
now needs. Roadmap in §9.

- **Generation ID:** G12
- **Parent version:** G11 (welcome + fit calibration) → committed lineage `…→G9→G9.1→G10→G10.1→G11`.
- **Mode:** **Open** — a build-out (batch processing at scale + a monitoring subsystem), not a tournament.
  The vision **engine was already chosen by the G10 tournament**; the director picks which finalist to run
  (they're close). The pre-filter is a well-defined heuristic (§1), built directly.
- **Layers (§3):** **M3** (batch vision mining + the cheap pre-filter) · **M7** (the vision store already
  exists from G10; add an append-only **API-usage ledger**) · **M5** (a Develop **cost dashboard**) · **M8**
  (no heavy new dep — the pre-filter is a lightweight perceptual hash reusing the G9.x image lib).
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4** + [DATA_COLLECTION_NORTH_STAR.md](../DATA_COLLECTION_NORTH_STAR.md)
  (images §5 personal-use).
- **Director's vision (2026-07-06):** the next gens = a smarter recommendation system, and that still needs
  a **stronger data foundation** — the description info mineable from photos is important (big workload).
  So **process as much of the existing photo library as possible**, but **not every photo is worth
  analyzing** → **pre-filter first, then run GPT-5 Vision on the survivors** (cost control). Also: **record
  API usage across every step (LLM analysis, Google API, others) and roughly how much money was spent** — a
  simple Develop dashboard / monitor.
- **Director's G12 decisions:** pre-filter = **cheap heuristics** (perceptual dedup + cap-N + drop
  low-info; no new dep); per-listing cap = **up to K diverse photos** (K a tunable setting); cost monitor =
  **estimated $ + token usage** (capture usage × published prices; label "estimate"; cover LLM + vision +
  Google).

---

## 0. Binding principles

- **I2 (honesty), two edges here:**
  - **The pre-filter saves cost, it does not hide information.** It must be **coverage-aware** — never drop
    the *only* photo of a room, or the single shot that shows a red flag (mold, tiny room, air-shaft view).
    And it is transparent: a listing's profile records "**analyzed K of N photos**", so a thin analysis is
    visible, not silently passed off as complete.
  - **Cost figures are ESTIMATES.** The dashboard's dollars are computed from recorded token/call usage ×
    published prices — **labelled "estimated", not the provider's actual bill.** Never present an estimate
    as the real charge.
- **I3 (v1.4 transparency floor) — extended, not weakened.** Every outbound call is already logged; G12
  makes the *spend* auditable in one place, which is squarely in the floor's spirit. The usage ledger is
  append-only (I6).
- **The G10 boundary holds.** Vision output still is **not wired into scoring/ranking** (that's a later
  brain gen). G12 enriches the store; it does not change how listings rank.
- **The hard boundary holds.** Analyze the **local photo archive only** (`data/media/` + `source_url` CDN
  fallback) — no scraping, no re-visiting StreetEasy.

No amendment needed.

---

## 1. Track A — Cost-controlled batch vision over the whole library (M3)

The batch infra mostly exists: G10.1's `nest/vision/jobs.py` (single-flight background runner, cancel,
progress, spend-confirm) + the image-hash cache (an already-analyzed image is skipped). G12 adds the
**pre-filter**, **scale/resumability**, and the **per-listing cap**.

### 1.1 The cheap pre-filter (local, no GPT-5, no heavy dep)
For each listing's `variant='gallery'` photos (skip `variant='past'` per G9.1):
1. **Perceptual near-dedup** — a lightweight perceptual hash (dHash / aHash via the image lib the G9.x
   download pipeline already uses; a small local implementation, not a new heavy dep). Group photos within
   a small Hamming distance → **near-identical shots collapse to one** (StreetEasy listings carry many
   near-duplicate angles — this is the biggest single saving).
2. **Diversity select up to K** — from the deduped set, greedily pick the **K most visually different**
   photos (farthest-point sampling over the hashes) — K a tunable setting (default ~6–8). Because different
   rooms hash far apart, this **naturally keeps coverage** (kitchen, bath, bedroom, living all look
   different → all tend to survive).
3. **Drop obvious low-info (best-effort, heuristic)** — very small/blank/low-variance images; likely floor
   plans (already parsed structurally in G9) and logos where cheaply detectable. This is imperfect without
   vision, so it is conservative — **when in doubt, keep** (coverage-first, §0).
4. **Coverage guard** — never reduce a listing below "at least one photo if it has any"; record `analyzed K
   of N`.

The survivors go to the vision engine; everything else is skipped (and logged as skipped, so the count is
honest). Net effect: cost scales with *informative* photos, not raw photo count.

### 1.2 The scaled run
- Run the **director's chosen G10 vision finalist** over the pre-filtered set via `nest/vision/jobs.py`
  (background, cancellable, resumable). **Cache-first** (image-hash) so re-runs and already-done photos cost
  nothing; a corpus run can be stopped and resumed without re-paying.
- **Spend-confirm before a run** (G10.1 already has this) — now showing the **post-pre-filter** count:
  "N listings → M survivor photos (of P total) ≈ $X estimated" (ties into Track B's pricing).
- Store grounded per-image vision features (the G10 store) + roll up to the **listing visual profile** with
  the honest `analyzed K of N` coverage note. Boundary held: not wired to scoring.

---

## 2. Track B — API usage & spend monitor (Develop) (M7 + M5)

Everything already logs to `decision_log` (`outbound_geo` / `outbound_llm` / `outbound_vision`). G12 turns
that into real spend visibility.

### 2.1 Capture usage at every choke-point
Extend the three outbound choke-points — `nest/sources/llm.py`, `nest/sources/routing.py` (Google),
`nest/vision/provider.py` — to record, per call, into an **append-only `api_usage` ledger** (new M7 table;
or enrich the `decision_log` payload — dev chat's call, a dedicated table aggregates cleaner):
`provider` · `step/kind` (llm-enrich / vision-analyze / geocode / matrix / directions) · `model` ·
`tokens_in` / `tokens_out` (from the API response `usage`) · `images` (for vision) · `google_calls` ·
`estimated_cost` · `created_at` · optional `generation`/context. **Every call is captured** (a failed call
that still cost is captured too, per the send-time logging discipline).

### 2.2 A pricing table (one place, labelled estimate)
A maintainable `PRICING` map (config/settings) — `$/1K input tok`, `$/1K output tok` per model; `$/call`
per Google endpoint. Prices change, so keep it in ONE place with a "last updated" note. `estimated_cost` =
usage × this table. **Clearly an estimate.**

### 2.3 The Develop dashboard
A `/develop/costs` (or a **Costs** tab) page aggregating the ledger:
- **Total estimated spend** (big, labelled "estimated — actual bill is on the provider").
- **By provider** (OpenAI-LLM / OpenAI-vision / Google-maps) and **by step**.
- **By day** (and optionally by generation) — a small time series so a spike is visible.
- **Call counts + token totals**; the most expensive steps surfaced.
- Optional: a **soft budget line / alert threshold** the director can set (info only, never blocks).
- Honesty (I2/I5): "estimated" label everywhere; the ledger is append-only + auditable (I6); links to the
  existing `/memory` outbound audit for the raw calls.

---

## 3. Gate check
| Principle | Requirement |
|---|---|
| **I2 Honesty** | Pre-filter coverage-aware (never drops a room's only / a red-flag photo); "analyzed K of N" shown; cost figures labelled **estimated**, never the real bill; vision features still grounded/no-fabrication. |
| **I3 (v1.4 floor)** | Every call logged + now usage-captured; spend made auditable in one place. |
| **I5 Explainability** | The dashboard explains what each cost is (provider/step); the visual profile shows how much of a listing was analyzed. |
| **I6 Append-only** | `api_usage` ledger + vision records additive/immutable; skipped-photo counts recorded; nothing trimmed. |
| **I1 Mission fidelity** | Photos analyzed only to serve her search; no repurposing/redistribution (sub-charter §5). |
| **Boundary held** | Vision still NOT wired to scoring; local archive only (no scraping). |
| **I8 English** | All code / UI / tests English. |

## 4. Tests
- **Pre-filter:** near-duplicate photos collapse (small Hamming distance → one survivor); diversity select
  returns ≤ K and keeps the most-different shots; a listing with 1 photo keeps it; `analyzed K of N` is
  recorded; skipped photos are logged, not silently dropped.
- **Scale/resume:** a corpus run is cancellable and **resumable** (already-analyzed image-hashes skipped →
  zero re-cost); spend-confirm shows the post-pre-filter survivor count.
- **Usage capture:** each choke-point writes an `api_usage` row with tokens/images (mock the clients); a
  failed-but-billed call is still captured; `estimated_cost` = usage × the pricing table.
- **Dashboard:** totals aggregate by provider/step/day; the number is labelled "estimated"; the ledger is
  append-only.
- **Boundary/regression:** scores + ranking unchanged by G12; existing suite green.

## 5. Fossil / rollback
Additive: pre-filter + a batch run + the `api_usage` ledger + a Develop page. Rollback = drop the ledger +
page; the pre-filter is a pure function in front of the existing engine (revert = analyze all survivors).
No listing rows mutated; the G10 boundary is untouched.

## 6. Handoff checklist for the mainline dev chat
1. Read [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + the data sub-charter §5 + this doc. No amendment (§0).
2. **Track A:** build the heuristic pre-filter (perceptual dedup → diversity-select K → conservative
   low-info drop → coverage guard + `analyzed K of N`); wire it in front of the chosen G10 engine via
   `nest/vision/jobs.py`; keep cache-first + resumable + spend-confirm showing survivor counts.
3. **Track B:** capture usage at all three choke-points → an append-only `api_usage` ledger + a one-place
   pricing table (labelled estimate) → a `/develop/costs` dashboard (totals by provider/step/day, counts,
   tokens, optional soft budget line).
4. Hold the boundaries: vision **not** wired to scoring; local archive only; cost = **estimate**.
5. English-only; write §4 tests; keep the suite green. Use the spend-confirm before any real large run.
6. Fill the EVOLUTION_LOG **G12** entry. Nothing merges / no large paid run without the director's approval
   (I7); the director picks which vision finalist runs.

## 7. Roadmap (recorded so the arc stays coherent)
- **G12 (this) — Mine the library + spend visibility.** Cost-controlled batch vision over all photos
  (heuristic pre-filter + K/listing) + an API-usage/cost dashboard. *Feeds the store; does not change
  ranking.*
- **Deferred leaves (still pending):** integrate the vision profile into product surfaces; NYC Open-Data
  enrichment (the empty `rentstab.py`).
- **G13 — Preference elicitation + richer feedback** on the now-rich text+vision data (learn by asking).
- **G14 — Recommendation surface** · **G15+ — the brain (M1/M2)** consuming text + vision + preferences,
  gated by the G8 eval harness (humility test throughout).

## 8. EVOLUTION_LOG G12 entry — skeleton (fill on ship)
```
### G12 — Cost-controlled vision at scale + API spend monitor

- Generation ID: G12
- Parent version(s): G11
- Child variants: none — Open build-out (director picks which G10 vision finalist runs).
- Mutation description: §5 data-intelligence — a cheap heuristic pre-filter (perceptual dedup + K-diverse
  per listing + low-info drop, coverage-aware) in front of the chosen GPT-5-vision engine, run across the
  whole photo library via the G10.1 background runner (cache-first, resumable); + an append-only api_usage
  ledger + pricing table + a Develop /develop/costs dashboard (estimated $ + tokens by provider/step/day).
- Mode: Open. North Star v1.4 + data sub-charter; no amendment (I2 coverage-aware + estimates labelled;
  I3 usage captured; boundary: vision not wired to scoring).
- Scores (§4): Gate PASS — [I2 pre-filter never drops a room's only/red-flag photo + "K of N" shown; costs
  labelled estimate; grounded vision unchanged. I3 usage captured. I6 ledger append-only. I8]. Fitness:
  [photo-derived description coverage lift across the library; cost per listing vs no pre-filter (savings);
  spend now visible].
- Selection result: survived.
- Fossil status: living; pre-filter is a revertible pure stage.
- Dependencies: no heavy new dep (lightweight perceptual hash on the existing image lib). Cost: [$ observed
  from the new dashboard — the whole point].
- Tests: [N] pass. Coverage: [photos analyzed vs total; estimated spend for the run; savings vs analyze-all].
- Human notes: [director: mine the library but pre-filter for cost; K-diverse per listing; estimated $ +
  token dashboard across LLM/vision/Google].
- Next-generation recommendation: integrate vision profile into surfaces + NYC enrichment → G13 preference
  elicitation on text+vision data.
```
