# DECISIONS — Append-only Decision Log

> Every arbitration, veto, escalation outcome, rung change, and charter amendment lands here. Newest
> entry on top. Never edit or delete past entries (append-only; I6). **Written only by the Archivist**
> (PROTOCOL §4), transcribing the Human's ratified decisions.

Entry template:

```
## D-NNN · YYYY-MM-DD · <short title>
- Context: what question/conflict arose (one or two lines, with refs)
- Decision: what was decided
- Decided by: human | human-veto | manager-arbitration (still requires human approval)
- Affects: roles / tasks touched
- Refs: artifacts, messages, events
```

---

## D-002 · 2026-07-08 · Read-only scanner sanctioned as the one early-V2 interface
- **Context:** the kit's ARCHITECTURE/GUIDE defer hooks/scheduled runs to V2, but the activation ladder
  (PROTOCOL §9) needs a forcing function or it stays dormant forever (a prior panel showed a manual
  tripwire has a ~0% fire rate for this operator).
- **Decision:** adopt exactly ONE early-V2 interface — a read-only, proposal-only, project-local scanner
  (`.orchestra/bin/coord_scan.py`, wired via a project-local `.claude/settings.json` hook + a local
  weekly scan). It writes nothing; the Human ratifies; the Archivist records. All other V2 stays deferred.
- **Decided by:** human
- **Affects:** archivist, manager, PROTOCOL §9, NEST-BINDING
- **Refs:** PROTOCOL.md §9, NEST-BINDING.md, .orchestra/bin/coord_scan.py

## D-001 · 2026-07-08 · Adopt the coordination layer as a dormant subordinate bylaw
- **Context:** installing the orchestra coordination kit into Nest. Two "north stars" collided (product
  NORTH_STAR vs the kit's charter); the role division was informal across ~10 chats.
- **Decision:** enact the coordination layer as a SUBORDINATE, dormant-by-default bylaw under NORTH_STAR
  §8 (`.orchestra/CHARTER.md`, void on conflict with I1–I8); start at Rung R1; eight specialist roles
  with disjoint verbs; a LIGHT manager @ R1 (Human = manager's-manager); board = Manager, audit log =
  Archivist; debug chat → tester + diagnostician, insight chat → navigator + aide; generic contracts +
  a separate NEST-BINDING host layer. Decided across L1–L6 via adversarial review panels + a capstone
  red-team; installed on branch `chore/install-orchestra` (product code untouched).
- **Decided by:** human
- **Affects:** all
- **Refs:** CHARTER.md, PROTOCOL.md, roles/, NEST-BINDING.md, CHAT-REGISTRY.md, memory/orchestra-migration-plan.md

## D-000 · 2026-07-08 · System bootstrapped
- **Context:** the coordination governance layer installed into this repository.
- **Decision:** adopt CHARTER.md + PROTOCOL.md as the coordination bylaw; establish the eight specialist
  roles (manager, architect, coder, tester, diagnostician, navigator, aide, archivist) under the Human.
  Operating mode is human-in-the-loop: the Manager proposes, the Human approves.
- **Decided by:** human
- **Affects:** all
- **Refs:** CHARTER.md, PROTOCOL.md, roles/
