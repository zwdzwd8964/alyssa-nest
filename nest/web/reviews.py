"""G19 (§3.3, Q4/Q16) — a RECORD-ONLY Approve / Reject on a G18 reading that was not used.

The facts panel lists the readings of the description that were gated out ("N readings not used",
``attributes.note_evidence.rejected[]``). A verdict on one of them is an append-only
``decision_log`` event (``reading_verdict``) and nothing else: it never writes a field, a provenance
slot, ``note_evidence`` or a score — the reading was not used, and approving it does not start using
it. Undo is one more appended event (``clear``).

A reading is named by (target, by, quote, text_hash): the description it was read from is part of
its identity, so a verdict on an older text simply no longer matches once the description is read
again. Imported only by the web app's listing page and its review route.
"""
from __future__ import annotations

import hashlib
import json

from ..models import utcnow_iso

EVENT = "reading_verdict"
VERDICTS = ("approve", "reject", "clear")
_PAST = {"approve": "approved", "reject": "rejected", "clear": "cleared"}


class ReviewError(ValueError):
    """A verdict that was NOT recorded. ``key``: 'bad' (no such verdict) or 'stale' (the reading
    is not among this listing's current readings — the description was read again since)."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def identity(target, by, quote, text_hash) -> tuple:
    """The key of one reading not used, as strings (a missing quote is ""). A browser posts a line
    break in a hidden field as CRLF, so line breaks are compared as one form."""
    q = str(quote or "").replace("\r\n", "\n").replace("\r", "\n")
    return (str(target or ""), str(by or ""), q, str(text_hash or ""))


def anchor(ident) -> str:
    """The page id of that reading in the "not used" list (inside the Full-only facts panel)."""
    return "rd-" + hashlib.sha1(json.dumps(list(ident)).encode("utf-8")).hexdigest()[:12]


def _note_evidence(attrs) -> dict:
    n = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    return n if isinstance(n, dict) else {}


def current_identities(attrs) -> list:
    """[(identity, entry)] for every reading not used in the CURRENT reading of the description,
    in the panel's order."""
    ne_ = _note_evidence(attrs)
    th = ne_.get("text_hash")
    out = []
    for r in ne_.get("rejected") or []:
        if isinstance(r, dict):
            out.append((identity(r.get("target"), r.get("by"), r.get("quote"), th), r))
    return out


def record_reading_verdict(conn, listing_id, target, by, quote, text_hash, verdict) -> dict:
    """Append ONE ``reading_verdict`` event. The reading must be one of the listing's current
    readings not used (same description: same ``text_hash``). Never commits; raises
    ``ReviewError`` and writes nothing otherwise. Returns the payload plus the event ``id`` and the
    reading's page ``anchor``."""
    if verdict not in VERDICTS:
        raise ReviewError("bad", "that verdict does not fit this reading")
    row = conn.execute("SELECT attributes FROM listings WHERE id=?", (listing_id,)).fetchone()
    try:
        attrs = json.loads(row["attributes"] or "{}") if row is not None else {}
    except (TypeError, ValueError):
        attrs = {}
    want = identity(target, by, quote, text_hash)
    entry = next((e for ident, e in current_identities(attrs) if ident == want), None) if want[3] else None
    if entry is None:
        raise ReviewError("stale", "this reading is not among the current readings of the description")
    at = utcnow_iso()
    payload = {"target": want[0], "by": want[1], "quote": want[2], "text_hash": want[3], "verdict": verdict,
               "reading": {"reason": entry.get("reason") or entry.get("status") or "",
                           "value": entry.get("value"), "status": entry.get("status")},
               "at": at}
    summary = ("Reading not used ({t}, read by {b}) on listing {l} {p} by hand — recorded only; it "
               "changes no value, score or ranking.").format(t=want[0], b="the AI" if want[1] == "llm" else "rules",
                                                             l=listing_id, p=_PAST[verdict])
    cur = conn.execute("INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) "
                       "VALUES (?,?,?,?,?)",
                       (EVENT, summary, listing_id, json.dumps(payload, ensure_ascii=False, default=str), at))
    return dict(payload, id=int(cur.lastrowid), anchor=anchor(want))


def current_verdicts(conn, listing_id, text_hash) -> dict:
    """{identity: {verdict, at, date, id}} — the newest verdict per reading of THIS description
    (``clear`` removes it)."""
    out = {}
    if not text_hash:
        return out
    for row in conn.execute("SELECT id, payload, created_at FROM decision_log WHERE event_type=? "
                            "AND listing_id=? ORDER BY id", (EVENT, listing_id)).fetchall():
        try:
            p = json.loads(row["payload"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(p, dict) or p.get("verdict") not in VERDICTS or p.get("text_hash") != text_hash:
            continue
        k = identity(p.get("target"), p.get("by"), p.get("quote"), p.get("text_hash"))
        if p["verdict"] == "clear":
            out.pop(k, None)
        else:
            at = str(p.get("at") or row["created_at"] or "")
            out[k] = {"verdict": p["verdict"], "at": at, "date": at[:10], "id": row["id"]}
    return out


def annotate(conn, listing, facts) -> dict:
    """The facts panel with each reading not used carrying its review: the identity fields its form
    posts, its page anchor and its current verdict. Returns the panel (its ``rejected`` rows get a
    ``review`` key); a panel without such readings, or whose description has no hash to name them
    by, is returned as is (no control)."""
    if not facts or not facts.get("rejected"):
        return facts
    idents = current_identities(getattr(listing, "attributes", None) or {})
    # facts_view.panel lists the same entries in the same order; refuse to guess if it ever does not
    if not idents or len(idents) != len(facts["rejected"]) or not idents[0][0][3]:
        return facts
    verdicts = current_verdicts(conn, listing.id, idents[0][0][3])
    rows = []
    for row, (ident, _entry) in zip(facts["rejected"], idents):
        rows.append(dict(row, review={
            "fields": {"target": ident[0], "by": ident[1], "quote": ident[2], "text_hash": ident[3]},
            "anchor": anchor(ident), "verdict": verdicts.get(ident)}))
    return dict(facts, rejected=rows)
