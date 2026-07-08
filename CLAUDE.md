# CLAUDE.md — Repository Entry Pointer

This is **Nest**, a self-evolving NYC apartment finder. Two layers of law govern this repo. Read the
one relevant to your task before acting; when they meet, product law wins.

## 1. Product law (supreme) — the genome
`NORTH_STAR.md` is the constitution: immutable principles **I1–I8** (honesty; human sovereignty;
explainability; append-only memory; **English-only artifacts**; …), the mutable phenotype, and the
evolution machinery (fitness §4, generations/tournament §5, fossils §6, lineage §7). Read it before
proposing any product change. Companions: `DATA_COLLECTION_NORTH_STAR.md`, and `EVOLUTION_LOG.md`
(the product's generation lineage).

## 2. Coordination law (subordinate, dormant-by-default) — how the chats collaborate
`.orchestra/CHARTER.md` is a **subordinate coordination bylaw** enacted under NORTH_STAR §8. It is
**void wherever it conflicts with any immutable principle I1–I8**. It governs how a team of specialist
chats (roles) divide work, hand off, and leave an audit trail. It is currently at **Rung R1 (ledger)**
— a live task board (`.orchestra/STATE.md`) + an append-only event log (`.orchestra/events.jsonl`);
the heavier apparatus (a routing manager's full dispatch ceremony, per-role inbox handoffs) stays
dormant. `.orchestra/NEST-BINDING.md` maps the roles to this project's actual chats.

## 3. If the Human has told you your role
Startup ritual, in order:
1. Read `.orchestra/roles/<your-role>.md` — your lane contract (mission, forbidden, escalation).
2. Read `.orchestra/CHARTER.md` §3–4 (hard constraints H1–H8, value order) and `.orchestra/PROTOCOL.md`
   (esp. §0 Language Policy and §9 Activation ladder).
3. Read `.orchestra/STATE.md` (the live task board) and `.orchestra/NEST-BINDING.md` (this project's
   role↔chat map + how a generation maps to a task).
4. Confirm your contract to the Human before acting.

## 4. Language
Converse with the Human in their language (Chinese preferred). **ALL persistent output — files, code,
comments, commit messages, branch names, everything under `.orchestra/`, and `events.jsonl` (incl. its
`note` field) — is English, no exceptions (I8 / PROTOCOL §0).**

## 5. Governance is Human-only
`NORTH_STAR.md`, `.orchestra/CHARTER.md`, `.orchestra/PROTOCOL.md`, and everything under
`.orchestra/roles/` are amended only by the Human (H2 / I7). An agent that sees a flaw files a
decision-request to `.orchestra/inbox/human/`; it never edits governance itself. Merges to `main`
are Human-only (H3).
