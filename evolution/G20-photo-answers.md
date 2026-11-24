# G20 — Photos answer Alyssa's questions: triage, a questionnaire, reviewable field fills

**Design doc (approved by the Human 2026-10-16; building on `feat/g20-photo-answers`).** §0–§2 hold the boundary, the
measured origin and the Human's decisions; §3 is the design; §4 the plan; §5 what is left open, with
defaults; §6 the later generations this one prepares.
Parent: `main` at `dc7229c` (G19 + Harvest, deployed 2026-10-15). Lineage `…→G18→G19→G20`.
Mode: **complement on the spine, with a substitute tournament inside it** — layers 0 and 1 land in order
(NORTH_STAR §5 v1.3); the method that reads the photos is chosen by a parallel tournament of 3–5
sub-methods, the Human picking the survivor (**Pick**, D11, §3.11). Governed by NORTH_STAR v1.4; no
amendment. **Amends the G14 vision red line INV-1 by the Human's decision D2.** The Chinese review copy
lives outside the repo, as the claude.ai doc "G20 视觉方法论" (I8).

---

## 0. Boundary and the honesty spine (read first)

- **The scorer's formula, weights and constants do not change.** A fit moves only because a photo answer
  fills a preference field that read "unknown" — the path G18 opened for description text.
- **Only six existing fields can be touched:** `has_bedroom_window`, `dishwasher`, `laundry`,
  `walkup_or_elevator`, `good_light`, `ground_floor_busy_street`. No new dimension, no appeal, no size and
  no opinion reaches the score (D2; the "interior quality" question stays open, D9).
- **Interior first (D10).** Photos inside the unit carry full weight. Building and surroundings photos are
  kept, never discarded, as low-weight references (0.2 for now).
- **Presence fills; absence never fills by itself (D4).** "We did not see a dishwasher" is not "no
  dishwasher".
- **A photo reading never blocks a listing on its own (D5).** A value that would trigger a deal-breaker
  waits for approval.
- **A disagreement is shown, never settled by a model (D6).**
- **Every value cites its photos (I2/I5).** Provenance names the photos, the question, the answer, the
  engine, the prompt version and the model; the detail page shows them beside the value.
- **A human value always wins (I7)**, through the shared `human_locked` predicate G18 introduced.
- **Nothing is destroyed (I6).** Each new engine writes its own `media_vision` rows; the Ledger readings
  stay. `decision_log` records every fill, hold, approval, rejection and retraction.
- **Outbound calls are logged, bounded and confirmed (I3).** Vision calls go through the existing provider
  and the `api_usage` ledger; a run starts only from a confirmed maker action — never on start-up, deploy,
  dataset switch, sync or render.
- **English only in the repo (I8).**

---

## 1. Origin — what is wrong (measured 2026-10-16, local database, read-only, $0)

The production engine `vision_ledger_v1` (the Human's G12 pick) is an evidence recorder by design: its
first pass is told "no room-quality judgments", and its caption is written from the surviving features
with the image withheld (`nest/vision/finalists.py`). It does what it was chosen for — it does not invent —
and it produces nothing a scorer or a renter can use:

- **A vocabulary that cannot be aggregated.** 622 analyzed photos (the latest reading per photo, 112
  listings) carry 10,355 features under 3,148 distinct names; 2,439 names occur once. Red flags: 1,214
  under 1,088 names.
- **A third of the photos are `other`** (201 of 622): storefronts, a lounge with a pool table, entry
  vestibules and shared laundry rooms sit beside real rooms.
- **`appeal` is a keyword counter** (`_appeal_from_confirmed`: 55, +4 × confidence per positive word,
  −6 per red flag), not a judgment. It never reached the score (INV-1 held): exteriors average 43.3,
  kitchens 56.5.
- **The fields photos could answer are nearly empty.** Of 677 listings, the bedroom window is known for 6,
  the dishwasher for 15, laundry for 52, the elevator for 53, light for 67, a ground floor on a busy street
  for 0.

**The $0 check** (`scripts/vision_field_check.py`: keyword rules over the existing readings, compared with
stored values that come mostly from G18):

| Field | Photos make a call (of 112) | Fills an unknown | Agrees with the known value |
|---|---|---|---|
| Bedroom window | 43, all "yes" | 41 | 2 of 2 |
| Dishwasher | 7, all "yes" | 3 | 4 of 4 |
| Elevator | 3, all "yes" | 1 | 2 of 2 |
| Laundry | 10, all "in unit" | 1 | 2 of 9 |
| Light, all main rooms | 59 (28 bright, 31 dim) | 30 | 17 of 29 |
| Light, living room + bedroom only | 56 (38 bright, 18 dim) | 22 | 28 of 34 |

What shapes the design:

1. **Presence answers work.** Every "it is in view" call that overlaps a known value agrees.
2. **Laundry fails on triage, not on seeing.** Six of seven disagreements are building-level images
   labelled `other` and so counted as inside the unit: four shared laundry rooms (rows of machines, coin
   dryers, posted laundry instructions), one building exterior whose features mention on-site laundry,
   and one amenity icon reading "laundry room". The seventh is a laundry basket. → layer 0 (§3.3).
3. **Light fails on which rooms vote.** Windowless kitchens pull listings to "dim"; letting only living
   rooms and bedrooms vote lifts agreement to 28 of 34 — a rule chosen after seeing the data, to be
   re-confirmed (§3.10). The reference is broker copy: 66 of 67 known light values are "bright", so the
   "dim" side is untested. → `good_light=False` is held (§3.5).
4. **Absence is common and uninformative.** 73 listings show a kitchen with no dishwasher in view; 8 show
   a bedroom with no window in view. → D4.

Agreement is not accuracy here: the reference is itself a model reading descriptions.

---

## 2. The Human's decisions (questionnaires, 2026-10-16)

| # | Question | Human's choice |
|---|---|---|
| D1 | What vision is for | **Answer Alyssa's questions** through a fixed per-room questionnaire, not describe photos. |
| D2 | May photo readings reach the score (the G14 INV-1 red line) | **Yes, only into existing preference fields**, and every reading is reviewable (G19 approve / reject). |
| D3 | Facts and opinion | **Shown apart:** facts and measured ranges first, a labelled opinion below, every sentence citing a photo. Opinion is a later generation (§6). |
| D4 | When a missing object means "no" | **Only presence auto-fills.** A "no" needs the questionnaire to confirm the whole room is in frame **and** a reviewer's approval. |
| D5 | Readings that would trigger a deal-breaker | **Held until approved**; then they enter scoring. |
| D6 | Photos and description disagree | **Manual > approved > unapproved.** When both are unapproved and disagree, the field scores **unknown** and shows a conflict until someone approves one side. |
| D7 | Language | **Repo files stay English (I8)**; conversation and the review doc are Chinese. |
| D8 | Order of work | **This design doc first**, then code; the $0 check lands in `scripts/`. |
| D9 | A scored "interior quality" dimension | **Not decided** — asked before layer 3. Until then nothing subjective is scored. |
| D10 | Which photos count, and how much (after review) | **Interior first.** Unit-room photos carry full weight; building and surroundings photos are **kept as low-weight references, 0.2 for now**. How weights are set is a later discussion. |
| D11 | How the photo-reading method is chosen (after review) | **A tournament:** 3–5 sub-methods built in parallel, competing on the same data; the best survives. |
| D12 | Which sub-methods enter (O1, at kickoff) | **All five** of §3.11 (pilot ≈ $3.5, estimate). |
| D13 | A virtually staged photo (a real room, furniture added by computer) | **The real room** — read as that room; only a 3D render or a drawing is `render` (weight 0). Staging changes furniture, and no question asks about furniture. |
| D14 | A collage of several pictures | **Classified by its largest panel**, answered from that panel alone. |
| D15 | The pilot's spend | **Run all five entrants on the full pilot at once** (≈ $3.45 estimated, gpt-5-mini). |
| D16 | Review round 1 confirmed defects in the entrants while the pilot ran on the old code | **Fix everything confirmed, then re-run all five on a fresh copy** (≈ $3.5 more); the first run is kept as v1, for reference only (§8). |
| D18 | The tournament's survivor (Pick) | **`vision_qa_refute_v1` — propose and refute.** The only entrant with zero false "present" answers on both the gold set and the blind audit; a "present" fills a field without review, so a false one is the costliest error. The four others are fossils (§8). |
| D17 | May a studio's main-room photo answer the dishwasher and the bedroom window? | **Presence only.** A seen dishwasher or window counts; a studio main-room photo never proves an absence (the kitchenette or the window wall may be behind the camera) — its `absent` is downgraded to `not_in_view`. |
| D19 | An elevator seen in the photos clears the high walk-up deal-breaker and earns the elevator preference — fill it at once? | **Held for approval when the floor is unknown or 5 or higher** — or at the deal-breaker's own limit when Preferences sets it lower; filled at once on a known lower floor, where it can only earn the preference. A freight lift or another building's lobby must not silently hide a 5th-floor walk-up. |
| D21 | After the 10-photo spot-check ("some right, some wrong — not ready to go on") | **Stop and build ground truth first:** a temporary labeling lab where the Human labels photos against the survivor's pre-analysis, adds notes, and the reader learns from those labels (§3.12). The paid full run waits. |
| D22 | Where the lab lives | **A local maker page in this app**, run as its own instance on a scratch copy; photos and labels stay on this machine. |
| D23 | Which photos, and what pre-analysis | **Both batches:** the 112 pilot photos (already read, $0) and a fresh ~100-photo sample of the active dataset (read first, the spend confirmed); each photo shows the class / room, every answer with its cue and confidence, and the reading's description, all editable, each with a note. |
| D24 | What "learning the Human's labeling" produces | **A labeling handbook** distilled from the labels and notes (the Human reviews it), **the Human's examples in the reading prompt**, and **a before / after comparison** on labels held out (a small paid re-run, asked first). |
| D25 | The lab's interface language (the Human labels; Chinese is faster and more precise for them, but the English pipeline must not be distorted) | **Side by side by default, switchable** (side by side / the Human's language / English). The translations live in a LOCAL file in the lab directory, never in the repo (I8 unchanged); the Human reviews them once on a strings page. Never translated: the stored codes (saved as they are whatever the display), the AI's own words (judging a translation would be judging the translator), and the Human's free text (saved verbatim with its language recorded; any translation happens at the learning step, beside the original). |
| D26 | How judgments are scored (after the Human's first 31 labels, 2026-10-21) | **1-5 with an anchor per level** for daylight, finish, use of space, cleanliness (0 = the photo cannot show it). |
| D27 | How area is estimated | **An m2 range per room (or per panel), square feet beside**, with its basis: the reference objects used. |
| D28 | A collage or several rooms in one image | **Split into panels**, each with its own class, rooms, area and description; never read as one big room. **Supersedes D14** (largest panel only). |
| D29 | Which judgments each photo carries | **All four of the Human's groups** (daylight + edited exposure; finish + building era; area + use of space; cleanliness + evidence weight + model-unit / semi-basement flags) **plus Claude's proposals** (storage, privacy and outlook, photo honesty) shown as PROPOSED until the Human approves or drops them. Claude labels the remaining photos in the Human's style (`evolution/G20-labeling-handbook.md`, a draft for their review); the Human reviews, and their own text is kept apart from Claude's for comparison. |
| D30 | The new reader (the Human, 2026-10-21: a web chat model estimates area, scores and describes well; the API reader must too) | **The strongest models, head to head: Claude Opus 5.5 and GPT-6 Astra**, each reading a whole listing at high resolution with a zoom tool, the handbook and the Human's own labels of other listings as examples (§3.13). The Anthropic key already in the environment is used. **First a paid pilot of 3 listings under an $8 cap**, then the full price for the lab's listings is asked. The two readings are **compared blind in the lab** (sides A / B shuffled per photo, revealed when the Human chooses). **D9 stays open: the judgments are shown only, never scored, until they are validated.** |
| D31 | Where the deep reader runs for the lab (the Human, 2026-10-21, after the pilot) | **On the Claude subscription: Claude Code subagents (Claude Opus 5.5) read the lab listings**, one per listing, from a pack with the same instructions, examples, photos, zoom and checks as the API reader (`cc-pack` / `cc-zoom` / `cc-check` / `cc-import`); their readings become the lab's pre-fill. **GPT-6 Astra is the backup**; the API path stays for it and for production. A Message Batches run was drafted and dropped. |
| D32 | Conventions where the readers and the Human labeled the same photo differently (the Human, 2026-10-21) | **Two areas** (the part the photo shows + the whole room as an estimate); **windows of this room only**; **a studio's main room is studio_main**; **a window well is wall_close** (unclear only when nothing can be made out). Written into the handbook (section 1a, kept for every listing), the deep reader's contract and schema (`area_seen_m2`), the lab form (two area rows) and the windows question. |
| D33 | Claude's three proposed dimensions (the Human, 2026-10-22) | **Kept as lab dimensions** (storage, privacy and outlook, photo honesty: no longer marked proposed). **Whether any score uses them is discussed later** (like D9: display only). |
| D34 | A broader blind comparison (the Human, 2026-10-22: 557's 12 photos are one listing) | **A blind set of 21 photos from 21 listings**, read by both models through the API with the same program (D32 rules, two zoom rounds), **under a $45 cap**. The set's listings show no pre-fill until the reveal, so the Human labels them from scratch and cannot match a blind side to Claude's pre-fill; their saves record no pre-fill. |
| D35 | How the Human labels from here (the Human, 2026-10-22: labeling the blind set from scratch is too tiring, and the readers' choices are mostly right) | **The blind set is retired** (its record kept; A/B votes from now on are cast with Claude's pre-fill visible, noted in the votes file). **Every lab listing (48, 212 photos) is read again over the subscription under D32, each reading then checked by an independent verifier** that fixes only clear errors (the reader's original is kept beside it); the Human edits the pre-fill and writes their own, fuller descriptions. The Human's note on low-information photos joins the handbook's rulings. |
| D20 | What approving a photo answer does | **The same as G18's Approve: a hand-set value.** The answer goes into its field as `{from: "human", via: "photos", …}`, outranks every writer and is undone by the same Undo. There is no separate "approved" rung (this settles O3). |
| D36 | After the self-review patrol (the Human, 2026-11-23, by multiple choice; report: the Claude Doc "G20 photo feature - deep self-review patrol") | **Fix the patrol's findings first, then deploy G20** (main, not the old deploy worktree). **The photo lab on the hub is the master** (this replaces D22's "photos and labels stay on this machine" for the hub copy, put there on 2026-10-22): the Human labels, votes and reveals on the hub; this machine owns the manifests, Claude's and the API readers' files and the local Chinese pack, and pushes only those, one way (`hub-build`); the hub's labels, votes and blind salt come back only by `hub-pull`, which refuses unless each local file is a prefix of the hub's (I6). The hub files are seeded once (`hub-build --seed`) at the first upload. **The Railway config file is migrated** before 2026-12-01 (Railway stops reading `railway.toml` then). **The secrets are rotated or not after the Human checks** Railway's mail and the OpenAI usage (the Oct 2026 Railway incident). |

### INV-1 as amended by D2

> **INV-1 (namespace, amended G20):** vision-derived values live under `attributes.vision_profile.*` and
> `media_vision`, and nothing vision touches `ScoreResult.metrics` or `Score` directly. **The single
> exception** is `apply_photo_evidence` (§3.6), which may write the six fields of §0 under the source
> ladder, the human lock and the D4–D6 rules, with provenance `from: "photos"`. The scorer and the
> recommender still import nothing from `nest.vision`.

INV-2 keeps its force: the existing guard tests pass as written (§3.8).

---

## 3. Design

### 3.1 Scope

G20 = **layer 0 (triage) + layer 1 (questionnaire) + the tournament that picks the method reading
them + the write path + the review panel.** Layer 2
(measurement) and layer 3 (labelled opinion) are later generations (§6). G20 collects the light proxies
layer 2 will need, but builds neither layer.

### 3.2 Data flow and entry points

```
maker button (/develop, locked; count + cost estimate + confirm)
  └ photo-answer job (single-flight background thread, like nest/vision/jobs.py; cancel between photos)
      per photo    the surviving sub-method (§3.11) → triage class + that class's answers
                   → media_vision row (its own engine name, append-only, cached by image hash)
      per listing  answers.aggregate → per-field proposal {value, state, photos, reason}
                   apply_photo_evidence → fill / hold / conflict / nothing (CAS, human lock, ladder)
                   → decision_log events → rescore that listing
```

| Entry point | Photo calls |
|---|---|
| Maker button, active dataset | yes, after confirm |
| Live detail capture | **no in G20** — the listing is marked "photos not read" (automatic reading is O5) |
| Start-up, deploy, dataset switch, hub sync, backfill | **never** — a test makes the provider raise on every one |
| Detail page, Top Picks, cards, `/welcome` | never ($0 on render, as G14) |
| Vision Lab "all engines" and its corpus evaluation | never — `available_vision_engines()` lists only the G10-contract engines; the entrants run by name (`questionnaire_engines()`) |

### 3.3 Layer 0 — triage: which photos count

Each photo gets exactly one class:

| Class | Covers | Weight (D10) | May answer |
|---|---|---|---|
| `unit_room` + room (`kitchen`, `bathroom`, `bedroom`, `living_room`, `dining`, `studio_main`, `hall_or_closet`) | inside this apartment | 1.0 | unit questions |
| `common_area` + kind (`lobby`, `hallway`, `laundry_room`, `elevator`, `gym`, `roof`, `other_common`) | inside the building, shared | 0.2 | building questions |
| `exterior` | the building from outside | 0.2 | floor / street questions |
| `window_view` | the view out of a window | 0.2 | floor / street questions |
| `street` | the block, no building in focus | 0.2 | street question |
| `floor_plan` | a plan drawing | kept for layer 2 | nothing in G20 |
| `render` | a 3D render or drawing, not a photograph | 0 — never evidence | nothing |
| `graphic_or_map` | logos, amenity icons, maps | 0 | nothing |
| `unclear` | cannot tell | 0 | nothing |

**Weights (D10, provisional).** A weight says how much a photo counts toward a judgment about *the
apartment*. Unit rooms count fully; building and surroundings photos are kept, never discarded, and count
at 0.2, so a striking facade or a leafy street can inform a unit-level judgment but never carry it. A photo
stays the direct evidence for its *own* scope: a lobby photo showing an elevator answers the building's
elevator question, and the weight does not dilute that. The 0.2 is a placeholder; how weights are set (per
class, per question, or learned from Alyssa's verdicts) is a later discussion.

Distinctions the prompt spells out, all from the $0 check: several machines side by side, coin boxes,
commercial machines or posted laundry instructions → `common_area / laundry_room` (listings 68, 255, 258,
557); a building exterior is `exterior` whatever its features mention (listing 259); an amenity overlay
icon is `graphic_or_map`, not a room (listing 431); a basket is not a laundry facility (listing 216). The
Ledger's `room_type` is untouched (I6); the G14/G15 surfaces keep reading the Ledger until a later switch.

### 3.4 Layer 1 — the questionnaire (the shared contract)

Per photo, a method returns the class and the questions for that class. Every answer is a closed enum plus
a `cue` (what in the photo shows it) and a confidence word (the G10 ladder, mapped to a number in code).
There are no free-text features. Every tournament sub-method (§3.11) returns exactly this contract, so the
aggregator, the writer, the review panel and the gold-set scorer are method-agnostic (the G10 pattern);
the sub-methods differ only in how they get there.

| Class | Question | Answers |
|---|---|---|
| any `unit_room` | `room_in_full` | `most_of_room` / `part_of_room` / `unclear` |
| `kitchen`, `studio_main` | `dishwasher` | `present` / `absent` / `not_in_view` (`studio_main`: presence only, D17) |
| `bedroom`, `studio_main` | `bedroom_window` | `present` / `absent` / `not_in_view` (`studio_main`: presence only, D17) |
| any `unit_room` | `residential_washer_or_dryer` | `present` / `absent` / `not_in_view` |
| `living_room`, `bedroom`, `studio_main` | `windows` | `0` / `1` / `2` / `3_plus` / `unclear` |
| `living_room`, `bedroom`, `studio_main`, `window_view` | `outlook` | `wall_close` / `building_across` / `trees` / `open_sky` / `unclear` |
| `living_room`, `bedroom`, `studio_main` | `daytime_lights_on` | `yes` / `no` / `unclear` |
| `living_room`, `bedroom`, `studio_main` | `natural_light` | `bright` / `moderate` / `dim` / `unclear` |
| `common_area` | `shared_laundry` | `present` / `not_in_view` |
| `common_area` | `elevator` | `present` / `not_in_view` |
| `exterior`, `window_view` | `unit_floor` | `ground` / `low` / `high` / `unclear` |
| `exterior`, `window_view`, `street` | `street` | `busy_avenue` / `quiet_street` / `courtyard_or_rear` / `unclear` |

`absent` is accepted only when the same photo answers `room_in_full = most_of_room`; the parser downgrades
any other `absent` to `not_in_view`. An answer outside its enum, or asked of the wrong class, is dropped.

### 3.5 From answers to field proposals (`nest/vision/answers.py`)

Pure functions over the latest questionnaire row per photo. `render`, `graphic_or_map`,
`unclear` and `raw_only` photos never vote. Where photos pool into a unit-level judgment (today
`good_light`; later size and opinion), each vote counts at its class weight (D10), so building and
surroundings photos inform at 0.2. A building-scoped field (`elevator`, shared laundry, the street) reads
its own photos directly.

| Field | Auto-fill (presence) | Held for approval | Never from photos |
|---|---|---|---|
| `has_bedroom_window` | `True`: a bedroom or studio main-room photo answers `present` | `False`: a bedroom photo answers `absent` (D4, and a deal-breaker, D5) | `False` from a studio main room (D17) |
| `dishwasher` | `True`: a kitchen or studio main-room photo answers `present` | `False`: a kitchen photo answers `absent` (D4) | `False` from a studio main room (D17) |
| `laundry` | `in_unit`: a unit-room `residential_washer_or_dryer` `present`; `in_building`: a common-area `shared_laundry` `present`; `in_unit` wins when both | — | `none` |
| `walkup_or_elevator` | `elevator`: a common-area `elevator` `present` | — | `walkup` |
| `good_light` | `True`: living-room / bedroom / studio photos vote `bright`, once §3.10 re-confirms the rule | `False` (D4: the "dim" side is untested) | kitchen and bathroom votes |
| `ground_floor_busy_street` | — | both values (D5; a floor read from photos is weak) | — |

When photos of one listing disagree on a field (one `present`, one `absent`), there is no proposal and the
panel shows the internal disagreement.

### 3.6 Writing to the fields (`nest/data_foundation.py::apply_photo_evidence`)

The writer sits beside G18's in `nest/data_foundation.py`, because it reuses that machinery (provenance,
the currency rule, the human lock, `_write_field`, `_save`, `_log`); the record and its pure readers live in
`nest/enrichment/photo_evidence.py`, which imports nothing from `nest.vision`. The vision side
(`nest/vision/photo_answers.py`) loads the survivor's newest reading of each gallery photo **at the current
engine version**, pools them with `answers.aggregate` and hands the result in, inside one `BEGIN IMMEDIATE`
transaction; it never calls a provider. The paid reading (`analyze_listing`) stays a separate step that
writes no field.

- **Provenance** in `attributes.derived[target]` (the G15.3 slot):
  ```json
  {"from": "photos", "value": true, "reason": "a kitchen photo shows a dishwasher",
   "media_ids": [812], "media_vision_ids": [4410], "cues": ["dishwasher panel left of the sink"],
   "engine": "vision_qa_refute_v1", "engine_version": "4", "model": "gpt-5-mini",
   "read_at": "…", "at": "…", "supersedes": null}
  ```
- **The record** `attributes.photo_evidence`: the read (engine, model, version, time, coverage), the
  proposals it applied (so it can be **re-applied at $0** after a verdict or after G18 re-reads the
  description), the photos' internal disagreements, a status per field (`filled`, `held`,
  `corroborated`, `agrees`, `compatible`, `disputed`, `kept`, `locked`, `rejected`), the open conflicts,
  superseded photo entries and the Human's rejections.
- **The currency rule (compare-and-swap)** and **`human_locked`**, exactly as G18 §3.6. A hand-set value is
  never touched; a disagreeing answer becomes a suggestion (I7).
- **Source ladder:** human (an approved photo answer is one, D20) > structured page field / amenity slug /
  transit row > MTA estimate > listing text **=** photos > nothing. The photos join G18's weak rung, so a
  page field or an amenity slug replaces a photo value (the photo entry kept flat under `supersedes`).
- **Text and photos (D6).** They agree → the existing value stays and the status reads `corroborated`
  (kept in the photo record, never inside the text's provenance entry, which G18 rewrites). They disagree
  and neither is approved → the field goes to **unknown**; the dispute goes to
  `attributes.photo_evidence.conflicts` and `decision_log`; a zero-weight warn flag `photo_conflict_<target>`
  (the twin of G18's `text_conflict_`) lists it as a downside; an unknown deal-breaker reads "The photos and
  the description disagree about … — see What the photos answer". **G18 is taught the same rule:** it never
  refills a field a photo dispute left unknown while its reading still disagrees, it leaves a photo-held
  value to the photo pass instead of keeping it as a stronger source, and every G18 write re-applies the
  stored photo record. The reverse holds too: when the photos let go of a field the description states
  (a dispute that closed, a value retracted or rejected, an answer now held), the photo pass has G18
  re-read the description at $0 and re-applies itself once, so the field goes back to the description's
  reading instead of staying unknown — the two writers settle in ONE call. When the description comes
  round (or stops saying it), the dispute closes on its own, and the closure is logged. Laundry in-unit vs in-building is never a dispute; a washer seen
  in the unit upgrades a building-level value from the amenity list or the text (the D5 twin).
- **A stronger source that disagrees** (a page field, an amenity slug, a value recorded at intake) keeps its
  value; the disagreement is a `kept` conflict with the same zero-weight flag.
- **Held answers** (D4 absence, D5 deal-breaker triggers, light while `LIGHT_AUTOFILL` is off, D19) wait in
  the record with status `held` and a `decision_log` event; the field is not written and no score moves.
- **Verdicts.** Approve (D20) = `confirm_photo_answer`, a hand-set value whose `prior` carries the photo
  status and disputes it closed, so Undo (`undo_fact_correction`) reopens them. Reject =
  `reject_photo_answer`: the answer is recorded under `rejected` and never used (a value it filled is
  retracted; a disputed field goes back to the description's reading); "Undo rejection" uses it again.
  A rejection means "not this answer", never the opposite value. G18's own Approve on a field the photos
  dispute closes the photo dispute the same way.
- **Retraction.** A re-read that no longer supports a value, or a rejection of an applied value, restores
  the `supersedes` entry when there is one, else unknown (the G18 rule) — except a superseded description
  or photo reading, which is never put back as it was (the text may have changed since, or the answer may
  have been rejected): the field is re-derived from what the description and the photos say now.
- **Re-applied at $0 whenever its inputs move:** after every G18 write, after a hand correction and its
  Undo (statuses are recomputed, never restored from a snapshot), when Preferences changes the walk-up
  limit (D19), and after the G18 rollback tool.
- A run that changes nothing writes nothing.

### 3.7 Review on the detail page (extends G19)

The Full view gains **"What the photos answer"**: one line per field with its value, its status, the
photos as thumbnails and each cue. Approve, Reject and their Undo post to their own route
(`POST /listings/{id}/photo-answers`, public and same-origin checked like the facts panel) and rescore the
listing; G19's `/review` route and `nest/vision/verdicts.py` stay record-only, as their tests pin. The
breakdown line says "from photos: <cue>" the way G18 says "from the listing text"; the Simple view's quiet
tag says "from the photos"; Top Picks says "seen in the photos". Facts only — the opinion panel belongs to
layer 3.

### 3.8 The red-line tests

**Unchanged and still green:** `tests/test_g10.py` (vision rows alone never change a score; no scorer
module mentions vision or appeal), the `tests/test_g14.py` INV-2 tests (metrics byte-identical with a
vision profile present; the Top Picks order frozen; `recommend.py` imports no vision; `present.py` imports
no scoring) and `tests/test_g19_verdicts.py`. They hold because installing vision rows writes no field;
only the writer does.

**New:** the writer touches only the six fields and their provenance; a held proposal changes no score;
approval changes exactly that field; a rejection retracts; `human_locked` wins; a text-vs-photo
disagreement leaves the field unknown with a flag; `render` and `common_area` photos never fill a
unit field; `absent` without `most_of_room` is downgraded; zero provider calls on start-up, switch, sync and
render.

### 3.9 Cost (estimate)

The local ledger averages **$0.0044 per image call** (gpt-5-mini, 1,119 `vision-analyze` calls; the
pricing table is an estimate). The 20-listing pilot holds about 130 photos: ≈ **$0.6 for a one-call
method**, up to ≈ $1.2 for a two-call method, so the **tournament costs ≈ $2–5 for 3–5 sub-methods**. Only
the survivor reads **all** readable gallery photos (O2): locally 794 photos in 119 listings ≈ **$3.5** for a
one-call survivor, about double for a two-call one. The hub holds different datasets, so the estimate is
redone there before any run. Every call is ledgered; a run shows the estimate and asks for confirmation.

### 3.10 Verification

- **A gold set (local, never committed):** about 40 photos chosen to stress the known failures — the
  seven laundry disagreements of §1, windowless kitchens, bedrooms with and without windows, exteriors, a
  render — labelled by an independent agent, adjudicated, **10 spot-checked by the Human**.
- **Targets (proposed):** triage puts the four shared laundry rooms in `common_area`, the exterior in
  `exterior` and the icon in `graphic_or_map`; `present` answers reach ≥ 95% precision on the gold set; no
  `absent` survives without `most_of_room`.
- **The light rule** is re-checked on pilot listings outside the 2026-10-16 analysis before
  `good_light=True` auto-fills.
- **The agreement check** (`scripts/vision_field_check.py`) gains a mode that reads any questionnaire
  engine, so the §1 table can be re-run for every tournament entrant.
- **An adversarial review** of the build before it is offered for landing.

### 3.11 The tournament (D11)

Three to five sub-methods are built in parallel against the shared contract (§3.4), registered side by
side as engines (the G10 precedent), and run on the same pilot listings. They span distinct directions
(NORTH_STAR §5); the final list is fixed at kickoff from candidates such as:

| Sub-method | How it reads | Why it might win | Calls per photo (est.) |
|---|---|---|---|
| Single pass (`vision_qa_single_v1`) | one call per photo: class and questions together | simplest, cheapest | 1 |
| Triage first (`vision_qa_triage_v1`) | a short class call, then a class-specific questionnaire | shorter, sharper prompts per room | 2 (the first small) |
| Whole listing (`vision_qa_listing_v1`) | all photos of a listing in one call, then a per-photo check of every fill | sees across photos: a laundry room versus the unit, one kitchen shot twice, coverage | ~1 per listing + checks |
| Propose and refute (`vision_qa_refute_v1`) | a generous pass, then an independent re-look that can only demote `present` / `absent` | fewer false presences | 2 |
| Ledger reuse (`vision_qa_ledger_v1`) | text classifies the photo from the existing Ledger evidence and settles only what it states present; one targeted vision call asks the photo every other question | tests whether the old readings already settle anything; in practice it pays a text call plus a vision call for almost every photo (review round 2) | ≈ 1 + a text call |

**How the entrants fail (after review rounds 1–2).** Every step fails closed: a second call that returns nothing, or a verifier that does not answer, leaves the photo `raw_only` so it is retried — never an unverified reading stored as final. A verifier can only demote: a claim it does not explicitly confirm (or both confirms and rejects) becomes `not_in_view`; a class or a unit room it does not confirm makes the photo `unclear`, because the unit room decides which questions apply (an unconfirmed common-area kind only becomes `other_common`: no question depends on it). Living-area photos that disagree on light without a verdict past the bar are a visible conflict. The whole-listing call labels each image `PHOTO i` (the provider's additive `image_labels`), always sends the listing's whole gallery as context, so a retried photo is still read alongside the others, and refuses a reply whose indices are shifted, partial or duplicated (every photo stays unread rather than mis-attributed). The triage entrant's two calls carry only the classes, then only the questions of that class. The Ledger entrant takes the photo's class and room from the text reading of the Ledger evidence (not re-checked against the photo — that is what it tests) and settles from text only a fill-relevant presence the evidence states (and the text reader does not contradict); every other question — judgments, framing, absence — is asked of the photo in one targeted call. When the text cannot settle the class, the photo is read whole. A text answer is stored `inferred`, never `observed`, and a photo answered from text alone is marked so in its summary.

**Result (D18, 2026-10-16): the Human picked propose and refute** from the v2 table and the blind audit (§8);
the four other entrants are fossils on branch `g20-tournament-fossils`, with their scores and reasons in §8.

**Scoring (NORTH_STAR §4, gate first):** the §3.10 gold-set targets (triage of the seven laundry cases,
`present` precision, no unsupported `absent`), agreement with the known values, fields filled, cost per
listing, and an honesty review of each method's output. A method that breaks a §0 rule is unfit whatever
its numbers. **The Human picks the survivor (Pick)** from the scored table; the runners-up enter the fossil
record (§6 of NORTH_STAR) with their scores and reasons, and their best ideas may be grafted onto the
survivor. Only the survivor runs on the full dataset and feeds the writer.

### 3.12 The labeling lab (D21–D24; temporary, maker-only)

`nest/vision/label_lab.py` + `/develop/photo-lab` (ADMIN) + `scripts/g20_label_lab.py`. Each photo shows its
listing's other photos and description, and the survivor's reading as a pre-analysis; the Human picks the
class and room (or proposes one the questionnaire lacks), answers every question of that class (the AI's
answer pre-selected; "skip" when the photo cannot tell), rewrites the description, and leaves notes on any
item or a new question. Labels are APPEND-ONLY lines in the lab directory (never under `data/`, except the hub's own
`<NEST_DATA_DIR>/photo-lab`, where the hub copy is the master: D36), newest per
photo wins; an agreement page compares them with the pre-analysis. The lab runs only where
`NEST_PHOTO_LAB_DIR` is set, makes no provider call and writes no database. The learning step (D24) comes
after the labels: a handbook, examples in the prompt, and a held-out before / after comparison. The page reads side by side, in the Human's language or in English (D25): every interface string is its English original, looked up in the lab directory's local `ui_zh.json`.


### 3.13 The deep reader (D30)

`nest/vision/deep_reader.py` + `scripts/g20_label_lab.py read-deep`. The Human's observation was that a web
chat model, given a listing's photos, estimates the area, scores and describes them well while the API
readers did not. The difference is the setup, so this reader gives the model what the web chat has:

- **The whole listing at once**, every lab photo at 1536 x 1152 (the earlier readers saw 533 x 400 thumbnails),
  numbered PHOTO 1..N, so photos of the same room and of the building inform each other.
- **A zoom tool**: the model asks for any region of any photo ([left, top, right, bottom] in thousandths) and
  gets the crop at full resolution, several per turn, within a round limit; then it must submit.
- **The instructions are the lab's own**: the labeling handbook (the Human's draft under review) and the
  labeling contract generated from the questionnaire and the judgment tables (D26-D29).
- **The Human's labels as worked examples**, the photo (smaller) beside their own words, only labels whose
  description they wrote themselves, and **never a label of the listing being read** (leave-one-listing-out),
  so its readings can be scored against the Human's labels honestly.
- **The listing's facts** (rent, rooms, the broker's text) as context to cross-check, never in place of the
  photos; the reader says when it used them and when the photos contradict them.
- **One `submit_reading` call** in the lab's label format: every score dimension is a required property (an
  array let a reader leave them all out in the first pilot), answers carry their cue, a collage is split into
  panels. OpenAI enforces the schema (strict); Anthropic refuses it in strict mode ("the compiled grammar is too
  large"), so every submission is also checked here and an incomplete one is sent back once with what it left
  out; what is still missing after that is recorded. The model's own submission is kept beside the cleaned
  label (I2).

The same loop drives both providers: Anthropic (adaptive thinking, effort high, streaming, cached instructions
and examples) and OpenAI (the Responses API, reasoning effort high, stateless with the reasoning carried
forward, the submission forced in the last round). Everything goes to the lab directory, append-only:
`reader_calls.jsonl` (each call when sent, its usage and an ESTIMATED cost when it returns),
`reader_labels.jsonl`, `reader_listings.jsonl`. A run stops before any call whose worst case (full input
price, the whole output allowance) would pass its cap. No database write and no score change (D9).

The lab shows the two readings of a photo **blind**: sides A and B, shuffled per photo by a secret salt in
the lab directory (the two whole-listing boxes are X and Y, shuffled apart); the Human votes (A better / B
better / both good / both poor, with a reason) and reveals the names when they choose (`blind_votes.jsonl`).
A vote names the readings it judged (a newer reading makes it stale, and a page opened before the readings
changed cannot vote); a reveal covers the readings written before it (later ones are blind again); a vote cast
after the reveal is kept apart from the blind ones. Before the reveal no model name is on the page, not even
the pre-fill's. The agreement page shows the blind votes per model once revealed, and each model's agreement
with the Human's labels, counting **only what the Human set themselves** in labels saved **before** the
reading (a pre-filled value they saved unchanged is an earlier reader's, counted apart).

The examples follow the same rule: an example shows the Human's own words and notes, the fields they set, and
marks a class or rooms they kept from the pre-fill as such; labels with judgments the Human set come first. A
listing the Human labeled is read without the handbook's worked readings (section 5 paraphrases their labels).

The spending cap counts what it cannot see: a call that fails without an answer is charged its worst case (a
request the API refuses, or one never sent, costs nothing), the clients never retry on their own, a zoom round
is paid only with room for the submission after it (otherwise the round submits at once: GPT is forced to;
Claude, which cannot be forced, is told to and needs room for one more call), the next input is estimated with
the previous output, every submission is logged the moment it arrives, and a resumed run starts from what
it already cost. The spending table shows the known estimate and, apart, the worst case of calls whose cost is
unknown. A submission is kept whatever ends the conversation (the best one seen, with what it lacks: status
`kept_incomplete`), a cut-off one is sent back as cut off, and the raw submission is written first.

**Through Claude Code (D31).** `cc-pack` writes one pack per listing (the system text, the tool instructions,
the examples with their image paths, the listing's facts, the photo paths at full resolution, the schema);
a subagent opens the images with Read, zooms with `cc-zoom` (the API reader's own crop), writes its JSON and
runs `cc-check` (`check_submission`: what `incomplete` finds plus every value outside the lab's vocabularies)
until it prints OK; `cc-import` saves the readings as Claude's labels with the zooms and keeps each raw
submission (`claude_submissions.jsonl`).

---

## 4. Development plan

1. Branch `feat/g20-photo-answers` from `main` `dc7229c` (O6).
2. The gold set and its loader; the agreement check extended to read any questionnaire engine ($0).
3. The shared contract (§3.4): schema, parser downgrades, a fake-provider harness and the gold-set
   scorer. Then the 3–5 sub-methods, built in parallel against it (§3.11).
4. Pilot: every sub-method on the same 20 listings, including the seven laundry-disagreement listings —
   **the Human confirms the spend** — then the scored tournament table; **the Human picks the survivor**.
5. `answers.aggregate`, `apply_photo_evidence` and the red-line tests.
6. The review panel and the verdict unit `answer`.
7. A maker run on the active dataset (confirmed), the adversarial review, a record appended to this doc.
8. Landing on `main` and deploying: **the Human's call (I7).**

---

## 5. Left open (defaults chosen; say if you want otherwise)

| # | Question | Default |
|---|---|---|
| O1 | Which 3–5 sub-methods enter the tournament | **Decided (D12): all five.** |
| O2 | All photos, or the K=8 prefilter | All readable photos: absence and triage need coverage (+144 photos locally ≈ +$0.6). |
| O3 | Where an approved reading sits on the ladder | **Decided (D20): it is a hand-set value.** |
| O4 | Model | The current vision model (gpt-5-mini), re-priced before the run. |
| O5 | Read photos automatically after each detail capture | Not in G20; revisit once the pilot shows cost and precision. |
| O6 | Branch and parent | `feat/g20-photo-answers` from `main` `dc7229c`. |
| O7 | How photo weights are set (D10) | 0.2 for building and surroundings photos until the weighting discussion. |

---

## 6. Later generations this prepares

- **G21 — measurement (layer 2).** Size as a range with its method: floor plans first (whether StreetEasy
  carries them is unchecked), then reference objects (interior doors about 30–32 in × 80 in, 24 in counter
  depth, 36 in counter height, tiles, strip flooring), then furniture-fit tests ("a queen bed with a
  walkway on two sides"). Calibrated on the 207 listings with a known `sqft` before any number is shown.
  Light from the G20 proxies (windows, outlook, daytime lights on).
- **G22 — labelled opinion (layer 3).** A critique in a knowledgeable friend's voice, every sentence citing
  a photo and the layer 0–2 facts; display-only unless D9 decides otherwise.

---

## 8. Build record (appended as the work lands)

§0–§7 are the living design: each of the Human's decisions amends them in place and its D-row says when
and why; git history keeps every earlier wording (I6). This section records the build itself.

- **Kickoff (2026-10-16).** Branch `feat/g20-photo-answers` in its own worktree. Contract, five entrants, aggregator, scorer and runner landed with tests (`46d9e6f`, `4f2206b`). Nothing writes a field.
- **Gold set.** 40 photos from the 20 pilot listings, labelled blind by two independent agent labellers (full agreement on 22); disputed answers skipped, two genuinely ambiguous photos excluded, one virtually staged bedroom adjudicated under D13 → 38 photos, 118 scored answers (local, `data_test/g20/ADJUDICATION.md`). The Human's 10-photo spot-check followed: "some right, some wrong", so D21 stopped the paid full run (this line said "pending" until the self-review patrol of 2026-11-24 noticed it).
- **Store fix (`1673294`).** A successful retry now replaces a failed (`raw_only`) read instead of being dropped; before, a photo that failed once stayed unreadable for good.
- **An operator slip, recorded.** The first pilot launch used `python -I`, which hides the user site-packages where `openai` lives: every photo was stored `raw_only` and no request left the machine ($0). The runner now refuses to start without an importable `openai`.
- **Pilot v1** ran all five entrants on the pre-review code ($1.91 actual: single $0.25, triage $0.29, listing $0.35, refute $0.46, Ledger $0.56). Kept for reference only (D16).
- **Review round 1** (an adversarial workflow: 6 review dimensions, 2 independent verifiers per finding, 98 agents): 46 findings, 33 confirmed, 11 split, 2 refuted. Fixed: fail-open verifiers and second calls (the high-severity ones), the unlabelled whole-listing indices, the retry that lost the listing context, self-contradicting duplicates, `unit_room` of a shared kind, unknown classes, the prompt missing codebook rules, triage prompts that were not shorter, the Ledger entrant settling `not_in_view` from text, surroundings able to carry light when the unit votes are neutral, light evidence citing dissenting photos, an undisclosed street disagreement, a Ledger crash without a key, the scorer hiding coverage and mixing fills with holds, cost and rows not filtered by model, laundry `in_building` beside a known `in_unit` counted as a contradiction, room-disputed gold photos still scored on room-dependent questions, a runner that accepted any engine or model name, and `prepare` breaking on a `#` in a path. D17 settled the studio main-room question.
- **Review round 2** (139 agents: one fix-check per round-1 finding, five review dimensions, 2 verifiers
  per new finding): 32 of 44 round-1 findings fixed, 12 partly; 34 new confirmed, 10 split. Fixed in round
  3: the Ledger entrant now settles only stated presence (judgments, framing and absence go to the photo),
  survives a sloppy text reply, never settles a self-contradiction and never stores text as `observed`; the
  question-only prompts carry the codebook's distinctions again; verifiers rule on the room too and a
  yes-and-no is not a yes; the whole-listing entrant refuses a shifted or partial index set; a `unit_room`
  with no known unit room (including `none`) is `unclear`; light shows its dissenting photos; an upper floor
  settles the ground-floor question on its own; citations are deduplicated; the scorer shows every
  denominator, flags incomplete gold reads, filters by entrant version and splits cost by step; the runner
  prices the whole-listing gallery and the Ledger text calls, refuses stale readings, a missing database or
  gold file, and cleans up a failed copy. **Shared-code fixes found on the way:** the cache now prefers an
  analyzed reading over a failed placeholder; a replaced placeholder leaves a `vision_retry_replaced` event;
  the provider logs a send only when something is sent; `mine_library` stops when a pass stores nothing new
  (it looped forever on a photo that always fails); Atlas now sends the photo indices its prompt promises; a
  stray `complete_text` on the no-key provider (added in round 1) was removed — it let Atlas store unread
  photos as analyzed.
- **Review round 3** (79 agents, materiality bar raised so the loop converges): 43 of 56 round-2 items
  fixed, 12 below the bar, 1 partly; 1 new confirmed, 7 split. Fixed in round 4: the text-only mark is
  appended after the 300-character caption cap (it was cut off); an unconfirmed common-area kind keeps the
  answers; a light split is a conflict; the docs now say the Ledger entrant classifies from text; and a G10
  Atlas bug found on the way — a failed council call stored unread photos as analyzed and billed a caption
  for each — now stores them `raw_only`.
- **Review round 4** (20 agents, convergence check): 8 of 9 round-3 items fixed, 0 new confirmed — the loop
  is dry at the materiality bar. Before the paid run, the remaining partial item and three split ones were
  closed: a verifier's room-only demotion is no longer scored as a class miss (the dropped answers still
  cost recall); verifier notes, like the text-only mark, survive the caption cap; the entrants moved to
  version 4 so the stale-reading guard tells this code from the last; Ctrl+C now stops after the photo in
  flight (its paid reading is stored); and the cost column shows sent attempts beside billed calls.
- **Pilot v2** (fresh copy, entrants at version 4): **$1.95 billed** (v1 $1.91 + a $0.007 smoke run;
  G20 total ≈ $3.87). The first v2 launch read nothing at $0 — the round-4 worker thread lost the pinned
  scratch database (a ContextVar); fixed in 59f4719. Six whole-listing photos failed their check and were
  retried (six `vision_retry_replaced` events). Scores (local `data_test/g20/report_v2.json`): every entrant
  38/38 on class and 9/9 on the laundry cases; present precision 1.0 for triage, refute and Ledger, 12/13 for
  single and listing; unsupported absent 0 (listing) to 7; answer accuracy .641–.786; cost per listing
  $0.013 (single), $0.014 (triage), $0.018 (listing), $0.024 (refute), $0.028 (Ledger — 1 of 112 photos
  answered from text alone, so reusing the Ledger saves nothing).
- **Blind honesty audit** (120 agents; all 112 pilot photos, the five readings anonymized and shuffled per
  photo; a second independent judge on every claimed fault): 92 faults claimed, 71 upheld. Upheld, per
  entrant — false presence: refute 0, Ledger 0, single 1, listing 1, triage 3 (two exterior-door glass
  panels read as bedroom windows); wrong absence: listing 1, refute 2, single 3, triage 5, Ledger 5; class /
  room errors: single 0/1, triage 0/0, listing 2/0, refute 3/1, Ledger 1/5; summaries that state something
  the photo does not show: triage 2, single 3, refute 4, listing 11 (mostly "another view of the same room",
  a cross-photo claim one photo cannot show), Ledger 17. Caveat: the audit prompt stated D17 too broadly ("a
  studio_main photo never proves absence"), so a few upheld washer-absence faults rest on it; washer
  absence never proposes a field. Detail: `data_test/g20/v2_audit_result.json` (anonymized; key in
  `v2_audit_key.json`).
- **The Human's pick (D18): `vision_qa_refute_v1`.** The full tournament code (all five entrants and their
  tests) is preserved on branch **`g20-tournament-fossils`** (e0f1eae); the feature branch keeps the shared
  contract, the scorer, the runner and the survivor only.
- **The write path (§3.6, D19, D20).** `apply_photo_evidence` and the verdicts in `nest/data_foundation.py`,
  the record in `nest/enrichment/photo_evidence.py`, the $0 apply step in `nest/vision/photo_answers.py`;
  G18 taught D6 (two hooks and a re-apply after every write); the photos joined the weak rung; the
  `photo_conflict_` flag, the deal-breaker wording and the "from photos" labels added. A read-only map of
  G18's write path (four agents) found the integration risks first: G18 refilling a disputed field, G18
  keeping a photo value as if it were stronger, a corroboration marker G18 would erase, and the import
  guard around `verdicts.py`.
- **The review panel and the maker page (§3.7).** `POST /listings/{id}/photo-answers` (Approve = D20, Reject,
  Undo rejection, Undo approval; public, same-origin checked, dataset-stamped, rescores the listing), the
  Full-view section "What the photos answer", and `/develop/photo-answers` (counts, the ESTIMATED cost of
  the unread photos, a $0 "Apply stored answers" and a confirmed paid "Read photos" job).
- **Review round 5** (95 agents: 7 review dimensions, 2 independent verifiers per finding): 44 findings,
  36 confirmed, 6 split, 2 refuted. The confirmed ones fell into a few root causes, all fixed: the photo pass
  left a field UNKNOWN when it let go of a value the description states (a closed dispute, a retracted or
  rejected corroborated value, an answer now held — a "Windowless bedroom" deal-breaker could slip); a
  retraction restored a description reading the text no longer contained; D19 was not re-checked when the
  floor was corrected or Preferences lowered the walk-up limit, and a limit of 0 was read differently from the
  scorer; Undo restored a snapshot of the photo status instead of recomputing it; decision_log lost G18's
  step when both writers moved one field, the one-time pass did not count the photo pass's changes (so no
  rescore was queued) and a dispute's closure was not logged; the G18 rollback tool could restore a rejected
  photo value; the description panel still said "used" for a disputed reading; jobs reported "done" while
  listings failed; a confirmed paid read could send photos added mid-run; the two buttons pooled readings
  by different rules; the paid job's profile write could overwrite a concurrent approval; a photo-dispute
  chip pointed at the description panel; "Undo rejection" claimed the answer was used; a malformed record
  returned a 500. Known limit, stated on the maker page: a survivor version bump needs a re-read migration
  (the reading cache ignores the version), so none is planned without one.
- **Review round 6** (35 agents: a fix-check of every round-5 item, four fresh reviewers on the fix delta at a
  raised materiality bar, 2 verifiers per new finding): 36 of 42 round-5 items fixed, 6 partly; 11 new
  findings, 7 confirmed (2 medium), 3 split. One design change closed most of them: after a photo pass, G18
  re-decides **only the fields that pass touched** (`apply_note_evidence(only=...)`), so G18's statuses
  and its own conflicts (e.g. the description against an amenity value) follow the photos at once, a
  laundry in-unit the description states is upgraded again, and an unrelated verdict never re-reads the
  rest of the description (it used to undo the rollback tool). After an Undo, G18 first refreshes the
  restored field, so a description entry restored as it was is never taken for what the description says
  now. Also: a rescore that fails after the fields were saved is reported apart and queues a full rescore
  at the next start; the photo pass logs its changes even on archive replays; the Undo copy says the field
  follows its sources again. Left as stated limits: a survivor version bump needs a re-read migration.
- **Review round 7** (17 agents, convergence check): 12 of 15 round-6 items fixed; 6 fresh findings, 2
  confirmed, 3 split. Fixed: the settle step re-reads the description only where the photos MOVED a
  value or a description dispute opened or closed (a bare status change, e.g. an answer newly held, never
  does — after the rollback tool it brought a retracted deal-breaker back); it first re-derives from the
  amenity list, so a value the photos were shadowing comes back when they let go; an Undo always refreshes
  the undone field from the CURRENT description (with or without photos) and reports when its sources then
  moved it, and the facts panel says so instead of "the earlier value is back"; Approve no longer promises
  that Undo restores the earlier value. The loop is dry at the materiality bar: what remains is the stated
  version-bump limit and a test-only gap (no provider-raising test drives a dataset switch, a hub pull or a
  backfill; none of those paths can reach a provider).
- **Found on the way (G18, not fixed here):** the rules read "bedroom has a window", "bedroom with
  window(s)" and "each bedroom has windows" as **no** window (`bedroom_window.neg` accepts "has / with" before
  an optional article), which triggers the deal-breaker. In the local copy of the active dataset one listing
  is blocked this way ("Bedroom with windows and deep closet"). Reported to the Human.

- **The deep reader (D30, D31), 2026-10-21.** Built `nest/vision/deep_reader.py` and the lab's blind comparison.
  Paid pilot on lab listing 557 (12 photos, all labeled by the Human), under the Human's $8 cap: **Claude Opus
  5.5 $0.57, GPT-6 Astra $2.13** for the listing (estimates); with two aborted attempts the pilot is at most
  $6.64 (known $4.10 + $2.54 worst case of one interrupted call). Found on the way: an **array of scores let a
  reader leave them all out** (now one required property per dimension, and the raw submission is kept);
  **Anthropic refuses the submission schema in strict mode** ("compiled grammar is too large", a free 400), so
  it is checked here instead. Then the Human moved the lab reading to the Claude subscription (D31); GPT-6
  Astra is the backup.
- **Review round 1 of the deep reader** (Workflow, 5 lenses, 3 skeptics per finding, 119 agents): **36 findings
  confirmed, 2 refuted; all 36 fixed** with tests (deep reader 28 tests; all G20 + access suites 197 pass).
  The weightiest: the lab form re-showed Claude's judgments instead of the Human's on a reopened photo, so a
  re-save would have overwritten theirs (a pre-existing template order bug; no damage yet: no saved label had
  judgments); the examples and the ground-truth agreement treated untouched pre-filled values as the Human's
  (on listing 557 none of the 12 classes and 45 answers were touched: the "agreement" was with gpt-5-mini);
  the handbook's worked readings leaked five listings' labels into their own reading; a sent-back submission
  could be lost; failed calls were charged $0 while the SDKs retried; votes were not tied to readings and the
  reveal was global and permanent.

- **Review round 2 of the deep reader** (Workflow, 4 lenses, 3 skeptics per finding, 94 agents): **28 findings
  confirmed (+1 split), 1 refuted; all fixed** with tests (deep reader 46 tests; all G20 + access suites 216 pass).
  The new Claude Code path was the main target: `cc-import` now matches photos by the pack's own order (media ids),
  imports only a reading that passes `cc-check` (or, with `--accept-incomplete`, its finished photos, marked), and
  one bad listing stops nothing else; `check_submission` reports everything the cleaning would drop and never
  raises; an unknown era stays unknown with its cue. Also: the handbook's sections 2 and 4 still quoted the
  Human's labels (now left out for listings they labeled; the six affected listings are read again); a stopped
  run keeps the held reading and logs the call in flight; a photo the model did not finish is never saved as a
  reading; a reveal names a pair any of whose readings was shown named, and a pair written after it is shuffled
  anew; reading ids are opaque; the agreement table names no model on photos still hidden and uses one cut-off
  per photo; a refused save keeps what the Human had touched.

- **Review round 3 of the deep reader** (Workflow, 3 lenses, 3 skeptics per finding, 57 agents): **18 findings
  confirmed, all rated low by the skeptics; all fixed** with tests (deep reader 61 tests; all G20 + access suites
  231 pass). A read-only audit of the real import found every label under the photo its pack showed, all 631
  zooms on the right photo, era codes kept and no failing reading imported; its one loss, long bases and cues cut
  at 500 characters, is fixed (2000) and the 47 readings are imported again whole. Also: a reading alone at a
  reveal is blind once its pair forms; the agreement compares only photos both models finished in a revealed
  pair and leaves out labels made over one model's own pre-fill (they count against that model only); a save
  records the pre-fill the page showed; every submission is logged on arrival (a killed run loses nothing);
  stamps are strictly increasing (the Windows clock ticks every ~15 ms); a re-pack moves old readings aside.

- **Review round 4 (convergence)** (Workflow, 2 lenses, 3 skeptics per finding, 11 agents; material defects
  only): **1 confirmed, low** (+1 split on the same point, 1 refuted): Claude's extra reserve was checked only when
  a later round was forced, so a paid zoom round could be stranded. Fixed: the reserve is part of the zoom-round
  look-ahead, and a round after a paid one is never refused for it; a cap sweep test proves a Claude listing either
  never starts or ends with a saved reading. **The loop is dry at the materiality bar.**

### Fossil record (NORTH_STAR §6)

| Entrant | Gold: present precision · unsupported absent · answer accuracy | Audit (upheld): false presence · wrong absence · class/room · invented summary | $ / listing | Why it lost | Revive when |
|---|---|---|---|---|---|
| `vision_qa_single_v1` single pass | 12/13 · 5 · .778 | 1 · 3 · 0/1 · 3 | 0.013 | one invented presence (a counter slot read as a dishwasher), which would fill a field unreviewed | cost matters more than a zero-false-presence record |
| `vision_qa_triage_v1` triage first | 12/12 · 7 · .786 (best) | 3 · 5 · 0/0 · 2 | 0.014 | the most invented presences in the audit — two exterior-door glass panels read as bedroom windows (a deal-breaker field) | a per-room prompt is needed for a new question set |
| `vision_qa_listing_v1` whole listing | 12/13 · 0 (best) · .641 | 1 · 1 · 2/0 · 11 | 0.018 | the lowest accuracy, and summaries that assert what one photo cannot show ("another view of the same room") | graft candidate: its caution on absence (it never made an unsupported absent on the gold) |
| `vision_qa_ledger_v1` Ledger reuse | 12/12 · 7 · .735 | 0 · 5 · 1/5 · 17 | 0.028 | the most expensive and the least honest: 1 of 112 photos answered from text alone, and old Ledger errors copied into its summaries | a much richer stored evidence layer exists |

## 7. Related

- `evolution/G10-vision-engine.md`, `G12-vision-scale-and-cost-monitor.md`, `G14-vision-to-product.md`
  (INV-1, INV-2), `G18-note-evidence.md` (§3.6, the write path), `G19-detail-simple-full.md` (verdicts).
- `scripts/vision_field_check.py` — the $0 check behind §1.
- `nest/vision/finalists.py`, `engines.py`, `present.py`, `verdicts.py`;
  `nest/enrichment/note_evidence.py`; `nest/data_foundation.py::human_locked`.
