# G11 — Welcome screen + honest fit-score calibration (a deliberately small presentation generation)

**Evolution guidance (pre-implementation spec) for Nest's main program.** In the
[EVOLUTION_LOG.md](../EVOLUTION_LOG.md) §7 discipline; fill the G11 entry (skeleton at the end) on ship.
**Deliberately small** — presentation + one calibration fix, so the director can show Alyssa the system
tomorrow. Not a feature expansion.

- **Generation ID:** G11 (a small generation — not G10.2, because G10.x is the *vision* line and these two
  changes are a new topic; the fit recalibration also changes the default engine's output for every
  listing, which deserves its own traceable lineage entry — I6.)
- **Parent version:** G10.1 (`1196042`) → lineage `…→G9→G9.1→G10→G10.1`.
- **Mode:** **Open** — two small, human-specified, complementary tracks (no tournament; the changes are
  well-defined and time-boxed). Layers: **M5** (welcome page) · **M1** (fit calibration — presentation-
  motivated, but it touches the scoring math, so it carries the honesty gate below).
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4**.
- **Director's framing (2026-07-06):** mostly presentation — Alyssa sees the system tomorrow; don't expand
  functionality much (it's already good). **(1)** a welcome/entry screen with cute Alyssa-themed comic
  assets the director will provide (delight her). **(2)** the fit numbers on listing pages look too low and
  read badly — recalibrate so they present higher, **honestly**.
- **Director's G11 decisions:** entry = **welcome/splash (no auth)**; fit = **fix the math + a nicer
  presentation** (both honest — no fake inflation); name = **G11 (kept small)**.

---

## Track A — Welcome / splash screen (M5)

A branded entry page, **no authentication** (the app stays no-auth by choice — this is a greeting, not a
login):

- **Content:** the director's **cute Alyssa-themed comic-strip images** (provided separately → placed under
  `nest/web/static/` — a `welcome/` subfolder), a warm greeting (her name), one line of what Nest is, and a
  clear **"Enter Nest"** button into the app (`/`).
- **Shape:** a **randomized, looping comic carousel** that **auto-discovers every image in
  `nest/web/static/welcome/` at runtime** (server-side glob → the page needs NO code change when the
  director drops in more comics; the folder + a `README.md` convention already exist, created 2026-07-06).
  Random order each visit; gentle auto-advance + manual prev/next. **Fit each image whole
  (`object-fit: contain`, never crop)** — assets are **mixed aspect-ratio** (wide 4-panel strips ~16:9
  AND tall single panels ~9:16) and must lay out cleanly on desktop + mobile. Respect
  `prefers-reduced-motion` (no forced motion). Reuse the G9.1 carousel driver if it fits, else a minimal
  self-contained one. Calm, warm, on-brand — delight is fine here (no honesty signal is at stake on this
  page).
- **Route + behavior:** a `/welcome` route rendering the page; on first arrival (or when not yet dismissed)
  the app lands there, with **"Enter Nest" → `/`**. **Do not nag** — remember dismissal (a cookie /
  `localStorage` / a `settings` flag) so it greets on first visit / on demand, not every page load. A small
  link back to it (e.g. in the footer) so it's re-viewable.
- **Honesty (I2):** it's a welcome — it makes **no claims about listings/data**, so there's nothing to
  overstate. Just don't imply a login/account exists if it doesn't.
- **Assets (provided):** the director supplies the Alyssa-themed comics and drops them into
  `nest/web/static/welcome/` (folder + `README.md` naming/format convention already created). The page
  renders whatever is present; **empty folder → a simple branded greeting** (never a broken image). Because
  discovery is at runtime, manual additions "just work" with no redeploy of code.

---

## Track B — Honest fit-score calibration (M1) · the constitutionally-sensitive one

### B1. Root cause (diagnosed, grounded)
The default engine `weighted_rule_v0` computes `fit = 100 · earned / possible`
([weighted_rule_scorer.py:97](../nest/scoring/weighted_rule_scorer.py#L97)), and
[line 71](../nest/scoring/weighted_rule_scorer.py#L71) does `possible += pref.weight` **unconditionally —
before the unknown check**. So **every preference whose data is UNKNOWN still inflates the denominator**
while contributing 0 to the numerator. With today's data-sparse DB (descriptions ~105/563; most soft
attributes unknown), a large share of dimensions are "unknown" → the fit % is **dragged down by what we
don't know about a listing, not by the listing being a poor fit.** This is an artifact — and an
honesty-adjacent one: it *understates* fit because of missing data.

### B2. The honest fix (matches the director's "masking" instinct)
- **Mask unknown dimensions out of the denominator.** Score over the dimensions we actually have data for:
  `fit = 100 · earned / known_possible`, where `known_possible` sums only the weights of dimensions that
  evaluated to a known result (`frac is not None`). This raises scores **honestly** — it measures "of what
  we know about this place, how well does it fit," instead of penalizing unverified factors.
- **This RE-RANKS, and that's more honest — with a guard.** Unlike a pure display curve, masking can change
  order (a well-documented mediocre place no longer outranks an under-documented better one merely on data
  volume). Guard the **thin-evidence** risk (1 known dim → 100%):
  - **Coverage caveat (always shown):** surface "**based on N of M factors**" (a new `coverage` metric =
    known dims / active dims) next to the fit, so a high score on thin evidence is transparent, not
    misleading.
  - **Minimum-coverage floor:** below a small K of known dimensions, do **not** present a confident high
    number — show it muted / "limited info" (honest about low confidence). Tune K at build time.
- **Optional gentle presentation layer (the "nicer" half):** map the honest fit to a **band label**
  (e.g. *Strong / Good / Fair / Weak match*) shown alongside the number — reads better than a bare figure
  without hiding it. (A gentle monotonic curve is also acceptable *if* it's monotonic and the raw number +
  breakdown stay visible; the band is simpler and safer. Pick one at build time; record it.)

### B3. The honesty gate (I2 — non-negotiable, this is why Track B is not cosmetic)
- **Ranking integrity, not vanity.** No constant multiply / range compression / curve that lifts genuinely
  poor fits — the fix must not make a bad match look good. Masking is justified because it removes an
  *unfair penalty*, not because it flatters.
- **Blocked stays blocked.** A deal-breaker-blocked listing still reads `blocked`, still sinks to the
  bottom (`services.ranked` orders blocked last), still shows its red flag — the fit number never rescues
  it.
- **The full breakdown stays visible + honest.** Every dimension still shows earned/possible/state
  (`DimensionScore`); unknown must-haves still flag (`must_unknown_*`); the coverage caveat is always there.
- **Nothing fabricated.** Unknown stays unknown (it's just no longer in the denominator); we never guess a
  value to lift a score.

### B4. Mechanics
- Change is inside `weighted_rule_v0` (and mirror it in `lean_minimal_v1` if it shares the normalization,
  so a later engine swap stays consistent). Add `coverage` to `ScoreResult.metrics`; the band/caveat render
  in the listing card + detail templates.
- Changing the default engine's output means **re-score all listings** once (`services.rescore_all`) so the
  new fits + coverage populate. Log it.
- Keep it a **calibration**, cleanly reversible (a flag or a one-line revert of the denominator rule).

---

## Gate check
| Principle | Requirement |
|---|---|
| **I2 Honesty** | Track B raises scores by removing an unfair missing-data penalty, not by flattering; coverage caveat + min-coverage floor prevent thin-evidence inflation; blocked still sinks; breakdown + unknown flags intact; no fabrication. Track A makes no listing claims. |
| **I5 Explainability** | Fit still traces to the breakdown; the band is a label over the honest number, not a replacement; coverage is shown. |
| **I6 Append-only** | The re-score is logged; nothing deleted; the change is a traceable G11 entry. |
| **I7 Sovereignty** | Alyssa still sees every dimension + the coverage basis and can act on it. |
| **I8 English** | All code / UI / tests English (welcome copy included). |

## Tests
- **Fit calibration:** an unknown dimension no longer counts in the denominator (a listing with 3/3 known
  satisfied dims scores 100, not diluted by 5 unknowns); a listing with many real misses still scores low
  (misses count); `coverage` metric = known/active is exposed; below the min-coverage floor the score is
  muted, not a confident high number; a blocked listing still `blocked` + ranked last regardless of fit.
- **No dishonest inflation:** a genuinely poor-fit (many known misses) listing does **not** rise into a good
  band; ordering by fit is monotonic in earned within equal coverage.
- **Re-score:** `rescore_all` repopulates fits + coverage; logged.
- **Welcome:** `/welcome` renders with the provided assets (and a graceful fallback if an asset is missing —
  no broken image); "Enter Nest" → `/`; dismissal is remembered (not shown every load); no auth added.
- **Regression:** existing suite green; the breakdown, NYC gates, dedup, map, compare all unaffected.

## Fossil / rollback
Both tracks additive/reversible. Track A is a new page + assets. Track B is a contained scoring-normalization
change (revert = restore the unconditional denominator) + a template band — the old behavior is one flag
away. No schema change.

## Handoff checklist for the mainline dev chat
1. Read [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + this doc. No amendment.
2. **Track B honesty first-class:** implement mask-unknowns + `coverage` + caveat + min-coverage floor +
   the band; hold the §B3 gate (blocked sinks, no inflation, breakdown visible); `rescore_all` + log.
3. **Track A:** the `/welcome` page with the director's comic assets (drop-in location + graceful
   fallback), "Enter Nest", remembered dismissal, no auth.
4. English-only; write the tests; keep the suite green. **Verify visually** (it's for showing Alyssa) —
   welcome page + listing fits look good *and* a poor/blocked listing still reads honestly.
5. Fill the EVOLUTION_LOG **G11** entry. Nothing merges without the director's approval (I7). *(The director
   is providing the comic assets — the welcome page can't be finished without them.)*

## EVOLUTION_LOG G11 entry — skeleton (fill on ship)
```
### G11 — Welcome screen + honest fit-score calibration

- Generation ID: G11
- Parent version(s): G10.1
- Child variants: none — small human-specified 2-track presentation generation (Open).
- Mutation description: §5 UX — a no-auth welcome/splash page (Alyssa-themed comics) + an honest fit
  recalibration (mask unknown dimensions from the denominator + coverage caveat + min-coverage floor +
  a band label); default engine re-scored.
- Mode: Open. North Star v1.4, no amendment.
- Scores (§4): Gate PASS — [I2: scores raised by removing a missing-data penalty, not inflation; coverage
  caveat + floor guard thin evidence; blocked still sinks; breakdown intact; welcome makes no claims. I5
  fit still traceable + coverage shown. I8]. Fitness: [effort/calm ↑, first impression ↑ for the demo;
  a real scoring artifact fixed].
- Selection result: survived.
- Fossil status: living; the pre-mask denominator behavior is the recorded prior.
- Tests: [N] pass. Visual check: welcome + fits present well; a poor/blocked listing still honest.
- Human notes: [director: small presentation gen to show Alyssa; welcome not login; fix scores honestly
  not fake-inflated; named G11 kept small].
- Next-generation recommendation: back to the arc — G10.x leaves (vision→product surfaces, NYC enrichment)
  / preference elicitation on real text+vision data.
```
