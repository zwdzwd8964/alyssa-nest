# Nest — North Star
### The Evolutionary Constitution of Alyssa's Apartment Finder

**Version 1.4 · 2026-07-03**

---

## 0. What this document is

Nest is not a finished app. It is a **software life-form** meant to keep evolving — from a rough
seed toward a mature organism — through continual variation, selection, retention, culling, and
revival. This North Star is its constitution and its genetic boundary. It governs that evolution.

This is not "a human designs the whole architecture and the AI executes it." It is:

> **The human sets direction, boundaries, the selection mechanism, and the meaning of "better";
> the AI explores and evolves inside that ecosystem.**

The document defines two layers and one governing principle:

- **The Immutable Layer — the genome (§2).** Fixed. Changes *only* by explicit human amendment (§11).
  Any evolution that violates it is rejected outright, no matter what else it improves.
- **The Mutable Layer — the phenotype (§3).** Free to evolve. This is where Nest grows.
- **Above both:** the human is sovereign; the AI is the explorer. Nest serves Alyssa and is never
  optimized for anything else.

Everything from §4 onward is the *machinery* of evolution: how "better" is measured (§4), how each
generation spawns many bold children (§5), how survivors are chosen and failures become fossils
(§6), how the lineage is recorded (§7), how the work is split across agents without polluting each
other (§8), and the full loop that ties it together (§9).

> Treat Nest as something you are growing, not a spec you are executing. The mission is fixed; the
> path is open. The goal is not one successful code generation — it is a mechanism that keeps
> producing better versions.

---

## 1. Mission (immutable)

> **Help Alyssa find a place that genuinely fits her life in New York City — not just filter
> listings, but learn what "home" means to her, and get better at finding it over time.**

Nest is unlike a normal rental app ("apply filters → dump results"). It watches how Alyssa reacts to
real listings, refines its model of her preferences, and grows more accurate. It has memory, a
preference model, and it evolves.

**Its character is fixed: warm, patient, unhurried, and honest.** It is always on her side. It shows
the good *and* the bad of every place clearly, so she can decide — it never nudges her toward a
decision.

---

## 2. The Immutable Layer — the genome (hard limits)

The deep genetic structure. If this layer drifts, the system loses its identity and becomes a
different project. Each principle: stated, justified, tied to where it lives in the code today,
paired with what would violate it.

| ID | Principle | Why it is immutable | Enforced today in | A violation looks like |
|----|-----------|---------------------|-------------------|------------------------|
| **I1** | **Mission fidelity.** Always serve Alyssa's real interests. Never distort results for any other goal (engagement, promoting listings, monetization). | The moment Nest optimizes for anything but her, it stops being hers. | Scoring takes only her preferences + the listing; no external objective exists. | Ranking influenced by ads, referral fees, or "time on app". |
| **I2** | **Honesty.** Never invent listings or data. Always surface downsides, deal-breakers, and red flags actively. A blocked listing ranks low but **stays visible**, never hidden. | A tool that hides risk to look helpful is worse than no tool. | `sources/paste.py` leaves unknowns blank; `domain/nyc_rules.py` emits flags; `services.ranked` sinks but keeps blocked listings. | Guessing a missing rent; hiding a FARE-Act fee flag; dropping deal-breaker listings from view. |
| **I3** | **Privacy — transparency floor** *(minimized, v1.4)*. Locality is no longer required: Nest may use third-party services (maps, geocoding, routing, discovery, …) and send the data those features need, whenever it improves accuracy or experience. The one surviving floor: **nothing is secretly exfiltrated** — whatever leaves the machine is recorded to `decision_log` so Alyssa can always audit it. Her data is only ever used to serve *her* search, never repurposed for another party's goal (that also lives in I1). | Auditability replaces locality; her data is never turned against her interest. | Sending her data **without logging it**, so she cannot see it left; or using it for any goal other than her own search (also breaks I1). |
| **I5** | **Explainability.** Every score and automated decision is explainable in plain terms. No black box she cannot interrogate. | She can only trust — and correct — what she can understand. | `ScoreResult.breakdown` gives one line per preference; the UI shows earned/possible/total and every flag's reason. | A model that outputs a number she cannot trace to reasons. |
| **I6** | **Append-only memory.** Rejected listings ("product fossils") with reasons, the decision log, and the evolutionary lineage (§6, §7) are never destroyed. | Memory is what lets Nest learn and lets Alyssa revisit; conditions change. | No delete path; reject is a status change; `decision_log` is append-only. | Hard-deleting a listing or a generation; trimming/rewriting history. |
| **I7** | **Human sovereignty.** The human sets direction, boundaries, and evaluation; the AI explores within them. Evolution never removes Alyssa's ability to understand, override, or reverse a decision. | This is the entire premise: a human-steered ecosystem, not an autonomous optimizer. | Preferences/settings are hers to edit; every automated change is logged and reversible. | The AI acting on the immutable layer by itself; hiding or removing her controls. |
| **I8** | **English-only artifacts.** All code, comments, docs, UI copy, commits, and working notes are English. | Consistency of the organism's internal language. | The entire codebase and UI are English. | Any non-English string shipped in the project. |

**The lexicographic rule.** The immutable layer is a **gate**, not a trade-off. A change that
violates any principle above is *unfit by definition* — it cannot be redeemed by improving anything
in §3 or §4. Deal-breakers apply to Nest's own evolution exactly as they apply to listings.

> **Retired principle — I4.** *Rule-abiding data access* was removed from the genome in **v1.2** (see
> the Changelog). The **I3 → I5 gap above is intentional** — principle IDs are never renumbered or
> reused. Data-source strategy now lives in the mutable layer (**M3**). The lawful, non-abusive floor
> it once named — no CAPTCHA/anti-bot evasion, no credential abuse, no abusive-scale crawling — was
> **not** removed with it: that floor is a hard line the AI assistant holds *above* this constitution,
> and it stays in force regardless.

> **Minimized principle — I3 (v1.4).** The original I3 demanded strict locality — "preferences,
> feedback, notes stay local; zero runtime network calls; nothing phoned home." The sovereign amended
> it to a **transparency floor**: third-party services may be used freely for accuracy or experience,
> and the only surviving requirement is that outbound data is **logged and auditable** (I6), never
> secretly exfiltrated. **I1 (mission fidelity) and I2 (honesty) are untouched** and now carry the
> weight the locality rule used to — her data still may never be turned against her interest, and a
> feature that phones out must still be honest about what it does. The assistant's lawful, non-abusive
> floor (above) is unaffected by this privacy change.

---

## 3. The Mutable Layer — the phenotype (where Nest grows)

Stage goals, current priorities, strategies, technical routes, and style. Everything here is free to
evolve, provided it never breaks §2. Each axis names its v0 state, its room to grow, and the exact
code seam the growth attaches to — so evolution is a targeted graft, not open-heart surgery.

| ID | Axis | Current v0 state | Room to evolve | Seam in code |
|----|------|------------------|----------------|--------------|
| **M1** | **Scoring strategy** | `WeightedRuleScorer`: transparent weighted rules, normalized fit. | New engines, better normalization (fix the known "uniform-nudge no-op"), confidence, multi-strategy comparison. | `scoring/` — new `ScoringEngine`, `@register`, select via settings. |
| **M2** | **Preference model & learning** | Bounded multiplicative nudges from like/reject, reason-keyword matched. | Per-listing signals, decay, confidence, learning from *why* not just *what*, latent preferences. | `feedback.py` + `Preference.params`. |
| **M3** | **Listing sources** | Manual + paste + **browser-assisted one-click capture**. | More platforms, official APIs, feeds, richer structured parsing (JSON-LD) — each a new adapter staying within a lawful, non-abusive data practice (no CAPTCHA/anti-bot evasion, no credential abuse, no abusive-scale crawling). | `sources/` — implement `ListingSource`. |
| **M4** | **Domain rules** | NYC §5 heuristics + current thresholds. | Update as laws/market change; new cities; real subway routing. *Flagging red flags stays immutable (I2); thresholds are mutable.* | `domain/nyc_rules.py`. |
| **M5** | **Presentation & UX** | FastAPI + Jinja2 + HTMX; calm, warm styling. | Map view, compare upgrades, saved searches, visualizations, mobile polish. | `web/` templates + `static/`. |
| **M6** | **Feature scope** | The heart loop only. | Map, new-listing alerts, multi-platform intake, multi-strategy comparison — "evolution territory", not v0. | New modules behind existing seams. |
| **M7** | **Data schema & lineage** | Core entities + flexible `attributes`; runtime `decision_log`. | New fields/entities; a dedicated **evolution log** (§7); git-based version control of variants. | `db.py` + `models.py` + repo. |
| **M8** | **Tech stack & topology** | Python · SQLite · FastAPI · HTMX. | Swappable if a combo hatches faster / evolves cleaner — with a stated reason. Keep layer boundaries. | Whole project. |

---

## 4. The Scoring System — the selection pressure

Generating variants is easy; **judging them is the hard, decisive part.** The scoring system is the
"survival of the fittest" rule of this ecosystem. A wrong scoring system evolves the system in the
wrong direction; a single-metric one sacrifices the whole for one number; a vague one lets the AI
talk itself into anything; an unstable one lets the standard drift so no long-term progress forms.

**The one question every score must answer** is not "did this version change?" but:

> **Does this change bring Nest closer to what it should become?**

**Properties the scoring system must hold:** objective · fair · balanced · repeatable · explainable ·
multi-dimensional · reflects this North Star's core goals · **distinguishes surface optimization from
real optimization** (a change that fixes one thing while quietly introducing a worse problem must
score *down*, not up).

**Scoring dimensions for a candidate variant** (weights are per-round and tunable; dimension 0 is a
gate):

0. **Constitutional fidelity (gate).** Respects every §2 principle *and* this North Star. Failing
   this makes the variant unfit regardless of all else.
1. **Serves her real interest.** Helps Alyssa reach a genuinely better *decision*, not just a higher
   number.
2. **Preference-model accuracy.** Predicts her reactions better — measured by replaying the candidate
   over her recorded feedback and her product-fossils, and by held-out reaction prediction.
3. **Honesty & explainability.** Keeps or improves the traceability of every score and flag.
4. **Effort & calm (UX).** Reduces her cognitive load *without* hiding trade-offs.
5. **Robustness.** No regressions; the test suite passes; failure modes are handled.
6. **Simplicity & maintainability.** Clean layers, readable code, low incidental complexity.
7. **Extensibility / evolvability.** Keeps the next change easy.
8. **Innovation.** Opens a genuinely better path (rewarded, but never above the gate).
9. **Risk control.** Reversible, bounded blast radius.

The dimension list is standardized; the **weights** are a mutable, per-round choice recorded in the
evolution log (§7). Non-trivial variants get an **adversarial self-review** that first tries to
*refute* the claim of improvement (as was run on v0) before any score is trusted.

---

## 5. How generations are produced — many bold children, two modes

**Do not iterate linearly.** A single tweaked version per round is ordinary iteration, not
evolution, and it stalls in local optima. Each generation — especially in Open mode — should spawn
**several children**, each pushing a *different* mutation direction, then let them compete under §4.
Children are allowed — encouraged — to be **bold**: if every child is a timid delta, nothing new is
discovered.

**Child-generation protocol.** Within a generation, children should span distinct directions rather
than being superficially-different-but-essentially-same. Nest's palette of directions:

- Conservative refinement · Bold restructure · UX-first · Preference-learning-first ·
  Domain-intelligence-first (NYC/commute) · New-source / intake-first · Simplification ·
  Risk-control / robustness.

A round need not use all of them, but a healthy Open round covers several.

**The two modes** (the choice between natural and artificial selection):

- **Open — natural selection.** Low direct intervention. The human sets macro parameters, selection
  pressure, and goal direction, then lets the AI generate many children and explore freely.
  *The human does not say how to change it; the human sets the environment and lets it grow.* Best
  when the direction is not fully settled and multiple possibilities are worth exploring. Well-suited
  to incremental requests.
- **Pick — artificial selection.** Higher intervention. The AI produces multiple candidate
  versions / designs / implementations; the human picks which survives, which is kept, which is
  culled — grafting the best ideas of the runners-up. *The AI produces diversity; the human chooses
  direction.* Best for sharp, subjective, or high-stakes choices (UI, product feel, prompt style,
  scoring-strategy selection).

A round declares its mode up front; modes can differ round to round.

**Substitutes vs. complements — when children compete, when they accumulate.** The many-children
tournament above assumes the children are **substitutes**: competing designs for the *same* problem,
where one survives and the rest fossilize (§6). That is the right shape for a sharp design choice —
which scoring engine, which dedup architecture (G2, G4). But much of Nest's growth is **complementary
features** — a map, a commute estimator, feedback recording — that are *additive*: all are kept, none
culls another. Running complements as parallel-then-hybridize charges the full integration cost — an
N-way *semantic* merge of everything that touched the shared substrate (schema, `models`, the listing
card, the ranked/dedup pipeline) — while paying **no** selection dividend, and it blurs the lineage
(§7) into one big merge. So:

- **Substitutes (keep one) → a parallel tournament.** Spawn competing designs, score under §4, merge
  the winner, fossilize the rest. This is what the multi-child machinery above was built for.
- **Complements (keep all) → a sequential spine, with parallel leaves.** Evolve anything that touches
  the shared substrate **one generation at a time** on the mainline, in dependency order, so each
  child rebases onto an already-integrated base — linear cost, clean lineage, small blast radius.
  Genuinely decoupled *leaf* features — ones that touch disjoint code and disjoint schema — may run in
  parallel worktrees purely to compress wall-clock, never for selection. The test for a leaf: it can be
  verified alone, and its merge touches no other child's code semantically.

These are **two independent choices, both declared up front**: substitute-vs-complement decides whether
the children *compete or accumulate*; Open-vs-Pick (above) decides *how much the human steers*.

**Practical substrate.** Parallel children need isolation — git version control with a branch or
worktree per child, scored independently: for **substitutes**, the winner is merged and the rest
fossilized (§6); for **parallel leaves**, each is merged as soon as it independently verifies. Git has
been live since G1, so multi-child evolution and variant-fossils are real.

---

## 6. Selection, memory & fossils — two levels, plus revival

Failure is not deleted; it is remembered. Nest keeps memory at **two levels**:

- **Product fossils (already live in v0).** Rejected *listings* with the reason at the time
  (`status="rejected"` + `feedback_events`). Immutable under **I6**. A place that fails today may fit
  tomorrow.
- **Evolutionary fossils (the system's own record).** Failed or superseded *system variants /
  generations*. A variant that loses this round is not erased — it enters the fossil record with its
  score and its rejection reason. A design that is wrong now (given today's goal, data, model, UI, or
  stage) may become right after conditions change.

So Nest has both "living versions" and "recorded-but-dead versions" — a true fossil record that lets
the system understand where it came from, not just run forward.

**Revival mechanism.** A fossil can come back to life. The rules:

- **Trigger:** a fossil is reconsidered when the environment that made it unfit has changed (new
  goal, new data, new capability, a since-lifted constraint).
- **Who decides:** the human ratifies a revival (a listing revival is already a one-click
  "reconsider"; a variant revival is a human call).
- **Form:** a revived variant returns as a **new branch/candidate**, not silently onto the mainline.
- **Re-score:** it is **re-scored under current §4**, never trusted on its old score.
- **Reason:** the revival records *what changed in the environment* to justify it.

---

## 7. The evolution log — recording the lineage

Runtime memory (`decision_log`) records what the *app* does (intake, scores, feedback, weight
changes). Evolution needs its own record so generations form a traceable lineage, not a pile of
scattered edits. Each generation gets a standardized entry (a near-term M7 build):

```
Generation ID
Parent version(s)
Child variants
Mutation description        (which direction(s) from §5)
Mode                        (Open | Pick)
Scores                      (per §4 dimension, with the round's weights)
Selection result            (survived | culled | frozen)
Rejected reason             (if culled)
Fossil status               (living | fossil | revived-from)
Human notes
Next-generation recommendation
```

From these entries an evolution-history graph can later be generated automatically. Keeping this log
is **I6** applied to the system itself.

---

## 8. The operating model — ecological niches, handoffs, model scheduling

Evolution is run by more than one agent, and context pollution is a real failure mode. Split the work
across **chats/agents that each hold a distinct ecological niche**, cooperating without contaminating
each other. This layer is *process* (mutable, refine as we learn), but it is foundational to running
the ecosystem cleanly.

**The four niches:**

1. **Main chat — mainline development & approval.** Writes code, makes architecture changes, approves
   important operations, controls mainline direction. Must stay clear, stable, focused — not drowned
   in brainstorm or debug noise. *(This chat has been the main chat for hatching Nest v0 and this
   constitution.)*
2. **Debug / Diagnose / Present chat — testing & verification.** Runs tests, reproduces bugs, reads
   errors, verifies features actually work, shows results. Its job is to **protect the main chat**
   from log noise.
3. **Brainstorm chat — divergent exploration.** Idea generation, design debate, direction comparison,
   system philosophy, high-level route calls. Free and imaginative — but must not push unvalidated
   ideas straight onto the mainline.
4. **Version-control / Record chat — lineage & maps.** Evolution-history graphs, architecture-evolution
   records, fossil maintenance, long-term memory. The system's archivist and evolution-historian.

**Handoff protocols (isolate context, transmit the essence):**

- *Debug → Main:* issue summary · repro steps · key logs · root-cause judgment · suggested fix · risk.
- *Brainstorm → Main:* idea list · recommended priority · impact on this North Star · dev-ready or
  long-term reserve.

**Model resource scheduling.** Put the strongest intelligence where it matters; use lighter, faster
models for high-frequency support work.

- *Strongest model (high / x-high / max):* writing code, core architecture, complex/high-risk
  refactors, key system-prompt or North-Star edits, scoring-dimension design, critical version
  selection.
- *Lighter model:* lightweight logging, routine tidying, simple brainstorming, non-critical docs,
  everyday Q&A, low-risk formatting.

**On formalizing this model (a recorded experiment, 2026-07-08 → 2026-07-14).** A formal coordination
bylaw was once enacted under this section — the `.orchestra/` kit: eight specialist roles, hard
constraints, a task board, an append-only event ledger, nine inboxes, an R0→R3 activation ladder, and a
scanner. **It was removed after six days.** The finding, recorded here so it is not rediscovered: the
half that *constrains an agent* paid for itself immediately (a tester forbidden to touch product code
caught a shipped generation whose centrepiece was dead code); the half that *bookkeeps who is doing
what* never once fired — the board was written exactly once, by its own installer, and the event log
held six lines, five of them synthetic. **A coordination ledger is a cache of the operator's attention,
and with a single human principal that attention is not scarce, distributed, or absent — it is fully
present.** The apparatus is preserved, revivable, on branch `orchestra-dormant` (§6: fossils are kept
with the reason they died). Revisit only if a **second human principal** ever joins. The four niches
above, plus the handoff protocols, remain the operating model.

---

## 9. The evolution loop (the whole flow)

```
seed / prototype
   → hatch initial system prompt or code                          (done: system_prompt.md → Nest v0)
   → establish the North Star: direction + boundaries             (this document)
   → choose the mode for the round (Open | Pick)                  (§5)
   → generate MANY bold children, spanning mutation directions    (§5)
   → score every child against the North Star                     (§4, with adversarial self-review)
   → keep the fittest; cull the rest — losers become fossils      (§6)
   → record the generation in the evolution log                   (§7)
   → schedule model strength by task importance                   (§8)
   → keep niches separate via the multi-chat workflow             (§8)
   → the next round is informed by what was recorded              (loop)
```

The value of Nest is not any single prompt or code block — it is this whole set of mechanisms:
hatching, North Star, mutation, multi-child, evaluation, selection, fossils, revival, niche
separation, and model scheduling, combined into a genuinely evolvable agentic system.

---

## 10. The first evolution round

**Recommended starting mode: Open.**

You've said you'll add requirements gradually and want to iterate on this v0 as the bedrock — that is
exactly Open mode's shape: you set the environment (a need, a pressure), Nest spawns several bold
children in the mutable layer, they compete under §4, you steer. **Pick mode** is held in reserve for
the first sharp, subjective, high-stakes decision — the natural candidate being **the scoring
strategy (M1)**, where competing engines are replayed over your fossil record and judged head-to-head.

This is a recommendation, not a rule — the mode is yours to set, per round.

A gentle first-round soil-tilling backlog (all mutable-layer, none touches §2):

- **Initialize git version control** — the substrate for multi-child variants and evolutionary
  fossils (§5, §6).
- **Add the evolution log (M7)** — make each generation's lineage first-class (§7).
- **Fix the known normalized-fit trait (M1)** — let a "like" always be able to move ranking.
- **Whatever *you* bring next.** Your incoming requests are the real driver; the above is low-risk
  tilling while you decide direction.

---

## 11. This document is alive

- **The immutable layer (§1, §2)** changes only by explicit human amendment, logged below. If the AI
  ever believes a principle should change, it may *propose* and argue for an amendment — but may not
  act until Alyssa ratifies it.
- **The scoring dimensions and weights (§4), the mutation palette (§5), the operating model (§8), and
  the mutable-layer catalog (§3)** are refined as we learn — that refinement is itself an Open-mode
  activity, recorded like any other.
- Every version of this North Star is kept; older versions are never erased (**I6** applied to the
  constitution itself).

### Changelog

- **v1.0 — 2026-07-02** — Initial draft, ratified at hatching after Nest v0 passed its adversarial
  self-review. Established the immutable/mutable split, an initial fitness measure, the evolution
  loop, and Open as the recommended first-round mode.
- **v1.1 — 2026-07-02** — Integrated the evolution design philosophy: the scoring system as explicit
  selection pressure with the "surface vs. real optimization" test (§4); multi-child generation with a
  bold mutation protocol (§5); two-level fossils (product + evolutionary) and a revival mechanism
  (§6); a standardized evolution-log format (§7); and the operating model — multi-chat ecological
  niches, handoff protocols, and model resource scheduling (§8).
- **v1.2 — 2026-07-02** — **First constitutional amendment (ratified by Alyssa, the sovereign).**
  **I4 (Rule-abiding data access) removed from the immutable layer.** Data acquisition is no longer a
  genome-level gate; the mutable layer (**M3**) now owns data-source strategy — expanded from
  "manual/paste, offline" to **active, multi-platform acquisition**, first pathway built:
  browser-assisted one-click capture. The lawful, non-abusive floor (no CAPTCHA/anti-bot evasion, no
  credential abuse, no abusive-scale crawling) is **not** removed with I4 — it is a hard line the AI
  assistant holds *above* this constitution regardless. Principle IDs are not renumbered (the I3 → I5
  gap is intentional). This is the amendment process in §11 working as designed.
- **v1.3 — 2026-07-03** — **§5 machinery refinement (Open-mode, per §11 — not an immutable-layer
  amendment).** Distinguished **substitutes** (competing designs for one problem → a parallel
  tournament, one survivor) from **complements** (additive features, all kept → a **sequential spine
  with parallel leaves**). The prior text implicitly treated all evolution as competing children; this
  names when children *accumulate* rather than *compete*, so complementary feature work (map, commute,
  feedback recording) is not run as a costly N-way semantic merge with no selection dividend.
  Substitute-vs-complement (compete or accumulate) is now explicitly independent of Open-vs-Pick (how
  much the human steers). Also corrected the now-stale "Nest is not yet a git repo" note (git live
  since G1).
- **v1.4 — 2026-07-03** — **Second immutable-layer amendment (ratified by Alyssa, the sovereign).**
  **I3 (Privacy) minimized from "strict locality / zero network" to a transparency floor.** Third-party
  services (maps, geocoding, routing, discovery, …) may now be used freely whenever they improve
  accuracy or experience; the sole remaining requirement is that whatever leaves the machine is logged
  to `decision_log` and auditable (I6) — nothing is secretly exfiltrated. Directed by the sovereign to
  enable high-accuracy commute routing and an advanced, beautiful map (G5) **without** locality, compute,
  API-cost, or dependency constraints. **I1 (mission fidelity) and I2 (honesty) are untouched** and now
  hold the guarantees the locality rule used to. Principle IDs are not renumbered. The §11 amendment
  process working as designed.

---

*Nest grows for Alyssa. The mission is fixed; the path is open; the memory is kept; the reasons are
always shown.*
