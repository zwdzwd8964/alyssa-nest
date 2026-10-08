"""G18 (§3.10, D15): the intake parsers' one negation-aware reader.

The old intake parsers matched substrings, so "No elevator" read as an elevator, "No laundry
in building" as building laundry, "no washer/dryer" as in-unit laundry, "in unit 4B" as
in-unit laundry, "not rent stabilized" as rent-stabilized, and "1st floor commercial space" /
"second-floor lounge" as the apartment's floor (I2). ``paste.py``, ``streeteasy.py`` and
``capture.py`` now ask the G18 rule reader (``nest.enrichment.note_evidence``) instead: it
masks negatives, abstains on hedges and on a clause that says both, and never reads a room
or an amenity floor as the unit's.

Only STATED facts come back. An inferred reading (D6/D23/D24), an abstention and silence all
give nothing, so a parser leaves that field blank for a person to fill — never a guess. These
helpers are pure and write nothing; the values they return carry no provenance, exactly like
the substring values they replace (the D15 audit reports the old ones).
"""
from __future__ import annotations

import re
from typing import Optional

from ..enrichment.note_evidence import Abstained, read_rules

# The targets an amenity list may speak to (the ones the old mappers filled).
AMENITY_TARGETS = ("walkup_or_elevator", "laundry", "dishwasher")

# The reader's abstention when a text says a broker fee applies but not how much: a stated
# "has a fee" claim (is_no_fee False), though no amount.
FEE_APPLIES = "a broker fee applies"

# Exact amenity labels / slugs (StreetEasy writes 'washer_dryer', schema.org 'Washer/Dryer').
# An exact match is negation-proof by construction ('no_elevator' is not 'elevator') and
# covers the slugs the sentence reader does not parse.
_AMENITY_EXACT = {
    "elevator": ("walkup_or_elevator", "elevator"),
    "dishwasher": ("dishwasher", True),
    "washer_dryer": ("laundry", "in_unit"),
    "in_unit_laundry": ("laundry", "in_unit"),
    "laundry_in_unit": ("laundry", "in_unit"),
    "in_unit_washer_dryer": ("laundry", "in_unit"),
    "washer_dryer_in_unit": ("laundry", "in_unit"),
    "laundry_in_building": ("laundry", "in_building"),
    "laundry_room": ("laundry", "in_building"),
    "on_site_laundry": ("laundry", "in_building"),
    "shared_laundry": ("laundry", "in_building"),
}

# Enum-like values a page writes under its own "laundry" key.
_LAUNDRY_KEY_EXACT = {
    "in_unit": "in_unit", "inunit": "in_unit", "washer_dryer": "in_unit",
    "in_building": "in_building", "on_site": "in_building", "onsite": "in_building",
}

_LAUNDRY_NOUN_RE = re.compile(r"laundr|washer|dryer|\bw/d\b")
# Two positive laundry readings are not a contradiction (a laundry room AND a washer/dryer in
# the unit): the more specific one stands. Anything with "none" beside a positive is one.
_LAUNDRY_RANK = {"in_unit": 2, "in_building": 1}


def _token(label) -> str:
    """'Washer/Dryer' / 'washer-dryer' / 'washer_dryer' -> 'washer_dryer'."""
    return re.sub(r"[^a-z0-9]+", "_", str(label).strip().lower()).strip("_")


def _stated(reading) -> dict:
    return {t: f.value for t, f in reading.facts().items() if not f.inferred}


def read_text(text, unit=None) -> dict:
    """``{target: value}`` for every fact a free text STATES (``note_evidence`` value shapes:
    walkup_or_elevator 'elevator'|'walkup', laundry 'in_unit'|'in_building'|'none', floor int,
    is_rent_stabilized bool, tenant_broker_fee float with is_no_fee True beside a 0, ...).

    Two intake conveniences on top of the reader: a stated broker fee above 0 adds
    ``is_no_fee: False``, and so does "a broker fee applies" with no amount (the reader
    abstains on the amount; the claim that a fee exists is still stated). {} for no text."""
    if not text or not str(text).strip():
        return {}
    reading = read_rules(str(text), unit)
    out = _stated(reading)
    fee = out.get("tenant_broker_fee")
    if isinstance(fee, (int, float)) and not isinstance(fee, bool) and fee > 0:
        out["is_no_fee"] = False
    res = reading.results.get("tenant_broker_fee")
    if (isinstance(res, Abstained) and str(res.reason).startswith(FEE_APPLIES)
            and "is_no_fee" not in out):
        out["is_no_fee"] = False
    return out


def amenity_facts(labels) -> dict:
    """``{target: value}`` (AMENITY_TARGETS only) that a list of amenity labels states.

    Each label is matched exactly first ('Elevator', 'washer_dryer'), else read as a short
    sentence ('No elevator' -> walkup, 'No dishwasher' -> False, 'Laundry in building').
    When labels disagree the target is left out (unknown), except that two positive laundry
    readings keep the more specific one (in_unit over in_building)."""
    seen: dict = {}
    for label in labels if isinstance(labels, (list, tuple)) else []:
        if not isinstance(label, str) or not label.strip():
            continue
        exact = _AMENITY_EXACT.get(_token(label))
        if exact:
            found = {exact[0]: exact[1]}
        else:
            found = {t: v for t, v in read_text(label.replace("_", " ")).items()
                     if t in AMENITY_TARGETS}
        for target, value in found.items():
            seen.setdefault(target, [])
            if value not in seen[target]:
                seen[target].append(value)
    out = {}
    for target, values in seen.items():
        if len(values) == 1:
            out[target] = values[0]
        elif target == "laundry" and all(v in _LAUNDRY_RANK for v in values):
            out[target] = max(values, key=_LAUNDRY_RANK.get)
    return out


def laundry_value(value) -> Optional[str]:
    """The laundry a page's own "laundry" field states: 'in_unit' | 'in_building' | 'none' |
    None. An enum-like value ('IN_UNIT', 'on-site') maps exactly; anything else goes through
    the reader ('No laundry in building' -> none, 'no washer/dryer' -> None, never in_unit).
    A bare place with no laundry noun ('In Building') sits under the laundry key, so it is
    read as "Laundry: <value>" — only when the reader was silent on the value itself."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    exact = _LAUNDRY_KEY_EXACT.get(_token(text))
    if exact:
        return exact
    reading = read_rules(text)
    res = reading.results.get("laundry")
    if res is not None:                                  # a fact, or an abstention (nothing)
        fact = reading.fact("laundry")
        return fact.value if fact is not None and not fact.inferred else None
    if _LAUNDRY_NOUN_RE.search(text.lower()):
        return None
    fact = read_rules("Laundry: " + text).fact("laundry")
    return fact.value if fact is not None and not fact.inferred else None
