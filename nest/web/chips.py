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

G19 (Q11): every chip also carries ``tag`` / ``tag_title`` — the listing page's Simple view shows
the quiet tag ("from the description", "confirmed") with the quote in its tooltip, in place of the
quote and source line the Full view keeps. ``fee_tags`` does the same for the deposit and the
application fee in "The real numbers".
"""
from __future__ import annotations

import re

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

# G19 (§3.1, Q11): the Simple view's quiet source tag. A value read from the description (by the
# rules or the AI) that nobody has reviewed says so; one set by hand says "confirmed". The quote
# moves into a hover tooltip; the Full view keeps the quote and the source line as before.
TAG_FROM_TEXT = "from the description"
TAG_FROM_PHOTOS = "from the photos"            # G20: a value the photos answered, not yet reviewed
TAG_CONFIRMED = "confirmed"
_GENERIC_TEXT_TAG = "from the listing text"     # evidence.evidence's default tag: the Simple tag says it
# The move-in costs ("The real numbers") whose value can come from the description.
FEE_FIELDS = ("security_deposit", "application_fee")


def quiet_tag(ev) -> tuple:
    """(tag, tooltip) for a value's CURRENT evidence (``evidence.evidence``): text → "from the
    description" with its quote (and any hedge: "inferred from 'pet friendly'", the DHCR caveat)
    in the tooltip; set by hand to a value → "confirmed" ("set by hand on <date>" in the tooltip);
    answered by the photos (G20) → "from the photos" with the visual cue in the tooltip.
    Anything else (a page field, an amenity slug, a map estimate, a hand-set unknown) has no
    tag: (None, None). Display only."""
    if not ev:
        return None, None
    if ev.get("kind") == _evidence.TEXT:
        parts = []
        if ev.get("short"):
            parts.append(f"“{ev['short']}”")
        if ev.get("tag") and ev["tag"] != _GENERIC_TEXT_TAG:
            parts.append(ev["tag"])
        return TAG_FROM_TEXT, " — ".join(parts) or None
    if ev.get("kind") == _evidence.HUMAN and (ev.get("entry") or {}).get("value") is not None:
        return TAG_CONFIRMED, ev.get("label")
    if ev.get("kind") == _evidence.PHOTO:
        return TAG_FROM_PHOTOS, ev.get("label")
    return None, None


def fee_tags(listing, score) -> dict:
    """G19 (Q11): ``{field: {tag, title}}`` for the deposit / application fee shown in "The real
    numbers" — only while the amount shown (the score's breakdown) is the stored value its source
    is about; nothing for a page field. Never changes a value."""
    up = (score.metrics.get("upfront_breakdown") or {}) if score is not None else {}
    out = {}
    for f in FEE_FIELDS:
        shown, cur = up.get(f), _evidence.stored(listing, f)
        try:
            if shown is None or cur is None or abs(float(shown) - float(cur)) >= 0.5:
                continue
        except (TypeError, ValueError):
            continue
        tag, title = quiet_tag(_evidence.evidence(listing, f))
        if tag:
            out[f] = {"tag": tag, "title": title}
    return out


# G19 (Q21): wording meant for whoever captures listings ("use the capture bookmarklet", "Fill in
# this field to be sure", a pointer to a Full-only panel) is left out of the Simple view's flags.
_CAPTURE_WORDS = re.compile(r"\b(capture|bookmarklet|fill in this field)\b", re.I)
_FULL_ONLY_HINTS = ("See 'What we read in the description' on the listing page.",
                    "See 'What the photos answer' on the listing page.")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def simple_flag(flag) -> dict:
    """G19 (Q21): the Simple view's wording of one flag — ``{message, hint}`` without the sentences
    addressed to the person capturing listings. The risk itself always stays (I2): a message whose
    every sentence is such an instruction is kept whole. Display only; the flag is unchanged."""
    msg = (flag.get("message") or "") if isinstance(flag, dict) else ""
    hint = (flag.get("verify_hint") or "") if isinstance(flag, dict) else ""
    kept = [s for s in _SENTENCE.split(msg) if s and not _CAPTURE_WORDS.search(s)]
    if hint in _FULL_ONLY_HINTS or _CAPTURE_WORDS.search(hint):
        hint = ""
    return {"message": " ".join(kept) if kept else msg, "hint": hint}


def _sourced(chip: dict, listing, field: str) -> dict:
    """G18: attach the value's current source (quote + tag), or the 'disputed' state when the
    description contradicts the stored value. Display only — the stored value is unchanged.
    G19: plus the Simple view's quiet tag (none on a disputed chip: its label says so).
    G20: a photo dispute shows here too; ``dispute_from`` ('photos' / 'description') says which
    panel settles it, so the chip links to "What the photos answer" (``#pa-<dispute_field>``) or to
    "What we read in the description" (``#facts``)."""
    ev = _evidence.evidence(listing, field)
    chip.setdefault("quote", None)
    chip.setdefault("source", None)
    chip["field"] = field
    chip["dispute_from"] = None
    if ev:
        chip["source"] = chip["source"] or ev["tag"]
        if ev.get("short") and not chip["quote"]:
            chip["quote"] = ev["short"]
    chip["tag"], chip["tag_title"] = quiet_tag(ev)
    c = _evidence.open_conflict(listing, field)
    if c is not None:
        chip.update(state="disputed", label=f"{chip['label']} · disputed",
                    source=_evidence.conflict_message(c), tag=None, tag_title=None,
                    dispute_from="photos" if _evidence.is_photo_conflict(c) else "description")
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
    # G19 (Q11): G8's reading is the AI's, of the description — never reviewed (G8 is out of the
    # Approve / Reject scope, Q4), so the Simple view tags it like any unreviewed text value.
    tag = {"tag": TAG_FROM_TEXT, "tag_title": f"“{quote}”" if quote else None}
    if conf < PET_CONF or (PET_LOW < value < PET_HIGH):
        return {"state": "unclear", "label": "Pets · mentioned, unclear", "evidence": quote, "focus": "pet", **tag}
    if value >= PET_HIGH:
        return {"state": "yes", "label": "Pets OK", "evidence": quote, "focus": "pet", **tag}
    return {"state": "no", "label": "No pets", "evidence": quote, "focus": "pet", **tag}   # value<=LOW & conf>=GATE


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
        chip.setdefault("tag", None)                    # G19: every chip carries the Simple tag keys
        chip.setdefault("tag_title", None)
    return out


def gap_count(chips: dict) -> int:
    """How many of the four chips are still not a confirmed yes/no — drives the single capture bar."""
    return sum(1 for c in chips.values() if c.get("state") in GAP_STATES)
