"""G20 — the shared photo questionnaire: the ONE output contract every tournament sub-method returns.

Layer 0 sorts each photo into a class (which photos count, and how much — D10); layer 1 asks that
class a fixed set of closed questions (D1). The sub-methods in ``nest/vision/qa_engines.py`` differ
only in HOW they obtain the answers, so the aggregator (``answers.py``), the writer, the review panel
and the gold-set scorer are method-agnostic (the G10 pattern). The label definitions a human or an
agent labels by are the committed codebook ``tests/fixtures/g20_photo_codebook.md``.

Honesty is in the contract, not in a prompt (I2):

- every answer is a closed enum plus the visual ``cue`` it rests on and a confidence word mapped to a
  number here (the G10 ladder) — there are no free-text features;
- an answer outside its question's enum, or asked of a class the question does not apply to, is
  DROPPED (never coerced);
- ``absent`` is accepted only when the SAME photo says the room is mostly in frame
  (``room_in_full = most_of_room``); any other ``absent`` is downgraded to ``not_in_view`` (D4: not
  seeing a thing is not its absence);
- renders, graphics and unclear photos carry no questions, so they can never vote. A virtually
  staged photo is a real room with added furniture and is read as that room (the Human, 2026-10-16);
  a collage is read by its largest panel alone.

Stored as an ordinary ``media_vision`` row (no schema change): ``room_type`` = ``"<class>"`` or
``"<class>:<room>"``, ``caption`` = the one-line literal summary, ``features_json`` = the answers as
``{name: question, value: answer, basis, confidence, cue}``.
"""
from __future__ import annotations

import json
import re

from .schema import confidence_value

# --- layer 0: classes, rooms and weights ------------------------------------------------------
CLASSES = ("unit_room", "common_area", "exterior", "window_view", "street", "floor_plan",
           "render", "graphic_or_map", "unclear")
UNIT_ROOMS = ("kitchen", "bathroom", "bedroom", "living_room", "dining", "studio_main", "hall_or_closet")
COMMON_KINDS = ("lobby", "hallway", "laundry_room", "elevator", "gym", "roof", "other_common")
NO_ROOM = "none"

# D10 (provisional): how much a photo counts toward a judgment about THE APARTMENT. Unit rooms count
# fully; building and surroundings photos are kept as low-weight references. A photo stays the
# direct evidence for its own scope (a lobby photo answers the building's elevator question).
CLASS_WEIGHT = {"unit_room": 1.0, "common_area": 0.2, "exterior": 0.2, "window_view": 0.2,
                "street": 0.2, "floor_plan": 0.0, "render": 0.0, "graphic_or_map": 0.0,
                "unclear": 0.0}
SURROUNDINGS_WEIGHT = 0.2

# --- layer 1: the questions -------------------------------------------------------------------
PRESENCE = ("present", "absent", "not_in_view")
LIGHT_ROOMS = ("living_room", "bedroom", "studio_main")

# question -> (answers, applies(photo_class, room) -> bool)
QUESTIONS = {
    "room_in_full": (("most_of_room", "part_of_room", "unclear"),
                     lambda c, r: c == "unit_room"),
    "dishwasher": (PRESENCE, lambda c, r: c == "unit_room" and r in ("kitchen", "studio_main")),
    "bedroom_window": (PRESENCE, lambda c, r: c == "unit_room" and r in ("bedroom", "studio_main")),
    "residential_washer_or_dryer": (PRESENCE, lambda c, r: c == "unit_room"),
    "windows": (("0", "1", "2", "3_plus", "unclear"),
                lambda c, r: c == "unit_room" and r in LIGHT_ROOMS),
    "outlook": (("wall_close", "building_across", "trees", "open_sky", "unclear"),
                lambda c, r: (c == "unit_room" and r in LIGHT_ROOMS) or c == "window_view"),
    "daytime_lights_on": (("yes", "no", "unclear"),
                          lambda c, r: c == "unit_room" and r in LIGHT_ROOMS),
    "natural_light": (("bright", "moderate", "dim", "unclear"),
                      lambda c, r: c == "unit_room" and r in LIGHT_ROOMS),
    "shared_laundry": (("present", "not_in_view"), lambda c, r: c == "common_area"),
    "elevator": (("present", "not_in_view"), lambda c, r: c == "common_area"),
    "unit_floor": (("ground", "low", "high", "unclear"),
                   lambda c, r: c in ("exterior", "window_view")),
    "street": (("busy_avenue", "quiet_street", "courtyard_or_rear", "unclear"),
               lambda c, r: c in ("exterior", "window_view", "street")),
}
QUESTION_ORDER = tuple(QUESTIONS)
# Judgments, not pixels: stored basis='inferred' (the G10 graft); everything else is an observation.
INFERRED_QUESTIONS = frozenset({"natural_light", "unit_floor", "street", "outlook"})
# The answers that can FILL a field (§3.5) — the ones a verifier pass re-checks.
FILL_QUESTIONS = ("dishwasher", "bedroom_window", "residential_washer_or_dryer", "shared_laundry",
                  "elevator")
CONFIDENCE_LADDER = ("certain", "probable", "possible", "guess")

ALL_ANSWERS = tuple(sorted({a for answers, _ in QUESTIONS.values() for a in answers}))
ROOM_VALUES = UNIT_ROOMS + COMMON_KINDS + (NO_ROOM,)


def applicable(photo_class, room):
    """The questions this photo class (and room) is asked, in a stable order."""
    return [q for q in QUESTION_ORDER if QUESTIONS[q][1](photo_class, room)]


def weight(photo_class):
    return CLASS_WEIGHT.get(photo_class, 0.0)


# --- strict JSON schemas (OpenAI structured output: every property required, no extras) --------
ANSWER_ITEM = {
    "type": "object", "additionalProperties": False,
    "required": ["question", "answer", "cue", "confidence"],
    "properties": {
        "question": {"type": "string", "enum": list(QUESTION_ORDER)},
        "answer": {"type": "string", "enum": list(ALL_ANSWERS)},
        "cue": {"type": "string", "description": "what in THIS photo shows it, and where in the frame"},
        "confidence": {"type": "string", "enum": list(CONFIDENCE_LADDER)},
    },
}
TRIAGE_PROPS = {
    "photo_class": {"type": "string", "enum": list(CLASSES)},
    "room": {"type": "string", "enum": list(ROOM_VALUES),
             "description": "the unit room for unit_room, the common-area kind for common_area, else none"},
    "summary": {"type": "string", "description": "one plain literal sentence: what the photo shows"},
}
PHOTO_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["photo_class", "room", "summary", "answers"],
    "properties": dict(TRIAGE_PROPS, answers={"type": "array", "items": ANSWER_ITEM}),
}
TRIAGE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["photo_class", "room", "summary"],
    "properties": dict(TRIAGE_PROPS),
}
ANSWERS_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["answers"],
    "properties": {"answers": {"type": "array", "items": ANSWER_ITEM}},
}


def listing_schema(n_photos):
    """The whole-listing contract: one PHOTO_SCHEMA per photo index."""
    item = dict(PHOTO_SCHEMA)
    item["required"] = ["photo_index"] + PHOTO_SCHEMA["required"]
    item["properties"] = dict(PHOTO_SCHEMA["properties"], photo_index={
        "type": "integer", "description": "0..%d, the index printed before the photo" % max(0, n_photos - 1)})
    return {"type": "object", "additionalProperties": False, "required": ["photos"],
            "properties": {"photos": {"type": "array", "items": item}}}


# --- the prompt text every sub-method shares ---------------------------------------------------
CODEBOOK = """\
CLASSES (pick exactly one per photo):
- unit_room: inside THIS apartment. room: kitchen, bathroom, bedroom, living_room, dining,
  studio_main (a studio's one main room that holds the bed and the living space), hall_or_closet.
- common_area: inside the building but shared. room: lobby, hallway, laundry_room, elevator, gym,
  roof, other_common.
- exterior: the building seen from outside (facade, entrance, stoop).
- window_view: the view out through a window, the outside being the subject.
- street: the block or neighbourhood with no building in focus.
- floor_plan: a plan drawing of the unit.
- render: a 3D rendering or drawing of a space, not a photograph of it.
- graphic_or_map: a logo, a text card, an amenity icon, a map, a collage of icons.
- unclear: you cannot tell.
DISTINCTIONS THAT MATTER:
- Several washing machines side by side, coin boxes, commercial machines, or posted laundry rules
  mean a SHARED laundry room: common_area / laundry_room, never a unit room.
- A building exterior is exterior even if a small panel or caption mentions amenities.
- An icon or overlay that says "laundry room" or "elevator" is graphic_or_map, not a room.
- A laundry basket is not a washer or dryer.
- A virtually staged photo (real room, furniture added by computer) is that real room: classify and
  answer it as the room. Staging changes furniture, not windows, walls or appliances.
- A collage of several pictures: classify by the LARGEST panel and answer only from that panel;
  ignore the smaller panels.
QUESTIONS (answer only the ones that apply to the class and room):
- unit_room, any room: room_in_full = most_of_room | part_of_room | unclear (is most of THIS room in frame?)
- kitchen, studio_main: dishwasher = present | absent | not_in_view
- bedroom, studio_main: bedroom_window = present | absent | not_in_view (a window in this sleeping room)
- unit_room, any room: residential_washer_or_dryer = present | absent | not_in_view (a household washer
  or dryer inside the apartment)
- living_room, bedroom, studio_main: windows = 0 | 1 | 2 | 3_plus | unclear (windows visible in this room);
  outlook = wall_close | building_across | trees | open_sky | unclear (what the windows look onto);
  daytime_lights_on = yes | no | unclear (daylight outside yet the room's lights are on);
  natural_light = bright | moderate | dim | unclear
- window_view: outlook (as above); unit_floor = ground | low | high | unclear; street = busy_avenue |
  quiet_street | courtyard_or_rear | unclear
- common_area: shared_laundry = present | not_in_view; elevator = present | not_in_view
- exterior: unit_floor (the floor of the unit for rent, only if the photo shows it); street (as above)
- street: street (as above)
RULES:
- absent means you can see most of the room and the thing is not there. If part of the room is out of
  frame, the answer is not_in_view, never absent.
- Every answer names its cue: what in THIS photo shows it, and where in the frame.
- Confidence is a word: certain, probable, possible, guess.
- Never fill an answer from what NYC apartments usually have. If you cannot tell, say unclear or
  not_in_view.
"""

SYSTEM = ("You read photos from a New York City rental listing for one renter, Alyssa, and answer a fixed "
          "questionnaire about each photo. You report only what the photo shows. English only.\n\n" + CODEBOOK)


# --- parsing: raw model output -> the canonical stored result --------------------------------
def _clean_class(raw_class):
    c = str(raw_class or "").strip().lower()
    return c if c in CLASSES else "unclear"


def _clean_room(photo_class, raw_room):
    r = str(raw_room or "").strip().lower().replace(" ", "_")
    if photo_class == "unit_room":
        return r if r in UNIT_ROOMS else ""
    if photo_class == "common_area":
        return r if r in COMMON_KINDS else "other_common"
    return ""


def room_type_of(photo_class, room):
    return "%s:%s" % (photo_class, room) if room else photo_class


def parse_room_type(room_type):
    """``"unit_room:kitchen"`` -> ``("unit_room", "kitchen")``; ``"exterior"`` -> ``("exterior", "")``."""
    c, _, r = str(room_type or "").partition(":")
    return (c if c in CLASSES else "unclear"), r


def normalize(raw, media_id=None):
    """Raw model output -> the canonical VisionResult-shaped dict this contract stores.

    Never raises. A response with no recognisable ``photo_class`` is ``raw_only`` (an honest
    "could not read this photo"), never a guessed class."""
    if not isinstance(raw, dict) or not str(raw.get("photo_class") or "").strip():
        return {"media_id": media_id, "room_type": "", "caption": "", "features": [], "red_flags": [],
                "appeal": None, "parse_status": "raw_only"}
    photo_class = _clean_class(raw.get("photo_class"))
    room = _clean_room(photo_class, raw.get("room"))
    allowed = set(applicable(photo_class, room))

    answers = {}
    for a in raw.get("answers") or []:
        if not isinstance(a, dict):
            continue
        q = str(a.get("question") or "").strip()
        ans = str(a.get("answer") or "").strip()
        if q not in allowed or q in answers or ans not in QUESTIONS[q][0]:
            continue                                   # wrong class, duplicate, or off-enum: dropped
        answers[q] = {"name": q, "value": ans,
                      "basis": "inferred" if q in INFERRED_QUESTIONS else "observed",
                      "confidence": confidence_value(a.get("confidence")),
                      "cue": str(a.get("cue") or "").strip()}

    in_full = answers.get("room_in_full", {}).get("value") == "most_of_room"
    for a in answers.values():                          # D4: absence needs the room in frame
        if a["value"] == "absent" and not in_full:
            a["value"] = "not_in_view"
            a["cue"] = (a["cue"] + " | downgraded: the room is not mostly in frame").strip(" |")

    return {"media_id": media_id, "room_type": room_type_of(photo_class, room),
            "caption": str(raw.get("summary") or "").strip()[:300],
            "features": [answers[q] for q in QUESTION_ORDER if q in answers],
            "red_flags": [], "appeal": None, "parse_status": "analyzed"}


def answers_of(result):
    """{question: answer} of a stored/normalized result (empty for raw_only)."""
    if not result or result.get("parse_status") != "analyzed":
        return {}
    return {f.get("name"): f.get("value") for f in result.get("features") or [] if f.get("name")}


def parse_json_text(text):
    """A JSON object out of a text completion (tolerates a ```json fence); None if there is none."""
    if not text:
        return None
    s = text.strip()
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return None
    try:
        out = json.loads(m.group(0))
    except ValueError:
        return None
    return out if isinstance(out, dict) else None
