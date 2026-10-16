"""G20 §3.6 — what the photos say about six existing fields: the stored record and its readers.

Pure helpers over ``listings.attributes``; no I/O. The WRITER (``apply_photo_evidence``) lives in
``nest/data_foundation.py`` beside G18's writer, because it reuses that ladder (provenance, the
currency rule, the human lock). This module imports nothing from ``nest.vision`` and nothing from
``data_foundation``, so the scorer, the recommender and G18 can all read it without ever importing
vision (INV-1 as amended: vision reaches the score only through these six fields).

The record, ``attributes['photo_evidence']``::

    {engine, model, engine_version, read_at,          # the readings the proposals came from
     photos:     {analyzed, raw_only, by_class},       # coverage of that read
     light:      {score, unit_score, unit_votes, votes},
     proposals:  {field: {value, state: fill|hold, reason, media_ids, media_vision_ids, cues,
                          dissent?}},                  # answers.aggregate, the writer's INPUT
     disagree:   {field: {reason, media_ids}},         # the listing's own photos contradict each other
     status:     {field: STATUS},                      # what the writer did with each proposal
     against:    {field: {value, from}},               # a held answer: the stored value it would replace
     conflicts:  [{target, kind, photos, kept, kept_from, text_quote?, media_ids, cues, at}],
     superseded: [provenance entries],                 # photo values someone changed since
     rejected:   {field: {value, at}}}                 # the Human said no to this answer

The proposals are kept so the record can be re-applied at $0 (after a verdict, or after G18 re-reads
the description) without reading a photo again.

Statuses: ``filled`` (the field holds the photos' value) · ``held`` (waits for approval: D4 absence,
D5 deal-breaker, D19 elevator on a high or unknown floor, light) · ``corroborated`` (the description
holds the same value) · ``agrees`` (another source holds the same value) · ``compatible`` (laundry
in-unit vs in-building) · ``disputed`` (D6) · ``kept`` (a stronger source holds another value) ·
``locked`` (set by hand) · ``rejected`` (the Human rejected this answer).

Conflict kinds:

- ``text`` — D6: the photos and the listing description disagree and neither is approved. The field
  is UNKNOWN until someone settles it; G18 does not refill it from the text while this is open.
- ``kept`` — a stronger or older value is kept (amenities, a page field, intake); the photos disagree.

Every open conflict is a zero-weight ``photo_conflict_<field>`` warning on the scorer (visible, never
scored) — except on a field a person set by hand, where the hand-set value is final (I7).
"""
from __future__ import annotations

from . import note_evidence as _ne

KEY = "photo_evidence"
SOURCE = "photos"                       # attributes.derived[field]['from'] of a photo-filled value
EVENT = "photo_evidence"                # decision_log event of one listing's photo pass / verdict
FIELDS = ("has_bedroom_window", "dishwasher", "laundry", "walkup_or_elevator", "good_light",
          "ground_floor_busy_street")
STATUSES = ("filled", "held", "corroborated", "agrees", "compatible", "disputed", "kept", "locked",
            "rejected")
CONFLICT_KINDS = ("text", "kept")
FLAG_PREFIX = "photo_conflict_"
HIGH_WALKUP_FLOOR = 5                   # D19: mirrors nyc_rules.WALKUP_FLOOR_LIMIT (pinned by a test)
COMPATIBLE = frozenset({"in_unit", "in_building"})   # laundry: same direction, no contradiction
PANEL_HINT = "See 'What the photos answer' on the listing page."


def record(attrs) -> dict:
    rec = attrs.get(KEY) if isinstance(attrs, dict) else None
    return rec if isinstance(rec, dict) else {}


def _part(attrs, name) -> dict:
    p = record(attrs).get(name)
    return {k: v for k, v in p.items() if k in FIELDS} if isinstance(p, dict) else {}


def proposals(attrs) -> dict:
    return {k: v for k, v in _part(attrs, "proposals").items() if isinstance(v, dict)}


def status(attrs) -> dict:
    return {k: v for k, v in _part(attrs, "status").items() if v in STATUSES}


def rejected(attrs) -> dict:
    return {k: v for k, v in _part(attrs, "rejected").items() if isinstance(v, dict)}


def pending(attrs) -> dict:
    """{field: proposal} of the answers held for approval (they never reach the field before)."""
    props, st = proposals(attrs), status(attrs)
    return {t: props[t] for t in FIELDS if st.get(t) == "held" and t in props}


def _hand_set(attrs, field) -> bool:
    derived = attrs.get("derived") if isinstance(attrs, dict) else None
    entry = derived.get(field) if isinstance(derived, dict) else None
    return isinstance(entry, dict) and entry.get("from") == "human"


def conflicts(attrs) -> list:
    return [c for c in (record(attrs).get("conflicts") or [])
            if isinstance(c, dict) and c.get("target") in FIELDS and c.get("kind") in CONFLICT_KINDS]


def text_dispute(attrs, field):
    """The open D6 dispute (photos vs description) on ``field``, or None."""
    for c in conflicts(attrs):
        if c.get("target") == field and c.get("kind") == "text":
            return c
    return None


def open_conflicts(attrs) -> list:
    """One open photo conflict per field, skipping fields a person set by hand (I7)."""
    seen, out = set(), []
    for c in conflicts(attrs):
        t = c.get("target")
        if t in seen or _hand_set(attrs, t):
            continue
        seen.add(t)
        out.append(c)
    return out


def disputed_fields(attrs) -> set:
    """Fields a D6 dispute left unknown (the deal-breaker line names them)."""
    return {c["target"] for c in open_conflicts(attrs) if c.get("kind") == "text"}


def show(field, value) -> str:
    return _ne.show_value(value, field)


def conflict_message(c) -> str:
    t = c.get("target")
    label = _ne.TARGET_LABELS.get(t, t)
    if c.get("kind") == "text":
        return ("Disputed %s: the photos say %s, the description says %s — left unknown until you settle it."
                % (label, show(t, c.get("photos")), show(t, c.get("kept"))))
    return ("Disputed %s: the photos say %s; we kept %s (%s)."
            % (label, show(t, c.get("photos")), show(t, c.get("kept")), c.get("kept_from") or "an earlier source"))


def disputed_note(c) -> str:
    """A photo conflict as a breakdown-line suffix ("disputed: the photos say …")."""
    t = c.get("target")
    if c.get("kind") == "text":
        return "disputed: the photos say %s, the description says %s" % (show(t, c.get("photos")),
                                                                         show(t, c.get("kept")))
    return "disputed: the photos say %s; we kept %s (%s)" % (show(t, c.get("photos")), show(t, c.get("kept")),
                                                            c.get("kept_from") or "an earlier source")


def photo_conflict_flags(attrs) -> list:
    """Zero-weight warnings, one per open photo conflict (the scorer appends them; I2)."""
    return [{"level": "warn", "code": FLAG_PREFIX + c["target"], "message": conflict_message(c),
             "verify_hint": PANEL_HINT}
            for c in open_conflicts(attrs)]


def entry_cue(entry) -> str:
    """The first visual cue of a photo-filled value's provenance entry ('' if none)."""
    cues = entry.get("cues") if isinstance(entry, dict) else None
    return str(cues[0]).strip() if isinstance(cues, list) and cues and str(cues[0]).strip() else ""


def make_entry(field, proposal, rec, when, supersedes=None) -> dict:
    """The provenance entry of a value the photos write (``attributes.derived[field]``)."""
    return {"from": SOURCE, "value": proposal.get("value"), "reason": proposal.get("reason"),
            "media_ids": list(proposal.get("media_ids") or []),
            "media_vision_ids": list(proposal.get("media_vision_ids") or []),
            "cues": list(proposal.get("cues") or []), "engine": rec.get("engine"),
            "engine_version": rec.get("engine_version"), "model": rec.get("model"),
            "read_at": rec.get("read_at"), "at": when, "supersedes": supersedes}


# --- a hand-set value closes the photo items of its field; Undo reopens them ------------------ #
def close_for_hand(attrs_out, field):
    """A person sets ``field`` by hand (G18's facts panel, or approving a photo answer, D20): its photo
    conflicts close and its status becomes ``locked``. Returns what Undo needs to reopen them (or
    None when the photos said nothing about it). Mutates ``attrs_out[KEY]`` (a copy)."""
    rec = record(attrs_out)
    if not rec or field not in FIELDS:
        return None
    rec = dict(rec)
    closed = [c for c in (rec.get("conflicts") or []) if isinstance(c, dict) and c.get("target") == field]
    st = dict(rec.get("status") or {}) if isinstance(rec.get("status"), dict) else {}
    prior = {"status": st.get(field), "conflicts": closed}
    if prior["status"] is None and not closed:
        return None
    rec["conflicts"] = [c for c in (rec.get("conflicts") or []) if not (isinstance(c, dict)
                                                                       and c.get("target") == field)]
    st[field] = "locked"
    rec["status"] = st
    attrs_out[KEY] = rec
    return prior


def reopen_after_undo(attrs_out, field, prior):
    """Undo of a hand-set value: the photo status and conflicts it closed come back."""
    rec = record(attrs_out)
    if not rec or not isinstance(prior, dict):
        return
    rec = dict(rec)
    st = dict(rec.get("status") or {}) if isinstance(rec.get("status"), dict) else {}
    if prior.get("status") is None:
        st.pop(field, None)
    else:
        st[field] = prior["status"]
    have = [c for c in (rec.get("conflicts") or []) if isinstance(c, dict)]
    keys = {(c.get("target"), c.get("kind")) for c in have}
    have += [c for c in prior.get("conflicts") or []
             if isinstance(c, dict) and (c.get("target"), c.get("kind")) not in keys]
    rec["status"], rec["conflicts"] = st, have
    attrs_out[KEY] = rec
