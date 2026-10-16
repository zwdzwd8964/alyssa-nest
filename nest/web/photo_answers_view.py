"""G20 §3.7 — "What the photos answer": the review panel on the listing page (Full view).

A VIEW builder (nothing here writes, nothing here reads a photo or calls a provider): it turns the
record ``attributes['photo_evidence']`` (written by ``data_foundation.apply_photo_evidence``) and the
provenance slot into one row per field the photos say something about — the photos' answer, what
was done with it (in honest, specific words), why, the photos it rests on (thumbnails from this
page's own gallery), their cues, any photo pointing the other way, and the controls a person has:

- **Approve** (D20) = setting the field by hand to the photos' answer, exactly like G18's Approve: it
  becomes a ``from: 'human'`` value that counts in the score, and Undo puts the earlier value back;
- **Reject** = this answer is not used (a value it filled is taken back; never the opposite value);
- **Undo rejection** / **Undo approval** — compare-and-swaps on the entry's time.

The controls post to ``POST /listings/{id}/photo-answers`` (``nest/web/app.py``). Facts only: no
opinion, no appeal (layer 3 is a later generation).
"""
from __future__ import annotations

from .. import data_foundation as df
from ..enrichment import note_evidence as ne
from ..enrichment import photo_evidence as pe

# What the writer did with an answer, as a person reads it (pe.STATUSES). ``{date}`` / ``{kept_from}``
# are filled per row. Every word is about what the SCORE uses, never a promise about the apartment.
STATUS_WORDS = {
    "filled": "used — from the photos",
    "held": "waiting for your approval — not used yet",
    "corroborated": "matches the description",
    "agrees": "matches the value we already had",
    "compatible": "compatible with the value we already had, which is kept",
    "disputed": ("the photos and the description disagree — left unknown until you approve one side "
                 "(the description's side is under 'What we read')"),
    "kept": "another source is kept ({kept_from})",
    "rejected": "rejected by you on {date} — not used",
}
HELD_ELEVATOR = "an elevator on a high or unknown floor needs your approval"
LOCKED_PHOTOS = "approved by you on {date} — set by hand from the photos' answer; it counts in the score"
LOCKED_OTHER = "set by hand on {date} — the photos' answer is not used"
NO_STATUS = "not used"
DISAGREE = "the photos disagree with each other — no answer"
# Where a value a held answer would replace came from (``record.against[field].from``).
FROM_WORDS = {df.TEXT_SOURCE: "from the description", "amenities": "from the amenity list",
              df.STRUCTURED_SOURCE: "from the listing page", "transit_proximity": "from StreetEasy's station list",
              df.MTA_SOURCE: "est. from map distance", df.HUMAN_SOURCE: "set by hand"}
EMPTY = ("No photo answers are recorded for this listing yet (its photos have not been read for these "
         "questions, or what was read has not been applied).")
# A record the panel cannot show (a malformed or foreign shape): the page still renders, and says so.
UNREADABLE = ("This listing's photo answers could not be shown here: their stored record is not in a shape "
              "this page reads. A field they filled keeps its value.")
# A row's short badge (``row['status']``: a writer status, or 'disagree' / 'none').
BADGES = {"filled": "used", "held": "waiting for you", "corroborated": "matches", "agrees": "matches",
          "compatible": "compatible", "disputed": "disputed", "kept": "not used", "locked": "set by hand",
          "rejected": "rejected", "disagree": "no answer", "none": "not used"}
# Badges that ask for attention (the template greys the rest).
ATTENTION = frozenset({"held", "disputed", "disagree"})
# The same statuses as the maker page counts them (``/develop/photo-answers``).
SUMMARY_WORDS = {
    "filled": "the photos' answer fills the field",
    "held": "waits for a person's approval — not used yet",
    "corroborated": "matches the description",
    "agrees": "matches the value already held",
    "compatible": "compatible with the value held, which is kept",
    "disputed": "photos and description disagree — left unknown until someone approves a side",
    "kept": "a stronger source is kept; the disagreement is shown",
    "locked": "set by hand (approved from the photos, or set elsewhere)",
    "rejected": "rejected by a person — not used",
}


def _date(at) -> str:
    return str(at or "")[:10]


def _safe_href(url):
    """A link target for a thumbnail: this app's media path or an http(s) url, else None (a
    captured url is page data — never a ``javascript:`` link)."""
    u = str(url or "").strip()
    if u.startswith("/media/") or u.lower().startswith(("https://", "http://")):
        return u
    return None


def _gallery(photos) -> dict:
    """{media_id: {media_id, src, fallback, href, n}} for the page's gallery (n = its position)."""
    out = {}
    for i, ph in enumerate(photos or []):
        mid = ph.get("media_id") if isinstance(ph, dict) else None
        if mid is None:
            continue
        src = ph.get("local") or ph.get("url")
        if not src:
            continue
        out[mid] = {"media_id": mid, "src": src, "fallback": ph.get("url") or src,
                    "href": _safe_href(ph.get("url")) or _safe_href(ph.get("local")), "n": i + 1}
    return out


def _ids(ids) -> list:
    """Cited media ids, accepted only as a list (or tuple) of ints / strings; anything else is none."""
    if not isinstance(ids, (list, tuple)):
        return []
    return [m for m in ids if isinstance(m, (int, str)) and not isinstance(m, bool)]


def _cited(ids, gallery) -> tuple:
    """(thumbnails of the cited photos found in the gallery, how many cited ids are not in it)."""
    seen, out, missing = set(), [], 0
    for mid in _ids(ids):
        if mid in seen:
            continue
        seen.add(mid)
        if mid in gallery:
            out.append(gallery[mid])
        else:
            missing += 1
    return out, missing


def _cues(items) -> list:
    """Visual cues, accepted only as a list (or tuple): a bare string is not split into letters."""
    out = []
    if not isinstance(items, (list, tuple)):
        return out
    for c in items:
        c = str(c or "").strip()
        if c and c not in out:
            out.append(c)
    return out


def _from_words(src) -> str:
    if src is None:
        return "source not recorded"
    return FROM_WORDS.get(src, "from " + str(src).replace("_", " "))


def _photo_human(attrs, field):
    """The provenance entry of a value set by hand FROM the photos' answer (D20), or None."""
    entry = df.provenance(attrs, field)
    if entry is not None and entry.get("from") == df.HUMAN_SOURCE and entry.get("via") == pe.SOURCE:
        return entry
    return None


def _row(attrs, field, prop, disagree, st, rej, against, conflict, gallery) -> dict:
    entry = df.provenance(attrs, field)
    human = entry if entry is not None and entry.get("from") == df.HUMAN_SOURCE else None
    via_photos = human is not None and human.get("via") == pe.SOURCE
    row = {"field": field, "name": ne.TARGET_LABELS.get(field, field.replace("_", " ")),
           "status": st or ("disagree" if prop is None and disagree else "none"),
           "approve": False, "reject": False, "seen": None, "unreject_at": None, "undo_at": None,
           "against": None, "conflict": None, "dissent": [], "cues": [], "rejected_note": None,
           "approved_value": None}
    if prop is not None:
        value = prop.get("value")
        ids, reason, cues = prop.get("media_ids"), prop.get("reason"), prop.get("cues")
    elif via_photos:                                   # the answer approved by hand; the photos say nothing now
        value = human.get("value")
        shown = human.get("photos") if isinstance(human.get("photos"), dict) else {}
        ids, reason, cues = shown.get("media_ids"), shown.get("reason"), shown.get("cues")
    else:                                              # the listing's own photos contradict each other
        value = None
        ids, reason, cues = disagree.get("media_ids"), disagree.get("reason"), []
    row["value"] = pe.show(field, value) if (prop is not None or via_photos) else "no answer"
    row["reason"] = str(reason or "").strip() or None
    row["photos"], row["missing"] = _cited(ids, gallery)
    row["cues"] = _cues(cues)
    dissent = (prop or {}).get("dissent")
    for d in dissent if isinstance(dissent, (list, tuple)) else []:
        if isinstance(d, dict):
            mid = d.get("media_id")
            g = gallery.get(mid) if isinstance(mid, (int, str)) else None
            row["dissent"].append({"photo": g, "cue": str(d.get("cue") or "").strip()})

    # what was done with it, in words
    if human is not None:
        row["words"] = (LOCKED_PHOTOS if via_photos else LOCKED_OTHER).format(date=_date(human.get("at")))
        row["status"] = "locked"
        if via_photos:
            if prop is not None and not df.same_value(human.get("value"), prop.get("value")):
                row["approved_value"] = pe.show(field, human.get("value"))
            if isinstance(human.get("prior"), dict) and human.get("at"):
                row["undo_at"] = human["at"]
    elif st == "rejected" and rej is not None:
        row["words"] = STATUS_WORDS["rejected"].format(date=_date(rej.get("at")))
        row["unreject_at"] = rej.get("at") or None
    elif st == "kept":
        kept_from = (conflict or {}).get("kept_from")
        row["words"] = STATUS_WORDS["kept"].format(kept_from=kept_from) if kept_from else "another source is kept"
    elif st in STATUS_WORDS:
        row["words"] = STATUS_WORDS[st]
        if st == "held" and field == "walkup_or_elevator" and value == "elevator":
            row["words"] += " — " + HELD_ELEVATOR
    elif prop is None and disagree:
        row["words"] = DISAGREE
    else:
        row["words"] = NO_STATUS
    if rej is not None and st != "rejected" and prop is not None:
        row["rejected_note"] = "You rejected an earlier answer (%s) on %s." % (pe.show(field, rej.get("value")),
                                                                               _date(rej.get("at")))
    if st == "held" and isinstance(against, dict) and not df.is_unknown(field, against.get("value")):
        row["against"] = "If approved, it replaces %s (%s)." % (pe.show(field, against.get("value")),
                                                                  _from_words(against.get("from")))
    if conflict is not None:
        row["conflict"] = pe.conflict_message(conflict)

    # the controls this row offers
    if prop is not None and human is None and st != "rejected":
        row["approve"] = row["reject"] = True
        row["seen"] = df.reading_token(prop.get("value"))
    row["badge"] = BADGES.get(row["status"], BADGES["none"])
    row["attention"] = row["status"] in ATTENTION
    return row


def panel(listing, photos) -> dict | None:
    """The "What the photos answer" panel for one listing, or None when its photos have not been read
    for these questions (the template then says so). ``photos`` is the page's gallery list
    (``[{local, url, media_id}]``); a cited photo not in it is counted, never invented."""
    attrs = getattr(listing, "attributes", None)
    attrs = attrs if isinstance(attrs, dict) else {}
    rec = pe.record(attrs)
    props, st, rej = pe.proposals(attrs), pe.status(attrs), pe.rejected(attrs)
    disagree = {k: v for k, v in (rec.get("disagree") or {}).items()
                if k in pe.FIELDS and isinstance(v, dict)} if isinstance(rec.get("disagree"), dict) else {}
    against = {k: v for k, v in (rec.get("against") or {}).items()
               if k in pe.FIELDS and isinstance(v, dict)} if isinstance(rec.get("against"), dict) else {}
    conflicts = {c.get("target"): c for c in pe.open_conflicts(attrs) if isinstance(c, dict)}
    gallery = _gallery(photos)
    rows = []
    for field in pe.FIELDS:
        if field not in props and field not in disagree and _photo_human(attrs, field) is None:
            continue
        rows.append(_row(attrs, field, props.get(field), disagree.get(field) or {}, st.get(field),
                         rej.get(field), against.get(field), conflicts.get(field), gallery))
    if not rec and not rows:
        return None
    shot = rec.get("photos") if isinstance(rec.get("photos"), dict) else {}
    try:
        analyzed = max(0, int(shot.get("analyzed") or 0))
    except (TypeError, ValueError, OverflowError):    # a malformed count is shown as none read
        analyzed = 0
    in_gallery = sum(1 for ph in photos or [] if isinstance(ph, dict) and ph.get("media_id") is not None)
    header = {"engine": rec.get("engine") or "an unrecorded method", "version": rec.get("engine_version"),
              "model": rec.get("model"), "date": _date(rec.get("read_at")), "analyzed": analyzed,
              "gallery": in_gallery, "unread": max(0, in_gallery - analyzed) if in_gallery else None}
    return {"header": header, "rows": rows,
            "held": sum(1 for r in rows if r["status"] == "held"),
            "disputed": sum(1 for r in rows if r["status"] == "disputed")}
