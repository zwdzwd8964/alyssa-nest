# T-003 / G14 — Tester Verdict (independent verification)

**Task:** G14 — connect existing vision data into the product surfaces (honest photo discernment).
**Branch:** `feature/T-003-vision-to-product` (working tree, NOT merged — H3 Human-only).
**Verified by:** tester lane · 2026-07-12 · fresh instance on :8977 (env-loaded) + full suite + adversarial sweep.
**Method:** real runs only (no eyeballing) + a 7-lens adversarial code review (39 agents), every finding
independently re-verified by the tester against the shipped code and the live `data/nest.db`.

## Verdict: CONDITIONAL PASS

G14 is functionally sound and the load-bearing constitutional red-line HOLDS under independent
verification. No crash, no ranking breach, no live fabrication of a room label. Merge is **not blocked
on correctness**, but the numbered items below should be dispositioned by the Human / coder /
diagnostician first — one is a governance-disclosure issue (a core design mechanic did not actually
ship), and two are honesty polish.

## Evidence (recorded runs)

- **Full suite: 207 passed, 1 failed** (231s). The 1 failure = `tests/test_routing.py::test_available_requires_key`.
  Root cause independently confirmed: `NEST_GMAPS_ROUTING_KEY` is set in the ambient env, so
  `routing.get_provider({})` resolves to `google` not `null`; the test never clears the env var =
  test-isolation gap. **Pre-existing, unrelated to G14** (present.py references `routing` zero times).
- **G14 suite: `tests/test_g14.py` = 18/18 passed.**
- **`present.py` exercised on all 112 real vision listings: 0 crashes, 0 over-claims.** Marker fires on
  exactly 1 (id=444, kitchen, available=5) — matches the coder's calibration report.
- **Rendered pages (curl, all HTTP 200, ~8–10 ms):** detail hero + per-photo panel + marker (444),
  coverage hero (55, all-core; 48, other-only), card chips, top-picks footnote. Per-photo `media_id`
  join is complete (rendered `vr-item` count == analyzed count on 48/55/444/47).
- **Red-line (INV-1 / INV-2) confirmed on live data:** across all 619 scored listings, **no
  vision/room/appeal key appears in any `ScoreResult.metrics`**; `recommend.py` imports no vision/present;
  `present.py` imports no scoring/recommend; app.py attaches vision AFTER the ranking is frozen; every
  handler `_conn()` is a fresh connection closed in `try/finally` (no leak, no shared-conn break).
- **XSS surface:** Jinja autoescape is ON (served HTML shows `&#39;`, `&#9680;`); served captions carry
  proper UTF-8 ellipsis bytes (E2 80 A6), zero mojibake.

## Findings (symptom + repro + severity; routed to diagnostician/coder/Human — tester states symptom, not cause)

### Medium
1. **Dead §2 weight mechanic + undisclosed deviation.** `room_weight`/`ROOM_ANCHORS`/`DEFAULT_TRUST`/
   `WEIGHT_FLOOR`/`NEUTRAL` are defined and unit-tested but called by NO surface (`grep -rn` across
   `nest/` = 0 production callers). Room ordering is the fixed `INTERIOR` tuple; photo muting is a
   hardcoded `rt=="other"`; `trust` is never computed (always 0.5). Acceptance criterion 2 passes green
   while asserting a function no surface consumes. The impl-notes deviation list (1–4) does not disclose
   this. **The Human is asked to "calibrate the §2 anchors" — calibrating them changes nothing.**
   Repro: `grep -rn "room_weight" nest/` → only the def; invert every anchor / set `DEFAULT_TRUST=0` →
   zero change to any surface, suite still green. (present.py:38–71)
2. **Mixed-source false "Not clearly shown" gap.** `shown`/`gaps` are read from the STORED
   `vision_profile` rollup; `analyzed`/`raw_only`/per-photo counts are recomputed from LIVE
   `media_vision` rows. After a scoped re-analysis that rewrites the rollup with a subset (append-only
   rows persist), the detail hero can render "Not clearly shown: bathroom" while the same page's photo
   grid shows a "Bathroom" chip — a self-contradiction / I2 false-negative. Latent (0 cases today).
   Cheap fix: derive `shown`/`gaps` from the live `analyzed` rows the function already computes.
   (present.py:221–222)
3. **76 live captions render a fabricated "…".** The engine cuts captions at exactly 300 chars, so a
   280–299-char caption is COMPLETE — but `_tidy_caption`'s `len < 280` heuristic treats it as truncated
   and appends "…", implying hidden content. Verified live: **76 of 112** complete-band captions gain a
   false truncation marker under "What we read here:". (present.py:131)

### Low — honesty guards unpinned (shipped code is correct; a regression would ship green)
4. Marker `raw_only`-share suppression (`raw_only <= n_analyzed/3`) untested — delete the clause and the
   marker fires on a mostly-unreadable gallery; suite stays green. (present.py:227) [C3/C8]
5. `_photo_notes` over-alarm gate untested — no test reads `notes`; delete the confidence gate and a
   low-confidence inferred flag (e.g. inferred "mold" @0.3) surfaces on the detail page; green. (present.py:182) [C4]
6. `welcome_note` raw_only suppression untested — delete the clause and an over-promise leaks onto the
   /welcome delight surface; green. (present.py:276) [C6]
7. `_tidy_caption` entirely untested (it activates on 78.9% of real captions). (present.py:131) [C5b]
8. Card "Seen inside" chip + rendered-HTML escaping never asserted — broken card wiring or disabled
   autoescape ships green. (tests/test_g14.py) [C9/C14]

### Low — efficiency
9. `photo_reads` is dead computation — built on every render, consumed by no template; `_tidy_caption`
   runs twice per photo. (present.py:263) [C10]
10. /top-picks + /welcome force the full per-photo derivation (photo_vision + photo_reads + notes) +
    N+1 (2 queries/pick) they never display — only `rooms_shown`/`gaps`/`marker` are rendered. (app.py:413–415) [C11/C15]

### Low — latent / pre-existing
11. Marker/provenance denominator `available` counts only downloaded photos (`local_path IS NOT NULL`);
    dormant today (0 null rows) but a discovered-not-yet-downloaded (or failed-download) gallery
    under-reports the denominator and can fire the marker when it should suppress. (present.py:215) [C7]
12. **Pre-existing** XSS sink: `onerror="…this.src='{{ url }}'"` (top_picks.html:54, welcome.html:71) —
    autoescape does not protect the JS-string context; semi-trusted scrape input. NOT introduced by G14,
    but G14 edits both files. Route to diagnostician if the Human wants it hardened. [C12]

### Nits
aria-hidden missing on the ◐ marker glyph (listing_detail.html:43); empty `<figcaption>` for a
label-less analyzed photo (listing_detail.html:57); the marker denominator includes `raw_only` photos
(asymmetric with the `dropped==0` gate); the import-scan guard tests are near-tautological.

## Macro critique (constructive)

- **ROI is lopsided — half the wired surfaces are near-dead on today's corpus.** Only 3 listings
  corpus-wide are `confident`, and NONE have vision; of 84 welcome-eligible vision listings, 0 are
  confident → the /welcome positive note is structurally unreachable (0/8 teaser picks). Top-picks
  vision reaches only 2/12 picks; the marker never appears there. Value lives on the DETAIL page (112)
  + listing CARDS (95). Recommend: state "grows with coverage", or defer the welcome/top-picks wiring
  until vision coverage overlaps the ranked stratum.
- **The "去伪存真" marker — the generation's headline — fires on 0.9% (1 listing).** By the coder's own
  honest calibration the engine can't reliably separate an interior room from `other`, so the marker is
  silent by design. Honest, but the "去伪存真" framing oversells what shipped: the delivered discernment
  is a coverage HERO + per-photo labels, not an active detector. Name it for what it is.
- **The soft-weight discernment model (§2), the design's centerpiece, did not ship** (finding 1). Map
  and territory disagree on the feature's core. Decide: wire the weights into ordering/muting/hero, or
  cut them and correct the design doc + impl-notes.
- Calibration-report framing: "card chip 85% / welcome 75%" is % of the 112 vision listings, not % of
  what a user sees on those surfaces (welcome real reach ≈ 0). Pick the anchors with lived reach in mind.

## Recommended dispositions
- **Human:** finding 1 (wire-or-cut §2 + disclose) and the macro naming/ROI calls.
- **Coder:** findings 2, 3 (single-source shown/gaps; fix the ellipsis heuristic), 9–10 (trim dead work).
- **Diagnostician:** finding 12 (pre-existing onerror sink) if hardening is wanted.
- **Tester (me):** can add the honesty-invariant regression tests (findings 4–8) under `tests/` on this
  branch — tests only, no product code (offered, not yet done).

Rich viewable version: HTML critic (published separately). No merge/promote occurs without explicit
Human action (H3) + a tester prod smoke after merge.
