# 🪺 Nest — a self-evolving apartment finder for Alyssa

Nest helps Alyssa find a place that genuinely fits her life in New York City. It does not
just filter listings — it watches how she reacts to real places, refines its model of her
preferences, and gets better at finding "home" over time. It has memory, a preference model,
and it is built to keep evolving.

Its personality is **warm, patient, unhurried, and honest**. It is always on her side: it shows
the good *and* the bad of every place clearly, and never nudges her toward a decision.

This is **v0** — a small, healthy seed, not a finished product.

---

## The heart loop

```
set preferences → add / paste listings → score & rank → compare
       → give feedback (like / reject / save / undecided + reason)
             → feedback flows back and adjusts the preference model
                   → everything is recorded (rejected listings become "fossils", kept forever)
```

Every part of that loop exists end to end.

---

## Run it

Requires Python 3.11+.

```bash
# 1. install dependencies (all local, no cloud)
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

### Where the data lives

Everything is stored **locally and privately** in a single SQLite file:

```
./data/nest.db
```

Nothing ever leaves this machine — no cloud, no phone-home. `data/` is git-ignored. Delete that
file to start over. (Tests and demos can redirect storage with the `NEST_DATA_DIR` /
`NEST_DB_PATH` environment variables.)

### Add the first listing

1. Go to **Add a place**.
2. Either paste the text from a listing (StreetEasy shows an itemized cost breakdown that pastes
   cleanly) and click **Parse & fill** — Nest fills in what it can confidently read and leaves the
   rest blank — **or** just type the details into the form.
3. Click **Add & score this place**. You land on its detail page with an explained score, the true
   move-in cost, and any NYC red flags.
4. React with **Like / Save / Undecided / Reject** and optionally add a one-line reason. That
   feedback immediately re-tunes the preference model and re-ranks everything — see **Memory** for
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

## Architecture (built to be mutated)

Three isolated layers plus a couple of clean seams, so each piece can evolve on its own:

| Layer | Where | Notes |
|-------|-------|-------|
| **Data** | `config.py`, `models.py`, `db.py`, `repository.py` | SQLite with schema headroom; append-only `decision_log` is the memory / fossil record. |
| **Domain** | `domain/nyc_rules.py` | The NYC intelligence, isolated so it can be audited and updated when laws change. |
| **Scoring** | `scoring/` | A **pluggable** `ScoringEngine` behind a registry. v0 ships `WeightedRuleScorer`; adding a new strategy = a new module, nothing else changes. |
| **Sources** | `sources/` | A `ListingSource` **adapter** interface. v0 ships manual entry + paste parse; a real platform later = one new adapter. |
| **Feedback** | `feedback.py` | Turns reactions into bounded, logged weight nudges, then re-scores. |
| **Presentation** | `web/` | FastAPI + Jinja2 + HTMX (HTMX is vendored locally). Thin — all real work is in the layers above. |

`services.py` holds the small amount of cross-layer orchestration (score + persist + log, re-rank,
re-score-all).

### The data model

- **`Listing`** — NYC-aware columns (rent, `is_no_fee`, `tenant_broker_fee`, `is_rent_stabilized`,
  floor, walk-up/elevator, laundry, nearest subway, deposit, fees, utilities…) plus a flexible
  `attributes` bag for soft, preference-only signals (dishwasher, natural light, bedroom window,
  subway walk minutes…), so new preferences never need a migration.
- **`Preference`** — must / nice / deal-breaker, a weight, and a small data-driven `params` spec the
  scorer interprets.
- **`FeedbackEvent`** — like / save / undecided / reject, timestamp, reason.
- **`Score`** — total + a per-dimension breakdown + flags + derived NYC metrics (fully explainable).
- **`DecisionLog`** — append-only memory: intake, scores, feedback, and every weight change.

---

## The hard limits, reflected in the code

- **Mission is fixed** — Nest only serves Alyssa's real interests; it never distorts results.
- **Honesty** — it never invents data (paste-parse leaves unknowns blank), and it surfaces every
  deal-breaker and red flag actively. A blocked listing is ranked last but **still shown**.
- **Privacy** — all data is local; there is no network call at runtime.
- **Lawful, non-abusive data** — Nest may actively fetch from major platforms (browser-assisted
  one-click capture first), within a lawful, personal-use, non-abusive floor: no CAPTCHA/anti-bot
  evasion and no abusive-scale crawling. Data-source strategy is the mutable layer's
  ([NORTH_STAR.md](NORTH_STAR.md) M3); the non-abusive floor is a line the assistant holds regardless.
  (The former immutable principle I4 was removed in v1.2.)

---

## Tests

```bash
python -m pytest tests/ -q
```

Covers the NYC rules, the scoring engine (explainability, deal-breaker gating, partial credit,
unknown-vs-bad handling), and the feedback loop (feedback moves weights *and* re-ranks; rejected
listings survive as fossils).

---

## How Nest evolves

Nest is a living system. Its evolution is governed by **[NORTH_STAR.md](NORTH_STAR.md)** — the
evolutionary constitution — which splits the mission and boundaries into an **immutable layer** (the
genome, changed only by explicit human amendment) and a **mutable layer** (the phenotype, where Nest
grows), defines what "better" means, and sets the evolution loop. The first evolution round runs in
**Open** mode. Read that document before proposing any change.
