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


def dup_confidence(a, b, is_fallback: bool = False):
    """Judge two same-bucket listings. Returns ``(level, reasons, conflict)`` where
    level is 'high' | 'medium' | 'low'. Most-conservative guard wins; only 'high'
    (and a human confirm) may fold."""
    ua, ub = unit_token(a), unit_token(b)

    # (1) Known, DIFFERENT units → distinct apartments. Blocks fold.
    if ua is not None and ub is not None and ua != ub:
        return "low", [f"different unit #{ua} vs #{ub} — distinct apartments"], True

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
def cluster(listings, dismissed_pairs=(), confirmed_pairs=()):
    """Bucket ``listings`` by signature, judge every in-bucket pair, and return::

        {"folds": [[id, ...], ...],                    # fold connected components
         "suggestions": [(id_a, id_b, level, reasons)]}  # medium/low, flag-only

    A pair in ``dismissed_pairs`` (frozenset({id_a, id_b})) is skipped entirely — a
    rejected pair is never re-suggested or re-folded (I7). A pair in
    ``confirmed_pairs`` is FORCE-folded (Alyssa merged it) unless it was dismissed.
    Only HIGH-confidence pairs auto-fold; everything else is a flag-only suggestion."""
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
    for key, members in buckets.items():
        if len(members) < 2:
            continue
        is_fb = key in fallback_keys
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                pair = frozenset((a.id, b.id))
                if pair in dismissed:
                    continue
                level, reasons, _conflict = dup_confidence(a, b, is_fallback=is_fb)
                if level == "high" or pair in confirmed:
                    union(a.id, b.id)
                else:
                    suggestions.append((a.id, b.id, level, reasons))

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
    return {"folds": folds, "suggestions": suggestions}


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
    (both are surfaced, never resolved — §0 invariant 2)."""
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
            conflicts.append({"field": field, "values": distinct})
    return fields, conflicts
