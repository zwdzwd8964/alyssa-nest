"""Deduplication (G4 Track A) — pure, honesty-first.

The director asked for LOOSE detection ("better to over-flag than miss one") AND collapse-into-one-card.
Applied naïvely that would HIDE a genuinely different apartment behind another —
a breach of honesty (I2). The resolution, encoded here: **detection is loose, the
ACTION is confidence-gated.** This module only NOTICES (buckets) and JUDGES
(confidence); the caller decides what to do, and only HIGH confidence may fold.

Guarantees this module enforces:
- A missing unit number is UNKNOWN, never a matching blank. Two listings whose
  unit is unknown can NEVER reach HIGH confidence — so the mandatory adversarial
  case (two different units, same building, identical rent, no unit number) lands
  as a FLAG, never a silent fold.
- Any conflicting KNOWN field (rent far apart, no-fee vs fee, a differing deposit /
  broker / application fee, stabilized true vs false) blocks auto-fold.
- ``union_view`` lifts the first KNOWN value per field across a cluster and never
  overwrites a known value with another member's unknown, and records conflicts
  when members disagree on a known value (shown, never resolved).

G16 (unit identity, approved by the Human 2026-10-01) adds an evidence ladder that runs
when the caller passes per-listing identity ``facts`` (unit, StreetEasy listing ID, seen
times, locality). Without facts every rule above holds exactly as in G4:
- A shared StreetEasy listing ID is ONE advertisement: the only fold no person confirms.
- The same known unit number is ONE apartment (identity): it folds and the newest
  listing leads, unless two ads live at the same time disagree; then a person decides.
- With a unit number missing, nothing folds by itself. A different physical fact means
  a different apartment; otherwise the seen times pick the question a person is asked:
  twin units, a cross-post, or a relist.

No DB or web imports — unit-testable in isolation like ``nyc_rules``.
"""
from __future__ import annotations

import re
from math import asin, cos, radians, sin, sqrt
from typing import Optional

# --- Tuning surface (the loose-vs-collapse thresholds; the ONLY knobs) --------
RENT_TIGHT_PCT = 0.035     # rents within ±3.5% corroborate a HIGH match
RENT_MEDIUM_PCT = 0.10     # beyond ±10% a KNOWN rent gap is a fold-blocking conflict
GEO_SAME_M = 30.0          # metres: coordinates this close are the same building
# G16 evidence ladder (no-unit pairs never fold by themselves; these only pick the question).
RELIST_RENT_PCT = 0.15     # a relisted apartment may move its rent this much
SIZE_DIFF_PCT = 0.05       # square feet further apart than this = a different apartment
LIVE_GAP_S = 3600          # two listings seen within an hour of each other were live together
POSTED_TOGETHER_IDS = 20   # StreetEasy listing IDs this close were posted together
# G16: fields the market changes — in a fold the newest value leads, older ones are history.
_MARKET_FIELDS = ("rent", "is_no_fee", "tenant_broker_fee", "security_deposit", "application_fee")

_DIRECTIONALS = {
    "w": "west", "e": "east", "n": "north", "s": "south",
    "nw": "northwest", "ne": "northeast", "sw": "southwest", "se": "southeast",
}
_STREET_TYPES = {
    "st": "street", "ave": "avenue", "av": "avenue", "blvd": "boulevard", "rd": "road",
    "dr": "drive", "pl": "place", "ln": "lane", "ct": "court", "ter": "terrace",
    "terr": "terrace", "pkwy": "parkway", "hwy": "highway", "sq": "square",
}
# Money columns whose KNOWN disagreement blocks a fold (graft 7 adds broker/app fee).
_MONEY_FIELDS = ("security_deposit", "tenant_broker_fee", "application_fee")
# Fields unioned onto a folded primary card (first-known-wins; conflicts recorded).
_UNION_FIELDS = ("rent", "is_no_fee", "tenant_broker_fee", "security_deposit",
                 "application_fee", "is_rent_stabilized", "laundry", "sqft",
                 "walkup_or_elevator", "nearest_subway", "utilities_included", "floor")


# --- normalization ------------------------------------------------------------
def normalized_building(address) -> str:
    """A building key from a street address: drop the unit tail, canonicalize
    directionals + street types, collapse whitespace.

    CRITICAL: a leading house-number hyphen is PRESERVED — ``19-24``, ``34-35``,
    ``75-25`` are Queens house numbers, NEVER unit separators. We never collapse a
    hyphenated house number to its first token (the exact over-fold bug that sank a
    competing design)."""
    a = (address or "").strip().lower()
    if not a:
        return ""
    a = a.split("#", 1)[0]                                   # cut "#unit" tail
    a = re.split(r"\b(?:apt|apartment|unit|ste|suite|fl|floor|rm|room)\b", a)[0]
    a = a.replace(",", " ").replace(".", " ")
    out = []
    for tok in a.split():
        tok = _DIRECTIONALS.get(tok, tok)
        tok = _STREET_TYPES.get(tok, tok)
        out.append(tok)
    return " ".join(out).strip()


def unit_token(listing) -> Optional[str]:
    """The unit / apartment label, or None (UNKNOWN). None is never a matching
    blank — two None units are NOT 'the same unit'."""
    attrs = getattr(listing, "attributes", None) or {}
    if attrs.get("unit"):
        return str(attrs["unit"]).strip().lower() or None
    addr = (getattr(listing, "address", "") or "").lower()
    m = re.search(r"#\s*([a-z0-9\-]+)", addr)
    if m:
        return m.group(1).strip().lower() or None
    m = re.search(r"\b(?:apt|apartment|unit|ste|suite)\b\.?\s*#?\s*([a-z0-9\-]+)", addr)
    if m:
        return m.group(1).strip().lower() or None
    return None


def beds_bucket(bedrooms) -> int:
    """Integer bed bucket; studio (0) is its own bucket. (bedrooms is a plain REAL,
    default 0.0 — an unknown-beds row buckets as studio but stays safe under the
    unit gate, which is what actually authorizes a fold.)"""
    try:
        return int(round(float(bedrooms or 0)))
    except (TypeError, ValueError):
        return 0


def dup_signature(listing):
    """The LOOSE candidate bucket. Returns ``(key, is_fallback)``: listings sharing
    ``key`` are compared. An empty address falls back to a (neighborhood, beds) key
    that is capped at LOW confidence (address is the backbone of a real match)."""
    building = normalized_building(getattr(listing, "address", ""))
    beds = beds_bucket(getattr(listing, "bedrooms", 0))
    if building:
        return ("bld", building, beds), False
    hood = (getattr(listing, "neighborhood", "") or "").strip().lower()
    return ("hood", hood, beds), True


# --- geo (co-gate; reads lat/lng from the attributes bag captures fill) -------
def _geo(listing):
    attrs = getattr(listing, "attributes", None) or {}
    lat, lng = attrs.get("lat"), attrs.get("lng")
    if lat is None or lng is None:
        return None
    try:
        return float(lat), float(lng)
    except (TypeError, ValueError):
        return None


def _haversine_m(p1, p2) -> float:
    (lat1, lon1), (lat2, lon2) = p1, p2
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    x = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * 6371000.0 * asin(sqrt(x))


def _geo_ok(a, b) -> bool:
    """True UNLESS both have coordinates and they are far apart. Missing geo on
    either side falls back to True (relying on building+unit+rent) — but when geo
    IS present it catches the borough-agnostic edge (same street number, different
    borough → coordinates far apart → not the same building)."""
    ga, gb = _geo(a), _geo(b)
    if ga is None or gb is None:
        return True
    return _haversine_m(ga, gb) <= GEO_SAME_M


# --- confidence ---------------------------------------------------------------
def _rent_known(r) -> bool:
    return isinstance(r, (int, float)) and not isinstance(r, bool) and r > 0


def _known_field_conflicts(a, b) -> list:
    """KNOWN-value disagreements that block a fold (§0 invariant 2). Unknown (None)
    never conflicts."""
    out = []
    ra, rb = getattr(a, "rent", 0), getattr(b, "rent", 0)
    if _rent_known(ra) and _rent_known(rb) and abs(ra - rb) / min(ra, rb) > RENT_MEDIUM_PCT:
        out.append(f"rent ${ra:,.0f} vs ${rb:,.0f}")
    for field, label in (("is_no_fee", "no-fee"), ("is_rent_stabilized", "rent-stabilized")):
        va, vb = getattr(a, field, None), getattr(b, field, None)
        if va is not None and vb is not None and va != vb:
            out.append(f"{label} {va} vs {vb}")
    for field in _MONEY_FIELDS:
        va, vb = getattr(a, field, None), getattr(b, field, None)
        if va is not None and vb is not None and va != vb:
            out.append(f"{field} ${va:,.0f} vs ${vb:,.0f}")
    return out


def _ts(value) -> Optional[float]:
    """An ISO timestamp or date as epoch seconds (UTC when no zone), else None."""
    from datetime import datetime, timezone

    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp()


def _window(listing, facts):
    """When a listing was live, as far as Nest knows: from StreetEasy's on-market date
    (detail pages) or its first sighting, to its last sighting."""
    attrs = getattr(listing, "attributes", None) or {}
    starts = [t for t in (_ts(attrs.get("on_market_at")), _ts(facts.get("first_seen"))) if t]
    end = _ts(facts.get("last_seen")) or _ts(facts.get("first_seen"))
    if not starts or end is None:
        return None
    return min(starts), max(end, min(starts))


def live_together(a, b, fa, fb) -> Optional[bool]:
    """Were the two listings live at the same time? True when their StreetEasy listing IDs
    were posted together (within POSTED_TOGETHER_IDS) or their live windows meet (within
    LIVE_GAP_S); False when the windows are apart; None when either window is unknown."""
    sa, sb = str(fa.get("se_id") or ""), str(fb.get("se_id") or "")
    if sa.isdigit() and sb.isdigit() and abs(int(sa) - int(sb)) <= POSTED_TOGETHER_IDS:
        return True
    wa, wb = _window(a, fa), _window(b, fb)
    if wa is None or wb is None:
        return None
    return wa[0] <= wb[1] + LIVE_GAP_S and wb[0] <= wa[1] + LIVE_GAP_S


def _broker(listing) -> str:
    raw = (getattr(listing, "attributes", None) or {}).get("listed_by") or ""
    return " ".join(str(raw).split()).lower()


def _physical_difference(a, b) -> str:
    """The first KNOWN physical fact the two disagree on ('' when none): beds, baths,
    or a size more than SIZE_DIFF_PCT apart. A different fact = a different apartment."""
    if beds_bucket(getattr(a, "bedrooms", 0)) != beds_bucket(getattr(b, "bedrooms", 0)):
        return f"beds {getattr(a, 'bedrooms', 0):g} vs {getattr(b, 'bedrooms', 0):g}"
    ba = (getattr(a, "attributes", None) or {}).get("baths")
    bb = (getattr(b, "attributes", None) or {}).get("baths")
    if full_baths_differ(ba, bb):
        return f"baths {float(ba):g} vs {float(bb):g}"
    sa, sb = getattr(a, "sqft", None), getattr(b, "sqft", None)
    if sa and sb and abs(sa - sb) / min(sa, sb) > SIZE_DIFF_PCT:
        return f"size {sa} vs {sb} sq ft"
    return ""


def full_baths_differ(ba, bb) -> bool:
    """True when two KNOWN bath counts differ in FULL baths. A half bath is ignored: the
    search-card parser read "1.5 baths" as 1 before G16, so 1 vs 1.5 is not evidence."""
    try:
        return ba is not None and bb is not None and int(float(ba)) != int(float(bb))
    except (TypeError, ValueError):
        return False


def _rent_within(a, b, pct) -> bool:
    ra, rb = getattr(a, "rent", 0), getattr(b, "rent", 0)
    return _rent_known(ra) and _rent_known(rb) and abs(ra - rb) / min(ra, rb) <= pct


def dup_confidence(a, b, is_fallback: bool = False, fa=None, fb=None):
    """Judge two listings. Returns ``(level, reasons, conflict)`` where level is
    'high' | 'medium' | 'low'. Most-conservative guard wins; only 'high' (and a human
    confirm) may fold.

    G16: ``fa`` / ``fb`` are the identity facts of each listing ({building_id, se_id,
    first_seen, last_seen, locality, ...}). The listing-ID, locality and different-unit
    rungs always run; the rest of the G16 ladder needs BOTH listings filed under a
    building, and otherwise the G4 rules apply unchanged."""
    fa, fb = fa or {}, fb or {}
    sa, sb = fa.get("se_id"), fb.get("se_id")
    if sa and sb and str(sa) == str(sb):
        return "high", [f"same StreetEasy listing ID {sa} — one advertisement"], False
    la, lb = fa.get("locality"), fb.get("locality")
    if la and lb and la != lb:
        return "low", [f"same street line in different places ({la} vs {lb})"], True
    ua, ub = unit_token(a), unit_token(b)
    # G16: the unit the identity layer filed it under counts too (a URL can carry the
    # unit when the address text does not); a provisional unit is not a unit number.
    if ua is None and fa.get("unit_number") and not fa.get("provisional"):
        ua = str(fa["unit_number"]).lower()
    if ub is None and fb.get("unit_number") and not fb.get("provisional"):
        ub = str(fb["unit_number"]).lower()
    if ua is not None and ub is not None and ua != ub:
        return "low", [f"different unit #{ua} vs #{ub} — distinct apartments"], True
    if fa.get("building_id") is None or fb.get("building_id") is None:
        # Not both filed by the identity layer (a manual or pasted listing is never linked):
        # the G4 rules judge the pair, exactly as before G16.
        return _g4_confidence(a, b, is_fallback, ua, ub)

    if not _geo_ok(a, b):
        return "low", ["same street address, coordinates far apart — different buildings"], True
    live = live_together(a, b, fa, fb)
    same_building = fa.get("building_id") is not None and fa.get("building_id") == fb.get("building_id")
    if ua is not None and ua == ub and not same_building:
        # One unit number in two buildings (or a building not yet confirmed) is not one
        # apartment by itself: "100 Broadway #2" exists in Manhattan and in Brooklyn.
        return "medium", [f"unit #{ua} on both, but not confirmed to be one building — "
                          "a person decides"], False
    if ua is not None and ua == ub:
        diff = _physical_difference(a, b)
        conflicts = _known_field_conflicts(a, b)
        if diff:
            return "medium", [f"unit #{ua} on both, but {diff} — a person decides"], True
        if conflicts and live is not False:
            return "medium", [f"unit #{ua} on both, but two ads live at the same time disagree: "
                              + "; ".join(conflicts) + " — maybe two apartments; a person decides"], True
        why = f"same unit #{ua} — one apartment"
        if conflicts:
            why += "; the newest listing leads, older values are history"
        return "high", [why], False
    if is_fallback:
        return "low", ["no street address; same neighborhood + beds only"], False
    diff = _physical_difference(a, b)
    if diff:
        return "low", [f"different apartments: {diff}"], True
    if live:
        if _broker(a) and _broker(a) == _broker(b):
            return "medium", ["live at the same time from the same broker, unit number missing — "
                              "maybe twin units; a person decides"], False
        if _rent_within(a, b, RENT_TIGHT_PCT):
            who = "from different brokers" if (_broker(a) and _broker(b)) else "(broker not known)"
            return "medium", [f"live at the same time {who}, rent within "
                              f"{RENT_TIGHT_PCT * 100:.1f}% — maybe one apartment cross-posted"], False
        return "low", ["live at the same time with different rents — likely different apartments"], False
    if live is False and _rent_within(a, b, RELIST_RENT_PCT):
        return "medium", ["never seen live at the same time, rent within "
                          f"{RELIST_RENT_PCT * 100:.0f}% — maybe the same apartment relisted "
                          "(the newest listing leads)"], False
    return "low", ["same building + beds; weak corroboration"], False


def _g4_confidence(a, b, is_fallback, ua, ub):
    """The G4 ladder (no identity facts): rungs 2-5 exactly as G4 shipped them."""

    # (2) Any conflicting KNOWN field → flag-only, shows both values.
    conflicts = _known_field_conflicts(a, b)
    if conflicts:
        return "medium", ["conflict — shown, not merged: " + "; ".join(conflicts)], True

    ra, rb = getattr(a, "rent", 0), getattr(b, "rent", 0)
    rent_tight = _rent_known(ra) and _rent_known(rb) and abs(ra - rb) / min(ra, rb) <= RENT_TIGHT_PCT
    units_known_equal = ua is not None and ub is not None and ua == ub

    # (3) HIGH — the only fold-authorizing rung. Requires a POSITIVE unit match.
    if not is_fallback and rent_tight and units_known_equal and _geo_ok(a, b):
        beds = beds_bucket(getattr(a, "bedrooms", 0))
        unit_word = "studio" if beds == 0 else f"{beds} bed"
        return "high", [f"same building + {unit_word} + rent within "
                        f"{RENT_TIGHT_PCT * 100:.1f}% + unit #{ua} matches"], False

    # (4) MEDIUM — partial corroboration; NEVER folds (unit unknown or rent unconfirmed).
    if units_known_equal:
        return "medium", ["same building + unit matches; rent not confirmed within band"], False
    if rent_tight:
        return "medium", ["same building + rent within band; unit number missing — "
                          "can't confirm it's the same apartment"], False

    # (5) Weak.
    level = "low" if is_fallback else "medium"
    return level, ["same building + beds; weak corroboration"], False


# --- clustering (pure; used by the on-demand rescan) --------------------------
def cluster(listings, dismissed_pairs=(), confirmed_pairs=(), facts=None):
    """Bucket ``listings`` by signature, judge every in-bucket pair, and return::

        {"folds": [[id, ...], ...],                    # fold connected components
         "suggestions": [(id_a, id_b, level, reasons)],  # medium/low, flag-only
         "distinct": [(id_a, id_b), ...]}               # low pairs judged known-different

    A pair in ``dismissed_pairs`` (frozenset({id_a, id_b})) is skipped entirely — a
    rejected pair is never re-suggested or re-folded (I7). A pair in
    ``confirmed_pairs`` is FORCE-folded (Alyssa merged it) unless it was dismissed.
    Only HIGH-confidence pairs auto-fold; everything else is a flag-only suggestion.

    G16: with ``facts`` ({listing_id: {building_id, unit_id, provisional, se_id, first_seen,
    last_seen, locality}}) a listing linked to a building is bucketed by that building (so
    the address spellings of one building meet), and two rows with one StreetEasy listing
    ID or one real unit are judged even across bed buckets."""
    facts = facts or {}
    dismissed = {frozenset(p) for p in dismissed_pairs}
    confirmed = {frozenset(p) for p in confirmed_pairs} - dismissed
    ids = {lst.id for lst in listings}
    buckets: dict = {}
    fallback_keys = set()
    for lst in listings:
        key, is_fb = dup_signature(lst)
        buckets.setdefault(key, []).append(lst)
        if is_fb:
            fallback_keys.add(key)
        # G16: also bucket by the building the identity layer filed it under, so two
        # spellings of one building's address meet (each pair is still judged once).
        bid = (facts.get(lst.id) or {}).get("building_id")
        if bid is not None:
            buckets.setdefault(("building", bid, beds_bucket(getattr(lst, "bedrooms", 0))), []).append(lst)

    parent: dict = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        parent[find(x)] = find(y)

    suggestions = []
    judged = set()
    highs = []          # pairs that may fold, applied after every pair is judged
    distinct = set()    # pairs judged known-different: never inside one fold (G16)

    def judge(a, b, is_fb):
        pair = frozenset((a.id, b.id))
        if pair in judged or pair in dismissed:
            return
        judged.add(pair)
        level, reasons, conflict = dup_confidence(a, b, is_fallback=is_fb,
                                                  fa=facts.get(a.id), fb=facts.get(b.id))
        if level == "high" or pair in confirmed:
            highs.append((a.id, b.id, level, reasons, pair in confirmed))
        else:
            suggestions.append((a.id, b.id, level, reasons))
            if level == "low" and conflict:
                distinct.add(pair)

    for key, members in buckets.items():
        if len(members) < 2:
            continue
        is_fb = key in fallback_keys
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                judge(members[i], members[j], is_fb)

    # G16: one StreetEasy listing ID, or one real (non-provisional) unit, is judged even
    # when the two rows sit in different buckets (a re-parse disagreed on beds or address).
    by_ref: dict = {}
    for lst in listings:
        f = facts.get(lst.id) or {}
        if f.get("se_id"):
            by_ref.setdefault(("se", str(f["se_id"])), []).append(lst)
        if f.get("unit_id") is not None and not f.get("provisional") and f.get("unit_number"):
            by_ref.setdefault(("unit", f["unit_id"]), []).append(lst)
    for members in by_ref.values():
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                judge(members[i], members[j], False)

    members_of: dict = {}

    def component(x):
        return members_of.get(find(x), {x})

    def safe_union(x, y):
        """Union unless it would put two known-different listings in one fold: a
        listing of unknown locality must not bridge Manhattan and Brooklyn."""
        cx, cy = component(x), component(y)
        if any(frozenset((u, v)) in distinct for u in cx for v in cy):
            return False
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[rx] = ry
            members_of[ry] = cx | cy
            members_of.pop(rx, None)
        return True

    # A person's merge first, then the automatic folds; an automatic fold refused by the
    # bridge guard is shown as a suggestion instead (nothing hidden).
    for a, b, level, reasons, by_person in sorted(highs, key=lambda h: not h[4]):
        if by_person:
            union(a, b)
            members_of[find(b)] = component(a) | component(b) if find(a) == find(b) else members_of.get(find(b), {b})
            continue
        if not safe_union(a, b):
            suggestions.append((a, b, "medium", reasons + [
                "not folded: another listing in the group is known to be a different apartment"]))

    # Force-fold any confirmed pair even if the two happen to sit in different buckets.
    for pair in confirmed:
        a, b = tuple(pair)
        if a in ids and b in ids:
            union(a, b)

    groups: dict = {}
    for lst in listings:
        if lst.id in parent:
            groups.setdefault(find(lst.id), []).append(lst.id)
    folds = [sorted(gids) for gids in groups.values() if len(gids) > 1]
    # Tidy: the pairs judged known-different (a different unit, size, place) — the review page
    # lists them apart from the weak matches, since nothing about them waits for a person.
    return {"folds": folds, "suggestions": suggestions,
            "distinct": sorted(tuple(sorted(p)) for p in distinct)}


# --- union (generalizes services._merge_enrich across a cluster) --------------
def _known_val(field, val) -> bool:
    if val is None:
        return False
    if field == "rent":
        return _rent_known(val)
    if isinstance(val, str):
        return val.strip() not in ("", "unknown")
    return True


def union_view(members):
    """Return ``(fields, conflicts)`` for a folded cluster: the FIRST KNOWN value
    per field (a known value is NEVER overwritten by another member's unknown), and
    a conflict entry whenever members hold >= 2 DISTINCT known values for a field
    (both are surfaced, never resolved — §0 invariant 2).

    G16: callers pass members NEWEST FIRST, so the first known value is the newest. Each
    entry carries a ``kind``: 'history' for a market field (rent, fees: the newest leads,
    older values are what it was) and 'conflict' for anything else (shown, not merged)."""
    fields, conflicts = {}, []
    for field in _UNION_FIELDS:
        known = [getattr(m, field, None) for m in members]
        known = [v for v in known if _known_val(field, v)]
        if not known:
            continue
        distinct = []
        for v in known:
            if v not in distinct:
                distinct.append(v)
        fields[field] = distinct[0]
        if len(distinct) > 1:
            conflicts.append({"field": field, "values": distinct,
                              "kind": "history" if field in _MARKET_FIELDS else "conflict"})
    return fields, conflicts
