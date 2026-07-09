# ARCHITECTURE — Orchestra (text map)

> A grep-able map of the whole coordination model, for any agent or human. The LAW is `CHARTER.md`,
> `PROTOCOL.md`, and `roles/`; this file only describes them. When this file and a governance file
> disagree, the governance file wins. The current activation rung and all host-specific bindings live
> in `NEST-BINDING.md`.

## 1. What this is

A coordination governance layer for building software with a **team of specialist AI agents** instead
of one all-purpose chat. It carries almost no business code of its own — you drop a real ("host")
project in as fuel, run several Claude Code chats each playing one role, and let them collaborate
**through files**, leaving an auditable trail.

Terminal purpose (CHARTER §1): *good software with cheap coordination, with the Human in authority over
every irreversible decision.* Automation is a means, never the goal. It is **subordinate** to the host's
product constitution: this layer is void wherever it conflicts with an immutable product principle
(I1–I8). It is **dormant-by-default** and human-in-the-loop.

## 2. Three glue mechanisms

1. **Shared filesystem** — no hidden internal state. Collaboration lands in files under `.orchestra/`:
   the state board, logs, artifacts (and inboxes from Rung R2).
2. **The single-writer ledger** — the board (`STATE.md`) has ONE writer (the **Manager**); the audit log
   (`events.jsonl` + `DECISIONS.md`) has ONE writer (the **Archivist**). Working chats *report*; they do
   not *record*. A read-only scanner proposes ledger/rung changes; the Human ratifies.
3. **The human gate** — the Manager only *proposes*; the Human approves, vetoes, and is the only one who
   merges to main. The core safety valve.

## 3. Files (the governance + ledger layer)

| File | Role | Writer / Mutability | Reader |
|------|------|---------------------|--------|
| `CHARTER.md` | Coordination bylaw: purpose, 5 dimensions, H1–H8, value order (subordinate to NORTH_STAR) | Human-only | all |
| `PROTOCOL.md` | How agents communicate: language, messages, rituals, lifecycle, events schema, ladder | Human-only | all |
| `roles/*.md` | One lane contract per role (+ `_TEMPLATE.md`) | Human-only | all |
| `NEST-BINDING.md` · `CHAT-REGISTRY.md` | Host bindings: role↔chat map, current rung, generation↔task | Human-only | all |
| `STATE.md` | Live task board — "where are we right now" | **Manager only** (roles report, never self-edit) | all |
| `DECISIONS.md` | Append-only decision log — "why we decided X" | **Archivist only**, append-only | all |
| `events.jsonl` | Append-only machine event stream — metrics + audit | **Archivist only**, append-only | machine-first |
| `bin/coord_scan.py` | Read-only scanner (forcing function): proposes rung/ledger changes | Human-only | — |
| `lanes/*.md` | Per-role inherited host operational lore (host layer) | Archivist-seeded | that role |
| `inbox/<role>/` | Async messages, one file each (from Rung R2) | recipient archives | per role |
| `artifacts/` | Deliverables: `design/ diagrams/ reports/ docs/ strategy/` | producing role | all |

## 4. The eight roles (disjoint verbs)

Verbs are kept disjoint so no two roles collide: **WRITE** the record / **ROUTE** work / **BRIEF** the
Human / **DESIGN** / **BUILD** / **VERIFY** / **DIAGNOSE** / **ADVISE**.

| Role | Verb · lane | Produces | Never |
|------|-------------|----------|-------|
| **manager** | ROUTE — the only coordinator; light at R1. Routes, schedules, arbitrates, surfaces decisions. | the `STATE.md` board; decision surfacings to the Human; task IDs | writes code/design/tests; writes events/DECISIONS; merges |
| **architect** | DESIGN — structure, direction, product roadmap, per-gen design-scan. | design docs in `artifacts/design/`; `evolution/G*.md`; interface review | writes product code/tests; grades its own roadmap |
| **coder** | BUILD — approved designs → committed code on a feature branch (+ scraping, deploy sub-lanes). | branch commits; `artifacts/reports/T-NNN-impl-notes.md` | merges; weakens tests; edits designs/governance; deploys prod |
| **tester** | VERIFY — independent verification with reproducible evidence; prod smoke-gate. | tests under `tests/`; PASS / FAIL+defects reports | edits product code; passes on "looks right"; asserts a root cause |
| **diagnostician** | DIAGNOSE — post-symptom root cause so the coder fixes the disease. | `artifacts/reports/T-NNN-diagnosis.md` (≥2 hypotheses + confidence) | implements the fix; proactive symptom-less hunting |
| **archivist** | WRITE — sole writer of the audit log + the dashboard + the evolution lineage. | `events.jsonl` + `DECISIONS.md` (append); `docs/dashboard.html`; `EVOLUTION_LOG.md` entries; distilled `lanes/` | writes the STATE board; changes code behavior; routes/decides |
| **navigator** | BRIEF (advisory) — read-only situational awareness for the Human + who-to-go-to. | on-demand human-facing status briefs (chat-only, source-cited) | writing any record; routing; product/roadmap/design advice |
| **aide** | ADVISE (advisory) — the Human's partner on the agent-SYSTEM workflow; drafts governance for the Human. | conversation; governance drafts the Human owns and commits | deciding; routing; product-design advice; committing governance |

## 5. Decision positioning (who may decide what)

- **Human** — the only authority over irreversible decisions: approve/veto, merge to main (H3), amend
  governance (H2). Sole editor of CHARTER / PROTOCOL / roles. The "manager's-manager".
- **Manager** — proposes routing/arbitration; even arbitration needs Human approval. Coordination
  authority, zero production authority (H1).
- **Navigator / Aide** — advisory only; never route, never decide. Navigator briefs status; Aide advises
  on the system's workflow and drafts governance the Human commits.
- **On-field producers** (architect/coder/tester/diagnostician/archivist) — authority only inside their
  own lane; must escalate on trigger (H5/H6).

## 6. The eight hard constraints (CHARTER §3, one-vote veto)

- **H1** Separation of powers — Manager never produces; only coordinates.
- **H2** Governance immutability — only the Human edits CHARTER/PROTOCOL/roles.
- **H3** Branch isolation — code on feature branches; merge needs Human approval.
- **H4** Artifacts are truth — decide from artifacts, not chat summaries.
- **H5** Bounded loops — >3 review rounds ⇒ freeze and escalate.
- **H6** Mandatory escalation — hitting a trigger and proceeding silently is a violation.
- **H7** No side channels — all cross-role coordination is captured in the ledger.
- **H8** Stay in scope — no self-invented roles, self-granted permissions, or self-raised automation level.

## 7. Task lifecycle

```
proposed → assigned → in-progress → review → done
                          ↓            ↓
                       blocked     escalated (→ human)
```
Task IDs `T-NNN`, assigned by the Manager, never reused. A product *generation* = one parent task; its
child variants are coder-internal branch fan-out (NEST-BINDING).

## 8. Activation ladder + what is still deferred

Coordination climbs an **R0→R3 ladder** on ratified evidence (PROTOCOL §9; current rung in NEST-BINDING).
**R1 (ledger) is live**; R2 (inbox handoffs) and R3 (the Manager's full dispatch ceremony + task
lifecycle) are dormant — R3 gated on a second human principal, never on load. The one sanctioned
always-on component is the read-only scanner. Still deferred: an orchestrator script, headless
invocation, budget hard-gates in code, and an out-of-band escalation channel.
