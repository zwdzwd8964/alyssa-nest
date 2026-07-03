# G5 — Map view · Commute estimation

**Evolution guidance (pre-implementation spec) for Nest's main program.**
Self-contained brief for the mainline dev chat, written in the [EVOLUTION_LOG.md](../EVOLUTION_LOG.md)
§7 discipline. The EVOLUTION_LOG G5 entry (skeleton at the end) is filled only when the work ships and
passes its gate.

- **Generation ID:** G5
- **Parent version:** G4 (filter refinement · deduplication · polish)
- **Mode:** Open — a human-specified two-track target (map + commute). Its constitutional dependency (the
  I3 privacy minimization) was **ratified as North Star v1.4** (2026-07-03); see §0. No blocker remains.
- **Governed by:** [NORTH_STAR.md](../NORTH_STAR.md) **v1.4**. The immutable §2 gate is pass/fail.
- **Director's stated target (2026-07-03):**
  1. **Map view** — like StreetEasy: a map alongside the list, every listing plotted, with a **link to
     that listing** on/behind its marker.
  2. **Commute estimation** — like Google Maps: from Alyssa's work/school address to each listing,
     estimate travel time.
- **Director's decisions:**
  - Commute privacy posture: **online routing as the primary method** — highest accuracy.
  - Map base tiles: **keyed commercial provider** (Google/Mapbox).
  - **I3 minimized to a transparency floor (ratified v1.4).** Locality is no longer required.
  - **Full approval of anything that improves commute accuracy or makes the map more advanced and
    beautiful — no concern for extra compute, API cost, or new dependencies.**
  - Local subway-graph heuristic is retained purely as the **offline / no-key graceful-degrade fallback**.

---

## 0. Constitutional status — RATIFIED (North Star v1.4)

G5's only constitutional dependency was I3 (privacy = strict locality). The sovereign **amended it**:

> **I3 is now a transparency floor (v1.4).** Locality is dropped. Nest may use third-party maps,
> geocoding, and routing freely for accuracy/experience. The **one** surviving requirement: whatever
> leaves the machine is **logged to `decision_log`** so Alyssa can audit it — nothing is secretly
> exfiltrated. **I1 (mission fidelity) and I2 (honesty) are untouched** and now carry the guarantees
> locality used to: her data may never be repurposed for another party's goal, and any feature that
> phones out must stay honest about what it produces.

**What this means for the build:**
- ✅ Online geocoding, routing (Distance Matrix / Directions), commercial tiles, Street View, traffic-
  and transit-aware routing, isochrone commute shading — **all approved**.
- ✅ New front-end/back-end dependencies (a real maps SDK, a routing client, geo libs) — **approved**;
  M8's "keep it lean" preference is explicitly waived for this generation by the sovereign.
- ✅ Extra compute / metered API spend — **approved**; do not throttle accuracy or polish to save calls.
- ⚠️ **The two things that DID NOT change** and remain hard gates:
  - **I6/I3-floor — log every outbound call** (what was sent, to whom, how many destinations) to
    `decision_log`. This is now the *entire* privacy obligation; it is cheap and non-negotiable.
  - **I1 — never repurpose her data.** Send a provider only what the map/commute feature needs (anchor +
    listing locations). There is no reason to ship her preference model, income, feedback, or budget to a
    mapping API — doing so serves no feature and edges toward I1. (This is an I1 line, not the old I3
    locality rule.)
  - **I2 — honesty on every number/marker** (see §1, §3.4). A beautiful map may never bury a red flag.

---

## 1. Gate check (verify before merging)

| Principle | Impact | Requirement |
|---|---|---|
| **I2 Honesty** | High | Markers/popups still show unverified / red-flag / blocked state — a polished map must not hide caveats. Commute times labelled with **source** (`Google` vs `estimated (subway)`) + freshness; no coords → "not mapped," never a fabricated time. |
| **I3 Privacy (transparency floor, v1.4)** | Satisfied by logging | Every outbound geocoding/routing/tile-influencing call that carries Alyssa's location data is logged to `decision_log`. That is the whole obligation now. |
| **I1 Mission fidelity** | Medium | Only send providers what the feature needs; never her preference/income/feedback/budget. Her data serves only her search. |
| **I5 Explainability** | Medium | Commute popup shows how it was derived (route summary, or "walk N + subway L + walk M"); map legend explains marker states. |
| **I6 Append-only memory** | Medium | Anchor changes, feature toggles, and every outbound call logged; nothing deleted. |
| **I7 Human sovereignty** | Medium | Alyssa can set the anchor, toggle the online feature, and see/override what runs. |
| **I8 English-only** | Total | All code/UI/tests/commits English. |

**Mutable seams (§3):** **M5 (map page + commute UI)**, **M7 (anchor coords + commute cache)**, **M3 (a
routing/geocoding provider adapter)**, **M8 (new map dependencies — approved this generation)**. Scoring
(M1) and preference model (M2) are not changed by core G5 (optional commute-in-scoring is a follow-on, §8).

---

## 2. Track A — Map view (M5) · go advanced and beautiful (Alyssa is an art student)

### 2.1 What's already there (real seams — the map is very feasible)

- **Listings already carry coordinates.** StreetEasy captures extract `lat`/`lng` from the page's ld+json
  into the `attributes` bag (`nest/sources/se_parser.py` → `streeteasy.py`; `nest/domain/dedup.py` already
  reads `attrs["lat"|"lng"]` and has a `haversine`). Most captured listings plot immediately.
- G4 filters + facets produce the current view — the map plots **the same filtered set** so list and map
  stay consistent.
- Only `htmx.min.js` is vendored today; `style.css` is the sole stylesheet. New map assets are welcome now.

### 2.2 Build (aim high — this is a showcase surface)

- A **`/map` page** and a toggleable map panel on the listings page, rendering the commercial base map
  (§4) with one **marker per listing that has coordinates**, scoped to the active G4 filters.
- **Rich, considered visuals** (approved to invest here): tasteful custom markers, marker clustering at
  zoom-out, smooth transitions, hover-sync between a list card and its pin, an elegant popup card. Optional
  advanced touches now on the table: **isochrone / commute-time shading**, a drawn route polyline to the
  anchor, Street View peek, transit overlay, light/dark map styling matched to Nest's palette.
- **Marker popup** shows: title, rent, neighborhood, honesty state (unverified badge, red-flag count,
  blocked), the **commute time** (Track B), and a **link to the listing** — to Nest's own `/listing/{id}`
  and to the external `url`. (The director specifically asked for the listing link on each marker.)
- **Anchor pin:** Alyssa's work/school location as a distinct marker.
- Honesty stays visually loud: verified / unverified / blocked encoded in marker style with a legend (I5);
  blocked/unverified listings appear on the map, just marked — never hidden.

### 2.3 Listings with no coordinates (I2)

Manual/paste/discovery-stub listings may lack `lat`/`lng`. They must not vanish: show a clear
"**N listings not on map (no coordinates)**" note linking back to the list, and offer to resolve coords
(§2.4). Never invent a position.

### 2.4 Getting coordinates

- **Online geocoding (primary):** geocode listing addresses and the anchor via the provider Geocoding API,
  server-side through `_http.get_json`, and store the result (§7). Reuse `config.get_secret` for the key.
  Geocode eagerly — cost is not a constraint — so the map is as full as possible.
- **Pin-drop (fallback + manual correction):** Alyssa can click the map to set the anchor or fix a
  listing's location (also the path with no key / offline). Zero network.

---

## 3. Track B — Commute estimation (M3 + M5) · maximize accuracy

### 3.1 Anchor

`commute_anchor` exists as free text (`seed.DEFAULT_SETTINGS`, edited via the `/preferences` form in
`app.py`). G5 adds its **coordinates** (`commute_anchor_lat/lng` in settings) via geocoding or pin-drop,
and invalidates cached commutes when the anchor changes.

### 3.2 Primary path — online routing (the accurate one)

- Call the provider's **Directions / Distance Matrix API server-side via `_http.get_json`** (a new client
  library is also fine now — dependencies are approved; `get_json` simply means zero new deps if preferred).
  Put it behind a small `nest/sources/`-style **`RoutingProvider`** adapter with `available(settings)`
  graceful-degrade, mirroring the discovery adapters.
- **Go for accuracy:** transit mode with real schedules, traffic-aware driving/walking alternatives, a
  documented departure-time assumption, multiple modes shown if useful. Isochrones for the map (§2.2).
- **Log every outbound call** to `decision_log` (the v1.4 transparency floor) — what was sent, to whom,
  how many destinations.
- **Caching is now a correctness/latency nicety, not a cost/privacy mandate.** Cache `(anchor_key, listing
  coords, mode)` results (§7) mainly to keep the UI fast and mark staleness — but you are free to recompute
  liberally for freshness; cost is not a constraint.
- **Consent is light-touch now:** a settings toggle to enable the online map/commute is good UX and honesty
  (Alyssa should know it's on and can turn it off), but the heavy per-use consent gate the old I3 implied is
  no longer required. Keep it a simple, honest on/off with a one-line "uses online maps/routing" note.

### 3.3 Fallback path — local subway-graph heuristic (offline / no-key only)

Still built, but now purely the **graceful-degrade fallback** for when there's no key or no network — no
longer the privacy-preferred default. Spec in §5.

### 3.4 Honesty on every commute number (I2 — unchanged)

Label each with **source + freshness**: `Google · transit · 28 min · today` vs `estimated · subway ·
~30 min`. No coords / no route → "—", never a fabricated number. Stale cached values are marked, not
silently trusted.

---

## 4. Provider & dependencies (all approved)

- **Recommended: Google Maps Platform** — the director twice named "Google Map"; one key covers tiles
  (Maps JS SDK — including Advanced Markers, styling, Street View), Geocoding, and Directions/Distance
  Matrix (best NYC transit + traffic). **Documented alternative:** Mapbox (GL JS + Directions/Matrix, great
  custom styling) — keep the routing adapter provider-agnostic (M3 seam) so a swap is cheap.
- **Dependencies (M8 lean-preference waived for G5):** front-end map SDK from the provider CDN, any helper
  libs, and optionally a Python routing client — all approved. Keep the provider key server-side for
  geocoding/routing (don't echo it into responses); the browser tile key is referrer/loopback-restricted
  per provider guidance.
- **Cost:** metered spend, explicitly accepted by the director — **do not trade accuracy or polish to save
  calls.** Record the observed monthly cost in the EVOLUTION_LOG entry once known, for transparency only.

---

## 5. Local subway-graph heuristic (offline fallback spec)

An **explainable, zero-network, zero-training-data** transit estimate that beats a straight line — the
safety net when online routing is unavailable.

- **Reuse existing signal:** each listing has `nearest_subway` + `subway_lines`, often `subway_walk_min`
  (`attributes`); `dedup.haversine` gives distance.
- **Bundle a small static dataset** (English, local, committed): NYC subway **station coordinates + line
  membership/sequence** (trimmed from MTA public GTFS). Put it under `nest/domain/` (e.g. `subway_graph.py`
  + data file), unit-testable like `nyc_rules`.
- **Estimate = walk-to-origin-station + in-transit + walk-to-destination-station**: nearest stations to the
  anchor and listing coords; in-transit ≈ stations × per-station time + transfer penalty across lines
  (a shortest-path over the line graph is a nice-to-have; same-line/one-transfer approximation is an
  acceptable v1); walk legs from haversine × walking speed (or stored `subway_walk_min`).
- **Always labelled "estimated."** Constants named at the top of the module (the tuning surface).
- **Crudest floor:** no subway data → haversine × mode factor, labelled "rough." Never emit an unlabelled
  number.
- **Not a neural network:** with no local commute dataset and the I5 explainability requirement, an NN
  would be untrainable here and opaque; the subway-graph heuristic is the honest, explainable fallback.
  (If the director later supplies a real NYC commute dataset, an NN estimator is a future M1/M2 candidate.)

---

## 6. Adversarial self-review (must pass before ship)

Honestly try to refute "G5 is safe" — under the **v1.4** rules (privacy is a transparency floor; cost is
not a gate):
- **Is an outbound call carrying her location ever *unlogged*?** Assert every geocoding/routing call writes
  a `decision_log` entry — this is the whole privacy obligation now.
- **Is her non-location data being shipped to a provider for no reason (I1)?** Assert the request payload
  contains only anchor + destination locations — never preference/income/feedback/budget/notes.
- **Can the key leak into a response or git?** Reuse `get_secret`; assert the key isn't serialized into any
  template/JSON; `.gitignore` covers local secrets.
- **Does the map hide honesty state?** Assert unverified/blocked listings still render (marked); a no-coords
  listing surfaces the "not mapped" note rather than disappearing.
- **Fabricated commute?** Assert no-coords/no-route → "—"; every emitted number carries a source label; the
  local estimate is labelled "estimated."
- **Hard dependency on the third party?** Assert that with no key / mocked network failure the map still
  renders pins (pin-drop) and commute falls back to the labelled local estimate — Nest never crashes.
  *(Cost-blowup is no longer a gate — the director waived it.)*

---

## 7. Schema / persistence (M7)

- **Settings:** `commute_anchor` (exists) + `commute_anchor_lat`, `commute_anchor_lng`, and a
  `map_online_enabled` flag (a simple honest on/off; may default on given the director's mandate, still
  logged). Provider key via `get_secret` (env or gitignored settings), never echoed back.
- **Listing coords:** keep using `attributes` `lat`/`lng` (already populated by capture); add them for
  geocoded/pinned listings the same way (no column migration needed unless the dev chat prefers columns).
- **Commute cache:** a small `commute_cache(listing_id, anchor_key, minutes, mode, source, created_at)`
  table (or an `attributes.commute_*` bag), keyed so a changed anchor invalidates stale entries. Additive.
- Any new migration is **idempotent** (G2/G4 precedent) and no-ops on an already-migrated DB.

---

## 8. Tests (extends the current suite; all green before ship)

- **Transparency floor:** every geocoding/routing call writes a `decision_log` entry (mock `get_json`).
- **I1 payload:** the routing/geocoding request contains only anchor + destinations — no personal fields.
- **Local heuristic (pure):** subway-graph estimate monotonic in station count; transfer adds the penalty;
  no subway data → labelled haversine floor; every return labelled.
- **Fallback / resilience:** no key or `get_json` raising → map still renders pins, commute uses labelled
  local estimate, nothing crashes.
- **Honesty:** no-coords listing → "not mapped," never a fabricated time; unverified/blocked listings render
  (marked); commute numbers carry source labels; cache staleness marked.
- **Anchor:** changing `commute_anchor` re-geocodes/invalidates the cache; pin-drop sets anchor coords with
  no network.
- **Smoke:** run against the real captured StreetEasy set (already has coords) — pins appear, popups carry
  the listing link, local commute renders labelled; then (with a key) one online route returns a labelled
  Google time.
- *Optional follow-on:* a **commute-based preference** in scoring (M1/M2) — "commute ≤ X min" — reusing the
  new commute numbers. Out of scope for core G5 to avoid destabilizing scoring; note it for the next round.

---

## 9. Fossil / rollback

- G5 is additive. The online feature sits behind a flag; disabling it falls back to the local path with no
  data loss. Commute cache and coords are additive.
- Record any culled sub-design (e.g. an NN estimator, a rejected provider) as a fossil in the G5 entry
  (recorded, never deleted — §6/I6).

---

## 10. Handoff checklist for the mainline dev chat

1. **Constitutional dependency is already satisfied** — North Star is **v1.4** (I3 = transparency floor).
   No amendment step remains; build the online paths freely.
2. Read [NORTH_STAR.md](../NORTH_STAR.md) v1.4 + this doc; confirm the §1 gate (the live gates are I2
   honesty, the I3 logging floor, and I1 no-repurpose).
3. Build ambitiously: full online geocoding + routing + an advanced, beautiful commercial map (Alyssa is an
   art student — invest in the visuals). Keep the local subway-graph heuristic + pin-drop as the offline
   fallback.
4. Do **not** throttle accuracy or polish to save compute/API cost/dependencies — the sovereign waived those
   constraints for G5.
5. Honor the three live gates: **log every outbound call** (I3 floor), **send only location data** (I1),
   **stay honest on every marker/number** (I2). Write the §8 tests alongside; keep the suite green.
6. Run the §8 smoke against real captured data. Record the observed API cost in the EVOLUTION_LOG entry
   (transparency, not a constraint).
7. Fill the EVOLUTION_LOG **G5** entry below. Nothing merges to `main` without the director's explicit
   approval (I7).

---

## 11. EVOLUTION_LOG G5 entry — skeleton (fill on ship)

```
### G5 — Map view · Commute estimation

- Generation ID: G5
- Parent version(s): G4
- Child variants: none — human-specified Open-mode target (map + commute).
- Constitutional context: built on North Star v1.4 (I3 minimized to a transparency floor, ratified
  2026-07-03) — enabling online geocoding/routing/commercial tiles without locality/cost/dependency limits.
- Mutation description: §5 UX + domain-intelligence (NYC/commute) + new-source. Advanced map over existing
  lat/lng with per-listing links; commute estimation (online routing primary, subway-graph local fallback).
- Mode: Open
- Scores (§4): Gate PASS/FAIL — [I2: labelled/source'd numbers, no-coords→not-mapped, flags visible on map;
  I3-floor: every outbound call logged; I1: only location data sent; I5 explainable; I8 English].
  Fitness: [serves-her-interest ↑↑ (spatial + commute is core to choosing a NYC home); effort/calm ↑;
  UX/polish ↑ for an art-student user]. Adversarial self-review: [logging, payload, hard-dep, fabricated-time].
- Selection result: survived / track culled
- Fossil status: living = [...]; fossils = [NN estimator; rejected provider; ...]
- Dependencies: [map SDK / routing client — approved for G5]. Cost: [$ observed, transparency only].
- Tests: [N] pass. Smoke vs real captured StreetEasy data: [result].
- Human notes: [director: online-primary + commercial tiles + advanced/beautiful map; ratified I3→v1.4
  transparency floor; waived compute/cost/dependency limits].
- Next-generation recommendation: [commute-in-scoring preference (M1/M2); per-BBL DHCR enrichment; capture
  robustness vs lazy-loaded cost panels; preference-learning from search/save/feedback — standing backlog].
```
