# 🪺 Nest — a self-evolving apartment finder for Alyssa

Nest helps Alyssa find a place that genuinely fits her life in New York City. It does not
just filter listings — it watches how she reacts to real places, refines its model of her
preferences, and gets better at finding "home" over time. It has memory, a preference model,
and it is built to keep evolving.

Its personality is **warm, patient, unhurried, and honest**. It is always on her side: it shows
the good *and* the bad of every place clearly, and never nudges her toward a decision.

Nest hatched as a small v0 seed and has since grown through **thirteen generations (G0 → G13)** —
capture and discovery sources, a map with commute estimates, deduplication, a unit-centric data
foundation, a photo-reading vision engine, a cost monitor, and an honest Top Picks surface. Every
generation is recorded in [EVOLUTION_LOG.md](EVOLUTION_LOG.md). It is still growing, not finished.

---

## The heart loop

```
set preferences → add / paste / capture listings → score & rank → compare
       → give feedback (like / reject / save / undecided + reason)
             → feedback flows back and adjusts the preference model
                   → everything is recorded (rejected listings become "fossils", kept forever)
```

Every part of that loop exists end to end. Everything described below grew around it.

---

## Run it

Requires Python 3.11+.

```bash
# 1. install dependencies
pip install -r requirements.txt

# 2. (optional) seed a fresh database with the default preferences + 3 sample listings
python -m nest.seed

# 3. start Nest
python run.py
```

Then open **http://127.0.0.1:8000**.

`python run.py` is equivalent to `uvicorn nest.web.app:app --host 127.0.0.1 --port 8000`.

On first start Nest seeds Alyssa's default preferences and NYC placeholder settings automatically.
If you skipped step 2, the Listings page offers a one-click **"Load 3 sample listings"** button so
you can see the loop immediately.

### Optional API keys — everything degrades gracefully

Nest runs with **no keys at all**; each key simply switches one capability on. A missing key makes
that provider report itself unavailable and the feature no-op or fall back — it never crashes and
never fabricates a result. See [`.env.example`](.env.example) for the full list.

| Key | Turns on | Without it |
|-----|----------|------------|
| `NEST_GMAPS_BROWSER_KEY` | The Google map on `/map` | A no-key SVG pin-board |
| `NEST_GMAPS_ROUTING_KEY` | Online geocoding + commute routing | The labelled offline subway-graph estimate |
| `NEST_OPENAI_API_KEY` | LLM grounded-feature extraction + the vision engine | Scoring stays on `weighted_rule_v0`; vision is off |
| `NEST_RENTCAST_API_KEY` | RentCast discovery search | That provider is hidden |
| `NEST_BRAVE_API_KEY` | Brave web-lead discovery search | That provider is hidden |

Keys are read from the environment first, then from the local (git-ignored) settings table, so they
can also be entered in the app. They are never committed and never echoed into a log.

### Where the data lives

Alyssa's data is stored in a single SQLite file:

```
./data/nest.db
```

`data/` is git-ignored. Delete that file to start over. (Tests and demos can redirect storage with
the `NEST_DATA_DIR` / `NEST_DB_PATH` environment variables.)

Nest **does** call third-party services at runtime — maps, geocoding, routing, discovery, and the
LLM/vision providers above. That is deliberate: North Star **v1.4** minimized the original
"strict locality" privacy principle to a **transparency floor**. What survives is stronger than a
promise: every outbound call is written to the append-only `decision_log` **at send time, before the
request is issued**, through a single choke-point per provider — so a call that leaves and then fails
is still recorded. Alyssa can audit all of it on **/memory**. The request payloads are built by
whitelist functions that accept only what the feature needs (coordinates, an address, listing text,
image bytes), so her income, budget, weights, notes, and scores are structurally unshippable.

### Getting listings in

There are five ways, in rough order of how much they know:

1. **Manual entry** (`/intake`) — type the details into the form.
2. **Paste parse** (`/intake`) — paste the text off a listing page and click **Parse & fill**. Nest
   fills in what it can confidently read and leaves the rest blank. The original text is kept.
3. **Browser-assisted capture** (`/capture`) — a bookmarklet, or the Chrome extension in
   [`extension/`](extension/), runs on a page Alyssa already has open in her own browser and posts the
   rendered page to Nest. StreetEasy pages are parsed properly — search cards, and detail pages via
   their Next.js RSC flight chunks plus `ld+json` — so pricing, price history, and the photo gallery
   come back as real structured data. Nest never fetches these sites itself.
4. **Discovery search** (`/search`) — RentCast (structured listings) and Brave (web leads). These are
   *half sources*: they give rent / beds / address but none of NYC's decisive fee fields, so every
   stub leaves those **unset** and carries a "find & capture" link instead of a fabricated "no fee".
5. **Sync** (`/develop/sync`) — pull captures made on another device from the deployed hub.

Once a listing is in, open its detail page for an explained score, the true move-in cost, and any NYC
red flags — then react with **Like / Save / Undecided / Reject** and optionally a one-line reason.
That feedback immediately re-tunes the preference model and re-ranks everything; **/memory** shows
exactly what changed.

---

## What makes it smart about NYC (`nest/domain/nyc_rules.py`)

These are heuristics, surfaced as flags — **not legal advice**. When something is legally
significant, Nest tells Alyssa to verify with an official source (e.g. NYC DCWP).

- **Broker fees / FARE Act (in effect since 2025-06-11).** A tenant-paid broker fee is now the
  exception. If a listing charges *her* a broker fee for a unit she didn't hire a broker for, Nest
  flags it prominently as a possible violation. It also watches for **disguised fees** (a broker fee
  relabeled "administrative" / "processing").
- **True upfront cost.** First month + deposit + legitimate fees — shown prominently, with any
  contested broker fee broken out separately.
- **Total cost over the lease**, so a higher-rent "no-fee" place doesn't look cheaper than it is.
- **Security deposit cap** — more than one month's rent is flagged red.
- **Application-fee cap** (~$20) — larger fees are flagged.
- **Income qualification** — warns early when rent likely exceeds the ~40x income rule (or ~80x for
  a guarantor), so she doesn't fall for places she can't get.
- **Rent-stabilized** units are weighted as a long-term plus.

---

## What grew around the loop

**Top Picks** (`/top-picks`, `recommend.py`) — an honest recommendation surface. A hard gate first:
never recommend a blocked, rejected, unmet-must, over-budget, or nothing-known listing. Then
*confidence* — how many of her preferences we actually have data for — is a **hard stratum** the
ranking boost can never cross, so a thin 1-of-9 is never lifted above a confident 6-of-9. Within a
stratum it ranks by the honest fit, applies a **bounded, transparent** behavior boost (liked/saved +
light freshness, capped at 5 points and shown with its arithmetic), and spreads near-ties across
neighborhood / price / beds so the top of the list is browsable rather than twelve near-clones. Every
pick carries grounded "why" reasons, its downsides, and a coverage caveat.

**Honest fit scores.** The displayed fit is weak-Bayesian-shrunk toward a neutral prior, so a listing
we know one thing about cannot read as a perfect match. Thin-and-satisfied lands near 80 ("promising,
but barely known"), thin-and-failed near 30, nothing-known at the muted ~60 prior, and a fully
documented listing that satisfies everything reaches ~96. **A literal 100 is structurally
unreachable.** Confidence is shown as a three-tier cue (muted / thin / confident) beside the number —
the score itself is identical across tiers; only the cue changes.

**Map & commute** (`/map`) — listings on a Google map with price-pill markers and a commute estimate
from a work/school anchor. With a routing key it uses real transit routing; without one it falls back
to `domain/subway_graph.py`, a pure offline NYC transit heuristic (walk → transit → walk, with a
transfer penalty). Every estimate is **labelled** with how it was derived and never returned as a
bare number.

**Deduplication** (`/duplicates`) — the same apartment posted twice should become one card, but hiding
a genuinely *different* apartment behind another would break honesty. So detection is loose and the
**action is confidence-gated**: only high confidence may fold, a missing unit number can never reach
high confidence, and any conflicting known field blocks an auto-fold. Everything else is shown as a
flag for Alyssa to resolve.

**Vision engine** (`nest/vision/`, Vision Lab at `/develop/vision`) — reads the captured photo
archive. Every feature it emits carries `basis` (observed vs inferred), a confidence, and the visual
cue it saw; anything it did not see is simply absent. It is measured against a hand-labeled subset
*and* an adversarial fabrication check (an independent skeptical pass re-reads each photo and rules
whether each claimed feature is really visible). A cost-controlled pre-filter drops only provably
redundant photos and logs every skip. **Vision data is deliberately not wired into scoring yet** — a
test asserts it never reaches the scorer.

**Cost monitor** (`/develop/costs`) — an append-only `api_usage` ledger written at response time. Every
figure is labelled an **estimate** (recorded usage × a published price table, never the provider's
bill), and because raw tokens are stored, history can be re-priced from the current table without
rewriting the past.

**Suggestion channel** (`/suggestions/new` → `/develop/inbox`) — Alyssa's messages to the *maker* about
the app itself. Deliberately isolated from listing feedback: it never touches the preference model or
scoring. Her words are stored first, then a best-effort email is attempted; the confirmation she sees
claims only the always-true storage fact.

**Evaluation harnesses** (`/develop/eval`, `/develop/coverage`) — a new scoring engine only becomes the
default if it *measurably* ranks her likes above her rejects on her own recorded reactions. Until then
it stays a registered non-default.

The UI is organized in two nav tiers. The four groups are **Places** (list, map, Top Picks, compare) ·
**Add** (capture, intake, search, import) · **Develop** (duplicates, fossils, memory, inbox, sync, eval,
coverage, vision, costs) · **Preferences**. Two of those Develop pages are Alyssa's, not the maker's:
**/memory**, the append-only log of everything Nest has done and everything that left the machine, and
**/fossils**, her rejected listings with a one-click "reconsider".

---

## Architecture (built to be mutated)

Isolated layers behind clean seams, so each piece can evolve on its own:

| Layer | Where | Notes |
|-------|-------|-------|
| **Data** | `config.py`, `models.py`, `db.py`, `repository.py` | SQLite with schema headroom; append-only `decision_log` is the memory / fossil record. |
| **Identity & lineage** | `normalize.py`, `data_foundation.py` | The unit-centric hybrid: buildings / units / snapshots / media / price history. One source of truth for address canonicalization and content hashing, so no two callers drift. |
| **Domain** | `domain/nyc_rules.py`, `domain/dedup.py`, `domain/subway_graph.py` | The NYC intelligence — pure, no DB or web imports, unit-testable in isolation. |
| **Scoring** | `scoring/` | A **pluggable** `ScoringEngine` behind a registry. Ships `weighted_rule_v0` (default) and `lean_minimal_v1`; `evaluation.py` is the "did it actually help" harness. |
| **Enrichment** | `enrichment/`, `sources/llm.py` | Grounded feature extraction. Every LLM-surfaced feature must carry a `source_quote` that really appears in the listing text, or it is dropped. |
| **Vision** | `vision/` | Provider choke-point, a shared grounded output contract, competing engines, per-image caching, cost pre-filter, and honesty measurement. |
| **Sources** | `sources/` | `ListingSource` (one listing: manual, paste, capture) and `DiscoverySource` (many stubs: RentCast, Brave) adapters. A new platform is one new adapter. |
| **Recommendation** | `recommend.py` | A thin ranking layer over the stored fit. It never recomputes a score. |
| **Feedback** | `feedback.py` | Turns reactions into bounded, logged weight nudges, then re-scores. |
| **Presentation** | `web/` | FastAPI + Jinja2 + HTMX (HTMX is vendored locally). Thin — all real work is in the layers above. |

`services.py` holds the cross-layer orchestration (score + persist + log, re-rank, re-score-all,
grouped ranking); `costs.py` and `suggestions.py` are self-contained side channels.

### The data model

- **`Listing`** — NYC-aware columns (rent, `is_no_fee`, `tenant_broker_fee`, `is_rent_stabilized`,
  floor, walk-up/elevator, laundry, nearest subway, deposit, fees, utilities…) plus a flexible
  `attributes` bag for soft, preference-only signals (dishwasher, natural light, bedroom window,
  subway walk minutes…), so new preferences never need a migration. The fee / deposit / stabilization
  fields are **tri-state**: `None` means *unknown*, never *false*.
- **`Preference`** — must / nice / deal-breaker, a weight, and a small data-driven `params` spec the
  scorer interprets.
- **`FeedbackEvent`** — like / save / undecided / reject, timestamp, reason.
- **`Score`** — total + a per-dimension breakdown + flags + derived NYC metrics (fully explainable).
- **`DecisionLog`** — append-only memory: intake, scores, feedback, every weight change, and every
  outbound third-party call.
- **`Suggestion`** — her message to the maker about the app; never touches scoring.
- **Buildings / units / snapshots / media / property history / transit proximity** — the G9 data
  foundation, so a listing is an observation *of a unit* rather than a standalone row. Raw capture
  payloads are archived with a stable content hash.

---

## The hard limits, reflected in the code

- **Mission is fixed** — Nest only serves Alyssa's real interests; it never distorts results.
- **Honesty** — it never invents data (unknown stays unknown, and a fee is never inferred from the
  mere absence of a "no fee" badge), and it surfaces every deal-breaker and red flag actively. A
  blocked listing is ranked last but **still shown**.
- **Explainability** — the LLM never emits a ranking number. It surfaces grounded features with cited
  quotes; a transparent function decides the total. There is deliberately no scoring method on the LLM
  adapter.
- **Privacy — a transparency floor** — third-party services may be used freely where they improve
  accuracy or experience, but nothing leaves silently: every outbound call is logged before it is sent
  and is auditable on `/memory`. (North Star v1.4 minimized the original strict-locality principle;
  see its changelog.)
- **Append-only memory** — there is no delete path. Rejecting is a status change, and a rejected
  listing survives as a fossil.
- **Lawful, non-abusive data** — Nest may actively fetch from major platforms (browser-assisted
  one-click capture first), within a lawful, personal-use, non-abusive floor: no CAPTCHA/anti-bot
  evasion and no abusive-scale crawling. Data-source strategy is the mutable layer's
  ([NORTH_STAR.md](NORTH_STAR.md) M3); the non-abusive floor is a line the assistant holds regardless.
  (The former immutable principle I4 was removed in v1.2.)

---

## Deployment

Nest runs the same locally and on Railway ([`railway.toml`](railway.toml)): nixpacks build, uvicorn
with exactly **one worker** (single SQLite writer, and it leaves room for the in-process vision job
runner). The database must live on a mounted Volume — set `NEST_DATA_DIR` to the mount path, since the
container filesystem is wiped on every redeploy. The deployed instance doubles as the capture hub, so
a capture made on a phone can be pulled into a local instance from `/develop/sync`.

---

## Tests

```bash
python -m pytest tests/ -q
```

**190 tests** across 23 files. Four skip cleanly when no captured detail pages are on disk; the rest
run offline with no API keys. They cover the NYC rules, the scoring engines (explainability,
deal-breaker gating, partial credit, unknown-vs-bad handling, the shrinkage properties and the
unreachable 100), the feedback loop (feedback moves weights *and* re-ranks; rejected listings survive
as fossils), deduplication, the subway graph, capture and parsing, the map and routing, discovery
search, the suggestion channel, the data foundation, vision (including that it never reaches the
scorer), the cost ledger, Top Picks, and that every page renders.

---

## How Nest evolves

Nest is a living system. Its evolution is governed by **[NORTH_STAR.md](NORTH_STAR.md)** — the
evolutionary constitution — which splits the mission and boundaries into an **immutable layer** (the
genome, principles I1–I8, changed only by explicit human amendment) and a **mutable layer** (the
phenotype, M1–M8, where Nest grows), defines what "better" means (§4), and sets the evolution loop
(§5–§9). Read that document before proposing any change.

Companion documents:

- **[EVOLUTION_LOG.md](EVOLUTION_LOG.md)** — the lineage. One standardized entry per generation
  (G0 → G13): mutation direction, child variants, scores, what survived, what became a fossil, and the
  recommendation for the next round. Losing designs are recorded with their reasons, never erased.
- **[evolution/](evolution/)** — the per-generation design briefs.
- **[DATA_COLLECTION_NORTH_STAR.md](DATA_COLLECTION_NORTH_STAR.md)** and
  **[DATA_SOURCES.md](DATA_SOURCES.md)** — the data sub-charter and the source research.
- **[.orchestra/](.orchestra/)** — a *subordinate* coordination bylaw (enacted under North Star §8,
  void wherever it conflicts with I1–I8) describing how a team of specialist chats divides the work.
  It is dormant-by-default and currently at Rung R1: a live task board plus an append-only event log.
- **[CLAUDE.md](CLAUDE.md)** — the entry pointer that tells an agent which law to read first.
