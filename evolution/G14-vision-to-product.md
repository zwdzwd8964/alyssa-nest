# G14 — Connect existing vision data into the product surfaces (honest photo discernment)

> ## ⚠ ERRATUM (2026-07-14, post-ship — corrected here, not rewritten, per I6)
>
> **§2's centrepiece was CUT before ship. This document still describes it as if it shipped.**
>
> §2 specifies a **SOFT reliability-aware relevance-weight model**
> (`weight = NEUTRAL + trust·(anchor − NEUTRAL)`) with anchors "the Human calibrates on the corpus"
> (see also the §10 line calling the weight anchors the Human's Pick). **It does not exist in the
> running product.** With the Human's explicit approval ("cut + disclose"), it was cut on
> `feature/T-003-vision-to-product` before G14 shipped.
>
> **Why it was cut (evidence):**
> - Production runs a **single engine** (`vision_ledger_v1`) whose `room_type` carries **no per-photo
>   confidence** → `trust` had no input, degenerated to a constant (0.5) → the "weight" became a
>   **static category lookup**.
> - **No surface consumed it.** Room ordering is the fixed `INTERIOR` tuple; `other`-muting is an
>   explicit rule; hero selection stayed broker order. `grep room_weight nest/` → only the definition.
> - The independent tester's verdict put it plainly: *"The Human is asked to 'calibrate the §2 anchors'
>   — **calibrating them changes nothing**."* (see `evolution/G14-tester-verdict.md`, finding 1)
>
> **What actually shipped for §2's intent (去伪存真 / interior discernment):** the coverage **hero**
> ("Real interior seen" / "Not clearly shown") + per-photo **room labels + grounded captions** + the
> suppressible coverage **marker**. Discernment is expressed as **honest coverage**, not an active
> weight model. The marker fires on ~0.9% of the corpus, by honest design.
>
> **The gate to reintroduce weights:** a **confidenced / multi-engine** vision setup, so `trust` has a
> real signal behind it. Until then, do not calibrate the anchors — there is nothing on the other end.
>
> *Source: the coder's change request, filed 2026-07-13 because the coder was forbidden to edit this
> document himself. That change request has been folded into this banner and its file removed with the
> rest of the coordination bylaw (preserved on branch `orchestra-dormant`).*

**Architect design doc (ADR + EVOLUTION_LOG §7 discipline).** Written by the architect lane against
**code reality, not memory** — every mechanic below is corrected for what the shipped code actually
produces (§1). The coder implements from this; the tester and the Human gate the landing.

- **Generation ID:** G14
- **Parent version:** G13 (Top Picks + honest score recalibration) → lineage `…→G11→G12→G13`.
- **Mode:** **Open / complement-leaf.** No fit-score change, no new generation of the brain. The coder may
  fan out presentation variants on a branch, but the honesty **mechanics below are fixed by code reality**
  (they are constraints, not design choices). Ties to **NORTH_STAR §4 dim 1 (serves-her-interest)** +
  **dim 3 (honesty & explainability)**; advances **I2 + I5**; deliberately **NOT dim 2 / the learning brain**.
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4** + [DATA_COLLECTION_NORTH_STAR.md](../DATA_COLLECTION_NORTH_STAR.md).
- **Direction (Human, 2026-07-09→11):** connect the Vision Lab's *existing* data into the main product
  surfaces with **photo discernment (去伪存真)** — prioritize the unit's real interior over
  broker-curated marketing photos — **without touching the fit score**. **$0: derive from existing data,
  no GPT-5 re-mine.**
- **Human decisions folded in:** graded **soft** relevance weights + coverage layer (not hard tiers);
  the "去伪存真" marker is **coverage-based, not category-based** (§4); the architect proposes weight
  **anchors** the Human calibrates on the real corpus (§2).

---

## 0. The binding red-line (and the back-door that threatens it)

**Vision must never influence the fit score or the recommendation ranking** (the G10/G13 red-line the
Human has held every generation). G14 surfaces vision as *presentation*, adjacent to the score, never
inside it.

**The concrete governance risk — a back-door found by code-verification:** `nest/recommend.py`
`top_picks` orders eligible listings by `conf_rank` **first** — a HARD stratum reading
`score.metrics['confidence']` ([recommend.py:163-166](../nest/recommend.py#L163)). **Therefore any vision
signal written into `ScoreResult.metrics` (especially `confidence`, `known_dims`, `total`) silently enters
the ranking.** The red-line is enforced by construction only if:

- **INV-1 (namespace):** every vision-derived value lives under `listings.attributes.vision_profile.*`
  (already where `aggregate()` writes it). **Nothing vision touches `ScoreResult.metrics` or `Score`.**
- **INV-2 (guard test extended):** the existing vision→score guard (`tests/test_g10.py:180`, `:194`) is
  **extended to cover `recommend.py`** — assert `top_picks` output order is byte-identical with vs. without
  any `vision_profile` present, and that no `vision_*` key appears in `ScoreResult.metrics`.

This is dim-0 (constitutional gate). A variant that trips it is unfit regardless of how nice the UI looks.

---

## 1. Code reality this designs against (so the coder does NOT re-idealize)

An idealized "clean category → hard weight table" design (the trap all three architect forks + the earlier
brainstorm fell into) **breaks on the real data**. The shipped facts:

- **`room_type` is an enum** (`nest/vision/schema.py:51`, `ROOM_TYPES`), populated ~97.5% (807/828), and
  the coverage fields **`rooms_covered` / `coverage_gaps`** are **already computed** in
  `nest/vision/engines.py::aggregate()` (vs `_EXPECTED_ROOMS`) and stored in `vision_profile` — **read by
  nobody on the product side.** Reusing them is free.
- **`room_type` is the noisiest, only-unconfidenced vision field:** ~42% cross-engine disagreement, ~16%
  interior↔non-interior swaps on the same pixels. → **Weights must be SOFT and reliability-aware; a hard
  1.0/0.1 tier table would silently drop real rooms.**
- **The production engine `vision_ledger_v1` (shipped, the Human's Pick; ~650 rows) emits ZERO
  `view` / `building_common` / `floorplan`.** The biggest non-interior bucket is **`other` (~31%), which is
  often a REAL room** (a studio's kitchen+bed in one frame). → **`other` maps to a MID weight, never a
  low cliff;** the "down-weight the skyline" machinery has almost nothing to act on (hence §4's coverage
  reframe).
- **`parse_status='raw_only'` (~21 rows) = "we could not read this photo."** A **distinct state, EXCLUDED
  from weighting AND coverage arithmetic** — never swept into a low weight (that would fabricate a
  judgment we didn't make — I2).
- **The prefilter poisons any "% interior" denominator:** the K=8 `media_phash` prefilter dropped photos on
  ~25% of listings **before vision ran**. → §4's marker denominator MUST be **available** gallery photos
  (`listing_media`), and the marker is **suppressed when available > analyzed** (we may not blame the
  broker for photos *we* dropped — an I2 inversion).
- **`red_flags` / `appeal` are free-text** (12-value vocab, not enum-enforced); structured signals like
  `windowless_bedroom` do **not** exist. G14 surfaces the free-text red_flags as-is; it does not invent new
  structured flags.
- **Plumbing gap (the one real build):** `repository.gallery_photos` / `app.py::_photos_for` **drop
  `media_id`**, so per-photo vision (`media_vision` rows, keyed by `media_id`) cannot join onto the cards /
  detail. Threading `media_id` through is the **only** genuine code addition; everything else is read-side
  derivation from existing `vision_profile` + `media_vision`.

---

## 2. Discernment model — SOFT relevance weights (display/aggregation only, never ranking)

Weights govern **how the visual profile is composed and how prominently a photo/insight is surfaced** —
they never enter the score (INV-1).

**Reliability-aware softening (the mechanic):** for a photo, `weight = NEUTRAL + trust · (anchor(room_type)
− NEUTRAL)`, with `NEUTRAL = 0.6` and `trust ∈ [0,1]` reflecting label reliability (lower when the label
is empty, or — if a cross-engine label is available — when engines disagree). Given room_type's ~42%
noise, `trust` is modest by default (anchor ≈ 0.5), so the spread is gentle and **no photo collapses to a
0.1 cliff on a single noisy label.**

**Weight ANCHORS — revisable Pick-anchors (architect's initial values; Human calibrates on the 619
corpus):**

| `room_type` | anchor | note |
|---|---|---|
| kitchen / bathroom / bedroom / living_room / dining | **1.0** | the unit's real rooms |
| hallway / interior feature / private outdoor (hers) | **0.8** | still the unit |
| `other` | **0.6** | *often a real room* — MID, never a cliff |
| floorplan *(rarely emitted)* | **0.5** | informative, not "environment" |
| building_common / amenity *(rarely emitted)* | **0.4** | shared, not the unit |
| exterior / view *(rarely emitted)* | **0.3** | carve out a genuine *unit* view as a real attribute |
| `""` (analyzed, has caption, no room label) | **0.6** | neutral — do not cliff |
| `raw_only` | **EXCLUDED** | not a weight — "couldn't read", out of all arithmetic |

These are anchors, not law — they live in one constants block, labelled revisable, and the coder reports a
before/after distribution on the real corpus for the Human's Pick.

---

## 3. Coverage honesty layer (free — reuse what `aggregate()` already computes)

Surface the existing `rooms_covered` / `coverage_gaps` as an honest "what we actually see":

> **Real interior seen:** kitchen · living room.  **Not shown:** bathroom · bedroom.

- Computed from `room_type` over analyzed photos, **excluding `raw_only`**.
- This is the honest spine (consistent with G11/G13's coverage caveat). It is **descriptive, not
  accusatory**, and carries a per-`vision_profile` provenance (which engine, when).

---

## 4. The "去伪存真" marker — COVERAGE-based (Human's corrected choice)

The category-based marker ("leans on view/amenity") is **not viable** — the shipped engine barely emits
those categories (§1). So the marker is **coverage/interior-count based**, a neutral grounded fact:

> **Only 2 of 9 photos show an identifiable interior room** — you're seeing less of the actual unit than
> usual.

Hard constraints (all I2):
- **Denominator = AVAILABLE gallery photos** (`listing_media` for the listing), not analyzed photos.
- **Suppressed when `available > analyzed`** (our prefilter dropped some — never blame the broker for our
  own drops).
- **Suppressed / softened when `raw_only` is a large share** (we couldn't read them — that's on us, not them).
- **Neutral wording only** — a fact about *coverage*, never an accusation of intent.
- **Visually subordinate** to fit / confidence; **it must NOT reorder or gate `top_picks`** (INV-1/INV-2).
- A genuine *unit* view (a real window view that is part of the apartment) is a **positive attribute**,
  not marketing — do not mark it down.

---

## 5. Surfaces (all already exist; G14 adds read-side vision)

- **Listing cards** (`listings.html`): a compact vision chip — the coverage note and/or the marker when it
  fires — subordinate to the existing fit/confidence UI.
- **Detail page** (`listing_detail.html`): the richer read — per-photo room labels (from the joined
  `media_vision`, enabled by §6), the coverage layer (§3), free-text `red_flags` surfaced honestly, and the
  marker (§4) when it fires.
- **Top Picks** (`/top-picks`): the honest visual read shown on a pick card, **strictly subordinate** —
  never influencing which listings are picked or their order (INV-1/INV-2).
- **Welcome teaser** (`/welcome`): reuses picks but **already drops red-flagged picks** → show only the
  **positive coverage note**, **no red warning on the welcome page** (it's a delight surface).

---

## 6. The one real build — `media_id` plumbing (interface contract)

- **`repository.gallery_photos(...)`** and **`app.py::_photos_for(...)`**: include `media_id` in each photo
  dict (they currently drop it). No behavior change beyond carrying the id.
- A read-side helper joins `media_vision` rows (by `media_id`, filtered to the active engine — currently
  `vision_ledger_v1`) onto the photos a surface renders, so a card/detail photo can show its room label /
  caption / red_flags. Cache-friendly; **no writes, no re-analysis.**
- Everything else (weights §2, coverage §3, marker §4) is derived read-side from the existing
  `vision_profile` + `media_vision`; **no schema change, no migration, no vision re-run.**

---

## 7. Invariants (I2 / I6) — non-negotiable

- **Analyze all · keep all · weight at USE-time · NEVER delete a photo.** The Human's "批量删选" concern is
  about **spend-selection at analyze time = the prefilter**, a *separate* stage; **G14 does not touch the
  prefilter** and never removes a photo from storage or display.
- **`raw_only` is a first-class "unread" state**, excluded from weighting + coverage arithmetic.
- **The marker is a suppressible, neutral, subordinate fact** (§4), never an accusation, never a ranker.
- **Vision stays namespaced** (INV-1); **the red-line guard is extended to `recommend.py`** (INV-2).

---

## 8. Acceptance criteria (testable — for coder & tester)

1. **Red-line (dim-0):** `top_picks` order + `ScoreResult.metrics` are **byte-identical** with vs. without
   any `vision_profile`/`media_vision` present; no `vision_*` key in `ScoreResult.metrics`. Guard test
   extended to cover `recommend.py` (INV-2).
2. **Soft weights:** a photo with a low-reliability / empty / `other` `room_type` gets a **mid** weight
   (~0.6), never a ≤0.1 cliff; a `raw_only` photo is **excluded** from weighting and coverage, not
   low-weighted.
3. **Marker honesty:** the marker's denominator is **available** gallery photos; it is **suppressed** when
   `available > analyzed` or when `raw_only` is a large share; wording is a neutral coverage fact; it does
   **not** change `top_picks` membership or order.
4. **Coverage:** `rooms_covered` / `coverage_gaps` render on the detail page, excluding `raw_only`; a
   genuine unit-view is not marked down.
5. **Plumbing:** `gallery_photos` / `_photos_for` carry `media_id`; a card/detail photo joins its
   `media_vision` room label; missing vision degrades to no-chip (never a fabricated label).
6. **$0 / no re-run:** no GPT-5/vision call is made by any G14 surface (mock the provider — zero
   `outbound_vision` from rendering); no schema change/migration.
7. **Welcome:** the teaser shows the positive coverage note only, never a red flag or the marker.

## 9. Alternatives considered (architect quality bar — never empty)

- **Hard weight tiers (1.0/0.6/0.3/0.1) keyed on `room_type`** — *rejected*: room_type's ~42% noise makes a
  hard table silently drop real rooms; soft reliability-aware weights instead (§2).
- **"% interior over analyzed photos" for the marker** — *rejected*: poisoned by our own prefilter (25% of
  listings) → I2 inversion; use available-photo denominator with suppression (§4).
- **Category-based marker ("leans on view/amenity")** — *rejected*: the shipped engine barely emits those
  categories; coverage-based marker instead (§4).
- **Write vision coverage into `ScoreResult.metrics`/`confidence`** — *rejected*: the `recommend.py:163`
  back-door would pull vision into ranking (red-line breach); strict namespacing instead (§0).
- **Re-mine with a cleaner room classifier** — *rejected for G14*: costs money and contradicts the $0
  "surface what we have" direction; a smarter classifier/prefilter is a **separate human-gated** decision.
- **Down-weight/hide `other` and empty labels** — *rejected*: `other`≈31% is often a real room; that would
  hide real interiors (I2).

## 10. Human-gated / escalation (architect flags, never decides)

- **Crossing vision → scoring/ranking** — default **NO**, out of G14 scope. Any future wiring is a separate
  Human-ratified generation gated by the eval harness.
- **The weight anchor values (§2)** — the Human's Pick after the coder's corpus calibration.
- **Making the prefilter "smarter" / re-mining** — spends money → Human-gated, not in G14.
- **Starting the build lane, the coder branch tournament, and the merge to `main`** — per NEST-BINDING
  (Human approval, H3; tester smoke before any prod deploy).

## 11. Cost / rollback
- **Cost: $0** — pure read-side derivation from existing `vision_profile` + `media_vision`; no vision
  re-run, no new dependency, no schema change.
- **Rollback:** additive read-side rendering + the `media_id` plumbing; removing the vision chips / marker
  reverts cleanly; no data migrated, the score/ranking path is structurally untouched.

## 12. EVOLUTION_LOG G14 entry — skeleton (Archivist fills on ship)
```
### G14 — Vision data into the product surfaces (honest photo discernment)

- Generation ID: G14
- Parent version(s): G13
- Child variants: coder-internal presentation fan-out (if any); mechanics fixed by code reality.
- Mutation description: §5 UX/domain — surface existing vision (room_type/caption/red_flags/coverage) on
  cards/detail/top-picks/welcome with SOFT reliability-aware relevance weights + a coverage honesty layer +
  a coverage-based "去伪存真" marker; the one build = media_id plumbing. Vision stays namespaced; fit score
  and top_picks ranking untouched.
- Mode: Open / complement-leaf. North Star v1.4, no amendment. $0, no re-mine.
- Scores (§4): Gate PASS — [dim-0: red-line held, guard extended to recommend.py, no vision in
  ScoreResult.metrics; I2: raw_only excluded, marker suppressed under prefilter-drop, neutral wording,
  never deletes a photo; I5: coverage + per-photo labels explainable]. Fitness: [serves-her-interest ↑
  (sees the real unit, not marketing); honesty/explainability ↑].
- Selection result: survived.
- Fossil status: living; presentation-only, reversible.
- Tests: [N] pass incl. the extended red-line guard on recommend.py.
- Human notes: [connect vision to surfaces, never to score; coverage-based marker; weight anchors = Human's
  calibrated Pick].
- Next-generation recommendation: NYC Open-Data enrichment (the empty rentstab.py) / then preference
  elicitation (learn by asking) — still gating any vision→score crossing behind the eval harness.
```
