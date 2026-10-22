# G18 — Read the listing: grounded evidence from the Notes text into the scored fields

**Design doc (approved by the Human 2026-10-07; built on `feat/g18-note-evidence`, not merged).** §0–§5
are the design; §6–§8 record what was built, the review of the build and the tests; §9–§11 hold what is
deliberately left out, what is open for the Human and how to roll back. Appendix A records the adversarial
review of this plan itself.
Parent: G17 (`b207097`, branch `feat/g17-multi-database`, not yet on `main`). Lineage
`…→G15.3→G16→G17→G18`. Mode: **Open / complement** — one new capability on the spine, no tournament
(NORTH_STAR §5 v1.3); the extraction *method* was a substitute choice the Human picked directly (§2, D1).
Governed by NORTH_STAR v1.4 and DATA_COLLECTION_NORTH_STAR; no amendment.

---

## 0. Boundary and the honesty spine (read first)

- **The scorer's formula, weights and constants do not change.** `shrink_fit`, `MIN_COVERAGE`,
  `MIN_CONFIDENT` and the preference specs are untouched. A fit moves only because evidence the store
  already holds now reaches a dimension that read "unknown".
- **Exactly two domain-rule corrections, both I2 fixes the Human approved:**
  1. the high walk-up deal-breaker no longer reads "clear" when we know nothing (§3.8, D13);
  2. NYC-law flags fire only for listings in the five boroughs (§3.9, D21).
- **Every value has a quote (I2/I5).** Nothing is filled unless a verbatim span of the listing's own text
  supports it. The span is stored and shown next to the value on every surface that shows the value.
- **Negatives count when they are stated (D2).** A missing mention is still unknown, never "no".
- **A human value always wins (I7), in every writer.** A value Alyssa sets is honoured by G18 *and* by the
  existing G15.3 derivation, G16 capture merges and search-card merges, which gain one shared guard
  (§3.6). Without that guard her correction would be refilled on the next capture.
- **Stronger sources outrank weaker ones, and a weaker value never locks out a stronger one** (§3.6
  ladder). A G18 write is a compare-and-swap: it never touches a value someone else has changed since.
- **Nothing is destroyed (I6).** `decision_log` is the one append-only history of every fill, upgrade,
  retraction and correction. Rollback is a logged retraction, not a file restore (§11).
- **Outbound calls are logged and bounded (I3).** The LLM half goes through the `nest/sources/llm.py`
  choke point. Every attempt, including failed ones, is logged and ledgered. It runs only after a live
  capture or when the maker presses a confirmed button, never at start-up, on a dataset switch, a
  backfill or a sync.
- **Vision still does not score** (INV-1/INV-2 untouched). This generation reads text only.
- **English only (I8).** Quotes are stored verbatim; every description in both datasets is English.
  Rule ids, labels and UI copy are English. The Chinese companion stays local (`*.zh.md` is gitignored).

---

## 1. Origin — what is wrong (measured 2026-10-06 on read-only copies of the local databases)

The Human (2026-10-06): many scoring dimensions still read "unknown" (elevator, subway, laundry, …), even
though the listing's Note often states them. The system stores the Note but never reads it.

**1.1 Where the text is.** `Listing.notes` holds the description from a detail-page capture
(`se_detail.description()` → `data_foundation.py:522-524`, or `se_parser` → `streeteasy.py:66`). The same
text is kept in `listing_snapshots.raw_json.description`. Nothing turns it into fields:
- G15.3 derives only from the structured `attributes.amenities` slugs and `transit_proximity`
  (`data_foundation.derive_fills`, `:839-888`).
- G8's `llm_features` reads text but feeds only the dormant `lean_minimal` engine and the pet chip. Its 7
  soft axes cannot express "walk-up", "laundry in building" or a floor. No real listing has ever been
  enriched (archive: 3 seed demos; working: 0).

**1.2 How much it can fix — and how much it cannot.**

| | Working · from Oct 2026 (active, 80) | Archive · Jul–Oct 2026 (677) |
|---|---|---|
| Listings with a real description | **8** | **126** (plus 3 seed demos, 14 synthetic `[from search]` stubs) |
| …of which New Jersey | 0 | 37 (29%) |
| …of which commercial (office, retail, warehouse) | 0 | 9 (all New Jersey) |
| Listings with no description at all | **72 (90%)** — all search-card captures | 548 (81%) |
| Scored dimensions the text could resolve (probe, ±20%) | **13 on 5 listings**, plus a floor and a deal-breaker fill on #4040 | **~122 on ~88 listings** (after dropping ~7 spurious: offices, #157, #444) |

Per dimension (archive / working): elevator or walk-up 11 / 4, laundry 9 / 1, no broker fee 13 / 1,
cats 18 / 3, natural light 64 / 4, rent-stabilized 11 / 0, dishwasher 1 / 0; a stated floor on 10
walk-ups. Six New Jersey listings state 1.5-month deposits and three a $50 application fee — lawful in NJ,
so no NYC flag may fire on them (§3.9).

**The honest ceiling.** In the active dataset 72 of 80 listings are search-card stubs with no
description; the Notes cannot move them until their detail pages are captured (the Human's
`tools/link-opener`). G18 therefore **reads every new description automatically at capture time**.

**1.3 Subway is a separate lever.** The scorer reads `subway_walk_min`. Listings with a description
already have a StreetEasy station distance (G15.3). The gap is listings with **coordinates but no transit
row**: 11 in working (all NYC) and 310 in the archive, of which ~220 are New Jersey with no subway
station within a mile. A full offline MTA station table yields ~11 + ~90 estimates — roughly **10×**
what the Notes can do for this dimension.

**1.4 An honesty bug (I2).** `nyc_rules.is_high_walkup` returns `False` when the building type or floor
is unknown (`nyc_rules.py:34-36`), so the high walk-up deal-breaker reads **"Clear — not triggered" on
79/80 working and 634/677 archive listings** we know nothing about. Listing **#4013** says **"6th floor
walk up. No elevator."**, yet scores 77.5 "Strong match", is not blocked, and is Top-Picks eligible. The
Compare page has its own "Deal-breaker" cell that says "clear" for every non-blocked listing
(`app.py:1616-1617`).

**1.5 Old negation bugs at intake (I2).** Substring rules read negatives as positives, with no provenance:
- `"elevator" in text` matches "No elevator" (`paste.py:91`, `streeteasy.py:103`, `capture.py:156`);
- `streeteasy._laundry` tests "building" before "no laundry", and maps any "washer"+"dryer" to in_unit, so
  "No laundry in building" → in_building and "no washer/dryer" → in_unit (`streeteasy.py:32-37`);
- `"in unit"` matches "in unit 4B" (`paste.py:83`);
- `"rent stabilized"` matches "not rent stabilized" → True (`paste.py:62`);
- the floor regex takes "2nd floor kitchen" / "1st floor commercial space" as the unit's floor
  (`paste.py:95-97`).

---

## 2. The Human's decisions (questionnaires, 2026-10-06)

| # | Question | Human's choice |
|---|---|---|
| D1 | Extraction method | **Hybrid:** a $0 rule lexicon + an LLM, both quote-grounded. If rule and LLM disagree, record a conflict and adopt neither. |
| D2 | Explicit negatives ("No elevator", "No pets", "6th floor walk up", "laundry 1.5 blocks away") | **Count as known "no"**; they may lower a fit or trigger a deal-breaker. |
| D3 | Weight of text-derived values | **Full weight, with the source shown** ("from the listing text: '…'"). |
| D4 | Natural light | **Extract; "bright"/"sunny" counts.** *(Consequence: light will separate listings less.)* |
| D5 | The Note disagrees with an existing value | **A more specific Note may upgrade a *derived* value** (in_building → in_unit), old value kept; **a real contradiction keeps the existing value and shows a conflict**; a human value is never overwritten. |
| D6 | "Pet friendly" / "small pets allowed" | **Cat-friendly, labelled "inferred from 'pet friendly'".** "No pets" → no; "no dogs" / "dogs welcome" alone → unknown. |
| D7 | Laundry "nearby" | **`none`** (no laundry in this building); the must is unmet and the quote says why. |
| D8 | "Rent stabilized" in the Note | **Scored**, shown as **"listing says rent-stabilized — verify with DHCR"**, never "confirmed for this unit". |
| D9 | Targets | **All:** elevator + floor, laundry, subway; broker fee, application fee, deposit; cats, light, dishwasher, rent-stab; bedroom window, ground floor on a busy street; utilities and other move-in fees (display and move-in cost only). |
| D10 | Subway | **Coordinates + a full offline MTA station table**, and **explicit minutes in the Note**. Vague phrases ("steps from") are not turned into numbers. |
| D11 | When the LLM runs | **Automatically in the background after each detail capture**, plus a maker backfill button; cached by text. |
| D12 | LLM backfill scope | **Both datasets** (working + archive). |
| D13 | The high walk-up bug | **Fix it**; unknown reads "could not verify", like every other unknown deal-breaker. |
| D14 | Correction control | **Yes** — every value read from the text can be corrected (yes / no / unknown), logged and undoable. |
| D15 | Old intake negation bugs | **Fix the parsers**; old values without provenance get a **report only**. |
| D16 | Label and branch | **G18**, branch `feat/g18-note-evidence` from `feat/g17-multi-database` (`b207097`); `main` untouched. |
| D17 | Verification | **A gold set** (~60 real descriptions), labelled by independent agents and adjudicated; **the Human spot-checks 10**; target hybrid precision ≥ 95%. |
| D18 | UI | **Breakdown + chips + a "What we read in the description" panel**, quoted spans highlighted, a correction control on each fact. |
| D19 | Review | **Adversarial review until a round confirms nothing new.** |
| D20 | Docs | **English design doc + a local Chinese companion.** |
| D21 | New Jersey listings (29% of archive descriptions) | **NYC-law flags apply only to the five boroughs.** Fees and deposits are still stored as facts. |
| D22 | Where the gold set lives | **The real set stays local** (`data_test/`, never committed; the test fails loudly if it is missing); **a synthetic / paraphrased set is committed** so the polarity tests run everywhere. |
| D23 | Approval-hedged pets ("upon approval", "subject to landlord approval", "case by case") | **Cat-friendly, labelled "with landlord approval".** "Will be considered" / "where applicable" stay unknown. |
| D24 | "Large bedroom with tons of natural light", "a sunny bedroom" | **Bedroom has a window, labelled inferred.** |
| D25 | Spot-check (2026-10-07): "Apt 3A is a 2nd-floor walk-up" | **A text floor that conflicts with the floor implied by a `<digits><letter>` unit (3A → 3) is unknown**; a purely numeric unit (#93) implies no floor. |
| D26 | Spot-check (2026-10-07): "Coop Application fees: $200. Application Processing Fee, $20." | **Several listed application-type fees → their sum** ($220), labelled "sum of listed application fees". |

*Approval (2026-10-07): the Human approved the plan with a $20 LLM budget, asked for a light adversarial
check ("enough to confirm it runs") instead of D19's until-dry rounds, and asked that this version become
the local `main`. The 20-item spot-check (two batches, 5 fee items) passed with one overturn per batch,
giving D25 and D26.*

---

## 3. Design

### 3.1 Data flow and entry points

```
live detail capture (/capture, extension, bookmarklet)
  └ services.ingest_capture
      ├ ingest_detail: _apply_fills → _seed_blocks → apply_derived_signals → write_snapshot
      │                └→ apply_note_evidence(conn, id, text=this capture's description)   [rules, $0]
      ├ commit
      ├ mark the row "LLM reading owed" (own committed write) → best-effort start of the note job
      └ rescore that listing
note job (background) ─ read owed rows of its dataset ─ LLM ─ gates ─ reconcile ─ CAS apply ─ rescore
```

| Entry point | Rules + MTA ($0) | LLM |
|---|---|---|
| Live detail capture | yes, synchronous | **automatic** (owed → background job), within a daily cap |
| Live search-card capture (new or merged) | yes — `apply_derived_signals` + MTA estimate after the unit/building link (also closes a G15.3 gap: a stub in a building that already has transit rows gets StreetEasy's distance) | no (no text) |
| Hub-sync pull | yes, rules on `listings.notes` | no — counted as "not yet read", read only by the maker button |
| `/develop/backfill` (archive replay) | yes; a replayed page never overrides text read from a live capture | **no** |
| Start-up / dataset switch (`databases.prepare`) | the one-time pass (§3.15) | **no** |
| Manual / paste intake | no (her own entries; paste only prefills a form she submits) | no |
| Correction route | n/a | no |
| Maker button (`/develop`, locked) | — | yes, active dataset, count + cost estimate + confirm |

**Rule: no LLM call on deploy, start-up, dataset switch, backfill or sync.** A test monkeypatches the
provider to raise and runs all of those paths over rows with descriptions: zero calls.

### 3.2 Source text

- **The text read is this capture's own `parsed['description']`**, passed explicitly to
  `apply_note_evidence`, which runs *after* `write_snapshot`. "Latest snapshot" is not used: content-hash
  dedup can leave it stale (A→B→A) and archive replays stamp `captured_at = now`.
- Fallbacks: a pass with no capture in hand (the one-time pass, a search-card merge, hub sync) reads the
  text recorded in `attributes.note_evidence.text` (from the last live capture), else `listings.notes`.
- **Excluded sources:** synthetic `"[from search] …"` notes; the seed demos; `source='manual'` notes (her
  own words); ad titles (an ad title like "Sunny 1BR" grounded a G8 light reading).
- A replay (`live=False`) reads its text only when the listing has no recorded G18 text yet; it never
  refreshes or retracts values read from a live capture.
- `note_evidence.text`, `source_field`, `snapshot_id`, `text_hash` and `captured_at` are recorded. The
  facts panel and its highlighting render *this* text (labelled "Listing description as captured
  <date>"), not `listings.notes`, which is not refreshed on re-capture.
- Normalisation is for matching only (curly quotes, dashes, non-breaking spaces, whitespace, "walk - down"
  → "walk-down", "walk -in" → "walk-in"); the stored quote is the original span.
- **Listing-level pre-gates:**
  - *Non-residential* ("office space", "retail space", "commercial space", "warehouse", "corner store",
    "your business"): extract nothing; record `skipped: 'non-residential: "<quote>"'`; show it in the panel.
  - *Another unit's text*: if the text names a unit designator (#2E, Apt 3A, Unit 403) that differs from
    the listing's G16 unit, reject unit-scoped targets (rent-stab, floor, laundry in_unit, dishwasher,
    light, bedroom window) with the reason "text describes unit #2E"; building-scoped facts stand.
    (Archive #157: listing #4E, ad text for #2E.)
- Automatic LLM reading is capped at 4,000 characters (the longest real description is 2,116); a longer
  text gets rules only and waits for the maker button.

### 3.3 The rule half (deterministic, $0)

**Segmentation** (the splitter is specified, because a naive one cuts the flagship facts):
- split on newlines, bullets (`•`, `✔`, `?`-bullets, a `*` or ` - ` only at a list position: line start,
  after `:`, or between list items), and sentence ends `. ! ?` —
- never on `.` between digits ("1.5 blocks", "$150.00") or after an abbreviation (Approx., St., Ave.,
  Apt., No., Sq., ft.);
- a `*` glued to a word ("Allowed *upon approval only") is a footnote that stays with its clause;
- in a fragment over ~300 characters (run-on bullet lists), negation and both-cues checks use a ±8-token
  window around the cue.

**Cue classes per target:** positive cues, negative cues, hedges (→ abstain), scope breakers (→ abstain),
false friends (→ no match), all matched on **word boundaries**.
- A segment with a positive and a negative cue for the same target **abstains**. A positive match inside a
  negative span is masked first ("No Pets allowed" → negative, not both).
- The rule half returns, per target, **a fact, `abstained(reason)` or `silent`** — the reconciler treats
  them differently (§3.5).
- Facts carry `{target, value, quote, span, rule_id, inferred, label}`; `inferred` marks D6/D23/D24.
- The same negation-aware reader replaces the intake substring checks (§3.10).

**Target vocabulary and the mappings that matter** (examples are real corpus phrasings):

| Target (field) | Values | Maps to a value | Yields nothing |
|---|---|---|---|
| `walkup_or_elevator` (col) | elevator / walkup | "elevator building", "• Elevator" → elevator; "No elevator", "walk-up", "3RD FLOOR WALK UP", "N flights" → walkup | "walk-down", "walk-in", "Elevator Building (if applicable)" |
| `floor` (col) | int | an ordinal that modifies the unit/apartment: "6th floor walk up" → 6, "First-floor studio" → 1, "ground floor"/"ground-floor unit" → 1, "top floor of a four-story walk up" → 4 (LLM) | a room or amenity floor ("second-floor lounge", "2nd floor kitchen", "laundry on every floor"); "Walk-up 2 flights" (§5); garden-level / lower level / basement → shown as "at/below grade", floor unset |
| `laundry` (col) | in_unit / in_building / none | **in_unit:** "in-unit washer and dryer", "in-home washer and dryer", "In-unit laundry", a bare "Washer/dryer" in the apartment's feature list. **in_building:** "laundry room", "on-site laundry", "Laundry right in the basement", "Laundromat in building". **`laundry.nearby` → none (D7):** a laundry noun sharing a clause with a proximity locative (next door, N blocks away, a block from, close proximity, nearby, around the corner, along <street>, N-minute walk) and no in-building locative for this building — "Laundry located 1.5 blocks away", "Laundry in building next door", "Laundromat in close proximity" | "In unit W/D is an available upgrade" (→ in_building only if building laundry is also stated); "W/D hookups"; "laundromat" alone is a neutral noun |
| `tenant_broker_fee` + `is_no_fee` (cols) | 0 / amount; True | "NO BROKER FEE!!", "no brokers fee", "No fee"; an explicit FARE disclosure that the renter is not charged ("fee shall be paid by the party that hired the broker") → 0, labelled "per FARE disclosure"; "OP"/"owner pays" only with "broker"/"fee" in the clause | "food co-op", "Co-op board approval", "Co-brokers welcome", "Owner pays heat"; a fee list that merely omits a broker fee; "Fee applies" (shown, amount unknown) |
| `application_fee` (col) | dollars | "$20 application fee per applicant" → 20 | per-occupant / "each" amounts → shown, not summed |
| `security_deposit` (col) | **stated quantity** | "one month security" → 1 month; "1.5 Month's Rent" → 1.5 months; "$2,500 security" → $2,500. Months become dollars at write time from the current rent (§3.6) | months with no known rent |
| `cat_friendly` (attr) | true / false | "cats allowed"; "pet friendly", "pets allowed / welcome / OK", "small pets allowed" → true (inferred, D6); approval hedges → true (inferred, "with landlord approval", D23); "No pets", "No pets of any kind" → false | "NO DOGS", "Large dogs welcome" alone; "No Pet Fees"; "Pet Deposit (where applicable)"; "will be considered" |
| `good_light` (attr) | true / false | "bright", "sunny", "great natural light", "sun-drenched", "south-facing" → true (D4, labelled as the listing's words); "little natural light" → false | "light fixtures", "lighting", "Light Rail", "light industrial", "Sunnyside"; "basement with 2 windows allowing some natural light" |
| `dishwasher` (attr) | true / false | "Microwave & Dishwasher", "-Dishwasher" → true; "no dishwasher" → false | "dishwasher tablets", "dishwasher-ready" |
| `is_rent_stabilized` (col) | true / false | a unit- or lease-scoped statement: "Rent Stabilized", "Rent stabilized lease" → true (D8 label); "not rent stabilized", "market-rate unit" → false | "rent-stabilized building" alone (kept as an unscored building fact: "listing says the building is rent-stabilized — unit not stated") |
| `has_bedroom_window` (attr) | true / false | "windowed bedroom", "bedroom window(s)" → true; "bedroom with … natural light", "a sunny bedroom" → true (inferred, D24); "windowless / interior bedroom" → false (deal-breaker) | "windowed kitchen/bathroom", "bedroom with no closet" |
| `ground_floor_busy_street` (attr) | true / false | "rear-facing … not street-facing", "faces the courtyard" → false; true only when a ground floor and a busy-street frontage are both stated | — |
| `subway_walk_min` (attr) | minutes | a minutes number + a subway line or station in the same clause, with "walk" or "N minutes to <station/line>" and no vehicle word: "7-minute walk to the Briarwood E & F", "3 minutes to M/J/Z Myrtle Ave" (min over several stations) | "steps from", "on the corner", "moments from"; parks, Manhattan, airports; "commute", "ride"; PATH, light rail, Metro-North, bus |
| `utilities_included` (col) | text | items with "included" / "owner pays" in negation scope ("heat and hot water included", "hhw"); "Tenant pays …" / "responsible for …" → those items not included; "$150/monthly flat fee for utilities" → not included + `monthly_utility_fee` (displayed beside the rent, never in within_budget) | — |
| `other_move_in_fees` (attr) | `[{label, amount, refundable}]` | written only when the attribute is absent; compared by membership otherwise; "$250 refundable move-in deposit" → refundable true | move-out fees; per-occupant / per-window amounts → amount None |

### 3.4 The LLM half (background, logged, cached)

- **The choke point grows additively.** `complete_json` gains optional `timeout`, `max_retries`,
  `reasoning_effort` and `step` keyword arguments, passed to the client only when given, so G8's call and
  `test_g8`'s fake client are unchanged. G18 calls with `timeout=60`, `max_retries=0` (retries in code,
  so each attempt is visible), `reasoning_effort='low'`, `step='note-evidence'`. A failure is
  distinguishable (a typed outcome); G8 keeps mapping it to None.
- **Strict schema:** `facts: [{target, value, scope ∈ {this_unit, building, other_units_or_optional,
  nearby}, quote}]`. Values are strings from each target's vocabulary; deposits are stated quantities
  (months or dollars), never computed. The prompt asks for stated facts only and the sentence or bullet
  that proves each one.
- **Deterministic gates:**
  1. target and value are in the vocabulary;
  2. **the quote is verbatim** (normalised, word boundaries) and is **snapped to the §3.3 segment that
     contains it** — no length minimum, so a one-word bullet ("• Elevator", "No pets") grounds;
     a quote spanning two segments is checked against the smallest covering span;
  3. **polarity:** the rule lexicon's negation detector on that segment must not contradict the value;
  4. **scope:** other_units_or_optional rejected; nearby accepted only for laundry none; building
     accepted for elevator, laundry in_building, pets; **rent-stab requires this_unit**; an LLM laundry
     in_building whose quote contains a proximity locative is rejected;
  5. boilerplate blockers ("(if applicable)", "where applicable", fair-housing sentences);
  6. **typed coercion** per target (bool → True/False, stored 0/1 in bool columns; floor and minutes →
     positive int; money → finite non-negative, cents; categories → enum). A value that does not coerce
     is rejected. (A string "false" written to a bool field would score as true.)
- **Dissent is not discarded.** A fact that passed gates 1, 2, 5 and 6 but failed only gate 3 or 4 still
  reaches the reconciler as *dissent* for its target (§3.5).
- **Cache:** the raw parsed output is cached before the gates under `(text_hash, PROMPT_VERSION, model)`
  in `attributes.note_evidence.llm`; a gate or reconciler fix re-gates it at $0. Only a successful parse
  is cached (an empty fact list is a success); failures are never cached (§3.11).
- **Cost (estimate):** ~$0.002–0.005 per description. One-off: working ≈ $0.04, gold-set evaluation ≈
  $0.2, archive ≈ $0.25–0.63 (126 descriptions) — **about $1 in total**; then ≤ $0.005 per future detail
  capture (the 72 stubs ≤ ~$0.36). Every attempt writes `api_usage` (a failed one with zero tokens,
  status failed). The costs page gets a "note-evidence" line.

### 3.5 The reconciler (rule × LLM, D1)

| Rule | LLM (for the same target) | Result |
|---|---|---|
| v | v | accept, `method: rule+llm` |
| v | not read yet / no key / failed | accept, `method: rule`, badge "LLM pending / unavailable / failed" |
| v | read, nothing for this target | accept, `method: rule`, badge "LLM found nothing" |
| v | a fact rejected by a gate for reasons other than polarity/scope | accept the rule; keep the rejection with its reason |
| v | w ≠ v, or dissent (opposite polarity, or optional/nearby scope) | **adopt neither**; conflict "rule read v, LLM read w"; retract an applied rule value (§3.6) |
| abstained(reason) | v | **adopt neither**; conflict "rule abstained (reason), LLM read v" |
| silent | v (passed all gates) | accept, `method: llm` |
| silent / abstained | rejected or nothing | nothing |

### 3.6 Writing to the scored fields (`apply_note_evidence`)

Values go into the **real fields** (columns or attributes), because `get_field` reads columns first.
Their origin lives in `attributes.derived[target]`, the G15.3 provenance slot:

```json
{"from": "listing_text", "method": "rule+llm", "quote": "6th floor walk up. No elevator.",
 "span": [212, 243], "rule": "elevator.neg", "rules_version": 1, "prompt_version": 1,
 "model": "gpt-5-mini", "inferred": false, "label": null, "value": "walkup",
 "text_hash": "…", "at": "…", "supersedes": null}
```

This is a Human-decided (D3) exception to the G8 docstring convention that LLM output stays in `llm_*`
attributes (`services.py:925-927`); the provenance entry carries the distinction. G8's `llm_*` soft axes
stay as they are.

**Source-strength ladder:** human > structured page field / amenity slug / StreetEasy transit row > MTA
estimate > listing text > nothing.

**The currency rule (compare-and-swap).** A provenance entry governs a field only while
`entry.value == the stored value` — the same test `_estimate_basis` already uses. If another writer
changed the field since, G18 treats it as "parsed, no provenance": keeps it, never refreshes or retracts
it, and moves its own entry to `note_evidence.superseded`.

**Write policy:**

| Current value | Action |
|---|---|
| unknown | fill |
| set by G18 (`listing_text`), still current | refresh; or retract when the text changed or the LLM vetoed — **a retraction restores the `supersedes` entry (value and provenance) when one exists**, else unknown |
| set by G18 but changed since by someone else | keep the new value (currency rule); show the text reading as a conflict |
| `mta_stations` or `listing_text` subway value, and the building now has a StreetEasy transit row | **replace** with the transit-derived value (G15.3 walk rule); the old entry under `supersedes` |
| derived from amenities, and the text is more specific in the same direction (laundry in_building → in_unit) | **upgrade** (D5); the amenity entry under `supersedes` |
| derived, and the text contradicts it | keep; conflict |
| parsed at intake with no provenance, and the text contradicts it | keep; conflict (`kind: intake_no_provenance`, feeds the D15 report) |
| a market field (fee, deposit, application fee, other move-in fees) newer from a structured page | the structured value stands (ladder); the text reading becomes a conflict |
| **set by hand (`from: human`), including an explicit "unknown"** | **never touched — by any writer** |

- **The human lock in every writer.** One predicate, `human_locked(attrs, target)`, is honoured by
  `apply_derived_signals` (locked targets are dropped from its sets *before* its UPDATE, so the pinned pure
  `derive_fills` is unchanged), `_apply_fills` (fill-if-empty, fill-if-null, newest-wins, physical),
  `services._merge_enrich` / `_merge_capture`, the MTA estimate and `apply_note_evidence`. A later source
  that disagrees is recorded as a suggestion ("a capture on <date> shows X"), never written.
- **Deposits** are written as `months × current rent` with `{months, rent_at}` in provenance, recomputed
  whenever `apply_note_evidence` runs and the rent has changed (every rent-writing path now runs it).
- **`other_move_in_fees`** is written only when the attribute is absent; otherwise compared by
  membership on (label, amount); a differing amount is a conflict. Never appended.
- **Conflicts are visible, not buried (I2).** Every G18 conflict on a scored or deal-breaker target:
  - goes to `attributes.note_evidence.conflicts` (not the shared, capped `attributes.conflicts`) and
    `decision_log`;
  - renders on the breakdown line ("disputed: the listing text says X; we kept Y (from amenities)") and as
    a **"disputed" chip state**;
  - adds a zero-weight `warn` flag `text_conflict_<target>`, so cards and Top Picks list it as a downside;
  - for a deal-breaker left unknown by a conflict, replaces "data missing" with "The description is
    ambiguous about … — see What we read".
- **History:** `decision_log` is the only history. `supersedes` is flat (the one value replaced, never a
  chain); `attributes.note_evidence` holds only the current text's facts, rejections, open conflicts, the
  LLM cache and status. A run that changes nothing writes nothing.

### 3.7 Subway from coordinates (D10)

- **The table.** NY Open Data "MTA Subway Stations" (stop name, daytime routes, GTFS lat/lng; ~500 rows),
  vendored as `nest/enrichment/mta_stations.csv` beside `dhcr_sample.csv`, with a header recording the
  source URL, retrieval date, row count and licence; a test pins the row count and checksum. Staten Island
  Railway rows are excluded (not the subway). Offline at runtime, $0.
- **The estimate.** For a listing with coordinates (its own `lat/lng`, else its linked building's,
  following `merged_into`) and **no StreetEasy transit row**: nearest station by haversine → the G15.3 walk
  rule `ceil(ft×1.25/264)` → `subway_walk_min` (`estimate: true`), plus `nearest_subway` / `subway_lines`
  when blank. Label: "est. from map distance · <station>". Provenance `from: mta_stations`.
- **Guards:** no estimate beyond 1 mile, and none outside the five boroughs (D21's locality test) — the
  ~220 New Jersey candidates get none.
- **Where it runs:** the one-time pass, every live search-card capture (after the unit/building link),
  every detail capture, and hub sync — not only once.
- **Precedence:** a StreetEasy transit row replaces an MTA or text value when it appears (§3.6). The
  Note's stated minutes fill only a listing with no coordinates (none today; one synthetic test); when
  both exist the facts panel shows "listing says 7 min · map estimate 9 min".
- **Ships only if accurate:** on the listings that have both coordinates and a StreetEasy distance
  (8 working, 106 archive), the median |MTA estimate − StreetEasy estimate| must be ≤ 1 minute.
- `subway_graph`'s trimmed commute table is left as it is (out of scope); the label names the station so
  a difference from the map's commute text can be explained.

### 3.8 The high walk-up deal-breaker, made honest (D13)

`is_high_walkup` becomes tri-state, in this order:
1. elevator → False;
2. floor known and < `walkup_floor_limit` → False, whatever the building type (a 1st–4th floor unit can
   never be a 5th-floor walk-up);
3. walk-up with floor ≥ limit → True;
4. otherwise → None.

`check_rule` already passes None through; the scorer then emits the existing "Could not verify …"
warning. Fits do not move (deal-breakers carry no weight).
- The **Compare page's "Deal-breaker" cell** reads "unverified" when a deal-breaker is unknown.
- **Deal-breaker lines get evidence too:** `_score_dealbreaker` appends the provenance of its field, or,
  for rule conditions, of a small rule → fields map (high_walkup → walkup_or_elevator, floor). #4013's
  block reads "Triggered: … — from the listing text: '6th floor walk up. No elevator.'".

### 3.9 NYC-law flags only in the five boroughs (D21)

`deposit_over_cap`, `application_fee_high`, `broker_fee_fare` and the DHCR wording apply only when the
listing's locality (G16 `normalize.locality`, with NYC neighbourhoods mapped to their borough) is in the
five boroughs. Outside NYC the facts are still stored and still count toward the move-in total; the flags
do not fire. An unknown locality keeps today's behaviour.

### 3.10 Old intake parsers and the audit (D15)

- `paste.py`, `streeteasy._laundry` / amenity mapping and `capture.py` use the §3.3 negation-aware reader.
  Tests pin "No elevator", "No laundry in building", "no washer/dryer", "in unit 4B", "not rent
  stabilized", "1st floor commercial space", "second-floor lounge".
- `scripts/audit_note_evidence.py` is a **read-only query over the recorded conflicts** of kind
  `intake_no_provenance`, run after the one-time pass — one detector, the reconciler, not a second one.
  Working ≈ 4 candidates, archive ≈ 7. It changes nothing.

### 3.11 The background job (D11, D12)

- **Durable per-row state, not an in-memory queue.** The live capture marks
  `attributes.note_evidence.llm = {status: 'owed', text_hash}` in its own committed write, after
  `ingest_capture`'s commit. The note job reads every owed row of its dataset, re-queries on each pass and
  stops on a pass that finds none (the vision-mine live-refresh pattern). Owed rows survive restarts;
  nothing resumes billing at start-up.
- **Only a live capture sets "owed".** Rows never read (hub-pulled, archive, pre-G18) are counted as "not
  yet read" and are read only by the maker button.
- **Non-blocking start.** The capture path tries `start()` with a non-blocking lock; "busy" or
  "dataset-changed" are harmless because the row stays owed. The maker routes call it through
  `run_in_threadpool`, like the vision routes. The capture never waits on `databases._lock`.
- **Apply protocol** (a single JSON `attributes` cell has several writers; the DB is not in WAL mode):
  1. read the text, `text_hash` and cache key, then close the connection;
  2. call the LLM with no transaction open;
  3. `BEGIN IMMEDIATE`, re-read the row; if `text_hash` changed, store nothing and leave it owed;
     otherwise run the full write policy (human lock, currency rule) against the fresh row, merge only
     G18-owned keys, commit, and rescore **that listing** (`score_and_store`).
- **Failures:** status `failed` with attempts and last error; retried with backoff on later passes, at
  most 3 attempts, then shown on `/develop` as "reading failed — retry".
- **Datasets (G17):** a running note job never blocks a switch, archive or create. It is pinned to its
  file and stops at the next listing boundary once that file is no longer active; unfinished rows stay
  owed. The Datasets page shows its line next to the vision one.
- **Caps:** automatic readings ≤ 50 per day per dataset (a setting); reaching it logs one decision_log
  entry; rows over the cap stay owed. A per-dataset setting `note_evidence_llm` (default on) switches the
  LLM half off entirely.
- **The archive run (S8b)** is a one-off development step, not an in-app feature: a script takes an
  explicit registered dataset id, refuses if it is the active one, runs `databases.prepare(path)` (safety
  backup + the one-time pass), prints the count and cost estimate, needs `--confirm`, and calls the note
  job's own run function under `db.pinned(path)`. The active dataset never changes, so Alyssa's captures
  are unaffected.
- **Tests:** a module flag `AUTO_START` is off in `conftest`; an autouse fixture stops and joins any note
  job at teardown; job tests use a fake provider and a synchronous `run_once(ids)`.

### 3.12 What Alyssa sees (D3, D8, D14, D18)

**One helper, `evidence_label(listing, field)`**, returns "from the listing text: '…'", "inferred from
'pet friendly'", "with landlord approval", "est. from map distance · <station>", "listing says 7 min",
"set by hand on <date>" or None — only while the provenance is current. It is used on every surface:
- **Breakdown:** both category and condition modes (laundry showed no provenance before) and deal-breaker
  lines (§3.8). "≈" only for estimates; the existing "est. from station distance" string is unchanged.
- **Chips:** elevator, laundry, pet, rent-stab carry the quote; the pet chip reads `cat_friendly` (the
  field the scorer reads), falling back to G8's `llm_features.pet_friendly` only when unknown; a
  "disputed" state; rent-stab from text says "listing says rent-stabilized — verify with DHCR".
- **Top Picks:** why-reasons carry the label ("Rent-stabilized (listing says)", "Good natural light
  (listing says 'bright')"); "N of 9 factors known (K from the listing's description)"; a pick whose
  confidence rests on an inferred fact says so ("confidence includes an inferred fact: cats, from 'pet
  friendly'").
- **Compare:** rent-stab, broker fee, laundry and building/floor cells get a source suffix; a text-only
  rent-stab or no-fee claim is a hedged win; the Deal-breaker cell reads "unverified" when unknown.
- **The `nyc_rules` rent-stab info flag** says "listing says" for a text-derived value.

**The facts panel** ("What we read in the description") on the detail page: one row per fact (value,
method badge, quote trimmed *around its cue* with ellipses, any conflict), rejected readings collapsed
below, and the mined text with quoted spans `<mark>`ed (escaped). One status line, each with a template
test:

| State | Copy |
|---|---|
| no description | "No description captured yet. Capture the listing's detail page and we will read it." |
| non-residential | "This reads as a commercial listing (\"…\"); we did not score its description." |
| rules done, LLM owed | "Read by rules. AI reading queued." |
| no key / LLM off | "Read by rules only. AI reading not available here." |
| LLM failed | "AI reading failed (<reason>). Rules results shown." |
| read, nothing found | "We read the description and found none of the facts we score." |

Unknown breakdown rows get a hint: "no description captured" or "not stated in the description".

**Correction control (D14)**, per fact and per conflict:
- boolean: yes = confirm, no = the opposite value, unknown = unknown;
- categorical (laundry, building type) and numeric (floor, fees, deposit, minutes): yes = confirm;
  **no = "wrong" with an optional picker** (the vocabulary, or a number); no choice → a human lock with
  value unknown and verdict wrong — never an invented complement (a wrong "in-unit" never becomes "none");
- a human choice on a conflicted target closes that conflict (append-only).

**The route** `POST /listings/{id}/facts` (and its Undo) is PUBLIC like `/reconsider` (the Human's
G15.3 access model), calls `auth.same_origin()` itself (the middleware guards only ADMIN routes), is
dataset-stamped, listed in `ROUTE_POLICY`, and rescores only that listing. Stored:
`{from: human, value, verdict, prior, at}`. **Undo is a compare-and-swap**: it restores the prior value
*and* its prior provenance entry, and refuses with "this value changed since; nothing was undone" if
either moved.

**Feedback trace (logging only, learning unchanged):** the `weight_change` payload gains each nudged
dimension's value and provenance; when a value is later retracted or corrected, the panel notes "this
reading was used in N weight changes (see Memory)".

### 3.13 The gold set and the evaluation (D17, D22)

- **A codebook** (`tests/fixtures/note_gold_codebook.md`, committed) encodes D2, D4, D6, D7, D10, D21,
  D23, D24 and §5 for the labellers and the adjudicator.
- **Two splits, ~60 total.** *Dev*: the 8 working descriptions + the probe's hard cases; the lexicon may be
  tuned on them; they become regression pins. *Held-out*: ≥ 30 archive descriptions drawn by a seeded
  sampler that excludes every listing id named in this doc or the probe; labelled by the agents and
  **sealed from the rule author until the lexicon is frozen at a commit**. Seed and sha256 recorded in §8.
- **Storage (D22):** the real set and the recorded LLM outputs live in `data_test/g18/` (never committed);
  the gold test **fails loudly** if they are missing (skip only under an explicit opt-out variable). A
  **synthetic / paraphrased fixture is committed** pinning every polarity and false-friend case ("No
  elevator", "No laundry in building", "in unit 4B", "No Pet Fees", "co-op", "(if applicable)",
  "1.5 blocks away", "Sunnyside", …) so the zero-wrong-polarity gate runs everywhere.
- **Metric.** A fact is correct iff gold holds the same value (numbers exactly); a different value or a
  gold "unknown" is wrong; abstentions count only toward recall.
- **Gates (on held-out):** rule precision ≥ 95%; **hybrid precision ≥ 95%** computed offline by replaying
  the recorded LLM outputs through the gates and the reconciler; zero wrong values on elevator/walk-up,
  laundry, cats and floor; light reported separately; targets with < 3 gold facts marked "unmeasured —
  covered by synthetic fixtures". If hybrid or LLM-only precision misses 95% on held-out, stop before S8b
  and take it to the Human. A small must-catch recall set (W4070 laundry none, walk-up, cats no; W4013
  walk-up, floor 6) is asserted for the rules half.
- **The Human's spot-check: exactly 10 items**, 5 random held-out + 5 adjudicated high-stakes ones
  (walk-up/floor, laundry, cats, fees), delivered as one multiple-choice form (Chinese instructions,
  English sentence quoted: correct / wrong → should be X / not sure). 0–1 overturned → fix and freeze;
  2+ → revise the codebook, re-adjudicate, draw a fresh 10. Policy questions the codebook does not cover
  become §5 defaults, not spot-check items.

### 3.14 Versions

- **`RULES_VERSION`** (one integer) covers the lexicon, splitter, gates, coercion and reconciler. Rule ids
  carry no version suffix. A test pins a digest of the rule outputs on dev + held-out next to it, so a
  change in outputs without a bump fails. A bump re-runs the one-time pass, which re-gates stored LLM
  output at $0.
- **`PROMPT_VERSION`** covers the prompt, schema and vocabulary; a test pins their hash. A bump **never**
  re-reads automatically: applied facts stay ("read with prompt vN"); only a new capture or the confirmed
  maker button re-reads. The recorded gold LLM outputs carry `PROMPT_VERSION` + model; a mismatch fails
  the test and forces a re-record (≈ $0.2).

### 3.15 The one-time pass (rules + MTA, $0)

- Marker `g18_note_evidence` = `RULES_VERSION`, and `g18_rescore_pending`; both in
  `databases.PER_DATABASE_SETTINGS`.
- **Defers** (logging "G18 waiting for G15.3/G16", never "FAILED") until the G15.3 and G16 markers are
  set, so text never lands before amenities.
- A verified safety backup `backups/nest.pre-[<dataset id>-]g18-<stamp>.db` first; the backup gate
  compares the stored rules version, so a v2 re-run is backed up too; defers if the backup fails.
- One transaction; **one** `decision_log` migration entry whose summary starts with "G18" (never mentions
  "G15.3": existing tests count those) and whose payload holds per-listing `{target: [prior, new, method,
  rule]}`; then a rescore. Wired into the lifespan after G16 and into `databases.prepare`.
- Never calls the LLM. It re-gates cached LLM output when the rules version changed.

### 3.16 Rollback tools

- `scripts/retract_note_evidence.py <dataset> [--method llm]`: for every field whose current provenance is
  `listing_text` (or `mta_stations` without `--method`), and never a human-locked one, restore the
  `supersedes` value or unknown, append a decision_log entry, rescore those listings. Dry-run by default.
- The `note_evidence_llm` setting switches the LLM half off. Tested in S4.

---

## 4. Development plan

**Where the build happens.** In a **separate git worktree** (as G16 was), so `:8964` keeps running G17
from the main tree while the Human captures with the link-opener. Every development run of the G18 branch
pins `NEST_DB_PATH` / `NEST_DATA_DIR` to scratch copies and never points at `data/`.

| Step | What | Depends on | Done when |
|---|---|---|---|
| S0 | Worktree from `b207097`; back up `data/nest.db` + `data/databases/*.db` (`pre-g18`); baseline the suite (708 passed, ~6 min) | — | baseline saved |
| S1 | Codebook; dev + sealed held-out splits; two agent labellers + adjudicator; **the Human's 10-item form** | S0 | seed + sha256 recorded; spot-check passed |
| S2 | `note_evidence.py`: source text, segmenter, lexicon (drafted on dev, then frozen), coercion | S0 (draft), S1 (held-out gate) | held-out rule gate green |
| S3a | `is_high_walkup` tri-state + Compare cell; the five-borough gate for NYC-law flags (D21) | S0 | unknown/low-floor/compare tests |
| S3b | Negation-aware intake parsers; the audit query | S2 | the §3.10 pins green |
| S4 | `apply_note_evidence`: write policy, currency rule, human lock in every writer, upgrades, conflicts + warn flags; hooks (detail, search card, hub sync); the one-time pass; retract tool | S2, S3a | second pass on a scratch copy writes 0 rows; G15.3 pinned tests unchanged; retract tested |
| S5 | Vendored MTA table + estimate + guards | S0 | median \|MTA − StreetEasy\| ≤ 1 min, else not shipped |
| S6 | LLM half: choke-point kwargs, schema, gates, dissent, reconciler, durable owed state, job, caps, maker button | S2, S4 | offline replay + hybrid gate; zero-LLM-call test over every non-live path |
| S7 | UI: `evidence_label` on all surfaces, facts panel + states, highlights, correction + Undo | S4 | one template test per state; cross-site 403 test |
| S8a | **Rehearsal on scratch copies of both datasets**: one-time pass, MTA, gold-set LLM evaluation (≈ $0.2); per-listing before/after diff (fit, band, tier, blocked, Top-Pick rank) | S1–S7 | diff table written |
| S9 | Adversarial review over code and the S8a outputs, until a round confirms nothing new; each fix with a regression test and a mutation check | S8a | a dry round |
| S8b | **Real run, after the Human confirms spend:** same-day before-snapshot; backups; one-time pass on both datasets; LLM backfill of working (job) and archive (script) | S9 | §4 projections restated from the snapshot; spend vs estimate |
| S10 | Fill §6–§8 and refresh the Chinese companion; commit the English doc and code on the branch. **No merge, no push, no deploy** | S8b | — |

**Tests at risk, and how they are kept:**
- G15.3's exact-equality tests (`test_g15_3_data.py:143`, `:152-154`, `:222`, `:229-230`, `:437`, `:440`,
  `:460-472`, `:523`): G18 lives in its own function, marker and flag; the lock filters
  `apply_derived_signals`' sets but leaves `derive_fills` pure; the "est. from station distance" string
  and the "=" for a hand edit are kept.
- Migration-summary matchers (`test_g15_3_data.py:187`, `:547`, `:571`; `test_g15_3_backup.py:60`;
  `test_g16.py:412`): G18 summaries start with "G18" and never mention G15.3; a deferral is not "FAILED".
- G15's pet-chip test `test_pet_abstain_band` (`test_g15.py:79-87`): kept by the fallback in §3.12.
- `test_g17_review.py:302-307` (`PER_DATABASE_SETTINGS`); the automatic write-route inventory
  (`test_g17_round2.py:587-598`); hand-extended copies of the vision job tests
  (`test_g17_round3.py:513`, `:550`) for `/capture` during an archive and for the note-job routes;
  `ROUTE_POLICY` completeness (`test_g15_3_access.py`).
- `test_g8.py:62-111` (the choke point and its fake client): the new kwargs are passed only when given.

**Expected effect** (projected at planning with the repo's scorer on the 80-listing working copy; the
baseline matched the stored scores 80/80; the measured numbers follow the list):
- **#4013** → blocked (6th-floor walk-up), now with the quote on the deal-breaker line.
- **#4070** → from 86.7 "Strong" (Top Pick #3 by fit) to 50.4 "Fair", must unmet (no laundry in the
  building), leaves Top Picks.
- **#4071** → **becomes Top Pick #1** (81.8, confident) — its 5th known dimension is cats, *inferred*
  from "Super Pet Friendly" (D6); the card says so. Without the inference it would be 78.7, thin.
- **#4080** → from #5 to #66 (walk-up learned). **#4011** → from #67 to #4 ("bright and inviting", D4).
- ~11 working subway estimates from coordinates; "could not verify" on the remaining unknown high
  walk-ups; #4040 (first floor) reads clear.
- Archive: ~122 scored dimensions on ~88 listings; ~90 subway estimates; no NYC flag on the New Jersey
  deposits and fees.

**Measured on the rehearsal** (S8a, 2026-10-08: the one-time pass and the LLM backfill on copies of
today's datasets — working 109 listings, archive 677 — with real `gpt-5-mini` readings, then the forced
rules-v4 pass of §7's V6 re-gating them at $0; restated again from the snapshot at S8b):
- **Working (109): 19 listings gained or changed data** (9 from their descriptions, 5 map estimates, 5
  StreetEasy station rows of their building); 18 score changes, 49 rank-only moves; Top Picks eligible
  83 → 81. All 13 descriptions read; the LLM confirmed all 23 rule values (rule → rule+llm), added no
  value and opened no conflict. Open conflicts: 3 (#4001 application fee, page $0 vs "$20 credit check";
  #4040 and #4071 floor vs unit, D25).
- **#4013** → blocked (77.5 → 80.1, 7 known): "Triggered: A high-floor walk-up is exhausting day to day —
  from the listing text: '6th floor walk up. No elevator.'".
- **#4070** → 86.7 "Strong" → 50.4 "Fair" (laundry none from "1.5 blocks away", walk-up, no cats); it
  leaves Top Picks (was #4).
- **#4071** → **Top Pick #4, not #1** (86.7 → 81.8, confident, 5 known) with "confidence includes an
  inferred fact: cats, from 'pet friendly'". The **top 4 are #4006 / #4004 / #4001 / #4071**: the dataset
  grew from 80 to 109 since planning, and #4006 (84.8, 6 known) and #4004 (82.9) reached the confident
  tier from their own descriptions. Its floor is a D25 conflict (unit 3A, "2nd-floor").
- #4080 #6 → #78 (walk-up, floor 1); #4011 #81 → #16 ("bright and inviting", still thin). Working map
  estimates 5 (not ~11: fewer listings have coordinates and no StreetEasy row) + 5 station rows. #4040's
  high walk-up reads "The description is ambiguous about floor" (D25: unit 2A, "First-floor"), not
  "clear". "Could not verify" on the high walk-up: 103 of 109 working, 621 of 677 archive (D13).
- **Archive (677): 194 listings changed** (104 by text, 81 map estimates, 9 station rows); 184 score
  changes (20 thin → confident), no newly blocked listing; 126 descriptions read, **9 skipped as
  commercial** (all 9 commercial ads; rules v2 skipped 6); 90 subway fills; no NYC-law red flag on the
  New Jersey fees and deposits (red-flag listings 7 → 7). After V6: 8 recorded conflicts (4 of them
  utilities, unscored), and the no-window deal-breaker reads "clear" on 6 listings (3 seed demos, 3 rule
  readings), not on the 6 the LLM had inferred.
- LLM spend: working 13 calls $0.0190, archive 120 calls $0.1555 (§8).

---

## 5. Left open (defaults chosen; say if you want otherwise)

1. "Walk-up 2 flights" sets no floor (NYC usage, 2 flights = 3rd floor, disagrees with unit numbers like
   #2B); "garden-level / lower level / basement" are shown as "at/below grade" with the floor unset.
2. A landlord's stated minutes rank below computed distances (§3.7); both are shown.
3. `listings.notes` is not refreshed on re-capture; the panel shows the text actually read.
4. Manual-intake notes and ad titles are not evidence (§3.2).
5. "No fee" sets `is_no_fee = True` together with `tenant_broker_fee = 0`.
6. Non-residential listings are skipped with a visible note; room shares (#484, #654) are left to a later
   listing-type change (§9).
7. Hub-pulled descriptions get rules at once and the LLM only through the maker button (a pull can add up
   to 500 rows).
8. Automatic LLM readings: ≤ 4,000 characters, ≤ 50 per day per dataset.
9. Correction labels say "set by hand on <date>", not "you", because the route is public.
10. The G8 `/develop/enrich` route (synchronous, a known OPERATIONS §2 violation) is left as it is; it
    feeds no score.
11. The confidence stratum is a hard ranking tier (`recommend.py:167-170`); listings that reach 5 known
    dimensions through their text rise above every thin listing (follows from D3; see #4071).
12. More known dimensions mean feedback nudges touch more weights per reaction (`feedback.py:204-215`);
    unchanged behaviour, now traced (§3.12).

## 6. What was built

Branch `feat/g18-note-evidence`: the code in 14 commits on `b207097` (S2 `e7c15d0` … V6 `7ce345f`), then
this document; built in a separate worktree; `main`, production and `:8964` untouched. 47 files, about
13,600 lines added (5,300 of them tests and fixtures), 184 removed.

**New modules.**
- `nest/enrichment/note_evidence.py` — the pure half (stdlib only; a test parses its imports): the
  segmenter, the rule lexicon (positive / negative / hedge / scope / false-friend cues per target, the
  polarity guard), the LLM schema, prompt and six gates, typed coercion, the §3.5 reconciler with D25's
  unit-floor check, and the conflict / value wording every surface uses. `RULES_VERSION = 4`,
  `PROMPT_VERSION = 1`, LLM purpose `note_evidence`.
- `nest/enrichment/mta.py` + the vendored `mta_stations.csv` (475 stations; Staten Island Railway
  excluded; source, date, licence and raw sha256 in its header; checksum pinned): nearest station, the
  G15.3 walk rule, the one-mile and five-borough guards.
- `nest/enrichment/note_llm.py` (one reading: the call, the cache under `(text_hash, PROMPT_VERSION,
  model)`, the read / close / call / `BEGIN IMMEDIATE` / re-read apply protocol) and
  `nest/enrichment/note_jobs.py` (the durable per-row state owed / read / failed / unavailable /
  not_read, the background job, the daily cap, the live-capture hook).
- `nest/enrichment/evidence.py` (`evidence_label` and the per-surface tags, current provenance only) and
  `nest/web/facts_view.py` (the "What we read in the description" panel and its status lines).
- `nest/sources/intake_reader.py` — the negation-aware reader `paste.py`, `streeteasy.py` and
  `capture.py` now use (D15).

**Changed.** `data_foundation.py` (`apply_note_evidence`, `apply_mta_estimate`, `apply_listing_evidence`,
the one-time pass, the human lock and the weak-source takeover in every writer, `correct_fact` /
`undo_fact_correction` with the paired broker-fee correction, `retract_note_evidence`,
`audit_note_conflicts`); `services.py` (`apply_evidence`; the detail, search-card and hub-pull hooks;
`run_g18_startup`, wired into the lifespan after G16 and into `databases.prepare`); `nyc_rules.py`
(tri-state `is_high_walkup`; NYC-law flags and DHCR wording only in the five boroughs) and
`normalize.in_five_boroughs`; `weighted_rule_scorer.py` (evidence on breakdown and deal-breaker lines,
zero-weight `text_conflict_<target>` flags, "The description is ambiguous about …"); `chips.py` (quote and
source, the `disputed` state, the pet chip from `cat_friendly`); `recommend.py` (labelled why-reasons,
"K from the listing's description", the inferred-fact note); `app.py` (detail page, Compare sources,
hedged wins and the "unverified" deal-breaker cell); `sources/llm.py` (`complete_json` keyword arguments,
`LLMCallFailed`, every attempt ledgered) and `costs.py` (failed calls); `databases.py`; `feedback.py`
(the weight-change trace).

**Routes** (listed in `ROUTE_POLICY`, dataset-stamped by the G17 middleware): `GET /develop/notes`,
`POST /develop/notes/read` (count, cost estimate and a required confirmation), `POST /develop/notes/stop`,
`GET /develop/notes/status` — ADMIN; `POST /listings/{id}/facts` and `POST /listings/{id}/facts/undo` —
PUBLIC with their own same-origin check, rescoring that listing only. A Develop tab "Descriptions"; the
Datasets page shows the note job's line and the unread count.

**Scripts.** `retract_note_evidence.py` (rollback; dry run by default; `--method llm`),
`audit_note_evidence.py` (the D15 read-only report), `run_note_evidence_dataset.py` (the archive's LLM
run: refuses the active dataset, prints the estimate, needs `--confirm`), `eval_note_evidence.py` (records
the gold set's raw LLM outputs).

**Settings and markers** (per dataset, all in `databases.PER_DATABASE_SETTINGS`): `g18_note_evidence`
(the RULES_VERSION the one-time pass ran with — a bump re-runs it with a backup and re-gates cached LLM
output at $0), `g18_rescore_pending`, `note_evidence_llm` (absent = on), `note_evidence_daily_cap`
(absent = 50), `note_evidence_auto_count`.

**Stored shapes.** Values in their real fields; provenance in `attributes.derived[target]` (`from`:
`listing_text` | `mta_stations` | `human` | `structured`, with method, quote, span, cue, rule, versions,
model, label and a flat `supersedes`); `attributes.note_evidence` (the text read and its hash, facts,
rejected readings, display facts, open conflicts, the LLM state and cache); `attributes.lock_suggestions`.
`decision_log` event types `note_evidence` and `correction`, and one `migration` entry per pass starting
"G18 note evidence:"; `api_usage` step `note-evidence`.

## 7. Review of the build

The plan's own adversarial review is Appendix A. For the build the Human asked for a light check
("enough to confirm it runs") instead of D19's until-dry rounds. It ran as verification stages on scratch
copies of both datasets — never `data/`, never the hub — each finding fixed with a regression test and a
mutation check, or recorded as left open.

**Before the review.** INTEGRATE (full suite and a smoke run on a keyless copy): a Nest with no LLM key
said "Not read by the AI yet" with an "LLM pending" badge on every row — a promise it cannot keep; it now
says "AI reading not available here" (`test_status_not_read_depends_on_the_key_here`). V1: D25 and D26
built, the lexicon frozen at `2e6b51b` before the held-out split was first read; the two held-out misses
(A431, A574) recorded, not tuned. V2: the gold set's opt-out variable never reached the
tests (the hermetic conftest dropped it) — fixed and pinned.

**V3 — the rehearsal on copies with real LLM readings** (133 calls, $0.1745; scored LLM-only values right
7 of 14). Fixed in V6 (`7ce345f`, RULES_VERSION 4):

| # | Finding | Fix | Regression tests |
|---|---|---|---|
| R1 | All 6 LLM-only bedroom windows wrong (archive #46, #83, #238, #389, #406, #649: the apartment's light, "a bright one-bedroom"); each a false "Clear" on the no-window deal-breaker (I2) | The bedroom window is adopted from the LLM only as rule+llm; an LLM-only reading is rejected "a deal-breaker inference needs the rule reading" (kept, shown in the panel). D24 needs a bedroom noun in both forms, never "one-bedroom", "four bedroom", "1 bedroom apartment" | `test_v4_an_llm_bedroom_window_is_adopted_only_as_a_confirmation`, `test_v4_d24_never_reads_the_unit_type_compound` ×8, fixture `v4-bw-*` ×9, `test_v4_an_llm_only_bedroom_window_is_never_written_and_shows_why` (write path, deal-breaker, panel) |
| R2 | Move-in deposits read as the security deposit (#609 "$250 refundable move-in deposit" written; #420 "$500 Move-in Coordination Deposit" a spurious "disputed") | A deposit qualified by move-in / pet / key / holding / coordination / admin wording is masked with its amount by the rules and in an LLM quote (gate 2); an amount written only as another deposit's is a grounding failure, so it never vetoes the real reading | `test_v4_an_llm_security_deposit_is_never_another_kind_of_deposit` ×5, `test_v4_a_security_deposit_beside_another_deposit_is_still_read`, fixture `v4-dep-*` ×7 |
| R3 | Rule and LLM agreed on the subway minutes, yet a dispute opened (#255, #438): the LLM's scope "nearby" was a dissent | Gate 4 accepts "nearby" for `subway_walk_min` (a station is always nearby); a different count is still a conflict | `test_v4_an_llm_subway_count_scoped_nearby_agrees_with_the_rules` ×2, `test_v4_a_different_nearby_subway_count_is_still_a_conflict` |
| R4 | 3 of the 9 commercial ads read (#192 "Office-retail-professional space"; #296, #313 kept by "residential buildings" / "a mix of residential and retail") | Hyphenated use lists are a commercial cue; "residential" cancels a skip only when it describes the offered space. All 9 skipped, no residential text | `test_v4_every_commercial_archive_ad_is_skipped_and_no_residential_one` (local copy), `test_v4_non_residential_gate` ×7, fixture `v4-gate-*` ×4 |
| R5 | W4040 "First-floor studio", unit 2A: the gold said floor 1, D25 says unknown | The local dev gold relabelled (the Human's D25) | the gold dev report |
| R6 | Utilities (display only): LLM-only strings 2 of 5 right; 4 rule readings dropped by reading conflicts | Left open — unscored, shown on the detail page | — |
| R7 | #71 laundry: an LLM dissent turns the rules' right "none" into unknown (fit 52.0 → 67.5) | Left open — D1 by design (a disagreement adopts neither; a recall cost) | — |
| R8 | The archive's Top Picks #1 / #3 are Jersey City (D21 stores facts everywhere; the scorer does not gate on locality) | Open — a scope question for the Human, not a G18 defect | — |
| R9 | Pre-existing: "… day to day.." on a Triggered line without evidence; G15.3 station rows over a mile still fill subway (6 rejected rows) | Left — not G18; S5's known asymmetry | — |

**V4 — the light review** (20 listings spot-read against their text and the rulings, 0 wrong facts; the
app run on the rehearsal copy, every page 200, no LLM call; three risk paths: the human lock, the LLM
gate, the currency rule). Fixed in V5 (`c5b95fe`, `0412c5c`, RULES_VERSION 3; mutation checks 16/16):

| # | Finding | Fix | Regression tests |
|---|---|---|---|
| V4-1 must-fix | Negation after the cue read as a positive on the zero-wrong targets ("The building does not have an elevator", "Washer/dryer not permitted", "Not pet friendly", "Rent stabilized: No", "This is not a no fee apartment"); 0 such texts in the data, but rules-only decisions and paste would accept them | Negation forms per target, and a polarity guard: a positive cue with a negator up to 4 tokens before it in its clause, or a closing "no", abstains | `test_v3_negation_never_reads_the_positive` ×26 (rules, rules-only decision, intake), fixture +47 |
| V4-2 should-fix | Gate 3 accepted an LLM positive from a negated quote when the rules had no fact there | A negator within 5 tokens of the target's words in the same clause makes it a dissent | `test_v3_gate_never_accepts_a_positive_from_a_negated_quote` ×6, the clause check |
| V4-3 should-fix | Correcting the broker fee left the text's "no fee" in force (#4013 kept its "No fee" badge) | The paired correction: the partner moves only while the text holds it; one log entry; Undo restores both under compare-and-swap | 4 tests in `test_g18_ui.py` |
| V4-4 cosmetic | Raw enums in the panel and the picker ("walkup", "none") | `show_value` plain words | the UI tests |
| V4-5 cosmetic | "Complete this listing" still asked for a read of a text that was read | Copy for read descriptions | a template test |
| V4-6 cosmetic | Raw "(field=value)" breakdown tags (pre-existing) | Deferred — pinned by G15.3 tests | — |
| V4-7 cosmetic | FARE wording on New Jersey fee flags | Copy by locality | `test_g18_domain.py` +1 |

**V6 — this stage's measurement.** Rule outputs on dev, held-out and the 239 earlier synthetic cases are
byte-identical to v3 apart from the version stamp; only the hybrid moved (dev A237 subway 7 now accepted,
A438's 3 now rule+llm, held-out A238's window rejected). The forced v4 pass on fresh copies of the
rehearsal databases ($0; the cached readings re-gated; no key in the copies): archive 7 listings changed
(6 windows and #609's deposit retracted), recorded conflicts 11 → 8 (#255, #438, #420's deposit closed),
skipped 6 → 9, the no-window "clear" 12 → 6; working unchanged; a second forced pass writes 0 listing
rows. **LLM-only values written to scored fields: 7 of 14 right before, 7 of 7 after** (cats #83,
rent-stabilized #101 and #266, natural light #216 and #242, laundry #395, floor #403); three more LLM-only
readings are right and agree with a stored value (#432 laundry, #649 application fee) or are outranked
by StreetEasy (#237 subway 7). Mutation checks 10/10 killed.

## 8. Tests

- **Suite:** baseline 708 on `b207097` (~6 min) → **1,394 passed, 5 skipped, 0 failed in 286 s** on
  `7ce345f`. The 5 skips are pre-existing and environmental (`test_g9.py` ×4, `test_g15_3_hardening.py:357`:
  captures not on disk). G18 adds 691 tests in seven files: `test_g18_rules.py` 447 (with the 259
  committed synthetic / paraphrased cases, D22), `test_g18_domain.py` 89, `test_g18_ui.py` 45,
  `test_g18_mta.py` 38, `test_g18_apply.py` 36, `test_g18_llm.py` 26, `test_g18_gold.py` 10. No pre-G18
  assertion was weakened; the pinned tests of §4 "Tests at risk" stay green.
- **Pins (§3.14):** `RULES_PIN = (4, d79fa4ef…396f)` over the synthetic fixture; `GOLD_RULES_PIN = (4, dev
  1d8dacd8…0b9b, held-out 78259042…16f1)`; `GOLD_HYBRID_PIN = (4, 1, gpt-5-mini, dev b2978942…c105,
  held-out 3ec93a86…f619)`; `PROMPT_PIN = (1, f02d61ed…67dc)`; the MTA table checksum `0ac63638…bb90`.
  A no-LLM test runs start-up, dataset switch, backfill and sync over rows with descriptions with a
  provider that raises: zero calls.
- **Gold set (D17, D22; local `data_test/g18/`, never committed).** Codebook v1 (sha256 `bfc1734b…5bda`),
  committed with the Human's rulings as v2 `tests/fixtures/note_gold_codebook.md`. Two agent labellers and
  an adjudicator; the Human's spot-check: 20 items in two batches (5 fee items), one overturned per batch
  → D25, D26; the gold then frozen (V6 relabelled W4040's floor to unknown per D25).
  - *Dev:* 33 descriptions (the 13 working ones + 20 named archive hard cases); `texts_dev.jsonl` sha256
    `0fa784dee1a4c37bd3503a7b593fb78801474cd8c9626d428f3fed8b32afad74`.
  - *Held-out:* 32 drawn by `random.Random(18).sample(sorted(pool), 32)` — **seed 18** — from the 33
    archive descriptions not named anywhere in the plan or the research (A52 not drawn);
    `texts_heldout.jsonl` sha256 `2dacaa82a8bcb7790cdbfe672c4f6d55f52c5f43082c656d67c8a625c8173452`;
    sealed from the rule author until the lexicon froze at `2e6b51b`.
  - *Recorded LLM outputs:* 65 (all ok on the first attempt), prompt v1, `gpt-5-mini`; `llm_outputs.jsonl`
    sha256 `09e7fa18…6474`.
- **Results** (precision over every scored target, natural light included; recall = right / gold facts;
  reports in `scratchpad/verify/gold_rules_report.txt` (V1), `gold_hybrid_report.txt` (V2),
  `gold_v6_report.txt` (V6)):

| split | rules precision | rules recall | hybrid precision | hybrid recall | LLM-only facts in the hybrid |
|---|---|---|---|---|---|
| dev, rules v2–v3 | 99/99 = 100% | 97.1% | 97/97 = 100% | 95.1% | 1/1 right |
| dev, rules v4 (W4040 relabelled) | 99/99 = 100% | 98.0% | 99/99 = 100% | 98.0% | 2/2 right |
| held-out, rules v2–v3 | 38/39 = 97.4% | 88.4% | 41/42 = 97.6% | 95.3% | 3/4 right |
| **held-out, rules v4** | **38/39 = 97.4%** | **88.4%** | **41/41 = 100%** | **95.3%** | **3/3 right** |

  Gates on held-out: rules ≥ 95% and hybrid ≥ 95% pass; zero wrong values on walk-up/elevator, laundry,
  cats and floor in every mode. Without natural light: rules 18/19 = 94.7% (the one error, A431's
  application fee from "Security Deposit: $1,750 Application Fee: $20", recorded and not tuned — the hybrid
  turns it into a conflict), hybrid 20/20. Held-out targets with fewer than 3 gold facts are "unmeasured —
  covered by the synthetic fixture".
- **LLM spend (measured in `api_usage`, an ESTIMATE at the price table; 0 failed calls):** gold evaluation
  65 calls, 75,533 / 36,047 tokens, **$0.0910** (estimated $0.07–0.21); rehearsal 133 calls (working 13,
  archive 120), 155,503 / 67,831 tokens, **$0.1745** (estimated $0.14–0.44); the V5 and V6 re-gating $0.
  **$0.27 in all**, of the $20 budget.

## 9. Deliberately left out

- Descriptions for the 72 search-card stubs — that needs detail capture; G18 makes each capture count.
- Vision into the score (INV-1/INV-2 hold); any change to the scorer's formula, weights, shrinkage,
  confidence constants or feedback learning.
- Room shares and other listing-type gaps (#484 "ROOM IN A 3 ROOM APARTMENT", #654 shared kitchen):
  pre-existing; a later generation.
- The dedup card's union fields vs the lead's breakdown (`services.py:209-216`): pre-existing, 0 folds in
  working.
- Merging `subway_graph`'s trimmed commute table with the MTA table.
- Merging to `main`, pushing, deploying, and the `EVOLUTION_LOG` entry — the Human's call (I7) and the
  record niche's work. Production still runs G15.3; G16/G17 would have to land first.

## 10. Open for the Human (I7)

1. **Approve this plan** (or amend any D-row or §5 default).
2. During S1: **the 10-item spot-check form.**
3. Before S8b: **confirm the LLM spend (≈ $1 one-off, then ≤ $0.005 per future capture).**
4. After S10: the D15 audit report (whether to correct any old value); whether weight changes made on a
   later-retracted reading should be reverted; merge, push and deploy.

## 11. Deploy and rollback

- **Code:** branch-only, built in a separate worktree; `main`, production and `:8964` untouched until the
  Human decides.
- **Rollback, preferred (keeps every capture made since):** `retract_note_evidence` (all, or `--method
  llm`) + set `note_evidence_llm` off, or check out `feat/g17-multi-database` — G17 code writes nothing
  further, and the G18 values left in place stay labelled in `attributes.derived`.
- **Backups** (`*.pre-g18.bak` at S0, per-dataset `nest.pre-…g18-*.db` from the one-time pass) are a last
  resort: restoring one **drops every capture, correction and log entry made after it**, so it is preceded
  by a copy of the current databases, as in the G17 runbook.

## 12. Landed (appended 2026-10-09 by the record niche; §9–§11 above are kept as written, I6)

- **The real run (S8b), 2026-10-08 06:20–06:34 UTC, after this document's commit:** the one-time pass and the
  LLM read on both local datasets — working 19 listings changed and 13 descriptions read ($0.0201), archive
  194 changed and 117 read ($0.1541), 0 failed calls — the same counts as the rehearsal. Generation total
  ≈ $0.44 of the $20 budget (gold $0.0910 + rehearsal $0.1745 + real run $0.1742; an ESTIMATE).
- **Main and production, 2026-10-08:** at the Human's word this version became `main` (`ca9739f`, a
  fast-forward), pushed with the three feature branches, and deployed to Railway (deployment `ba869965`,
  SUCCESS 15:11 UTC). The deploy session reported the production start-up pass (rules + MTA, $0): 204
  listings gained data; in-volume backup `/data/backups/nest.pre-g18-20261008-151239.db`; an off-box copy of
  the pre-deploy database `data/backups/nest.prod-pre-g18.20261008.db`. Production's 177 descriptions are not
  yet LLM-read (the locked maker button, ≈ $0.25).
- **The Human's ruling on R8:** New Jersey listings stay in Top Picks.
- **Recorded:** EVOLUTION_LOG "G18" and the shared landing note after it.
- **RULES_VERSION 5 (2026-10-16, branch `fix/g18-bedroom-window`, found while building G20; the Human chose a
  separate fix branch).** `bedroom_window.neg` accepted "has / with" before an optional article, so "Bedroom
  has a window", "Bedroom with windows (and deep closet)" and "Each bedroom has windows" read as NO bedroom
  window and triggered the no_bedroom_window deal-breaker (the local copy of the active dataset had one
  listing blocked this way). "has / with" are now negative only with "no". The 324 gold and fixture texts
  read exactly as under v4 (the v5 digests with the version forced to 4 equal the v4 pins); 12 new
  parametrized cases pin both directions. The bump re-runs the one-time pass at the next start ($0, with
  its safety backup), which re-reads every recorded description with the fixed rule.

---

## Appendix A. Adversarial review of this plan (2026-10-06)

Five independent lenses (code truth, honesty and governance, G15.3/G16/G17 integration, data semantics on
all 134 real descriptions, simplicity and completeness), each finding then attacked by a separate
skeptic. **75 findings: 42 confirmed, 32 partly confirmed, 1 refuted.** All 74 upheld findings are folded
into §0–§11 above. The main corrections:

| Theme | What the first draft got wrong | Where fixed |
|---|---|---|
| Human sovereignty | the human lock lived only in G18; G15.3/G16/search-card writers would refill her corrections | §0, §3.6 |
| Precedence | an MTA or text value would permanently block StreetEasy's own distance and later structured values | §3.6 ladder, §3.7 |
| Currency | a stale provenance entry could refresh text over a newer structured fee ("hiding a FARE fee") | §3.6 currency rule |
| Hook placement | the hook read the previous snapshot on re-capture; replays could become "latest" | §3.1, §3.2 |
| D1 veto | gates silently discarded the LLM's dissent, so rule-vs-LLM disagreements were settled for the rule | §3.4, §3.5 |
| Jurisdiction | 29% of archive descriptions are New Jersey; NYC-law flags would have been false | §3.9 (D21) |
| Semantics | the splitter cut "1.5 blocks"; D7 "nearby" contradicted the blocker list; commercial ads and another unit's text were read as facts; minutes to parks counted as subway | §3.2, §3.3 |
| Types | a string "false" would have scored as true | §3.4 gate 6 |
| Visibility | conflicts lived only in a panel; Top Picks, Compare and the flags hid the source | §3.6, §3.12 |
| Background job | no queue, lost work on restart, possible paid calls from a maker backfill, event-loop freeze, lost writes | §3.1, §3.11 |
| Evaluation | gold set leaked into rule design; no metric, codebook, held-out split, or bound on the Human's load | §3.13 |
| Versions, rollback | no version policy; "partial rollback" retracted nothing; backup restore would drop captures | §3.14, §3.16, §11 |
| Numbers | floor 11 → 10; the app-fee flag is a warning; subway estimates ~319 → ~11 + ~90; Top-Pick moves (#4071 → #1) were missing | §1, §4 |

The single refuted finding claimed intake parsers write free-text values without review; in fact paste
only prefills a form she submits, `streeteasy.map_parsed` reads structured keys, and `BrowserCaptureSource`
has no caller.
