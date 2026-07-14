# OPERATIONS — running, testing, and debugging Nest

> Hard-won operational knowledge, distilled from the debug/ops chat. This is **not** governance and it
> binds no one — it is the lore you would otherwise have to rediscover by losing an afternoon.
> Whoever is holding the Debug/Diagnose/Present niche (NORTH_STAR §8) should read it.
>
> *Provenance: salvaged 2026-07-14 from `.orchestra/lanes/{tester,diagnostician}.md` when the
> coordination bylaw was removed. The bylaw is preserved on branch `orchestra-dormant`.*

---

## 1. The local test instance (:8964)

```sh
set -a; . ./.env; set +a
python -m uvicorn nest.web.app:app --host 127.0.0.1 --port 8964
```

**The `set -a` matters.** The app does **not** auto-load `.env`. Without `NEST_OPENAI_API_KEY` +
`NEST_GMAPS_BROWSER_KEY` + `NEST_GMAPS_ROUTING_KEY`, maps silently fall back to the SVG pin-board —
**which reads as a FALSE fail.** You will spend an hour debugging a map that is working fine.

**Relaunching:** kill the process on 8964, relaunch. Template (`.html`) and static (`.css`) edits are
hot — Jinja re-reads per request, no restart. Only `app.py` / Python changes need one.

---

## 2. The architectural mental model most bugs live in

**Single uvicorn worker + SQLite.** Any synchronous LLM/vision call **on the event loop blocks the
whole site.** This caused the G10.1 multi-minute freeze; the fix was making vision a background job.

> **Rule: any long / LLM / vision endpoint MUST be a background job.**

**Reproduce first, then hypothesize.** Borrow the :8964 instance.

---

## 3. The regression harness

`tests/` holds the foundational suites (scoring, honesty, dedup, dedup_integration, routing,
subway_graph, map, capture, capture_toolkit, discovery, feedback, search, suggestions, web, nyc_rules)
plus per-generation `test_g61 / g7 / g8 / g9 / g10 / g11 / g12 / g13`.

The green-count baseline has only ever grown: **4 → 140 → … → 190 → 220+**. **Treat the current green
count as a regression tripwire on every new HEAD.** It has never gone down; if it does, something broke.

*(Known exception: `test_routing` fails environmentally — pre-existing, not a regression.)*

**Back up the DB before any migrating or risky run:**

```sh
cp data/nest.db data/nest.db.pre-<tag>.bak
```

Existing tags: `pre-capture-sync` / `pre-g4` / `pre-g5` / `pre-g8` / `pre-g9`. Local `data/nest.db` is
git-ignored and **diverges from Railway by design**.

---

## 4. 🔴 The prod-deploy footgun

> **`railway up` ships the WORKING TREE, not a merged commit.**

This means the deploy tool **structurally bypasses branch protection**. Nothing you did not intend can
be stopped by git. So a deploy to live listings should be: **land it on `main` first → smoke-verify the
running system → then deploy.** Deploying a dirty working tree is how production ends up running code
that is in no commit anywhere.

*(This is exactly how prod came to be running an unmerged G14 preview on 2026-07-13.)*

---

## 5. Evidence style — a PASS means the system was RUN

Cite an actual run, never an impression:

> *"POST 0.007s; GET / ~0.4s during a background job; Stop cancelled a corpus job at 1/144;
> 190 tests green; 0 URLs missing."*

**A PASS means the system was run. Never "it looks right."**

---

## 6. Worked exemplars — the standard for a diagnosis

- **sidebar-scroll** — `.sidebar` was `position: sticky; top: 78px` with **no height bound** → the lower
  filter controls were unreachable.
- **G10.1 freeze** — async vision routes made synchronous, un-timed OpenAI calls on the event loop → the
  single worker blocked → **the whole site froze** during a corpus run.
- **`is_no_fee` data bug** — 462 / 480 rows were `False` purely from the `INFER` default → fixed to
  `NULL` (the honest default: *absence is not proof*).
- **adversarial-review causes** — `.ppslide[hidden]` defeated by an author `display: block`; `esc()`
  missing the double-quote character; degraded / `raw_only` rows wrongly treated as cache HITs.

**A diagnosis is worth its name when it carries:** reproduce → **≥2 hypotheses, each with a stated
confidence** → the cheapest discriminating experiment → confirmed (or most-probable) root cause + a fix
**direction** + a **blast-radius estimate**.

> **The blast-radius estimate is the one people skip, and it is the one that costs money.** The
> `e11308f` vision hotfix named 3 fix points; there were **9, across 5 files**. The three it patched
> shipped as "fixed" for a week while 400 photos stayed invisible and the API was re-billed.
