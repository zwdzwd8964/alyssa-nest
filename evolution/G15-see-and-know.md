# G15 — "See it & know it": list-page photos + honest attribute chips (Alyssa's review, R1+R3)

**Architect design doc (ADR + EVOLUTION_LOG §7 discipline).** Synthesized from two independent architect
threads (this chat + a parallel discussion), corrected for feasibility. Written against **code reality,
not memory** — §1 is a mandatory reality-verification step. The coder implements; the tester and the Human
gate the landing.

- **Generation ID:** G15
- **Parent version:** G14 (vision → product surfaces) → lineage `…→G12→G13→G14`.
- **Mode:** **Open / complement-leaf.** No fit-score change, no brain. Ties to **NORTH_STAR §4 dim 1
  (serves-her-interest)** + **dim 3 (honesty & explainability)**; advances **I2 + I5**; deliberately **NOT
  dim 2 / learning**.
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4** + [DATA_COLLECTION_NORTH_STAR.md](../DATA_COLLECTION_NORTH_STAR.md).
- **Origin — Alyssa's first 5/5 review (maker inbox, 2026-07-15):** (R1) "scroll through / preview multiple
  photos right from the listing page (without clicking in)"; (R3) "each listing show/highlight commonly
  searched attributes: Elevator / Laundry / Pet friendly / Rent stabilized (y/n)". *(R2 "other sites to pull
  more apartments from" is a **big, later** project — parked, out of G15; see the data-source memory.)*
- **Locked decisions (Human):** interior-first carousel reorder (coarse); tri-state chips (✓/✗/?, never a
  fabricated "no"); **DHCR rent-stab enrichment IS in G15**; **pet = grounded LLM extraction** (reuse the
  `llm_features` pipeline); the CDN-render fix is a **deploy prerequisite**, not G15 code.

---

## 0. Boundary & the honesty spine (read first)

- **G15 never touches the fit score or the recommendation ranking** (the standing red-line). The chips are
  **display of existing/enriched data**; the photo reorder is **display order only**; nothing here writes
  to `ScoreResult.metrics` or changes `top_picks`.
- **The cardinal I2 rule — tri-state, always.** Every chip is **✓ (known yes) / ✗ (known no) / ? (unknown)**.
  **A "?" is NEVER rendered as "no."** (This is the exact `is_no_fee=False` honesty crack that G9 fixed —
  it must not reappear as an attribute chip.) A "?" carries a **"capture to confirm"** affordance.
- **DHCR is building-level; a unit is not.** The DHCR "Rent Stabilized Building List" tells us a *building*
  is registered — it does **not** prove *this unit* is stabilized (buildings hold non-stabilized units too).
  So DHCR **feeds the CHIP as "likely ✓ — building on the DHCR list (building-level; confirm for this
  unit)"**, and **does NOT hard-write the unit-level `is_rent_stabilized` column** (which the scorer reads).
  This keeps G15 out of the score AND avoids fabricating unit-level certainty from building-level data — a
  double honesty win. Wiring confirmed rent-stab into the score is a **separate, Human-gated** decision, not
  G15.
- **Analyze/keep/never-delete + grounded-or-unknown** (the G14 invariants) carry over: no photo is deleted;
  reorder is reversible; every enriched value is grounded or stays `?`.

---

## 1. Reality-verification (Step 0 — the coder does this FIRST, before building)

Designing from memory is how the G14 weight model shipped dead. Verify, then build:

1. **The list carousel:** does `listings.html` already have a working card carousel (G9.1)? Does it swipe on
   mobile? Show a count? → decides how much of Track A is *polish* vs *build*.
2. **Do photos render at all in prod?** The vision-CDN selector fix (`6163e65`) must be **deployed** (§1.1)
   — without it most listings show no gallery. Confirm post-deploy.
3. **How many listings actually have >1 gallery photo?** (Recall: most carry only the search thumbnail —
   detail pages uncaptured.) This decides whether reorder/count even has material to act on.
4. **Attribute coverage:** count known-vs-`?` for `walkup_or_elevator`, `laundry`, `is_rent_stabilized`, and
   any existing pet field. Expect mostly `?` — which is *why* tri-state + DHCR + capture-hooks matter.
5. **Did G14's `media_id` plumbing ship?** (`gallery_photos`/`_photos_for` carrying `media_id`.) If yes,
   per-photo `room_type` is already joinable → interior-first reorder is nearly free.
6. **Confirm the seams exist:** `nest/enrichment/rentstab.py` (empty scaffold), `nest/normalize.py`
   (canonical address/slug since G9), the `llm_features` enrichment path (G8).

### 1.1 Deploy prerequisite (ops, not G15 code)
`railway up` the committed CDN-selector fix (`6163e65`) so gallery photos render on prod **before** Track A
lands — otherwise the carousel/reorder/count act on nothing. *(The pending ~232-photo vision mine-run is a
**separate, Human-gated spend** — NOT part of G15.)*

---

## 2. Track A — list-page photo experience (R1)

- **A1 Interior-first reorder (coarse, honest, reversible).** Using the already-joined per-photo `room_type`
  (G14), reorder a card's carousel into **two coarse buckets — interior-ish first, non-interior after —
  stable within each bucket** (original order preserved inside a bucket). **Coarse on purpose:** `room_type`
  is ~42% noisy (G14), so no fine per-photo ranking; a mislabel only nudges order slightly (never hides or
  deletes a photo). Applies **only to the ~115 vision-profiled listings**; all others keep original order
  (honest — we don't pretend to have read them).
- **A2 Discoverability.** Clear arrows/dots + a **"1 / 8" photo-count badge** + **mobile swipe** + lazy-load.
- **A3 Honest single-photo state + capture hook.** A listing with only the search thumbnail shows it plainly
  (no fake arrows) with **"Capture the detail page for the full gallery / See all photos"** (deep link) —
  turning the photo gap into a capture prompt.
- **No lightbox** (deferred nice-to-have).
- **Honesty:** never a placeholder/fabricated image; the count is truthful; G14's coverage hero/labels stay.

---

## 3. Track B — the four tri-state attribute chips (R3)

Exactly the four Alyssa named, on the list card (compact row) + the detail page (fuller). **All tri-state
(§0).**

| Chip | Source field | ✓ | ✗ (known no) | ? |
|---|---|---|---|---|
| **Elevator** | `walkup_or_elevator` | `elevator` | `walkup` *(a real known "no elevator")* | `unknown` |
| **Laundry** | `laundry` | `in_unit` / `in_building` *(show which)* | `none` | `unknown` |
| **Pet friendly** | `pet_friendly` *(new, §5)* | grounded yes | grounded no | not grounded |
| **Rent stabilized** | `is_rent_stabilized` + DHCR *(§4)* | `True` (unit-confirmed) **or** "likely — DHCR building" | `False` | `NULL` & no DHCR match |

- **"?" = a trust signal + call-to-action** ("capture to confirm"), never a fabricated value.
- **Consistency:** chip semantics must agree with the existing G4 filters (`no_fee` / `rent_stabilized_only`
  / `verified_only`) so the card and the filter never contradict.
- These chips **display** data; they do **not** add or change any scoring dimension.

---

## 4. Rent-stabilized enrichment — light up `rentstab.py` with DHCR (in G15)

- **Load the DHCR "Rent Stabilized Building List"** (public NYC/DHCR open data; static file) into the
  scaffolded-but-empty `nest/enrichment/rentstab.py`. **$0, no key, offline, compliant** (no scraping).
- **Building-level join** on the **canonical address/slug already in `nest/normalize.py`** (the join-key
  infra has existed since G9 — this is the de-risk that makes DHCR feasible). Store a **building-level**
  signal (e.g. `buildings`/`attributes` `dhcr_stabilized` + the source list + as-of date, for provenance).
- **Surface on the rent-stab chip only** (§0): "**Rent-stabilized: likely ✓** — building is on the DHCR
  list *(building-level; confirm for this unit)*." **Do NOT write the unit-level `is_rent_stabilized`** the
  scorer reads (building ≠ unit; keeps G15 out of scoring).
- **Every ✓ is traceable** (which DHCR list, as-of when) — I5. A unit-level detail capture that confirms
  stabilization still takes precedence and is the only thing that sets the unit column.
- **On-mission:** this can reveal Alyssa is **likely overpaying / has stabilization rights** — the "show the
  truth / protect her" heart of the app.

---

## 5. Pet-friendly — grounded LLM extraction (Human's pick)

- Add a **`pet_friendly` tri-state attribute**, extracted **grounded** from the listing's description /
  detail prose by **reusing the existing `llm_features` enrichment pipeline** (G8): cached per listing,
  logged (`outbound_llm`, I3 floor), **only ✓/✗ when the text actually states it** — otherwise `?` (no
  guessing).
- **Cost:** a small metered run over the corpus (gpt-5-mini text, cached) — **Human-gated via spend-confirm**
  like prior enrichment runs; incremental for new captures thereafter.
- Written to `attributes` for the **chip display**; G15 does not wire it into the scorer.

---

## 6. The unifying idea — a data-depth flywheel
Photo counts + "?" chips are **honest gap markers**; the gaps gently invite capture ("capture to
confirm" / "see all photos"); as Alyssa browses and captures, photos and chips fill in. G15 delivers her
review **and** quietly accrues the per-listing depth the brain will later need — without ever faking a value.

## 7. Acceptance criteria (testable — coder & tester)
1. **Boundary:** `top_picks` order + `ScoreResult.metrics` are byte-identical with vs. without G15's chips /
   reorder / DHCR / pet data present; no new key enters `ScoreResult.metrics`; the unit-level
   `is_rent_stabilized` is **unchanged by DHCR**.
2. **Tri-state honesty:** each chip renders ✓/✗/? correctly from its field; a `?` (unknown) is **never**
   shown as "no"; `walkup`→Elevator ✗, `none`→Laundry ✗ are the only "known no"s; every `?` offers
   capture-to-confirm.
3. **DHCR:** a listing whose building matches the DHCR list shows "likely ✓ — DHCR building" **with the
   building-vs-unit caveat + a traceable source**; a non-match with `is_rent_stabilized=NULL` stays `?`; the
   join uses the `normalize.py` canonical key; loader is $0/offline.
4. **Pet:** `pet_friendly` is set only when grounded in the text (✓/✗), else `?`; extraction is cached (no
   re-charge on re-render) and logged.
5. **Photos:** interior-first reorder is a stable coarse 2-bucket sort applied only to vision-profiled
   listings (others unchanged); count badge is truthful; single-photo listings show no fake arrows + the
   capture hook; no fabricated image.
6. **Deploy gate:** the doc/PR notes that `6163e65` must be deployed for photos to render (tester smokes
   prod after deploy).
7. **Regression:** existing suite green; scorer / NYC gates / dedup / map / G14 vision surfaces unaffected.

## 8. Alternatives considered (never empty)
- **DHCR hard-writes unit-level `is_rent_stabilized`** — *rejected*: building ≠ unit (over-claim, I2) and it
  would enter the score (boundary). Chip-only building signal instead (§4).
- **Pet from structured amenities/policies only ($0)** — *rejected as primary*: pet policy lives in prose;
  coverage would be near-zero. Grounded LLM extraction chosen (§5); the $0 parse can be a fallback.
- **Fine-grained per-photo relevance ranking for reorder** — *rejected*: `room_type` ~42% noise (the G14
  lesson); coarse 2-bucket only.
- **Build a new list carousel from scratch** — *rejected pending §1*: G9.1 likely already ships one; verify,
  then polish (swipe/count) rather than rebuild.
- **Ship Track A without deploying `6163e65`** — *rejected*: photos wouldn't render; the reorder/count act on
  nothing.

## 9. Human-gated / escalation (architect flags, never decides)
- **Deploying `6163e65`** (`railway up`) and the pet-extraction **spend-confirm** — Human-run.
- **Wiring confirmed rent-stab (or pet) into the fit score** — default **NO**, out of G15; a separate
  Human-ratified decision.
- **Merge to `main`** (H-only) + **tester smoke on prod** after deploy.
- The DHCR dataset **refresh cadence** (it changes) — a Human/ops call; store the as-of date so staleness is
  visible.

## 10. Cost / rollback
- **Cost:** DHCR = **$0** (static offline dataset). Pet extraction = a **small metered LLM run** (cached,
  spend-confirmed). Photos/chips = read-side, $0.
- **Rollback:** additive — chips, reorder, a new `pet_friendly` attribute, a building-level `dhcr_stabilized`
  signal, a DHCR loader. Removing the chips/reorder reverts cleanly; the scorer/ranking path is structurally
  untouched (nothing wired in). No destructive migration.

## 11. EVOLUTION_LOG G15 entry — skeleton (Archivist fills on ship)
```
### G15 — See it & know it: list-page photos + honest attribute chips

- Generation ID: G15
- Parent version(s): G14
- Child variants: coder-internal presentation fan-out (if any).
- Mutation description: §5 UX + domain-data — R1: interior-first coarse carousel reorder + count/swipe/lazy
  + honest single-photo capture hook. R3: four tri-state chips (elevator/laundry/pet/rent-stab, ✓/✗/?,
  never fake a "no", "?"=capture); DHCR rent-stab enrichment (rentstab.py lit up, building-level via
  normalize.py, chip-only "likely ✓" with building≠unit caveat, does NOT touch the score); pet via grounded
  llm_features extraction. Deploy prereq: 6163e65 (CDN render fix).
- Mode: Open / leaf. North Star v1.4, no amendment. Boundary: no fit-score / ranking change.
- Scores (§4): Gate PASS — [I2: tri-state, no fabricated "no", DHCR building-vs-unit caveat + traceable,
  pet grounded-or-?; boundary held (unit is_rent_stabilized + top_picks unchanged); I5: chips + DHCR
  provenance explainable]. Fitness: [serves-her-interest ↑↑ (her exact asks); honesty/explainability ↑;
  rent-stab truth may protect her from overpaying].
- Selection result: survived.
- Fossil status: living; presentation + additive enrichment, reversible.
- Dependencies: DHCR static dataset ($0). Cost: [pet-extraction $ observed]. Deploy: 6163e65 shipped.
- Tests: [N] pass incl. boundary (score/ranking unchanged) + tri-state honesty + DHCR caveat/provenance.
- Human notes: [Alyssa's 5/5 review R1+R3; R2 parked; DHCR in; pet=grounded LLM; deploy 6163e65 first].
- Next-generation recommendation: broaden capture depth (fills the chips/photos) / then preference
  elicitation on the now-richer data; R2 multi-source expansion when its lawful-capture project is ready.
```
