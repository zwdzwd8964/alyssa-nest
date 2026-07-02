# Nest — Evolution Log

**The lineage record of the organism.** Runtime memory (`decision_log`, in the app DB) records what
the *app* does for Alyssa. This log records what the *system's own evolution* does — each generation,
its variants, how they were judged, which survived, and which became fossils.

Keeping this log is **I6 (append-only memory)** applied to Nest itself: entries are appended, never
rewritten or deleted. Git history is the tamper-evident backing store. From these entries an
evolution-history graph can later be generated automatically.

Governed by [NORTH_STAR.md](NORTH_STAR.md) §7. Read the North Star before proposing any change.

---

## Entry format (North Star §7)

Every generation is recorded with these fields:

```
Generation ID              A unique id (G0, G1, …)
Parent version(s)          The generation(s) this one descends from
Child variants             The candidate(s) spawned this generation
Mutation description       Which §5 direction(s) each child pushed
Mode                       Open | Pick   (§5)
Scores                     Per §4 dimension, with this round's weights (gate is dimension 0)
Selection result           survived | culled | frozen
Rejected reason            If culled or frozen
Fossil status              living | fossil | revived-from <id>
Human notes                The sovereign's remarks / decision
Next-generation recommendation
```

Conventions:
- **Living** variants sit on `main` (or a merged branch). **Fossils** are kept — as a git branch/tag,
  a worktree, or (until a variant is branched) a recorded description here — never deleted (**I6**).
- The **constitutional gate (§4 dimension 0)** is pass/fail. A child that fails it is unfit no matter
  what else it improves; it is culled (and fossilized with the reason), never merged.
- Non-trivial variants carry an **adversarial self-review** (an honest attempt to *refute* the claim
  of improvement) before any score is trusted.

---

## Generations

### G0 — Hatching (the root)

- **Generation ID:** G0
- **Parent version(s):** none — hatched from the seed spec `system_prompt.md`
- **Child variants:** Nest **v0** (single hatched organism; the mainline root)
- **Mutation description:** N/A — hatching from a seed spec, not a mutation round
- **Mode:** N/A — predates mode selection; the North Star was ratified at the end of this step
- **Scores:**
  - Gate (§4 dim 0): **PASS** — all immutable principles I1–I8 upheld (local-only data, no runtime
    network, honesty/red-flag surfacing, explainable scoring, append-only memory, English-only).
  - Adversarial self-review: **PASS** at hatching (North Star changelog v1.0).
  - Per-dimension numeric §4 scores were **not** recorded at hatching. (Not invented here — **I2**.)
- **Selection result:** survived
- **Fossil status:** living — the mainline root
- **Human notes:** Locked at hatching (2026-07-02): codename **Nest**; stack FastAPI + SQLite +
  Jinja2/HTMX (HTMX vendored locally); the full heart loop runs end to end; 31 tests pass. See
  `README.md`. North Star drafted (v1.0) and extended to v1.1 (evolution machinery) in this session.
- **Next-generation recommendation:** Establish the evolution substrate (git + this log), then run
  the first evolution round. North Star §10 recommends Open for the first round and reserves Pick for
  the scoring strategy (M1).

### G1 — Substrate: git version control + evolution log

- **Generation ID:** G1
- **Parent version(s):** G0
- **Child variants:** one approved operational graft (no competing children this step)
- **Mutation description:** §5 *Risk-control / robustness* + *evolvability* — install the substrate
  that multi-child evolution and the fossil record depend on:
  - `git init` on branch `main`; G0 committed as the mainline root so future children can branch off
    it and losers can be fossilized as branches/tags (§5, §6).
  - `EVOLUTION_LOG.md` created — the standardized §7 lineage record (M7: data schema & lineage).
  - `.gitignore` already excludes Alyssa's private data (`/data/`), so **I3** holds under version
    control: no listings, feedback, or DB are ever committed.
- **Mode:** Open — a single, human-approved, low-risk soil-tilling step (North Star §10), not a
  competitive round.
- **Scores:**
  - Gate (§4 dim 0): **PASS** — touches no §2 principle; English-only (I8); no runtime behavior or
    network change (I3); append-only and fully reversible (I6, I7).
  - Competitive §4 scoring: N/A for a single-candidate substrate step. Fitness rationale: raises
    *evolvability* (§4 dim 7) and *risk control* (§4 dim 9), and makes §6 fossils and §7 lineage real.
- **Selection result:** survived
- **Fossil status:** living
- **Human notes:** Director chose **Pick** as the mode for the upcoming first real round, with the
  round's target to be **specified by the human** (manual control — the AI produces diversity, the
  human chooses direction; nothing merges to `main` without an explicit pick). This is the human's
  call per I7 and §10 ("the mode is yours to set, per round").
- **Next-generation recommendation:** **G2 — first Pick round.** Await the human's stated need /
  environmental pressure, then spawn several bold, direction-diverse candidates in the mutable layer
  (§3, §5 palette), score each under §4 with an adversarial self-review, present them with a
  recommendation, and let the human pick the survivor; graft the best of the runners-up and fossilize
  the rest.
