# TRANSPLANT — Lifting this coordination kit into another project

> The kit is designed to be portable. Everything Nest-specific is isolated; this checklist removes it.
> The GENERIC kit = `CHARTER.md`, `PROTOCOL.md`, `roles/`, `ARCHITECTURE.md`, `roles/_TEMPLATE.md`
> (zero host proper nouns). Host-specific = `NEST-BINDING.md`, `CHAT-REGISTRY.md`, `lanes/`, the ledger
> seeds, the root `CLAUDE.md`, the `.claude/settings.json` scanner wiring, and the `NORTH_STAR §8` sentence.

To reuse the coordination layer on another project:

1. **Copy** the generic parts of `.orchestra/` into the new repo root.
2. **Discard the host layer** — delete `NEST-BINDING.md`, `CHAT-REGISTRY.md`, `.orchestra/lanes/`,
   `README-MIGRATION.md`; re-seed a fresh empty `STATE.md` / `DECISIONS.md` / `events.jsonl` (clean start).
3. **Revert the CHARTER header** — its subordination clause points at THIS host's `NORTH_STAR.md §8`.
   Re-nest it under the new host's constitution, or restore standalone-supreme if the new host has none.
4. **Re-point the root `CLAUDE.md`** — its product half is Nest-specific; rewrite it for the new host.
5. **Remove the scanner wiring that lives OUTSIDE `.orchestra/`** — delete the `SessionStart` hook +
   weekly-scan entry from the new repo's `.claude/settings.json`, and drop any host path assumptions in
   `.orchestra/bin/coord_scan.py`. The scanner *script* is portable (in `.orchestra/bin/`); only its
   wiring and its signal patterns are host-side.
6. **Drop the `NORTH_STAR §8` enactment sentence** from the old host — it stays in Nest; it is not part
   of the kit.
7. **Re-author the role↔chat map** for the new project's chats.

Rule of thumb: a proper noun (a chat ID, `8964`, `railway`, `tournament`, `nest.db`, `gpt-5`) appearing
in `roles/` or `PROTOCOL.md` is a portability bug — it belongs in `NEST-BINDING.md`.
