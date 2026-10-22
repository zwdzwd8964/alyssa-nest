"""G18 §3.12 — where a stored value came from, in the words Alyssa reads (presentation only).

ONE helper, ``evidence_label(listing, field)``, is used by every surface that shows a value
read from the listing's description, estimated from the map, or set by hand: the score
breakdown (category and condition modes, deal-breaker lines), the chips, Top Picks, Compare
and the NYC rent-stabilization flag. It reads the provenance slot every writer fills
(``attributes['derived'][field]``) and says something ONLY while that entry is CURRENT — its
value is the stored value (the currency rule, §3.6). A value someone changed since gets no
label: a quote is never cited for a value it no longer supports (I2).

Nothing here writes, scores or ranks. Labels:

- the listing text: the reading's own label ("listing says 'bright'", "inferred from 'pet
  friendly'", "with landlord approval", "per FARE disclosure"), the D8 rent-stabilization
  caveat, "listing says 7 min" for stated minutes, else "from the listing text: '<quote>'"
  with the quote trimmed around its cue;
- the MTA map estimate: "est. from map distance · <station>";
- a StreetEasy station row (G15.3): the unchanged "est. from station distance";
- a hand-set value: "set by hand on <date>" (never "you" — the correction route is public);
  an approved photo answer (G20 D20) is a hand-set value: "set by hand on <date> (from the photos)";
- the photos (G20): "from photos: <the visual cue>" — what in the photo shows it.
"""
from __future__ import annotations

from .. import data_foundation as _df
from ..models import get_field
from . import note_evidence as _ne
from . import photo_evidence as _pe

# The stored fields a rule-condition preference reads (deal-breaker evidence and conflicts).
RULE_FIELDS = {"high_walkup": ("walkup_or_elevator", "floor")}

QUOTE_WIDTH = 90                       # characters of a quote shown inline (trimmed around its cue)
ELLIPSIS = "…"
STATION_LABEL = "est. from station distance"   # G15.3's exact string, kept (pinned)
MAP_LABEL = "est. from map distance"

# kinds of evidence (``evidence(...)["kind"]``)
TEXT, MAP, STATION, HUMAN, PHOTO = "text", "map", "station", "human", "photo"
CUE_WIDTH = 60                         # characters of a photo cue shown inline


# --------------------------------------------------------------------------- #
#  Reading the slot                                                            #
# --------------------------------------------------------------------------- #
def stored(listing, field):
    """The stored value as the scorer reads it (``get_field``: the column, else the attribute)."""
    if not field:
        return None
    try:
        return get_field(listing, field)
    except Exception:
        return None


def _derived(listing) -> dict:
    attrs = getattr(listing, "attributes", None)
    d = attrs.get("derived") if isinstance(attrs, dict) else None
    return d if isinstance(d, dict) else {}


def current_entry(listing, field):
    """``attributes['derived'][field]`` while it is CURRENT (its value is the stored value), else
    None. A hand-set 'unknown' is current while the field is still unknown."""
    entry = _derived(listing).get(field) if field else None
    if not isinstance(entry, dict):
        return None
    val = stored(listing, field)
    if entry.get("from") == _df.HUMAN_SOURCE and entry.get("value") is None:
        return entry if _df.is_unknown(field, val) else None
    return entry if _df.is_current(entry, val) else None


def trim_quote(quote, span=None, cue=None, width: int = QUOTE_WIDTH) -> str:
    """A quote shortened AROUND its cue (the matched words) with ellipses, cut at word
    boundaries; whitespace runs collapse to one space. A short quote comes back whole."""
    q = str(quote or "")
    c0 = c1 = 0
    try:
        if span and cue and span[0] <= cue[0] <= cue[1] <= span[1]:
            c0, c1 = int(cue[0]) - int(span[0]), int(cue[1]) - int(span[0])
    except (TypeError, ValueError, IndexError):
        c0 = c1 = 0
    if len(q) > width:
        keep = max(width, c1 - c0)
        a = max(0, c0 - (keep - (c1 - c0)) // 2)
        b = min(len(q), a + keep)
        a = max(0, b - keep)
        if a > 0:                                   # start at the next whole word (never past the cue)
            sp = q.find(" ", a, max(a, c0))
            if sp >= 0:
                a = sp + 1
        if b < len(q):                              # end after the last whole word (never inside the cue)
            sp = q.rfind(" ", max(a, c1), b)
            if sp >= 0:
                b = sp
        q = (ELLIPSIS if a > 0 else "") + q[a:b].strip() + (ELLIPSIS if b < len(q) else "")
    return " ".join(q.split())


def cue_words(entry) -> str | None:
    """The matched words of a reading (``cue`` inside ``span``), e.g. 'bright', or None."""
    if not isinstance(entry, dict):
        return None
    quote, span, cue = entry.get("quote") or "", entry.get("span"), entry.get("cue")
    try:
        if span and cue and span[0] <= cue[0] <= cue[1] <= span[1]:
            words = quote[int(cue[0]) - int(span[0]):int(cue[1]) - int(span[0])].strip(" -*:.,!")
            return " ".join(words.split()) or None
    except (TypeError, ValueError, IndexError):
        return None
    return None


def _date(at) -> str:
    return str(at or "")[:10]


def evidence(listing, field):
    """What the CURRENT provenance of ``field`` says, for display, or None:
    ``{kind: text|map|station|human|photo, source, label, tag, quote, short, cue, inferred,
    estimate, at, method, entry}``. ``label`` is the full phrase (with the quote); ``tag`` the
    short one that does not repeat the quote (chips, Compare). Structured page fields and
    amenity slugs carry no label (they are the listing's own data, shown as before)."""
    entry = current_entry(listing, field)
    if entry is None:
        return None
    src = entry.get("from")
    out = {"source": src, "entry": entry, "quote": None, "short": None, "cue": None,
           "inferred": bool(entry.get("inferred")), "estimate": bool(entry.get("estimate")),
           "at": entry.get("at"), "method": entry.get("method")}
    if src == _df.TEXT_SOURCE:
        short = trim_quote(entry.get("quote"), entry.get("span"), entry.get("cue"))
        out.update(kind=TEXT, quote=entry.get("quote"), short=short, cue=cue_words(entry))
        tag = _text_tag(listing, field, entry)
        out["tag"] = tag or "from the listing text"
        out["label"] = tag or f"from the listing text: '{short}'"
        return out
    if src == _df.MTA_SOURCE:
        lab = entry.get("label") or MAP_LABEL
        out.update(kind=MAP, label=lab, tag=MAP_LABEL, estimate=True)
        return out
    if src == "transit_proximity" and entry.get("estimate"):
        out.update(kind=STATION, label=STATION_LABEL, tag=STATION_LABEL)
        return out
    if src == _df.HUMAN_SOURCE:
        day = _date(entry.get("at"))
        via = " (from the photos)" if entry.get("via") == _pe.SOURCE else ""
        out.update(kind=HUMAN, label=(f"set by hand on {day}" if day else "set by hand") + via, tag="set by hand")
        return out
    if src == _pe.SOURCE:
        cue = trim_quote(_pe.entry_cue(entry), width=CUE_WIDTH) or None
        out.update(kind=PHOTO, cue=cue, label=f"from photos: {cue}" if cue else "from photos", tag="from photos")
        return out
    return None


def _text_tag(listing, field, entry):
    """The reading's own wording, when it has one (else the caller cites the quote)."""
    value = entry.get("value")
    if field == "is_rent_stabilized" and value is True:
        from ..domain.nyc_rules import rent_stab_text_label   # lazy: nyc_rules reads this module
        return rent_stab_text_label(listing)
    if field == "subway_walk_min" and value is not None:
        return f"listing says {_ne.show_value(value)} min"
    label = entry.get("label")
    if label and field != "other_move_in_fees":     # a fee list's label names one fee, not the source
        return label
    return None


def evidence_label(listing, field):
    """The one label every surface shows for ``field``'s current source, or None."""
    ev = evidence(listing, field)
    return ev["label"] if ev else None


def text_held(listing, field) -> bool:
    """True while ``field``'s stored value is the one read from the listing's description."""
    ev = evidence(listing, field)
    return bool(ev) and ev["kind"] == TEXT


def labels_for(listing, fields):
    """One label for several fields (a deal-breaker rule reads two), deduplicated: a text
    quote contained in another field's quote is not repeated. None when nothing is labelled."""
    evs = [e for e in (evidence(listing, f) for f in fields or ()) if e]
    out = []
    for e in evs:
        if e["kind"] == TEXT and e["quote"] and any(
                o is not e and o["kind"] == TEXT and o["quote"] and e["quote"] in o["quote"]
                and (len(o["quote"]) > len(e["quote"]) or evs.index(o) < evs.index(e))
                for o in evs):
            continue
        if e["label"] not in out:
            out.append(e["label"])
    return "; ".join(out) or None


def reason_tag(listing, field):
    """The short source a Top-Picks reason carries: "listing says", "listing says 'bright'",
    "inferred from 'pet friendly'", "est. from map distance", "set by hand" — or None (a page
    field, an amenity slug or a StreetEasy station row reads as before)."""
    ev = evidence(listing, field)
    if not ev or ev["kind"] == STATION:
        return None
    if ev["kind"] == PHOTO:
        return "seen in the photos"
    if ev["kind"] == TEXT:
        entry = ev["entry"]
        if field == "is_rent_stabilized" and entry.get("value") is True:
            return "listing says"
        if entry.get("label") and field != "other_move_in_fees":
            return entry["label"]
        if field == "subway_walk_min":
            return ev["tag"]
        words = ev["cue"] or ev["short"]
        return f"listing says '{words}'" if words else "listing says"
    return ev["tag"]


def cell_source(listing, fields):
    """(short tag, full label) for a Compare cell built from ``fields``, or (None, None)."""
    evs = [e for e in (evidence(listing, f) for f in fields or ()) if e]
    if not evs:
        return None, None
    tags = []
    for e in evs:
        t = "listing says (inferred)" if e["kind"] == TEXT and e["inferred"] else \
            "listing says" if e["kind"] == TEXT else e["tag"]
        if t not in tags:
            tags.append(t)
    return " · ".join(tags), labels_for(listing, fields)


def pref_fields(pref) -> tuple:
    """The stored fields a preference reads (category / condition / rule)."""
    params = getattr(pref, "params", None) if not isinstance(pref, dict) else pref
    params = params or {}
    if params.get("mode") == "category":
        return (params.get("field"),) if params.get("field") else ()
    cond = params.get("cond") or {}
    if cond.get("kind") == "rule":
        return tuple(RULE_FIELDS.get(cond.get("rule"), ()))
    return (cond.get("field"),) if cond.get("field") else ()


# --------------------------------------------------------------------------- #
#  Disputes (§3.6: conflicts are visible on every surface)                     #
# --------------------------------------------------------------------------- #
def open_conflict(listing, field):
    """The open G18 conflict on ``field`` (the description disagrees with the stored value, or
    the rule and the AI disagree), else the open G20 photo conflict (the photos disagree with the
    description or with a kept value), or None."""
    attrs = getattr(listing, "attributes", None)
    for c in _ne.open_conflicts(attrs):
        if c.get("target") == field:
            return c
    for c in _pe.open_conflicts(attrs):
        if c.get("target") == field:
            return c
    return None


def is_photo_conflict(c) -> bool:
    return isinstance(c, dict) and c.get("kind") in _pe.CONFLICT_KINDS and "photos" in c


def conflict_message(c: dict) -> str:
    """The sentence a disputed chip shows, for a G18 or a G20 conflict."""
    return _pe.conflict_message(c) if is_photo_conflict(c) else _ne.conflict_message(c)


def disputed_note(c: dict) -> str:
    """A conflict as a breakdown-line suffix: "disputed: the listing text says none; we kept
    in building (from the amenity list)" — or the photos' twin (G20)."""
    if is_photo_conflict(c):
        return _pe.disputed_note(c)
    if c.get("kind") == "reading":
        return f"disputed: the description is ambiguous ({c.get('reason') or 'the readings disagree'})"
    t = c.get("target")
    show = _ne.show_money if _ne.TARGET_KIND.get(t) in ("money", "deposit") else (lambda v: _ne.show_value(v, t))
    return (f"disputed: the listing text says {show(c.get('text'))}; we kept "
            f"{show(c.get('kept'))} ({c.get('kept_from') or 'no recorded source'})")


def dispute_suffix(listing, fields) -> str:
    """'; disputed: …' for every field of ``fields`` with an open conflict ('' when none)."""
    notes = [disputed_note(c) for c in (open_conflict(listing, f) for f in fields or ()) if c]
    return "".join(f"; {n}" for n in notes)
