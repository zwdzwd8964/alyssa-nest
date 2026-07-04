# G7 — Views & visual polish: pagination · filter UI + bugfix · mobile/Safari · feedback form · compare

**Evolution guidance (pre-implementation spec) for Nest's main program.** In the
[EVOLUTION_LOG.md](../EVOLUTION_LOG.md) §7 discipline; fill the G7 entry (skeleton at the end) on ship.

- **Generation ID:** G7
- **Parent version:** G6 (two-tier nav + Suggestion channel) / G6.1 (transit · markers · capture-sync)
- **Mode:** Open — a **UX / view / visual-polish generation**. **Complements** (all additive). Mostly
  **M5 (presentation)**; Track 4 also lightly touches **M7** (suggestion `payload`, already flexible — no
  migration). No scoring/preference/source change.
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4**.
- **Director's asks (2026-07-03), with priority:**
  - **Core (重点 = 美工 & 视图):** ① List-view **pagination**; ② **Filter UI** polish **+ fix the
    empty-input submit bug**; ③ **cross-browser / mobile (Safari) responsiveness**.
  - **Strong secondary:** ④ **Feedback system** — complete it, be **creative**. *(Director's G7 decision:
    finally define the input form — a **mixed form**.)*
  - **Nice-to-have:** ⑤ **Compare** — push it further.
- **Director's G7 decisions:** pagination = **numbered pages** ("page X of Y"); feedback form = **mixed
  (quick rating/tags + optional long-form) + creative touches**.

> Honesty (I2) is the one thing polish must never trade away: a prettier view may not bury an "unverified"
> badge, a red flag, a blocked listing, a fold-conflict, or an unknown value. Every track below carries
> that constraint.

> **⛔ Out of scope for G7 (director, 2026-07-03):** **no AI / LLM / embedding / preference-learning
> "brain" work of any kind.** G7 is purely presentation / view / UX polish and the similar objectives
> listed above. Do not slip in semantic search, an LLM-written anything, vector embeddings, or M2
> preference-model learning — even where a track *could* invite it (e.g. feedback categorization stays
> simple hand-picked tags, NOT an LLM classifier; compare highlighting is plain rule comparison, NOT a
> model). The preference-learning brain remains **brain-last**, a *future* generation — see the
> next-gen note, not this one.

---

## Track 1 — List pagination (numbered) · CORE

### 1.1 What's there
The `/` route (`app.py` `home`) builds `statuses` + a `filters` dict and renders the full ranked,
dedup-**grouped** result (`services.ranked_grouped` folds after filtering — G4). Today it returns
**everything on one page**.

### 1.2 Build
- **Numbered server-side pagination** over the **grouped/folded** result (paginate what the user sees — a
  folded cluster is one row — never raw pre-fold rows, or counts/pages would lie).
- `page` + `per_page` query params (sane default, e.g. 24/page); render **"page X of Y · N places"** and
  prev/next + numbered links. Preserve **all active filters, sort, and status** across page links (carry the
  querystring — `_nav_context` already exposes `lens_qs`).
- **Honesty across pages (I2):** the global ordering (blocked-last, fit-desc via `services.ranked`) must be
  computed over the whole set **then** sliced — so blocked listings still land last *globally*, not merely
  last-on-their-page. The count shown is the honest total (folded), matching the map's "N on map" style.
- Pagination must be **keyboard- and mobile-friendly** (large tap targets, Track 3).

---

## Track 2 — Filter UI polish + empty-input bugfix · CORE

### 2.1 The bug (root cause found — name it in the fix)
`app.py` `home` declares the numeric filters as **typed query params** — `price_min: Optional[float] =
None`, `price_max`, `beds_min`, `beds_max`, `max_deposit`. When the filter form is submitted with an
**empty** numeric field, the browser sends `price_min=` (empty string); FastAPI tries to coerce `""` →
`float` and raises a **422 validation error** — the "click confirm with blank input → bug" the director hit.

**Fix (clean, uses code that already exists):** the module already has `_num(value)` returning `None` for
`""`/`None`. Either:
- **(recommended)** accept these params as `Optional[str]` and run them through `_num()` before building
  `filters` (mirrors how `area`/`q` are already handled), **or**
- make the form omit empty fields on submit.
Prefer the server-side `_num()` fix — it's robust no matter what the form sends. Add a test that submitting
the filter form with every field blank returns **200 + the unfiltered list**, never a 422.

### 2.2 Filter UI redesign (M5)
- Restyle the filter panel — it "looks a bit ugly." Calm, grouped controls (price range, beds, neighborhood
  facets, the tri-state toggles: no-fee / verified-only / rent-stabilized-only / max-deposit), consistent
  with the map/listings visual system; clear **active-filter chips** with one-click clear (I5).
- **Mobile:** the sidebar filter should become a **collapsible drawer / bottom-sheet** on small screens
  (Track 3), not a squeezed column.
- **Tri-state honesty preserved:** unknown must never pass a positive filter and never be bucketed as false
  (the G4 contract) — the redesign is visual only, it must not change filter semantics.

---

## Track 3 — Cross-browser & mobile (Safari) responsiveness · CORE

The CSS already has responsive rules (~83 flex/grid/media occurrences) but the director reports it renders
differently across browsers and is **not friendly on mobile Safari**. Do a real responsive/compat pass:

- **Viewport & base:** confirm `<meta name="viewport" content="width=device-width, initial-scale=1">`
  (`base.html`); respect iOS **safe-area insets** (`env(safe-area-inset-*)`) for the sticky two-tier nav.
- **Safari-specific:** add missing `-webkit-` prefixes; avoid layout features Safari lags on (test `gap` in
  flex, `100vh` → prefer `100dvh`/`-webkit-fill-available` to dodge the iOS URL-bar jump); check `position:
  sticky` on the tier-2 nav row.
- **Touch:** tap targets ≥ ~44px; no hover-only affordances (the map/list hover-sync must have a tap
  equivalent); form inputs sized so iOS doesn't auto-zoom (≥16px font).
- **Layout:** the listings grid, filter sidebar→drawer, the **map** page, `/compare`, and the two-tier nav
  must all reflow cleanly at phone widths; **no horizontal page scroll** — wide content (compare table,
  map) scrolls inside its own container.
- **Test matrix (manual smoke — this is mostly visual):** mobile **Safari (iOS)**, Chrome, Firefox; phone +
  desktop widths. Since the director will test on a new device, list the exact pages to eyeball.

---

## Track 4 — Feedback / Suggestion system: mixed form + creativity · SECONDARY (substantial)

**G7 resolves G6's deferred form → a mixed form.** Builds on the G6 `Suggestion` entity.

> **Naming discipline still holds:** this is the `Suggestion` / `suggestions` path (Alyssa → maker about
> the app). It **never** touches `feedback_events` / `apply_feedback` / scoring / preferences.

### 4.1 The mixed input form (no schema migration — use G6's `kind` + `payload`)
G6 built the suggestion store **form-agnostic** (`kind` + a flexible `payload` JSON). G7 fills it in:
- **Quick layer:** a fast **rating** (e.g. 1–5 or an emoji scale) + optional **category tags** (e.g. *bug ·
  idea · listing-data · design · other*). Stored in `payload` (`{"rating":4,"tags":["design"]}`) with
  `kind="mixed"` — **no migration** (that was the whole point of the G6 seam).
- **Depth layer:** an optional **long-form** text box (the existing `body`).
- She can send just a rating, or a full note — low-friction by default, deep when she wants.
- **Auto-context (already in G6's `context`):** keep auto-capturing the current route + `listing_id`; make
  it visible/removable so she knows what's attached.

### 4.2 Creative touches (director invited creativity — proposed; tune in review)
- **"You asked → done" loop:** the maker can mark a suggestion **`shipped`** (a status, not a text reply);
  Alyssa sees a warm, quiet acknowledgment ("You suggested this — it's live now ✨") on her next visit.
  *This is a deliberate, light extension of G6's one-way stance — it's a **status acknowledgment, not a
  two-way text conversation** (the reply seam stays schema-only, no free-text reply UI). Flagged so the
  director can veto if he prefers strict one-way.*
- **Emoji quick-react / mood:** a one-tap sentiment so she can react without typing.
- **Verbatim echo on send** (already an I2 pattern in G6): show her exactly what was recorded.
- **Inbox upgrade (maker side):** the Develop → Inbox view gets rating/tags/context at a glance, filter by
  tag/status, and the "mark shipped/read/archived" controls (archive = status change, never delete — I6).
- Delivery honesty (I2): email is **dormant** until SMTP is configured (G6) — the confirmation copy must not
  claim it was emailed if it wasn't; the inbox stays the source of truth.

### 4.3 Tests
- A rating-only submit and a tags+long-form submit both store under `kind="mixed"` with the data in
  `payload` — **no schema change**; round-trip intact.
- Isolation: a suggestion does not touch `feedback_events`, preferences, or any score (assert unchanged).
- Append-only: `shipped`/`archived` are status changes; no delete path.
- The "you asked → done" acknowledgment renders only for `shipped` suggestions and is honest (no fake
  status).

---

## Track 5 — Compare enhancement · NICE-TO-HAVE

`/compare` (route + `compare.html`) compares selected listings. Push it further, honesty-first:
- **Responsive:** desktop side-by-side table → **stacked cards** on mobile (Track 3); the wide table scrolls
  in its own container, never the page.
- **Best-in-row highlighting:** mark the winner per attribute (lowest rent, most beds, best fit, shortest
  commute, verified) — but **mark unknowns as unknown**, never let a blank win or lose silently (I2).
- **Richer rows:** include the G5 **commute** (labelled source/mode), honesty state (unverified/blocked),
  fold info, and key red flags — the same signals the list/map show, so Compare doesn't drop honesty.
- **Frictionless add/remove:** easy to add from the list (the multi-select already feeds `?ids=`), remove a
  column, and clear.

---

## Gate check (all tracks)
| Principle | Requirement |
|---|---|
| **I2 Honesty** | Pagination totals/order honest (blocked-last globally; folded counts真); filter unknowns never pass/flip; feedback verbatim + delivery-honest; compare marks unknowns, never a silent winner. |
| **I3 (v1.4 floor)** | No new outbound data flows in G7 (pure presentation). Nothing to log beyond existing paths. |
| **I5 Explainability** | Active-filter chips; "page X of Y"; compare shows *why* a cell wins; feedback context visible. |
| **I6 Append-only** | Suggestions/statuses never deleted. |
| **I7 Sovereignty** | Alyssa controls filters/compare/feedback; the "you asked→done" loop is maker status she can see, not a lock. |
| **I8 English** | All code/UI/tests English. |

## Tests (extend the suite; keep green)
- **Filter bug:** all-blank filter submit → 200 + full list (no 422); each numeric filter still works when
  filled; tri-state unknown-safety preserved.
- **Pagination:** page math ("X of Y"), filters/sort/status carried across pages, blocked-last is *global*
  not per-page, folded clusters counted as one.
- **Feedback:** rating-only + tags+long-form store under `kind="mixed"` in `payload` with no migration;
  isolation from the preference loop; `shipped` acknowledgment honest.
- **Compare:** best-in-row highlight correct; unknowns marked, never silent winners.
- **Responsive (manual smoke — mostly visual):** Safari iOS + Chrome + Firefox, phone + desktop; no
  horizontal page scroll; filter drawer, nav, map, compare reflow; tap targets adequate.

## Fossil / rollback
All tracks are additive, presentation-mostly, reversible. The filter fix is a strict bug fix. Record any
culled sub-design (e.g. infinite-scroll considered-and-rejected for Safari; a two-way reply UI considered)
as a fossil in the G7 entry (§6/I6).

## Handoff checklist for the mainline dev chat
1. Read [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + this doc. Pure M5 (+ flexible-payload M7); no amendment.
2. **Core first:** Track 2 bugfix (the 422) → Track 1 pagination → Track 3 responsive/Safari pass.
3. **Then Track 4** (mixed feedback form + creative loop) — reuse G6's `kind`+`payload`, keep it isolated
   from `feedback_events`.
4. **Track 5** if budget remains.
5. English-only (I8). Write the tests above; **manually smoke on mobile Safari** (mostly-visual work —
   the `verify`/`run` skills apply). Keep the suite green.
6. Fill the EVOLUTION_LOG **G7** entry. Nothing merges to `main` without the director's explicit approval
   (I7).

## EVOLUTION_LOG G7 entry — skeleton (fill on ship)
```
### G7 — Views & visual polish

- Generation ID: G7
- Parent version(s): G6 / G6.1
- Child variants: none — human-specified UX/view-polish generation (complements).
- Mutation description: §5 UX-first — list numbered pagination; filter UI redesign + empty-input 422 fix;
  cross-browser/mobile (Safari) responsive pass; feedback mixed-form (G6 form-decision resolved) + creative
  "you asked→done" loop; compare enhancement.
- Mode: Open. North Star v1.4, no amendment (pure presentation).
- Scores (§4): Gate PASS — [I2: pagination/filter/compare/feedback all honesty-preserving; I5 chips + page
  counts; I6 suggestions append-only; I8]. Fitness: [effort/calm ↑, mobile reach ↑, a real bug killed,
  feedback loop closed for an art-student user].
- Selection result: survived / [track]
- Fossil status: living = [...]; fossils = [infinite-scroll; two-way reply UI; ...].
- Tests: [N] pass. Manual smoke: Safari iOS / Chrome / Firefox, phone+desktop — [result].
- Human notes: [director: views/美工 focus; numbered pagination; mixed feedback form + creativity; compare
  further; the filter 422 bug].
- Next-generation recommendation: [the preference-learning brain (M2) is still the biggest gap — brain-last
  says it's next after the body is polished; also HTMX instant-filter; DHCR enrichment; two-way feedback].
```
