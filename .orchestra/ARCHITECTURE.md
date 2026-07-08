# ARCHITECTURE — Orchestra V1.2 (text record)

> The machine-readable twin of `briefing/orchestra-briefing.html`.
> Governance files (CHARTER, PROTOCOL, roles/) are the law; this file is a
> map of the whole model, meant to be read (grep-able) by any agent or human.
> When this file and a governance file disagree, the governance file wins.

## 1. What this is

A coordination governance layer for building software with a **team of
specialist AI agents** instead of one all-purpose chat. It carries almost no
business code of its own — you drop a real ("host") project in as fuel, run
several Claude Code chats each playing one role, and let them collaborate
**asynchronously through files**, leaving an auditable trail.

Terminal purpose (CHARTER §1): *good software with cheap coordination, with
the Human in authority over every irreversible decision.* Automation is a
means, never the goal. V1 is human-in-the-loop on purpose; every human
approval/veto/reason is captured as data for a future V2.

## 2. Three glue mechanisms

1. **Shared filesystem** — no hidden internal state. All collaboration lands
   in files under `.orchestra/`: inboxes, the state board, logs, artifacts.
2. **Asynchronous messages** — one message = one file in the recipient's
   `inbox/<role>/`. Roles need not be online; messages don't get lost.
3. **The human gate** — Manager only *proposes*; the Human approves, vetoes,
   and is the only one who merges to the main branch. V1's core safety valve.

## 3. Files (the governance + ledger layer)

| File | Role | Mutability | Reader |
|------|------|-----------|--------|
| `CHARTER.md` | Charter: purpose, 5 success dimensions, 8 hard constraints, value order | Human-only | all |
| `PROTOCOL.md` | How agents communicate: language policy, message format, rituals, lifecycle, events schema, escalation | Human-only | all |
| `roles/*.md` | One lane contract per role (+ `_TEMPLATE.md`) | Human-only | all |
| `STATE.md` | Global state board — "where are we right now" | Manager owns global sections; each role updates only its own task rows | human + agents |
| `DECISIONS.md` | Append-only decision log — "why we decided X" (also V2 training data) | append-only | human-first |
| `events.jsonl` | Append-only machine-readable event stream — metrics source | append-only | machine-first |
| `inbox/<role>/` | Async messages, one file each | recipient archives after handling | per role |
| `artifacts/` | Deliverables: `design/ diagrams/ reports/ docs/ strategy/` | producing role | all |

## 4. The eight roles (division of labor)

Six **on-field** (they produce or coordinate) + two **off-field advisors**
(they only inform; they never route or decide).

| Role | Lane (one line) | Produces | Never |
|------|-----------------|----------|-------|
| **manager** | The only coordinator. Routes, schedules, arbitrates, escalates. Zero product output — that is what makes it an unbiased referee (H1). | Dispatch Proposals; STATE global updates; DECISIONS entries; events | writes code/design/tests/diagrams; merges |
| **architect** | Owns structure & design direction. "Designs with documents, not patches." | design docs in `artifacts/design/`; interface-level review | writes product code or tests |
| **coder** | Turns approved designs into working, committed code on a feature branch. | branch commits; `artifacts/reports/T-NNN-impl-notes.md` | merges; weakens/deletes tests to pass; edits designs |
| **tester** | Independent verification — catches defects before merge, with reproducible evidence. | tests on the branch; `artifacts/reports/T-NNN-review-R.md` (PASS / FAIL+defects) | edits product code; passes on "looks right" |
| **diagnostician** | Turns symptoms into an evidence-backed root cause so coder fixes the disease, not the symptom. | `artifacts/reports/T-NNN-diagnosis.md` (≥2 hypotheses + confidence) | implements the fix |
| **archivist** | Cartographer & record-keeper. Structure & decisions → diagrams and human-readable docs (Mermaid-first). | `artifacts/diagrams/`, `artifacts/docs/` | any change to code behavior (comments count as code) |
| **navigator** | (advisory) Strategy, roadmap, system-health. Reads the full audit trail, gives direction. | roadmap / health reports in `artifacts/strategy/`; decision-requests | routing, deciding, or any product output |
| **aide** | (advisory) The Human's grounded thinking partner & chief of staff. Advises the Human; drafts the Human's inputs. | conversation with the Human; drafted task/decision/veto inputs the Human owns | deciding, routing, or recording decisions of its own |

## 5. Decision positioning (who may decide what)

- **Human** — the only authority over irreversible decisions: approve/veto
  proposals, merge to main (H3), amend governance (H2). Sole editor of
  CHARTER / PROTOCOL / roles.
- **Manager** — proposes routing and arbitration; in V1 even manager
  arbitration still needs Human approval. Coordination authority, zero
  production authority (H1).
- **Navigator** — proposes strategy via decision-requests; never routes,
  never decides (H8).
- **Aide** — advises the Human and drafts inputs; never decides, never
  coordinates roles behind the Human's back (H1/H7).
- **On-field producers** (architect/coder/tester/diagnostician/archivist) —
  authority only inside their own lane; must escalate on trigger (H5/H6).

## 6. The eight hard constraints (CHARTER §3, one-vote veto)

- **H1** Separation of powers — Manager never produces; only coordinates.
- **H2** Governance immutability — only the Human edits CHARTER/PROTOCOL/roles.
- **H3** Branch isolation — code on feature branches; merge needs Human approval.
- **H4** Artifacts are truth — decide from artifacts, not chat summaries.
- **H5** Bounded loops — >3 review rounds ⇒ freeze and escalate.
- **H6** Mandatory escalation — hitting a trigger and proceeding silently is a violation.
- **H7** No side channels — all cross-role coordination flows through inbox + events.
- **H8** Stay in scope — no self-invented roles, self-granted permissions, or self-raised automation level.

## 7. Task lifecycle

```
proposed → assigned → in-progress → review → done
                          ↓            ↓
                       blocked     escalated (→ human)
```
Task IDs `T-NNN`, assigned by Manager, never reused.

## 8. Deliberately deferred to V2

Orchestrator script, hooks notifications, headless invocation, budget hard
gates in code, and an out-of-band escalation channel. The protocol already
reserves the interfaces (events schema, escalation flow, per-item proposal
structure); V1 only proves the protocol itself runs.
