"""G20 §3.5 — from per-photo questionnaire answers to per-field proposals for ONE listing.

Pure functions over the latest questionnaire result per photo (the shared contract in
``questionnaire.py``). Nothing here writes anything: the writer (``apply_photo_evidence``) decides
whether a proposal reaches a field, under the source ladder, the human lock and D4–D6.

Rules (the Human's decisions, 2026-10-16):

- **Presence fills; absence is held (D4).** ``present`` proposes a ``fill``; ``absent`` (already
  gated by ``room_in_full = most_of_room`` in the parser) proposes a ``hold`` that waits for approval.
- **A deal-breaker trigger is held (D5)** — ``has_bedroom_window = False`` and both values of
  ``ground_floor_busy_street``.
- **Photos never propose** ``laundry = none`` or ``walkup_or_elevator = walkup``: not seeing a laundry
  or an elevator says nothing.
- **Interior first (D10).** Unit-level judgments pool votes at the photo's class weight; building and
  surroundings photos inform at 0.2 and can never carry a judgment alone. A photo stays direct
  evidence for its own scope (a common-area photo of an elevator answers the building's elevator).
- **Photos of one listing that disagree** (one ``present``, one ``absent``) give no proposal, only a
  visible internal conflict.
"""
from __future__ import annotations

from collections import Counter

from .questionnaire import LIGHT_ROOMS, parse_room_type, weight

FIELDS = ("has_bedroom_window", "dishwasher", "laundry", "walkup_or_elevator", "good_light",
          "ground_floor_busy_street")

# §3.10: good_light=True auto-fills only once the light rule is re-confirmed on listings outside the
# 2026-10-16 analysis. Until then a bright verdict is HELD, like every other uncertain reading.
LIGHT_AUTOFILL = False
LIGHT_THRESHOLD = 0.5
LIGHT_VALUE = {"bright": 1.0, "moderate": 0.0, "dim": -1.0}
OUTLOOK_LIGHT = {"open_sky": 1.0, "trees": 0.0, "building_across": 0.0, "wall_close": -1.0}


def _photos(per_image):
    """[(media_id, class, room, {question: (answer, cue)})] for analyzed photos."""
    out = []
    for r in per_image or []:
        if not r or r.get("parse_status") != "analyzed":
            continue
        c, room = parse_room_type(r.get("room_type"))
        ans = {f.get("name"): (f.get("value"), f.get("cue") or "") for f in r.get("features") or []
               if f.get("name")}
        out.append((r.get("media_id"), c, room, ans))
    return out


def _proposal(value, state, reason, hits, dissent=()):
    """One field proposal. ``media_ids`` / ``cues`` are the supporting photos (each once); ``dissent``
    lists photos that point the other way, so a reviewer sees them before approving."""
    ids, cues = [], []
    for mid, cue in hits:
        if mid not in ids:
            ids.append(mid)
        if cue and cue not in cues:
            cues.append(cue)
    out = {"value": value, "state": state, "reason": reason, "media_ids": ids, "cues": cues}
    if dissent:
        out["dissent"] = [{"media_id": mid, "cue": cue} for mid, cue in dissent]
    return out


def _presence(photos, question, rooms):
    """(present hits, absent hits) for a unit-room question in the given rooms; hit = (media_id, cue)."""
    pres, abs_ = [], []
    for mid, c, room, ans in photos:
        if c != "unit_room" or (rooms and room not in rooms) or question not in ans:
            continue
        a, cue = ans[question]
        if a == "present":
            pres.append((mid, cue))
        elif a == "absent":
            abs_.append((mid, cue))
    return pres, abs_


def _presence_field(field, photos, question, rooms, absent_reason, out, conflicts):
    pres, abs_ = _presence(photos, question, rooms)
    if pres and abs_:
        conflicts[field] = {"reason": "photos of this listing disagree on %s" % question,
                            "media_ids": [h[0] for h in pres + abs_]}
    elif pres:
        out[field] = _proposal(True, "fill", "%s seen" % question.replace("_", " "), pres)
    elif abs_:
        out[field] = _proposal(False, "hold", absent_reason, abs_)


def _laundry(photos, out):
    unit = [(mid, ans["residential_washer_or_dryer"][1]) for mid, c, _, ans in photos
            if c == "unit_room" and ans.get("residential_washer_or_dryer", ("",))[0] == "present"]
    shared = [(mid, ans["shared_laundry"][1]) for mid, c, _, ans in photos
              if c == "common_area" and ans.get("shared_laundry", ("",))[0] == "present"]
    if unit:
        out["laundry"] = _proposal("in_unit", "fill", "a household washer or dryer inside the unit", unit)
    elif shared:
        out["laundry"] = _proposal("in_building", "fill", "a shared laundry room in the building", shared)


def _elevator(photos, out):
    hits = [(mid, ans["elevator"][1]) for mid, c, _, ans in photos
            if c == "common_area" and ans.get("elevator", ("",))[0] == "present"]
    if hits:
        out["walkup_or_elevator"] = _proposal("elevator", "fill", "an elevator in the building", hits)


def light_votes(photos):
    """Weighted light votes: unit living rooms / bedrooms / studios at their weight (1.0) through
    natural_light; window views at 0.2 through their outlook (D10)."""
    votes = []
    for mid, c, room, ans in photos:
        if c == "unit_room" and room in LIGHT_ROOMS and ans.get("natural_light", ("",))[0] in LIGHT_VALUE:
            a, cue = ans["natural_light"]
            votes.append({"media_id": mid, "value": LIGHT_VALUE[a], "weight": weight(c), "unit": True, "cue": cue})
        elif c == "window_view" and ans.get("outlook", ("",))[0] in OUTLOOK_LIGHT:
            a, cue = ans["outlook"]
            votes.append({"media_id": mid, "value": OUTLOOK_LIGHT[a], "weight": weight(c), "unit": False,
                          "cue": cue})
    return votes


def _score(votes):
    total_w = sum(v["weight"] for v in votes)
    return round(sum(v["value"] * v["weight"] for v in votes) / total_w, 3) if total_w else None


def _light(photos, out, light_info, conflict):
    """D10: the unit rooms decide; surroundings can only WEAKEN their verdict, never carry or flip it.
    A proposal needs the unit-only score AND the combined score past the threshold on the same side."""
    votes = light_votes(photos)
    unit_votes = [v for v in votes if v["unit"]]
    unit_score, score = _score(unit_votes), _score(votes)
    light_info.update({"score": score, "unit_score": unit_score, "unit_votes": len(unit_votes),
                       "votes": len(votes)})
    if unit_score is None:
        return                                   # surroundings alone never carry a unit judgment
    signs = {v["value"] > 0 for v in unit_votes if v["value"] != 0}
    if signs == {True, False} and not (abs(unit_score) >= LIGHT_THRESHOLD and abs(score) >= LIGHT_THRESHOLD
                                       and (unit_score > 0) == (score > 0)):
        # living areas disagree and no verdict clears the bar: show the split (D6), never hide it
        conflict["good_light"] = {"reason": "living areas disagree on light",
                                  "media_ids": [v["media_id"] for v in unit_votes if v["value"] != 0]}
        return
    if unit_score >= LIGHT_THRESHOLD and score >= LIGHT_THRESHOLD:
        state = "fill" if LIGHT_AUTOFILL else "hold"
        reason = "living areas read bright" + ("" if LIGHT_AUTOFILL else
                                               " — held until the light rule is re-confirmed (§3.10)")
        hits = [(v["media_id"], v["cue"]) for v in votes if v["value"] > 0]   # cite only the support...
        against = [(v["media_id"], v["cue"]) for v in votes if v["value"] < 0]   # ...and show the dissent
        out["good_light"] = _proposal(True, state, reason, hits, against)
    elif unit_score <= -LIGHT_THRESHOLD and score <= -LIGHT_THRESHOLD:
        hits = [(v["media_id"], v["cue"]) for v in votes if v["value"] < 0]
        against = [(v["media_id"], v["cue"]) for v in votes if v["value"] > 0]
        out["good_light"] = _proposal(False, "hold", "living areas read dim — the dim side is untested (D4)", hits,
                                      against)


def _ground_floor(photos, out, conflicts):
    ground, upper, busy, calm = [], [], [], []
    for mid, c, _, ans in photos:
        if c not in ("exterior", "window_view", "street"):
            continue
        floor, fcue = ans.get("unit_floor", ("", ""))
        street, scue = ans.get("street", ("", ""))
        if floor == "ground":
            ground.append((mid, fcue))
        elif floor in ("low", "high"):
            upper.append((mid, fcue))
        if street == "busy_avenue":
            busy.append((mid, scue))
        elif street in ("quiet_street", "courtyard_or_rear"):
            calm.append((mid, scue))
    if ground and upper:
        conflicts["ground_floor_busy_street"] = {"reason": "photos disagree on the unit's floor",
                                                 "media_ids": sorted({h[0] for h in ground + upper})}
    elif upper:                                   # not a ground floor: the street cannot make it one
        out["ground_floor_busy_street"] = _proposal(False, "hold", "not a ground-floor unit "
                                                    "(a floor read from photos is weak)", upper)
    elif ground and busy and calm:
        conflicts["ground_floor_busy_street"] = {"reason": "photos disagree on the street",
                                                 "media_ids": sorted({h[0] for h in busy + calm})}
    elif ground and busy:
        out["ground_floor_busy_street"] = _proposal(True, "hold", "a ground-floor unit on a busy street "
                                                    "(deal-breaker, D5)", ground + busy)
    elif ground and calm:
        out["ground_floor_busy_street"] = _proposal(False, "hold", "a ground-floor unit, not on a busy street "
                                                    "(a floor read from photos is weak)", ground + calm)


def aggregate(per_image):
    """One listing's per-photo questionnaire results -> {proposals, conflicts, photos, light}.
    Presentation-free and side-effect-free; the writer decides what reaches a field."""
    photos = _photos(per_image)
    proposals, conflicts, light_info = {}, {}, {}
    _presence_field("has_bedroom_window", photos, "bedroom_window", ("bedroom", "studio_main"),
                    "no window seen in a fully framed bedroom — a deal-breaker, held (D4, D5)",
                    proposals, conflicts)
    _presence_field("dishwasher", photos, "dishwasher", ("kitchen", "studio_main"),
                    "no dishwasher seen in a fully framed kitchen — held (D4)", proposals, conflicts)
    _laundry(photos, proposals)
    _elevator(photos, proposals)
    _light(photos, proposals, light_info, conflicts)
    _ground_floor(photos, proposals, conflicts)
    analyzed = sum(1 for r in per_image or [] if r and r.get("parse_status") == "analyzed")
    return {
        "contract": "questionnaire",
        "proposals": proposals,
        "conflicts": conflicts,
        "light": light_info,
        "photos": {"analyzed": analyzed,
                   "raw_only": sum(1 for r in per_image or [] if r and r.get("parse_status") == "raw_only"),
                   "by_class": dict(Counter(c for _, c, _, _ in photos))},
    }
