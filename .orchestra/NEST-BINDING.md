# NEST-BINDING — Host bindings for the coordination layer

> Binds the GENERIC kit (CHARTER, PROTOCOL, `roles/`) to THIS host project (Nest). Everything
> Nest-specific lives here, so the kit itself stays portable. On transplant, this file +
> `CHAT-REGISTRY.md` + `.orchestra/lanes/` are discarded (see `TRANSPLANT.md`). Human-only edits (H2).

## Current activation rung

**R1 (Ledger).** Board = `STATE.md` (Manager-written); audit log = `events.jsonl` + `DECISIONS.md`
(Archivist-written). Inbox routing (R2) and the full dispatch apparatus (R3) are **dormant**. R3 is
gated on a second human principal — never on load or busy-ness.

## Role ↔ chat map (chat IDs; archive status in `CHAT-REGISTRY.md`)

| Role | Verb | This project's chat |
|------|------|---------------------|
| Human (you) | sovereign / manager's-manager | you |
| manager | ROUTE | `9af45a21` |
| architect | DESIGN + product roadmap + design-scan | `8712ab23` |
| coder | BUILD (+ scraping, deploy sub-lanes) | `5358334a` |
| tester | VERIFY | `e03c6e31` |
| diagnostician | DIAGNOSE | `b83eef1e` |
| navigator | BRIEF | `013aaab3` |
| aide | ADVISE | `7d3e7715` |
| archivist | WRITE (audit log + dashboard + EVOLUTION_LOG) | `a8e7a6c2` |

## Manager authority line (concrete escalate-vs-autonomous split)

- **Escalate to the Human** (informed consent + absolute authority): merge to `main`; any edit to
  `NORTH_STAR.md` or the genome I1–I8; culling or freezing a generation's child variant; spending money
  (any paid API run, e.g. a vision mine-run); a scope change beyond the current milestone; a **prod
  deploy** (`railway up`); crossing the R2→R3 rung line.
- **Autonomous** (Manager records on the board; the Archivist logs it): intra-generation task
  assignment, status updates, routing a report to the next role, nudging a stalled task, archiving a
  handled message.

## Generation ↔ task mapping

A product **generation** (NORTH_STAR §5) = ONE parent task `T-NNN`. The tournament's child variants are
**coder-internal branch fan-out** — NOT separate tasks and NOT counted against H5's 3-round review
limit. Only the surviving winner enters the tester → Human-merge lane. Flow:

`architect writes evolution/G*.md → Human approves → coder runs the tournament on a branch → tester
verifies the winner → Human merges (H3) → Archivist appends G-NNN to EVOLUTION_LOG + refreshes the dashboard`.

Cross-link: `STATE.md` task `T-NNN` note ↔ `EVOLUTION_LOG.md` `G-NNN`.

## Independent critic hat (MECE fix)

Adversarial product-critique is kept INDEPENDENT of the author:

- **Runtime / behavioral flaws** → tester (exploratory sweep, files a symptom) + diagnostician (post-symptom).
- **Structural / design / roadmap-drift** → an INDEPENDENT design-scan, run as a fresh pass **not tied to
  the architect session that authored the design** (a rotating reviewer, or a dedicated red-team
  workflow), so no one grades their own homework.
- **Docs-vs-code drift** → archivist.

## Prod-deploy gate

`railway up` ships the WORKING TREE, not a merged commit. So a prod deploy MUST be: (1) merged to `main`
first (Human, H3); (2) smoke-verified by the tester; (3) explicitly promoted by the Human, who runs the
deploy. No working-tree deploy reaches live listings without this.

## Host operational lore (lane seeds)

The five NEW chats (manager, tester, diagnostician, navigator, aide) read their inherited host lore from
`.orchestra/lanes/<role>.md` (distilled from the retired chats' memory; English-only, I8). The three
re-briefed chats (coder = `5358334a`, architect = `8712ab23`, archivist = `a8e7a6c2`) keep their own
chat memory and take host specifics from THIS file — they have no lane seed.

## The scanner (forcing function)

A read-only project-local scanner proposes rung changes + ledger entries; the Human ratifies; the
Archivist records. It lives at `.orchestra/bin/coord_scan.py`, wired via a **project-local**
`.claude/settings.json` `SessionStart` hook + a local weekly schedule. It reads only THIS project's
`git log`, this project's `~/.claude/projects/<id>/` transcripts, and `.orchestra/events.jsonl`; it
**never writes** any governance/ledger file (it caches only its own gitignored baseline) and never
leaves the machine. **v1 uses structural signals only** — ledger-staleness (HEAD advanced but
`events.jsonl` stale) and chat-count growth vs a cached baseline; phrase-level scanning and a
since-marker are deliberately deferred.
