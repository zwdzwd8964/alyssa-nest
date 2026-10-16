"""G20 §3.10–§3.11 — scoring the tournament: each questionnaire sub-method against the gold set,
against the values the listings already know, and against its own bill.

Read-only and $0: it reads ``media_vision``, ``listings`` and ``api_usage`` and calls nothing. The
gold set lives locally (``data_test/g20/``, never committed); its label format is the committed
codebook ``tests/fixtures/g20_photo_codebook.md``.

Metrics, per engine (the §4 gate comes first: a method that breaks a §0 rule is unfit whatever these
numbers say — that is the honesty review, not a number here):

- ``class_accuracy`` — the photo class matches the gold class (the triage the laundry cases failed).
- ``focus_class_ok`` — the same, on the focus photos (the seven laundry disagreements of §1).
- ``present_precision`` — of the engine's ``present`` answers on fill-relevant questions, the share
  the gold confirms. **The headline number: a false ``present`` would fill a field.**
- ``present_recall`` — of the gold's ``present`` answers, the share the engine found.
- ``unsupported_absent`` — ``absent`` answers the gold does not hold (each one would be a held "no").
- ``answer_accuracy`` — all answers on questions the gold answers, exact match.
- listing level: proposals per field, the share of fills that agree with an already-known value,
  and the fills on unknowns.
- cost: calls and estimated dollars from ``api_usage`` (purpose ``vision:<engine>…``).
"""
from __future__ import annotations

import json
from pathlib import Path

from . import questionnaire as qa
from .answers import aggregate as answers_aggregate
from .store import row_to_result

KNOWN_ATTR_FIELDS = ("dishwasher", "good_light", "has_bedroom_window", "ground_floor_busy_street")
KNOWN_COL_FIELDS = ("laundry", "walkup_or_elevator")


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
    """{media_id: {"photo_class", "room", "answers", "skip"}} from an adjudicated label file. ``skip``
    lists the questions the labellers could not settle (a disputed soft judgment, a room type an empty
    room does not reveal): neither the gold nor an engine is scored on them for that photo."""
    gold = {}
    for g in load_jsonl(path):
        room = g.get("room") or ""
        gold[int(g["media_id"])] = {"photo_class": g.get("photo_class") or "unclear",
                                    "room": "" if room == qa.NO_ROOM else room,
                                    "answers": dict(g.get("answers") or {}),
                                    "skip": set(g.get("skip") or [])}
    return gold


def latest_results(conn, engine, media_ids=None, listing_ids=None):
    """{media_id: normalized result} — the newest row per photo for this engine (append-only store)."""
    sql, args = "SELECT * FROM media_vision WHERE engine=?", [engine]
    if media_ids is not None:
        ids = sorted(set(int(m) for m in media_ids)) or [-1]
        sql += " AND media_id IN (%s)" % ",".join("?" * len(ids))
        args += ids
    if listing_ids is not None:
        ids = sorted(set(int(l) for l in listing_ids)) or [-1]
        sql += " AND listing_id IN (%s)" % ",".join("?" * len(ids))
        args += ids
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
        c, room = qa.parse_room_type(r.get("room_type"))
        same_class = c == g["photo_class"]
        class_ok += same_class
        if mid in focus:
            focus_ok += same_class
        skip = g.get("skip") or set()
        got = {q: a for q, a in qa.answers_of(r).items() if q not in skip}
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
        "class_accuracy": _ratio(class_ok, read),
        "focus_class_ok": "%d of %d" % (focus_ok, sum(1 for m in focus if m in gold)) if focus else None,
        "present_precision": _ratio(pres_ok, pres_total), "present_answers": pres_total,
        "present_recall": _ratio(gold_pres_found, gold_pres),
        "unsupported_absent": len(unsupported_absent),
        "answer_accuracy": _ratio(ans_ok, ans_total),
        "false_present": false_present, "unsupported_absent_items": unsupported_absent,
    }


def known_values(conn, listing_ids):
    """{listing_id: {field: value or None}} — what the listings already know (mostly G18)."""
    out = {}
    ids = sorted(set(int(l) for l in listing_ids)) or [-1]
    for row in conn.execute("SELECT id, laundry, walkup_or_elevator, attributes FROM listings WHERE id IN (%s)"
                            % ",".join("?" * len(ids)), ids):
        try:
            attrs = json.loads(row["attributes"] or "{}")
        except (TypeError, ValueError):
            attrs = {}
        v = {f: attrs.get(f) for f in KNOWN_ATTR_FIELDS}
        for f in KNOWN_COL_FIELDS:
            v[f] = None if row[f] in (None, "", "unknown") else row[f]
        out[row["id"]] = v
    return out


def score_listings(conn, engine, listing_ids):
    """Listing-level proposals of one engine on the pilot, against the known values."""
    results = latest_results(conn, engine, listing_ids=listing_ids)
    per_listing = {}
    for res in results.values():
        per_listing.setdefault(res["listing_id"], []).append(res)
    known = known_values(conn, listing_ids)
    fields = {}

    def slot(field):
        return fields.setdefault(field, {"fill": 0, "hold": 0, "conflicts": 0, "on_unknown": 0, "overlap": 0,
                                         "agree": 0, "disagree": []})

    for lid in listing_ids:
        agg = answers_aggregate(per_listing.get(lid, []))
        for field in agg["conflicts"]:
            slot(field)["conflicts"] += 1
        for field, p in agg["proposals"].items():
            f = slot(field)
            f[p["state"]] += 1
            k = known.get(lid, {}).get(field)
            if k is None:
                f["on_unknown"] += 1
            else:
                f["overlap"] += 1
                if k == p["value"]:
                    f["agree"] += 1
                else:
                    f["disagree"].append({"listing": lid, "known": k, "photos": p["value"], "state": p["state"]})
    return {"listings_read": len(per_listing), "fields": fields}


def engine_cost(conn, engine):
    row = conn.execute("SELECT COUNT(*) calls, COALESCE(SUM(images),0) images, COALESCE(SUM(estimated_cost),0) usd "
                       "FROM api_usage WHERE purpose LIKE ?", ("vision:%s%%" % engine,)).fetchone()
    return {"calls": row["calls"], "images": row["images"], "usd": round(row["usd"] or 0.0, 4)}


def tournament_table(conn, engines, gold, listing_ids, focus=()):
    """Every entrant's scores, one dict per engine — the table the Human picks the survivor from."""
    rows = []
    for e in engines:
        g = score_gold(gold, latest_results(conn, e, media_ids=gold.keys()), focus=focus)
        lv = score_listings(conn, e, listing_ids)
        cost = engine_cost(conn, e)
        fills = sum(f["fill"] for f in lv["fields"].values())
        overlap = sum(f["overlap"] for f in lv["fields"].values())
        agree = sum(f["agree"] for f in lv["fields"].values())
        rows.append({"engine": e, "gold": g, "listings": lv, "cost": cost,
                     "fills": fills, "agreement": "%d of %d" % (agree, overlap),
                     "usd_per_listing": round(cost["usd"] / max(1, lv["listings_read"]), 4)})
    return rows


def render_markdown(rows):
    head = ("| Engine | Class acc. | Laundry cases | Present precision | Present recall | Unsupported absent "
            "| Answer acc. | Fills | Agrees w/ known | Calls | Est. $ | $/listing |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    lines = []
    for r in rows:
        g = r["gold"]
        lines.append("| %s | %s | %s | %s (%d) | %s | %d | %s | %d | %s | %d | %.3f | %.4f |" % (
            r["engine"], g["class_accuracy"], g["focus_class_ok"], g["present_precision"], g["present_answers"],
            g["present_recall"], g["unsupported_absent"], g["answer_accuracy"], r["fills"], r["agreement"],
            r["cost"]["calls"], r["cost"]["usd"], r["usd_per_listing"]))
    return head + "\n".join(lines) + "\n"
