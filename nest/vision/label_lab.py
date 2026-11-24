"""G20 — the photo labeling lab (temporary, maker-only): the Human labels photos, the photo reader learns.

The Human's decisions (2026-10-17, D21–D24): a LOCAL page in this app, run as its own instance on a scratch
database copy; photos and labels stay on this machine. Since 2026-10-22 the lab also runs on the hub (its own
``<NEST_DATA_DIR>/photo-lab``), and that copy is the master for what people write there (D36). Each photo is
shown with the survivor's reading as a pre-analysis — the class / room, every questionnaire answer with its cue and confidence, and the reading's
own description — and the Human confirms or changes each item, adds a note to any of them, rewrites the
description, and may propose a class, room or question the questionnaire does not have. The labels are the
ground truth the reader is then taught from (a labeling handbook, examples in the prompt, and a before /
after comparison on labels held out — each paid step asked first).

Storage, in the lab directory (``NEST_PHOTO_LAB_DIR``; never under a ``data/`` directory, except the lab's
own folder ``photo-lab`` directly under ``NEST_DATA_DIR`` — the hub's volume is mounted at /data; the Human
put the lab on the hub on 2026-10-22; that copy is the master since D36):

- ``items_<batch>.jsonl`` — the manifest: one photo per line, everything the page shows (the photo's files,
  the listing's other photos, the reading at the time it was built, and any earlier agent gold label);
- ``labels.jsonl`` — APPEND-ONLY: every save is a new line; the newest line per item is its label (I6).

Nothing here calls a provider or writes the database.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from . import questionnaire as qa

ENV = "NEST_PHOTO_LAB_DIR"
LABELS_FILE = "labels.jsonl"
ITEMS_GLOB = "items_*.jsonl"
SKIP = "skip"                  # the Human: this question cannot be answered from this photo
OTHER = "other"                # the Human proposes a class or a room the questionnaire lacks
NOTE_MAX = 2000
TEXT_MAX = 4000
CONFIDENCE_WORDS = ((0.9, "certain"), (0.7, "probable"), (0.45, "possible"), (0.0, "guess"))

QUESTION_TEXT = {
    "room_in_full": "How much of the room does this photo show?",
    "dishwasher": "Is there a dishwasher?",
    "bedroom_window": "Does the bedroom have a window?",
    "residential_washer_or_dryer": "Is there a washer or dryer inside the apartment?",
    "windows": "How many windows does this room have in view? (not another room's, seen through a door)",
    "outlook": "What is outside the window?",
    "daytime_lights_on": "Are lights on although it is daytime?",
    "natural_light": "How much natural light?",
    "shared_laundry": "Is this a shared laundry (machines for the building)?",
    "elevator": "Is there an elevator?",
    "unit_floor": "Which floor does this suggest for the apartment?",
    "street": "What kind of street?",
}
CLASS_HELP = {
    "unit_room": "inside this apartment", "common_area": "inside the building, shared",
    "exterior": "the building from outside", "window_view": "the view out of a window",
    "street": "the block, no building in focus", "floor_plan": "a plan drawing",
    "render": "a 3D render or drawing (a virtually staged real room is NOT a render)",
    "graphic_or_map": "a logo, an amenity icon, a map", "unclear": "cannot tell",
}


class LabError(ValueError):
    """A save the lab refuses (an unknown item, a value outside the form)."""


STALE_SAVE = ("this photo was saved again (in another tab?) after you opened it - your version is below; "
              "save again to make it the label (the other one stays in the history)")
# Every message a refused save can show (translated on the page like any other interface string).
VOTE_PICK = "pick A, B, both good or both poor"
VOTE_NO_PAIR = "there is no pair of readings to compare for this photo"
VOTE_STALE = "the readings changed since you opened this page: look at them again, then vote"
ERROR_STRINGS = ("pick a photo class", "pick a room for this class", "name the category you propose",
                 "name the room you propose", "not an answer to this question", STALE_SAVE, VOTE_PICK, VOTE_NO_PAIR,
                 VOTE_STALE)


def lab_dir():
    """The configured lab directory, or None (the pages then say the lab is not set up)."""
    raw = (os.environ.get(ENV) or "").strip()
    if not raw:
        return None
    path = Path(raw).resolve()
    refuse_data_dir(path)
    return path


HUB_LAB_FOLDER = "photo-lab"


def hub_lab_dir():
    """The lab's own folder on the hub (``<NEST_DATA_DIR>/photo-lab``), or None when NEST_DATA_DIR is unset.
    Nothing but the lab's files lives there; the database code never uses it."""
    raw = (os.environ.get("NEST_DATA_DIR") or "").strip()
    return (Path(raw).resolve() / HUB_LAB_FOLDER) if raw else None


def refuse_data_dir(path):
    """The lab never reads or writes inside a ``data/`` directory (Alyssa's live data lives there), except
    inside its own folder ``photo-lab`` directly under NEST_DATA_DIR (``hub_lab_dir``)."""
    p = Path(path).resolve()
    own = hub_lab_dir()
    if own is not None and (p == own or own in p.parents):
        return
    if "data" in [x.lower() for x in p.parts]:
        raise LabError("refusing a lab path inside a data/ directory: %s" % path)


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


_LAST_STAMP = [None]


def now_stamp():
    """A UTC time to the microsecond, strictly increasing within this process: two pre-fills of one photo (or a
    reading and a reveal) are always ordered, even inside one tick of the Windows clock (~15 ms) (review r3 C4)."""
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    if _LAST_STAMP[0] is not None and now <= _LAST_STAMP[0]:
        now = _LAST_STAMP[0] + timedelta(microseconds=1)
    _LAST_STAMP[0] = now
    return now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def confidence_word(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value or "")
    return next(w for t, w in CONFIDENCE_WORDS if v >= t)


# --------------------------------------------------------------------------- #
#  The manifest                                                                #
# --------------------------------------------------------------------------- #
def reading_of(row) -> dict:
    """The pre-analysis block of a ``media_vision`` row: class, room, answers with cue and confidence,
    and the reading's own description."""
    try:
        feats = json.loads(row["features_json"] or "[]")
    except (TypeError, ValueError):
        feats = []
    photo_class, room = qa.parse_room_type(row["room_type"])
    answers = {}
    for f in feats:
        if isinstance(f, dict) and f.get("name") in qa.QUESTIONS and not f.get("_red"):
            answers[f["name"]] = {"answer": f.get("value"), "cue": f.get("cue") or "",
                                  "confidence": confidence_word(f.get("confidence")),
                                  "basis": f.get("basis") or ""}
    return {"engine": row["engine"], "engine_version": row["engine_version"], "model": row["model"],
            "media_vision_id": row["id"], "analyzed_at": row["analyzed_at"], "photo_class": photo_class,
            "room": room or qa.NO_ROOM, "description": row["caption"] or "", "answers": answers}


def build_items(conn, media, batch, engine, *, image_dirs=(), gold=None, contexts=None) -> list:
    """Manifest items for ``media`` (``[(listing_id, media_id)]``, in labeling order): each photo's files,
    its listing (address, rent, the description, the other gallery photos), the newest analyzed reading by
    ``engine`` (None when the photo has none) and an earlier agent gold label when ``gold`` holds one."""
    gold = gold or {}
    out = []
    listings = {}
    for listing_id, media_id in media:
        m = conn.execute("SELECT id, listing_id, local_path, source_url, position FROM listing_media WHERE id = ?",
                         (media_id,)).fetchone()
        if m is None:
            continue
        if listing_id not in listings:
            lrow = conn.execute("SELECT id, address, neighborhood, bedrooms, rent, notes, attributes FROM listings "
                                "WHERE id = ?", (listing_id,)).fetchone()
            gallery = conn.execute(
                "SELECT id, local_path, source_url, position FROM listing_media WHERE listing_id = ? AND "
                "variant = 'gallery' ORDER BY position, id", (listing_id,)).fetchall()
            desc = ""
            if lrow is not None:
                try:
                    attrs = json.loads(lrow["attributes"] or "{}")
                except (TypeError, ValueError):
                    attrs = {}
                ne_ = attrs.get("note_evidence") if isinstance(attrs, dict) else None
                desc = (ne_.get("text") if isinstance(ne_, dict) else None) or lrow["notes"] or ""
            listings[listing_id] = {
                "listing_id": listing_id, "address": lrow["address"] if lrow else "",
                "neighborhood": lrow["neighborhood"] if lrow else "", "bedrooms": lrow["bedrooms"] if lrow else None,
                "rent": lrow["rent"] if lrow else None, "description": str(desc)[:TEXT_MAX],
                "photos": [{"media_id": g["id"], **_files(g, image_dirs)} for g in gallery]}
        reading = conn.execute(
            "SELECT * FROM media_vision WHERE media_id = ? AND engine = ? AND parse_status = 'analyzed' "
            "ORDER BY analyzed_at DESC, id DESC LIMIT 1", (media_id, engine)).fetchone()
        item = {"key": "%s:%s" % (batch, media_id), "batch": batch, "media_id": media_id,
                "listing_id": listing_id, "position": m["position"], "image": _files(m, image_dirs),
                "listing": listings[listing_id], "ai": reading_of(reading) if reading is not None else None}
        if media_id in gold:
            item["gold"] = gold[media_id]
        if contexts and media_id in contexts:
            item["why"] = contexts[media_id]
        out.append(item)
    return out


def _files(m, image_dirs) -> dict:
    """{local, url}: a local copy (a lab image dir first, then the stored path when it exists) and the CDN url."""
    local = None
    for d in image_dirs or ():
        p = Path(d) / ("m%s.webp" % m["id"])
        if p.is_file():
            local = str(p.resolve())
            break
    stored = m["local_path"] if "local_path" in m.keys() else None
    if local is None and stored and Path(stored).is_absolute() and Path(stored).is_file():
        local = str(Path(stored).resolve())
    url = m["source_url"] or ""
    return {"local": local, "url": url if url.lower().startswith("https://") else ""}


def write_manifest(directory, batch, items) -> Path:
    directory = Path(directory)
    refuse_data_dir(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ("items_%s.jsonl" % batch)
    path.write_text("".join(json.dumps(i, ensure_ascii=False, sort_keys=True) + "\n" for i in items),
                    encoding="utf-8")
    return path


def load_items(directory) -> list:
    """Every manifest item, batch by batch (file name order), in labeling order."""
    out = []
    for path in sorted(Path(directory).glob(ITEMS_GLOB)):
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict) and item.get("key"):
                    out.append(item)
    return out


# --------------------------------------------------------------------------- #
#  Labels (append-only)                                                        #
# --------------------------------------------------------------------------- #
def _label_lines(directory):
    path = Path(directory) / LABELS_FILE
    if not path.is_file():
        return [], 0
    out, bad = [], 0
    # split on "\n" only: str.splitlines() also breaks on U+2028 / U+2029 / U+0085, which a pasted note
    # can hold (json.dumps(ensure_ascii=False) keeps them raw) — the label would be lost silently
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if isinstance(rec, dict) and rec.get("key") and isinstance(rec.get("human"), dict):
            out.append(rec)
        else:
            bad += 1
    return out, bad


def label_history(directory) -> list:
    return _label_lines(directory)[0]


def unreadable_lines(directory) -> int:
    """How many lines of the labels file could not be read (shown on the start page: never silent)."""
    return _label_lines(directory)[1]


def latest_labels(directory) -> dict:
    """{item key: its newest label}, each with its ``diff`` recomputed under the current rules."""
    out = {}
    for rec in label_history(directory):
        rec = dict(rec)
        rec["diff"] = diff(rec.get("ai"), rec["human"])
        out[rec["key"]] = rec
    return out


def _clean(text, limit=NOTE_MAX) -> str:
    return str(text or "").replace("\r\n", "\n").strip()[:limit]


def _rooms(photo_class):
    return qa.UNIT_ROOMS if photo_class == "unit_room" else qa.COMMON_KINDS if photo_class == "common_area" else ()


def touch_names():
    return ({"class", "room", "description", "era", "area", "area_seen", "evidence", "flags", "panels", "verdict"}
            | {"q_" + q for q in qa.QUESTION_ORDER} | {"j_" + d for d in SCORE_DIMS})


def asked_questions(photo_class, rooms):
    """The questions the form asks for this class and these rooms — every question any of the rooms is
    asked, in the questionnaire's order (every question for a proposed class / room)."""
    rooms = [rooms] if isinstance(rooms, str) else list(rooms or [])
    if photo_class == OTHER or OTHER in rooms:
        return list(qa.QUESTION_ORDER)
    if photo_class not in qa.CLASSES:
        return []
    asked = set()
    for r in rooms or [qa.NO_ROOM]:
        asked.update(qa.applicable(photo_class, r))
    return [q for q in qa.QUESTION_ORDER if q in asked]


def _picked(form, name) -> list:
    """Every value submitted for ``name`` (a form may repeat it: several rooms), stripped, de-duplicated."""
    vals = form.getlist(name) if hasattr(form, "getlist") else form.get(name)
    vals = vals if isinstance(vals, (list, tuple)) else [vals]
    out = []
    for v in vals:
        v = str(v or "").strip()
        if v and v not in out:
            out.append(v)
    return out


def parse_form(item, form) -> dict:
    """The Human's label from a submitted form, validated against the questionnaire. Raises LabError.
    A photo may show SEVERAL rooms (``rooms``, in the questionnaire's order, 'other' last); ``room`` is the
    first of them (kept for readers of one room)."""
    photo_class = (form.get("photo_class") or "").strip()
    if photo_class not in qa.CLASSES and photo_class != OTHER:
        raise LabError("pick a photo class")
    picked = _picked(form, "room")
    allowed_rooms = _rooms(photo_class)
    if photo_class == OTHER:
        rooms = [OTHER] if OTHER in picked else []
    elif allowed_rooms:
        if not picked or [r for r in picked if r not in allowed_rooms + (OTHER,)]:
            raise LabError("pick a room for this class")
        rooms = [r for r in allowed_rooms if r in picked] + ([OTHER] if OTHER in picked else [])
    else:
        rooms = []
    room = rooms[0] if rooms else qa.NO_ROOM
    if photo_class == OTHER and not _clean(form.get("class_other"), 200):
        raise LabError("name the category you propose")
    if OTHER in rooms and not _clean(form.get("room_other"), 200):
        raise LabError("name the room you propose")
    human = {"photo_class": photo_class, "room": room, "rooms": rooms,
             "class_other": _clean(form.get("class_other"), 200) if photo_class == OTHER else "",
             "room_other": _clean(form.get("room_other"), 200) if OTHER in rooms else "",
             "answers": {}, "notes": {}, "description": _clean(form.get("description"), TEXT_MAX),
             "note": _clean(form.get("note"), TEXT_MAX), "new_question": _clean(form.get("new_question"), NOTE_MAX),
             "unsure": bool(form.get("unsure")), "unusable": bool(form.get("unusable"))}
    asked = asked_questions(photo_class, rooms)
    for q in asked:
        val = (form.get("q_" + q) or "").strip()
        if not val:
            continue
        if val != SKIP and val not in qa.QUESTIONS[q][0]:
            raise LabError("not an answer to this question")
        human["answers"][q] = val
    human["unanswered"] = [q for q in asked if q not in human["answers"]]
    human["judgments"] = judgments_from_form(form)
    human["panels"] = panels_from_form(form)
    human["verdict"] = _clean(form.get("verdict"), 1000)
    # what the person actually clicked or edited (an untouched AI pre-selection is told apart, D24)
    allowed = touch_names()
    human["touched"] = sorted({t.strip() for t in str(form.get("touched") or "").split(",")} & allowed)
    for q in qa.QUESTION_ORDER:
        note = _clean(form.get("n_" + q))
        if note:
            human["notes"][q] = note
    for part in ("class", "room", "description"):
        note = _clean(form.get("n_" + part))
        if note:
            human["notes"][part] = note
    return human


def draft_from_form(form) -> dict:
    """A refused or conflicting save re-shown as typed (never validated, never stored)."""
    answers = {}
    for q, (opts, _f) in qa.QUESTIONS.items():
        val = (form.get("q_" + q) or "").strip()
        if val == SKIP or val in opts:
            answers[q] = val
    notes = {}
    for k in list(qa.QUESTION_ORDER) + ["class", "room", "description"]:
        n = _clean(form.get("n_" + k))
        if n:
            notes[k] = n
    rooms = [r[:40] for r in _picked(form, "room")]
    return {"judgments": judgments_from_form(form), "panels": panels_from_form(form),
            "verdict": _clean(form.get("verdict"), 1000),
            "photo_class": (form.get("photo_class") or "").strip()[:40],
            "room": rooms[0] if rooms else "", "rooms": rooms,
            "class_other": _clean(form.get("class_other"), 200), "room_other": _clean(form.get("room_other"), 200),
            # what the Human had touched survives a refused or stale save (review r2 C23)
            "touched": sorted({t.strip() for t in str(form.get("touched") or "").split(",")} & touch_names()),
            "answers": answers, "notes": notes, "description": _clean(form.get("description"), TEXT_MAX),
            "note": _clean(form.get("note"), TEXT_MAX), "new_question": _clean(form.get("new_question"), NOTE_MAX),
            "unsure": bool(form.get("unsure")), "unusable": bool(form.get("unusable"))}


def _room(value):
    return value or qa.NO_ROOM


def human_rooms(human) -> list:
    """The rooms of a label (several for a photo that shows several; older labels hold one ``room``)."""
    rooms = [r for r in (human.get("rooms") or []) if r]
    return rooms or [_room(human.get("room"))]


def diff(ai, human) -> list:
    """Where the Human's label differs from the pre-analysis: 'class', 'room', 'answer:<q>', 'description'."""
    if not ai:
        return ["no_reading"]
    out = []
    if human["photo_class"] != ai.get("photo_class"):
        out.append("class")
    if set(human_rooms(human)) != {_room(ai.get("room"))}:
        out.append("room")                    # another room, or more than the AI's one
    ai_answers = {q: (a or {}).get("answer") for q, a in (ai.get("answers") or {}).items()}
    for q in sorted(set(ai_answers) | set(human["answers"])):
        if human["answers"].get(q) != ai_answers.get(q):
            out.append("answer:" + q)
    if human["description"].strip() != (ai.get("description") or "").strip():
        out.append("description")
    return out


def save_label(directory, item, human, seconds=None, shown=None) -> dict:
    """Append one label line (never rewrites a line). ``shown`` = what the page pre-filled (Claude's label,
    else the earlier reader): kept in the record with ``diff_shown`` so the Human's corrections can be
    learned from. Returns the record."""
    directory = Path(directory)
    refuse_data_dir(directory)
    ai = item.get("ai")
    langs = {f: text_lang(human.get(f)) for f in ("description", "note", "new_question", "class_other", "room_other")}
    langs.update({"n_" + k: text_lang(v) for k, v in (human.get("notes") or {}).items()})
    human = {**human, "text_lang": {k: v for k, v in langs.items() if v}}
    rec = {"key": item["key"], "batch": item.get("batch"), "media_id": item.get("media_id"),
           "listing_id": item.get("listing_id"), "saved_at": now_iso(), "labeler": "human",
           "human": human, "ai": ai, "ai_hash": _hash(ai), "diff": diff(ai, human)}
    if shown:
        rec.update(shown=shown, shown_source=shown.get("source"), diff_shown=diff_shown(shown, human))
    if isinstance(seconds, (int, float)) and 0 <= seconds < 86400:
        rec["seconds"] = round(float(seconds), 1)
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / LABELS_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    return rec


def _hash(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------- #
#  Progress, navigation and agreement                                          #
# --------------------------------------------------------------------------- #
def progress(items, labels) -> list:
    """[{batch, total, labeled, changed}] per batch, in manifest order."""
    out, by = [], {}
    for it in items:
        b = by.get(it["batch"])
        if b is None:
            b = by[it["batch"]] = {"batch": it["batch"], "total": 0, "labeled": 0, "changed": 0}
            out.append(b)
        b["total"] += 1
        rec = labels.get(it["key"])
        if rec is not None:
            b["labeled"] += 1
            b["changed"] += differs(rec)
    return out


def differs(rec) -> bool:
    """Did the Human change the AI's class, room or an answer? (Not counted: the description, a photo
    the AI never read, a photo marked unusable.)"""
    if not rec or (rec.get("human") or {}).get("unusable"):
        return False
    return bool([d for d in rec.get("diff") or [] if d not in ("description", "no_reading")])


def neighbour(items, labels, key, step=1, unlabeled_only=False, batch=None):
    """The key ``step`` away from ``key`` (optionally the next unlabeled one, within ``batch``), or None."""
    keys = [i["key"] for i in items if batch is None or i["batch"] == batch]
    if not keys:
        return None
    try:
        start = keys.index(key)
    except ValueError:
        start = -1 if step > 0 else len(keys)
    i = start + step
    while 0 <= i < len(keys):
        if not unlabeled_only or keys[i] not in labels:
            return keys[i]
        i += step
    if unlabeled_only:                       # wrap once to the first unlabeled item
        for k in keys:
            if k not in labels:
                return k
    return None


def agreement(items, labels) -> dict:
    """How the pre-analysis agrees with the Human: class, room, each question, counted only where the Human set
    the value themselves (``touched``) and both gave an answer (a question the Human skipped is left out), with
    every disagreement and note. A pre-filled value the Human saved unchanged is counted apart ('kept': an
    earlier reader's choice, never presented as the Human's agreement; patrol 2026-11-23)."""
    by_key = {i["key"]: i for i in items}
    out = {"labeled": 0, "class": [0, 0], "room": [0, 0], "questions": {}, "confusions": {}, "rows": [],
           "kept": {"class": [0, 0], "room": [0, 0], "questions": [0, 0]}}
    for key, rec in labels.items():
        item = by_key.get(key)
        ai, human = (rec.get("ai") or {}), (rec.get("human") or {})
        if item is None or not human:
            continue
        out["labeled"] += 1
        touched = set(human.get("touched") or [])
        has_notes = bool(human.get("note") or human.get("notes") or human.get("new_question")
                         or human.get("class_other") or human.get("room_other"))
        if human.get("unusable"):
            if has_notes:
                out["rows"].append(_row(key, rec, ai, human))
            continue
        if ai:
            row = out["class"] if "class" in touched else out["kept"]["class"]
            row[1] += 1
            row[0] += ai.get("photo_class") == human.get("photo_class")
            if human.get("photo_class") == ai.get("photo_class") and human.get("photo_class") in ("unit_room",
                                                                                                "common_area"):
                row = out["room"] if touched & {"class", "room"} else out["kept"]["room"]
                row[1] += 1
                row[0] += _room(ai.get("room")) in human_rooms(human)   # the AI's room is among yours
        for q, val in (human.get("answers") or {}).items():
            if val == SKIP:
                continue
            a = ((ai.get("answers") or {}).get(q) or {}).get("answer")
            if a is None:
                continue
            if "q_" + q not in touched:
                out["kept"]["questions"][1] += 1
                out["kept"]["questions"][0] += a == val
                continue
            row = out["questions"].setdefault(q, [0, 0])
            row[1] += 1
            row[0] += a == val
            if a != val:
                pair = "%s -> %s" % (a, val)
                out["confusions"].setdefault(q, {}).setdefault(pair, 0)
                out["confusions"][q][pair] += 1
        if differs(rec) or has_notes:
            out["rows"].append(_row(key, rec, ai, human))
    return out


def _row(key, rec, ai, human):
    return {"key": key, "media_id": rec.get("media_id"), "diff": rec.get("diff"), "note": human.get("note"),
            "notes": human.get("notes"), "new_question": human.get("new_question"),
            "class_other": human.get("class_other"), "room_other": human.get("room_other"),
            "unusable": bool(human.get("unusable")),
            "class": [ai.get("photo_class"), human.get("photo_class")],
            "room": [_room(ai.get("room")), ", ".join(human_rooms(human))]}


def form_spec() -> dict:
    """What the page's script needs to rebuild the questions when the class or room changes."""
    return {"classes": list(qa.CLASSES), "class_help": CLASS_HELP, "unit_rooms": list(qa.UNIT_ROOMS),
            "common_kinds": list(qa.COMMON_KINDS),
            "questions": {q: list(opts) for q, (opts, _f) in qa.QUESTIONS.items()},
            "applicable": {"%s|%s" % (c, r): qa.applicable(c, r)
                           for c in qa.CLASSES for r in (qa.UNIT_ROOMS + qa.COMMON_KINDS + (qa.NO_ROOM,))},
            "presence_only": {q: list(r) for q, r in qa.PRESENCE_ONLY_ROOMS.items()},
            "question_text": QUESTION_TEXT, "order": list(qa.QUESTION_ORDER),
            "score_dims": {d: {"name": n, "anchors": a, "proposed": d in PROPOSED_DIMS}
                           for d, (n, a) in SCORE_DIMS.items()},
            "eras": list(ERAS), "era_text": ERA_TEXT, "evidence": list(EVIDENCE), "evidence_text": EVIDENCE_TEXT,
            "flags": list(FLAGS), "flag_text": FLAG_TEXT, "sqft_per_m2": SQFT_PER_M2,
            "skip": SKIP, "other": OTHER, "no_room": qa.NO_ROOM}


# --------------------------------------------------------------------------- #
#  The interface language (D25, the Human's pick 2026-10-17)                   #
# --------------------------------------------------------------------------- #
# The page can be read side by side (the Human's language above the English original), in the Human's
# language alone, or in English alone. The repo holds ENGLISH ONLY (I8): every string here and in the
# template is the English original, which is also the lookup key; the translations live in a LOCAL
# file in the lab directory (``ui_<lang>.json``, never committed), which the Human reviews once on the
# strings page. What is never translated: the stored values (answer / class / room CODES are saved as
# they are, whatever the display language), the AI's own words (its cues and description are shown as it
# wrote them — judging a translation would be judging the translator), and the Human's own free text
# (saved verbatim, its language recorded; any translation happens later, at the learning step, beside
# the original).
LOCALE_LANG = "zh"
LOCALE_FILE = "ui_%s.json" % LOCALE_LANG
LANG_COOKIE = "photo_lab_lang"
LANG_MODES = ("both", LOCALE_LANG, "en")
# The mode shown until the viewer picks one (both / zh / en; unset = side by side). The hub sets "en"
# (the Human, 2026-10-22: the public instance reads English first, Chinese one click away).
LANG_DEFAULT_ENV = "NEST_PHOTO_LAB_LANG"
CODE_KINDS = ("cls", "room", "opt", "q", "help", "dim", "anchor", "era", "evidence", "flag")
SENTENCE_KINDS = ("q", "help", "anchor", "era", "evidence", "flag", "dim")   # shown as text, not as a code
_CJK = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
_LATIN = re.compile("[A-Za-z]{2,}")


def load_locale(directory) -> dict:
    """{English original: translation} from the lab directory's local file ({} when there is none)."""
    if directory is None:
        return {}
    path = Path(directory) / LOCALE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    data = data.get("strings", data) if isinstance(data, dict) else {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v.strip()}


def lang_mode(requested, locale) -> str:
    """The display mode: English when there is no translation; else the requested one when valid, else the
    instance's default (``NEST_PHOTO_LAB_LANG``), else side by side."""
    if not locale:
        return "en"
    if requested in LANG_MODES:
        return requested
    default = (os.environ.get(LANG_DEFAULT_ENV) or "").strip().lower()
    return default if default in LANG_MODES else "both"


def code_keys() -> dict:
    """{lookup key: English original} for every code the page shows (classes, rooms, answers, questions)."""
    out = {}
    for c in qa.CLASSES:
        out["cls:" + c] = c
        out["help:" + c] = CLASS_HELP[c]
    for r in qa.UNIT_ROOMS + qa.COMMON_KINDS:
        out["room:" + r] = r
    for a in qa.ALL_ANSWERS + (SKIP, OTHER):
        out["opt:" + a] = a
    for q in qa.QUESTION_ORDER:
        out["q:" + q] = QUESTION_TEXT[q]
    for d, (name, anchors) in SCORE_DIMS.items():         # the v2 judgments (D26-D29)
        out["dim:" + d] = name
        for n, text in anchors.items():
            out["anchor:%s:%d" % (d, n)] = text
    for e in ERAS:
        out["era:" + e] = ERA_TEXT[e]
    for e in EVIDENCE:
        out["evidence:" + e] = EVIDENCE_TEXT[e]
    for f in FLAGS:
        out["flag:" + f] = FLAG_TEXT[f]
    return out


def text_lang(text) -> str:
    """The language of a free-text answer: 'zh', 'en', 'mixed' or '' (empty). Recorded, never translated."""
    text = str(text or "")
    zh, en = bool(_CJK.search(text)), bool(_LATIN.search(text))
    return "mixed" if zh and en else "zh" if zh else "en" if en else ""


_TEMPLATE = Path(__file__).resolve().parents[1] / "web" / "templates" / "photo_lab.html"
_CALL = re.compile(r"""\b(?:t|tp|tf)\(\s*(?:"([^"]*)"|'([^']*)')""")


def ui_strings() -> list:
    """[(key, English)] — every interface string of the lab (the template's t / tp / tf calls, the refused-
    save messages, then every code and question), for the translation review page."""
    seen, out = set(), []
    for m in _CALL.finditer(_TEMPLATE.read_text(encoding="utf-8")):
        en = m.group(1) if m.group(1) is not None else m.group(2)
        if en and en not in seen:
            seen.add(en)
            out.append((en, en))
    for en in ERROR_STRINGS:
        if en not in seen:
            seen.add(en)
            out.append((en, en))
    out += sorted(code_keys().items())
    return out


# --------------------------------------------------------------------------- #
#  v2 (D26-D29, the Human's picks 2026-10-21): judgments, panels, Claude's labels #
# --------------------------------------------------------------------------- #
# The Human's labels showed what a person reads in a listing photo beyond the questionnaire: the area
# (an m2 range from reference objects), the finish and the building's era, whether the space works, the
# light (and whether it was edited), cleanliness, how much the photo is evidence about the unit at all,
# and that a collage is several photos (split it, never read it as one big room). Scores are 1-5 with
# anchors (D26); areas are m2 ranges with sqft beside (D27); a collage is labeled panel by panel (D28,
# superseding D14); the dimensions are the Human's four groups plus four proposed by Claude, marked
# PROPOSED until the Human approves them (D29).
SCORE_DIMS = {
    "light": ("Daylight", {1: "dark: little or no daylight", 2: "dim: daylight weak or one small window",
                           3: "adequate daylight", 4: "bright: good windows, daylight fills the room",
                           5: "very bright: large windows, direct light"}),
    "finish": ("Finish and renovation", {1: "worn or damaged: needs work", 2: "dated but intact",
                                         3: "ordinary and maintained", 4: "recently updated",
                                         5: "newly renovated or new-construction finishes"}),
    "layout": ("Use of space", {1: "awkward: hard to use", 2: "cramped or wasteful", 3: "workable",
                                4: "well arranged", 5: "excellent use of space"}),
    "cleanliness": ("Cleanliness", {1: "dirty or badly cluttered", 2: "messy", 3: "acceptable", 4: "clean",
                                    5: "spotless"}),
    # proposed by Claude (D29), approved by the Human as lab dimensions (D33, 2026-10-22); whether any score
    # uses them is still open (like D9)
    "storage": ("Storage", {1: "none visible", 2: "very little", 3: "some", 4: "good",
                            5: "generous built-in storage"}),
    "privacy": ("Privacy and outlook", {1: "windows face a wall or neighbours up close",
                                        2: "overlooked", 3: "ordinary", 4: "open outlook",
                                        5: "open and private"}),
    "photo_honesty": ("Photo honesty", {1: "misleading: heavy edits, extreme wide angle or hides "
                                                      "problems", 2: "noticeably flattering", 3: "usual listing "
                                                   "photo", 4: "fair", 5: "plain and faithful"}),
}
PROPOSED_DIMS = ()            # D33: all approved
BLIND_SET_FILE = "blind_set.json"


def blind_set(directory) -> dict:
    """The blind set (D34): {"keys": [photo keys the Human was given], "listings": [[batch, listing_id], ...]}.
    Every photo of these listings is shown without a pre-fill until its pair is revealed, so the Human labels it
    from scratch and cannot match a blind side to the pre-fill. Empty when there is none, or when the file is not
    of that shape (patrol 2026-11-23: a wrongly shaped file made every item page fail). D35 retired the set (the
    file was renamed); the code stays for a later blind set."""
    empty = {"keys": [], "listings": []}
    try:
        data = json.loads((Path(directory) / BLIND_SET_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict) or not isinstance(data.get("keys") or [], list) \
            or not isinstance(data.get("listings") or [], list):
        return empty
    listings = [list(x) for x in data.get("listings") or [] if isinstance(x, (list, tuple)) and len(x) == 2]
    return {"keys": [k for k in data.get("keys") or [] if isinstance(k, str)], "listings": listings}


def in_blind_set(directory, item) -> bool:
    return [item.get("batch"), item.get("listing_id")] in blind_set(directory)["listings"]
ERAS = ("prewar", "postwar", "1980_2009", "2010_plus", "unknown")
ERA_TEXT = {"prewar": "pre-war (before about 1940)", "postwar": "post-war (about 1940-1979)",
            "1980_2009": "about 1980-2009", "2010_plus": "2010 or later", "unknown": "cannot tell"}
EVIDENCE = ("direct", "indirect", "noise")
EVIDENCE_TEXT = {"direct": "direct evidence about the unit itself",
                 "indirect": "indirect: the building, an amenity, the street (supporting evidence only)",
                 "noise": "noise: a notice, a logo, a stock picture, nothing about this home"}
FLAGS = ("model_unit_suspect", "virtually_staged", "exposure_edited", "wide_angle", "below_grade", "collage",
         "duplicate", "maintenance_issue")
FLAG_TEXT = {"model_unit_suspect": "looks like a model / showroom unit, not the unit for rent",
             "virtually_staged": "furniture added by computer", "exposure_edited": "brightened / HDR / exposure edited",
             "wide_angle": "wide-angle lens makes the room look bigger", "below_grade": "semi-basement or below grade",
             "collage": "several pictures in one image", "duplicate": "shows the same room as another photo",
             "maintenance_issue": "a maintenance problem shows (water stain, mould, peeling paint, damage)"}
SQFT_PER_M2 = 10.7639
AREA_MAX_M2 = 500
CLAUDE_FILE = "claude_labels.jsonl"
NOTE_TEXT_MAX = 2000           # a score note, a cue, an area basis: long enough for a reader's whole reasoning


def _score(v):
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 5 else None


def _area(lo, hi):
    """A clean m2 range [low, high] (one number = a point), or None."""
    vals = []
    for v in (lo, hi):
        try:
            f = float(str(v).strip())
        except (TypeError, ValueError):
            continue
        if 0 < f <= AREA_MAX_M2:
            vals.append(round(f, 1))
    if not vals:
        return None
    return [min(vals), max(vals)]


def area_of(value):
    """An m2 range from any shape a form or a model gives: [low, high], [one number], a bare number, or
    nothing (None when it holds no usable number). Never raises."""
    vals = list(value)[:2] if isinstance(value, (list, tuple)) else [value]
    return _area(*(vals + [None, None])[:2])


def sqft(area):
    """The m2 range in square feet (rounded to 5), or None."""
    if not area:
        return None
    return [int(round(a * SQFT_PER_M2 / 5.0) * 5) for a in area]


def clean_judgments(raw) -> dict:
    """Judgments from a form or a Claude label, validated: scores 1-5 (None = cannot judge), the era, an m2
    range, evidence weight, flags, a one-line verdict. Unknown values are dropped, never guessed."""
    raw = raw if isinstance(raw, dict) else {}
    scores = {}
    for dim in SCORE_DIMS:
        s = raw.get("scores", {}).get(dim) if isinstance(raw.get("scores"), dict) else None
        s = s if isinstance(s, dict) else {"score": s}
        scores[dim] = {"score": _score(s.get("score")), "note": _clean(s.get("note"), NOTE_TEXT_MAX)}
    era = raw.get("era") if isinstance(raw.get("era"), dict) else {"value": raw.get("era")}
    area = raw.get("area_m2")
    area = area_of(area)
    seen = area_of(raw.get("area_seen_m2"))           # D32: the part the photo shows, beside the whole room
    return {"scores": scores,
            "era": {"value": era.get("value") if era.get("value") in ERAS else "unknown",
                    "cue": _clean(era.get("cue"), NOTE_TEXT_MAX)},
            "area_m2": area, "area_sqft": sqft(area), "area_seen_m2": seen, "area_seen_sqft": sqft(seen),
            "area_basis": _clean(raw.get("area_basis"), NOTE_TEXT_MAX),
            "evidence": raw.get("evidence") if raw.get("evidence") in EVIDENCE else None,
            "flags": [f for f in FLAGS if f in (raw.get("flags") or [])],
            "verdict": _clean(raw.get("verdict"), 1000)}


def clean_panels(raw) -> list:
    """The panels of a collage / multi-room photo: [{name, photo_class, rooms, area_m2, area_sqft,
    description}] (D28). An invalid class becomes 'unclear'; rooms outside the class are dropped."""
    out = []
    for p in raw if isinstance(raw, list) else []:
        if not isinstance(p, dict):
            continue
        cls = p.get("photo_class") if p.get("photo_class") in qa.CLASSES else "unclear"
        allowed = _rooms(cls)
        rooms = [r for r in (p.get("rooms") or []) if r in allowed]
        area = p.get("area_m2")
        area = area_of(area)
        out.append({"name": _clean(p.get("name"), 60) or "panel %d" % (len(out) + 1), "photo_class": cls,
                    "rooms": rooms, "area_m2": area, "area_sqft": sqft(area),
                    "description": _clean(p.get("description"), 1500)})
        if len(out) >= 6:
            break
    return out


def judgments_from_form(form) -> dict:
    """The judgment fields of the labeling page (j_<dim>, jn_<dim>, era, era_cue, area_lo/hi, ...)."""
    return clean_judgments({
        "scores": {d: {"score": form.get("j_" + d), "note": form.get("jn_" + d)} for d in SCORE_DIMS},
        "era": {"value": form.get("era"), "cue": form.get("era_cue")},
        "area_m2": [form.get("area_lo"), form.get("area_hi")], "area_basis": form.get("area_basis"),
        "area_seen_m2": [form.get("seen_lo"), form.get("seen_hi")],
        "evidence": form.get("evidence"), "flags": _picked(form, "flags"), "verdict": form.get("verdict")})


def panels_from_form(form) -> list:
    """Panels posted as p<i>_name, p<i>_class, p<i>_rooms (comma list), p<i>_lo / p<i>_hi, p<i>_desc."""
    raw = []
    for i in range(6):
        name = form.get("p%d_name" % i)
        if name is None and form.get("p%d_class" % i) is None:
            continue
        raw.append({"name": name, "photo_class": form.get("p%d_class" % i),
                    "rooms": [r.strip() for r in str(form.get("p%d_rooms" % i) or "").split(",") if r.strip()],
                    "area_m2": [form.get("p%d_lo" % i), form.get("p%d_hi" % i)],
                    "description": form.get("p%d_desc" % i)})
    return clean_panels(raw)


# --- Claude's labels (a separate append-only file: the Human's ground truth never mixes with them) -----
def claude_history(directory) -> list:
    path = Path(directory) / CLAUDE_FILE
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        if line.strip():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("key") and isinstance(rec.get("label"), dict):
                out.append(rec)
    return out


def latest_claude(directory) -> dict:
    out = {}
    for rec in claude_history(directory):
        out[rec["key"]] = rec
    return out


def clean_claude_label(item, raw) -> dict:
    """A label Claude produced, validated like the Human's: class, rooms, answers (only the questions of
    those rooms, only valid values), description, judgments, panels."""
    raw = raw if isinstance(raw, dict) else {}
    cls = raw.get("photo_class") if raw.get("photo_class") in qa.CLASSES else "unclear"
    allowed = _rooms(cls)
    rooms = [r for r in allowed if r in (raw.get("rooms") or [])]
    if allowed and not rooms:
        cls, rooms = "unclear", []
    answers = {}
    for q in asked_questions(cls, rooms):
        v = (raw.get("answers") or {}).get(q)
        if v == SKIP or v in qa.QUESTIONS[q][0]:
            answers[q] = v
    judg = clean_judgments(raw.get("judgments"))
    judg["verdict_zh"] = _clean((raw.get("judgments") or {}).get("verdict_zh"), 1000)
    panels = clean_panels(raw.get("panels"))
    for p_, r_ in zip(panels, [x for x in (raw.get("panels") or []) if isinstance(x, dict)]):
        p_["description_zh"] = _clean(r_.get("description_zh"), 1500)
    return {"photo_class": cls, "rooms": rooms, "room": rooms[0] if rooms else qa.NO_ROOM, "answers": answers,
            "description": _clean(raw.get("description"), TEXT_MAX),
            "description_zh": _clean(raw.get("description_zh"), TEXT_MAX), "judgments": judg,
            "panels": panels, "note": _clean(raw.get("note"), TEXT_MAX)}


def save_claude_label(directory, item, label, model, run=None) -> dict:
    directory = Path(directory)
    refuse_data_dir(directory)
    rec = {"key": item["key"], "batch": item.get("batch"), "media_id": item.get("media_id"),
           "listing_id": item.get("listing_id"), "labeled_at": now_stamp(), "labeler": "claude", "model": model,
           "run": run, "label": label}
    with open(directory / CLAUDE_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    return rec


# --- review mode: what the page shows is Claude's label (else the earlier reader); the Human corrects -----
CLAUDE_LISTINGS = "claude_listings.jsonl"


def clean_listing_summary(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    area = raw.get("total_area_m2")
    area = area_of(area)
    era = raw.get("building_era")
    # a valid code is kept as given ('unknown' included); only a free phrase is read for its era (review r2 C3)
    code = era if era in ERAS else _era_code(era)
    text = raw.get("era_text") if raw.get("era_text") is not None else era
    return {"total_area_m2": area, "total_area_sqft": sqft(area),
            "area_basis": _clean(raw.get("area_basis"), NOTE_TEXT_MAX),
            "building_era": code, "era_text": _clean(text, NOTE_TEXT_MAX),
            "finish": _score(raw.get("finish")), "light": _score(raw.get("light")),
            "verdict": _clean(raw.get("verdict"), 1500), "verdict_zh": _clean(raw.get("verdict_zh"), 1500)}


def _era_code(text) -> str:
    """The era code a free phrase starts with ('unknown. The radiators could be prewar' -> 'unknown'), else the
    one it names first ('Cues: prewar' -> 'prewar'), else 'unknown'."""
    low = str(text or "").lower().replace("-", "").replace(" ", "").replace("_", "")
    for e in ERAS:
        if low.startswith(e.replace("_", "")):
            return e
    hits = [(low.find(e.replace("_", "")), e) for e in ERAS if e != "unknown" and e.replace("_", "") in low]
    return min(hits)[1] if hits else "unknown"


def save_claude_listing(directory, batch, listing_id, summary, model, run=None, status=None, problems=None) -> dict:
    directory = Path(directory)
    refuse_data_dir(directory)
    rec = {"key": "%s:listing:%s" % (batch, listing_id), "batch": batch, "listing_id": listing_id,
           "labeled_at": now_stamp(), "labeler": "claude", "model": model, "run": run,
           "summary": clean_listing_summary(summary)}
    if status:
        rec["status"], rec["problems"] = status, list(problems or [])
    with open(directory / CLAUDE_LISTINGS, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    return rec


def latest_claude_listings(directory) -> dict:
    """{(batch, listing_id): the newest listing summary Claude wrote}."""
    path = Path(directory) / CLAUDE_LISTINGS
    out = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and isinstance(rec.get("summary"), dict):
                    out[(rec.get("batch"), rec.get("listing_id"))] = rec
    return out


def shown_label(item, claude_rec) -> dict:
    """What the labeling page pre-fills and compares with: Claude's newest label for this photo when there is
    one, else the earlier automated reading (no judgments). Each answer carries its own reader's cue (a deep
    reading stores one per answer; an older Claude label has none), never another reader's."""
    ai = item.get("ai") or {}
    ai_answers = ai.get("answers") or {}
    if claude_rec and isinstance(claude_rec.get("label"), dict):
        lab = claude_rec["label"]
        answers = {}
        cues = lab.get("cues") or {}
        for q, v in (lab.get("answers") or {}).items():
            prior = ai_answers.get(q) or {}
            # the label's own cue only: another reader's words are never shown as this one's (review r2 C8)
            answers[q] = {"answer": v, "cue": cues.get(q, ""), "confidence": "", "earlier": prior.get("answer")}
        return {"source": "claude", "labeled_at": claude_rec.get("labeled_at"), "model": claude_rec.get("model"),
                "status": lab.get("status", "ok"), "problems": list(lab.get("problems") or []),
                "photo_class": lab.get("photo_class"), "rooms": list(lab.get("rooms") or []),
                "room": lab.get("room") or qa.NO_ROOM, "answers": answers,
                "description": lab.get("description", ""), "description_zh": lab.get("description_zh", ""),
                "judgments": lab.get("judgments"), "panels": lab.get("panels") or [], "note": lab.get("note", "")}
    if not ai:
        return {}
    return {"source": "reader", "labeled_at": ai.get("analyzed_at"), "model": ai.get("model"),
            "photo_class": ai.get("photo_class"), "rooms": [ai.get("room")] if ai.get("room") not in (None, "", qa.NO_ROOM) else [],
            "room": ai.get("room") or qa.NO_ROOM, "answers": ai_answers, "description": ai.get("description", ""),
            "description_zh": "", "judgments": None, "panels": [], "note": ""}


def _overlap(a, b) -> bool:
    return bool(a and b) and a[0] <= b[1] and b[0] <= a[1]


def diff_shown(shown, human) -> list:
    """Where the Human corrected what the page showed (Claude's label): class, rooms, answers, every score,
    the era, the area (ranges that do not overlap), evidence, flags, the number of panels."""
    if not shown:
        return ["nothing_shown"]
    out = []
    if human.get("photo_class") != shown.get("photo_class"):
        out.append("class")
    if set(human_rooms(human)) != set(shown.get("rooms") or [_room(shown.get("room"))]):
        out.append("room")
    sa = {q: (v or {}).get("answer") for q, v in (shown.get("answers") or {}).items()}
    for q in sorted(set(sa) | set(human.get("answers") or {})):
        if (human.get("answers") or {}).get(q) != sa.get(q):
            out.append("answer:" + q)
    sj, hj = shown.get("judgments") or {}, human.get("judgments") or {}
    if sj and hj:
        for dim in SCORE_DIMS:
            a = ((sj.get("scores") or {}).get(dim) or {}).get("score")
            b = ((hj.get("scores") or {}).get(dim) or {}).get("score")
            if a != b:
                out.append("score:" + dim)
        if (sj.get("era") or {}).get("value") != (hj.get("era") or {}).get("value"):
            out.append("era")
        if (sj.get("area_m2") or hj.get("area_m2")) and not _overlap(sj.get("area_m2"), hj.get("area_m2")):
            out.append("area")
        if (sj.get("area_seen_m2") or hj.get("area_seen_m2")) and \
                not _overlap(sj.get("area_seen_m2"), hj.get("area_seen_m2")):
            out.append("area_seen")
        if sj.get("evidence") != hj.get("evidence"):
            out.append("evidence")
        if set(sj.get("flags") or []) != set(hj.get("flags") or []):
            out.append("flags")
        if len(shown.get("panels") or []) != len(human.get("panels") or []):
            out.append("panels")
    return out


def claude_agreement(labels) -> dict:
    """How the Human corrected Claude's labels (only labels saved over a Claude label): the fields changed,
    the mean score gap per dimension and how often the area ranges overlap (both only where the Human set the
    value themselves; a score or area left as Claude gave it is counted apart in 'score_kept' / 'area_kept', never
    as a zero gap or an overlap; patrol 2026-11-23), and the descriptions and verdicts side by side (the material
    the next prompt learns from)."""
    out = {"n": 0, "fields": {}, "score_gap": {}, "score_kept": {}, "area": [0, 0], "area_kept": 0, "rows": []}
    gaps = {}
    for key, rec in sorted(labels.items()):
        if rec.get("shown_source") != "claude" or (rec.get("shown") or {}).get("status", "ok") != "ok":
            continue                # a pre-fill from an unfinished reading is not Claude's whole judgment (r3 C1)
        shown, human = rec.get("shown") or {}, rec.get("human") or {}
        out["n"] += 1
        d = diff_shown(shown, human)
        for f in d:
            out["fields"][f] = out["fields"].get(f, 0) + 1
        sj, hj = shown.get("judgments") or {}, human.get("judgments") or {}
        touched = set(human.get("touched") or [])
        for dim in SCORE_DIMS:
            a = ((sj.get("scores") or {}).get(dim) or {}).get("score")
            b = ((hj.get("scores") or {}).get(dim) or {}).get("score")
            if a and b and "j_" + dim not in touched:
                out["score_kept"][dim] = out["score_kept"].get(dim, 0) + 1
            elif a and b:
                gaps.setdefault(dim, []).append(abs(a - b))
        if sj.get("area_m2") and hj.get("area_m2") and "area" not in touched:
            out["area_kept"] += 1                   # left as Claude gave it: counted apart, never as an overlap
        elif sj.get("area_m2") and hj.get("area_m2"):
            out["area"][1] += 1
            out["area"][0] += _overlap(sj["area_m2"], hj["area_m2"])
        out["rows"].append({"key": key, "media_id": rec.get("media_id"), "diff": d,
                            "claude_description": shown.get("description"),
                            "claude_description_zh": shown.get("description_zh"),
                            "human_description": human.get("description"),
                            "claude_verdict": sj.get("verdict"), "human_verdict": human.get("verdict")})
    out["score_gap"] = {dim: [round(sum(v) / len(v), 2), len(v)] for dim, v in gaps.items()}
    return out
