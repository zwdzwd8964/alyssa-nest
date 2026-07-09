# CHAT-REGISTRY — Which chat plays which role (this project)

> Human-maintained map of this project's Claude Code conversations to the nine roles. Conversations live
> in `~/.claude/projects/<this project>/` and are **never deleted** (they are history); "archived" here
> means "no longer opened / superseded". Host-specific — discarded on transplant. English-only (I8).

## Active — one live chat per role (all eight roles stood up)

| Role | Chat ID (prefix) | Notes |
|------|------------------|-------|
| manager | `9af45a21` | light @ R1; writes the STATE board, surfaces decisions |
| architect | `8712ab23` | direction/spec + product roadmap + design-scan |
| coder | `5358334a` | main-evolution; runs the tournament; **loses the merge pen** (merge = Human) |
| tester | `e03c6e31` | :8964 instance + suites; PASS/FAIL; prod smoke-gate; commits under `tests/` only |
| diagnostician | `b83eef1e` | post-symptom root cause; ≥2 hypotheses; never fixes |
| navigator | `013aaab3` | read-only status briefs + who-to-go-to |
| aide | `7d3e7715` | agent-system workflow partner; drafts governance for the Human |
| archivist | `a8e7a6c2` | **sole audit-log writer** + dashboard + EVOLUTION_LOG; refreshed dashboard G6→G13 (T-002) |
| coder · scraping sub-lane | `2ec8eb3b` | data_test capture toolkit |
| coder · deploy sub-lane | `37c57337` | Railway ops (subject to the prod-deploy gate) |

## Archived — superseded / one-off done / fork-duplicates (no longer opened)

- Old main-evolution forks: `07cc04b9`, `25073ea2`, `9e0018fe`, `9e3eeb96`
- Old direction forks: `d90576db`, `e2ac6db6`
- Data chats (folded into the architect data sub-lane): `18e64620` (canonical), `9a0b26a1` (fork — unique content merged first)
- Data-source discussion: `80e9b0eb`, `8e44971c`
- Old brainstorm / prompt-gen: `fe3a32d5`, `cb6f4bb1`
- Split sources (retired after their lane seeds were authored): `d3ffcbaa` (debug → tester + diagnostician), `e8d8bcd9` (insight → navigator + aide)
- One-offs done: `b382a14c` (maps key), `c43da308` (agent-viz)
- Reorg-design chat: `0baa4c20` (planned + installed the coordination layer; its dialogue function now lives in the aide chat)
