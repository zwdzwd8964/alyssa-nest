# G19 — The listing page: a map, and a Simple | Full view

**Design doc (approved by the Human's questionnaire, 2026-10-12), then record.** Parent: G18 (`780a002` on
`main`). Branch `feat/detail-simple-full`. Mode: **Open / complement**, one read-side capability, no
tournament (NORTH_STAR §5 v1.3). Governed by NORTH_STAR v1.4; no amendment.

## 0. Boundary

- **Read and display only.** No change to scoring, ranking, preferences or table structure; no new
  dependency. The only new writes are append-only `decision_log` events (a review verdict, a map
  session), which the scorer and recommender never read.
- **The vision red line holds (INV-1/INV-2).** A vision verdict lives in `decision_log`, is read only by
  the detail page, never reaches `listings.attributes`, any `ScoreResult.metrics` key, `recommend.py`,
  `nest/scoring/` or feedback weights.
- **Append-only (I6).** A rejection is a new record beside the model's reading; the reading is never
  deleted or overwritten and stays viewable. Undo is another appended record.
- **Honest map (I2/I3).** No coordinates → no pin, never an invented position. Online tiles are logged
  as `outbound_geo` only when they actually load.
- **English only (I8)** in code, comments, UI copy and commits.

## 1. Origin (the Human, 2026-10-12)

The detail page has only a text address, and about 14 sections — too much for someone who just wants to
look at a flat. Asked for: an embedded map; a Simple view for clients and a Full view for review; in Full
view an approve / reject on every LLM-produced reading.

## 2. The Human's decisions

| # | Question | Choice |
|---|---|---|
| Q1 | Where vision verdicts are stored | a `decision_log` event (`vision_verdict`) — no table change |
| Q2 | Vision verdict granularity | **each photo reading + each photo note** |
| Q3 | G18 buttons | relabel **Approve / Reject** (+ Unknown); same `confirm` / `wrong` semantics |
| Q4 | Other LLM readings without a control | add a record-only verdict to G18's **"readings not used"**; G8 `llm_features` is out of scope |
| Q5 | Coordinates | **exactly as `/map`** (`services._listing_coord`: the listing's own lat/lng) |
| Q6 | When `outbound_geo` is written | **only when tiles really load** (a same-origin beacon just before the Maps script) |
| Q7 | `/map` gap (tiles load with the toggle off / no anchor and nothing is logged) | **fix it**; share one logging helper |
| Q8 | Map content | **one marker** (the listing) |
| Q9 | Sections outside the table | deal-breaker banner and the feedback toast in **both** views; the "only the search thumbnail" note **Full only** |
| Q10 | Simple "Notes" | shows the **description text** (plain) when the description was read; Full keeps it in the facts panel, not repeated |
| Q11 | LLM-read values in Simple (chips, deposit, application fee) | a quiet **"from the description"** tag, the quote on hover; "confirmed" once approved; a rejected reading is not shown |
| Q12 | Links to Full-only anchors (`#complete`, `#facts`, `#fact-*`, vision) | **switch to Full, then jump**, also when arriving from another page |
| Q13 | `?view=` | sets the view **and remembers it** |
| Q14 | A rejected photo reading and "What the photos actually show" | excluded from that summary **on the detail page only**, with "N rejected by you"; Top Picks, `/welcome` and every other page are unchanged |
| Q15 | Who may approve / reject | **anyone who opens the page** (like G18's facts route), same-origin only, cross-site refused |
| Q16 | Undo for vision / not-used verdicts | **yes** — an appended "clear" record |
| Q17 | Trying it | a separate **:8965** on a copy of the current data (`:8964` keeps running `feat/harvest-tool`) |
| Q18 | Review | this short doc + a **light** review and a browser smoke run |
| Q19 | G18 test leak (`NEST_SKIP_PRIVATE_GOLD` flagged as a leaked config) | **fix it** (allowlist) |
| Q20 | (after the review, S5-3) Simple hides every photo note, e.g. "virtually staged" | **one Simple-only line** under the gallery: "N notes from our photo read — e.g. … See them in Full →" (rejected notes not counted) |
| Q21 | (S5-4) capture prompts in Simple ("Fill in this field to be sure", "use the capture bookmarklet", the fit pill's "capture more to sharpen") | **left out of Simple**; the risk itself stays in both views; Full unchanged |
| Q22 | (S5-5) the fees' "from the description" tag | **keep it in both views** |
| Q23 | next step | **the Human tries it on :8965 first**; merge and deploy decided later |

Fixed by the spec: Simple is the default for everyone; any visitor can switch; the section table below.

## 3. Design

### 3.1 Sections per view (★ = Simple; Full shows everything)

| Section | Simple | Full |
|---|---|---|
| Header (title/address, neighbourhood, type, rent, status, fit, source link) + **the Simple / Full toggle** | ★ | ✓ |
| Gallery | ★ | ✓ |
| **Map (new)** | ★ | ✓ |
| What we know about this unit (chips) — Simple: tag + hover quote | ★ | ✓ |
| Deal-breaker banner, feedback toast | ★ | ✓ |
| The real numbers | ★ | ✓ |
| What to know: the good and the bad | ★ | ✓ |
| How do you feel about it? (buttons; the long hint Full only) | ★ | ✓ |
| Notes (Simple: the description text when it was read) | ★ | ✓ |
| "Only the search thumbnail" note | | ✓ |
| What the photos actually show / What each photo shows | | ✓ |
| How this listing changed | | ✓ |
| Rent-stabilization signal | | ✓ |
| Why this score | | ✓ |
| What we read in the description | | ✓ |
| Complete this listing | | ✓ |
| Your history with this place | | ✓ |

**Mechanism.** Every section is rendered server-side (existing tests keep their text); Full-only blocks
carry `data-full`, Simple-only blocks `data-simple`. `<article class="detail" data-view="…">` gets its
initial view from `?view=` (else `simple`); a tiny inline script right after the article's opening tag
applies `?view=` or the stored choice (`localStorage`, try/catch) before the rest is parsed, so there is
no flash. CSS hides by view. The toggle (`Simple | Full`, in the header) switches instantly and stores
the choice; `?view=` also stores it. A hash or link to a Full-only anchor switches to Full first.
Redirects after a review action land on a Full-only anchor, so the reviewer stays in Full.

### 3.2 The map

- `services.listing_coord(listing)` (public name for the `/map` rule) and
  `services.detail_map(settings, listing)` → `{state: map | no_coords | no_key | offline, coords,
  key, map_id, gmaps_url, address}`. The key is passed only when the state is `map`.
- Section "Where it is", under the gallery: a map div with one `AdvancedMarkerElement`; loaded by an
  `IntersectionObserver` on first view (the `/map` loader URL with its own callback), `onerror` and a
  `gm_authFailure` hook fall back to the link.
- Fallbacks: no coordinates → the address, "Location not available yet", and a Google Maps **search
  link by address**; no key or the online map switched off → the same link (by coordinates when known),
  no tiles.
- `outbound_geo` (I3): `POST /listings/{id}/map-session` (PUBLIC, same-origin, dataset-stamped) writes
  `{provider: google, endpoint: tiles, origin: [lat, lng], destinations_count: 0}` with the listing id,
  called once just before the script is injected. One shared helper `log_tile_session`.
- `/map` fix: tiles load only when the key is set **and** the online map is on, and every tile load is
  logged (no longer conditional on a commute anchor).

### 3.3 Approve / Reject (Full view)

LLM-produced readings on the page and their control:

| Reading | Control |
|---|---|
| G18 description facts (rule+LLM, LLM), incl. rule-vs-LLM conflict rows | the existing G18 form, relabelled **Approve / Reject** (+ Unknown); unchanged semantics (`confirm` sets the value by hand and locks it; `wrong` as today) |
| G18 readings not used (gated out) | new record-only verdict (`reading_verdict`), never touches a field |
| G14 per-photo reading (room + caption) | new `vision_verdict`, keyed by the `media_vision` row id |
| G14 photo notes (observed / inferred) | new `vision_verdict`, keyed by (row id, note) |
| G14 coverage summary | derived; recomputed on the detail page without rejected photo readings |
| G8 `llm_features` (pet-chip fallback) | out of scope (Q4) |

- Storage: `decision_log` events `vision_verdict` / `reading_verdict`, payload with the reading's identity,
  a copy of the reading, the verdict (`approve | reject | clear`) and the time. Current state = the newest
  event per reading; a verdict on a reading that has since been re-analysed (a newer row) is stale and
  ignored.
- One route `POST /listings/{id}/review` (PUBLIC in `ROUTE_POLICY`, `same_origin`, dataset-stamped), never
  rescoring. Module `nest/vision/verdicts.py` for vision and `nest/web/reviews.py` for not-used readings —
  imported only by `app.py` / the detail page.
- Display: Full shows "Approved by you on …" / "Rejected by you on …" + Undo, a rejected reading greyed but
  readable. Simple never shows vision or not-used readings.

## 4. Tests to add

Section sets per view (both rendered, attributes correct; toggle markup; `?view=`); anchors switch to Full;
map: coordinates → map block + loader + no log on render; one beacon POST → one `outbound_geo`; no
coordinates / no key / toggle off → link only, no loader; `/map` with the toggle off loads no tiles; every
review verdict and its undo append records and leave `scores` (count, max id, every total and metrics),
the Top Picks order and the INV-1 source scans unchanged; cross-site review / beacon POSTs refused; route
policy completeness; the polish-test allowlist.

## 5. Left open (defaults)

- The map is not shown on list cards or Top Picks; detail page only.
- A map session is logged once per page load (scrolling back does not log again).
- Simple hides the source quote in chips behind a hover tooltip (`title`); touch devices see the tag only.

## 6. What was built

Branch `feat/detail-simple-full` from `main` `780a002`, built in a separate worktree; `main`, production
and `:8964` untouched. Five code commits — S1 views `f648d75`, S2 map `4059dd8`, S3 approve / reject
`369af1b`, S4 integrate `1fb8fb2`, S6 review fixes `cb84c35` — then this document. 16 files, about
2,370 lines added (1,416 of them tests), 60 removed. No schema change, no new dependency, no change to
scoring, ranking, preferences or feedback.

**New modules** (each imported only by `nest/web/app.py`; a source scan pins it):
- `nest/vision/verdicts.py` — `vision_verdict` events. `record_verdict(conn, listing_id,
  media_vision_id, unit, note_key, verdict)` appends one `decision_log` row (payload: the photo's
  `media_id`, the `media_vision` row id, engine, model, unit `photo | note`, note key, verdict
  `approve | reject | clear`, a copy of the reading, the time) after checking the row is this listing's
  production-engine reading, still the newest reading of its photo, and analysed; it never commits.
  `current_verdicts` folds the events (newest per reading; `clear` removes it; a verdict on a row that is
  no longer its photo's newest is stale and dropped). `apply_verdicts(conn, listing, view)` returns the
  detail page's own copy of `present.listing_view`: every photo reading and every photo note (the six
  shown and, since S6, the rest in `notes['more_items']`) carries its row id, page anchor
  (`vr-<mv>`, `vn-<mv>-<slug>`) and verdict, and a rejected photo reading leaves the coverage summary
  ("N photo readings rejected by you") — on this page only (Q14).
- `nest/web/reviews.py` — `reading_verdict` events on G18's "readings not used": `identity` (target, by,
  quote with CR/LF normalised, text hash), `record_reading_verdict` (refuses a reading that is not among
  the current `note_evidence.rejected[]` under the current text hash), `current_verdicts`, and `annotate`
  (adds the control and anchor `rd-<sha1[:12]>` to each row of the panel). It never touches a field.

**Changed.**
- `nest/services.py` — `listing_coord` (the public name of `/map`'s rule: the listing's own lat/lng, no
  fallback, no geocoding), `MAP_CENTER`, `GMAPS_SEARCH_URL`, `DETAIL_MAP_STATES`, `map_tiles_on`
  (a browser key and the online map on), `log_tile_session` (the one writer of `outbound_geo` tile
  sessions) and the pure `detail_map(settings, listing)` → `{state: map | no_coords | no_key | offline,
  coords, key (only for map), map_id, gmaps_url, address}`.
- `nest/web/chips.py` — `quiet_tag` / `fee_tags` and each chip's `tag` / `tag_title` (Q11: "from the
  description" with the quote as the tooltip, "confirmed" once set by hand; none on a disputed chip).
- `nest/web/app.py` — `listing_detail(..., view, rv)` (the initial view, the verdicts, the review toast,
  `fee_tags`, `geo`); `/map` loads Google's tiles only when `map_tiles_on`, and every tiled render logs one
  session through `log_tile_session` (Q7). `nest/web/auth.py` lists the two new routes as PUBLIC.
- Templates: `listing_detail.html` (the article's `data-view`, the early view script, the header toggle,
  `data-full` / `data-simple` on the blocks of §3.1, "Where it is" with its beacon-gated loader, the
  review controls, the toggle / anchor script), `_macros.html` (`review_control`, and since S6
  `photo_note`), `map.html` (the Google path rendered only with a key and the online map on).
- `nest/web/static/style.css` — one G19 block after `.toast`: the view rule
  `.detail[data-view="simple"] [data-full], .detail[data-view="full"] [data-simple] { display: none
  !important; }`, the toggle, `.kn-tag` / `.cost-tag`, `.notes-desc`, `.where-*`, `.rv-*`, `.vn-fold`,
  the review anchors' `scroll-margin-top`, the 560px and print rules.

**Routes** (both PUBLIC in `ROUTE_POLICY`, each refusing another site's POST itself with 403, both
dataset-stamped by the G17 middleware, neither rescoring):
- `POST /listings/{id}/map-session` — the page's beacon, sent once when "Where it is" first scrolls into
  view and just before the Maps script is injected; one `outbound_geo` record
  `{provider: google, endpoint: tiles, origin: [lat, lng], destinations_count: 0}` with the listing id, or
  400 with the state when the map may not load (Q6).
- `POST /listings/{id}/review` — `kind` = `vision_photo` | `vision_note` | `reading`, `verdict` =
  approve | reject | clear; 303 back to the item's Full-only anchor with `?rv=<where>-<outcome>`; a refusal
  (`bad`, `gone`, `stale`) writes nothing.

**The page.** Simple is the default; `?view=` sets the view and the page remembers it; the toggle switches
in place and remembers it. A link to, or a page opened at, an anchor inside a Full-only block shows Full
for that visit and opens any fold around the item (S6). G18's buttons read Approve / Reject (+ Unknown),
same `confirm` / `wrong` (Q3).

## 7. Review of the build

The Human chose a light review and a browser smoke run (Q18).

**Smoke runs** (headless Chromium on scratch copies of the rehearsal databases, every non-local request
aborted, a fake browser key, servers on 8971–8976 killed afterwards): S1 the views on listing 4080 (default,
toggle, reload, keyboard, `#facts`, blocked storage, 375px, print); S2 the map on 4001 / 4014 (no beacon
before reach, one POST and one `outbound_geo`, `gm_authFailure` and a failed loader fall back, no key → no
loader); S3 17/17 (Reject, Undo, Approve on listings 47 and 54, the not-used fold); S4 51/51 (listings 46
and 50, all four review kinds, the beacon, cross-site refusals, `scores` and `media_vision` unchanged by any
verdict); S6 41/41 + 8/8 (below).

**S5 — the light review** (`git diff main..1fb8fb2`; listings 575, 389, 557, 294, 71 and 50 read in both
views). Held: the vision red line (only `app.py` imports the verdict modules; nothing in recommend,
scoring, feedback or data_foundation reads their events); append-only (INSERT only, Undo appends);
escaping (an injected payload in the title, address, description, caption, note, cue and not-used quote
came out escaped; the JSON block goes through `tojson`); map gating (the key only in state `map`; with the
online map off neither page carries the key or the loader and the beacon answers 400); the routes' policy;
English only; every reading §3.3 lists has its control on screen. Findings and their outcome (S6):

| # | Finding | Outcome | Regression test |
|---|---|---|---|
| S5-1 should-fix | Following a link to a Full-only block (a chip's "Capture to confirm →", a review redirect's `#vr-…`) showed Full **and stored it**, so every later listing opened in Full; after toggling back to Simple the `#anchor` stayed in the URL and a reload forced Full again | **Fixed.** An anchor shows Full for that visit only; only the toggle and `?view=` are remembered; the toggle drops a stale `?view=` and `#anchor` from the URL | `test_g19_views::test_an_anchor_shows_full_for_this_visit_only_and_the_toggle_clears_it`; smoke checks (a)–(d) |
| S5-2 should-fix | Only six photo notes had a control; the rest were a bare "+ N more notes, deduped" (86 of 115 vision listings; 12 on #389) — Q2 asks for one on each note | **Fixed.** `apply_verdicts` keys the whole deduped list; Full lists the rest in a closed fold "+ N more notes", each with Approve / Reject (`_macros.photo_note`); the fold opens when a review lands on it, and the anchor script opens any fold around a linked item (the not-used fold too) | `test_g19_verdicts::test_every_photo_note_past_the_first_six_has_its_control_in_a_closed_fold`; smoke: 12 controls on #389, a Reject lands open and on screen |
| S5-3 should-fix (the Human's) | Simple hides every photo note, including "virtual staging" (#71, #237), while the footer says Nest "never hides a red flag" | **Not changed — for the Human (§9).** §3.1 and §3.3 ("Simple never shows vision or not-used readings") are the Human's decisions | — |
| S5-4 cosmetic | Simple carries prompts for the person capturing listings | **Fixed in part:** a chip's "Capture to confirm →" is Full-only (a disputed chip keeps "See what we read →" in both views). The older copy ("Fill in this field to be sure.", "use the capture bookmarklet" in What to know; the fit pill's "capture more to sharpen") is shared with other pages — left for the Human | `test_g19_views::test_the_capture_prompt_on_a_chip_is_full_only`; smoke (c) |
| S5-5 cosmetic | `/map` logs its tile session at render, so a `/map` whose Google script then fails still has its record; the fees' "from the description" tag shows in both views, unlike the chips' | **Not changed, by design.** `/map` requests Google's script on load whenever it carries the key, so its render is the outbound request (the record errs toward I3); a beacon would also drop the current session from `/map`'s own audit list on that page. In Full the fee tag is the only source note at that spot (a chip shows its quote and source there instead) | — (S2's `/map` tests stand) |

## 8. Tests

- **Suite** (`NEST_SKIP_PRIVATE_GOLD=1`; G18's private gold set is not in the worktree): baseline on
  `780a002` **1,384 passed, 14 skipped, 1 failed** (the env-leak test flagging the gold opt-out, fixed by
  Q19) → S4 `1fb8fb2` 1,434 / 14 / 0 → **S6 `cb84c35` 1,437 passed, 14 skipped, 0 failed in 421 s**.
  The 14 skips are the baseline's own. Wall time on this machine varies with load (S4: the same code in
  287 s, 396 s and 445 s).
- **G19 adds 52 tests in three files:** `test_g19_views.py` 18 (the §3.1 section table, the toggle,
  `?view=`, the early script, the anchor script and its visit-only rule, the capture prompt, the CSS, the
  chip and fee tags, escaping), `test_g19_map.py` 16 (the coordinate rule, `detail_map`'s states and
  links, the block and its loader, no log on render, one beacon → one `tiles` record and no score change,
  refusals 400 / 403 / 404 / 409, route policy, escaping, `/map` with the map off or no key, with and
  without an anchor), `test_g19_verdicts.py` 18 (each verdict and Undo appends one row and leaves the
  `scores` table, every latest total and metric, every attribute and `media_vision` row, `/top-picks`,
  `/welcome` and an INV-2 re-score unchanged; identity and copy; state lines, Undo and greying; controls
  only inside Full-only blocks; the G18 labels; stale and refused verdicts; cross-site and stale dataset;
  the summary on the detail page only; notes keyed by the shown occurrence and every note past the first
  six; the record-only reading verdict; the source scans) — plus Q19 in `test_g15_3_polish.py`.
- **Existing tests changed, same assertions:** `test_g15_3_hardening.py` (picks `/map`'s script by
  `function popupHTML(`), `test_g61.py` (the Google pill path checked with a fake key and the map on),
  `test_g15_3_polish.py` (Q19). No pre-G19 assertion was weakened; the detail-page tests that assert
  Full-only text with no `view` parameter stay green because every section is still rendered.
- **S6 smoke** (`scratchpad/s6smoke/`: `smoke.py`, `smoke2.py`, their `.out`; :8976 on a copy of the
  rehearsal archive, then killed): the S5 findings reproduced on `1fb8fb2` (9 failures, then the run
  stopped at the missing fold), then **41/41**
  after the fix — anchor visits not remembered, the toggle drops the hash, the capture prompt hidden in
  Simple, the fold on #389 (closed, "+ 12 more notes", 12 controls, a Reject lands on the open fold and on
  screen, a fresh browser at the redirect sees Full and the next listing Simple), 375px with the fold open;
  and **8/8** for a plain link (no `?rv=`) into a closed fold (#389's notes, #54's not-used readings).

### 8.1 The Human's follow-up (Q20–Q22, after the review)

- **Q20:** `verdicts.simple_hint(view)` (detail page only) counts the notes the reviewer has not rejected
  and names one, an observed note first; `listing_detail.html` shows `p.photo-hint[data-simple]` under the
  gallery, linking to `#vision-reads` (a Full-only anchor: Full for this visit).
- **Q21:** `chips.simple_flag(flag)` drops the sentences addressed to whoever captures listings (capture,
  bookmarklet, "fill in this field") and the pointer to the Full-only facts panel; a message made only of
  such sentences is kept whole, so a risk is never blanked (I2). `_macros.flag_item_views` renders a flag
  once when both wordings agree, else a `data-full` and a `data-simple` span. The fit pill's "capture more
  to sharpen" is `span.fit-sharpen[data-full]` — it acts only inside the listing page; cards keep it.
- **Tests:** +5 (`test_g19_verdicts.py` 3, `test_g19_views.py` 2) → **1,442 passed, 14 skipped, 0 failed
  in 408 s** (`NEST_SKIP_PRIVATE_GOLD=1`).

## 9. Open for the Human (I7)

1. ~~S5-3~~ decided (Q20) and built. ~~The rest of S5-4~~ decided (Q21) and built. ~~The fees' tag~~ stays
   in both views (Q22).
2. ~~—~~
3. **S5-5, the `/map` record:** it still logs at render (Google's script is requested on load there);
   moving it onto a beacon like the listing page's is a possible follow-up.
4. **The map's coverage:** no building-coordinate fallback (the research counted +5 / +28 more maps if the
   building's coordinates were used); a listing without its own coordinates gets the address link only.
5. **Q17:** try it on `:8965` on a copy of the current data (`:8964` keeps `feat/harvest-tool`).
6. **Known limits, accepted:** the source tooltip uses `title` (no keyboard or touch, §5); a verdict on a
   hidden duplicate of a note (another photo's row) is recorded but not shown; G8 `llm_features` has no
   control (Q4); the coverage summary's copy lives in both `present` and `verdicts._summary` (a test keeps
   them equal); a beacon whose page closes before Google's script arrives still leaves its record; vision
   verdicts appear only where `media_vision` rows exist (locally, the archive dataset).
7. **Merge, push, deploy and the `EVOLUTION_LOG` / dashboard entry** — the Human's call (I7) and the record
   niche's work. Deploying is code-only: no schema change, no new setting; the new `decision_log` event
   types are `vision_verdict` and `reading_verdict` (and more `outbound_geo` tile records). Rollback =
   redeploy the previous code; the appended records stay and nothing reads them.
