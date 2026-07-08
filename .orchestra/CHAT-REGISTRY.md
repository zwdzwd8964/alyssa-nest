# CHAT-REGISTRY — Which chat plays which role (this project)

> Human-maintained map of this project's Claude Code conversations to the nine roles. Conversations live
> in `~/.claude/projects/<this project>/` and are **never deleted** (they are history); "archived" here
> means "no longer opened / superseded". Host-specific — discarded on transplant. English-only (I8).

## Active — one live chat per role

| Role | Chat ID (prefix) | Notes |
|------|------------------|-------|
| coder | `5358334a` | main-evolution; runs the tournament; **loses the merge pen** (merge = Human) |
| architect | `8712ab23` | direction/spec + product roadmap + design-scan |
| archivist | `a8e7a6c2` | record/dashboard; now **sole audit-log writer**. Owed: refresh dashboard (stale at G6 → G13) |
| coder · scraping sub-lane | `2ec8eb3b` | data_test capture toolkit |
| coder · deploy sub-lane | `37c57337` | Railway ops (subject to the prod-deploy gate) |

## New chats to open — boot from `roles/` + `.orchestra/lanes/` (see `BOOT-SPELLS.md`)

| Role | Booted from | Inherits (lane seed) |
|------|-------------|----------------------|
| manager | fresh | — |
| tester | split of debug `d3ffcbaa` | `.orchestra/lanes/tester.md` |
| diagnostician | split of debug `d3ffcbaa` | `.orchestra/lanes/diagnostician.md` |
| navigator | split of insight `e8d8bcd9` | `.orchestra/lanes/navigator.md` |
| aide | split of insight `e8d8bcd9` + planning `0baa4c20` | `.orchestra/lanes/aide.md` |

## Archived — superseded / one-off done / fork-duplicates (no longer opened)

- Old main-evolution forks: `07cc04b9`, `25073ea2`, `9e0018fe`, `9e3eeb96`
- Old direction forks: `d90576db`, `e2ac6db6`
- Data chats (folded into the architect data sub-lane): `18e64620` (canonical), `9a0b26a1` (fork — unique content merged first)
- Data-source discussion: `80e9b0eb`, `8e44971c`
- Old brainstorm / prompt-gen: `fe3a32d5`, `cb6f4bb1`
- Split sources (retired **after** their lane seeds are authored): `d3ffcbaa` (debug), `e8d8bcd9` (insight)
- One-offs done: `b382a14c` (maps key), `c43da308` (agent-viz)
- This planning chat: `0baa4c20` (reorg-design complete; its dialogue function migrates to the new aide chat)
