"""G18 §3.12 — "What we read in the description": the facts panel on the listing page.

A VIEW builder (nothing here writes): it turns ``attributes.note_evidence`` (written by
``data_foundation.apply_note_evidence``) and the provenance slot into rows Alyssa can check:
the value read, how it was read (rule / LLM / rule+LLM), the quote trimmed around its cue, any
conflict, and a correction control (D14) — plus the readings that were rejected (collapsed),
the mined text with every quoted span highlighted (escaped), ONE status line saying how far
the reading got, and the hints for unknown breakdown rows. The correction itself is
``data_foundation.correct_fact`` / ``undo_fact_correction`` behind ``POST /listings/{id}/facts``.
"""
from __future__ import annotations

import json

from markupsafe import Markup, escape

from .. import data_foundation as df
from ..enrichment import evidence as ev
from ..enrichment import note_evidence as ne

# One status line per state (each has a template test; the first six are the spec's copy).
STATUS_COPY = {
    "no_description": "No description captured yet. Capture the listing's detail page and we will read it.",
    "non_residential": "This reads as a commercial listing (\"{quote}\"); we did not score its description.",
    "owed": "Read by rules. AI reading queued.",
    "unavailable": "Read by rules only. AI reading not available here.",
    "failed": "AI reading failed ({reason}). Rules results shown.",
    "nothing": "We read the description and found none of the facts we score.",
    "read": "Read by rules and by the AI (read with prompt v{version}{model}).",
    "not_read": "Read by rules. Not read by the AI yet.",
    "unread": "This description has not been read yet; the next pass reads it.",
}
HINT_NO_TEXT = "no description captured"
HINT_NOT_STATED = "not stated in the description"
METHOD_BADGE = {"rule": "rule", "llm": "LLM", "rule+llm": "rule+LLM"}
# facts[target].status (S4) as a person reads it.
STATUS_WORDS = {
    "applied": "used",
    "agrees": "matches what we already had",
    "kept": "kept the stored value — compatible",
    "locked": "set by hand — the description is not used",
    "no_rent": "stated in months; no rent known to turn it into dollars",
    "untyped": "could not be used",
    # G20 (D6): the photos and the description disagree; neither is used until one side is approved
    "disputed": "not used — the photos say otherwise; the field is unknown until you approve one side "
                "(see 'What the photos answer')",
    "photos": "not used — the photos hold this field (see 'What the photos answer')",
}
SUGGESTION_FROM = {"amenities": "the amenity list", "transit_proximity": "StreetEasy's station list",
                   "detail page": "a detail-page capture", "page capture": "a page capture",
                   "listing_text": "the description", "mta_stations": "the map estimate",
                   "photos": "the photos"}
DISPLAY_NAMES = {"below_grade": "Floor", "rent_stabilized_building": "Building",
                 "monthly_utility_fee": "Monthly utility fee"}
VERDICT_WORDS = {"confirm": "confirmed", "wrong": "corrected", "unknown": "marked unknown"}


money = ne.show_money


def show(target, v) -> str:
    """A stored or read value as a person reads it; money as dollars."""
    return ne.show_money(v) if ne.TARGET_KIND.get(target) in ("money", "deposit") else ne.show_value(v, target)


def highlight(text: str, spans) -> Markup:
    """The text with every quoted span wrapped in ``<mark>``; every piece is escaped (the
    description is untrusted page text)."""
    text = str(text or "")
    good = []
    for sp in spans or ():
        try:
            a, b = int(sp[0]), int(sp[1])
        except (TypeError, ValueError, IndexError):
            continue
        if 0 <= a < b <= len(text):
            good.append((a, b))
    merged = []
    for a, b in sorted(good):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    out, pos = [], 0
    for a, b in merged:
        out.append(escape(text[pos:a]))
        out.append(Markup("<mark>") + escape(text[a:b]) + Markup("</mark>"))
        pos = b
    out.append(escape(text[pos:]))
    return Markup("").join(out)


def _ne_of(listing) -> dict:
    attrs = getattr(listing, "attributes", None)
    n = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    return n if isinstance(n, dict) else {}


def _skipped_quote(skipped) -> str:
    s = str(skipped or "")
    if ":" in s:
        s = s.split(":", 1)[1]
    return s.strip().strip('"')


def status(ne_: dict, has_text: bool, llm_enabled: bool, has_facts: bool, llm_ready: bool = True) -> tuple:
    """(key, copy) — ONE line saying how far the reading of this description got. ``llm_ready``
    False = no LLM key on this Nest: a description the AI never read cannot be read here, so it
    says "not available here" rather than "not read yet" (a cached reading still says "read")."""
    if not has_text:
        return "no_description", STATUS_COPY["no_description"]
    if not ne_:
        return "unread", STATUS_COPY["unread"]
    if ne_.get("skipped"):
        return "non_residential", STATUS_COPY["non_residential"].format(quote=_skipped_quote(ne_["skipped"]))
    llm = ne_.get("llm") if isinstance(ne_.get("llm"), dict) else {}
    st = llm.get("status")
    if not llm_enabled or st == "unavailable" or (not llm_ready and st in (None, "not_read")):
        return "unavailable", STATUS_COPY["unavailable"]
    if st == "owed":
        return "owed", STATUS_COPY["owed"]
    if st == "failed":
        return "failed", STATUS_COPY["failed"].format(reason=llm.get("error") or "unknown error")
    if not has_facts:
        return "nothing", STATUS_COPY["nothing"]
    if st == "read":
        model = f", {llm['model']}" if llm.get("model") else ""
        return "read", STATUS_COPY["read"].format(version=llm.get("prompt_version") or ne.PROMPT_VERSION,
                                                  model=model)
    return "not_read", STATUS_COPY["not_read"]


def weight_change_counts(conn, listing_id, text_hash) -> dict:
    """{field: N} — the weight changes (feedback nudges) that read a value from THIS text."""
    out = {}
    if not text_hash:
        return out
    for (raw,) in conn.execute("SELECT payload FROM decision_log WHERE event_type = 'weight_change' "
                               "AND listing_id = ?", (listing_id,)).fetchall():
        try:
            p = json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        prov = p.get("provenance") if isinstance(p, dict) else None
        if isinstance(prov, dict) and prov.get("from") == df.TEXT_SOURCE and prov.get("text_hash") == text_hash:
            out[p.get("field")] = out.get(p.get("field"), 0) + 1
    return out


def _human(listing, target):
    """The hand-set entry of ``target`` as the panel shows it (with its Undo), or None."""
    entry = df.provenance(getattr(listing, "attributes", None), target)
    if entry is None or entry.get("from") != df.HUMAN_SOURCE:
        return None
    verdict = VERDICT_WORDS.get(entry.get("verdict"), "")
    if entry.get("verdict") == df.PAIRED_VERDICT:          # V4-3: it followed its fee partner
        pair = ne.TARGET_LABELS.get(entry.get("paired_with"), "fee")
        verdict = f"to match the {pair} set by hand; Undo restores both"
    return {"at": entry.get("at") or "", "date": str(entry.get("at") or "")[:10],
            "value": show(target, entry.get("value")), "verdict": verdict,
            "undoable": isinstance(entry.get("prior"), dict)}


def _suggestions(attrs, target) -> list:
    out = []
    for s in (attrs.get(df.SUGGESTIONS_KEY) or []) if isinstance(attrs, dict) else []:
        if isinstance(s, dict) and s.get("field") == target:
            out.append({"seen": show(target, s.get("seen")), "date": str(s.get("seen_at") or "")[:10],
                        "from": SUGGESTION_FROM.get(s.get("from"), s.get("from") or "another source")})
    return out


def _conflict_for(ne_, target):
    for c in ne_.get("conflicts") or []:
        if isinstance(c, dict) and c.get("target") == target:
            return c
    return None


def _status_text(target, f, listing, conflict):
    st = f.get("status")
    if st == "conflict" or (conflict is not None and st not in ("locked",)):
        return ne.conflict_message(conflict) if conflict else (f.get("conflict") or "disputed")
    if st == "outranked":
        cur = ev.stored(listing, target)
        e = ev.evidence(listing, target)
        how = "map estimate" if e and e["kind"] == ev.MAP else "station-distance estimate"
        said = f"listing says {show(target, f.get('value'))} min"
        return f"{said} · {how} {show(target, cur)} min (the distance is used)" if cur is not None else said
    if st == "kept":
        return f"kept the stored value ({show(target, ev.stored(listing, target))}) — compatible"
    return STATUS_WORDS.get(st, "")


def _value_text(target, f):
    if f.get("outcome") == "conflict" and f.get("value") is None:
        return f.get("conflict") or "the readings disagree"
    text = show(target, f.get("value"))
    if f.get("stored_as") is not None:
        text += f" ({show(target, f['stored_as'])})"
    return text


def panel(conn, listing, llm_ready: bool = True) -> dict:
    """The facts panel for one listing. ``conn`` reads the dataset settings and the decision log;
    ``llm_ready`` says whether this Nest has an LLM key (see ``status``)."""
    attrs = getattr(listing, "attributes", None) or {}
    ne_ = _ne_of(listing)
    text = ne_.get("text") if isinstance(ne_.get("text"), str) else ""
    if not text.strip():
        notes = getattr(listing, "notes", "") or ""
        text = notes if ne.source_excluded(getattr(listing, "source", None), notes) is None else ""
    has_text = bool(text.strip())
    facts = ne_.get("facts") if isinstance(ne_.get("facts"), dict) else {}
    try:
        llm_enabled = df.note_llm_enabled(conn)
    except Exception:
        llm_enabled = True
    key, line = status(ne_, has_text, llm_enabled, bool(facts), llm_ready)
    rent = getattr(listing, "rent", None)
    rent = float(rent) if isinstance(rent, (int, float)) and not isinstance(rent, bool) and rent > 0 else None
    try:
        counts = weight_change_counts(conn, listing.id, ne_.get("text_hash"))
    except Exception:
        counts = {}

    rows, spans = [], []
    for t in ne.TARGETS:
        f = facts.get(t)
        human = _human(listing, t)
        if not isinstance(f, dict) and human is None:
            continue
        row = {"target": t, "name": ne.TARGET_LABELS.get(t, t), "kind": ne.TARGET_KIND.get(t),
               "human": human, "suggestions": _suggestions(attrs, t), "weight_changes": counts.get(t, 0),
               "fact": isinstance(f, dict)}
        if isinstance(f, dict):
            conflict = _conflict_for(ne_, t)
            reading = df.fact_reading(attrs, t, rent)
            spans.extend(f.get("spans") or ([f["span"]] if f.get("span") else []))
            row.update({
                "value": _value_text(t, f), "method": METHOD_BADGE.get(f.get("method"), f.get("method")),
                # the stored badge was written when the row was read; "pending" cannot come true
                # on a Nest that cannot read it, so it shows as the status line says
                "badge": ("LLM unavailable" if key == "unavailable" and f.get("badge") == "LLM pending"
                          else f.get("badge")),
                "quote": ev.trim_quote(f.get("quote"), f.get("span"), f.get("cue")),
                "label": f.get("label"), "inferred": bool(f.get("inferred")),
                "state": "conflict" if (conflict is not None or f.get("status") == "conflict") and human is None
                else (f.get("status") or ""),
                "status_text": _status_text(t, f, listing, conflict) if human is None else STATUS_WORDS["locked"],
                "reading": show(t, reading), "token": df.reading_token(reading),
                "can_confirm": not df.is_unknown(t, reading),
                "can_reverse": isinstance(reading, bool),
                "choices": [{"value": v, "label": show(t, v)}
                            for v in ne.CATEGORY_VALUES.get(t, ()) if v != reading],
                "numeric": ne.TARGET_KIND.get(t) in ("int", "money", "deposit"),
            })
        else:
            row.update({"value": show(t, ev.stored(listing, t)), "state": "locked",
                        "status_text": STATUS_WORDS["locked"]})
        rows.append(row)

    display = []
    for d in ne_.get("display") or []:
        if not isinstance(d, dict):
            continue
        tgt = d.get("target")
        spans.extend(d.get("spans") or ([d["span"]] if d.get("span") else []))
        v = d.get("value")
        val = d.get("label") or (money(v) + " a month, not in the rent"
                                 if tgt == "monthly_utility_fee" and isinstance(v, (int, float))
                                 and not isinstance(v, bool) else ne.show_value(v))
        display.append({"name": DISPLAY_NAMES.get(tgt, str(tgt).replace("_", " ")), "value": val,
                        "quote": ev.trim_quote(d.get("quote"), d.get("span"), d.get("cue"))})
    rejected = []
    for r in ne_.get("rejected") or []:
        if isinstance(r, dict):
            rejected.append({"name": ne.TARGET_LABELS.get(r.get("target"), str(r.get("target")).replace("_", " ")),
                             "by": "AI" if r.get("by") == "llm" else "rules",
                             "reason": r.get("reason") or r.get("status") or "",
                             "quote": ev.trim_quote(r.get("quote"), width=120)})
    captured = str(ne_.get("captured_at") or "")[:10] if ne_.get("text") else ""
    return {"has_text": has_text, "text": text, "text_html": highlight(text, spans) if has_text else "",
            "captured": captured, "status_key": key, "status": line, "rows": rows, "display": display,
            "rejected": rejected, "skipped": bool(ne_.get("skipped")), "read": bool(ne_),
            "other_unit": ne_.get("other_unit")}


def unknown_hints(listing, score, prefs: dict, facts_panel: dict) -> dict:
    """{preference key: hint} for UNKNOWN breakdown rows whose fields the description could
    state: "no description captured" or "not stated in the description". A row already
    explained (a disputed or hand-set field, a skipped commercial ad) gets none."""
    out = {}
    ne_ = _ne_of(listing)
    facts = ne_.get("facts") if isinstance(ne_.get("facts"), dict) else {}
    attrs = getattr(listing, "attributes", None) or {}
    for d in (score.breakdown if score else []):
        if d.get("state") != "unknown":
            continue
        fields = ev.pref_fields(prefs.get(d.get("key"))) if prefs.get(d.get("key")) else ()
        if not fields or not all(f in ne.TARGETS for f in fields):
            continue
        if any(ev.open_conflict(listing, f) or df.human_locked(attrs, f) for f in fields):
            continue
        if not facts_panel.get("has_text"):
            out[d.get("key")] = HINT_NO_TEXT
            continue
        if facts_panel.get("skipped") or not facts_panel.get("read"):
            continue
        missing = [f for f in fields if df.is_unknown(f, ev.stored(listing, f))]
        if missing and all(f not in facts for f in missing):
            out[d.get("key")] = HINT_NOT_STATED
    return out
