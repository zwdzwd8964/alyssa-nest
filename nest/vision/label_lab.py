"""G20 — the photo labeling lab (temporary, maker-only): the Human labels photos, the photo reader learns.

The Human's decisions (2026-10-17, D21–D24): a LOCAL page in this app, run as its own instance on a scratch
database copy; photos and labels stay on this machine. Each photo is shown with the survivor's reading as a
pre-analysis — the class / room, every questionnaire answer with its cue and confidence, and the reading's
own description — and the Human confirms or changes each item, adds a note to any of them, rewrites the
description, and may propose a class, room or question the questionnaire does not have. The labels are the
ground truth the reader is then taught from (a labeling handbook, examples in the prompt, and a before /
after comparison on labels held out — each paid step asked first).

Storage, in the lab directory (``NEST_PHOTO_LAB_DIR``; never under a ``data/`` directory):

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
    "windows": "How many windows can you see?",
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
ERROR_STRINGS = ("pick a photo class", "pick a room for this class", "name the category you propose",
                 "name the room you propose", "not an answer to this question", STALE_SAVE)


def lab_dir():
    """The configured lab directory, or None (the pages then say the lab is not set up)."""
    raw = (os.environ.get(ENV) or "").strip()
    if not raw:
        return None
    path = Path(raw).resolve()
    refuse_data_dir(path)
    return path


def refuse_data_dir(path):
    """The lab never reads or writes inside a ``data/`` directory (Alyssa's live data lives there)."""
    if "data" in [p.lower() for p in Path(path).resolve().parts]:
        raise LabError("refusing a lab path inside a data/ directory: %s" % path)


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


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
    return {"class", "room", "description"} | {"q_" + q for q in qa.QUESTION_ORDER}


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
    return {"photo_class": (form.get("photo_class") or "").strip()[:40],
            "room": rooms[0] if rooms else "", "rooms": rooms,
            "class_other": _clean(form.get("class_other"), 200), "room_other": _clean(form.get("room_other"), 200),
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


def save_label(directory, item, human, seconds=None) -> dict:
    """Append one label line (never rewrites a line). Returns the record."""
    directory = Path(directory)
    refuse_data_dir(directory)
    ai = item.get("ai")
    langs = {f: text_lang(human.get(f)) for f in ("description", "note", "new_question", "class_other", "room_other")}
    langs.update({"n_" + k: text_lang(v) for k, v in (human.get("notes") or {}).items()})
    human = {**human, "text_lang": {k: v for k, v in langs.items() if v}}
    rec = {"key": item["key"], "batch": item.get("batch"), "media_id": item.get("media_id"),
           "listing_id": item.get("listing_id"), "saved_at": now_iso(), "labeler": "human",
           "human": human, "ai": ai, "ai_hash": _hash(ai), "diff": diff(ai, human)}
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
    """How the pre-analysis agrees with the Human: class, room, each question (counted where both gave an
    answer and the Human did not skip it), and every disagreement with the Human's note."""
    by_key = {i["key"]: i for i in items}
    out = {"labeled": 0, "class": [0, 0], "room": [0, 0], "questions": {}, "confusions": {}, "rows": []}
    for key, rec in labels.items():
        item = by_key.get(key)
        ai, human = (rec.get("ai") or {}), (rec.get("human") or {})
        if item is None or not human:
            continue
        out["labeled"] += 1
        has_notes = bool(human.get("note") or human.get("notes") or human.get("new_question")
                         or human.get("class_other") or human.get("room_other"))
        if human.get("unusable"):
            if has_notes:
                out["rows"].append(_row(key, rec, ai, human))
            continue
        if ai:
            out["class"][1] += 1
            out["class"][0] += ai.get("photo_class") == human.get("photo_class")
            if human.get("photo_class") == ai.get("photo_class") and human.get("photo_class") in ("unit_room",
                                                                                                "common_area"):
                out["room"][1] += 1
                out["room"][0] += _room(ai.get("room")) in human_rooms(human)   # the AI's room is among yours
        for q, val in (human.get("answers") or {}).items():
            if val == SKIP:
                continue
            a = ((ai.get("answers") or {}).get(q) or {}).get("answer")
            if a is None:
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
CODE_KINDS = ("cls", "room", "opt", "q", "help")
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
    """The display mode: the requested one when valid, else side by side when a translation exists."""
    if not locale:
        return "en"
    return requested if requested in LANG_MODES else "both"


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
