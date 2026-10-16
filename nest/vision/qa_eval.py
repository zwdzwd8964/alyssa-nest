"""G20 §3.10–§3.11 — scoring the tournament: each questionnaire sub-method against the gold set,
against the values the listings already know, and against its own bill.

Read-only and $0: it reads ``media_vision``, ``listing_media``, ``listings`` and ``api_usage`` and calls
nothing. The gold set lives locally (``data_test/g20/``, never committed); its label format is the
committed codebook ``tests/fixtures/g20_photo_codebook.md``.

Metrics, per engine (the §4 gate comes first: a method that breaks a §0 rule is unfit whatever these
numbers say — that is the honesty review, not a number here). Every rate is printed beside its
denominator, and coverage is its own column, so an engine whose calls failed is never silently scored on
an easier subset:

- ``pilot_read`` — pilot gallery photos with an analyzed reading, of all pilot gallery photos.
- ``gold read`` — gold photos read; the rates below are over those.
- ``class_accuracy`` — the photo class matches the gold class (the triage the laundry cases failed).
- ``focus_class_ok`` — the same, on the focus photos (the seven laundry disagreements of §1).
- ``present_precision`` — of the engine's ``present`` answers on fill-relevant questions, the share the
  gold confirms. **The headline number: a false ``present`` would fill a field.**
- ``present_recall`` — of the gold's ``present`` answers, the share the engine found.
- ``unsupported_absent`` — ``absent`` answers the gold does not hold (each one would be a held "no").
- ``answer_accuracy`` — answers on questions the gold answers, exact match (skipped questions excluded;
  on a room-disputed photo only the questions both labellers answered count).
- listing level, FILLS and HOLDS kept apart: fills, fills on an unknown field, and how many fills /
  holds agree with an already-known value (laundry ``in_building`` beside a known ``in_unit`` is
  compatible: a building can have both).
- cost: calls and estimated dollars from ``api_usage`` (purpose ``vision:<engine>…``, this model, the
  pilot listings).
"""
from __future__ import annotations

import json
from pathlib import Path

from . import questionnaire as qa
from .answers import aggregate as answers_aggregate
from .store import readable_gallery, row_to_result

KNOWN_ATTR_FIELDS = ("dishwasher", "good_light", "has_bedroom_window", "ground_floor_busy_street")
KNOWN_COL_FIELDS = ("laundry", "walkup_or_elevator")
# (known, photos) pairs that do not contradict each other.
COMPATIBLE = {("laundry", "in_unit", "in_building")}
TEXT_ONLY_MARK = "read from the Ledger evidence, not the photo"
ROOM_ONLY_DEMOTION = ": room not confirmed"


def load_jsonl(path):
    out = []
    p = Path(path)
    if not p.is_file():
        return out
    with open(p, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_gold(path):
    """{media_id: {"photo_class", "room", "answers", "skip", "room_disputed"}} from an adjudicated label
    file. ``skip`` lists the questions the labellers could not settle; ``room_disputed`` marks a photo
    whose room type the labellers did not agree on (only the questions both answered are scored)."""
    gold = {}
    for g in load_jsonl(path):
        room = g.get("room") or ""
        skip = set(g.get("skip") or [])
        gold[int(g["media_id"])] = {"photo_class": g.get("photo_class") or "unclear",
                                    "room": "" if room == qa.NO_ROOM else room,
                                    "answers": dict(g.get("answers") or {}),
                                    "skip": skip - {"room", "photo_class"},
                                    # skipping the room (or the class) is a disputed room: only shared answers count
                                    "room_disputed": bool(g.get("room_disputed")) or bool(skip & {"room", "photo_class"})}
    return gold


def _in(column, ids):
    ids = sorted(set(int(i) for i in ids)) or [-1]
    return " AND %s IN (%s)" % (column, ",".join("?" * len(ids))), ids


def latest_results(conn, engine, media_ids=None, listing_ids=None, model=None, engine_version=None):
    """{media_id: normalized result} — the newest row per photo for this engine (and model, and engine
    version: a reading from an older version of the entrant is not the entrant being scored)."""
    sql, args = "SELECT * FROM media_vision WHERE engine=?", [engine]
    if model:
        sql += " AND model=?"
        args.append(model)
    if engine_version is not None:
        sql += " AND engine_version=?"
        args.append(str(engine_version))
    if media_ids is not None:
        s, a = _in("media_id", media_ids)
        sql, args = sql + s, args + a
    if listing_ids is not None:
        s, a = _in("listing_id", listing_ids)
        sql, args = sql + s, args + a
    out = {}
    for row in conn.execute(sql + " ORDER BY id", args).fetchall():
        res = row_to_result(row)
        res["listing_id"] = row["listing_id"]
        out[row["media_id"]] = res
    return out


def _ratio(a, b):
    return round(a / b, 3) if b else None


def score_gold(gold, results, focus=()):
    """Per-photo scores of one engine's results against the gold labels."""
    n = len(gold)
    read = class_ok = focus_ok = 0
    pres_total = pres_ok = gold_pres = gold_pres_found = 0
    unsupported_absent, ans_total, ans_ok = [], 0, 0
    false_present = []
    for mid, g in gold.items():
        r = results.get(mid)
        if not r or r.get("parse_status") != "analyzed":
            continue
        read += 1
        c, _ = qa.parse_room_type(r.get("room_type"))
        same_class = c == g["photo_class"] or (
            # a verifier that confirmed the class but not the unit room demotes the photo to 'unclear'; the
            # class itself was right, so it is not a class miss (the dropped answers still cost recall)
            c == "unclear" and g["photo_class"] == "unit_room" and ROOM_ONLY_DEMOTION in (r.get("caption") or ""))
        class_ok += same_class
        if mid in focus:
            focus_ok += same_class
        skip = g.get("skip") or set()
        got = {q: a for q, a in qa.answers_of(r).items() if q not in skip}
        if g.get("room_disputed"):                      # only what both labellers answered is scored
            got = {q: a for q, a in got.items() if q in g["answers"]}
        for q, a in got.items():
            if q in qa.FILL_QUESTIONS and a == "present":
                pres_total += 1
                if g["answers"].get(q) == "present":
                    pres_ok += 1
                else:
                    false_present.append({"media_id": mid, "question": q, "gold": g["answers"].get(q)})
            if a == "absent" and g["answers"].get(q) != "absent":
                unsupported_absent.append({"media_id": mid, "question": q, "gold": g["answers"].get(q)})
        for q, a in g["answers"].items():
            if q in skip:
                continue
            ans_total += 1
            ans_ok += got.get(q) == a
            if q in qa.FILL_QUESTIONS and a == "present":
                gold_pres += 1
                gold_pres_found += got.get(q) == "present"
    return {
        "photos": n, "read": read,
        "class_accuracy": _ratio(class_ok, read), "class_ok": class_ok,
        "focus_class_ok": "%d of %d" % (focus_ok, sum(1 for m in focus if m in gold)) if focus else None,
        "present_precision": _ratio(pres_ok, pres_total), "present_answers": pres_total, "present_ok": pres_ok,
        "present_recall": _ratio(gold_pres_found, gold_pres), "gold_present": gold_pres,
        "present_found": gold_pres_found,
        "unsupported_absent": len(unsupported_absent),
        "answer_accuracy": _ratio(ans_ok, ans_total), "answers_scored": ans_total, "answers_ok": ans_ok,
        "class_accuracy_strict": _ratio(class_ok, n),   # an unread gold photo counts as a miss
        "false_present": false_present, "unsupported_absent_items": unsupported_absent,
    }


def known_values(conn, listing_ids):
    """{listing_id: {field: value or None}} — what the listings already know (mostly G18)."""
    out = {}
    s, args = _in("id", listing_ids)
    for row in conn.execute("SELECT id, laundry, walkup_or_elevator, attributes FROM listings WHERE 1=1" + s, args):
        try:
            attrs = json.loads(row["attributes"] or "{}")
        except (TypeError, ValueError):
            attrs = {}
        v = {f: attrs.get(f) for f in KNOWN_ATTR_FIELDS}
        for f in KNOWN_COL_FIELDS:
            v[f] = None if row[f] in (None, "", "unknown") else row[f]
        out[row["id"]] = v
    return out


def pilot_coverage(conn, results, listing_ids):
    """How many of the pilot listings' readable gallery photos this engine read."""
    s, args = _in("listing_id", listing_ids)
    total = conn.execute("SELECT COUNT(*) FROM listing_media WHERE " + readable_gallery() + s, args).fetchone()[0]
    analyzed = sum(1 for r in results.values() if r.get("parse_status") == "analyzed")
    raw_only = sum(1 for r in results.values() if r.get("parse_status") == "raw_only")
    text_only = sum(1 for r in results.values() if r.get("parse_status") == "analyzed"
                    and TEXT_ONLY_MARK in (r.get("caption") or ""))
    return {"photos": total, "analyzed": analyzed, "raw_only": raw_only, "text_only": text_only}


def score_listings(conn, engine, listing_ids, model=None, results=None):
    """Listing-level proposals of one engine on the pilot, against the known values; fills and holds apart."""
    results = results if results is not None else latest_results(conn, engine, listing_ids=listing_ids, model=model)
    per_listing = {}
    for res in results.values():
        per_listing.setdefault(res["listing_id"], []).append(res)
    known = known_values(conn, listing_ids)
    fields = {}

    def slot(field):
        return fields.setdefault(field, {"fill": 0, "hold": 0, "conflicts": 0, "fill_on_unknown": 0,
                                         "fill_overlap": 0, "fill_agree": 0, "hold_overlap": 0, "hold_agree": 0,
                                         "disagree": []})

    for lid in listing_ids:
        agg = answers_aggregate(per_listing.get(lid, []))
        for field in agg["conflicts"]:
            slot(field)["conflicts"] += 1
        for field, p in agg["proposals"].items():
            f, st = slot(field), p["state"]
            f[st] += 1
            k = known.get(lid, {}).get(field)
            if k is None:
                if st == "fill":
                    f["fill_on_unknown"] += 1
                continue
            f[st + "_overlap"] += 1
            if k == p["value"] or (field, k, p["value"]) in COMPATIBLE:
                f[st + "_agree"] += 1
            else:
                f["disagree"].append({"listing": lid, "known": k, "photos": p["value"], "state": st})
    return {"listings_read": len(per_listing), "fields": fields}


def engine_cost(conn, engine, model=None, listing_ids=None):
    """Calls and estimated dollars for one entrant, with a breakdown by step (the purpose suffix:
    text, vision, check, refute, ...) so a text call is never hidden inside an image bill."""
    where, args = "purpose LIKE ?", ["vision:%s%%" % engine]
    if model:
        where += " AND model=?"
        args.append(model)
    if listing_ids is not None:
        s, a = _in("listing_id", listing_ids)
        where, args = where + s, args + a
    row = conn.execute("SELECT COUNT(*) calls, COALESCE(SUM(images),0) images, COALESCE(SUM(estimated_cost),0) usd "
                       "FROM api_usage WHERE " + where, args).fetchone()
    by_step = {}
    for r in conn.execute("SELECT purpose, COUNT(*) n, COALESCE(SUM(estimated_cost),0) usd FROM api_usage WHERE "
                          + where + " GROUP BY purpose", args):
        step = r["purpose"][len("vision:%s" % engine):].lstrip(":") or "single"
        by_step[step] = {"calls": r["n"], "usd": round(r["usd"] or 0.0, 4)}
    # every SENT call is logged at send time (outbound_vision); api_usage only holds the ones that came
    # back. The difference is the attempts that failed or timed out — shown, never hidden.
    attempts = conn.execute("SELECT COUNT(*) FROM decision_log WHERE event_type='outbound_vision' AND payload LIKE ?"
                            + (" AND payload LIKE ?" if model else ""),
                            ['%%"purpose": "vision:%s%%' % engine] + (['%%"model": "%s"%%' % model] if model else [])
                            ).fetchone()[0]
    return {"calls": row["calls"], "attempts": attempts, "images": row["images"],
            "usd": round(row["usd"] or 0.0, 4), "by_step": by_step}


def tournament_table(conn, engines, gold, listing_ids, focus=(), model=None, versions=None):
    """Every entrant's scores, one dict per engine — the table the Human picks the survivor from.
    ``versions`` ({engine: engine_version}) restricts every entrant to readings by its current version."""
    rows = []
    for e in engines:
        v = (versions or {}).get(e)
        pilot = latest_results(conn, e, listing_ids=listing_ids, model=model, engine_version=v)
        g = score_gold(gold, latest_results(conn, e, media_ids=gold.keys(), model=model, engine_version=v),
                       focus=focus)
        lv = score_listings(conn, e, listing_ids, model=model, results=pilot)
        cost = engine_cost(conn, e, model=model, listing_ids=listing_ids)
        f = lv["fields"].values()
        rows.append({"engine": e, "coverage": pilot_coverage(conn, pilot, listing_ids), "gold": g,
                     "listings": lv, "cost": cost,
                     "fills": sum(x["fill"] for x in f), "fills_on_unknown": sum(x["fill_on_unknown"] for x in f),
                     "fills_agree": "%d of %d" % (sum(x["fill_agree"] for x in f), sum(x["fill_overlap"] for x in f)),
                     "holds": sum(x["hold"] for x in f),
                     "holds_agree": "%d of %d" % (sum(x["hold_agree"] for x in f), sum(x["hold_overlap"] for x in f)),
                     "conflicts": sum(x["conflicts"] for x in f),
                     "usd_per_listing": round(cost["usd"] / max(1, len(listing_ids)), 4)})
    return rows


def _rate(x, part, whole):
    return "%s (%d/%d)" % (x if x is not None else "–", part, whole)


def render_markdown(rows):
    head = ("| Engine | Pilot photos read | Gold read | Class acc. | Laundry cases | Present precision "
            "| Present recall | Unsupported absent | Answer acc. | Fills (on unknown) | Fills agree "
            "| Holds (agree) | Conflicts | Calls billed (sent) | Est. $ | $/listing |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    lines = []
    for r in rows:
        g, cv = r["gold"], r["coverage"]
        read = "%d/%d" % (cv["analyzed"], cv["photos"]) + (" (%d text-only)" % cv["text_only"] if cv["text_only"] else "")
        gold_read = "%d/%d" % (g["read"], g["photos"]) + (" (incomplete)" if g["read"] < g["photos"] else "")
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %d | %s | %d (%d) | %s | %d (%s) | %d | %s | %.3f | %.4f |" % (
            r["engine"], read, gold_read, _rate(g["class_accuracy"], g["class_ok"], g["read"]),
            g["focus_class_ok"], _rate(g["present_precision"], g["present_ok"], g["present_answers"]),
            _rate(g["present_recall"], g["present_found"], g["gold_present"]),
            g["unsupported_absent"], _rate(g["answer_accuracy"], g["answers_ok"], g["answers_scored"]),
            r["fills"], r["fills_on_unknown"], r["fills_agree"],
            r["holds"], r["holds_agree"], r["conflicts"],
            "%d (%s)" % (r["cost"]["calls"], r["cost"].get("attempts", "?")), r["cost"]["usd"], r["usd_per_listing"]))
    out = head + "\n".join(lines) + "\n\nPer field (fills / holds / conflicts):\n\n"
    fields = sorted({f for r in rows for f in r["listings"]["fields"]})
    out += "| Engine | " + " | ".join(fields) + " |\n|---|" + "---|" * len(fields) + "\n"
    for r in rows:
        cells = []
        for f in fields:
            x = r["listings"]["fields"].get(f)
            cells.append("%d / %d / %d" % (x["fill"], x["hold"], x["conflicts"]) if x else "–")
        out += "| %s | %s |\n" % (r["engine"], " | ".join(cells))
    return out
