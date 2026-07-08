# G13 — A "Top Picks" recommendation surface + honest score recalibration (kill the fake 100s)

**Evolution guidance (pre-implementation spec) for Nest's main program.** In the
[EVOLUTION_LOG.md](../EVOLUTION_LOG.md) §7 discipline; fill the G13 entry (skeleton at the end) on ship.
**Two coupled tracks:** a recommendation surface, and the score recalibration that makes it *meaningful*
(without honest scores, a "top N" is arbitrary — see §0).

- **Generation ID:** G13 (not G12.1 — a new topic (recommendation surface + score recalibration) and the
  calibration changes every listing's displayed number → its own traceable lineage entry, I6.)
- **Parent version:** G12 (vision at scale + cost monitor) → lineage `…→G10→G10.1→G11→G12`.
- **Mode:** **Open** — two complementary tracks (no tournament). **Sequential spine: Track B (scoring)
  first**, because Track A ranks on it. Layers: **M1** (score recalibration) · **M5** (Top Picks page +
  welcome teaser) · a light **transparent behavior boost** (rule-based, NOT the M2 learning brain — that's
  later).
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4**.
- **Director's asks (2026-07-06):** **(1)** a recommendation surface — a dedicated page (and/or the welcome
  page) showing the **top-N recommended listings with their links**, independent of the main list — a UX
  lift. **(2)** the fit numbers now read **100 on far too many listings ("太假")** — the scoring must be
  refined again.
- **Director's G13 decisions:** name = **G13**; surface = **a dedicated Top Picks page + a welcome-page
  teaser**; recalibration = **weak Bayesian shrinkage** (thin-evidence lands ~78, not ~60); ranking =
  **fit + behavior weighting** (boost liked/saved, light freshness).

---

## 0. Why the two tracks are one rope (the key insight)

The "everything is 100" problem is **G11's masking overcorrecting.** G11 fixed "scores too low" by masking
unknown dimensions from the denominator (`fit = earned / known_possible`). But ~99% of listings currently
know only **~1 of 9 factors** → `1 satisfied / 1 known = 100%`. The score **ignores how MUCH we know** —
`1/1` and `9/9` both read 100. The "thin" caveat label helped, but the number itself still says 100, which
reads fake.

And this is exactly why the recommendation surface **needs** Track B: **if everything is 100, a "top N" is
arbitrary.** Recalibration re-spreads the distribution so a real ranking exists to recommend from. Fix the
scores, then the surface is honest and useful.

**Binding principle: I2 (honesty).** The recalibration must make scores *more* truthful, not just prettier
in a new direction — thin evidence should read as *uncertain*, strong evidence as *trusted*; a blocked
listing must never be recommended; every recommendation must still show its downsides.

---

## 1. Track B — Score recalibration: weak Bayesian shrinkage (do this FIRST)

Replace the current `fit = 100 · earned / known_possible` with **shrinkage toward a neutral prior**:

```
fit = 100 · (earned + m·p) / (known_possible + m)
```
- `p` = the neutral prior fit (a listing we know nothing about), **≈ 0.60**.
- `m` = prior strength / pseudo-count (how many "virtual average dimensions" of doubt), **≈ 1** — the
  director's **weak-shrinkage** choice. Named constants at the top of the scorer, tunable.

**What it does (the honest properties — verify these in tests):**
- **Thin + satisfied** (`earned=1, known=1`): `(1 + 1·0.6)/(1+1) = 0.80` → **~80**, not 100. "Looks
  promising, but we barely know it."
- **Thin + failed** (`earned=0, known=1`): `(0 + 0.6)/(2) = 0.30` → **~30**. A real thin miss reads low.
- **Nothing known** (`known=0`): `m·p/m = p = 0.60` → the neutral prior (pair with the coverage caveat /
  muted tier from G11 — "0 of 9 known"). Honest "we don't know yet," not a fabricated 0 or 100.
- **Well-documented + all satisfied** (`earned=9, known=9`): `(9+0.6)/(10) = 0.96` → high, and rising with
  evidence.
- **100 becomes structurally (almost) unreachable** — `fit → 100` only as `known → ∞`; a real listing
  approaches but never *is* 100. That's honestly correct: **we can never be 100% certain.** This alone
  kills the fake 100s.

**What it preserves (the I2/I5 gate):**
- **Monotonic** in `earned` at a given coverage; **re-ranks** vs G11 (thin listings sink relative to
  well-documented ones — that's the point, and it makes top-N real).
- **Blocked still sinks + flags** (`services.ranked` orders blocked last; the fit number never rescues a
  deal-breaker).
- **Full breakdown stays visible**; the G11 **coverage meter + "N of 9 factors" caveat + tiers stay** — now
  the number *and* the caveat both carry the confidence.
- **No fake inflation, no fake deflation** — shrinkage is a principled, standard technique (a Bayesian
  average — how ratings handle "5 stars from 1 review"), not a vanity curve.

**Mechanics:** change inside `weighted_rule_v0` (mirror in `lean_minimal_v1` if it shares the
normalization); keep `coverage` in `metrics`; `services.rescore_all` once + log; reversible (revert the
formula). No schema change.

### 1.1 Honest note the director accepted (weak shrinkage → early clustering)
With `m≈1`, thin listings cluster near ~78–80, so **early top-N is differentiated mostly by (a) how well
the one known factor is met, (b) the behavior boost (§2), and (c) the few better-documented listings.** As
G12's vision + more captures raise coverage, the distribution spreads and top-N sharpens. This is expected
and honest — surface it in the UI copy where useful ("more detail sharpens these"). If the director later
wants sharper early separation, raise `m` toward ~3 (thin → ~60).

---

## 2. Track A — The "Top Picks" recommendation surface (M5)

### 2.1 Ranking (fit + a transparent behavior boost)
`rec_score = shrunk_fit + behavior_boost`, over listings that are **not blocked and not rejected**
(deal-breaker/blocked are never recommendable — I2):
- **Behavior boost (transparent, bounded, rule-based — NOT the M2 brain):** a small, capped boost for
  **liked / saved** listings (she and the system agree → they rise), plus **light freshness** (recently
  first-seen). Every boost is **shown on the card** ("boosted: you saved this") so the ranking is
  explainable (I5). The boost is **bounded** so it can never lift a poor/uncertain fit over a genuinely
  strong one, and it **never** un-blocks or hides a red flag.
- N configurable (default ~10–12).

### 2.2 The dedicated page (`/top-picks`, nav under Places)
- A ranked list of the top-N with, per card: thumbnail (G9.1 photos), **shrunk fit + band + coverage
  "N of 9"**, the **top 1–2 reasons** it's here ("8 of 9 factors met · you saved this"), any **red
  flag / caveat** (honesty is not dropped on a "top pick"), and the **links** — Nest detail (`/listings/{id}`)
  **and** the external `url` (the director's "已推荐的链接放出来").
- Honest empties: if too few qualify, say so ("only K places have enough info to recommend yet — capture
  more to sharpen") rather than padding with blocked/thin junk.

### 2.3 The welcome-page teaser (M5, on `/welcome`)
- A small **"Your top picks"** strip (≈3 cards) on the welcome splash, linking to the full `/top-picks`
  page — immediate delight when showing Alyssa, reusing the same ranked data. Graceful if empty.

### 2.4 Honesty gate (Track A)
Never recommend a blocked/deal-breaker listing; always show the card's downsides + coverage caveat; the
behavior boost is transparent + bounded; the top-N reflects the shrunk (honest) fit, not the old 100s.

---

## 3. Gate check
| Principle | Requirement |
|---|---|
| **I2 Honesty** | Shrinkage makes scores truthful (no fake 100s, no fake lows; 100 unreachable); blocked never recommended + still sinks; every recommendation shows downsides + coverage; behavior boost bounded, never hides a flag. |
| **I5 Explainability** | Fit still traces to the breakdown; "why recommended" (reasons + any boost) is shown; coverage visible. |
| **I6 Append-only** | The re-score is logged; nothing deleted; G13 is a traceable entry. |
| **I7 Sovereignty** | She sees every dimension + why a pick is ranked; can act/override. |
| **I1 Mission fidelity** | Recommendations serve only her fit + her own behavior; no external objective. |
| **I8 English** | All code / UI / tests English. |

## 4. Tests
- **Shrinkage math:** `1/1 → ~80`, `0/1 → ~30`, `0 known → 60` (= prior), `9/9 → ~96`; **no listing shows a
  literal 100**; monotonic in earned at fixed coverage; a blocked listing still `blocked` + ranked last
  regardless of fit.
- **Re-score:** `rescore_all` repopulates fits + coverage; logged; existing engine tests updated for the new
  formula.
- **Recommendations:** top-N excludes blocked + rejected; ranked by shrunk fit + bounded boost; a liked
  listing is boosted **but** a liked listing with a red flag still shows the flag and a genuinely stronger
  fit still outranks a boosted weak one; each card carries both links + caveats.
- **Welcome teaser:** renders ≈3 picks linking to `/top-picks`; graceful when too few qualify.
- **Regression:** breakdown, NYC gates, dedup, map, compare unaffected; suite green.

## 5. Fossil / rollback
Additive/reversible: Track B is a one-line formula change (+ two constants) — revert restores G11's masking;
Track A is a new page + teaser + a ranking helper. No schema change; the G10 vision boundary untouched.

## 6. Handoff checklist for the mainline dev chat
1. Read [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + this doc. No amendment.
2. **Track B first:** implement weak shrinkage (`p≈0.6, m≈1`, named/tunable) in `weighted_rule_v0`
   (mirror `lean_minimal_v1` if shared); keep `coverage` + the G11 caveat/tiers; `rescore_all` + log; hold
   the §1 honest properties (no literal 100; blocked sinks; breakdown visible).
3. **Track A:** the `/top-picks` page (rank = shrunk fit + bounded transparent liked/saved+freshness boost,
   exclude blocked/rejected, show reasons + both links + caveats) + a welcome-page teaser strip.
4. English-only; write §4 tests; keep the suite green. **Verify visually** — no fake 100s; top picks read as
   a real, honest ranking; a blocked/flagged listing is never a top pick.
5. Fill the EVOLUTION_LOG **G13** entry. Nothing merges without the director's approval (I7).

## 7. Roadmap
- **G13 (this) — recommendation surface + honest recalibration.** Makes the ranking meaningful and puts a
  curated top-N (with links) in front of Alyssa. Behavior boost is a *transparent rule*, not learning.
- **Next:** integrate vision profile into surfaces + NYC enrichment (still pending) → **G14 preference
  elicitation** (learn by asking) → **G15 real recommendation brain (M1/M2)** consuming text+vision+
  preferences, gated by the G8 eval harness. The G13 rec surface is the seam that brain later plugs into.

## 8. EVOLUTION_LOG G13 entry — skeleton (fill on ship)
```
### G13 — Top Picks recommendation surface + honest score recalibration

- Generation ID: G13
- Parent version(s): G12
- Child variants: none — Open, two complementary tracks (sequential: scoring then surface).
- Mutation description: §5 UX + M1 calibration — weak Bayesian shrinkage (fit = (earned+m·p)/(known+m),
  p≈0.6 m≈1) replaces G11's raw masking so thin evidence reads ~80 not 100 and a literal 100 is
  unreachable; a /top-picks page + welcome teaser ranked by shrunk fit + a bounded transparent liked/saved
  +freshness boost, excluding blocked/rejected, with links + caveats.
- Mode: Open. North Star v1.4, no amendment.
- Scores (§4): Gate PASS — [I2 no fake 100s / no fake lows / blocked never recommended + still sinks /
  downsides shown on picks; I5 fit traceable + "why recommended" shown; I8]. Fitness: [distribution
  re-spread → meaningful top-N; first-impression UX ↑; a real scoring artifact (G11 overcorrection) fixed].
- Selection result: survived.
- Fossil status: living; G11's masking formula is the recorded prior.
- Tests: [N] pass. Visual: no 100s; top picks are an honest ranking; blocked/flagged never a pick.
- Human notes: [director: recommendation page + teaser; 100s too fake → weak shrinkage (thin ~78); rank by
  fit + behavior weighting; named G13].
- Next-generation recommendation: vision→surfaces + NYC enrichment → G14 preference elicitation → G15 brain.
```
