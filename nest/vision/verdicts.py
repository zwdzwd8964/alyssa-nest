"""G19 (§3.3, Q1/Q2/Q14/Q16) — the reviewer's Approve / Reject on a photo reading or a photo note.

A verdict is an append-only ``decision_log`` event (``vision_verdict``) written BESIDE the model's
reading: the ``media_vision`` row is never touched, never deleted, and stays on the page (I6). Undo
is one more appended event (``clear``). The current state of a reading is its newest event; a
verdict on a row that is no longer the newest reading of its photo (the photo was re-analysed since)
is stale and ignored — the same idea as G18's ``seen`` token.

The red line (INV-1/INV-2): this module is imported ONLY by the web app's listing page and its
review route. Nothing here writes ``listings.attributes`` or any score, and neither the scorer, the
recommender nor the surfaces that feed Top Picks / ``/welcome`` / the cards ever import it — so a
verdict changes what the DETAIL page shows (``apply_verdicts``) and nothing else, anywhere.
"""
from __future__ import annotations

import json
import re

from ..models import utcnow_iso
from . import present, store

EVENT = "vision_verdict"
VERDICTS = ("approve", "reject", "clear")
UNITS = ("photo", "note")
_PAST = {"approve": "approved", "reject": "rejected", "clear": "cleared"}
_ALL = 10 ** 6                       # no cap: every gated note of one photo


class VerdictError(ValueError):
    """A verdict that was NOT recorded. ``key``: 'bad' (it does not fit this reading), 'gone' (no
    such reading on this listing) or 'stale' (the photo was re-analysed since the page loaded)."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def photo_anchor(mv_id) -> str:
    """The page id of a photo reading's card (inside the Full-only "What each photo shows")."""
    return "vr-{}".format(int(mv_id))


def note_anchor(mv_id, note_key) -> str:
    """The page id of a photo note (its shown occurrence)."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(note_key or "").lower()).strip("-") or "note"
    return "vn-{}-{}".format(int(mv_id), slug)


def _rows(conn, listing_id):
    """The listing's production-engine readings, oldest first, each with its row id (``mv_id``)."""
    out = []
    for row in conn.execute("SELECT * FROM media_vision WHERE listing_id=? AND engine=? ORDER BY id",
                            (listing_id, present.ENGINE)).fetchall():
        r = store.row_to_result(row)
        r["mv_id"] = row["id"]
        out.append(r)
    return out


def _newest(rows) -> dict:
    """{media_id: reading} — the newest row per photo, i.e. the reading the page shows (the same
    collapse as ``present.listing_view``, in the same order)."""
    latest = {}
    for r in rows:
        latest[r.get("media_id")] = r
    return latest


def _note_keys(reading) -> list:
    """The notes one reading surfaces, gated and normalised exactly as the page shows them."""
    return present._photo_notes([reading], cap=_ALL)["items"]


def record_verdict(conn, listing_id, media_vision_id, unit, note_key, verdict) -> dict:
    """Append ONE ``vision_verdict`` event for a photo reading (``unit='photo'``) or one of its notes
    (``unit='note'``, ``note_key`` = the note as the page names it). ``verdict`` is approve, reject
    or clear (Undo). The row must be this listing's production-engine reading AND still the newest
    reading of its photo. Never commits; raises ``VerdictError`` and writes nothing otherwise.
    Returns the payload plus the event ``id`` and the page ``anchor`` of the item."""
    if verdict not in VERDICTS or unit not in UNITS:
        raise VerdictError("bad", "that verdict does not fit this reading")
    try:
        mv = int(media_vision_id)
    except (TypeError, ValueError):
        raise VerdictError("bad", "no reading named") from None
    row = conn.execute("SELECT * FROM media_vision WHERE id=?", (mv,)).fetchone()
    if row is None or row["listing_id"] != listing_id or row["engine"] != present.ENGINE:
        raise VerdictError("gone", "that reading does not belong to this listing")
    newest = conn.execute("SELECT MAX(id) FROM media_vision WHERE listing_id=? AND engine=? AND media_id=?",
                          (listing_id, present.ENGINE, row["media_id"])).fetchone()[0]
    if newest != mv:
        raise VerdictError("stale", "this photo was read again since the page was loaded")
    r = store.row_to_result(row)
    if r.get("parse_status") != "analyzed":
        raise VerdictError("bad", "this photo could not be read, so there is no reading to judge")
    key = str(note_key or "").strip()
    if unit == "photo":
        if key:
            raise VerdictError("bad", "a photo reading takes no note")
        reading = {"room_type": r.get("room_type") or "", "caption": r.get("caption") or ""}
        anchor = photo_anchor(mv)
        what = "Photo reading"
    else:
        note = next((n for n in _note_keys(r) if n["text"] == key), None)
        if note is None:
            raise VerdictError("bad", "this photo has no such note")
        reading = {"text": note["text"], "observed": note["observed"], "cue": note["cue"],
                   "room_type": r.get("room_type") or ""}
        anchor = note_anchor(mv, key)
        what = 'Photo note "{}"'.format(key)
    at = utcnow_iso()
    payload = {"media_id": r.get("media_id"), "media_vision_id": mv, "engine": r.get("engine"),
               "model": r.get("model"), "unit": unit, "note_key": key, "verdict": verdict,
               "reading": reading, "at": at}
    summary = ("{w} on listing {l} {p} by hand (photo {m}, reading {mv}) — recorded only; no score "
               "or ranking reads it.").format(w=what, l=listing_id, p=_PAST[verdict], m=r.get("media_id"), mv=mv)
    cur = conn.execute("INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) "
                       "VALUES (?,?,?,?,?)",
                       (EVENT, summary, listing_id, json.dumps(payload, ensure_ascii=False), at))
    return dict(payload, id=int(cur.lastrowid), anchor=anchor)


def current_verdicts(conn, listing_id, newest=None) -> dict:
    """{(media_vision_id, unit, note_key): {verdict, at, date, id}} — the newest verdict per
    reading (``clear`` removes it), kept only for rows that are still the newest reading of their
    photo; ``newest`` is that set of row ids (worked out here when not given)."""
    if newest is None:
        newest = {r["mv_id"] for r in _newest(_rows(conn, listing_id)).values()}
    out = {}
    for row in conn.execute("SELECT id, payload, created_at FROM decision_log WHERE event_type=? "
                            "AND listing_id=? ORDER BY id", (EVENT, listing_id)).fetchall():
        try:
            p = json.loads(row["payload"] or "{}")
            mv = int(p.get("media_vision_id"))
        except (TypeError, ValueError, AttributeError):
            continue
        unit, verdict = p.get("unit"), p.get("verdict")
        if unit not in UNITS or verdict not in VERDICTS:
            continue
        k = (mv, unit, str(p.get("note_key") or ""))
        if verdict == "clear":
            out.pop(k, None)
        else:
            at = str(p.get("at") or row["created_at"] or "")
            out[k] = {"verdict": verdict, "at": at, "date": at[:10], "id": row["id"]}
    return {k: v for k, v in out.items() if k[0] in newest}


def _summary(kept, view) -> dict:
    """The coverage summary's room lines and marker, recomputed from the readings the reviewer did
    not reject. A rejected reading still counts as a photo we READ (the provenance line and its
    numbers stand); only its room label is set aside — like an unlabelled photo. Mirrors the gate
    and copy of ``present.listing_view`` (a test keeps the two equal when nothing is rejected)."""
    n_analyzed = view.get("analyzed") or 0
    available = view.get("available") or 0
    covered = {(r.get("room_type") or "") for r in kept}
    shown = [r for r in present.INTERIOR if r in covered]
    gaps = [g for g in present.CORE if g not in covered]
    other_ct = sum(1 for r in kept if (r.get("room_type") or "") == "other")
    other_share = other_ct / n_analyzed if n_analyzed else 0.0
    marker = None
    if (view.get("dropped") == 0 and (view.get("raw_only") or 0) <= n_analyzed / 3
            and n_analyzed >= present.MARKER_MIN_ANALYZED and available >= present.MARKER_MIN_AVAILABLE
            and other_share < present.MARKER_OTHER_CAP and len(shown) <= present.MARKER_MAX_ROOMS):
        if shown:
            full = ("Across the {a} gallery photos, we could clearly place only one room inside the "
                    "unit (the {r}) — you're seeing less of the actual apartment than usual. Every "
                    "photo is above; read each caption to judge for yourself."
                    ).format(a=available, r=present._humanize(shown[0]))
            compact = "We could place only one room inside (the {r}) across {a} photos.".format(
                r=present._humanize(shown[0]), a=available)
        else:
            full = ("Across the {a} gallery photos, we couldn't clearly place a single room inside the "
                    "unit — you're seeing less of the actual apartment than usual. Every photo is "
                    "above; read each caption to judge for yourself.").format(a=available)
            compact = "We couldn't clearly place any room inside across {a} photos.".format(a=available)
        marker = {"distinct_rooms": len(shown), "available": available, "full": full, "compact": compact}
    return {"rooms_shown": [present._humanize(r) for r in shown], "rooms_shown_raw": shown,
            "gaps": [present._humanize(g) for g in gaps], "has_gaps": bool(gaps), "marker": marker}


def simple_hint(view):
    """G19 (Q20): the one line the Simple view shows under the gallery, so a note from our photo
    read (virtual staging, a water stain) is never silently hidden (I2): how many notes the
    reviewer has not rejected, and one example — an observed note first. ``view`` is this page's
    ``apply_verdicts`` copy. None when there is no note to point at. Display only."""
    notes = (view or {}).get("notes")
    if not isinstance(notes, dict):
        return None
    every = list(notes.get("items") or []) + list(notes.get("more_items") or [])
    live = [n for n in every if ((n.get("verdict") or {}).get("verdict")) != "reject"]
    if not live:
        return None
    example = next((n for n in live if n.get("observed")), live[0])
    return {"count": len(live), "example": example.get("text") or ""}


def apply_verdicts(conn, listing, view):
    """The DETAIL PAGE's copy of ``present.listing_view(...)`` with the reviewer's verdicts on it:
    each photo reading and each note gets its row id, page anchor and current verdict — the notes
    past the page's cap too (``notes['more_items']``, so every note can be judged) — and the
    coverage summary leaves out rejected photo readings (``rejected_by_you`` counts them). Returns a
    NEW dict — the view passed in is not changed — and nothing else on any page reads it."""
    if not view:
        return view
    latest = _newest(_rows(conn, listing.id))
    verdicts = current_verdicts(conn, listing.id, {r["mv_id"] for r in latest.values()})
    out = dict(view)

    photos = {}
    for mid, label in (view.get("photo_vision") or {}).items():
        lab = dict(label)
        r = latest.get(mid)
        readable = r is not None and not label.get("unreadable")
        lab["mv_id"] = r["mv_id"] if readable else None
        lab["anchor"] = photo_anchor(r["mv_id"]) if readable else ""
        lab["verdict"] = verdicts.get((r["mv_id"], "photo", "")) if readable else None
        photos[mid] = lab
    out["photo_vision"] = photos

    analyzed = [r for r in latest.values() if r.get("parse_status") == "analyzed"]
    shown_on = {}                    # note -> the row of its occurrence on the page (the first, as deduped)
    for r in analyzed:
        for n in _note_keys(r):
            shown_on.setdefault(n["text"], r["mv_id"])

    def _keyed(n):                   # one note with its row, page anchor and current verdict
        it = dict(n)
        mv = shown_on.get(n.get("text"))
        it["key"] = n.get("text") or ""
        it["mv_id"] = mv
        it["anchor"] = note_anchor(mv, it["key"]) if mv else ""
        it["verdict"] = verdicts.get((mv, "note", it["key"])) if mv else None
        return it

    notes = view.get("notes")
    if isinstance(notes, dict):
        items = [_keyed(n) for n in notes.get("items") or []]
        # S6 (Q2): the notes past the page's first few are judged too — the same deduped list,
        # uncapped, in the same order; the page folds them away under "+N more notes"
        shown = {it["key"] for it in items}
        more = [_keyed(n) for n in present._photo_notes(analyzed, cap=_ALL)["items"] if n["text"] not in shown]
        out["notes"] = dict(notes, items=items, more_items=more)

    rejected = {r["mv_id"] for r in analyzed
                if (verdicts.get((r["mv_id"], "photo", "")) or {}).get("verdict") == "reject"}
    out["rejected_by_you"] = len(rejected)
    if rejected:
        out.update(_summary([r for r in analyzed if r["mv_id"] not in rejected], view))
    return out
