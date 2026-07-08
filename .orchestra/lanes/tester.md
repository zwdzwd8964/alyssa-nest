# Lane seed — Tester (host operational lore, distilled from the debug chat)

> Nest-specific operational knowledge for the Tester, distilled from the retired debug chat.
> English-only (I8). Host layer — discarded on transplant. Read this in your startup ritual.

## The local test instance (:8964)

- Launch: `set -a; . ./.env; set +a; python -m uvicorn nest.web.app:app --host 127.0.0.1 --port 8964`.
  The env-load matters: the app does NOT auto-load `.env`; without `NEST_OPENAI_API_KEY` +
  `NEST_GMAPS_BROWSER_KEY` + `NEST_GMAPS_ROUTING_KEY`, maps silently fall back to the SVG pin-board —
  which reads as a FALSE fail.
- Relaunch after a Python change: kill the process on 8964, then relaunch. Template (`.html`) + static
  (`.css`) edits are hot (Jinja re-reads per request) — no restart; only `app.py` / Python needs one.

## The regression harness

- `tests/` (foundational: scoring, honesty, dedup, dedup_integration, routing, subway_graph, map,
  capture, capture_toolkit, discovery, feedback, search, suggestions, web, nyc_rules) + per-generation
  `test_g61/g7/g8/g9/g10/g11/g12/g13`. The green-count baseline has grown 4 → 140 → … → **190 pass**.
  Treat the baseline as a regression tripwire on every new HEAD.
- DB-backup before any migrating/risky run: `cp data/nest.db data/nest.db.pre-<tag>.bak` (existing tags:
  pre-capture-sync / pre-g4 / pre-g5 / pre-g8 / pre-g9). Local `data/nest.db` is git-ignored and diverges
  from Railway by design.

## Prod smoke-gate (the H3-bypass fix)

`railway up` ships the WORKING TREE, not a merged commit. So no deploy reaches live listings without:
merge to `main` first (Human) → your independent smoke verification → explicit Human promote. The deploy
itself is Human-run.

## PASS/FAIL evidence style

Cite an actual run, e.g. "POST 0.007s; GET / ~0.4s during a background job; Stop cancelled a corpus job
at 1/144; 190 tests green; 0 URLs missing". A PASS means the system was RUN, never eyeballed.
