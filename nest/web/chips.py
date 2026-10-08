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
  - ``likely``   — rent-stab only: a BUILDING-level DHCR signal (never a unit-level "yes"),
  - ``disputed`` — G18: the listing's description contradicts the stored value (both are shown).

A "?" (unknown / unclear / likely) is NEVER rendered as a "no" — that was the ``is_no_fee=False``
honesty crack G9 fixed; it must not reappear as a chip. Branching is by IDENTITY (``is True`` /
``is False`` / ``is None``), never truthiness, because ``is_rent_stabilized`` mixes ``None``
(unknown) with a real ``False`` (known-no).

G18 (§3.12): every chip says where its value came from — ``quote`` (the listing's own words,
trimmed around the cue) and ``source`` (the evidence tag: "from the listing text", "inferred
from 'pet friendly'", "listing says rent-stabilized — verify with DHCR", "set by hand"); a
value read from the description is never "confirmed for this unit" (D8). When the description
contradicts the stored value the chip is ``disputed`` (the stored value is kept; the conflict
message says both sides). The pet chip reads ``cat_friendly`` — the field the scorer reads —
and falls back to G8's ``llm_features.pet_friendly`` only while that is unknown.
"""
from __future__ import annotations

from ..domain.nyc_rules import dhcr_applies, rent_stab_text_label
from ..enrichment import evidence as _evidence
from ..enrichment import note_evidence as _ne

# Pet grounded-value thresholds mirror the scorer's OWN semantics (lean_minimal HIGH/LOW/CONF_GATE):
# a grounded-but-ambiguous reading ("cats case-by-case" ~0.45, or a low-confidence conditional) is a
# distinct 'unclear' state — NEVER a confident "No pets" (the is_no_fee=False crack in disguise).
PET_HIGH = 0.6
PET_LOW = 0.4
PET_CONF = 0.6

# The three non-affirmative-non-negative states: a gap the "Complete this listing" funnel invites
# capture for. NONE of them is a "no".
GAP_STATES = frozenset({"unknown", "unclear", "likely"})


def _sourced(chip: dict, listing, field: str) -> dict:
    """G18: attach the value's current source (quote + tag), or the 'disputed' state when the
    description contradicts the stored value. Display only — the stored value is unchanged."""
    ev = _evidence.evidence(listing, field)
    chip.setdefault("quote", None)
    chip.setdefault("source", None)
    if ev:
        chip["source"] = chip["source"] or ev["tag"]
        if ev.get("short") and not chip["quote"]:
            chip["quote"] = ev["short"]
    c = _evidence.open_conflict(listing, field)
    if c is not None:
        chip.update(state="disputed", label=f"{chip['label']} · disputed",
                    source=_ne.conflict_message(c))
    return chip


def _elevator(listing) -> dict:
    v = listing.walkup_or_elevator
    if v == "elevator":
        chip = {"state": "yes", "label": "Elevator", "evidence": None, "focus": "elevator"}
    elif v == "walkup":
        chip = {"state": "no", "label": "Walk-up · no elevator", "evidence": None, "focus": "elevator"}
    else:
        chip = {"state": "unknown", "label": "Elevator", "evidence": None, "focus": "elevator"}
    return _sourced(chip, listing, "walkup_or_elevator")


def _laundry(listing) -> dict:
    v = listing.laundry
    if v == "in_unit":
        chip = {"state": "yes", "label": "In-unit laundry", "evidence": None, "focus": "laundry"}
    elif v == "in_building":
        chip = {"state": "yes", "label": "Laundry in building", "evidence": None, "focus": "laundry"}
    elif v == "none":
        chip = {"state": "no", "label": "No laundry", "evidence": None, "focus": "laundry"}
    else:
        chip = {"state": "unknown", "label": "Laundry", "evidence": None, "focus": "laundry"}
    return _sourced(chip, listing, "laundry")


def _known_bool(v):
    """True / False / None for a stored flag: None and '' are unknown (never a 'no')."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    return bool(v)


def _pet(listing) -> dict:
    """G18: the pet chip reads ``cat_friendly`` (the field the scorer reads), quoted with its
    source; only while that is unknown does it fall back to G8's grounded
    llm_features.pet_friendly {value, confidence, source_quote}. The grounding gate (G8)
    guarantees a present feature carries a verbatim quote. The abstain band keeps an ambiguous
    grounded reading from ever rendering as a confident 'No pets'."""
    cat = _known_bool(_evidence.stored(listing, "cat_friendly"))
    if cat is not None:
        chip = {"state": "yes" if cat else "no", "label": "Cats OK" if cat else "No cats",
                "evidence": None, "focus": "pet"}
        chip = _sourced(chip, listing, "cat_friendly")
        chip["evidence"] = chip["quote"]
        return chip
    lf = (listing.attributes or {}).get("llm_features") or {}
    pf = lf.get("pet_friendly") if isinstance(lf, dict) else None
    if not isinstance(pf, dict):
        return _sourced({"state": "unknown", "label": "Pet-friendly", "evidence": None, "focus": "pet"},
                        listing, "cat_friendly")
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
    ever produces a caveated 'likely (building)' — never a plain unit-level 'yes'. G18 (D8): a
    'yes' read from the listing's own text says "listing says rent-stabilized — verify with
    DHCR", never "confirmed for this unit"."""
    v = listing.is_rent_stabilized
    if v is True:
        ev = _evidence.evidence(listing, "is_rent_stabilized")
        if ev and ev["kind"] == _evidence.TEXT:
            chip = {"state": "yes", "label": "Rent-stabilized (listing says)", "evidence": None,
                    "source": rent_stab_text_label(listing), "focus": "rent_stab"}
        else:
            chip = {"state": "yes", "label": "Rent-stabilized",
                    "evidence": None if ev else "confirmed for this unit", "focus": "rent_stab"}
        return _sourced(chip, listing, "is_rent_stabilized")
    if v is False:
        return _sourced({"state": "no", "label": "Not rent-stabilized", "evidence": None,
                         "focus": "rent_stab"}, listing, "is_rent_stabilized")
    sig = (listing.attributes or {}).get("rentstab_building_signal")
    # G18 (D21): the DHCR list is New York's; a same-street match on a listing KNOWN to be
    # outside the five boroughs (a New Jersey "Broadway") is not a signal for it.
    if isinstance(sig, dict) and dhcr_applies(listing):
        return _sourced({"state": "likely", "label": "Rent-stab: likely (building)",
                         "evidence": sig.get("note"), "as_of": sig.get("as_of"),
                         "units": sig.get("units"), "focus": "rent_stab"}, listing, "is_rent_stabilized")
    return _sourced({"state": "unknown", "label": "Rent-stabilized", "evidence": None, "focus": "rent_stab"},
                    listing, "is_rent_stabilized")


# G18: the description contradicts the stored value — resolved on the listing page ("What we
# read in the description"), not by another capture, so it is not a capture gap.
DISPUTED = "disputed"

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
