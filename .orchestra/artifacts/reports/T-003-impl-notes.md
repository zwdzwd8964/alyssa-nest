# T-003 / G14 — Implementation Notes (coder lane)

**Task:** G14 — connect the existing vision data into the product surfaces with honest photo
discernment (qu-wei-cun-zhen), **never touching the fit score or the top_picks ranking**.
**Branch:** `feature/T-003-vision-to-product` (off `main`; NOT merged — H3 is Human-only).
**Design spec:** `evolution/G14-vision-to-product.md` (architect lane).
**Cost:** $0 — pure read-side derivation from already-mined vision; no GPT-5 re-run, no schema change,
no migration.

## What shipped (the Pick)

Coder-internal tournament: 9 presentation philosophies → 2 adversarial refute rounds → 3-lens
independent red-team → head-judge kept 4 finalists (2 seeds dropped in refute on a structured-output
retry cap, not on merit; 7 survived to judging). Archived finalists + pros/cons are in the tournament
result (journal). **Human Picks:**

1. **Winner = Coverage-Spine (hardened)** — the "aggregate absence hero" (Real interior seen / Not
   clearly shown) as the honest spine, with the best grafts from the runners-up folded in
   (Red-Flag-Honest's flag provenance, Quiet-Chip's by-construction welcome safety, Per-Photo's
   media_id grounding, Interior-First's geometric within-listing safety, and the **corrected INV-2**).
2. **Marker = kept, heavily suppressed per design** (honesty-first). It is silent on the real corpus
   (fires on ~0.9% of listings — see the calibration report), which is the honest truth: the shipped
   engine barely distinguishes an interior room from `other`.

## Files changed

- **NEW `nest/vision/present.py`** — pure read-side derivation. Imports NOTHING from `nest.scoring` /
  `nest.recommend`; imported by neither. Public: `card_view` (pure, per-card chip), `listing_view`
  (detail/top-picks: coverage hero + suppressible marker + per-photo join + free-text notes),
  `welcome_note` (positive-only projection). All emitted keys are
  namespaced (`rooms_`/`photo_`); none reuse `coverage`/`confidence`/`known_dims`/`total`.
- **`nest/repository.py`** — `gallery_photos` now `SELECT id AS media_id …` and carries `media_id` in
  each photo dict (the one real §6 build; additive, no behaviour change).
- **`nest/web/app.py`** — `_photos_for` carries `media_id`; the thumbnail fallback carries
  `media_id: None`. Handlers attach vision AFTER the ranking is frozen: `listing_detail`
  (`vision=present.listing_view`), `top_picks_page` (per-pick `p["vision"]`), `home`/listings
  (per-row pure `card_view`), `_teaser_picks` (per-pick positive-only `welcome_note` string).
- **Templates** — `listings.html` (`.lseen` card chip after `.lhood`), `listing_detail.html`
  (coverage hero panel + "What each photo shows" panel + photo notes), `top_picks.html`
  (`.tp-seen` least-prominent footnote), `welcome.html` (`.tc-seen` positive note).
- **`nest/web/static/style.css`** — a G14 block (`.lseen`, `.vision-hero`, `.vision-reads`, `.vr-*`,
  `.vn-*`).
- **NEW `tests/test_g14.py`** — 18 tests: the corrected INV-2 red-line guard + the I2 honesty
  invariants + the surfaces render + two adversarial-review regressions.

## Deviations from the written spec (with rationale — coder must not silently deviate)

1. **Marker denominator sourced from a live `listing_media` COUNT, not
   `vision_profile.analyzed_of_total.total`.** The spec named that field, but the SHIPPED
   `engines.aggregate()` does not emit it (it emits `photo_count`/`analyzed_count`/`rooms_covered`/
   `coverage_gaps`/`highlights`/`concerns`/`appeal`). The red-team's drift lens flagged this. I query
   the uncapped gallery count directly — which is exactly the spec's stated *principle* (available =
   uncapped gallery, never a card-truncated list). Verified: `dropped = available − photo_count`
   suppresses the marker whenever the prefilter thinned the gallery.
2. **Per-photo room labels render as a separate "What each photo shows" panel below the gallery, not
   as an overlay chip on each carousel slide.** The detail carousel JS drives `.gtrack` by
   `translateX` and indexes `.gthumb`; wrapping each `.gslide` to host an overlay risked breaking it.
   The panel carries the same information (room label + grounded caption + that photo's red_flags),
   joined by `media_id`, decoupled from the carousel — safer and more legible.
3. **The §2 soft-weight model was CUT before ship (Human Pick: "cut + disclose").** On the single
   production engine `room_type` carries no per-photo confidence, so `trust` degenerated to a constant
   and the weight became a static category lookup no surface consumed — dead code the tester flagged
   (finding 1). `room_weight`/`ROOM_ANCHORS`/`NEUTRAL`/`WEIGHT_FLOOR`/`DEFAULT_TRUST` + their test are
   removed; a `NOTE (G14)` marks the former block. Discernment ships as the coverage hero + per-photo
   labels; room ordering is the fixed `INTERIOR` tuple and `other` muting is an explicit rule. Filed an
   architect change-request to correct design §2/§10:
   `.orchestra/inbox/architect/CR-T-003-g14-cut-soft-weights.md`.
4. **Free-text red_flags tagged inline with a neutral room context, not the invented 3-group location
   taxonomy.** The tournament graft explicitly said DROP the invented taxonomy; I surface each flag
   verbatim with a basis dot (observed vs inferred) + hedge verb + cue + a neutral context tag
   (`exterior / common area` / `room unclear` / the room name), deduped and gated to observed-or-conf
   ≥0.5, capped at 6.

## The corrected INV-2 red-line guard (the tournament's mandatory graft)

All seven tournament designs shipped INV-2 broken (a key-name blocklist that false-positives on the
pre-existing `coverage`/`min_coverage`/`known_dims`/`confidence` metrics keys and false-negatives on an
*overwrite* of them). `tests/test_g14.py` implements the corrected guard:

- **`test_inv2_rescore_with_vision_leaves_metrics_byte_identical`** — re-scores a listing with a rich,
  marker-firing vision profile present + hostile flat lookalike keys (`vision_appeal`, `known_dims`,
  `confidence`) in `attributes`, and asserts `ScoreResult.metrics` is a byte-for-byte **value** delta
  of the vision-absent scoring (key-set unchanged AND every value identical) — a value-equality
  assertion, never a name blocklist.
- **`test_inv2_rendered_top_picks_order_is_frozen_wrt_vision`** — renders `/top-picks` via TestClient,
  installs firing vision on some picks, re-renders, asserts the rendered pick-id order is identical
  (the app layer where vision attaches, not just `recommend`'s return).
- **`test_recommend_never_reaches_vision`** + **`test_present_imports_nothing_from_scoring_or_recommend`**
  — source scans (import lines).
- **`test_rendering_makes_zero_vision_api_calls`** — $0 confirmation.

## Adversarial self-review (coder-internal, before hand-off)

Ran a 4-lens adversarial review (red-line / I2-honesty / crash-safety / spec-drift) that read the real
files + live DB and verified each finding. **Red-line CONFIRMED holds** (no vision value can reach the
score or reorder top_picks). It caught **two real I2 over-claim bugs, both now fixed**:

1. **`listing_view` counted append-only rows, not distinct photos.** `media_vision` mints a new row per
   re-analysis (changed image hash), so a re-analyzed photo was counted 2+ times → provenance rendered
   "Read 6 of 3" (numerator > gallery size), an I2 over-claim reproduced on live listings 390/480/575.
   **Fix:** collapse to the latest record per `media_id` before counting + a defensive clamp so the
   numerator can never exceed the gallery size. Regression test:
   `test_append_only_reanalysis_never_over_claims_read_count`.
2. **The marker's number contradicted its own gate.** The gate fires on ≤1 *distinct interior room*,
   but the message printed `interior_ct` (interior *photo* count). Live listing 444 (kitchen×4 +
   other) fired yet read "…a room inside in only 4 of 5 photos" — but 4 of 5 photos *do* show interior.
   **Fix:** the marker now reports the exact quantity the gate keys on — distinct interior rooms — and
   reads "…we could clearly place only one room inside the unit (the kitchen)". Dropped the "we read"
   verb (the `available` denominator includes raw_only photos we couldn't read). Regression test:
   `test_marker_message_matches_the_gate_distinct_rooms`.

## Tester verdict dispositions (T-003-tester-verdict.md — CONDITIONAL PASS)

The tester lane independently verified the branch (7-lens sweep, 39 agents, live-data runs) and
confirmed the **red-line HOLDS** with no crash / no ranking breach / no live label fabrication.
Coder-assigned findings dispositioned on-branch:

- **Finding 2 (single-source shown/gaps) — FIXED.** `shown`/`gaps` now derive from the LIVE analyzed
  rows (not the stored rollup), so the coverage hero can never contradict the per-photo grid. Verified:
  0 self-contradictions across all 112 live vision listings.
- **Finding 3 (fabricated ellipsis) — FIXED.** `_tidy_caption` now only trims a genuine ≥300-char cut
  (the engine's exact cut point); a complete sub-300 caption is returned unchanged. Verified live: the
  **76 false ellipses are gone** (ellipses now appear only on the 420 genuinely-truncated captions).
  New test: `test_tidy_caption_only_trims_a_genuine_300_char_cut`.
- **Finding 9 (dead `photo_reads`) — FIXED.** Removed from the return; `_tidy_caption` now runs once
  per photo.
- **Finding 10 (unused per-photo derivation on top-picks/welcome) — FIXED.** `listing_view` gained
  `with_photos=False`; top-picks + welcome skip the per-photo label/notes build they never render.
- **Findings 4–8 (honesty guards unpinned) — PINNED.** Added regression tests: marker raw-heavy
  suppression, `_photo_notes` over-alarm gate, `welcome_note` raw suppression, `_tidy_caption`, and the
  rendered card chip.
- **Finding 1 (§2 soft weights are dead code) — RESOLVED: cut (Human Pick).** The soft-weight model +
  its test are removed and disclosed (deviation 3 above); an architect change-request corrects the doc.
- **Findings 11–12 (latent `available` denominator; pre-existing `onerror` XSS sink) — noted, not
  driven** (out of coder scope; route to diagnostician if hardening is wanted — finding 12 is
  pre-existing, not introduced by G14).

## Test summary

- `tests/test_g14.py`: **18 new tests, all green.**
- Full suite: **207 passed, 1 failed.**
- **The 1 failure is PRE-EXISTING and OUT OF SCOPE** — `tests/test_routing.py::test_available_requires_key`
  asserts the routing provider is `null` with no key, but this machine has a Google routing key set in
  the environment (`NEST_GMAPS_ROUTING_KEY`, per the G5 Maps wiring), so it resolves to `google`. It is
  a test-isolation gap in `test_routing` (it doesn't clear the env var), unrelated to G14. **Reported,
  not fixed** (coder escalation trigger: pre-existing defect outside task scope — report, do not
  drive-by fix). Confirmed unrelated: no G14 file touches routing.

## Corpus reality report (what the shipped surfaces actually see)

Read-only over the live `data/nest.db` (629 analyzed vision rows, 21 raw_only, 112 listings with
usable vision):

- **room_type emitted (only 6 of 10 enum values):** `other` 32.3% · kitchen 19.6% · living_room 16.5%
  · bathroom 14.1% · bedroom 11.8% · exterior 5.7%. **ZERO** view / building_common / floorplan /
  dining. → this narrow, unconfidenced distribution is exactly why the §2 soft-weight model was cut:
  there is almost nothing for category weights to discriminate.
- **surfaces:** card "Seen inside" chip on **85%** of vision listings · welcome positive note on
  **75%** · **the interior-discernment marker fires on 0.9% (1 listing)** — the honest confirmation that this engine
  cannot reliably tell an interior room from `other`, so the marker stays silent by design rather than
  falsely accusing studios.
- marker suppression breakdown: 58 healthy coverage (>1 core room), 28 prefilter-dropped, 22 too-few
  photos, 3 other/raw-heavy.

## How to run

- `python -m pytest tests/test_g14.py -q`
- Corpus report (read-only): the scratchpad script `g14_corpus_report.py` reproduces the numbers above.

## Left to the Human / next steps (not the coder's to decide)

- **Design-doc §2 correction** — via the filed architect change-request (the soft-weight model was cut).
- **Prod-deploy gate** — after merge: tester prod smoke, then the Human promotes `railway up` (the deploy
  ships the working tree, so it must be merged + smoke-verified first).
- **Untouched other-chat working-tree files** left alone: `docs/dashboard.html` + `.orchestra/events.jsonl`
  (archivist), and a pre-existing "Welcome page" link already sitting uncommitted in `listings.html`.
