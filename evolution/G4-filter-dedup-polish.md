# G4 — Filter refinement · Deduplication · Visual polish

**Evolution guidance (pre-implementation spec) for Nest's main program.**
This document is the self-contained brief the mainline dev chat implements from. It is written in
the [EVOLUTION_LOG.md](../EVOLUTION_LOG.md) §7 discipline, but it is a *forward* spec: the EVOLUTION_LOG
G4 entry (skeleton at the end) is filled in only when the work actually ships and passes its gate.

- **Generation ID:** G4
- **Parent version:** G3 (StreetEasy capture toolkit)
- **Mode:** Open — a single human-specified, multi-track target (like G3), not a competitive Pick round.
  Pick mode stays reserved for the M1 scoring-strategy head-to-head.
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md). Read it before implementing. The immutable §2 gate
  is pass/fail; a track that fails it is culled no matter what else it improves.
- **Director's stated target (2026-07-02):**
  1. **Filter refinement** — both new honesty-relevant dimensions *and* smoother interaction.
  2. **Deduplication (查重) — the priority track. "Work hard on this."**
  3. **Visual polish (美工)** — a bonus track; Alyssa is an art student. Explicitly *not* required;
     never buy polish with honesty or a slipped dedup/filter track.
- **Director's dedup decisions:** duplicates **collapse into one primary card** (foldable members
  behind it); matching runs at a **loose ("宁多勿漏") detection threshold**.

---

## 0. The one design tension the director's answers create — and how G4 resolves it

The director asked for **loose detection** *and* **collapse-into-one-card**. Applied naïvely, loose
matching + auto-collapse would **hide a genuinely different apartment** behind another card — a direct
breach of **I2 (honesty: never hide a place; always surface it and rank it, don't drop it)** and of the
**G3 "never auto-merge" precedent**.

**G4's resolution — detection is loose, the *action* is confidence-gated:**

| Confidence | How it's detected | What happens | Honesty guarantee |
|---|---|---|---|
| **High** | normalized building + beds match **and** rent within a tight band (±3–4%) **and** no conflicting known field | **Auto-fold** into one primary card | Reversible; badge shows "folded N"; every member's known fees/red flags preserved as a union |
| **Medium / low (the "loose" catch)** | same building + beds, but rent diverges, or unit number missing/conflicting, or a known field conflicts | **Flag only** — a "possible duplicate" link badge; cards **stay separate and visible** | Nothing is ever hidden; Alyssa can confirm-merge or dismiss |

So "loose" governs *what we notice*; confidence governs *what we dare to collapse*. This lets us catch
almost everything (the director's "宁多勿漏") without ever silently burying a real, distinct listing.

**Three collapse invariants that are part of the gate (non-negotiable):**

1. **Union, never erasure.** A folded primary card shows the *union of known* fee / deposit /
   rent-stabilized / red-flag data across all members. A known value on any member can never be dropped
   or overwritten by another member's unknown. (Same spirit as G3's `services._merge_enrich`, applied
   across a cluster instead of search→detail.)
2. **Conflicts are shown, not resolved.** If two members disagree on a *known* value (e.g. rent
   $3,200 vs $3,450, or one says no-fee and one says fee), the primary card displays **both** and marks
   the conflict — it does not pick a winner. A known-field conflict also **blocks auto-fold** (demotes
   the pair to "flag only").
3. **Reversible + logged.** Folding is display-layer grouping over untouched underlying rows. Alyssa can
   split a group or dismiss a suggestion; every confirm/split/dismiss is appended to `decision_log`
   (**I6 append-only memory**). No row is deleted (rejected listings remain fossils — **I6/§6**).

---

## 1. North Star gate check (do this before merging, not after)

| Principle | Impact | Requirement |
|---|---|---|
| **I2 Honesty** | High — dedup collapse + new filters both risk hiding listings | Union-not-erasure, conflict-shown, confidence-gated fold (§0). A filter must *narrow the view*, never *fabricate certainty*: e.g. a `verified-only` filter hides unverified stubs from the current view but must be clearly a filter, not a claim that hidden ones are bad. `no-fee` / `rent-stabilized` filters key off the **tri-state** columns — `NULL` (unknown) must **not** pass a `= true` filter and must not be swept into a `false` bucket. |
| **I3 Privacy** | None if done right | Dedup + filter are **pure local SQL** over stored listings — no network call (mirror `query_listings`' "never touches the network" contract). Do not send anything outward. |
| **I5 Explainability** | Medium | The folded card must say *why* these were grouped ("same building + 2 beds + rent within 3%") and the filter chips must show what's active. A "possible duplicate" badge links to the reason. |
| **I6 Append-only memory** | Medium | Confirm/split/dismiss + any auto-fold decision logged to `decision_log`; nothing deleted. |
| **I7 Human sovereignty** | Medium | Alyssa can always override the grouping (split/confirm/dismiss). Auto-fold is a *default view*, not a lock. |
| **I8 English-only** | Total | All code, comments, UI copy, commit messages, tests in English. (This spec's prose is English; the chat discussion may be Chinese.) |

**Mutable-layer seams touched (§3):** **M5 (UX/presentation)**, **M7 (schema & lineage — the dedup
persistence)**, and lightly **M3** (capture ingest path gains a dedup step). Scoring strategy (M1),
preference model (M2), and data sources (M3 adapters) are **not** changed by G4.

---

## 2. Track A — Deduplication (查重) · the priority

### 2.1 What's there today (real seams)

- **Only exact-URL dedup exists.** `repository.get_listing_by_url(url)` returns the earliest listing at
  an exact URL; `services.ingest_capture` uses it so a detail capture enriches the matching search stub,
  and `services.discover_and_stage` skips URLs already stored. There is **no** cross-listing / cross-URL
  / cross-source dedup. Same apartment under a different URL, a duplicated search card, or the same unit
  on two sources each become separate cards.
- `services._merge_enrich(existing, new_fields)` already implements honesty-safe **fill-unknowns-only**
  merging and is the model to generalize for cluster union (§0 invariant 1).
- `services.ranked(...)` produces the ordered `[(listing, score)]` for the main view — the natural place
  to apply display-layer folding.

### 2.2 The signature + confidence pair (pure functions, unit-testable in isolation)

Put dedup logic in a new pure module, e.g. `nest/domain/dedup.py`, with **no** DB or web dependency
(so it tests like `nyc_rules`):

- `dup_signature(listing) -> tuple` — the **loose** candidate bucket. Recommended key:
  `(normalized_building(address), beds_bucket(bedrooms))`.
  - `normalized_building(address)`: lowercase, strip unit/apt/#/floor suffixes, collapse whitespace,
    normalize street abbreviations (st/street, ave/avenue, e/east …), drop punctuation. Keep it
    deterministic and documented. If address is empty, fall back to `(neighborhood, beds_bucket)` but
    mark such candidates **low confidence** (address is the backbone of a real match).
  - `beds_bucket(bedrooms)`: exact integer bucket; studio (0) is its own bucket.
- `dup_confidence(a, b) -> ("high" | "medium" | "low", reasons: list[str])` — compares within a bucket:
  - **rent proximity**: within ±3–4% → strong; ±10% → medium; beyond → weak.
  - **unit/line number** if parseable from address or `attributes` → exact match strengthens, conflict
    **kills auto-fold** (different unit = different apartment).
  - **sqft** proximity, `unit_type`, floor as tie-breakers.
  - **any conflicting *known* field** (rent far apart, no-fee vs fee, stabilized true vs false) →
    demote to at most "medium" and set a `conflict` reason (blocks auto-fold, §0 invariant 2).
- Keep thresholds as **named constants at the top of the module** with a comment — they are the tuning
  surface if the loose default over-flags in practice.

### 2.3 Persistence (M7) — recommended shape

Alyssa's confirm/split/dismiss decisions must survive (I7 + I6), so grouping cannot be purely on-the-fly.
Recommended, minimal, and consistent with the existing idempotent-migration precedent (the G2 migration):

- Add a nullable **`dup_group_id`** (text/uuid-ish or the canonical member's id) and **`dup_status`**
  (`suggested` | `confirmed` | `dismissed` | `primary`) to `listings`, via an **idempotent G4 migration**
  that no-ops on an already-migrated DB (follow the G2 migration pattern; a fresh DB gets the columns from
  the create-table path). Do **not** renumber or repurpose existing columns.
- *Alternative* the dev chat may prefer: a small `duplicate_links(group_id, listing_id, confidence,
  status, created_at)` side table, leaving `listings` untouched. Either is acceptable; pick one and note
  it in the EVOLUTION_LOG entry. The side table is cleaner for I6 (append-only) — lean that way unless the
  column approach is materially simpler to render.
- Every auto-fold, confirm, split, dismiss → a `decision_log` entry (`event_type="dedup"`), so the
  grouping history is fossil-traceable.

### 2.4 Where dedup runs (two entry points)

1. **At ingest** (`services.ingest_capture`, and `discover_and_stage`): after a new listing is added,
   compute its signature, find same-bucket candidates, score confidence. High-confidence → auto-attach to
   the group (fold); medium/low → record a `suggested` link. This keeps the DB's grouping fresh as
   captures arrive. Exact-URL enrichment (current behavior) stays first and unchanged — dedup only handles
   the *cross-URL / cross-source* case the URL path misses.
2. **On-demand rescan** — a `/duplicates` (or a "Find duplicates" action) route + a
   `repository`/`services` function that rebuilds candidate clusters over all `active`-scope listings.
   Needed because the loose threshold + Alyssa's past dismissals evolve; also lets her review the whole
   suspected set at once. Respect prior `dismissed` decisions (don't re-suggest a pair she rejected).

### 2.5 Display / UX (M5)

- **Main ranked view:** `services.ranked` (or a thin grouping layer over it) folds `confirmed` +
  high-confidence-`suggested` groups into **one primary card** = the union view (§0 invariant 1). Badge:
  "▤ folded N sources — expand". Expanding shows each member with its own source/URL/fees; conflicts
  highlighted. Ranking of the group uses the group's best (or union-recomputed) score — but every member
  is still individually scored underneath; folding is presentation only, never a re-score shortcut.
- **Medium/low suggestions:** cards stay separate; each carries a "possible duplicate ↔" badge linking to
  the counterpart and the reason. Never auto-folded, never hidden.
- **Controls:** on a folded card — "split", "these aren't the same" (dismiss); on a suggestion — "merge",
  "dismiss". All logged.
- A rejected/fossil listing is never pulled into a fold that would resurrect it into the active view; keep
  status semantics (`LISTING_STATUSES`) intact.

### 2.6 Adversarial self-review for Track A (must pass before ship)

Honestly try to *refute* "dedup is safe":
- **Can a real, distinct apartment get hidden?** Only via auto-fold, which requires high confidence + no
  known-field conflict + reversible + badged. Loose catches are flag-only. → mitigated, but the reviewer
  must construct at least one adversarial case (two different units, same building, identical rent, no unit
  number) and confirm it lands as *flag*, not silent fold.
- **Can a fee/red flag disappear in the union?** Only if union logic is wrong. → covered by invariant 1 +
  a test asserting a folded primary shows every member's known fee and every red flag.
- **Does folding corrupt scoring or the honesty tri-state?** Folding is display-only; underlying rows and
  their tri-state columns are untouched. → assert with a test.

---

## 3. Track B — Filter refinement (both dimensions and interaction)

### 3.1 What's there today

`repository.query_listings(...)` already supports: `statuses`, `price_min/max`, `beds_min/max`, `area`
(neighborhood LIKE), `q` (free-text over address/neighborhood/notes/attributes, LIKE-escaped),
`no_fee`, `neighborhoods` (exact set). `repository.facets(...)` returns sidebar aggregates
(neighborhoods+counts, price range, bed buckets). So the skeleton is solid — G4 *extends*, not rebuilds.

### 3.2 New honesty-relevant dimensions (extend `query_listings` + `facets` + the form)

Add filters that respect the **tri-state** contract (unknown ≠ false; `NULL` never passes a `= true`
filter and is never bucketed as `false`):

- **`verified_only`** — show only listings whose decisive fee/deposit fields are known (not stubs). This
  is a *view filter*, labelled as such — it does **not** imply hidden ones are worse (I2).
- **`no_fee`** (exists) + **`rent_stabilized_only`** — keyed on the tri-state columns; unknown excluded
  from the positive filter, and surfaced honestly (e.g. a separate "unknown" count in facets).
- **`max_upfront` / `max_deposit`** — filter on `security_deposit` and the derived move-in cost; because
  cost can be *partially unknown*, an unknown-cost listing must not silently pass a "under $X" filter —
  either exclude it or show it tagged "cost unverified" (reuse the G2 `fees_unverified` flag / partial
  move-in logic in `nyc_rules`).
- **Soft feature filters** from real columns: `laundry` (in_unit/in_building), `walkup_or_elevator`,
  `sqft_min`, `baths` if present. Prefer real columns; only reach into `attributes` for genuinely soft
  flags (mirror `get_field`'s column-then-attributes fallback).
- Extend `facets()` with counts for each new facet so the sidebar shows how many match (and how many are
  "unknown"), keeping the UI honest about coverage.

### 3.3 Interaction upgrade (M5)

- **Instant filtering via HTMX** (HTMX is already vendored locally — no new dependency, I3-safe): filter
  changes re-request the ranked list fragment without a full reload. Degrade gracefully to a normal form
  POST/GET if JS is off (keep the existing form working).
- **Shareable/persistent state:** encode active filters in the URL query so a view is reproducible; keep
  the current GET-based links working. Optionally persist the last filter set via `repository.set_setting`.
- **Active-filter chips** with one-click clear (explainability — I5).
- Keep it **pure-local**: filters never trigger discovery/network (the `ranked(..., filters=...)` →
  `query_listings` path already guarantees this; preserve it).

### 3.4 Adversarial self-review for Track B

- A tri-state filter must not turn "unknown" into a claim. Test: a listing with `is_no_fee = NULL` is
  **absent** from both `no_fee=true` and any "has fee" view, and is visible with no filter.
- `verified_only` must be reversible and clearly a filter, not a quality verdict.

---

## 4. Track C — Visual polish (美工) · bonus, honesty-first

Alyssa is an art student; a system that *looks* considered will be used more. But this track is
**explicitly optional and lowest-priority** — never let it delay or compromise A/B, and never let
aesthetics bury a red flag.

Direction (guidance, not a mandate — the dev chat has latitude):
- Elevate `nest/web/static/style.css` and the templates into one coherent, calm visual system: a
  restrained type scale, generous spacing, a small tasteful palette, clear card hierarchy. Editorial /
  gallery feel over dashboard-dense.
- **Honesty stays visually loud:** red flags, "unverified — capture to confirm", deal-breaker-blocked,
  and dup-conflict markers must remain high-contrast and unmissable — polish may not soften them into
  decoration.
- Self-contained assets only (no external CDN/font/network — I3). System fonts or a locally-vendored
  font; inline SVG icons.
- Accessible contrast (light and dark if feasible); responsive; the wide ranked list must not force
  horizontal page scroll.
- Scope guard: this is a restyle of existing pages (listings, search, capture/intake, the folded card),
  **not** an information-architecture rewrite. If it grows past a restyle, split it into its own later
  generation.

---

## 5. Tests (extends the current 54; all must pass before ship)

- **Dedup pure logic:** `dup_signature` buckets same-building/same-beds together across differing URLs;
  `dup_confidence` returns high for tight rent + same unit, medium/low for divergent rent, and flags a
  known-field conflict (blocks auto-fold).
- **Dedup honesty invariants:** a folded primary shows the union of every member's known fees + every red
  flag; a known-value conflict is shown (both values) and does **not** auto-fold; folding leaves each
  member's row + tri-state columns unchanged; a dismissed pair is not re-suggested; every fold/confirm/
  split/dismiss writes a `decision_log` entry; no listing is deleted.
- **Dedup ingest:** capturing the same apartment under a second URL creates a `suggested`/folded group,
  not a lost listing; exact-URL enrichment path (G3) still works unchanged.
- **Filter tri-state:** `NULL` fee/stabilized excluded from positive filters and from "false" buckets;
  `verified_only` reversible; `max_upfront` doesn't silently pass unknown-cost listings.
- **Filter routes:** HTMX fragment endpoint returns the ranked partial; non-JS form path still works;
  filters never hit the network.
- **Smoke:** run against the real captured StreetEasy data (the G3 saved-search set) and eyeball that
  genuine duplicates fold, distinct-but-similar units only flag, and nothing vanishes.

---

## 6. Fossil / rollback

- Track A/B are additive over `main`; if a track fails its gate, cull *that track*, keep the others.
- The dedup migration must be idempotent and reversible in spirit (columns/side-table are additive; no
  destructive rewrite of existing rows). Fold state lives in the new column/table, so disabling folding
  falls back to the flat list without data loss.
- Record culled sub-designs (e.g. if auto-merge-into-a-single-row was considered and rejected for honesty)
  as fossils in the EVOLUTION_LOG G4 entry, never deleted (§6/I6).

---

## 7. Handoff checklist for the mainline dev chat

1. Read [NORTH_STAR.md](../NORTH_STAR.md) and this doc; confirm the §1 gate before writing code.
2. Implement Track A first (it's the priority), then Track B; Track C only if A/B are solid.
3. Keep everything English-only (I8) and pure-local (I3).
4. Write the tests in §5 alongside the code; keep the suite green (≥ 54 → grows).
5. Run the §5 smoke against real captured data; construct the §2.6 adversarial dedup case explicitly.
6. Fill in the EVOLUTION_LOG **G4** entry below with actual scores, what shipped, fossils, and the
   director's final notes. Nothing merges to `main` without the director's explicit approval (I7).

---

## 8. EVOLUTION_LOG G4 entry — skeleton (fill on ship)

```
### G4 — Filter refinement · Deduplication · Visual polish

- Generation ID: G4
- Parent version(s): G3
- Child variants: none — human-specified Open-mode integration (three tracks: filter, dedup, polish)
- Mutation description: §5 UX + domain-intelligence + risk-control. Cross-listing/cross-source dedup
  (confidence-gated fold), extended tri-state-safe filters + HTMX interaction, optional restyle.
- Mode: Open
- The design tension resolved: loose detection + confidence-gated collapse (see G4 spec §0).
- Scores (§4): Gate PASS/FAIL — [honesty: union-not-erasure, conflict-shown, fold reversible+logged;
  privacy: pure-local; tri-state filters unknown-safe; English; explainable]. Fitness: [serves-her-
  interest ↑ (less clutter, sharper filters), evolvability, effort/calm]. Adversarial self-review: [...]
- Selection result: [survived / track culled]
- Fossil status: living = [...]; fossils = [...]
- Tests: [N] pass. Smoke vs real captured StreetEasy data: [result].
- Human notes: [director's decisions — collapse-into-one-card, loose threshold — and final approval].
- Next-generation recommendation: [e.g. preference-learning from search/save/feedback; per-BBL DHCR
  enrichment; capture robustness vs lazy-loaded cost panels — the standing G2/G3 backlog].
```
