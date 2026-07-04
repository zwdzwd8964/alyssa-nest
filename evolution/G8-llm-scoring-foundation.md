# G8 — The brain, phase 1: LLM-assisted feature enrichment + a new explainable scoring engine

**Evolution guidance (pre-implementation spec) for Nest's main program.** In the
[EVOLUTION_LOG.md](../EVOLUTION_LOG.md) §7 discipline; fill the G8 entry (skeleton at the end) on ship.
**This is the first step of a 3–5 generation arc** (the "brain"). Roadmap in §9.

- **Generation ID:** G8
- **Parent version:** G7 (views & polish) → committed lineage `…→G6→G6.1→G7`.
- **Mode:** **Pick** — the North Star **reserved Pick for the M1 scoring strategy** (§10), and the director
  wants a full tournament. G8 runs a **multi-child tournament** of competing **explainable, LLM-augmented
  scoring designs** (substitutes — competing designs for ONE problem, §5 v1.3), judged by replay over
  Alyssa's fossil record. **The full tournament protocol — many bold diverse children · self-score →
  adversarial refuter → head-judge · keep top-N · winner GRAFTS the best of the runners-up (hybridization)
  · losers fossilized — is spelled out in §3.1** (the director's standing tournament requirement).
- **Layers (§3):** **M1** (scoring strategy — the new engine) · **M4** (domain features — LLM-derived
  signals) · **M8** (new dependency: OpenAI SDK — approved) · **M7** (feature cache). **M2 (preference
  *learning*) is explicitly deferred to G9+** — G8 lays the foundation, it does not learn yet.
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4**.
- **Director's vision (2026-07-03/04):** a recommendation system + a **new scoring system** built on
  **multi-parameter + LLM-assisted information processing**, over G8 + the next 3–5 generations. Data
  collection matters, but learning may not pay off — so **measure it**. **LLMs are now fully approved**
  (OpenAI API, **GPT-5**). This reverses G7's "no-LLM" scope lock — for G8+ the brain is in scope.
- **Director's G8 decisions:** **foundation-first** (enrichment + new scoring engine + eval harness now;
  rec-system / preference-learning → G9+); **LLM assists, a transparent function decides** (the I5-safe
  boundary — see §2).

---

## 0. The one architectural principle that keeps this constitutional

Alyssa's data is sparse (one user, limited feedback). Research is clear that this is exactly where **trained
/ collaborative recommenders fail and LLM *content* reasoning wins** — an LLM brings world knowledge, so it
can read a listing's text and extract meaning with little-to-no interaction history
([cold-start-in-LLM-era survey](https://wires.onlinelibrary.wiley.com/doi/10.1002/widm.70068);
[LLM-as-feature-extractor systematic analysis](https://arxiv.org/html/2509.14979v3)). So G8 is **not**
"collect data → train a model." It is:

> **LLM extracts grounded features + drafts explanations → a transparent, inspectable weighted function
> decides the ranking.**

This is both the *better-performing* architecture (LLM feature-extraction + a control-aware rating function
beats plain matrix factorization) **and** the only one that respects the immutable genome:

- **I5 (explainability, immutable) — the binding constraint.** A raw LLM score is a black box she cannot
  interrogate → forbidden. In G8 the LLM never emits the ranking number; it emits **features** (each with a
  cited source) and **draft explanation text**. The `total` is computed by the transparent scoring function
  and every point still traces to a `breakdown` line (the `ScoringEngine` contract already requires this).
- **I2 (honesty) — no hallucinated features.** Every LLM-extracted feature must be **grounded in the
  listing's own text**, carrying the source quote as provenance. If it isn't in the text, the feature is
  **unknown** (the tri-state discipline), never guessed. Research names the specific failure to guard:
  explanations that don't match the actual decision
  ([Beyond Factual Correctness](https://arxiv.org/pdf/2603.03080);
  [Trustworthy Rec in the LLM era](https://arxiv.org/pdf/2606.00540)) — so a **faithfulness check** ties
  each explanation to its real earned/possible.
- **I1 (mission fidelity).** Only her data + listing data go to OpenAI, only to rank *for her*; never
  repurposed. **I3 (v1.4 transparency floor):** every OpenAI call is logged to `decision_log`.
- **The humility test (§4 "surface vs real optimization").** A fancier LLM system that does **not** actually
  help her decide better must score **down**, not up. G8's eval harness (§4 below) exists to catch exactly
  that — the director's own "learning may not help" concern, made measurable.

No amendment needed (v1.4 already permits logged third-party calls; I5/I2/I1 are honored by design, not
weakened).

---

## 1. The LLM adapter (new — mirrors the G5 routing choke-point)

Add `nest/llm/` (or `nest/sources/llm.py`) — an OpenAI adapter modeled on `nest/sources/routing.py`'s
proven pattern:

- **Provider:** OpenAI API, **GPT-5** (model id configurable in settings). Key via `config.get_secret`
  (`OPENAI_API_KEY` / gitignored setting) — never echoed into a response.
- **ONE logged choke-point:** every call passes through a single function that writes a `decision_log`
  entry **at send time** (`event_type="outbound_llm"`, payload = purpose + which listing/field, **never the
  key**), so a call that leaves and then fails is still recorded (v1.4 floor). Reuse the exact discipline in
  `routing.py._logged_get_json`.
- **I1 whitelist:** the request builder accepts only the specific text to analyze — structurally unable to
  ship her preference weights / income / feedback history unless a feature explicitly needs it (and G8's
  extraction needs only the listing's own text).
- **Graceful degrade:** `available()` is False without a key → the whole LLM path no-ops and Nest falls back
  to the existing rule scorer. A network/API error is caught; Nest never crashes on this path.
- **Determinism aids:** low temperature + a strict JSON schema (structured outputs) so extraction is stable
  and parseable.

---

## 2. LLM feature-extraction enrichment (the data foundation)

A per-listing enrichment step (extend `nest/enrichment/`) that turns listing text into **structured,
grounded features**:

- **Input:** the listing's own text — `title`, `notes`, `utilities_included`, description text in
  `attributes`, and any captured detail HTML text. **Not** her private model.
- **Output:** structured features written into the listing's **`attributes`** bag (so the existing
  `get_field` column-then-attributes fallback and preference specs can consume them **with no schema
  change**). Each feature carries **provenance**: `{value, confidence, source_quote, llm_extracted: true,
  model, extracted_at}`. Examples: natural-light likelihood, quiet/loud street, renovated, pet-friendly
  nuance, "vibe" tags, commute-relevant hints — **only when the text supports it**; otherwise the feature is
  absent/unknown.
- **Grounding gate (I2):** a feature with no supporting `source_quote` is dropped to unknown. A small
  post-check verifies the quote actually appears in the source text (guard against fabrication).
- **Cache & cost (M7):** cache per `(listing_id, hash(source_text))`. Extraction runs **once per listing**
  (and only re-runs when the text changes) — **not** on every `rescore_all`. Given cached features, scoring
  is deterministic and free. Log each extraction call. (Cost is not a constraint per the director, but
  caching keeps re-scores instant and reproducible.)
- **Backfill:** a batch action to enrich existing listings (the live DB has ~318), each logged.

---

## 3. The new explainable scoring engine(s) — the Pick tournament

Scoring is already pluggable: `ScoringEngine` ABC (`score(listing, preferences, config) -> ScoreResult`),
`@register`, `get_engine(name)`, selected via the `engine` setting (`config.DEFAULT_ENGINE =
"weighted_rule_v0"`). G8 adds new engine(s) **without touching data/UI**:

- **Candidates (tournament):** several competing **explainable, LLM-augmented** designs, e.g.:
  - *Feature-fusion scorer* — the current weighted-rule machinery, now consuming the LLM-derived
    `attributes` as additional weighted dimensions (minimal, most transparent).
  - *Control-aware scorer* — LLM-extracted "control features" (intent / exploration / active-interest
    clusters) fused into the rating function, per the research
    ([What Matters in LLM-Based Feature Extractors](https://arxiv.org/html/2509.14979v3)).
  - *LLM-explanation-enriched scorer* — same numeric function, but the LLM drafts the per-dimension
    `detail` prose (faithfulness-checked against `earned/possible`).
  - (Design the full slate at tournament time; each must be **fully explainable**.)
- **Hard invariants every candidate must hold (gate):**
  - Produces a normal `ScoreResult` — `total` 0–100, `blocked`, and **every point traceable to a
    `breakdown` `DimensionScore`** (I5). The LLM never emits `total` directly.
  - NYC hard gates unchanged: `domain/nyc_rules` deal-breakers/flags still fire; FARE/budget/40x honesty
    intact; tri-state unknowns never fabricated.
  - Deterministic given cached features; graceful-degrade to `weighted_rule_v0` if the LLM path is off.
  - A **faithfulness check** so explanation text can't contradict the number it explains (I2/I5).
- **Keep `weighted_rule_v0` as the baseline/fossil** — it is the honest control the new engine must beat.

### 3.1 Tournament protocol (the director's standing requirement — North Star §5)

This is a **substitutes** round (competing designs for the *same* problem → a parallel tournament, one
survivor merged, the rest fossilized — §5 v1.3). Run it the way G2/G4/G5/G6/G7 were run:

1. **Many bold children, spanning DISTINCT directions — not timid deltas.** Spawn several genuinely
   different scoring *philosophies* (e.g. feature-fusion / control-aware / explanation-enriched /
   evidence-weighted / preference-elicited-prior / a lean minimal — design the full slate at tournament
   time). §5's rule: if every child is a small delta, nothing new is discovered. Each must be **fully
   explainable** (the §3 gate) — that constraint is the same for all, the *approaches* differ.
2. **Adversarial judging machinery** (the pattern used every prior generation): each child gets a
   **self-score** → an **independent refuter** that actively tries to *refute* its claim of improvement →
   a **head-judge** synthesis. Score under §4's dimensions, with **dim 2 (preference-model accuracy)
   measured by replay over her fossil record** (§4 harness). No score is trusted before the refuter pass.
3. **Keep top-N (top-half), not just the single winner.** Present the ranked slate to the director; the
   losers are **not** discarded sight-unseen — the top runners-up are kept live for grafting.
4. **Winner + GRAFT the best ideas of the runners-up (hybridization / 杂交).** The survivor is not shipped
   in isolation: harvest the strongest mechanisms from the runners-up into it (as G4 shipped
   "sidetable-address **+ all 7 grafts**", G5 "Nest Atlas **+ all grafts**", G6/G7 "winner **+ all
   grafts**"). The graft list is explicit in the EVOLUTION_LOG entry.
5. **Losers → fossils, never deleted (§6/I6), revivable.** Each culled design is recorded with its eval
   score and its rejection reason, so a design that's wrong now (given today's data/model) can be revived
   when conditions change.
6. **The human picks.** The AI produces the diversity + honest scores + the graft proposal; the **director**
   chooses the survivor and ratifies the grafts. Nothing changes the default `engine` without that Pick.

---

## 4. The evaluation harness (first-class — this is how we honor "measure if it helps")

The director's realistic worry ("learning may not pay off") becomes a **measurement**, not a hope. Build a
small **offline replay eval** (a new module + a Develop page):

- **Signal:** replay each candidate engine over Alyssa's **recorded feedback + product fossils**
  (`feedback_events`, rejected listings + reasons) — North Star §4 dim 2 (preference-model accuracy).
- **Metric:** how well each engine's ranking/score agrees with her actual reactions (e.g. liked listings
  rank above rejected; held-out reaction prediction). Report per-engine, side by side, **including the
  `weighted_rule_v0` baseline**.
- **Verdict surfaced honestly:** if the LLM-augmented engine does **not** beat the transparent baseline on
  her data, say so — and it does **not** become default (the humility test). This harness is the seam the
  later gens (G11–12 learning) will reuse.

---

## 5. Gate check
| Principle | Requirement |
|---|---|
| **I5 Explainability** | LLM emits features + draft prose only; transparent function computes `total`; every point in `breakdown`; features carry provenance she can interrogate; faithfulness check. |
| **I2 Honesty** | No hallucinated features (grounding gate + quote-presence check); tri-state unknowns preserved; NYC flags intact. |
| **I1 Mission fidelity** | Only listing text (+ her prefs where a feature needs it) to OpenAI; only to rank for her; never repurposed. |
| **I3 (v1.4 floor)** | Every OpenAI call logged to `decision_log` (`outbound_llm`); key never echoed. |
| **I6 Append-only** | Feature cache + scores additive; old engine kept as fossil; eval results logged. |
| **I7 Sovereignty** | She sees why (breakdown + provenance) and can override; default-engine change is the director's Pick, reversible via the `engine` setting. |
| **I8 English** | All code/UI/tests/prompts English. |

## 6. Tests
- LLM adapter: every call logs an `outbound_llm` decision (mock the client); no key → `available()` False →
  no-op + rule-scorer fallback; API error caught, no crash; key never in any response/log.
- Grounding: a feature with no source-quote (or a quote not in the text) is dropped to unknown; nothing
  fabricated.
- Cache/determinism: extraction runs once per `(listing, text-hash)`; `rescore_all` makes **zero** new LLM
  calls; scoring is identical across runs given cached features.
- New engine: emits a valid `ScoreResult`, `total` traces fully to `breakdown`, NYC deal-breakers still
  block, tri-state unknowns preserved; degrades to `weighted_rule_v0` with no key.
- Faithfulness: explanation text can't claim a dimension helped when `earned == 0` (and vice-versa).
- Eval harness: runs all candidates + baseline over the fossil record and reports comparable metrics; a
  baseline-that-wins is reported honestly.

## 7. Fossil / rollback
Additive: new adapter/engine/cache/eval; the `engine` setting flips default and reverts instantly; old
engine stays living baseline. Record culled tournament designs as fossils (§6/I6) with their eval scores.

## 8. Handoff checklist for the mainline dev chat
1. Read [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + this doc. No amendment (I5/I2/I1 honored by design, §0).
2. Build in order: **LLM adapter (§1)** → **grounded feature enrichment + cache (§2)** → **candidate
   engine(s) (§3)** → **eval harness (§4)**.
3. Run the **Pick tournament per the §3.1 protocol**: many bold diverse children → self-score → adversarial
   refuter → head-judge, scored under §4 (dim 2 = replay over her fossils); **keep top-N**; present the
   ranked slate + baseline to the director; **director picks the survivor and ratifies grafting the best of
   the runners-up (hybridization)**; losers fossilized with scores/reasons. Only the Pick changes the
   default `engine`.
4. English-only; key via `get_secret`; log every OpenAI call (I3 floor); GPT-5 model configurable.
5. Write §6 tests; keep the suite green. **Do not implement M2 preference *learning* yet** (G9+).
6. Fill the EVOLUTION_LOG **G8** entry. Nothing merges / no default-engine change without the director's
   explicit Pick (I7).

## 9. The 3–5 generation "brain" roadmap (recorded so the arc stays coherent)
- **G8 (this) — Foundation.** LLM adapter + grounded feature enrichment + new explainable scoring
  engine(s) via Pick + the eval harness. *No learning yet.*
- **G9 — Preference elicitation + richer feedback capture.** LLM-driven conversational/structured
  preference elicitation (learn her tastes by *asking*, not by waiting for sparse behavior); wire it to the
  G7 feedback channel; log richer interaction signal as fuel.
- **G10 — The recommendation surface.** A real "recommended for you / here's why" experience with faithful
  LLM explanations, over the G8 engine.
- **G11–12 — Learning + evaluation maturity (M2).** Learn weights from accumulated feedback (decay,
  confidence, per-listing signals) — **gated by the G8 eval harness** so we only keep learning that
  provably helps her decide better (the humility test throughout).

## 10. EVOLUTION_LOG G8 entry — skeleton (fill on ship)
```
### G8 — LLM-assisted feature enrichment + new explainable scoring engine (brain, phase 1)

- Generation ID: G8
- Parent version(s): G7
- Child variants: N competing explainable LLM-augmented scoring designs (Pick tournament).
- Mutation description: §5 preference-/domain-intelligence — LLM feature extraction (grounded, cached) +
  a new transparent scoring engine fusing NYC gates + weighted prefs + LLM signals; eval harness. M2
  learning deferred to G9+.
- Mode: Pick (M1 scoring tournament, replayed over her fossil record — §4 dim 2). North Star v1.4, no
  amendment (LLM assists; transparent function decides — I5 held; every OpenAI call logged — I3 floor).
- Scores (§4): Gate PASS — [I5 traceable breakdown, LLM never emits total; I2 grounded features + no
  fabrication + faithfulness check; I1 only listing text sent; I8]. Fitness: [dim 2 accuracy vs baseline —
  the eval-harness numbers; humility test applied — did it actually beat weighted_rule_v0?].
- Selection result: [winning engine] + [grafts harvested from runners-up] / baseline kept as fossil.
- Fossil status: living = [winner + grafts] + weighted_rule_v0 baseline; fossils = [culled designs + their
  eval scores + rejection reasons, revivable].
- Dependencies: OpenAI SDK (GPT-5), approved. Cost: [$ observed, transparency].
- Tests: [N] pass. Eval harness: [winner vs baseline metrics on real feedback/fossils].
- Human notes: [director: foundation-first; LLM-assists-transparent-function-decides; GPT-5 approved;
  measure whether it helps].
- Next-generation recommendation: G9 preference elicitation (learn by asking) + richer feedback capture.
```
