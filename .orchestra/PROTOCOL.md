# PROTOCOL — Coordination Protocol (human-in-the-loop)

Governance document (Human-only edits, see CHARTER H2).
Defines *how* agents communicate. Roles define *who does what*. The **current activation rung** (see §9)
determines how much of this protocol is live; it is recorded in `NEST-BINDING.md`.

---

## 0. Language Policy

- The Human may converse with any role in any language (Chinese preferred).
- **ALL persistent output is English, no exceptions**: files under
  `.orchestra/`, artifacts, code, comments, commit messages, branch names,
  `events.jsonl` (including its `note` field).
- Chat-only output — contract confirmations, decisions rendered in
  chat, questions to the Human — MAY be in the Human's language.
- When the Human states a task in Chinese, the receiving role normalizes it
  into a structured English task description before persisting it
  (registration is the disambiguation step).
- If a role notices non-English content in any persistent file, it reports
  the drift to the manager instead of silently translating.

## 1. Directory Layout

```
.orchestra/
├── CHARTER.md         # Coordination bylaw (subordinate to NORTH_STAR, read-only for agents)
├── PROTOCOL.md        # This file (read-only for agents)
├── STATE.md           # Live task board — written only by the Manager
├── DECISIONS.md       # Append-only decision log — written only by the Archivist
├── events.jsonl       # Append-only machine-readable event log — written only by the Archivist
├── NEST-BINDING.md    # Host-specific bindings: role↔chat map, current rung, generation↔task, scanner
├── CHAT-REGISTRY.md   # Which of this project's chats plays which role (active / archived)
├── roles/             # Role contracts (read-only for agents)
├── inbox/<role>/      # One dir per role + human/ (used from R2)
└── artifacts/         # Deliverables: design/ diagrams/ reports/ docs/ strategy/
```

## 2. Messages (R2+)

**One message = one file** in the recipient's inbox directory. (Inbox routing activates at Rung R2 — see
§9. At R1 hand-offs are surfaced to the Manager in chat.)

**Filename:** `NNN-YYYYMMDD-HHMM-from-<role>.md`
(NNN = zero-padded sequence within that inbox, e.g. `007-20260703-1430-from-coder.md`)

**Format:**

```markdown
---
from: coder
to: manager
type: report          # task | report | question | decision-request | notification
task: T-012           # task ID from STATE.md, or "none"
refs:                 # artifact pointers (may be empty for questions)
  - artifacts/reports/T-012-impl-notes.md
  - branch: feature/T-012-provider-seam
---
Implementation of T-012 complete. 14 tests added, all green.
Ready for tester review. Details in refs.
```

**Rules:**

- **R1 — Pointer principle.** The body is a short pointer (≤ ~10 lines).
  Substance lives in artifacts. Never paste large diffs, logs, or designs
  into a message — write them to `artifacts/` and reference them.
- **R2 — Processed messages** are moved by the recipient into
  `inbox/<role>/archive/` (create on first use) after handling.
- **R3 — Every hand-off is captured** in `events.jsonl` — by the Archivist (§4), not self-logged.

## 3. Rituals

**Startup ritual (every role, every session start):**

1. Read your role contract in `roles/<you>.md`.
2. Read `CHARTER.md` sections 3–4 (hard constraints, value order) and this file's §9 (current rung).
3. Read `STATE.md` (the live board) and `NEST-BINDING.md` (your chat↔role binding).
4. From R2: read your inbox; list unprocessed messages before acting.

**Shutdown ritual (end of every work session):**

1. Write deliverables to `artifacts/` (or commit code on your branch).
2. Report to the Manager — at R1 in chat, from R2 via `inbox/manager/`. The Manager reflects your
   status on the board (`STATE.md`).
3. Do **not** self-write `STATE.md`, `events.jsonl`, or `DECISIONS.md`. **Roles report; they do not
   record** (see §4). The Manager owns the board; the Archivist owns the audit log.

## 4. Ledger Ownership (one writer per file)

- **`STATE.md` (the live task board)** — written **only by the Manager**: task membership, assignments,
  status, priorities, the Blocked table, Standing Notes. Roles report their status to the Manager (in
  chat / inbox); the Manager reflects it. No role self-edits the board.
- **`events.jsonl` + `DECISIONS.md` (the audit log)** — written **only by the Archivist**, fed by the
  read-only scanner (§9) and by the Human's ratified decisions. Working chats never self-report an event.
- Rationale: two single-writer files (board = Manager, audit = Archivist) keep the record trustworthy
  for a solo operator without every chat racing to write it. When they disagree, the Manager's board is
  authoritative for "where we are now"; the Archivist's log is authoritative for "what happened".

## 5. Task Lifecycle

```
proposed → assigned → in-progress → review → done
                          ↓            ↓
                       blocked     escalated (→ human)
```

Task IDs: `T-NNN`, assigned by Manager, never reused. (A product *generation* maps to ONE parent task;
its child variants are coder-internal branch fan-out, not counted against H5 — see `NEST-BINDING.md`.)

## 6. Human-in-the-loop Operation

*(At R1 the Manager runs **light** — see §9. The full dispatch flow below applies once the ladder
reaches R2/R3.)*

1. Roles work in their own chats; hand-offs reach the Manager (in chat at R1; via `inbox/manager/` at R2+).
2. The Manager runs its cycle and surfaces decisions to the Human — at R1 conversationally; at R3 as a
   formal **Dispatch Proposal** (format in `roles/manager.md`), pre-writing outgoing files that take
   effect only after Human approval.
3. **Human approves / edits / vetoes** each item.
   - Approved: the Human tells the target role's chat *"Check your inbox"* (R2+) or briefs it directly.
   - Vetoed: the Human states the reason; the **Archivist** records it in `DECISIONS.md` with
     `decided-by: human-veto` (veto reasons are process data worth keeping).
4. Merges to main: Human only (CHARTER H3 / NORTH_STAR I7).

## 7. events.jsonl Schema

One JSON object per line. The metrics + audit source — log faithfully.

```json
{"ts":"2026-07-03T14:30:00Z","actor":"coder","event":"report_sent","task":"T-012","refs":["artifacts/reports/T-012-impl-notes.md"],"note":""}
```

- `actor`: manager|architect|coder|tester|diagnostician|archivist|navigator|aide|human
- `event`: task_created | assigned | started | report_sent | msg_routed |
  review_pass | review_fail | blocked | escalated | human_veto |
  human_approved | rung_change | dashboard_refreshed | done
- The event vocabulary is **extensible**: when a real coordination action has no matching verb, the
  Archivist may add one (append it here and note the addition in `DECISIONS.md`). The list is a living
  registry, not a closed enum.
- `note`: free text, keep short.
- **Written by the Archivist only** (single writer), transcribing scanner-surfaced reality and the
  Human's ratified decisions. The `actor` field names who *did* the thing, not who wrote the line.

## 8. Escalation

A role escalates by sending `type: decision-request` to `inbox/manager/` (or, at R1, raising it in
chat); the Manager forwards to `inbox/human/` with its recommendation attached. Emergencies (charter
violation observed, destructive-action risk) go directly to `inbox/human/`, copying the manager.

## 9. Activation Ladder (R0–R3) — how much of this protocol is live

The coordination layer is **dormant-by-default** and climbs a ladder only on ratified evidence. The
current rung is recorded in `NEST-BINDING.md`.

- **R0 — Dormant.** Nothing runs; a pain-tally keeps the tripwires alive.
- **R1 — Ledger (current).** A live task board (`STATE.md`, Manager-written) + an append-only event log
  (`events.jsonl`, Archivist-written). NO inbox routing, NO dispatch ceremony, NO full task lifecycle
  gates. The Manager runs **light**: keeps the board, surfaces decisions to the Human in chat.
- **R2 — Inbox handoffs.** Adds `inbox/<role>/` async handoffs (§2); still Manager-light.
- **R3 — Full apparatus.** The Manager's Dispatch-Proposal ceremony (§6), the full task lifecycle (§5),
  per-role inbox routing. **Gated structurally on a second human principal — never on load or busy-ness.**

**The forcing function.** A **read-only scanner** (a project-local `SessionStart` hook + a local weekly
scan) greps git log / chat transcripts / `events.jsonl` for coordination-pain signatures and
**proposes** a rung change or a ledger entry. It writes nothing on its own. The **Human ratifies**; the
**Archivist** records the ratified rung change (`event: rung_change`) in `events.jsonl` + `DECISIONS.md`.
No agent may self-raise the rung (H8).
