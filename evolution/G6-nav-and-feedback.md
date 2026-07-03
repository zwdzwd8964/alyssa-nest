# G6 — Navigation restructure · Alyssa→maker feedback channel

**Evolution guidance (pre-implementation spec) for Nest's main program.**
Self-contained brief for the mainline dev chat, in the [EVOLUTION_LOG.md](../EVOLUTION_LOG.md) §7
discipline. The EVOLUTION_LOG G6 entry (skeleton at the end) is filled when the work ships.

- **Generation ID:** G6
- **Parent version:** G5 (map + commute)
- **Two tracks (complements — both kept, neither culls the other → §5 v1.4 sequential spine):**
  - **Track A — Navigation restructure.** Already run as a Pick·UX-first tournament; **Variant B
    (two-tier nav) SELECTED by the director (2026-07-03)**. Dev-ready. (Was `G6-nav-restructure.md`.)
  - **Track B — Alyssa→maker feedback channel** (NEW, this round's main build). Open · new-feature. A
    place for Alyssa to send *the maker (you, the director)* suggestions about the app itself. The
    **specific input form** (multiple-choice / rating / long-form) is **deferred by the director** —
    build the feature form-agnostically now, decide the modality later.
- **Sequencing (§5 v1.4):** both tracks touch the shared `web/` shell, so run them **in order on the
  mainline** — **Track A first** (it reshapes the nav shell), then **Track B** (the feedback affordance
  slots into the new nav). Linear cost, clean lineage.
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4**.

> **⚠️ Naming discipline (critical).** "Feedback" already exists in Nest as `FeedbackEvent` /
> `feedback_events` / `feedback.apply_feedback` — that is Alyssa's **like/reject/save reactions to
> listings**, which teach the **preference model**. Track B is a **completely different thing**: Alyssa's
> **suggestions to the maker about the app**. **Do NOT extend `feedback_events` or `apply_feedback`.**
> Track B gets its **own** entity — `Suggestion` / `suggestions` — and its own code path. In the UI it may
> be labelled "Feedback," but internally it must never collide with the listing-reaction feedback loop.

---

# TRACK A — Navigation restructure (SELECTED: Variant B, two-tier nav)

**Mode:** Pick · UX-first (§5). **Layer:** M5 only — no scoring/preference/source/schema change.
**Kind:** substitutes (three IA designs for one problem → tournament, one survivor). Visual mockups:
[docs/G6-nav-proposals.html](../docs/G6-nav-proposals.html).

## A1. The problem
The nav is **8 flat siblings** (`Listings · Map · Search · Duplicates · Add a place · Preferences ·
Fossils · Memory`) presented as peers, but they sit at different **altitudes** (a page opened ~20×/day
is a visual equal of one opened ~monthly). Two browse *lenses*, three intake *channels*, and three
*system* pages are jammed on one line with no grouping. Director's words: *"many subpages are not
equivalent sibling relationships."*

## A2. The shared spine (all variants agreed) — the 8 collapse into 4 groups
```
Nest
├─ Places        two lenses on ONE set of homes   →  List · Map · (Compare = action)
├─ Add           how homes get in — 3 channels     →  Capture · Search · Import
├─ Develop       the system observing/maintaining itself → Duplicates · Fossils · Memory
└─ Preferences   her settings — hers to tune
```
Embedded decisions (director, 2026-07-03):
- **Compare is an action, not a nav item** — multi-select inside Places, not the top bar.
- **"Develop" = the system's self-observation area** — not a maintenance bucket; the future home of the
  **evolution dashboard / EVOLUTION_LOG** in-app (`docs/dashboard.html` + lineage), with room for an
  `Evolution` sub-page. Today its row is `Duplicates · Fossils · Memory`.
- **Fossils stays under Develop** (with its "reconsider" action) — rejected places are system self-memory.

## A3. Selected design — Variant B, "Two-tier nav"
Primary bar of the 4 groups **+ a persistent second row** showing the current group's sub-pages (always
visible, no hidden state). Chosen for **explicit, always-visible hierarchy** (highest discoverability,
mirrors the system's "layers" model) over A/C's extra minimalism. **Fossils:** Variants A ("4 tabs,
sub-tabs inside") and C ("heart-first, back-office in a menu") are **fossilized** (§6), kept with reasons;
graft their best ideas (give Map prominence in B's second row; A's List↔Map lens-toggle feel).

## A4. Gate + open implementation calls
**Gate PASS** — M5-only; no §2 surface (honesty markers, red flags, "unverified" badges, dup-conflict all
preserved; English; no data-flow change). Reversible, small blast radius. Two safe-to-decide-in-Main IA
calls: whether **Compare** shows as a Places sub-item or a Develop-adjacent action; and whether the second
row appears on every group or only groups with >1 sub-page (Preferences has none).
**Note for G6:** the new **Feedback** affordance (Track B) must be placed into this new nav — see B4.

---

# TRACK B — Alyssa→maker feedback channel (NEW · main build)

**Mode:** Open · new-feature. **Layers:** M6 (new feature scope) + M7 (new schema entity) + M5 (submit UI
+ maker inbox) + a small outbound **email** adapter (M3-style). **Director's decisions:** in-app inbox
**+ email notification** on submit; **one-way** now (Alyssa → maker), with a **reply seam** reserved in the
schema for a possible future two-way upgrade. **Form deferred** — build it form-agnostic.

## B1. What it is (and is NOT)
- **IS:** a lightweight channel for Alyssa to tell the maker "here's what I think / what's broken / what
  I wish Nest did." Stored locally, surfaced to the maker in an inbox, and emailed to the maker on submit.
- **IS NOT:** a listing reaction (that's `feedback_events`), and NOT a preference-model input. A suggestion
  **never** touches scoring or the preference model. (If Alyssa's suggestion later inspires a preference
  change, that's the maker's manual call, not an automatic nudge.)

## B2. Data model (M7) — form-agnostic from day one
New entity `Suggestion` (`models.py`) + `suggestions` table (`db.py`, created on init; idempotent G6
migration for existing DBs, per the G2/G4 precedent). Fields:

| Field | Type | Purpose |
|-------|------|---------|
| `id` | int PK | — |
| `created_at` | iso str | when she sent it (I6) |
| `body` | text | the free-form message (v1's whole content) |
| `kind` | text, default `"note"` | **placeholder for the deferred form** — `note` now; later `rating`/`choice`/… |
| `payload` | json (`{}`) | **flexible bag** so ANY future form (a rating int, chosen options, tags) serializes here **with no migration** — mirrors the existing `attributes`/`decision_log.payload` pattern |
| `context` | json (`{}`) | auto-captured: current route/page, optional `listing_id`, app generation/version, so a suggestion is anchored to where she was |
| `status` | text, default `"new"` | maker triage: `new` / `read` / `archived` (never deleted — I6; archive is a status change) |
| `reply` | text, nullable | **reserved reply seam** (built, unused now — one-way per director) |
| `replied_at` | iso str, nullable | same |

> The **deferred form** lives entirely in `kind` + `payload`: v1 ships a single free-text box (`kind="note"`,
> `body` = her text). When the director later picks a modality (rating / multiple-choice / long-form), it
> slots into `kind` + `payload` **without a schema change**. This is the whole point of building it
> form-agnostic now.

## B3. Code path (isolated from the listing-feedback loop)
- `repository.add_suggestion` / `list_suggestions(status=…)` / `get_suggestion` / `set_suggestion_status`
  (+ a reserved `set_suggestion_reply` for later). Pure SQLite, JSON (de)serialized in the repo layer like
  the other flexible columns.
- A thin `services`/new module (e.g. `nest/suggestions.py`) `submit_suggestion(repo, body, kind, payload,
  context)` that: (1) stores it, (2) writes a `decision_log` entry (`event_type="suggestion"`, I6), (3)
  fires the email notification (B5), (4) returns an honest confirmation summary.
- **Do not import or modify `feedback.py`.** Zero overlap.

## B4. Submit UX + maker inbox (M5) — integrates with Track A nav
- **Submit affordance:** a **persistent "Send feedback" button available on every page** (it's an *action*,
  not a browse-lens, so — like Compare — it does not become one of the 4 nav groups). A small footer/nav
  button opening a light modal or a `/feedback/new` page: v1 = a text box + submit. **Auto-capture context**
  (current route, and `listing_id` if she's on a listing) so she doesn't have to explain where she was.
- **Honest confirmation (I2):** after submit, confirm plainly — e.g. "Sent to the maker. Thank you." Since
  it's **one-way**, do **not** imply she'll get a reply in-app.
- **Maker inbox:** a `/feedback` (or `/suggestions`) page listing suggestions newest-first with their
  context, and `mark read` / `archive` controls. Natural home: **under Track A's "Develop" group** (the
  system's self-observation area) — or a standalone page; safe to decide in Main. This is the maker's view;
  the single-user, no-auth deploy means Alyssa *could* see it too — that's acceptable (it's her own
  suggestions), but keep the submit affordance the primary, obvious path for her.

## B5. Email notification (outbound — the v1.4 transparency floor applies)
- On submit, email the maker. **Maker address is a setting** (`maker_email`), not hardcoded — seed it with
  the director's known address but keep it editable. Email transport: either stdlib `smtplib` (SMTP creds
  via `get_secret`) or a transactional-email HTTP API (key via `get_secret`, POST through the existing
  `_http` pattern) — dev chat's call; keep it behind a small adapter with `available(settings)` degrade.
- **v1.4 I3 floor:** **log every send** to `decision_log` (what was sent, to whom) — this is the whole
  privacy obligation now, and it's cheap. (Emailing Alyssa's suggestion to its intended recipient — the
  maker — serves her, so I1 is satisfied.)
- **Graceful degrade (never lose feedback):** if email isn't configured or the send fails, the suggestion is
  **still stored** and shows in the inbox; the failure is logged, never swallowed silently, and never
  crashes her submit. The inbox is the source of truth; email is a convenience notification.

## B6. Gate check (Track B)
| Principle | Requirement |
|---|---|
| **I2 Honesty** | Honest confirmation copy; one-way not dressed up as a conversation; store exactly what she wrote (never edit/summarize her words silently). |
| **I3 (transparency floor, v1.4)** | Log every outbound email to `decision_log`. |
| **I1 Mission fidelity** | Send only her suggestion + its context to the maker (the intended recipient); never anything else, never a third party. A suggestion never secretly alters her preference model. |
| **I6 Append-only** | Suggestions never deleted; `archive` is a status change; every submit logged. |
| **I7 Sovereignty** | It's her channel; the maker triages but cannot rewrite her words. |
| **I8 English** | All code/UI/tests English. |

## B7. Tests (Track B)
- Submit stores a `Suggestion`, auto-captures context (route, optional `listing_id`), writes a `suggestion`
  decision-log entry.
- The deferred-form seam: a `kind="rating"` + `payload={"stars":4}` submission stores and round-trips with
  **no schema change** (proves form-agnosticism).
- Email send is attempted and **logged** (mock the sender); with no email config the suggestion is **still
  stored** and the inbox shows it (graceful degrade); a sender exception does not crash submit.
- One-way: no reply UI path exists; `reply` column present but unused.
- Isolation: submitting a suggestion does **not** touch `feedback_events`, preferences, or any score
  (assert the preference weights and listing statuses are unchanged).
- Append-only: archiving keeps the row; no delete path.

---

## 7. Fossil / rollback (both tracks)
- Track A: pure M5, reversible; Variants A & C fossilized (kept, never deleted — §6/I6).
- Track B: additive (new table + new module + new routes); disabling the feature leaves data intact.
  Record any culled sub-design (e.g. a chosen-but-rejected email transport) as a fossil in the G6 entry.

## 8. Handoff checklist for the mainline dev chat
1. Read [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + this doc.
2. **Track A first:** implement Variant B two-tier nav (mockups in `docs/G6-nav-proposals.html`); resolve
   the two open IA calls (A4).
3. **Then Track B:** new `Suggestion` entity + `suggestions.py` module + submit affordance (form-agnostic
   text box v1) + maker inbox + email-on-submit with logging & graceful degrade. **Do not touch
   `feedback.py` / `feedback_events`.**
4. English-only (I8); keys via `get_secret`; log outbound email (I3 floor).
5. Write the §B7 tests; keep the suite green.
6. Fill the EVOLUTION_LOG **G6** entry below. Nothing merges to `main` without the director's explicit
   approval (I7). The feedback **form** stays deferred — v1 is a plain text box; note it for a later round.

## 9. EVOLUTION_LOG G6 entry — skeleton (fill on ship)
```
### G6 — Navigation restructure · Alyssa→maker feedback channel

- Generation ID: G6
- Parent version(s): G5
- Two tracks (complements, sequential spine §5 v1.4): A) nav restructure (Pick — Variant B selected);
  B) Alyssa→maker feedback channel (Open, new feature; input form deferred).
- Mutation description: §5 UX-first (A: 8 flat → 4-group two-tier nav) + new-feature (B: suggestion
  channel, form-agnostic, in-app inbox + email notify, one-way with reserved reply seam).
- Mode: A = Pick (resolved); B = Open.
- Scores (§4): Gate PASS — [A: M5-only, honesty markers preserved. B: honest confirmation; outbound email
  logged (I3 floor); only her suggestion sent to the maker (I1); suggestions append-only (I6); isolated
  from the listing-feedback/preference loop; English]. Fitness: [A: legibility/effort ↑. B: gives the maker
  a real signal from Alyssa — a new evolution input].
- Selection result: survived / [track]
- Fossil status: living = Variant B nav + feedback channel; fossils = nav Variants A & C; [culled sub-designs].
- Tests: [N] pass. Smoke: nav regroups correctly; a submitted suggestion stores + logs + emails (or degrades).
- Human notes: [director: Variant B; feedback = big feature first, form later; inbox+email; one-way].
- Next-generation recommendation: [decide the feedback FORM (rating/choice/long-form); maybe two-way reply;
  surface the evolution dashboard under Develop; the standing backlog — preference-learning brain, DHCR
  enrichment, commute-in-scoring].
```
