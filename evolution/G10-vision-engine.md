# G10 — Vision engine: read · understand · evaluate listing photos (a self-contained module + a test lab)

**Evolution guidance (pre-implementation spec) for Nest's main program.** In the
[EVOLUTION_LOG.md](../EVOLUTION_LOG.md) §7 discipline; fill the G10 entry (skeleton at the end) on ship.
**This is the next data layer after G9's text foundation** — it turns the ~2221 already-downloaded photos
into grounded, structured signal, so a later brain can *see*. Roadmap re-ordering in §10.

- **Generation ID:** G10
- **Parent version:** G9 (data foundation) / G9.1 (local photo serving) → committed lineage
  `…→G7→G8→G9→G9.1`.
- **Mode:** **Pick tournament — but the human tests the finalists.** Spawn **6–8** competing vision-engine
  designs; the AI narrows to **3 surviving finalists** (scored + adversarially refuted); the **director
  tests all 3 hands-on** (via the §4 Vision Lab, over real photos) and makes the **final manual pick**. The
  AI does **not** auto-declare a single winner (the director's G10 correction). Grafting the best of the
  other finalists is the director's call after testing.
- **Layers (§3):** **M3** (a new listing-*enrichment* source — the vision engine) · **M7** (a grounded
  vision-feature store) · **M5** (a small Develop-tier test page — **engine-testing only, not a product
  frontend**). **No M1/M2 change** — G10 produces vision data; it does **not** wire into the scorer or the
  brain this generation (that's later — §10).
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4** + [DATA_COLLECTION_NORTH_STAR.md](../DATA_COLLECTION_NORTH_STAR.md)
  (images = §5: personal-use archive, never redistributed).
- **Director's vision (2026-07-06):** intelligence next; LLM + image recognition are pivotal. Lots of
  detail-page photos already collected. **This gen = polish the image recognize/parse/score ENGINE on the
  existing photos** — not build the complete product frontend. The engine's output (caption + parsed data +
  score) plugs into the brain *later*; here it stands alone behind a clean module boundary and a test page.
- **Director's G10 decisions:** **(1)** engine-first, modular — a self-contained vision module + a separate
  test page/feature (detail-page embedding optional/deferred — spec chooses the separate page, §4).
  **(2)** model = **OpenAI GPT-5 vision** (multimodal). **(3)** extract **both** rich caption **and**
  structured visual features **and** an appeal/quality score. **(4)** tournament keeps **3 finalists** for
  the director's hands-on test + manual pick.

---

## 0. The binding principles — what keeps a vision engine constitutional

Same discipline as G8 (I5) and G9 (I2), now for pixels:

- **I2 (honesty) — describe only what is in the image; never fabricate.** A grounded observation ("a
  dishwasher is visible", "large south-facing windows") is stated as observed; anything the model *infers*
  ("probably renovated", "feels quiet") is **labelled as an inference with its visual cue and a
  confidence**, never asserted as fact. A feature it cannot see stays **absent/NULL** (the tri-state
  discipline). Provenance: every vision feature carries **which photo(s)** it came from, so Alyssa can look.
- **The appeal/quality score is a subjective heuristic, and it is treated as one (I5).** It is a
  model-derived *visual appeal estimate*, stored with the cues it rests on and its confidence — explainable,
  interrogable, and **explicitly NOT wired into ranking this generation** (the humility line: a pretty
  photo must not silently move a listing up the list; that decision belongs to the brain, deferred).
- **Copyright + privacy (data sub-charter §5, v1.4 floor).** Photos are broker-copyrighted, personal-use.
  GPT-5 vision means the images **leave the machine to OpenAI** — permissible as personal-use processing to
  serve *her* search (I1), **not** redistribution; **every vision call is logged** to `decision_log`
  (`event_type="outbound_vision"`, v1.4 transparency floor). The images are never exposed publicly or served
  to anyone else (the archive stays private to her instance).
- **The hard boundary is untouched.** Photos are analyzed from the **already-captured local archive**
  (`data/media/`, downloaded in G9.x) — no new scraping, no headless access, no re-visiting StreetEasy.
- **Humility test (§4 surface-vs-real).** A vision engine that emits confident-but-wrong descriptions is a
  regression, not progress. The fitness (§5) rewards *grounded accuracy*, and the refuter pass hunts
  fabrication.

No amendment needed — v1.4 already permits logged outbound calls; I2/I5/I1 are honored by design.

---

## 1. The vision engine (M3) — a clean, self-contained module

A new module `nest/vision/` (the modular boundary the director asked for), built on the G8 LLM-adapter
discipline (mirror `nest/sources/routing.py`'s single logged choke-point):

- **Provider:** OpenAI **GPT-5 vision** (model id configurable in settings; key via `config.get_secret`,
  never echoed). One logged choke-point: every image call writes an `outbound_vision` `decision_log` entry
  at send time (payload = which listing/photo + purpose, never the key or the raw image bytes).
- **Input:** local image files from the existing `listing_media` rows (`local_path` under `data/media/`,
  `variant='gallery'` — current-listing photos; skip `variant='past'` per G9.1's honesty rule). Offline,
  from the archive — no StreetEasy contact.
- **Per-image output (grounded):**
  - **Caption** — a rich, grounded natural-language description of that photo (brain fuel).
  - **Structured features** — a fixed, documented schema of visual signals, each `{value, observed|inferred,
    confidence, cue}`: room type (kitchen/bath/bedroom/living/exterior/floorplan/view), natural light,
    orientation hints, condition (renovated/dated/worn), finishes, visible appliances (dishwasher, W/D,
    stainless, etc.), outdoor space, view quality, layout/clutter, and **red flags** (dark, cramped, damage,
    awkward layout) — honesty cuts both ways (I2: surface the bad).
  - **Appeal/quality estimate** — the labelled subjective heuristic (§0), with its cues.
- **Listing-level aggregation:** a listing has many photos → aggregate the per-image outputs into one
  **visual profile** for the unit/listing (e.g. "has a renovated kitchen (photo 3), good light in the living
  room (photo 1); no photo of the bathroom"), including **coverage gaps** honestly ("no bedroom photo").
- **Cache + cost + determinism:** cache per **image content-hash** — each image analyzed **once**; re-runs
  reuse the cache (cost/determinism). Cost is not a constraint (director waived) but caching keeps the
  engine fast and reproducible. Graceful degrade: no key → the module no-ops; an API/parse error is caught,
  logged, and stored as an unanalyzed/`raw_only` record — never a crash, never a fabricated result.

---

## 2. The Pick tournament — 6–8 children → **3 finalists the director tests** (the G10 correction)

A **substitutes** round (competing vision-engine designs for one problem), run like G8/G9 but with the
director's modified selection:

1. **Spawn 6–8 bold, genuinely different designs — not timid deltas.** The engine's *prompt strategy +
   pipeline* is the design surface; candidate directions (design the full slate at tournament time):
   - *Single-pass captioner* — one rich prompt per image → caption + features + score (leanest).
   - *Two-stage* — pass 1 classify room/type + observed objects; pass 2 evaluate condition/appeal on that
     structure (more grounded, less drift).
   - *Structured-schema-first* — force a strict JSON schema of features, caption derived from it.
   - *Evidence-cited* — every feature must name its visual cue; refuses ungrounded claims (highest I2).
   - *Whole-listing-context* — analyze a listing's photo set together (cross-photo consistency, dedupe
     "same room" shots) rather than each image blind.
   - *Cheap-local-prefilter + GPT-5* hybrid — a lean classifier routes only informative photos to GPT-5.
   - Keep a **lean baseline** (a plain single prompt) as the honest control the others must beat.
2. **Eval corpus: a labeled subset of the ~2221 local photos** (`data/media/`, from `listing_media`). Run
   every design **offline over the same images** — reproducible, no StreetEasy contact, I2-clean (mirrors
   G9's 68-page corpus / G8's fossil replay). Hand-label a spot-check subset for accuracy scoring.
3. **Judge on vision data quality (§5 weights):** grounded **accuracy** (features match the image on the
   labeled subset), **coverage** (how much real signal each recovers), **zero fabrication** (a design that
   asserts something not in the image is disqualified on the gate), and **calibration** (does it say
   "inferred/uncertain" when it should). Each child: **self-score → an independent refuter that tries to
   prove it hallucinated or mis-saw a feature → a head-judge synthesis.** No score trusted before the
   refuter pass.
4. **Narrow to 3 finalists (NOT 1).** The AI presents the **top 3** with their scores, refuter findings, and
   sample outputs — it does **not** pick the winner. (The director's correction: keep 3 alive.)
5. **The director tests all 3 hands-on** via the §4 Vision Lab over real photos, then makes the **final
   manual pick** — and may ratify grafting the best mechanisms of the other two finalists.
6. **Losers → fossils, never deleted (§6/I6), revivable** — recorded with their corpus eval scores and
   rejection reasons.

> This modifies the standard "AI narrows, human picks 1" to **"AI narrows to 3, human tests 3, human picks."**
> Encode all three finalists as runnable engines (behind the §1 module interface) so the director can
> switch between them in the Vision Lab.

---

## 3. Storage (M7) — grounded vision features, consumed later

- **Per-image records + a listing-level rollup.** Recommended: a `media_vision` table keyed by
  `listing_media.id` (caption, features_json with per-feature provenance/confidence, appeal, model,
  analyzed_at, engine_version) + a listing-level **visual profile** written to `listings.attributes`
  (`vision_*`) so it's consumable the same way G8/G9 features are (via `get_field`) — **no schema churn to
  the flat table**. (Dev chat may choose attributes-only vs a table; a table is cleaner for per-image
  provenance. Record the choice.)
- **Grounded + provenance:** every stored feature links to its source `listing_media.id`(s) and carries
  observed/inferred + confidence (§0). Idempotent, additive migration (G2/G9 pattern).
- **Not wired to scoring this gen (the boundary the director drew).** The vision profile sits in the store,
  labelled and inspectable; the brain consumes it in a later generation. G10 must **not** change the
  scorer's output or ranking.

---

## 4. The test surface (M5) — a separate "Vision Lab" (engine-testing, not a product frontend)

The director's modularity ask + "not the full frontend": a **dedicated Develop-tier page** (`/develop/vision`
— "Vision Lab"), lightweight, whose only job is to **let the director evaluate engine quality and compare
the 3 finalists**:

- Pick a listing (or a sample of photos) → see, side by side, each finalist engine's **caption + structured
  features (with observed/inferred + confidence + the source photo) + appeal score + coverage gaps**.
- An **engine selector** to switch among the 3 finalists over the same photos (this is how the director
  "tests each separately", §2.5).
- A small **corpus report** (per-engine accuracy/coverage/fabrication over the labeled subset) — the §5
  fitness numbers, so "which is best" is evidence, not vibes.
- Honesty rendering: inferred features visibly distinct from observed; the appeal score labelled as a
  subjective estimate; "no photo of X" shown as an honest gap.
- **Deliberately minimal.** No production integration into the listings/detail/map surfaces this gen
  (detail-page embedding is a deferred product step — §10). The Vision Lab is a workbench, not a shipped
  feature for Alyssa yet.

---

## 5. Fitness — vision data quality > coverage breadth > ease (the humility test)

North Star §4 governs (dim 0 = constitutional gate). G10 weights:
- **Dim 0 gate (pass/fail):** I2 no fabricated observation (grounded or NULL; inferences labelled) · I5
  appeal score explainable + not wired to ranking · I3 every vision call logged · sub-charter §5 personal-use
  · I8 English. Fail = unfit regardless of coverage.
- **Highest weight — grounded accuracy:** do the emitted features actually match the image (labeled
  spot-check)? Fabrication/hallucination scores hard **down**.
- **Then — signal coverage + calibration:** how much real, useful visual signal recovered; honest
  uncertainty where due.
- **Lowest weight — throughput/ease/cost** (director waived cost; quality dominates, as in G9).
- **Reuse the G8/G9 eval-harness spirit:** the Vision Lab's corpus report *is* the measurement — "did it see
  correctly" is a number, not a claim.

## 6. Gate check
| Principle | Requirement |
|---|---|
| **I2 Honesty** | Observed vs inferred separated; unseen features NULL; red flags surfaced; provenance to the source photo; no fabrication (the refuter's target). |
| **I5 Explainability** | Every feature cites its cue + confidence; the appeal score is an explainable heuristic, not an opaque number; **not** wired to ranking. |
| **I3 (v1.4 floor)** | Every GPT-5 vision call logged (`outbound_vision`); key never echoed; images sent only to serve her search (I1). |
| **I6 Append-only** | Vision records additive; culled tournament designs fossilized with corpus scores; nothing trimmed. |
| **I1 Mission fidelity** | Photos analyzed only for her search; never repurposed/redistributed (sub-charter §5). |
| **I7 Sovereignty** | The engine is chosen by the director's hands-on test of 3 finalists; the appeal score never overrides her. |
| **I8 English** | All code / prompts / UI / tests English. |
| **Hard boundary** | Analyze the local archive only; no scraping / re-visiting StreetEasy. |

## 7. Tests
- **Adapter:** every vision call logs `outbound_vision` (mock the client); no key → module no-ops; API error
  caught, stored `raw_only`, no crash; key never in any response/log.
- **Grounding:** a feature the eval labels "not in the image" must not be emitted (or is caught by the
  refuter); inferences carry the inferred flag + confidence; unseen → NULL.
- **Cache/determinism:** an image analyzed once by content-hash; re-run makes zero new calls; identical
  output from cache.
- **Aggregation:** per-image features roll up into a listing profile with honest coverage gaps ("no bedroom
  photo").
- **Boundary:** no scorer/ranking change (assert scores + list order unchanged by G10); vision data is
  additive and consumed by nothing yet.
- **Vision Lab:** renders 3 finalists' outputs side by side over the same photos; the corpus report computes
  per-engine accuracy/coverage/fabrication.

## 8. Fossil / rollback
Additive: new `nest/vision/` module + vision store + a Develop page; the scorer, listings, and existing
surfaces are untouched. Rollback = drop the vision store + page; no data loss elsewhere. Culled tournament
engines fossilized (§6/I6) with corpus scores + reasons — revivable (e.g. after a better/cheaper vision
model appears).

## 9. Handoff checklist for the mainline dev chat
1. Read [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + [DATA_COLLECTION_NORTH_STAR.md](../DATA_COLLECTION_NORTH_STAR.md)
   §5 + this doc. No amendment (§0).
2. Build the `nest/vision/` module (GPT-5 vision, logged choke-point, per-image-hash cache, graceful
   degrade) with a clean output contract, + the grounded vision store (§3).
3. Run the **§2 tournament: 6–8 engine designs → offline over the labeled local-photo corpus → self-score →
   adversarial refuter (hunts fabrication) → head-judge → present the top 3 finalists** (do NOT pick one).
   Ship all 3 behind the module interface + the Vision Lab so the director can test each.
4. Build the **Vision Lab** (`/develop/vision`) — minimal, engine-testing only; do NOT integrate into the
   listings/detail/map product surfaces (deferred, §10).
5. English-only; vision calls logged (I3 floor); honesty gate on every feature (§0); **do NOT wire vision
   into the scorer/ranking** (the boundary).
6. Write §7 tests; keep the suite green.
7. Present the 3 finalists + corpus report to the director; **the director tests them in the Vision Lab and
   makes the final manual pick** (+ ratifies any grafts). Nothing becomes "the" engine without that pick
   (I7). Fill the EVOLUTION_LOG **G10** entry.

## 10. Roadmap re-ordering (recorded so the arc stays coherent)
G10 inserts the **vision data layer** ahead of demand-side work, extending G9's "supply before demand":
- **G10 (this) — Vision engine.** Grounded photo recognition/parse/score module + tournament (3 finalists,
  human-tested) + a Vision Lab test page. *Produces vision data; does not touch the brain.*
- **G10.x / later leaves (deferred):** integrate the vision profile into the product surfaces (detail-page
  gallery insights, list/map badges); NYC Open-Data enrichment (still pending from G9.x).
- **G11 — Preference elicitation + richer feedback** (the former G10 slot) — now sitting on real text *and*
  vision data.
- **G12 — Recommendation surface** · **G13–14 — the brain (M1/M2)** that finally consumes text + vision +
  elicited preferences, gated by the G8 eval harness (the humility test throughout).

## 11. EVOLUTION_LOG G10 entry — skeleton (fill on ship)
```
### G10 — Vision engine: read/understand/evaluate listing photos

- Generation ID: G10
- Parent version(s): G9 / G9.1
- Child variants: 6–8 competing vision-engine designs (Pick tournament); AI narrowed to 3 finalists; the
  director hands-on tested the 3 and made the final pick.
- Mutation description: §5 domain/data-intelligence — a GPT-5-vision module that turns the local photo
  archive into grounded caption + structured features + appeal score, aggregated to a listing visual
  profile; a Vision Lab test page. No M1/M2 change; not wired to ranking.
- Mode: Pick tournament (6–8 → 3 finalists → human test → human pick). North Star v1.4 + data sub-charter;
  no amendment (I2 grounding + I5 explainable score + I3 logged + sub-charter §5 personal-use).
- Scores (§4): Gate PASS — [I2 no fabrication (observed/inferred split); I5 appeal-score explainable + not
  ranked; I3 vision calls logged; I8]. Fitness (quality-weighted): [grounded accuracy on the labeled photo
  subset; signal coverage; calibration]. Humility test — did it see correctly, or just talk confidently?
- Selection result: [director's picked engine] + [grafts from the other 2 finalists].
- Fossil status: living = [picked engine + grafts] + vision store + Vision Lab; fossils = [culled designs +
  their corpus scores + reasons, revivable].
- Dependencies: OpenAI GPT-5 vision (approved). Cost: [$ observed, transparency].
- Tests: [N] pass. Corpus report: [per-engine accuracy/coverage/fabrication over the labeled photo subset].
- Human notes: [director: engine-first not full frontend; modular; 3 finalists I test + pick; GPT-5 vision;
  caption + structured features + appeal score; separate Vision Lab page].
- Next-generation recommendation: integrate the vision profile into product surfaces (G10.x) + NYC
  enrichment → G11 preference elicitation on text+vision data.
```
