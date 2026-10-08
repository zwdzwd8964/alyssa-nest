"""G15 — the four tri-state attribute chips (Elevator / Laundry / Pet / Rent-stab).

Alyssa's R3 review: each listing should show/highlight the four commonly-searched attributes.
This is a PURE view helper: it imports nothing from ``nest.scoring`` / ``nest.recommend``, writes
nothing to any ``ScoreResult``, and is attached to a card / pick row AFTER the ranking is frozen
(the standing red-line — G15 never touches the fit score or the top_picks ranking).

The cardinal I2 rule — TRI-STATE, ALWAYS: every chip is one of
  - ``yes``      — a known, confirmed positive,
  - ``no``       — a known, confirmed negative (grounded / parsed, never a default),
  - ``unknown``  — we have not captured it (a "?" that invites capture),
  - ``unclear``  — pet only: a grounded mention too ambiguous to call yes/no (a "?"-family state),
  - ``likely``   — rent-stab only: a BUILDING-level DHCR signal (never a unit-level "yes").

A "?" (unknown / unclear / likely) is NEVER rendered as a "no" — that was the ``is_no_fee=False``
honesty crack G9 fixed; it must not reappear as a chip. Branching is by IDENTITY (``is True`` /
``is False`` / ``is None``), never truthiness, because ``is_rent_stabilized`` mixes ``None``
(unknown) with a real ``False`` (known-no).
"""
from __future__ import annotations

from ..domain.nyc_rules import dhcr_applies

# Pet grounded-value thresholds mirror the scorer's OWN semantics (lean_minimal HIGH/LOW/CONF_GATE):
# a grounded-but-ambiguous reading ("cats case-by-case" ~0.45, or a low-confidence conditional) is a
# distinct 'unclear' state — NEVER a confident "No pets" (the is_no_fee=False crack in disguise).
PET_HIGH = 0.6
PET_LOW = 0.4
PET_CONF = 0.6

# The three non-affirmative-non-negative states: a gap the "Complete this listing" funnel invites
# capture for. NONE of them is a "no".
GAP_STATES = frozenset({"unknown", "unclear", "likely"})


def _elevator(listing) -> dict:
    v = listing.walkup_or_elevator
    if v == "elevator":
        return {"state": "yes", "label": "Elevator", "evidence": None, "focus": "elevator"}
    if v == "walkup":
        return {"state": "no", "label": "Walk-up · no elevator", "evidence": None, "focus": "elevator"}
    return {"state": "unknown", "label": "Elevator", "evidence": None, "focus": "elevator"}


def _laundry(listing) -> dict:
    v = listing.laundry
    if v == "in_unit":
        return {"state": "yes", "label": "In-unit laundry", "evidence": None, "focus": "laundry"}
    if v == "in_building":
        return {"state": "yes", "label": "Laundry in building", "evidence": None, "focus": "laundry"}
    if v == "none":
        return {"state": "no", "label": "No laundry", "evidence": None, "focus": "laundry"}
    return {"state": "unknown", "label": "Laundry", "evidence": None, "focus": "laundry"}


def _pet(listing) -> dict:
    """Pet reads the grounded llm_features.pet_friendly {value, confidence, source_quote}. The
    grounding gate (G8) guarantees a present feature carries a verbatim quote. The abstain band keeps
    an ambiguous grounded reading from ever rendering as a confident 'No pets'."""
    lf = (listing.attributes or {}).get("llm_features") or {}
    pf = lf.get("pet_friendly") if isinstance(lf, dict) else None
    if not isinstance(pf, dict):
        return {"state": "unknown", "label": "Pet-friendly", "evidence": None, "focus": "pet"}
    try:
        value = float(pf.get("value"))
    except (TypeError, ValueError):
        return {"state": "unknown", "label": "Pet-friendly", "evidence": None, "focus": "pet"}
    conf = pf.get("confidence")
    try:
        conf = float(conf) if conf is not None else 1.0
    except (TypeError, ValueError):
        conf = 1.0
    quote = (pf.get("source_quote") or "").strip() or None
    if conf < PET_CONF or (PET_LOW < value < PET_HIGH):
        return {"state": "unclear", "label": "Pets · mentioned, unclear", "evidence": quote, "focus": "pet"}
    if value >= PET_HIGH:
        return {"state": "yes", "label": "Pets OK", "evidence": quote, "focus": "pet"}
    return {"state": "no", "label": "No pets", "evidence": quote, "focus": "pet"}   # value<=LOW & conf>=GATE


def _rent_stab(listing) -> dict:
    """Unit-level is_rent_stabilized (True/False/None) is authoritative; a DHCR BUILDING match only
    ever produces a caveated 'likely (building)' — never a plain unit-level 'yes'."""
    v = listing.is_rent_stabilized
    if v is True:
        return {"state": "yes", "label": "Rent-stabilized", "evidence": "confirmed for this unit",
                "focus": "rent_stab"}
    if v is False:
        return {"state": "no", "label": "Not rent-stabilized", "evidence": None, "focus": "rent_stab"}
    sig = (listing.attributes or {}).get("rentstab_building_signal")
    # G18 (D21): the DHCR list is New York's; a same-street match on a listing KNOWN to be
    # outside the five boroughs (a New Jersey "Broadway") is not a signal for it.
    if isinstance(sig, dict) and dhcr_applies(listing):
        return {"state": "likely", "label": "Rent-stab: likely (building)", "evidence": sig.get("note"),
                "as_of": sig.get("as_of"), "units": sig.get("units"), "focus": "rent_stab"}
    return {"state": "unknown", "label": "Rent-stabilized", "evidence": None, "focus": "rent_stab"}


# Fixed display order (never omit a chip — a missing chip could read as "absent"/no).
CHIP_ORDER = ("elevator", "laundry", "pet", "rent_stab")
# Short names for the compact card row (the fuller state label lives on the detail knowrow).
CHIP_NAMES = {"elevator": "Elevator", "laundry": "Laundry", "pet": "Pet", "rent_stab": "Rent-stab"}


def chip_states(listing) -> dict:
    """The four tri-state chips for a listing, keyed by attribute in fixed CHIP_ORDER (dict preserves
    insertion order, so ``.values()`` renders elevator·laundry·pet·rent-stab). Display-only; never a
    score input."""
    out = {
        "elevator": _elevator(listing),
        "laundry": _laundry(listing),
        "pet": _pet(listing),
        "rent_stab": _rent_stab(listing),
    }
    for key, chip in out.items():
        chip["name"] = CHIP_NAMES[key]
    return out


def gap_count(chips: dict) -> int:
    """How many of the four chips are still not a confirmed yes/no — drives the single capture bar."""
    return sum(1 for c in chips.values() if c.get("state") in GAP_STATES)
